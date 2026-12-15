"""Tests for canhacker.traces -- TEXT v2/v3 trace reader/writer + .cmt.

Golden files (read-only user archive, copied into tests/fixtures/):
  - ecumaster_wakeup_v3.trc      (v3 header WITH device line)
  - audi_a3_ignition_off_v3.trc  (v3 header WITHOUT device line,
                                  padded data fields, dlc < 8 rows)
  - mqb_comments.cmt             (HEXID=label comment map, UTF-8)
"""
from pathlib import Path

import pytest

from canhacker.traces import (
    Trace,
    read_comments,
    read_trace,
    write_trace,
)

FIXTURES = Path(__file__).parent / "fixtures"
ECUMASTER = FIXTURES / "ecumaster_wakeup_v3.trc"
AUDI = FIXTURES / "audi_a3_ignition_off_v3.trc"
CMT = FIXTURES / "mqb_comments.cmt"


# ---------------------------------------------------------------- header

def test_v3_header_parse():
    trace = read_trace(ECUMASTER)
    header = trace.header
    assert header.format == "TEXT"
    assert header.version == 3
    assert header.bit_width == 64
    assert header.extra_field == 0
    assert header.row_count == 5857
    assert header.time_ms == 9655
    assert header.start_time == "00:00:09.655"


def test_v2_header_parse(tmp_path):
    path = tmp_path / "v2.trc"
    path.write_bytes(
        b"@ TEXT @ 2 @ 32 @ 1 @ 3 @ 1234 @ 00:00:01.234 @\r"
        b"# GUID # Device # COM1 # 00 # ch1,ch2 # AA,BB #\r"
        b"1,000000\t1\t0004\t123\t8\t00 00 00 00 00 00 00 00\t"
        b"00000000\t        \t\r"
    )
    trace = read_trace(path)
    assert trace.header.version == 2
    assert trace.header.extra_field == 1
    assert trace.header.bit_width == 32
    assert trace.header.row_count == 3


def test_device_lines():
    with_device = read_trace(ECUMASTER)
    assert with_device.header.device_lines == ("# $LocalTime=20:42:17.420",)
    without = read_trace(AUDI)
    assert without.header.device_lines == ()


def test_missing_header_raises(tmp_path):
    path = tmp_path / "bad.trc"
    path.write_bytes(b"1,000000\t1\t0004\t123\t8\t00\r")
    with pytest.raises(ValueError):
        read_trace(path)


# ------------------------------------------------------------------ rows

def test_row_count_matches_header():
    trace = read_trace(ECUMASTER)
    assert len(trace.rows) == trace.header.row_count
    audi = read_trace(AUDI)
    assert len(audi.rows) == audi.header.row_count


def test_first_audi_row():
    trace = read_trace(AUDI)
    row = trace.rows[0]
    assert row.timestamp_raw == "56,824451"
    assert row.timestamp_s == pytest.approx(56.824451)
    assert row.channel == 1
    assert row.flags == 0x0004
    assert row.frame_id == 0x0B2
    assert row.dlc == 8
    assert row.data == bytes.fromhex("0000000000000000")
    assert row.crc == 0
    assert row.ascii_field == "        "
    assert row.comment == ""


def test_flags_properties():
    trace = read_trace(AUDI)
    row = trace.rows[0]
    assert row.is_can is True
    assert row.is_rtr is False
    assert row.is_extended is False
    assert row.is_error is False
    assert row.is_brs is False


def test_padded_data_field_with_dlc_below_8():
    # "83 74 00 01            " -- space-padded to 8-byte width
    trace = read_trace(AUDI)
    row = trace.rows[1]
    assert row.dlc == 4
    assert row.data == bytes.fromhex("83740001")
    assert row.ascii_field == " t      "


def test_ecumaster_row():
    trace = read_trace(ECUMASTER)
    row = trace.rows[0]
    assert row.timestamp_raw == "20,293000"
    assert row.timestamp_s == pytest.approx(20.293)
    assert row.channel == 2
    assert row.frame_id == 0x664
    assert row.data == bytes.fromhex("01D8000000002000")


def test_timestamp_parsing_variants():
    trace = read_trace(ECUMASTER)
    # comma decimal separator, 6-digit fraction
    assert trace.rows[0].timestamp_s == pytest.approx(20.293)
    # whole seconds without fraction
    from canhacker.traces import _parse_timestamp
    assert _parse_timestamp("5,000000") == pytest.approx(5.0)
    assert _parse_timestamp("0") == pytest.approx(0.0)


# ------------------------------------------------------------------ cmt

def test_read_comments():
    comments = read_comments(CMT)
    assert comments == {
        0x12D: "6-7 Обороты",
        0x391: "1 - EngineCoolantTemp",
    }


# -------------------------------------------------------------- writer

@pytest.mark.parametrize("name", ["ecumaster_wakeup_v3.trc",
                                  "audi_a3_ignition_off_v3.trc"])
def test_round_trip_is_byte_stable(name):
    path = FIXTURES / name
    original = path.read_bytes()
    trace = read_trace(path)
    out = path.parent / f"out_{name}"
    write_trace(trace, out)
    assert out.read_bytes() == original
    out.unlink()


def test_writer_header_format(tmp_path):
    path = tmp_path / "h.trc"
    path.write_bytes(
        b"@ TEXT @ 2 @ 32 @ 1 @ 1 @ 1000 @ 00:00:01.000 @\r"
        b"1,000000\t1\t0004\t7FF\t2\tAA BB\t00000000\tAB      \tcomment\r"
    )
    trace = read_trace(path)
    out = tmp_path / "out.trc"
    write_trace(trace, out)
    text = out.read_bytes()
    assert text.startswith(b"@ TEXT @ 2 @ 32 @ 1 @ 1 @ 1000 @ "
                           b"00:00:01.000 @\r")
    assert b"\tcomment\r" in text


def test_row_is_immutable():
    trace = read_trace(AUDI)
    row = trace.rows[0]
    with pytest.raises(Exception):
        row.channel = 2  # type: ignore[misc]


def test_trace_model_types():
    trace = read_trace(AUDI)
    assert isinstance(trace, Trace)
    assert all(row.channel in (1, 2) for row in trace.rows[:100])