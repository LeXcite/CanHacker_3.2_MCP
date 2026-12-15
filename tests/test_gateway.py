"""Gateway tests (P6.3/P6.4): forwarding rules + device commands + JSON."""
from __future__ import annotations

import pytest

from canhacker.gateway import (
    GatewayChannelConfig,
    GatewayConfig,
    GatewayFilter,
    gateway_commands,
)


def test_gateway_filter_frame_type_and_accepts():
    f = GatewayFilter(frame_id=0x123, mask=0x700)
    assert f.frame_type == 0
    assert f.accepts(0x123) and not f.accepts(0x523)
    big = GatewayFilter(frame_id=0x18DAF110)
    assert big.frame_type == 1


def test_gateway_channel_validation():
    with pytest.raises(ValueError):
        GatewayChannelConfig(channel=3)
    with pytest.raises(ValueError):
        GatewayChannelConfig(channel=1, rule=2)
    with pytest.raises(ValueError):
        GatewayChannelConfig(
            channel=1,
            filters=tuple(GatewayFilter(i, 0x7FF) for i in range(17)))


def test_gateway_commands_exact_bytes():
    cfg = GatewayChannelConfig(
        channel=1, enabled=True, rule=1,
        filters=(GatewayFilter(0x123, 0x7FF),))
    assert gateway_commands(cfg) == [
        b"G111\r",             # G<ch><s><rule>
        b"gR100\r",            # disable filter before reconfiguring
        b"gF10000000123\r",    # identifier
        b"gf100000007FF\r",    # mask
        b"gS1000\r",           # enable (type 0 = 11-bit)
    ]


def test_gateway_commands_off_and_default_rule():
    assert gateway_commands(GatewayChannelConfig(channel=2,
                                                 enabled=False)) == \
        [b"G20\r"]
    cfg = GatewayChannelConfig(channel=1, enabled=True)   # rule=None
    assert gateway_commands(cfg) == [b"G11\r"]


def test_gateway_commands_clears_trailing_slots():
    """HIGH-2: shrinking a filter set disables the stale tail slots."""
    cfg = GatewayChannelConfig(
        channel=1, enabled=True,
        filters=(GatewayFilter(0x100), GatewayFilter(0x101)))
    commands = gateway_commands(cfg, clear_slots=5)
    # the two new filters keep their disable-before-configure pairs
    assert commands.count(b"gR100\r") == 1
    assert commands.count(b"gR101\r") == 1
    # stale slots 2..4 are disabled after reconfiguration
    assert b"gR102\r" in commands
    assert b"gR103\r" in commands
    assert b"gR104\r" in commands
    assert commands.index(b"gR102\r") > commands.index(b"gS1010\r")


def test_gateway_config_json_round_trip():
    cfg = GatewayConfig()
    cfg.set(GatewayChannelConfig(
        channel=1, enabled=True, rule=0,
        filters=(GatewayFilter(0x100, 0x7FF),
                 GatewayFilter(0x18DAF110, 0),)))
    cfg.set(GatewayChannelConfig(channel=2, enabled=False))
    clone = GatewayConfig.from_json(cfg.to_json())
    assert clone.get(1) == cfg.get(1)
    assert clone.get(2) == cfg.get(2)


def test_gateway_config_defaults_pass_everything():
    cfg = GatewayConfig()
    assert cfg.get(1).enabled is False
    assert cfg.get(1).filters == ()
    with pytest.raises(ValueError):
        cfg.set(GatewayChannelConfig(channel=5))