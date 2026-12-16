"""Tests for canhacker.parser -- device response / RX line parsing.

The device answers with:
  - lone CR            -> success ack
  - "Y"                -> state-toggle ack (semantics TBD, probes 8/9)
  - version/serial/hardware strings (V/VS/VH responses)
  - RX frames in the same wire format as TX, plus a 4-digit ms timestamp.
"""
import pytest
from pydantic import ValidationError

from canhacker.models import CanFrame
from canhacker.parser import ResponseKind, parse_response

# --------------------------------------------------------------- acks

def test_lone_cr_is_ok():
    assert parse_response(b"\r").kind == ResponseKind.OK
    assert parse_response(b"").kind == ResponseKind.OK
    assert parse_response("\r").kind == ResponseKind.OK


def test_yes_is_yes():
    r = parse_response(b"Y")
    assert r.kind == ResponseKind.YES


# ----------------------------------------------------------- identity

def test_version_response():
    # live device answer (no trailing CR -- firmware quirk, probe18)
    r = parse_response(b"VB_2020_11_10r")
    assert r.kind == ResponseKind.VERSION
    assert r.text == "VB_2020_11_10r"
    # spec example (2-channel device, with CR)
    r2 = parse_response(b"VG_01_12_2021\r")
    assert r2.kind == ResponseKind.VERSION
    assert r2.text == "VG_01_12_2021"


def test_serial_response_with_and_without_s_prefix():
    # live device: S + 16 hex digits
    r = parse_response(b"S0000000000000E89\r")
    assert r.kind == ResponseKind.SERIAL
    assert r.text == "0000000000000E89"
    # spec example: bare 16 hex digits
    r2 = parse_response(b"0123456789ABCDEF\r")
    assert r2.kind == ResponseKind.SERIAL
    assert r2.text == "0123456789ABCDEF"


def test_hardware_response():
    r = parse_response(b"H01\r")
    assert r.kind == ResponseKind.HARDWARE
    assert r.hardware is not None
    assert r.hardware.extensions == 0
    assert r.hardware.family == 1
    assert r.hardware.can_fd is False


# ---------------------------------------------------------- rx frames

def test_rx_classic_11bit():
    # t + c(2) + id(123) + l(1) + dd(00) + ts(0042)
    r = parse_response(b"t21231000042\r")
    assert r.kind == ResponseKind.RX_FRAME
    f = r.frame
    assert f is not None
    assert f.channel == 2
    assert f.frame_id == 0x123
    assert f.data == b"\x00"
    assert f.extended_id is False
    assert f.timestamp_ms == 0x42


def test_rx_classic_29bit():
    # T + c(2) + id(1ABCDEF0) + l(2) + dd(AABB) + ts(0007)
    r = parse_response(b"T21ABCDEF02AABB0007\r")
    assert r.kind == ResponseKind.RX_FRAME
    f = r.frame
    assert f is not None
    assert f.channel == 2
    assert f.frame_id == 0x1ABCDEF0
    assert f.extended_id is True
    assert f.data == b"\xAA\xBB"
    assert f.timestamp_ms == 7


def test_rx_rtr_11bit():
    # r + c(1) + id(123) + l(0) + ts(0042) -- no data field
    r = parse_response(b"r112300042\r")
    assert r.kind == ResponseKind.RX_FRAME
    f = r.frame
    assert f is not None
    assert f.rtr is True
    assert f.dlc == 0
    assert f.timestamp_ms == 0x42


def test_rx_rtr_29bit():
    r = parse_response(b"R21ABCDEF080099\r")
    f = r.frame
    assert f is not None
    assert f.rtr is True
    assert f.extended_id is True
    assert f.dlc == 8
    assert f.timestamp_ms == 0x99


def test_rx_fd_with_length_code():
    # d + c(1) + id(123) + l(9 -> 12 bytes) + 24 hex chars + ts(0123)
    data_hex = "AABBCCDDEEFF" + "00112233" + "4455"  # 24 chars = 12 bytes
    line = "d11239" + data_hex + "0123"
    r = parse_response(line.encode() + b"\r")
    f = r.frame
    assert f is not None
    assert f.fd is True
    assert f.brs is False
    assert len(f.data) == 12
    assert f.timestamp_ms == 0x123


def test_rx_fd_brs_29bit():
    # B + c(2) + id(000007FF) + l(A -> 16 bytes) + 32 hex chars + ts
    line = "B2000007FFA" + "00" * 16 + "4321"
    r = parse_response(line.encode())
    f = r.frame
    assert f is not None
    assert f.fd is True
    assert f.brs is True
    assert f.extended_id is True
    assert f.frame_id == 0x7FF
    assert len(f.data) == 16
    assert f.timestamp_ms == 0x4321


def test_rx_frame_equality_with_model():
    r = parse_response(b"t11231000042\r")
    expected = CanFrame(channel=1, frame_id=0x123, data=b"\x00",
                        timestamp_ms=0x42)
    assert r.frame == expected


def test_rx_timestamp_is_hex_milliseconds():
    # fw 2.2.8.67 streams the RX timestamp as 4 HEX digits (spec "tttt";
    # every RX field is HEX). The live loopback frame t21234DEADBEEF69DA
    # carries 0x69DA = 27100 ms. A decimal-only parser raised ValueError
    # on the A-F digits and crashed the whole self-test send() drain.
    r = parse_response(b"t21234DEADBEEF69DA\r")
    assert r.kind == ResponseKind.RX_FRAME
    f = r.frame
    assert f is not None
    assert f.channel == 2
    assert f.frame_id == 0x123
    assert f.data == bytes.fromhex("DEADBEEF")
    assert f.timestamp_ms == 0x69DA


# -------------------------------------------------------- error paths

def test_malformed_frame_line_raises():
    with pytest.raises(ValueError):
        parse_response(b"t2123")  # truncated: no l/dd/ts
    with pytest.raises(ValueError):
        parse_response(b"t1XYZ100000")  # non-hex id


def test_unknown_text_is_unknown():
    r = parse_response(b"HELLO WORLD\r")
    assert r.kind == ResponseKind.UNKNOWN
    assert r.text == "HELLO WORLD"


def test_parsed_response_is_immutable():
    r = parse_response(b"Y")
    with pytest.raises(ValidationError):
        r.kind = ResponseKind.OK  # type: ignore[misc]