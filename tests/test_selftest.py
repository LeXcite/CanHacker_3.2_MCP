"""Self-test tests (P3.7): loopback pass/fail via mock transport."""
from __future__ import annotations

from tests.test_device_session import ID, connected_session, identity_handler

from canhacker.selftest import run_loopback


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
