"""Channel filters (P3.2): HW ID+mask, ID ranges, JSON persistence.

CarBUSAnalyzer parity: hardware filters (TdlgHWFilterEdit -- device
side, ``F``/``f``/``FR`` commands) and range filters with exclusion
(TdlgRangeFilterEdit/Ex -- host side, applied to captured frames).

Device slot layout (spec "Работа с фильтрами", extension index 0,
dual-channel): 28 filters total -- slots 0-13 belong to channel 1,
14-27 to channel 2. Filter type digit: 0 = 11-bit, 1 = 29-bit.

The whole FilterSet serializes to JSON so it can be saved to file
(like the CBA gateway configuration).
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass

from . import protocol

#: HW filter slots per channel (dual-channel device, ext index 0).
SLOTS_PER_CHANNEL = 14

#: Channel 2 filter slots start here (spec: 14-27).
_CHANNEL2_BASE = 14

_ID_MAX = 0x1FFF_FFFF  # 29-bit space
_ID_11_MAX = 0x7FF


@dataclass(frozen=True)
class HwFilter:
    """Hardware filter: a frame passes when ``(id & mask) == (value & mask)``.

    ``mask`` bits set to 1 are compared; mask 0 accepts every frame.
    ``frame_type`` follows the spec digit: 0 for 11-bit ids/masks,
    1 when either touches the 29-bit space.
    """

    frame_id: int
    mask: int = 0

    def __post_init__(self) -> None:
        for name, value in (("frame_id", self.frame_id),
                            ("mask", self.mask)):
            if not 0 <= value <= _ID_MAX:
                raise ValueError(
                    f"{name} 0x{value:X} out of 29-bit range")
        # precomputed filter side of the comparison (cycle H): the
        # masked value never changes, only the candidate frame does
        object.__setattr__(self, "_masked_id", self.frame_id & self.mask)

    @property
    def frame_type(self) -> int:
        return 1 if (self.frame_id | self.mask) > _ID_11_MAX else 0

    def accepts(self, frame_id: int) -> bool:
        return (frame_id & self.mask) == self._masked_id

    def to_dict(self) -> dict:
        return {"id": self.frame_id, "mask": self.mask}

    @classmethod
    def from_dict(cls, data: dict) -> HwFilter:
        return cls(frame_id=int(data["id"]), mask=int(data.get("mask", 0)))


@dataclass(frozen=True)
class RangeFilter:
    """Inclusive ID range; ``exclude=True`` blocks the range instead."""

    low: int
    high: int
    exclude: bool = False

    def __post_init__(self) -> None:
        if not 0 <= self.low <= self.high <= _ID_MAX:
            raise ValueError(
                f"range 0x{self.low:X}..0x{self.high:X} is not ordered "
                "or out of bounds")

    def accepts(self, frame_id: int) -> bool:
        return self.low <= frame_id <= self.high

    def to_dict(self) -> list[int | bool]:
        return [self.low, self.high, self.exclude]

    @classmethod
    def from_dict(cls, data: Iterable) -> RangeFilter:
        low, high = int(data[0]), int(data[1])
        exclude = bool(data[2]) if len(data) > 2 else False
        return cls(low=low, high=high, exclude=exclude)


@dataclass(frozen=True)
class ChannelFilter:
    """One channel's filter combination.

    Pass semantics: a frame passes when it matches ANY hw filter (or
    the hw list is empty), lies inside ANY include range (or there are
    no include ranges), and lies inside NO exclude range.
    """

    hw: tuple[HwFilter, ...] = ()
    ranges: tuple[RangeFilter, ...] = ()
    ranges_exclude: tuple[RangeFilter, ...] = ()

    def __post_init__(self) -> None:
        if len(self.hw) > SLOTS_PER_CHANNEL:
            raise ValueError(
                f"{len(self.hw)} hw filters exceed the "
                f"{SLOTS_PER_CHANNEL} device slots per channel")
        # precomputed halves (cycle H): accepts() runs per captured
        # frame, the include/exclude split never changes
        object.__setattr__(
            self, "_includes",
            tuple(r for r in self.ranges if not r.exclude))
        object.__setattr__(
            self, "_excludes",
            tuple(r for r in self.ranges_exclude if r.exclude))

    def accepts(self, frame_id: int) -> bool:
        if self.hw and not any(h.accepts(frame_id) for h in self.hw):
            return False
        includes = self._includes
        if includes and not any(r.accepts(frame_id) for r in includes):
            return False
        return not any(r.accepts(frame_id) for r in self._excludes)

    def to_dict(self) -> dict:
        return {
            "hw": [h.to_dict() for h in self.hw],
            "ranges": [r.to_dict() for r in self.ranges
                       if not r.exclude],
            "exclude_ranges": [r.to_dict() for r in self.ranges_exclude
                               if r.exclude],
        }

    @classmethod
    def from_dict(cls, data: dict) -> ChannelFilter:
        return cls(
            hw=tuple(HwFilter.from_dict(h) for h in data.get("hw", ())),
            ranges=tuple(RangeFilter.from_dict(r)
                         for r in data.get("ranges", ())),
            ranges_exclude=tuple(
                RangeFilter.from_dict(r)
                for r in data.get("exclude_ranges", ())),
        )


class FilterSet:
    """Per-channel filters (1 and 2), JSON-serializable."""

    def __init__(self,
                 filters: dict[int, ChannelFilter] | None = None) -> None:
        self._filters: dict[int, ChannelFilter] = {
            1: ChannelFilter(),
            2: ChannelFilter(),
        }
        if filters:
            for channel, channel_filter in filters.items():
                self.set(channel, channel_filter)

    def get(self, channel: int) -> ChannelFilter:
        self._check_channel(channel)
        return self._filters[channel]

    def set(self, channel: int, channel_filter: ChannelFilter) -> None:
        self._check_channel(channel)
        self._filters[channel] = channel_filter

    def accepts(self, channel: int, frame_id: int) -> bool:
        return self.get(channel).accepts(frame_id)

    @staticmethod
    def _check_channel(channel: int) -> None:
        if channel not in (1, 2):
            raise ValueError(f"channel must be 1 or 2, got {channel}")

    def to_json(self) -> str:
        return json.dumps({str(channel): channel_filter.to_dict()
                           for channel, channel_filter
                           in sorted(self._filters.items())},
                          sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> FilterSet:
        data = json.loads(text)
        filters = {int(channel): ChannelFilter.from_dict(value)
                   for channel, value in data.items()}
        return cls(filters)


# --------------------------------------------------- device programming


def device_filter_commands(channel: int,
                           hw_filters: tuple[HwFilter, ...],
                           clear_slots: int = 0) -> list[bytes]:
    """``F``/``f`` commands programming a channel's hw filters.

    Slot layout per spec: channel 1 uses slots 0-13, channel 2 uses
    14-27. Id and mask commands come as pairs per filter.

    ``clear_slots`` is the slot count the channel had BEFORE this
    programming (the caller's previous hw count): every slot from
    ``len(hw_filters)`` up to it is disabled with ``FR`` so the device
    stops passing frames through stale masks (MED-4). A value below
    ``len(hw_filters)`` disables nothing.
    """
    if channel not in (1, 2):
        raise ValueError(f"channel must be 1 or 2, got {channel}")
    if len(hw_filters) > SLOTS_PER_CHANNEL:
        raise ValueError(
            f"{len(hw_filters)} hw filters exceed {SLOTS_PER_CHANNEL} "
            "slots per channel")
    if not 0 <= clear_slots <= SLOTS_PER_CHANNEL:
        raise ValueError(
            f"clear_slots {clear_slots} out of 0..{SLOTS_PER_CHANNEL}")
    base = 0 if channel == 1 else _CHANNEL2_BASE
    commands: list[bytes] = []
    for offset, hw_filter in enumerate(hw_filters):
        slot = base + offset
        commands.append(protocol.cmd_filter_id(
            slot, hw_filter.frame_type, hw_filter.frame_id))
        commands.append(protocol.cmd_filter_mask(
            slot, hw_filter.frame_type, hw_filter.mask))
    for slot in range(len(hw_filters), clear_slots):
        commands.append(protocol.cmd_filter_off(base + slot))
    return commands
