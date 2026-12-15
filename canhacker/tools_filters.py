"""Filter MCP tools (P3.2): configure, status, JSON save/load."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from . import protocol
from .filters import (
    ChannelFilter,
    FilterSet,
    HwFilter,
    RangeFilter,
    device_filter_commands,
)
from .harness import ServerState, guard

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


def _base_slot(channel: int) -> int:
    return 0 if channel == 1 else 14


def register_filters_tools(server: MCPServer,
                           state: ServerState) -> None:

    @server.tool()
    @guard
    def filter_configure(
        channel: int,
        hw: list[dict] | None = None,
        ranges: list[list] | None = None,
        exclude_ranges: list[list] | None = None,
        clear: bool = False,
    ) -> dict:
        """Set a channel's filter combination (replaces the old one).

        ``hw``: ``[{"id": int, "mask": int}]`` device hardware filters
        (slots 0-13 / 14-27; programmed on the device with F/f when a
        session is connected). ``ranges`` / ``exclude_ranges``:
        host-side ``[[low, high], ...]`` applied during capture.

        An OMITTED key keeps the previous value (MED-3 -- no silent
        wipe); an explicit empty list resets that part. ``clear=True``
        resets the whole channel to accept everything.
        """
        previous = state.filters.get(channel)
        if clear:
            channel_filter = ChannelFilter()
        else:
            channel_filter = ChannelFilter(
                hw=(tuple(HwFilter(int(item["id"]), int(item.get("mask", 0)))
                          for item in hw)
                    if hw is not None else previous.hw),
                ranges=(tuple(RangeFilter(int(row[0]), int(row[1]))
                              for row in ranges)
                        if ranges is not None else previous.ranges),
                ranges_exclude=(
                    tuple(RangeFilter(int(row[0]), int(row[1]), True)
                          for row in exclude_ranges)
                    if exclude_ranges is not None
                    else previous.ranges_exclude),
            )
        state.filters.set(channel, channel_filter)

        commands: list[bytes] = []
        session = state.session
        if session is not None:
            if hw is not None:
                commands += device_filter_commands(
                    channel, channel_filter.hw)
                for slot in range(len(channel_filter.hw),
                                  len(previous.hw)):
                    commands.append(
                        protocol.cmd_filter_off(_base_slot(channel)
                                                + slot))
            elif clear:
                commands += [
                    protocol.cmd_filter_off(_base_slot(channel) + slot)
                    for slot in range(len(previous.hw))]
            if commands:
                session.fire_commands(commands)
        return {"channel": channel,
                "filter": channel_filter.to_dict(),
                "device_commands": len(commands)}

    @server.tool()
    @guard
    def filters_status() -> dict:
        """Current per-channel filter combination (JSON shape)."""
        return {"filters": {str(channel):
                            state.filters.get(channel).to_dict()
                            for channel in (1, 2)}}

    @server.tool()
    @guard
    def filter_save(path: str) -> dict:
        """Save the whole filter set to a JSON file."""
        Path(path).write_text(state.filters.to_json(),
                              encoding="utf-8")
        return {"saved": path}

    @server.tool()
    @guard
    def filter_load(path: str) -> dict:
        """Load a filter set from a JSON file (replaces current).

        When a session is connected the hw filters are reprogrammed
        on the device right away (stale slots disabled), so host state
        and device state never diverge (MED-4).
        """
        previous = state.filters
        state.filters = FilterSet.from_json(
            Path(path).read_text(encoding="utf-8"))
        programmed = 0
        if state.session is not None:
            commands: list[bytes] = []
            for channel in (1, 2):
                old = previous.get(channel)
                new = state.filters.get(channel)
                commands += device_filter_commands(channel, new.hw)
                for slot in range(len(new.hw), len(old.hw)):
                    commands.append(
                        protocol.cmd_filter_off(_base_slot(channel)
                                                + slot))
            if commands:
                state.session.fire_commands(commands)
                programmed = len(commands)
        return {"loaded": path, "device_commands": programmed,
                "filters": {str(channel):
                            state.filters.get(channel).to_dict()
                            for channel in (1, 2)}}
