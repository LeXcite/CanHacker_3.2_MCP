"""Tests for canhacker.traces -- TEXT v2/v3 trace reader/writer + .cmt.

Golden files (read-only user archive, copied into tests/fixtures/):
  - ecumaster_wakeup_v3.trc      (v3 header WITH device line)
  - audi_a3_ignition_off_v3.trc  (v3 header WITHOUT device line,
                                  padded data fields, dlc < 8 rows)
  - mqb_comments.cmt             (HEXID=label comment map, UTF-8)
"""
from pathlib import Path

import pytest
from pydantic import ValidationError

from canhacker.traces import (
    Trace,
    TraceRow,
    filter_rows,
    frames_to_trace,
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
    with pytest.raises(ValidationError):
        row.channel = 2  # type: ignore[misc]


def test_trace_model_types():
    trace = read_trace(AUDI)
    assert isinstance(trace, Trace)
    assert all(row.channel in (1, 2) for row in trace.rows[:100])


# ------------------------------------------------------------- filter_rows

def make_row(timestamp_s: float, channel: int, frame_id: int, *,
             data: bytes = b"\x00", comment: str = "",
             ascii_field: str = "") -> TraceRow:
    ms = round(timestamp_s * 1000)
    return TraceRow(
        timestamp_raw=f"{ms // 1000},{ms % 1000:03d}000",
        timestamp_s=timestamp_s,
        channel=channel,
        flags=0x0004,
        frame_id=frame_id,
        dlc=len(data),
        data=data,
        crc=0,
        ascii_field=ascii_field,
        comment=comment,
    )


def sample_rows() -> tuple[TraceRow, ...]:
    return (
        make_row(1.0, 1, 0x100, comment="engine speed"),
        make_row(2.0, 2, 0x200, comment="gearbox"),
        make_row(3.0, 1, 0x100, ascii_field="ABC"),
        make_row(4.5, 2, 0x300),
    )


def test_filter_rows_by_ids():
    rows = sample_rows()
    result = filter_rows(rows, ids=[0x100])
    assert len(result) == 2
    assert all(row.frame_id == 0x100 for row in result)


def test_filter_rows_by_channels():
    result = filter_rows(sample_rows(), channels=[2])
    assert len(result) == 2
    assert all(row.channel == 2 for row in result)


def test_filter_rows_by_time_range():
    result = filter_rows(sample_rows(), start_s=1.5, end_s=4.0)
    assert [row.timestamp_s for row in result] == [2.0, 3.0]


def test_filter_rows_by_text_matches_comment_and_ascii():
    # comment match
    result = filter_rows(sample_rows(), text="engine")
    assert len(result) == 1
    assert result[0].comment == "engine speed"
    # case-insensitive ascii match
    result = filter_rows(sample_rows(), text="abc")
    assert len(result) == 1
    assert result[0].ascii_field == "ABC"


def test_filter_rows_combined_and_limit():
    result = filter_rows(sample_rows(), channels=[1], ids=[0x100],
                         limit=1)
    assert len(result) == 1
    assert result[0].timestamp_s == 1.0


def test_filter_rows_no_match_returns_empty():
    assert filter_rows(sample_rows(), ids=[0x7FF]) == ()


# --------------------------------------------------------- frames_to_trace

def test_frames_to_trace_maps_fields():
    from canhacker.models import CanFrame
    frame = CanFrame(channel=1, frame_id=0x123, data=b"\x01t",
                     timestamp_ms=293)
    trace = frames_to_trace([frame])
    assert isinstance(trace, Trace)
    assert trace.header.version == 3
    assert trace.header.row_count == 1
    row = trace.rows[0]
    assert row.timestamp_raw == "0,293000"
    assert row.timestamp_s == 0.293
    assert row.channel == 1
    assert row.flags == 0x0004
    assert row.frame_id == 0x123
    assert row.dlc == 2
    assert row.data == b"\x01t"
    assert row.comment == ""


def test_frames_to_trace_ascii_padding_rule():
    # printable ASCII passes through; anything else becomes a space;
    # field padded to 8 characters (golden-file convention)
    from canhacker.models import CanFrame
    frame = CanFrame(channel=1, frame_id=0x83,
                     data=bytes([0x83, 0x74, 0x00, 0x01]),
                     timestamp_ms=0)
    trace = frames_to_trace([frame])
    assert trace.rows[0].ascii_field == " t      "


def test_frames_to_trace_flag_bits():
    from canhacker.models import CanFrame
    ext = CanFrame(channel=1, frame_id=0x1ABCDEF0, extended_id=True,
                   data=b"", dlc=0, timestamp_ms=0)
    rtr = CanFrame(channel=1, frame_id=0x456, rtr=True, dlc=4,
                   timestamp_ms=0)
    trace = frames_to_trace([ext, rtr])
    assert trace.rows[0].flags & 0x0001  # 29-bit
    assert trace.rows[1].flags & 0x0008  # RTR


def test_frames_to_trace_header_time():
    from canhacker.models import CanFrame
    frames = [
        CanFrame(channel=1, frame_id=0x1, timestamp_ms=0),
        CanFrame(channel=1, frame_id=0x2, timestamp_ms=9655),
    ]
    trace = frames_to_trace(frames)
    assert trace.header.time_ms == 9655
    assert trace.header.start_time == "00:00:09.655"


def test_frames_to_trace_empty():
    trace = frames_to_trace([])
    assert trace.rows == ()
    assert trace.header.row_count == 0


def test_frames_to_trace_round_trip(tmp_path):
    from canhacker.models import CanFrame
    frames = [
        CanFrame(channel=1, frame_id=0x123, data=b"\x01\x02",
                 timestamp_ms=1000),
        CanFrame(channel=2, frame_id=0x1ABCDEF0, extended_id=True,
                 data=b"", dlc=0, timestamp_ms=2500),
    ]
    trace = frames_to_trace(frames, device_lines=("# test",))
    path = tmp_path / "rt.trc"
    write_trace(trace, path)
    back = read_trace(path)
    assert back.header.device_lines == ("# test",)
    assert len(back.rows) == 2
    assert back.rows[0].frame_id == 0x123
    assert back.rows[0].data == b"\x01\x02"
    assert back.rows[0].timestamp_s == 1.0
    assert back.rows[1].frame_id == 0x1ABCDEF0
    assert back.rows[1].flags & 0x0001


def test_rtr_row_with_empty_data_reads_back(tmp_path):
    # RTR rows carry no payload: dlc may exceed len(data)
    path = tmp_path / "rtr.trc"
    path.write_bytes(
        b"@ TEXT @ 3 @ 32 @ 0 @ 1 @ 100 @ 00:00:00.100 @\r"
        b"0,100000\t1\t000C\t456\t4\t       \t00000000\t        \t\r"
    )
    trace = read_trace(path)
    row = trace.rows[0]
    assert row.is_rtr is True
    assert row.dlc == 4
    assert row.data == b""


# ---------------------------------------------------------------- cache

def test_read_trace_caches_by_identity(tmp_path):
    """Cycle H decision: repeated reads of an unchanged file reuse the
    parsed Trace -- golden files are MBs and trace_query/read hammer
    the same path in one session."""
    path = tmp_path / "cache_a.trc"
    path.write_bytes(ECUMASTER.read_bytes())
    first = read_trace(path)
    second = read_trace(path)
    assert first is second


def test_cache_invalidates_when_file_changes(tmp_path):
    path = tmp_path / "cache_b.trc"
    path.write_bytes(ECUMASTER.read_bytes())
    first = read_trace(path)
    assert first is read_trace(path)
    # different content (and size) -> the cache must miss
    path.write_bytes(
        b"@ TEXT @ 2 @ 32 @ 1 @ 1 @ 1 @ 00:00:00.001 @\r"
        b"0,000000\t1\t0004\t321\t8\t00 00 00 00 00 00 00 00\t"
        b"00000000\t        \t\r"
    )
    second = read_trace(path)
    assert second is not first
    assert second.header.row_count == 1


def test_write_trace_invalidates_the_cache(tmp_path):
    """write_trace then read_trace must see the new bytes even when
    mtime/size collide (same-content rewrite, fast loop)."""
    path = tmp_path / "cache_c.trc"
    path.write_bytes(ECUMASTER.read_bytes())
    before = read_trace(path)
    write_trace(before, path)        # same content, new write
    after = read_trace(path)
    assert after.rows == before.rows  # content identical...
    assert after is not before        # ...but re-parsed, not stale


def test_cache_eviction_bounds_memory(tmp_path):
    from canhacker import traces as tr

    def make(i: int) -> Path:
        path = tmp_path / f"evict_{i}.trc"
        path.write_bytes(
            b"@ TEXT @ 2 @ 32 @ 1 @ 1 @ 1 @ 00:00:00.001 @\r"
            b"0,000000\t1\t0004\t321\t8\t00 00 00 00 00 00 00 00\t"
            b"00000000\t        \t" + b"x" * i + b"\r"
        )
        return path

    first = make(0)
    original = read_trace(first)
    for i in range(1, tr._CACHE_MAX + 1):
        read_trace(make(i))            # evicts the oldest entry
    again = read_trace(first)          # cache miss -> re-parse
    assert again is not original
    assert again is read_trace(first)  # re-inserted, now served