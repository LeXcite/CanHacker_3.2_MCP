"""Domain models: CAN frames, device identity, speed tables.

All models are frozen (immutable) -- the codebase convention is to create
new objects rather than mutate existing ones.
"""
from __future__ import annotations

from enum import IntEnum
from typing import Optional

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


# ---------------------------------------------------------------- speeds

class SpeedIndex(IntEnum):
    """Index for the classic-CAN speed command ``S<channel><index>``."""

    K10 = 0
    K20 = 1
    K33 = 2
    K50 = 3
    K62 = 4
    K83 = 5
    K100 = 6
    K125 = 7
    K250 = 8
    K400 = 9
    K500 = 10
    K800 = 11
    M1000 = 12
    K95 = 13


#: index -> bitrate in bit/s (protocol spec 2021-12, section "Установка
#: скорости CAN"; the spec writes 33.333/83.333/95.238 kbit/s).
SPEED_BPS: dict[int, int] = {
    0: 10_000,
    1: 20_000,
    2: 33_333,
    3: 50_000,
    4: 62_500,
    5: 83_333,
    6: 100_000,
    7: 125_000,
    8: 250_000,
    9: 400_000,
    10: 500_000,
    11: 800_000,
    12: 1_000_000,
    13: 95_238,
}


class FdSpeedIndex(IntEnum):
    """Index for the CAN-FD speed command ``!S<channel><index>``."""

    FD500K = 0
    FD1M = 1
    FD2M = 2
    FD4M = 3
    FD5M = 4
    FD8M = 5


FD_SPEED_BPS: dict[int, int] = {
    0: 500_000,
    1: 1_000_000,
    2: 2_000_000,
    3: 4_000_000,
    4: 5_000_000,
    5: 8_000_000,
}

#: Legal CAN-FD payload lengths (bytes).
FD_DATA_LENGTHS: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 7, 8,
                                    12, 16, 20, 24, 32, 48, 64)


# ---------------------------------------------------------------- frames

class CanFrame(BaseModel):
    """One CAN frame, wire-format agnostic.

    ``channel`` is 1 or 2 (the device's physical CAN channels).
    ``extended_id`` selects the 29-bit ID space (wire commands T/D/B).
    ``rtr`` marks a remote frame (no payload; ``dlc`` required).
    ``fd``/``brs`` mark CAN-FD data frames (payload length from
    ``FD_DATA_LENGTHS``; ``brs`` requires ``fd``).
    ``timestamp_ms`` is set on received frames only (4-digit device
    timestamp in milliseconds).
    """

    model_config = ConfigDict(frozen=True)

    channel: int
    frame_id: int
    data: bytes = b""
    extended_id: bool = False
    rtr: bool = False
    fd: bool = False
    brs: bool = False
    dlc: Optional[int] = None
    timestamp_ms: Optional[int] = None

    @field_validator("channel")
    @classmethod
    def _check_channel(cls, value: int) -> int:
        if value not in (1, 2):
            raise ValueError(f"channel must be 1 or 2, got {value}")
        return value

    @model_validator(mode="after")
    def _check_frame(self) -> "CanFrame":
        limit = 0x1FFF_FFFF if self.extended_id else 0x7FF
        if not 0 <= self.frame_id <= limit:
            space = "29" if self.extended_id else "11"
            raise ValueError(
                f"frame_id 0x{self.frame_id:X} out of {space}-bit range")
        if self.brs and not self.fd:
            raise ValueError("brs requires fd")
        if self.rtr:
            if self.data:
                raise ValueError("rtr frame carries no data payload")
            if self.dlc is None:
                raise ValueError("rtr frame requires dlc")
            if not 0 <= self.dlc <= 8:
                raise ValueError(f"rtr dlc must be 0..8, got {self.dlc}")
        else:
            if self.dlc is not None and self.dlc != len(self.data):
                raise ValueError("dlc must equal len(data) on data frames")
            if self.fd:
                if len(self.data) not in FD_DATA_LENGTHS:
                    raise ValueError(
                        f"fd payload length {len(self.data)} not in "
                        f"{FD_DATA_LENGTHS}")
            elif len(self.data) > 8:
                raise ValueError("classic CAN payload max 8 bytes")
        if self.timestamp_ms is not None and self.timestamp_ms < 0:
            raise ValueError("timestamp_ms must be >= 0")
        return self


# ------------------------------------------------------------- identity

#: Hardware family codes from the VH response (spec section "Запрос
#: идентификатора устройства": X = обобщающий код устройства).
DEVICE_FAMILY_NAMES: dict[int, str] = {
    1: "can-hacker-3.x",
    2: "single-channel",
    3: "ch-p",
    4: "single-channel-with-terminator",
}


class HardwareId(BaseModel):
    """Parsed ``VH`` response: ``H<Y><X>``.

    Y = extension flag (0 none, 1 CAN-FD support).
    X = family code (see ``DEVICE_FAMILY_NAMES``).
    """

    model_config = ConfigDict(frozen=True)

    extensions: int
    family: int

    @classmethod
    def parse(cls, text: str) -> "HardwareId":
        text = text.strip()
        if len(text) < 3 or text[0] != "H":
            raise ValueError(f"bad hardware id {text!r}")
        y, x = text[1], text[2]
        if not y.isdigit() or not x.isdigit():
            raise ValueError(f"bad hardware id {text!r}")
        return cls(extensions=int(y), family=int(x))

    @property
    def can_fd(self) -> bool:
        return self.extensions == 1

    @property
    def family_name(self) -> str:
        return DEVICE_FAMILY_NAMES.get(self.family, "unknown")


class DeviceIdentity(BaseModel):
    """Everything readable from the device at connect time.

    ``serial_number``: ``VS``/``N`` response. The live device answers
    ``S0000000000000E89`` (leading ``S`` + 16 hex digits); the spec
    example shows the bare 16 hex digits. The parser strips the prefix;
    the model stores the bare digits.
    ``label``/``pass_key``: registration data (``L``/``P``), device-side.
    """

    model_config = ConfigDict(frozen=True)

    firmware_version: str
    serial_number: str
    hardware: HardwareId
    label: Optional[str] = None
    pass_key: Optional[str] = None