"""Bomber engine tests (P6.2): declarative ID sweep, data patterns, CRC."""
from __future__ import annotations

import pytest

from canhacker.bomber import (
    BomberConfig,
    BomberReport,
    run_bomber,
    sum8,
    sweep_range,
    xor8,
)

# ------------------------------------------------------------- helpers


def test_xor8_and_sum8():
    assert xor8(b"\x01\x02\x03") == 0x00
    assert xor8(b"\xFF\x0F") == 0xF0
    assert sum8(b"\x01\x02\x03") == 0x06
    assert sum8(bytes([0xFF, 0x02])) == 0x01   # 0x101 & 0xFF
    assert xor8(b"") == 0 and sum8(b"") == 0


def test_sweep_range_up_inclusive():
    assert sweep_range(0x100, 0x103) == [0x100, 0x101, 0x102, 0x103]


def test_sweep_range_down_inclusive():
    assert sweep_range(0x103, 0x100, direction="down") == \
        [0x103, 0x102, 0x101, 0x100]


def test_sweep_range_step():
    assert sweep_range(0, 10, step=5) == [0, 5, 10]


class FakeSession:
    """Duck-typed session: records sends, replays canned RX per id."""

    def __init__(self, echo_ids: set[int], channel: int = 1):
        self.echo_ids = echo_ids
        self.channel = channel
        self.sent: list = []
        self._cursor = 0

    def send(self, frame) -> None:
        self.sent.append(frame)

    def receive(self, timeout: float = 0.05):
        from canhacker.models import CanFrame
        # walk each sent frame exactly once; echo matching ones
        if self._cursor < len(self.sent):
            frame = self.sent[self._cursor]
            self._cursor += 1
            if frame.frame_id in self.echo_ids:
                return CanFrame(channel=self.channel,
                                frame_id=frame.frame_id, data=b"\x00",
                                extended_id=frame.extended_id)
        return None


# -------------------------------------------------------- BomberConfig


def test_config_defaults_and_validation():
    cfg = BomberConfig(channel=1, id_start=0x100, id_end=0x110)
    assert cfg.dlc == 8 and cfg.data_hex == "" and cfg.crc is None
    with pytest.raises(ValueError):
        BomberConfig(channel=3, id_start=0, id_end=1)
    with pytest.raises(ValueError):
        BomberConfig(channel=1, id_start=0x800, id_end=0x900)  # 11-bit
    with pytest.raises(ValueError):
        BomberConfig(channel=1, id_start=0, id_end=1, dlc=9)
    with pytest.raises(ValueError):
        BomberConfig(channel=1, id_start=0, id_end=1, crc="magic")


# --------------------------------------------------------- run_bomber


def test_run_bomber_finds_echoing_ids():
    cfg = BomberConfig(channel=1, id_start=0x100, id_end=0x102,
                       window_s=0.0)
    session = FakeSession(echo_ids={0x101})
    report = run_bomber(session, cfg)
    assert isinstance(report, BomberReport)
    assert report.swept == 3
    assert report.found_ids == [0x101]
    assert len(session.sent) == 3


def test_run_bomber_data_pattern_increment():
    cfg = BomberConfig(channel=1, id_start=0x100, id_end=0x100,
                       pattern="increment", dlc=4, window_s=0.0)
    session = FakeSession(echo_ids=set())
    run_bomber(session, cfg)
    assert session.sent[0].data == bytes([0, 1, 2, 3])


def test_run_bomber_fixed_hex_pattern():
    cfg = BomberConfig(channel=1, id_start=0x100, id_end=0x100,
                       data_hex="AA55", dlc=2, window_s=0.0)
    session = FakeSession(echo_ids=set())
    run_bomber(session, cfg)
    assert session.sent[0].data == bytes.fromhex("AA55")


def test_run_bomber_crc_appended():
    cfg = BomberConfig(channel=1, id_start=0x100, id_end=0x100,
                       data_hex="0102", crc="xor8", dlc=3,
                       window_s=0.0)
    session = FakeSession(echo_ids=set())
    run_bomber(session, cfg)
    assert session.sent[0].data == bytes([0x01, 0x02, 0x03])


def test_run_bomber_extended_ids():
    cfg = BomberConfig(channel=1, id_start=0x18DAF100,
                       id_end=0x18DAF102, extended=True,
                       window_s=0.0)
    session = FakeSession(echo_ids={0x18DAF101})
    report = run_bomber(session, cfg)
    assert report.found_ids == [0x18DAF101]
    assert session.sent[0].extended_id is True


def test_run_bomber_progress_callback():
    cfg = BomberConfig(channel=1, id_start=0, id_end=4, window_s=0.0)
    session = FakeSession(echo_ids=set())
    seen: list[int] = []
    run_bomber(session, cfg,
               progress=lambda done, total: seen.append(done))
    assert seen == [1, 2, 3, 4, 5]   # one call per swept id


def test_run_bomber_down_direction_finds():
    cfg = BomberConfig(channel=1, id_start=0x102, id_end=0x100,
                       direction="down", window_s=0.0)
    session = FakeSession(echo_ids={0x100})
    report = run_bomber(session, cfg)
    assert [f.frame_id for f in session.sent] == [0x102, 0x101, 0x100]
    assert report.found_ids == [0x100]

class DeadSession:
    """Every send raises -- models a COM8 death mid-sweep."""

    def send(self, frame, timeout=None) -> None:
        raise RuntimeError("COM8 died")

    def receive(self, timeout: float = 0.0):
        return None


def test_bomber_run_marks_finished_on_error():
    """MED-2: the error path must flip `finished` (prompt polls it)."""
    from canhacker.tools_bomber import BomberRun
    config = BomberConfig(channel=1, id_start=0, id_end=3)
    run = BomberRun(DeadSession(), config)
    run.start()
    run._thread.join(2.0)
    status = run.status()
    assert status["running"] is False
    assert status["finished"] is True      # was False forever (bug)
    assert status["error"] is not None
    assert "COM8 died" in status["error"]
    assert status["found_ids"] == []
