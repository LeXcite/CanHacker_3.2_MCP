"""Tests for canhacker.transport -- MockTransport and SerialTransport."""
import threading
import time

import pytest
import serial

from canhacker.transport import (
    MockTransport,
    SerialTransport,
    TransportError,
)

# ------------------------------------------------------- MockTransport

def test_mock_default_handler_acks_everything():
    t = MockTransport()
    t.open()
    t.write(b"S1A\r")
    assert t.read(0.1) == b"\r"
    assert t.writes == [b"S1A\r"]


def test_mock_custom_handler():
    def handler(request: bytes) -> bytes:
        if request.startswith(b"V\r"):
            return b"VB_2020_11_10r\r"
        if request.startswith(b"VS\r"):
            return b"S0000000000000E89\r"
        if request.startswith(b"VH\r"):
            return b"H01\r"
        return b""  # silence (latched-device behaviour)

    t = MockTransport(handler=handler)
    t.open()
    t.write(b"V\r")
    assert t.read(0.1) == b"VB_2020_11_10r\r"
    t.write(b"S1A\r")
    assert t.read(0.1) == b""


def test_mock_handler_returning_none_is_silence():
    t = MockTransport(handler=lambda req: None)
    t.open()
    t.write(b"V\r")
    assert t.read(0.1) == b""


def test_mock_records_all_writes():
    t = MockTransport()
    t.open()
    for cmd in (b"V\r", b"VS\r", b"VH\r"):
        t.write(cmd)
    assert t.writes == [b"V\r", b"VS\r", b"VH\r"]


def test_mock_write_before_open_raises():
    t = MockTransport()
    with pytest.raises(TransportError):
        t.write(b"V\r")


def test_mock_close_resets_open_flag():
    t = MockTransport()
    t.open()
    assert t.is_open
    t.close()
    assert not t.is_open


def test_mock_dead_mode_raises():
    t = MockTransport(dead=True)
    t.open()
    with pytest.raises(TransportError):
        t.write(b"V\r")
    with pytest.raises(TransportError):
        t.read(0.1)


def test_mock_open_after_dead_still_records():
    t = MockTransport()
    t.open()
    t.dead = True
    with pytest.raises(TransportError):
        t.write(b"V\r")
    t.dead = False
    t.write(b"V\r")
    assert t.writes == [b"V\r"]


# ------------------------------------------------------ SerialTransport

def _com8_available() -> bool:
    import serial
    try:
        with serial.Serial("COM8", 115200, timeout=0.1):
            return True
    except (serial.SerialException, OSError):
        return False


@pytest.mark.skipif(not _com8_available(), reason="COM8 not present")
def test_serial_transport_smoke():
    t = SerialTransport("COM8", baudrate=115200)
    t.open()
    assert t.is_open
    t.write(b"V\r")
    data = t.read(1.0)
    t.close()
    assert not t.is_open
    assert data.startswith(b"V")  # version string (VB_ old / VG_ new fw)


def test_serial_transport_construct_without_open():
    t = SerialTransport("COM8")
    assert not t.is_open
    with pytest.raises(TransportError):
        t.write(b"V\r")


# --------------------------------------------- error conversion (cycle H)

class _DeadSerial:
    """Fake serial where every operation raises SerialException."""

    is_open = True

    @property
    def in_waiting(self) -> int:
        raise serial.SerialException("dead")

    def read(self, size: int = 1) -> bytes:
        raise serial.SerialException("dead")

    def write(self, data: bytes) -> None:
        raise serial.SerialException("dead")

    def flush(self) -> None:
        raise serial.SerialException("dead")

    def close(self) -> None:
        pass


class _ReadFailSerial:
    """Bytes are pending but read() dies: the drain leaks the error."""

    is_open = True

    @property
    def in_waiting(self) -> int:
        return 64

    def read(self, size: int = 1) -> bytes:
        raise serial.SerialException("dead")

    def write(self, data: bytes) -> None:
        pass

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_serial_write_fails_after_reopen_as_transport_error(monkeypatch):
    """The retry write's SerialException must not leak raw -- the
    session/guard error model speaks TransportError (cycle H LOW)."""
    import canhacker.transport as ct
    monkeypatch.setattr(ct.serial, "Serial", lambda *a, **k: _DeadSerial())
    t = SerialTransport("FAKE", timeout=0.05)
    t.open()
    with pytest.raises(TransportError):
        t.write(b"V\r")


def test_serial_read_failure_raises_transport_error(monkeypatch):
    import canhacker.transport as ct
    monkeypatch.setattr(ct.serial, "Serial",
                        lambda *a, **k: _ReadFailSerial())
    t = SerialTransport("FAKE", timeout=0.05)
    t.open()
    with pytest.raises(TransportError):
        t.read(0.1)


def test_reopen_failure_raises_transport_error(monkeypatch):
    """_reopen's constructor failure (port truly gone) surfaces as
    TransportError instead of a raw SerialException."""
    import canhacker.transport as ct
    calls = {"n": 0}

    def factory(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return _DeadSerial()      # open succeeds, write fails
        raise serial.SerialException("port gone")

    monkeypatch.setattr(ct.serial, "Serial", factory)
    t = SerialTransport("FAKE", timeout=0.05)
    t.open()
    with pytest.raises(TransportError):
        t.write(b"V\r")


def test_open_failure_raises_transport_error(monkeypatch):
    import canhacker.transport as ct

    def factory(*args, **kwargs):
        raise serial.SerialException("no port")

    monkeypatch.setattr(ct.serial, "Serial", factory)
    t = SerialTransport("FAKE")
    with pytest.raises(TransportError):
        t.open()


# ------------------------------------------------------ flood / hard cap

class _FloodSerial:
    """Fake serial whose RX buffer never empties.

    A continuous stream (the gateway bounce echoed ~5000 fps on the
    physical loopback) keeps ``in_waiting`` positive forever -- the
    shape that hung the old per-chunk deadline extension.
    """

    is_open = True

    @property
    def in_waiting(self) -> int:
        return 64

    def read(self, size: int = 1) -> bytes:
        return b"\xAA" * size

    def write(self, data: bytes) -> None:
        pass

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


def _flood_transport(monkeypatch, timeout: float = 0.05) -> SerialTransport:
    import canhacker.transport as ct
    monkeypatch.setattr(ct.serial, "Serial",
                        lambda *a, **k: _FloodSerial())
    t = SerialTransport("FAKE", timeout=timeout)
    t.open()
    return t


def test_serial_read_flood_does_not_hang(monkeypatch):
    # round 6: every received chunk extended the drain deadline by a
    # quiet period, so a continuous stream never let read() return.
    t = _flood_transport(monkeypatch)
    done = threading.Event()
    box: list = []

    def run():
        box.append(t.read(0.3))
        done.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert done.wait(2.0), "read() hangs under a continuous stream"
    assert box and box[0]  # the flood bytes were harvested
    t.close()


def test_serial_read_deadline_caps_drain(monkeypatch):
    # ``deadline`` (absolute monotonic time) caps the TOTAL drain even
    # though the quiet-period extension would keep pushing it out.
    t = _flood_transport(monkeypatch, timeout=5.0)
    start = time.monotonic()
    data = t.read(5.0, deadline=start + 0.2)
    elapsed = time.monotonic() - start
    assert data
    assert elapsed < 1.0, f"deadline not honoured: {elapsed:.2f}s"
    t.close()