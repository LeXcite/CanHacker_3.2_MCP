"""Analyzer core (Phase 3): capture buffer, message aggregator, stats.

Pure python, device-independent (plan P3.1 / P3.3 / P3.6):

- :class:`CaptureBuffer` -- bounded ring buffer of received frames with
  a drop-oldest overflow policy and per-channel demux views.
- :class:`MessageAggregator` -- CarBUSAnalyzer-style table of unique
  messages: one entry per (channel, frame_id), last payload, per-byte
  changed mask between consecutive receptions, counters, first/last
  device timestamps.
- :class:`BusStats` -- per-channel RX/TX/error counters.
- :func:`frames_per_second`, :func:`frame_bits`, :func:`bus_load_percent`
  -- rate and bus-load helpers.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from .models import CanFrame

# ------------------------------------------------------------ ring buf


class CaptureBuffer:
    """Bounded ring buffer of received frames (P3.1).

    Overflow policy: drop-oldest -- ``add`` on a full buffer evicts the
    oldest frame and counts it in :attr:`dropped`. :meth:`frames`
    returns an insertion-ordered tuple; ``frames(channel=...)``
    demuxes to one channel without consuming.
    """

    def __init__(self, capacity: int = 10_000) -> None:
        if capacity < 1:
            raise ValueError(f"capacity must be >= 1, got {capacity}")
        self._capacity = capacity
        self._frames: deque[CanFrame] = deque(maxlen=capacity)
        self._dropped = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def count(self) -> int:
        return len(self._frames)

    @property
    def dropped(self) -> int:
        """Frames evicted by overflow since the last :meth:`clear`."""
        return self._dropped

    def add(self, frame: CanFrame) -> None:
        if len(self._frames) == self._capacity:
            self._dropped += 1  # deque(maxlen) evicts the oldest
        self._frames.append(frame)

    def frames(self, channel: int | None = None
               ) -> tuple[CanFrame, ...]:
        if channel is None:
            return tuple(self._frames)
        return tuple(f for f in self._frames if f.channel == channel)

    def clear(self) -> None:
        self._frames.clear()
        self._dropped = 0


# ----------------------------------------------------------- aggregator


@dataclass(frozen=True)
class AggregatedMessage:
    """One unique message: latest payload + changed-byte mask (P3.3).

    ``changed`` has one byte (0 or 1) per payload position: 1 marks a
    position differing from the previous reception (all positions on
    the first reception). ``dlc`` is the payload length (or the frame
    DLC for RTR). Timestamps are device milliseconds when present.
    """

    channel: int
    frame_id: int
    extended: bool
    rtr: bool
    dlc: int
    data: bytes
    changed: bytes
    count: int
    first_ts_ms: int | None
    last_ts_ms: int | None


def _changed_mask(old: bytes, new: bytes) -> bytes:
    """Per-byte 0/1 mask: positions where ``new`` differs from ``old``.

    Positions beyond ``len(old)`` count as changed.
    """
    return bytes(1 if old[i:i + 1] != new[i:i + 1] else 0
                 for i in range(len(new)))


class MessageAggregator:
    """Unique-message table with changed-byte tracking (P3.3).

    Mirrors the CarBUSAnalyzer receive-window aggregator: one entry
    per (channel, frame_id, extended, rtr) -- the numeric id alone is
    NOT unique (an 11-bit and a 29-bit frame share it, LOW-8); every
    :meth:`update` replaces the entry with an immutable
    :class:`AggregatedMessage` view.
    """

    def __init__(self) -> None:
        self._messages: dict[tuple[int, int, bool, bool],
                             AggregatedMessage] = {}

    @property
    def count(self) -> int:
        return len(self._messages)

    def update(self, frame: CanFrame) -> AggregatedMessage:
        key = (frame.channel, frame.frame_id, frame.extended_id,
               frame.rtr)
        previous = self._messages.get(key)
        if previous is None:
            changed = b"\x01" * len(frame.data)
            count = 1
            first_ts = frame.timestamp_ms
        else:
            changed = _changed_mask(previous.data, frame.data)
            count = previous.count + 1
            first_ts = previous.first_ts_ms
        message = AggregatedMessage(
            channel=frame.channel,
            frame_id=frame.frame_id,
            extended=frame.extended_id,
            rtr=frame.rtr,
            dlc=frame.dlc if frame.rtr else len(frame.data),
            data=frame.data,
            changed=changed,
            count=count,
            first_ts_ms=first_ts,
            last_ts_ms=frame.timestamp_ms,
        )
        self._messages[key] = message
        return message

    def get(self, channel: int, frame_id: int, *,
            extended: bool = False, rtr: bool = False
            ) -> AggregatedMessage | None:
        return self._messages.get((channel, frame_id, extended, rtr))

    def messages(self) -> tuple[AggregatedMessage, ...]:
        """All entries sorted by (channel, frame_id)."""
        return tuple(self._messages[key]
                     for key in sorted(self._messages))

    def clear(self) -> None:
        self._messages.clear()


# --------------------------------------------------------------- stats


@dataclass
class ChannelCounters:
    """Mutable per-channel counters (the one deliberate mutator)."""

    rx: int = 0
    tx: int = 0
    errors: int = 0


class BusStats:
    """Per-channel RX/TX/error counters since the last reset (P3.6)."""

    def __init__(self) -> None:
        self._counters: dict[int, ChannelCounters] = {
            1: ChannelCounters(),
            2: ChannelCounters(),
        }

    def record_rx(self, frame: CanFrame) -> None:
        self._counters[frame.channel].rx += 1

    def record_tx(self, frame: CanFrame) -> None:
        self._counters[frame.channel].tx += 1

    def record_error(self, channel: int) -> None:
        if channel not in (1, 2):
            raise ValueError(f"channel must be 1 or 2, got {channel}")
        self._counters[channel].errors += 1

    def counters(self, channel: int) -> ChannelCounters:
        if channel not in (1, 2):
            raise ValueError(f"channel must be 1 or 2, got {channel}")
        return self._counters[channel]

    def snapshot(self) -> dict[str, dict[str, int]]:
        return {str(channel): {"rx": counters.rx,
                               "tx": counters.tx,
                               "errors": counters.errors}
                for channel, counters in sorted(self._counters.items())}

    def reset(self) -> None:
        for counters in self._counters.values():
            counters.rx = counters.tx = counters.errors = 0


# ------------------------------------------------------- rate helpers


def span_seconds(frames: Sequence[CanFrame]) -> float:
    """Device-timestamp span in seconds: ``(max - min) / 1000``.

    0.0 when fewer than two frames carry a timestamp.
    """
    stamps = [f.timestamp_ms for f in frames
              if f.timestamp_ms is not None]
    if len(stamps) < 2:
        return 0.0
    return (max(stamps) - min(stamps)) / 1000.0


def frames_per_second(frames: Sequence[CanFrame]) -> float:
    """Measured RX rate from device timestamps: ``(n-1) / span_seconds``.

    0.0 for fewer than two frames, fewer than two timestamps, or a
    zero/negative span (degenerate windows). Frames without a
    timestamp still count toward ``n`` -- an approximation documented
    here rather than hidden.
    """
    count = len(frames)
    if count < 2:
        return 0.0
    span = span_seconds(frames)
    if span <= 0:
        return 0.0
    return (count - 1) / span


def frame_bits(frame: CanFrame) -> int:
    """Approximate wire bits per frame, stuff bits ignored.

    Classic CAN: 47 overhead bits + 8 per data byte. CAN-FD: 69
    overhead bits + 8 per data byte (approximation of the FD CRC/ACK
    structure; good enough for bus-load estimation).
    """
    dlc = frame.dlc if frame.rtr else len(frame.data)
    return (69 if frame.fd else 47) + 8 * dlc


def bus_load_percent(frames: Sequence[CanFrame],
                     bitrate_bps: int) -> float:
    """Bus load percentage: ``total wire bits / span / bitrate * 100``.

    The average bit rate observed on the channel over the window, as
    a percentage of ``bitrate_bps``. The SAME formula
    :func:`canhacker.tools_device._channel_report` reports as
    ``load_percent`` (arch F6: one formula, not two).

    Frames without a timestamp still contribute their bits but cannot
    extend the span -- ``span_seconds`` decides the window. 0.0 when
    the span collapses (fewer than two timestamps); ValueError on a
    non-positive bitrate.
    """
    if bitrate_bps <= 0:
        raise ValueError(f"bitrate must be > 0, got {bitrate_bps}")
    span = span_seconds(frames)
    if span <= 0:
        return 0.0
    bits = sum(frame_bits(frame) for frame in frames)
    return bits / span / bitrate_bps * 100.0
