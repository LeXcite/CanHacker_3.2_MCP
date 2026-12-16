"""TX task engine tests (P3.4/P3.5): period timing on a fake clock.

The engine is deterministic without threads: ``tick(now)`` advances
the schedule; the background thread mode is smoke-tested separately.
"""
from __future__ import annotations

import pytest

from canhacker.transmit import TxEngine, TxTask


def make_engine(start: float = 0.0):
    """Engine recording sent frames; clock starts at ``start``."""
    clock = {"t": start}
    sent: list = []

    def send(frame):
        sent.append((clock["t"], frame))

    engine = TxEngine(send_fn=send, clock=lambda: clock["t"])
    return engine, sent, clock


def task(**overrides) -> dict:
    base = {"channel": 1, "frame_id": 0x123, "data_hex": "DEADBEEF",
            "period_ms": 100, "count": 0}
    base.update(overrides)
    return base


# ------------------------------------------------------------- add/tick


def test_add_returns_task_and_schedules_immediate_first_send():
    engine, sent, clock = make_engine()
    tx = engine.add(**task())
    assert isinstance(tx, TxTask)
    assert tx.task_id >= 0
    assert sent == []                      # nothing until a tick
    for stamp in (0.0, 0.05, 0.1):         # 0.0 and 0.1 are due ticks
        clock["t"] = stamp
        engine.tick(stamp)
    assert len(sent) == 2
    assert sent[0][0] == 0.0 and sent[1][0] == 0.1


def test_periodic_send_respects_period_and_count():
    engine, sent, _ = make_engine()
    engine.add(**task(period_ms=50, count=3))
    now = 0.0
    while not engine.all_done:             # 0, 50, 100 -> 3 sends
        engine.tick(now)
        now += 0.01
    assert len(sent) == 3
    assert engine.status()[0]["sent"] == 3
    assert engine.status()[0]["done"] is True
    engine.tick(now + 1.0)                 # done: no more sends
    assert len(sent) == 3


def test_unlimited_task_never_completes():
    engine, sent, _ = make_engine()
    engine.add(**task(count=0))
    now = 0.0
    for _ in range(10):
        engine.tick(now)
        now += 0.1
    assert len(sent) == 10
    assert engine.all_done is False


def test_two_channels_independent_schedules():
    engine, sent, clock = make_engine()
    engine.add(**task(channel=1, frame_id=0x100, period_ms=100))
    engine.add(**task(channel=2, frame_id=0x200, period_ms=300,
                      count=1))
    clock["t"] = 0.0
    engine.tick(0.0)
    assert len(sent) == 2
    assert {frame.channel for _, frame in sent} == {1, 2}
    clock["t"] = 0.2
    engine.tick(0.2)                       # only ch1 (100ms) is due
    assert len(sent) == 3
    clock["t"] = 0.35                      # ch2 had count=1: done
    engine.tick(0.35)
    assert len(sent) == 4                  # only ch1 again


# ------------------------------------------------------- remove/clear


def test_remove_task_stops_its_sends():
    engine, sent, _ = make_engine()
    tx = engine.add(**task(period_ms=100))
    engine.tick(0.0)
    engine.remove(tx.task_id)
    engine.tick(1.0)
    assert len(sent) == 1


def test_clear_removes_everything():
    engine, sent, _ = make_engine()
    engine.add(**task())
    engine.add(**task(channel=2, frame_id=0x200))
    engine.clear()
    engine.tick(0.0)
    assert sent == []
    assert engine.all_done is True         # no tasks left


def test_remove_unknown_id_raises():
    engine, _, _ = make_engine()
    with pytest.raises(ValueError):
        engine.remove(99)


# --------------------------------------------------------- validation


def test_task_rejects_bad_period():
    engine, _, _ = make_engine()
    with pytest.raises(ValueError):
        engine.add(**task(period_ms=0))
    with pytest.raises(ValueError):
        engine.add(**task(period_ms=-5))


def test_task_rejects_bad_count():
    engine, _, _ = make_engine()
    with pytest.raises(ValueError):
        engine.add(**task(count=-1))


def test_task_rejects_bad_frame_shape():
    engine, _, _ = make_engine()
    with pytest.raises(ValueError):
        engine.add(**task(data_hex="AABBCCDDEEFF001122"))  # 9 bytes
    with pytest.raises(ValueError):
        engine.add(**task(data_hex="DEADBEEF", rtr=True))  # rtr: no data
    with pytest.raises(ValueError):
        engine.add(**task(frame_id=0x800))         # 11-bit overflow


def test_rtr_task_carries_dlc():
    engine, sent, _ = make_engine()
    engine.add(**task(rtr=True, data_hex="", dlc=8, period_ms=1000))
    engine.tick(0.0)
    assert len(sent) == 1
    assert sent[0][1].rtr is True
    assert sent[0][1].dlc == 8


# ------------------------------------------------------------ thread mode


def test_start_stop_thread_sends_repeatedly():
    import time
    sent: list = []
    engine = TxEngine(send_fn=sent.append, clock=time.monotonic)
    engine.add(**task(period_ms=10, count=0))
    engine.start()
    end = time.monotonic() + 1.0
    while time.monotonic() < end and len(sent) < 3:
        time.sleep(0.01)
    engine.stop()
    assert len(sent) >= 3
    assert engine.running is False


def test_start_twice_is_idempotent():
    engine, _sent, _ = make_engine()
    engine.add(**task(period_ms=5000))
    engine.start()
    engine.start()
    assert engine.running is True
    engine.stop()


def test_stop_returns_bool_and_resets_error():
    """MED-1: a COM-death error must not make the engine restart-proof."""
    import time as _time

    def bad_send(frame):
        raise RuntimeError("COM died")

    engine = TxEngine(bad_send, clock=_time.monotonic)
    engine.add(**task(period_ms=10))
    engine.start()
    deadline = _time.monotonic() + 1.0
    while _time.monotonic() < deadline and engine.error is None:
        _time.sleep(0.01)
    assert engine.error is not None          # loop halted on the error
    assert engine.stop() is True
    assert engine.error is None              # restartable after stop
    assert engine.running is False


def test_stop_timeout_keeps_the_live_thread():
    """MED-1: join timeout must not drop the reference to a live thread."""
    import threading
    import time as _time

    release = threading.Event()

    def blocking_send(frame):
        release.wait(2.0)

    engine = TxEngine(blocking_send, clock=_time.monotonic)
    engine.add(**task(period_ms=10))
    engine.start()
    deadline = _time.monotonic() + 1.0
    while _time.monotonic() < deadline and not engine.running:
        _time.sleep(0.01)
    assert engine.stop(timeout=0.05) is False   # thread still blocked
    assert engine.running is True
    release.set()
    assert engine.stop(timeout=2.0) is True
    assert engine.running is False


def test_start_supersedes_zombie_thread():
    """CR-LOW: a timed-out stop() leaves a LIVE thread with _stop set
    (blocked inside a send, holding the engine lock). The old start()
    early-returned on it WITHOUT clearing _stop -- the zombie then
    finished its tick and died, orphaning tasks added in between.
    start() must supersede the zombie with a fresh generation.

    Deterministic construction: a fake clock parks task 0x200 beyond
    the zombie's first tick, so the zombie can only block (never send
    0x200); only a replacement thread -- or a resurrected one -- can.
    """
    import threading
    import time as _time

    sent: list = []
    gate = threading.Event()
    stuck = {"armed": True}

    def send(frame):
        sent.append(frame.frame_id)
        if stuck["armed"] and frame.frame_id == 0x123:
            stuck["armed"] = False
            gate.wait(1.0)          # block the FIRST 0x123 send only

    clock = {"t": 0.0}
    engine = TxEngine(send, clock=lambda: clock["t"])
    engine.add(**task(period_ms=10))                     # due at t=0
    clock["t"] = 100.0
    engine.add(**task(frame_id=0x200, period_ms=10))     # due at t=100
    clock["t"] = 0.0
    engine.start()                                       # zombie blocks
    _time.sleep(0.05)
    assert engine.stop(timeout=0.05) is False   # zombie: alive, _stop set
    clock["t"] = 200.0                           # 0x200 is now due
    engine.start()                                # RED: early return
    gate.set()
    deadline = _time.monotonic() + 2.0
    while _time.monotonic() < deadline:
        if 0x200 in sent:
            break
        _time.sleep(0.01)
    engine.stop(timeout=2.0)
    assert 0x200 in sent


# ------------------------------------------------------------ status


def test_status_reports_every_task():
    engine, _, _ = make_engine()
    a = engine.add(**task(frame_id=0x100, count=1))
    engine.add(**task(frame_id=0x200, channel=2, count=2))
    engine.tick(0.0)
    engine.tick(1.0)
    status = engine.status()
    assert len(status) == 2
    by_id = {row["task_id"]: row for row in status}
    assert by_id[a.task_id]["sent"] == 1
    assert by_id[a.task_id]["done"] is True
    assert by_id[a.task_id]["frame_id"] == 0x100
    assert by_id[a.task_id]["period_ms"] == 100