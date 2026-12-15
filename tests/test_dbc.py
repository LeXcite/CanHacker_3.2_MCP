"""Tests for canhacker.dbc -- DBC registry + decode service (P5.2/P5.3).

Fixture DBCs (tests/fixtures/):
  - vw_mqb_2010.dbc  clean MQB database (strict mode, 108 messages)
  - GolfMK4.dbc      overlapping-signals quirk (needs loose mode)
"""
from pathlib import Path

import pytest

from canhacker.dbc import (
    DbcDatabase,
    DbcError,
    DbcRegistry,
    load_dbc,
)
from canhacker.traces import TraceRow, read_trace

FIXTURES = Path(__file__).parent / "fixtures"
MQB = FIXTURES / "vw_mqb_2010.dbc"
GOLFMK4 = FIXTURES / "GolfMK4.dbc"
AUDI = FIXTURES / "audi_a3_ignition_off_v3.trc"


def make_row(frame_id: int, data: bytes, *, flags: int = 0x0004) -> TraceRow:
    return TraceRow(
        timestamp_raw="1,000000",
        timestamp_s=1.0,
        channel=1,
        flags=flags,
        frame_id=frame_id,
        dlc=len(data),
        data=data,
        crc=0,
        ascii_field="",
        comment="",
    )


# ---------------------------------------------------------------- loading

def test_load_mqb_fixture():
    db = load_dbc(MQB)
    assert isinstance(db, DbcDatabase)
    assert db.path == MQB
    assert db.strict is True
    assert len(db.messages) == 108


def test_golfmk4_loads_loose():
    # overlapping signals in Slave_1 -> strict parse fails, loose works
    db = load_dbc(GOLFMK4)
    assert db.strict is False
    assert len(db.messages) == 84


def test_load_missing_file_raises(tmp_path):
    with pytest.raises(DbcError):
        load_dbc(tmp_path / "nope.dbc")


# ------------------------------------------------------------ message index

def test_message_index_by_id_and_name():
    db = load_dbc(MQB)
    msg = db.message_by_id(0x40)
    assert msg is not None
    assert msg.name == "Airbag_01"
    assert msg.dlc == 8
    assert msg.is_extended_frame is False
    by_name = db.message_by_name("Getriebe_11")
    assert by_name is not None
    assert by_name.frame_id == 0xAD


def test_signal_index_and_choices():
    db = load_dbc(MQB)
    msg = db.message_by_id(0x40)
    assert msg is not None
    crc = next(s for s in msg.signals if s.name == "Airbag_01_CRC")
    assert crc.start == 0
    assert crc.length == 8
    bz = next(s for s in msg.signals if s.name == "Airbag_01_BZ")
    assert bz.start == 8
    assert bz.length == 4
    ge = next(s for s in db.message_by_name("Getriebe_11").signals
              if s.name == "GE_Fahrstufe")
    assert ge.choices == {5: "P", 6: "R", 7: "N", 8: "D", 9: "S",
                          10: "E", 14: "T"}


def test_multiplexed_message_flagged():
    db = load_dbc(MQB)
    muxed = [m for m in db.messages if m.is_multiplexed]
    assert len(muxed) == 1
    assert any(s.is_multiplexer for s in muxed[0].signals)


# ----------------------------------------------------------------- decode

def test_decode_zero_frame():
    db = load_dbc(MQB)
    decoded = db.decode(0x40, bytes(8))
    assert decoded["Airbag_01_CRC"] == 0
    assert decoded["Airbag_01_BZ"] == 0


def test_decode_unknown_id_raises():
    db = load_dbc(MQB)
    unknown = next(i for i in range(0x2000)
                   if db.message_by_id(i) is None)
    with pytest.raises(DbcError):
        db.decode(unknown, bytes(8))


def test_encode_decode_round_trip_with_choices():
    db = load_dbc(MQB)
    values = {s.name: 0 for s in db.message_by_name("Getriebe_11").signals}
    values["GE_Fahrstufe"] = 5
    data = db.encode("Getriebe_11", values)
    decoded = db.decode(0xAD, data)
    assert decoded["GE_Fahrstufe"] == "P"


# ------------------------------------------------------------ decode rows

def test_decode_row_from_golden_trace():
    db = load_dbc(MQB)
    trace = read_trace(AUDI)
    row = next(r for r in trace.rows if r.frame_id == 0x40)
    decoded = db.decode_row(row)
    assert decoded is not None
    assert "Airbag_01_CRC" in decoded


def test_decode_row_unknown_id_returns_none():
    db = load_dbc(MQB)
    unknown = next(i for i in range(0x2000)
                   if db.message_by_id(i) is None)
    assert db.decode_row(make_row(unknown, bytes(8))) is None


def test_decode_row_dlc_mismatch_returns_none():
    db = load_dbc(MQB)
    # Airbag_01 is 8 bytes in the DBC; a 4-byte row does not decode
    assert db.decode_row(make_row(0x40, bytes(4))) is None


def test_decode_row_rtr_returns_none():
    db = load_dbc(MQB)
    rtr = make_row(0x40, b"", flags=0x000C)  # CAN | RTR
    assert db.decode_row(rtr) is None


# --------------------------------------------------------------- registry

def test_registry_load_unload_list():
    reg = DbcRegistry()
    assert reg.list() == ()
    db = reg.load(MQB)
    assert reg.list() == (db,)
    assert reg.load(MQB) is db  # idempotent by path
    assert reg.get(MQB) is db
    reg.unload(MQB)
    assert reg.list() == ()
    assert reg.get(MQB) is None


def test_registry_holds_two_dbcs():
    reg = DbcRegistry()
    a = reg.load(MQB)
    b = reg.load(GOLFMK4)
    assert reg.list() == (a, b)
    assert a is not b


def test_registry_unload_missing_is_noop():
    reg = DbcRegistry()
    reg.unload(MQB)  # must not raise
    assert reg.list() == ()
