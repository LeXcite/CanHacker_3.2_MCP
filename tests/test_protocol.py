"""Tests for canhacker.protocol -- text protocol command builders.

Spec source: docs/reference/text-protocol-ru.txt (CAN-Hacker protocol,
2021-12). Every builder returns the exact wire bytes including CRLF.
"""
import pytest

from canhacker.models import CanFrame, FdSpeedIndex, SpeedIndex
from canhacker.protocol import (
    cmd_close,
    cmd_filter_id,
    cmd_filter_mask,
    cmd_filter_off,
    cmd_gateway,
    cmd_gw_filter_disable,
    cmd_gw_filter_enable,
    cmd_gw_filter_id,
    cmd_gw_filter_mask,
    cmd_hardware_id,
    cmd_label,
    cmd_listen,
    cmd_listen_fd,
    cmd_open,
    cmd_open_fd,
    cmd_pass,
    cmd_send,
    cmd_serial,
    cmd_set_fd_speed,
    cmd_set_fd_speed_custom,
    cmd_set_speed,
    cmd_set_speed_custom,
    cmd_terminator,
    cmd_version,
    dlc_to_char,
)

# ----------------------------------------------------------- identity

def test_identity_commands():
    assert cmd_version() == b"V\r"
    assert cmd_serial() == b"VS\r"
    assert cmd_hardware_id() == b"VH\r"


def test_registration_commands():
    # probe-discovered (not in the 2021-12 spec): L -> label, P -> pass
    assert cmd_label() == b"L\r"
    assert cmd_pass() == b"P\r"


# -------------------------------------------------------------- speeds

def test_set_speed_uses_index_char():
    # "S1A" = channel 1, index A (10) = 500 kbit/s -- the spec's example.
    assert cmd_set_speed(1, SpeedIndex.K500) == b"S1A\r"
    assert cmd_set_speed(2, SpeedIndex.K125) == b"S27\r"
    assert cmd_set_speed(1, SpeedIndex.K10) == b"S10\r"


def test_set_speed_rejects_bad_channel_or_index():
    with pytest.raises(ValueError):
        cmd_set_speed(3, SpeedIndex.K500)
    with pytest.raises(ValueError):
        cmd_set_speed(0, SpeedIndex.K500)
    with pytest.raises(ValueError):
        cmd_set_speed(1, 14)  # out of 0..13


def test_set_speed_custom():
    # SF + c + ppp(3 hex) + qq(2 hex) + tt(2 hex)
    assert (cmd_set_speed_custom(1, 0x123, 0x2A, 0x1F)
            == b"SF11232A1F\r")
    with pytest.raises(ValueError):
        cmd_set_speed_custom(1, 0x1_0000, 0, 0)  # prescaler > 3 hex
    with pytest.raises(ValueError):
        cmd_set_speed_custom(1, 0, 0x100, 0)     # tq1 > 2 hex


def test_set_fd_speed():
    # "!S14" = channel 1, index 4 = 5000 kbit/s -- the spec's example.
    assert cmd_set_fd_speed(1, FdSpeedIndex.FD5M) == b"!S14\r"
    assert cmd_set_fd_speed(2, FdSpeedIndex.FD500K) == b"!S20\r"
    with pytest.raises(ValueError):
        cmd_set_fd_speed(1, 6)


def test_set_fd_speed_custom():
    assert (cmd_set_fd_speed_custom(2, 0x0AB, 0x01, 0x02)
            == b"!SF20AB0102\r")


# ---------------------------------------------------------- terminator

def test_terminator():
    # "Ucm": m = 0 off / 1 on
    assert cmd_terminator(1, True) == b"U11\r"
    assert cmd_terminator(2, False) == b"U20\r"


# ------------------------------------------------------------- channels

def test_open_close_listen():
    assert cmd_open(1) == b"O10\r"          # normal
    assert cmd_open(2, listen=True) == b"O21\r"  # silent
    assert cmd_open(1, listen=False) == b"O10\r"
    assert cmd_listen(1) == b"L1\r"
    assert cmd_close(2) == b"C2\r"
    with pytest.raises(ValueError):
        cmd_open(3)


def test_open_fd():
    # "!Oclb": !O101 = ch1 normal with BRS -- the spec's example.
    assert cmd_open_fd(1, listen=False, brs=True) == b"!O101\r"
    assert cmd_open_fd(2, listen=True, brs=False) == b"!O210\r"
    assert cmd_listen_fd(1, brs=True) == b"!L11\r"
    assert cmd_listen_fd(2) == b"!L20\r"


# ------------------------------------------------------------- filters

def test_filter_id_and_mask():
    # "Fiit12345678": F + ii(2 hex) + t + value(8 hex)
    assert cmd_filter_id(0x00, 0, 0x123) == b"F00000000123\r"
    # f + 0E + 1 + 1FFFFFFF  (0x1FFFFFFF = eight hex digits)
    assert cmd_filter_mask(0x0E, 1, 0x1FFF_FFFF) == b"f0E11FFFFFFF\r"
    with pytest.raises(ValueError):
        cmd_filter_id(0x100, 0, 0)  # index > 2 hex
    with pytest.raises(ValueError):
        cmd_filter_id(0, 2, 0)      # bad type


def test_filter_off():
    # "FRii"
    assert cmd_filter_off(0x0E) == b"FR0E\r"
    assert cmd_filter_off(0x00) == b"FR00\r"


# ------------------------------------------------------------ gateway

def test_gateway_on_off_with_rule():
    assert cmd_gateway(1, True) == b"G11\r"
    assert cmd_gateway(2, False) == b"G20\r"
    assert cmd_gateway(1, True, rule=0) == b"G110\r"
    assert cmd_gateway(2, True, rule=1) == b"G211\r"
    with pytest.raises(ValueError):
        cmd_gateway(1, True, rule=2)


def test_gateway_filters():
    # gF + c + ii + value(8 hex); gf = mask; gS = enable; gR = disable
    # gF + 1 + 03 + 00000456
    assert cmd_gw_filter_id(1, 0x03, 0x456) == b"gF10300000456\r"
    # gf + 2 + 0F + 000007FF
    assert cmd_gw_filter_mask(2, 0x0F, 0x7FF) == b"gf20F000007FF\r"
    assert cmd_gw_filter_enable(1, 0x03, 0) == b"gS1030\r"
    assert cmd_gw_filter_disable(2, 0x0F) == b"gR20F\r"


# -------------------------------------------------------------- send

def test_dlc_to_char():
    assert dlc_to_char(0) == "0"
    assert dlc_to_char(8) == "8"
    assert dlc_to_char(12) == "9"
    assert dlc_to_char(16) == "A"
    assert dlc_to_char(20) == "B"
    assert dlc_to_char(24) == "C"
    assert dlc_to_char(32) == "D"
    assert dlc_to_char(48) == "E"
    assert dlc_to_char(64) == "F"
    with pytest.raises(ValueError):
        dlc_to_char(10)  # not a legal FD length


def test_send_classic_11bit():
    # "tсiiildd": t + 1 + 123 + 2 + 0102
    f = CanFrame(channel=1, frame_id=0x123, data=b"\x01\x02")
    assert cmd_send(f) == b"t112320102\r"


def test_send_classic_11bit_empty():
    f = CanFrame(channel=2, frame_id=0x000, data=b"")
    assert cmd_send(f) == b"t20000\r"


def test_send_classic_29bit():
    # "Tсiiiiiiiildd"
    f = CanFrame(channel=1, frame_id=0x1ABCDEF0, extended_id=True,
                 data=b"\xDE\xAD")
    assert cmd_send(f) == b"T11ABCDEF02DEAD\r"


def test_send_rtr():
    # "tRсiiil" -- RTR carries dlc, no payload
    f = CanFrame(channel=1, frame_id=0x123, rtr=True, dlc=8)
    assert cmd_send(f) == b"tR11238\r"
    f29 = CanFrame(channel=2, frame_id=0x1ABCDEF0, extended_id=True,
                   rtr=True, dlc=0)
    assert cmd_send(f29) == b"TR21ABCDEF00\r"


def test_send_rtr_without_dlc_raises():
    """The CanFrame validator guarantees dlc for RTR frames; the guard
    fires when a frame bypasses validation (model_construct). An
    explicit raise survives `python -O`, an assert does not (cycle H)."""
    frame = CanFrame.model_construct(
        channel=1, frame_id=0x123, data=b"", extended_id=False,
        rtr=True, dlc=None, timestamp_ms=None)
    with pytest.raises(ValueError, match="dlc"):
        cmd_send(frame)


def test_send_fd():
    # "dсiiildd" with FD length code: 12 bytes -> '9'
    f = CanFrame(channel=1, frame_id=0x123, data=bytes(12), fd=True)
    assert cmd_send(f) == b"d11239" + b"00" * 12 + b"\r"


def test_send_fd_29bit_brs():
    # "Bсiiiiiiiildd"
    f = CanFrame(channel=1, frame_id=0x1ABCDEF0, extended_id=True,
                 data=bytes(64), fd=True, brs=True)
    assert cmd_send(f) == b"B11ABCDEF0F" + b"00" * 64 + b"\r"


def test_send_dlc_matches_data():
    f = CanFrame(channel=1, frame_id=0x123, data=b"\x01\x02\x03")
    assert cmd_send(f) == b"t11233010203\r"