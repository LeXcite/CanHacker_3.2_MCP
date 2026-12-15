"""Gateway (P6.3/P6.4): CH<->CH message forwarding with filters.

Spec ("Управление пробросом сообщений между каналами"):
- ``G<ch><s>[r]`` -- forwarding FROM channel ``ch``: ``s`` 0/1 on/off;
  ``r`` default rule 0 = pass only allowed, 1 = pass all except
  forbidden; omitted = pass everything.
- Up to 16 forwarding filters per channel: ``gR<ch><ii>`` (disable),
  ``gF<ch><ii><value>`` (id), ``gf<ch><ii><value>`` (mask),
  ``gS<ch><ii><t>`` (enable; t = 0 11-bit / 1 29-bit). A filter must
  be disabled before it is reconfigured -- the command list therefore
  always emits ``gR`` before ``gF``/``gf``/``gS``.

CBA parity: TdlgGatewayEdit rules saved to a file -- the whole
GatewayConfig serializes to JSON (gateway_save/gateway_load tools).
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from . import protocol

#: Forwarding filter slots per channel (spec: 16 per channel).
GW_SLOTS_PER_CHANNEL = 16

_ID_MAX = 0x1FFF_FFFF
_ID_11_MAX = 0x7FF


@dataclass(frozen=True)
class GatewayFilter:
    """Forwarding filter entry: ``(id & mask) == (value & mask)``."""

    frame_id: int
    mask: int = 0

    def __post_init__(self) -> None:
        for name, value in (("frame_id", self.frame_id),
                            ("mask", self.mask)):
            if not 0 <= value <= _ID_MAX:
                raise ValueError(
                    f"{name} 0x{value:X} out of 29-bit range")

    @property
    def frame_type(self) -> int:
        return 1 if (self.frame_id | self.mask) > _ID_11_MAX else 0

    def accepts(self, frame_id: int) -> bool:
        return (frame_id & self.mask) == (self.frame_id & self.mask)

    def to_dict(self) -> dict:
        return {"id": self.frame_id, "mask": self.mask}

    @classmethod
    def from_dict(cls, data: dict) -> GatewayFilter:
        return cls(frame_id=int(data["id"]), mask=int(data.get("mask", 0)))


@dataclass(frozen=True)
class GatewayChannelConfig:
    """One source channel's forwarding rule set."""

    channel: int
    enabled: bool = False
    #: None = pass everything; 0 = pass only allowed; 1 = pass all
    #: except forbidden (the filter list then blocks).
    rule: int | None = None
    filters: tuple[GatewayFilter, ...] = ()

    def __post_init__(self) -> None:
        if self.channel not in (1, 2):
            raise ValueError(
                f"channel must be 1 or 2, got {self.channel}")
        if self.rule is not None and self.rule not in (0, 1):
            raise ValueError(f"rule must be 0/1/None, got {self.rule}")
        if len(self.filters) > GW_SLOTS_PER_CHANNEL:
            raise ValueError(
                f"{len(self.filters)} filters exceed the "
                f"{GW_SLOTS_PER_CHANNEL} device slots per channel")

    def to_dict(self) -> dict:
        return {
            "channel": self.channel,
            "enabled": self.enabled,
            "rule": self.rule,
            "filters": [f.to_dict() for f in self.filters],
        }

    @classmethod
    def from_dict(cls, data: dict) -> GatewayChannelConfig:
        return cls(
            channel=int(data["channel"]),
            enabled=bool(data.get("enabled", False)),
            rule=(int(data["rule"]) if data.get("rule") is not None
                  else None),
            filters=tuple(GatewayFilter.from_dict(f)
                          for f in data.get("filters", ())),
        )


class GatewayConfig:
    """Per-source-channel gateway rules, JSON-serializable."""

    def __init__(self) -> None:
        self._channels: dict[int, GatewayChannelConfig] = {
            1: GatewayChannelConfig(channel=1),
            2: GatewayChannelConfig(channel=2),
        }

    def get(self, channel: int) -> GatewayChannelConfig:
        if channel not in (1, 2):
            raise ValueError(f"channel must be 1 or 2, got {channel}")
        return self._channels[channel]

    def set(self, channel_config: GatewayChannelConfig) -> None:
        self._channels[channel_config.channel] = channel_config

    def to_json(self) -> str:
        return json.dumps({str(channel): cfg.to_dict()
                           for channel, cfg
                           in sorted(self._channels.items())},
                          sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> GatewayConfig:
        config = cls()
        data = json.loads(text)
        for value in data.values():
            channel_config = GatewayChannelConfig.from_dict(value)
            config.set(channel_config)
        return config


def gateway_commands(channel_config: GatewayChannelConfig,
                     clear_slots: int = 0) -> list[bytes]:
    """Device commands programming one source channel's forwarding.

    Order matters: the G toggle first, then for every filter slot a
    disable (``gR``) before the id/mask/enable triple -- the spec
    requires a filter to be off before reconfiguration.

    ``clear_slots`` disables stale tail slots when the new filter
    set is SHORTER than the previously programmed one (the device
    would otherwise keep forwarding through the old ids/masks).
    """
    commands = [protocol.cmd_gateway(channel_config.channel,
                                     channel_config.enabled,
                                     rule=channel_config.rule)]
    for index, gateway_filter in enumerate(channel_config.filters):
        commands.append(
            protocol.cmd_gw_filter_disable(channel_config.channel, index))
        commands.append(
            protocol.cmd_gw_filter_id(channel_config.channel, index,
                                      gateway_filter.frame_id))
        commands.append(
            protocol.cmd_gw_filter_mask(channel_config.channel, index,
                                        gateway_filter.mask))
        commands.append(
            protocol.cmd_gw_filter_enable(
                channel_config.channel, index, gateway_filter.frame_type))
    for index in range(len(channel_config.filters), clear_slots):
        commands.append(
            protocol.cmd_gw_filter_disable(channel_config.channel, index))
    return commands