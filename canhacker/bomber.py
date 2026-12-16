"""Bomber engine (P6.2): declarative ID sweep with patterns and CRC.

CarBUSAnalyzer parity (TfrmBruteForceCAN): sweep an ID range on one
channel, transmit each ID with a data pattern, listen for an answer,
report the IDs that responded. Declarative-first per the project
decision (ID sweep + patterns + computed CRC covers ~90%; the
quickjs script engine stays a Phase 6.5 escape hatch).

``run_bomber`` is synchronous and duck-typed over the session
(``send`` + ``receive``), so tests can drive it with a fake session.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .models import CanFrame

#: Accepted data patterns (declarative set).
PATTERNS = ("zeros", "increment")

#: Accepted CRC formulas appended to the payload.
CRC_FORMULAS = ("xor8", "sum8")


def xor8(data: bytes) -> int:
    """XOR checksum of all bytes."""
    result = 0
    for byte in data:
        result ^= byte
    return result


def sum8(data: bytes) -> int:
    """Sum checksum of all bytes, mod 256."""
    return sum(data) & 0xFF


_CRC_FUNCS = {"xor8": xor8, "sum8": sum8}


def sweep_range(start: int, end: int, *, direction: str = "up",
                step: int = 1) -> list[int]:
    """Inclusive ID range; ``direction`` picks the order."""
    if step < 1:
        raise ValueError(f"step must be >= 1, got {step}")
    if direction == "up":
        if end < start:
            raise ValueError("id_end < id_start for direction=up")
        return list(range(start, end + 1, step))
    if direction == "down":
        if end > start:
            raise ValueError("id_end > id_start for direction=down")
        return list(range(start, end - 1, -step))
    raise ValueError(f"direction must be up/down, got {direction}")


def sweep_count(start: int, end: int, *, direction: str = "up",
                step: int = 1) -> int:
    """Number of IDs ``sweep_range`` would produce -- O(1), no list.

    A full 29-bit sweep is 33.5M ids; materializing that list twice
    (BomberRun total + run_bomber) cost ~1.2 GB (MED-6).
    """
    if step < 1:
        raise ValueError(f"step must be >= 1, got {step}")
    if direction == "up":
        if end < start:
            raise ValueError("id_end < id_start for direction=up")
        return (end - start) // step + 1
    if direction == "down":
        if end > start:
            raise ValueError("id_end > id_start for direction=down")
        return (start - end) // step + 1
    raise ValueError(f"direction must be up/down, got {direction}")


@dataclass(frozen=True)
class BomberConfig:
    """Declarative sweep definition (validated at construction)."""

    channel: int
    id_start: int
    id_end: int
    direction: str = "up"
    step: int = 1
    dlc: int = 8
    data_hex: str = ""
    pattern: str = "zeros"
    crc: str | None = None
    extended: bool = False
    #: Per-ID listen window in seconds (0 = queue-only check).
    window_s: float = 0.0

    def __post_init__(self) -> None:
        if self.channel not in (1, 2):
            raise ValueError(f"channel must be 1 or 2, got {self.channel}")
        limit = 0x1FFF_FFFF if self.extended else 0x7FF
        for name, value in (("id_start", self.id_start),
                            ("id_end", self.id_end)):
            if not 0 <= value <= limit:
                raise ValueError(
                    f"{name} 0x{value:X} out of the "
                    f"{'29' if self.extended else '11'}-bit range")
        if self.direction not in ("up", "down"):
            raise ValueError(
                f"direction must be up/down, got {self.direction}")
        if self.direction == "up" and self.id_end < self.id_start:
            raise ValueError("id_end < id_start for direction=up")
        if self.direction == "down" and self.id_end > self.id_start:
            raise ValueError("id_end > id_start for direction=down")
        if self.step < 1:
            raise ValueError(f"step must be >= 1, got {self.step}")
        if not 0 <= self.dlc <= 8:
            raise ValueError(f"dlc must be 0..8, got {self.dlc}")
        if self.pattern not in PATTERNS:
            raise ValueError(
                f"pattern must be one of {PATTERNS}, got {self.pattern}")
        if self.crc is not None and self.crc not in CRC_FORMULAS:
            raise ValueError(
                f"crc must be one of {CRC_FORMULAS}, got {self.crc}")
        if self.data_hex:
            try:
                body = bytes.fromhex(self.data_hex)
            except ValueError as exc:
                raise ValueError(f"bad data_hex: {exc}") from exc
            if len(body) > self.dlc:
                raise ValueError(
                    f"data_hex is {len(body)} bytes but dlc={self.dlc}")
            if self.crc and len(body) > self.dlc - 1:
                raise ValueError(
                    f"data_hex is {len(body)} bytes but dlc="
                    f"{self.dlc} leaves no room for the CRC byte")
        if self.window_s < 0:
            raise ValueError(f"window_s must be >= 0, got {self.window_s}")

    @property
    def crc_function(self) -> Callable[[bytes], int] | None:
        return _CRC_FUNCS.get(self.crc) if self.crc else None

    def to_dict(self) -> dict:
        return {
            "channel": self.channel,
            "id_start": self.id_start,
            "id_end": self.id_end,
            "direction": self.direction,
            "step": self.step,
            "dlc": self.dlc,
            "data_hex": self.data_hex,
            "pattern": self.pattern,
            "crc": self.crc,
            "extended": self.extended,
            "window_ms": self.window_s * 1000.0,
        }


@dataclass
class BomberReport:
    """Sweep outcome: how many IDs were sent and which answered."""

    swept: int
    found_ids: list[int] = field(default_factory=list)
    duration_s: float = 0.0


def _payload(config: BomberConfig) -> bytes:
    """Pattern payload; the CRC byte (when set) is the last one."""
    if config.data_hex:
        body = bytes.fromhex(config.data_hex)
        crc_slots = config.dlc - len(body)
    elif config.pattern == "increment":
        length = config.dlc - (1 if config.crc else 0)
        body = bytes(range(length))
        crc_slots = 1 if config.crc else 0
    else:
        length = config.dlc - (1 if config.crc else 0)
        body = b"\x00" * length
        crc_slots = 1 if config.crc else 0
    if crc_slots and config.crc_function is not None:
        body += bytes([config.crc_function(body)])
    return body


def run_bomber(session, config: BomberConfig, *,
               progress: Callable[[int, int], None] | None = None,
               send_timeout: float | None = None,
               stop_event: threading.Event | None = None,
               ) -> BomberReport:
    """Sweep the configured range; return the report.

    ``session`` only needs ``send(frame)`` and ``receive(timeout)``.
    A swept ID counts as FOUND when a frame with the same ID arrives
    within the per-ID listen window. ``progress(done, total)`` is
    called after every ID (long sweeps report progress to the caller).
    ``send_timeout`` overrides the session's fire grace (sweeps send
    hundreds of frames; the default 0.15s grace is too slow).
    ``stop_event`` allows an early stop between IDs.
    """
    ids = (range(config.id_start, config.id_end + 1, config.step)
           if config.direction == "up" else
           range(config.id_start, config.id_end - 1, -config.step))
    total = len(ids)          # O(1) for a range object (MED-6)
    payload = _payload(config)
    started = time.monotonic()
    found: list[int] = []
    swept = 0
    for frame_id in ids:
        if stop_event is not None and stop_event.is_set():
            break
        frame = CanFrame(channel=config.channel, frame_id=frame_id,
                         data=payload, extended_id=config.extended)
        if send_timeout is None:
            session.send(frame)
        else:
            session.send(frame, timeout=send_timeout)
        if config.window_s <= 0:
            # queue-only check: ONE poll, no waiting (original PR-5
            # behaviour -- a busy bus ahead of the echo is not chased)
            answer = session.receive(timeout=0.0)
            if (answer is not None
                    and answer.frame_id == frame_id
                    and answer.channel == config.channel):
                found.append(frame_id)
        else:
            # window-aware receive (PR-5 stale attribution): on a busy
            # bus the first frame of a window is usually stale traffic
            # from before this ID went out; the old single poll
            # attributed the whole window to it and missed the echo
            # queued behind. Keep listening until the deadline, stop
            # early on the first match.
            deadline = time.monotonic() + config.window_s
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                answer = session.receive(timeout=remaining)
                if answer is None:
                    continue      # quiet: the deadline ends the wait
                if (answer.frame_id == frame_id
                        and answer.channel == config.channel):
                    found.append(frame_id)
                    break
                # stale/other-id frame: consumed, keep listening
        swept += 1
        if progress is not None:
            progress(swept, total)
    return BomberReport(swept=swept, found_ids=found,
                        duration_s=time.monotonic() - started)