"""Filter tests (P3.2): HW ID+mask, ranges with exclusion, JSON."""
from __future__ import annotations

import pytest

from canhacker.filters import (
    ChannelFilter,
    FilterSet,
    HwFilter,
    RangeFilter,
    device_filter_commands,
)

# ------------------------------------------------------------- HwFilter


def test_hw_filter_mask_semantics():
    f = HwFilter(frame_id=0x123, mask=0x700)  # compare bits 8-10 only
    assert f.accepts(0x123)
    assert f.accepts(0x1FF)   # masked bits equal (0x100), lower differ
    assert not f.accepts(0x523)  # bit 10 differs inside the mask
    assert HwFilter(frame_id=0, mask=0).accepts(0x7FF)  # mask 0: all


def test_hw_filter_frame_type():
    assert HwFilter(frame_id=0x123, mask=0x7FF).frame_type == 0   # 11-bit
    assert HwFilter(frame_id=0x18DAF110, mask=0).frame_type == 1  # 29-bit


def test_hw_filter_dict_round_trip():
    f = HwFilter(frame_id=0x123, mask=0x7F0)
    assert HwFilter.from_dict(f.to_dict()) == f


# ---------------------------------------------------------- RangeFilter


def test_range_filter_inclusive_bounds():
    r = RangeFilter(low=0x100, high=0x200)
    assert r.accepts(0x100) and r.accepts(0x200) and r.accepts(0x180)
    assert not r.accepts(0xFF) and not r.accepts(0x201)


def test_range_filter_exclude_flag_round_trip():
    r = RangeFilter(low=1, high=2, exclude=True)
    assert RangeFilter.from_dict(r.to_dict()) == r


# -------------------------------------------------------- ChannelFilter


def test_empty_channel_filter_accepts_everything():
    cf = ChannelFilter()
    assert cf.accepts(0) and cf.accepts(0x7FF) and cf.accepts(0x1FFFFFFF)


def test_channel_filter_hw_any_of_semantics():
    cf = ChannelFilter(hw=(HwFilter(0x100, 0x7FF), HwFilter(0x200, 0x7FF)))
    assert cf.accepts(0x100)
    assert cf.accepts(0x200)
    assert not cf.accepts(0x300)


def test_channel_filter_include_ranges():
    cf = ChannelFilter(ranges=(RangeFilter(0x100, 0x1FF),))
    assert cf.accepts(0x150)
    assert not cf.accepts(0x100 - 1)
    assert not cf.accepts(0x300)


def test_channel_filter_exclude_blocks_inside_include():
    cf = ChannelFilter(ranges=(RangeFilter(0x100, 0x1FF),),
                       ranges_exclude=(RangeFilter(0x180, 0x1A0, True),))
    assert cf.accepts(0x150)
    assert not cf.accepts(0x190)  # inside include, inside exclude


def test_channel_filter_hw_and_ranges_combine():
    cf = ChannelFilter(hw=(HwFilter(0x100, 0x7FF),),
                       ranges=(RangeFilter(0x000, 0x0FF),))
    assert not cf.accepts(0x100)  # hw passes, range blocks
    cf2 = ChannelFilter(hw=(HwFilter(0x100, 0x7FF),),
                        ranges=(RangeFilter(0x100, 0x1FF),))
    assert cf2.accepts(0x100)


# ------------------------------------------------------------ FilterSet


def test_filter_set_defaults_accept_everything():
    fs = FilterSet()
    assert fs.accepts(1, 0x123) and fs.accepts(2, 0x7FF)


def test_filter_set_per_channel_independence():
    fs = FilterSet()
    fs.set(1, ChannelFilter(hw=(HwFilter(0x100, 0x7FF),)))
    assert fs.accepts(1, 0x100)
    assert not fs.accepts(1, 0x200)
    assert fs.accepts(2, 0x200)  # ch2 untouched


def test_filter_set_json_round_trip():
    fs = FilterSet()
    fs.set(1, ChannelFilter(
        hw=(HwFilter(0x123, 0x7F0),),
        ranges=(RangeFilter(0x100, 0x1FF),),
        ranges_exclude=(RangeFilter(0x180, 0x1A0, True),)))
    clone = FilterSet.from_json(fs.to_json())
    assert clone.get(1) == fs.get(1)
    assert clone.get(2) == fs.get(2)
    assert clone.accepts(1, 0x123) and not clone.accepts(1, 0x456)


def test_filter_set_rejects_bad_channel():
    fs = FilterSet()
    with pytest.raises(ValueError):
        fs.set(3, ChannelFilter())


def test_filter_set_rejects_bad_range():
    with pytest.raises(ValueError):
        RangeFilter(low=0x200, high=0x100)


def test_filter_set_rejects_too_many_hw_filters():
    with pytest.raises(ValueError):
        ChannelFilter(hw=tuple(HwFilter(i, 0x7FF) for i in range(15)))


# --------------------------------------------------- device programming


def test_device_filter_commands_slot_split():
    # spec: 28 filters on dual-channel devices, 0-13 = ch1, 14-27 = ch2
    ch1 = (HwFilter(0x100, 0x7FF), HwFilter(0x200, 0x7FF))
    cmds = device_filter_commands(1, ch1)
    assert cmds == [b"F00000000100\r", b"f000000007FF\r",
                    b"F01000000200\r", b"f010000007FF\r"]
    ch2 = device_filter_commands(2, ch1)
    assert ch2[0] == b"F0E000000100\r"  # slot 14 = 0x0E for ch2
    assert ch2[1] == b"f0E0000007FF\r"


def test_device_filter_commands_frame_type_digit():
    cmds = device_filter_commands(1, (HwFilter(0x18DAF110, 0),))
    assert cmds[0] == b"F00118DAF110\r"   # t=1 for 29-bit id
    assert cmds[1] == b"f00100000000\r"   # mask value 0


def test_device_filter_commands_empty():
    assert device_filter_commands(1, ()) == []


def test_device_filter_commands_clear_slots():
    # MED-4 shrinking: slots beyond the new hw list must be disabled
    # with FR, or the device keeps passing frames through stale masks.
    ch = (HwFilter(0x100, 0x7FF), HwFilter(0x200, 0x7FF))
    cmds = device_filter_commands(1, ch, clear_slots=5)
    assert cmds[:4] == [b"F00000000100\r", b"f000000007FF\r",
                        b"F01000000200\r", b"f010000007FF\r"]
    assert cmds[4:] == [b"FR02\r", b"FR03\r", b"FR04\r"]


def test_device_filter_commands_clear_slots_ch2_offsets():
    # pure-disable path (filter_configure clear=True): slots start at
    # the channel base (14 for ch2); clear_slots is a PER-CHANNEL count.
    cmds = device_filter_commands(2, (), clear_slots=4)
    assert cmds == [b"FR0E\r", b"FR0F\r", b"FR10\r", b"FR11\r"]


def test_device_filter_commands_clear_slots_below_hw_is_noop():
    ch = (HwFilter(0x100, 0x7FF), HwFilter(0x200, 0x7FF))
    cmds = device_filter_commands(1, ch, clear_slots=1)
    assert len(cmds) == 4        # id/mask pairs only, no FR


def test_device_filter_commands_clear_slots_out_of_range():
    with pytest.raises(ValueError):
        device_filter_commands(1, (), clear_slots=15)   # > 14 slots
