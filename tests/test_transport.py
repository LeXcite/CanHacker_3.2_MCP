"""Tests for canhacker.transport -- MockTransport and SerialTransport."""
import pytest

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