"""Self-test tests (P3.7): loopback pass/fail via mock transport."""
from __future__ import annotations

from canhacker.device import DeviceSession
from canhacker.selftest import run_loopback
from canhacker.transport import MockTransport
from tests.test_device_session import ID, connected_session, identity_handler


def loopback_echo(request: bytes):
    """Device simulation: TX on CH1 echoes back as an RX line on CH2."""
    if request in ID:
        return ID[request]
    if request.startswith(b"t1") and request.endswith(b"\r"):
        body = request[1:-1]              # channel+id+dlc+data
        return b"t2" + body[1:] + b"0000\r"  # same frame on CH2 + ts
    return b"\r"


def test_selftest_passes_with_loopback_echo():
    s = connected_session(handler=loopback_echo)
    report = run_loopback(s, speed_index=10, repeat=3, timeout=0.5)
    assert report.passed is True
    assert report.sent == 3
    assert report.matched == 3
    assert report.diagnostics == ()
    s.close()


def test_selftest_fails_without_echo():
    s = connected_session(handler=identity_handler())  # silent t
    report = run_loopback(s, repeat=2, timeout=0.3)
    assert report.passed is False
    assert report.sent == 2
    assert report.matched == 0
    assert any("loopback" in d for d in report.diagnostics)
    s.close()


def test_selftest_partial_echo_reports_quality():
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        if request.startswith(b"t1") and request.endswith(b"\r"):
            # echo every other frame
            handler.count += 1
            if handler.count % 2 == 1:
                body = request[1:-1]
                return b"t2" + body[1:] + b"0000\r"
            return b"\r"
        return b"\r"

    handler.count = 0
    s = connected_session(handler=handler)
    report = run_loopback(s, repeat=4, timeout=0.5)
    assert report.passed is False
    assert report.matched == 2
    assert any("2/4" in d for d in report.diagnostics)
    s.close()


def test_selftest_reconfigures_open_channels():
    # channels already open with a different speed: self-test must
    # close, reconfigure, and reopen them
    s = connected_session(handler=loopback_echo)
    s.set_speed(1, 6)   # 100k -- wrong for the test
    s.open_channel(1)
    report = run_loopback(s, speed_index=10, repeat=1, timeout=0.5)
    assert report.passed is True
    assert s.speed_bps(1) == 500_000
    s.close()


def test_selftest_forces_gateway_off():
    # round 7: the gateway state persists across port opens; ON +
    # physical loopback = ~5000 fps software feedback loop that
    # drowns the echo. The self-test must force both channels'
    # gateways OFF before open (latch rule) so exactly the TX frames
    # come back on CH2.
    t = MockTransport(handler=loopback_echo)
    s = DeviceSession(t)
    s.connect(timeout=0.5)
    report = run_loopback(s, repeat=1, timeout=0.5)
    assert report.passed is True
    batch = b"".join(t.writes)
    assert b"G10\r" in batch
    assert b"G20\r" in batch
    # gateway-off precedes the opens (config after O/L is ignored);
    # open commands carry the listen flag: O10 = ch1 normal, O20 = ch2
    assert batch.index(b"G10\r") < batch.index(b"O10\r")
    assert batch.index(b"G20\r") < batch.index(b"O20\r")
    s.close()


def test_selftest_terminator_set_both_ways():
    """terminator=False must actively turn the device terminators
    OFF -- the old `if terminator:` guard left them latched from a
    previous run (cycle J)."""
    t = MockTransport(handler=loopback_echo)
    s = DeviceSession(t)
    s.connect(timeout=0.5)
    run_loopback(s, repeat=1, timeout=0.3, terminator=False)
    batch = b"".join(t.writes)
    assert b"U10\r" in batch
    assert b"U20\r" in batch
    s.close()


def test_selftest_drain_deadline_bounds_busy_bus():
    """A continuous stream (gateway bounce, foreign traffic) used to
    spin the stale-RX drain forever; the drain now gets the same
    budget as the collect phase (cycle J)."""
    import threading

    class _BusyTransport(MockTransport):
        """Once armed, EVERY read is an ack+RX chunk: the stale-RX
        drain never sees a quiet poll (pure ack lines ended it)."""

        armed = False

        def read(self, timeout: float = 1.0,
                 deadline: float | None = None) -> bytes:
            if self.armed:
                # valid RX line: t2 + id 123 + dlc 4 + DEADBEEF + ts
                return b"\rt21234DEADBEEF0000\r"
            return super().read(timeout, deadline)

    t = _BusyTransport(handler=loopback_echo)
    s = DeviceSession(t)
    s.connect(timeout=0.5)
    t.armed = True
    done = threading.Event()

    def run():
        run_loopback(s, repeat=1, timeout=0.2)
        done.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert done.wait(2.0), "drain loop never ends on a continuous stream"
    s.close()
