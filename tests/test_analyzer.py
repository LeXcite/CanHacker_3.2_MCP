"""Analyzer core tests (P3.1 ring buffer, P3.3 aggregator, P3.6 stats).

All pure-python, device-independent: synthetic CanFrame streams only.
"""
from __future__ import annotations

import pytest

from canhacker.analyzer import (
    AggregatedMessage,
    BusStats,
    CaptureBuffer,
    MessageAggregator,
    bus_load_percent,
    frame_bits,
    frames_per_second,
)
from canhacker.models import CanFrame


def frame(channel: int = 1, frame_id: int = 0x100, data: bytes = b"",
          timestamp_ms: int | None = None, **kwargs) -> CanFrame:
    return CanFrame(channel=channel, frame_id=frame_id, data=data,
                    timestamp_ms=timestamp_ms, **kwargs)


# ------------------------------------------------------- CaptureBuffer


def test_capture_buffer_keeps_insertion_order():
    buf = CaptureBuffer(capacity=10)
    for i in range(5):
        buf.add(frame(frame_id=0x100 + i))
    assert buf.count == 5
    assert buf.dropped == 0
    assert [f.frame_id for f in buf.frames()] == [0x100 + i
                                                  for i in range(5)]


def test_capture_buffer_drops_oldest_on_overflow():
    buf = CaptureBuffer(capacity=3)
    for i in range(5):
        buf.add(frame(frame_id=i))
    assert buf.count == 3
    assert buf.dropped == 2
    assert [f.frame_id for f in buf.frames()] == [2, 3, 4]


def test_capture_buffer_channel_demux():
    buf = CaptureBuffer(capacity=10)
    buf.add(frame(channel=1, frame_id=0x111))
    buf.add(frame(channel=2, frame_id=0x222))
    buf.add(frame(channel=1, frame_id=0x112))
    assert [f.frame_id for f in buf.frames(channel=1)] == [0x111, 0x112]
    assert [f.frame_id for f in buf.frames(channel=2)] == [0x222]
    assert buf.count == 3  # demux does not consume


def test_capture_buffer_clear_resets_everything():
    buf = CaptureBuffer(capacity=2)
    buf.add(frame())
    buf.add(frame())
    buf.add(frame())  # one drop
    buf.clear()
    assert buf.count == 0
    assert buf.dropped == 0
    assert buf.frames() == ()


# --------------------------------------------------- MessageAggregator


def test_aggregator_first_frame_marks_all_bytes_changed():
    agg = MessageAggregator()
    msg = agg.update(frame(data=b"\xAA\xBB", timestamp_ms=10))
    assert isinstance(msg, AggregatedMessage)
    assert msg.count == 1
    assert msg.changed == b"\x01\x01"  # everything is new
    assert msg.first_ts_ms == 10
    assert msg.last_ts_ms == 10


def test_aggregator_tracks_changed_bytes_between_frames():
    agg = MessageAggregator()
    agg.update(frame(data=b"\x01\x02\x03\x04", timestamp_ms=0))
    msg = agg.update(frame(data=b"\x01\xFF\x03\xFF", timestamp_ms=50))
    assert msg.count == 2
    assert msg.changed == b"\x00\x01\x00\x01"
    assert msg.data == b"\x01\xFF\x03\xFF"
    assert msg.first_ts_ms == 0
    assert msg.last_ts_ms == 50


def test_aggregator_identical_frame_has_no_changed_bytes():
    agg = MessageAggregator()
    agg.update(frame(data=b"\x01\x02"))
    msg = agg.update(frame(data=b"\x01\x02"))
    assert msg.count == 2
    assert msg.changed == b"\x00\x00"


def test_aggregator_keys_by_channel_and_id():
    agg = MessageAggregator()
    agg.update(frame(channel=1, frame_id=0x100, data=b"\x01"))
    agg.update(frame(channel=2, frame_id=0x100, data=b"\x02"))
    assert agg.count == 2
    one = agg.get(1, 0x100)
    two = agg.get(2, 0x100)
    assert one is not None and two is not None
    assert one.data == b"\x01"
    assert two.data == b"\x02"
    assert agg.get(1, 0x999) is None


def test_aggregator_longer_payload_marks_new_positions_changed():
    agg = MessageAggregator()
    agg.update(frame(data=b"\x01\x02"))
    msg = agg.update(frame(data=b"\x01\x02\x03\x04"))
    assert msg.changed == b"\x00\x00\x01\x01"
    assert len(msg.changed) == len(msg.data)


def test_aggregator_messages_sorted_by_channel_then_id():
    agg = MessageAggregator()
    agg.update(frame(channel=2, frame_id=0x300))
    agg.update(frame(channel=1, frame_id=0x200))
    agg.update(frame(channel=1, frame_id=0x100))
    keys = [(m.channel, m.frame_id) for m in agg.messages()]
    assert keys == [(1, 0x100), (1, 0x200), (2, 0x300)]


def test_aggregator_rtr_frame_carries_empty_changed_mask():
    agg = MessageAggregator()
    msg = agg.update(frame(frame_id=0x100, rtr=True, dlc=8))
    assert msg.data == b""
    assert msg.changed == b""
    assert msg.dlc == 8


# ------------------------------------------------------------ BusStats


def test_bus_stats_counts_rx_and_tx_per_channel():
    stats = BusStats()
    stats.record_rx(frame(channel=1))
    stats.record_rx(frame(channel=1))
    stats.record_rx(frame(channel=2))
    stats.record_tx(frame(channel=1, frame_id=0x7FF))
    assert stats.counters(1).rx == 2
    assert stats.counters(1).tx == 1
    assert stats.counters(2).rx == 1
    assert stats.counters(2).tx == 0


def test_bus_stats_error_counting():
    stats = BusStats()
    stats.record_error(1)
    stats.record_error(1)
    stats.record_error(2)
    assert stats.counters(1).errors == 2
    assert stats.counters(2).errors == 1


def test_bus_stats_reset_clears_counters():
    stats = BusStats()
    stats.record_rx(frame())
    stats.record_error(1)
    stats.reset()
    assert stats.counters(1).rx == 0
    assert stats.counters(1).errors == 0
    assert stats.counters(2).rx == 0


def test_bus_stats_snapshot_shape():
    stats = BusStats()
    stats.record_rx(frame(channel=2))
    snap = stats.snapshot()
    assert set(snap) == {"1", "2"}
    assert snap["2"] == {"rx": 1, "tx": 0, "errors": 0}
    assert snap["1"] == {"rx": 0, "tx": 0, "errors": 0}


# ------------------------------------------------- rate / load helpers


def test_frames_per_second_over_device_timestamps():
    frames = [frame(timestamp_ms=ts) for ts in range(0, 1001, 100)]
    assert frames_per_second(frames) == pytest.approx(10.0)  # 11 frames / 1s


def test_frames_per_second_degenerate_inputs():
    assert frames_per_second([]) == 0.0
    assert frames_per_second([frame(timestamp_ms=5)]) == 0.0
    same = [frame(timestamp_ms=7) for _ in range(5)]
    assert frames_per_second(same) == 0.0  # zero span


def test_frame_bits_classic_and_fd():
    assert frame_bits(frame(data=b"\x00" * 8)) == 47 + 64
    assert frame_bits(frame(data=b"\x00" * 8, rtr=False,
                            fd=True)) == 69 + 64


def test_bus_load_percent():
    # Total-bits formula (the one _channel_report shares): 2 frames
    # x 111 bits over a 1 s span at 500 kbit/s -> 222 bit/s = 0.0444 %.
    frames = [frame(timestamp_ms=0, data=b"\x00" * 8),
              frame(timestamp_ms=1000, data=b"\x00" * 8)]
    assert bus_load_percent(frames, 500_000) == pytest.approx(0.0444)
    # degenerate window (one frame, no span): no measurable load
    assert bus_load_percent([frame(timestamp_ms=5)], 500_000) == 0.0
    with pytest.raises(ValueError):
        bus_load_percent(frames, 0)


# ---------------------------------------------------- throughput (P3.8)


def test_capture_buffer_8000fps_no_loss():
    buf = CaptureBuffer(capacity=8000)
    for i in range(8000):
        buf.add(frame(frame_id=i & 0x7FF))
    assert buf.count == 8000
    assert buf.dropped == 0


def test_capture_buffer_stress_overflow_keeps_recent():
    buf = CaptureBuffer(capacity=1000)
    for i in range(8000):
        buf.add(frame(frame_id=i & 0x7FF))
    assert buf.count == 1000
    assert buf.dropped == 7000
    kept = buf.frames()
    assert kept[0].frame_id == 7000 & 0x7FF
    assert kept[-1].frame_id == 7999 & 0x7FF


def test_aggregator_separates_extended_and_rtr_same_id():
    """LOW-8: id+channel alone is not a unique-message key."""
    agg = MessageAggregator()
    agg.update(frame(channel=1, frame_id=0x123, data=b"\x01"))
    agg.update(frame(channel=1, frame_id=0x123, data=b"\x02",
                     extended_id=True))
    agg.update(frame(channel=1, frame_id=0x123, rtr=True, dlc=8))
    assert agg.count == 3
    plain = agg.get(1, 0x123)
    assert plain is not None and plain.data == b"\x01"
    ext = agg.get(1, 0x123, extended=True)
    assert ext is not None and ext.data == b"\x02"
