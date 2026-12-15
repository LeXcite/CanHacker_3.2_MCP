"""Tests for canhacker.models -- domain models (frames, identity, speeds)."""
import pytest
from pydantic import ValidationError

from canhacker.models import (
    DEVICE_FAMILY_NAMES,
    FD_SPEED_BPS,
    FD_DATA_LENGTHS,
    SPEED_BPS,
    CanFrame,
    DeviceIdentity,
    FdSpeedIndex,
    HardwareId,
    SpeedIndex,
)


# ---------------------------------------------------------------- frames

def test_valid_classic_frame():
    f = CanFrame(channel=1, frame_id=0x123, data=b"\x01\x02")
    assert f.channel == 1
    assert f.frame_id == 0x123
    assert f.data == b"\x01\x02"
    assert f.extended_id is False
    assert f.rtr is False
    assert f.fd is False
    assert f.brs is False


def test_valid_extended_frame_29bit():
    f = CanFrame(channel=2, frame_id=0x1ABCDEF0, extended_id=True,
                 data=bytes(8))
    assert f.frame_id == 0x1ABCDEF0


def test_frame_is_immutable():
    f = CanFrame(channel=1, frame_id=0x100)
    with pytest.raises(ValidationError):
        f.channel = 2  # type: ignore[misc]


def test_channel_must_be_1_or_2():
    with pytest.raises(ValidationError):
        CanFrame(channel=0, frame_id=0x100)
    with pytest.raises(ValidationError):
        CanFrame(channel=3, frame_id=0x100)


def test_11bit_id_range_enforced():
    CanFrame(channel=1, frame_id=0x7FF)  # max 11-bit: ok
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x800)


def test_29bit_id_range_enforced():
    CanFrame(channel=1, frame_id=0x1FFF_FFFF, extended_id=True)  # ok
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x2FFF_FFFF, extended_id=True)


def test_negative_frame_id_rejected():
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=-1)


def test_classic_data_max_8_bytes():
    CanFrame(channel=1, frame_id=0x100, data=bytes(8))
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x100, data=bytes(9))


def test_fd_data_lengths():
    for n in FD_DATA_LENGTHS:
        CanFrame(channel=1, frame_id=0x100, data=bytes(n), fd=True)
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x100, data=bytes(10), fd=True)


def test_brs_requires_fd():
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x100, brs=True)


def test_rtr_frame_needs_dlc_and_no_data():
    f = CanFrame(channel=1, frame_id=0x123, rtr=True, dlc=8)
    assert f.dlc == 8
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x123, rtr=True)  # no dlc
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x123, rtr=True, dlc=8,
                 data=b"\x01")  # data on rtr


def test_rtr_dlc_range():
    CanFrame(channel=1, frame_id=0x123, rtr=True, dlc=0)
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x123, rtr=True, dlc=9)


def test_dlc_must_match_data_on_data_frames():
    CanFrame(channel=1, frame_id=0x100, data=b"\x01\x02", dlc=2)
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x100, data=b"\x01\x02", dlc=3)


def test_timestamp_ms_optional_and_non_negative():
    f = CanFrame(channel=1, frame_id=0x100, timestamp_ms=1234)
    assert f.timestamp_ms == 1234
    with pytest.raises(ValidationError):
        CanFrame(channel=1, frame_id=0x100, timestamp_ms=-1)


# --------------------------------------------------------------- speeds

def test_speed_index_bps_map():
    assert SpeedIndex.K500 == 10
    assert SPEED_BPS[SpeedIndex.K500] == 500_000
    assert SPEED_BPS[SpeedIndex.K10] == 10_000
    assert SPEED_BPS[SpeedIndex.M1000] == 1_000_000
    assert len(SPEED_BPS) == 14


def test_fd_speed_index_bps_map():
    assert FdSpeedIndex.FD500K == 0
    assert FdSpeedIndex.FD8M == 5
    assert FD_SPEED_BPS[FdSpeedIndex.FD5M] == 5_000_000
    assert len(FD_SPEED_BPS) == 6


# ------------------------------------------------------------- identity

def test_hardware_id_parse_h01():
    hw = HardwareId.parse("H01")
    assert hw.extensions == 0
    assert hw.family == 1
    assert hw.can_fd is False
    assert hw.family_name == DEVICE_FAMILY_NAMES[1]


def test_hardware_id_parse_fd_device():
    hw = HardwareId.parse("H11")
    assert hw.extensions == 1
    assert hw.can_fd is True
    assert hw.family == 1


def test_hardware_id_parse_ch_p():
    hw = HardwareId.parse("H03")
    assert hw.family == 3
    assert hw.family_name == DEVICE_FAMILY_NAMES[3]


def test_hardware_id_bad_input():
    # parse() is a factory classmethod: it raises plain ValueError
    # (ValidationError subclasses ValueError, so both are covered).
    with pytest.raises(ValueError):
        HardwareId.parse("X01")
    with pytest.raises(ValueError):
        HardwareId.parse("H0")


def test_device_identity():
    ident = DeviceIdentity(
        firmware_version="VB_2020_11_10r",
        serial_number="0000000000000E89",
        hardware=HardwareId.parse("H01"),
        label="pipvisicom_work",
        pass_key="AR09xF3ZoP",
    )
    assert ident.firmware_version == "VB_2020_11_10r"
    assert ident.hardware.can_fd is False
    assert ident.label == "pipvisicom_work"