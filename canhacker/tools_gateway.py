"""Gateway MCP tools (P6.3/P6.4): configure, control, status, persist."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from . import protocol
from .gateway import (
    GatewayChannelConfig,
    GatewayConfig,
    GatewayFilter,
    gateway_commands,
)
from .harness import ServerState, guard

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


def register_gateway_tools(server: MCPServer,
                           state: ServerState) -> None:

    @server.tool()
    @guard(state)
    def gateway_configure(channel: int, enabled: bool,
                          rule: int | None = None,
                          filters: list[dict] | None = None) -> dict:
        """Set the forwarding rules for one SOURCE channel (P6.3).

        ``rule``: None = pass everything, 0 = pass only allowed,
        1 = pass all except forbidden (filters then block).
        ``filters``: ``[{"id": int, "mask": int}]`` -- up to 16 per
        channel, programmed on the device (gR/gF/gf/gS) when a
        session is connected. Replaces the channel's old config;
        stale tail filter slots are disabled on the device.
        """
        new_filters = []
        for position, item in enumerate(filters or ()):
            if "id" not in item:
                raise ValueError(
                    f"gateway filter #{position} needs an 'id' key, "
                    f"got {item}")
            new_filters.append(
                GatewayFilter(int(item["id"]), int(item.get("mask", 0))))
        channel_config = GatewayChannelConfig(
            channel=channel, enabled=enabled, rule=rule,
            filters=tuple(new_filters))
        previous = state.gateway.get(channel)
        state.gateway.set(channel_config)
        commands: list[bytes] = []
        if state.session is not None:
            commands = gateway_commands(
                channel_config, clear_slots=len(previous.filters))
            state.session.fire_commands(commands)
        return {"channel": channel,
                "gateway": channel_config.to_dict(),
                "device_commands": len(commands)}

    @server.tool()
    @guard(state)
    def gateway_control(channel: int, on: bool) -> dict:
        """Start/stop forwarding for a source channel (P6.4).

        Toggles the G command only; filters and rule stay as
        configured by gateway_configure.
        """
        current = state.gateway.get(channel)
        updated = GatewayChannelConfig(
            channel=channel, enabled=on, rule=current.rule,
            filters=current.filters)
        state.gateway.set(updated)
        programmed = 0
        if state.session is not None:
            state.session.fire_commands(
                [protocol.cmd_gateway(channel, on, rule=current.rule)])
            programmed = 1
        return {"channel": channel, "enabled": on,
                "device_commands": programmed}

    @server.tool()
    @guard(state)
    def gateway_status() -> dict:
        """Current forwarding rules for both source channels."""
        return {"gateway": {str(channel):
                            state.gateway.get(channel).to_dict()
                            for channel in (1, 2)}}

    @server.tool()
    @guard(state)
    def gateway_save(path: str) -> dict:
        """Save the whole gateway config to a JSON file (CBA parity)."""
        Path(path).write_text(state.gateway.to_json(),
                              encoding="utf-8")
        return {"saved": path}

    @server.tool()
    @guard(state)
    def gateway_load(path: str) -> dict:
        """Load a gateway config from JSON (replaces current).

        When a session is connected the loaded config is reprogrammed
        on the device right away (stale filter slots disabled), so
        host state and device state never diverge (MED-4).
        """
        previous = state.gateway
        state.gateway = GatewayConfig.from_json(
            Path(path).read_text(encoding="utf-8"))
        programmed = 0
        if state.session is not None:
            commands: list[bytes] = []
            for channel in (1, 2):
                old = previous.get(channel)
                new = state.gateway.get(channel)
                commands += gateway_commands(
                    new, clear_slots=len(old.filters))
            state.session.fire_commands(commands)
            programmed = len(commands)
        return {"loaded": path, "device_commands": programmed,
                "gateway": {str(channel):
                            state.gateway.get(channel).to_dict()
                            for channel in (1, 2)}}