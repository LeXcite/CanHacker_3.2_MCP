"""CH1<->CH2 loopback self-test (P3.7).

CarBUSAnalyzer self-test scenario: loop channel 1 to channel 2 with
the supplied cable, equal speeds, terminators ON -- a frame transmitted
on CH1 must appear in the CH2 receive window. The report carries
diagnostics for the classic failure causes (cable, terminators,
bitrate mismatch).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from . import protocol
from .device import ChannelState, DeviceSession
from .models import CanFrame

#: Poll deadline for one receive() call inside the collect loop.
_POLL = 0.05


@dataclass(frozen=True)
class SelftestReport:
    """Outcome of one loopback self-test run."""

    passed: bool
    sent: int
    matched: int
    diagnostics: tuple[str, ...] = ()


def run_loopback(session: DeviceSession, *,
                 speed_index: int = 10,
                 frame_id: int = 0x123,
                 data: bytes = bytes.fromhex("DEADBEEF"),
                 repeat: int = 3,
                 timeout: float = 2.0,
                 terminator: bool = True) -> SelftestReport:
    """Drive the full loopback scenario over an open session.

    Closes both channels, forces both gateways OFF, (re)configures
    speed + terminator, opens both, transmits ``repeat`` frames on
    CH1, then collects on the shared RX queue until every frame
    echoes back on CH2 or the deadline passes.
    """
    if repeat < 1:
        raise ValueError(f"repeat must be >= 1, got {repeat}")
    for channel in (1, 2):
        if session.channel_state(channel) != ChannelState.CLOSED:
            session.close_channel(channel)
    # Gateway bounce control (round 7): the device gateway state
    # persists across port opens; ON + physical loopback = ~5000 fps
    # software feedback loop that drowns the TX echo. Force both
    # gateways OFF while the channels are closed (latch rule) so
    # exactly the transmitted frames come back on CH2.
    session.fire_commands([
        protocol.cmd_gateway(1, False),
        protocol.cmd_gateway(2, False),
    ])
    for channel in (1, 2):
        # unconditional: terminator=False must actively DISABLE the
        # device resistors -- a guarded set left them latched ON from
        # a previous run (cycle J)
        session.set_terminator(channel, terminator)
        session.set_speed(channel, speed_index)
    session.open_channel(1)
    session.open_channel(2)

    # drain stale RX before the run so matches belong to this test;
    # the deadline bounds a continuous stream (foreign traffic, a
    # bounce the gateway-off has not caught yet) -- the old unbounded
    # loop spun forever on a busy bus (cycle J)
    drain_end = time.monotonic() + timeout
    while time.monotonic() < drain_end:
        if session.receive(timeout=0.01) is None:
            break

    tx = CanFrame(channel=1, frame_id=frame_id, data=data)
    sent = 0
    for _ in range(repeat):
        session.send(tx)
        sent += 1

    deadline = time.monotonic() + timeout
    matched = 0
    while matched < repeat and time.monotonic() < deadline:
        frame = session.receive(timeout=_POLL)
        if frame is None:
            continue
        if (frame.channel == 2 and frame.frame_id == frame_id
                and frame.data == data):
            matched += 1

    diagnostics: list[str] = []
    if matched == 0:
        diagnostics.append(
            "no matching frame on CH2 -- check the loopback cable "
            "(CH1<->CH2), 120 Ohm terminators, and equal bitrates")
    elif matched < repeat:
        diagnostics.append(
            f"only {matched}/{repeat} frames echoed back -- signal "
            "quality or terminators suspect")
    bps1 = session.speed_bps(1)
    bps2 = session.speed_bps(2)
    if bps1 is not None and bps2 is not None and bps1 != bps2:
        diagnostics.append(f"bitrate mismatch: CH1={bps1} CH2={bps2}")

    return SelftestReport(passed=matched == repeat, sent=sent,
                          matched=matched,
                          diagnostics=tuple(diagnostics))
