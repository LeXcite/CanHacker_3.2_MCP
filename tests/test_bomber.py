"""Bomber engine tests (P6.2): declarative ID sweep, patterns, CRC."""
from __future__ import annotations

import time
from collections import deque

import pytest

from canhacker.bomber import (
    BomberConfig,
    BomberReport,
    run_bomber,
    sum8,
    sweep_range,
    xor8,
)
from canhacker.models import CanFrame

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


class BusyEchoSession:
    """A busy bus: every window opens with unrelated traffic frames
    before the echo of the swept ID arrives (PR-5 repro -- the old
    single poll attributed the whole window to the first traffic
    frame and missed the echo behind it)."""

    def __init__(self, echo_ids: set[int], channel: int = 1,
                 traffic_id: int = 0x7F0) -> None:
        self.echo_ids = echo_ids
        self.channel = channel
        self.traffic_id = traffic_id
        self.sent: list = []
        self._rx: deque = deque()

    def send(self, frame, timeout: float | None = None) -> None:
        self.sent.append(frame)
        self._rx.append(CanFrame(channel=self.channel,
                                 frame_id=self.traffic_id))
        if frame.frame_id in self.echo_ids:
            self._rx.append(CanFrame(channel=self.channel,
                                     frame_id=frame.frame_id,
                                     data=b"\x00"))

    def receive(self, timeout: float = 0.05):
        if self._rx:
            return self._rx.popleft()
        time.sleep(min(timeout, 0.02))   # approximate a quiet bus
        return None


def test_run_bomber_window_survives_stale_traffic():
    # PR-5: with window_s > 0 the receiver must keep listening past
    # stale frames and find the echo behind them.
    cfg = BomberConfig(channel=1, id_start=0x100, id_end=0x102,
                       window_s=0.05)
    session = BusyEchoSession(echo_ids={0x101})
    report = run_bomber(session, cfg)
    assert report.swept == 3
    assert report.found_ids == [0x101]


def test_run_bomber_zero_window_stays_single_poll():
    # window_s == 0 keeps the queue-only check: one poll per ID, no
    # waiting -- the traffic frame ahead of the echo is NOT chased.
    cfg = BomberConfig(channel=1, id_start=0x100, id_end=0x100,
                       window_s=0.0)
    session = BusyEchoSession(echo_ids={0x100})
    report = run_bomber(session, cfg)
    assert report.found_ids == []     # single poll saw the traffic
    assert session.sent and len(session.sent) == 1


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


def test_sweep_count_matches_sweep_range():
    """MED-6: O(1) arithmetic count must mirror sweep_range exactly."""
    from canhacker.bomber import sweep_count
    cases = ((0x100, 0x103, {}),
             (0x103, 0x100, {"direction": "down"}),
             (0, 10, {"step": 5}),
             (0, 0x1FF_FFFF, {}),
             (5, 5, {}),
             (0x100, 0x100, {"direction": "down"}))
    for start, end, kwargs in cases:
        assert sweep_count(start, end, **kwargs) == \
            len(sweep_range(start, end, **kwargs))
    with pytest.raises(ValueError):
        sweep_count(0x103, 0x100)          # up needs end >= start
    with pytest.raises(ValueError):
        sweep_count(0, 10, step=0)


def test_bomber_run_total_does_not_materialize(monkeypatch):
    """MED-6: BomberRun.total over the full 29-bit space is arithmetic.

    The old code built a 33.5M-id list just to call len() on it.
    """
    from canhacker import tools_bomber
    monkeypatch.setattr(tools_bomber, "sweep_range",
                        lambda *a, **k: pytest.fail("materialized"),
                        raising=False)
    config = BomberConfig(channel=1, id_start=0, id_end=0x1FF_FFFF,
                          extended=True)
    run = tools_bomber.BomberRun(FakeSession(echo_ids=set()), config)
    assert run.total == 0x200_0000


def test_run_bomber_does_not_materialize_ids(monkeypatch):
    """MED-6: the sweep iterates a range, never a full id list."""
    import canhacker.bomber as bomber_module
    monkeypatch.setattr(bomber_module, "sweep_range",
                        lambda *a, **k: pytest.fail("materialized"))
    config = BomberConfig(channel=1, id_start=0x100, id_end=0x102,
                          window_s=0.0)
    session = FakeSession(echo_ids={0x101})
    report = bomber_module.run_bomber(session, config)
    assert report.swept == 3
    assert report.found_ids == [0x101]


def test_bomber_config_crc_needs_room_in_payload():
    """LOW-1: a data_hex that fills the dlc must not silently drop CRC."""
    with pytest.raises(ValueError):
        BomberConfig(channel=1, id_start=0, id_end=1, dlc=2,
                     data_hex="AABB", crc="xor8")
    BomberConfig(channel=1, id_start=0, id_end=1, dlc=3,
                 data_hex="AABB", crc="xor8")   # room for the CRC


def test_bomber_run_stop_reports_confirmation():
    """LOW-10: stop() says whether the thread really stopped."""
    import threading
    import time as _time

    from canhacker.tools_bomber import BomberRun

    release = threading.Event()

    class StuckSession:
        def send(self, frame, timeout=None):
            release.wait(5.0)

        def receive(self, timeout: float = 0.0):
            return None

    run = BomberRun(StuckSession(),
                    BomberConfig(channel=1, id_start=0, id_end=3))
    run.start()
    _time.sleep(0.05)
    assert run.stop(timeout=0.05) is False   # thread still blocked
    release.set()
    assert run.stop(timeout=2.0) is True
