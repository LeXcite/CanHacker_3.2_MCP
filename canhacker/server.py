"""MCP server entry point (stdio transport).

Assembles the canhacker stack as MCP tools: device session
(connect/channels/send/receive/capture), traces (read/query/write),
and DBC decoding (registry/index/decode).

Lifecycle: the server is registered enabled; an idle watchdog
(CANHACKER_IDLE_TIMEOUT_S, default 600 s) shuts it down when no
tool call arrives, and OpenCode respawns it lazily on the next
call -- nothing lingers between tasks.

Run:  python -m canhacker
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from .harness import ServerState
from .idle import build_watchdog
from .prompts import register_prompts
from .resources import register_resources
from .tools_bomber import register_bomber_tools
from .tools_dbc import register_dbc_tools
from .tools_device import register_device_tools
from .tools_filters import register_filters_tools
from .tools_firmware import register_firmware_tools
from .tools_gateway import register_gateway_tools
from .tools_traces import register_trace_tools

_INSTRUCTIONS = """\
CAN-Hacker 3.2 device server (dual-channel CAN over USB CDC).

Typical flow: device_connect -> channel_configure (speed BEFORE open,
the device latches config after channel_open) -> channel_open ->
can_send / can_receive / capture. Traces and DBCs are file-based and
need no device: trace_read / trace_query / trace_write, dbc_load ->
dbc_list / dbc_message / dbc_decode / dbc_decode_rows.

Advanced families: filters (HW id+mask, ranges), transmit (periodic
tasks), bomber (ID sweeps), gateway (channel forwarding rules),
firmware_list (.fw/.fw2 packages), dbc_crc_template (Tank 500 /
Haval F7 / byte 44-45 counters). Resources expose device info, the
protocol spec, trace/dbc files and live filter/gateway state; prompts
guide capture, DBC exploration, trace analysis, bomber sweeps and
firmware upgrades.

Every tool returns {"ok": true, ...} or
{"ok": false, "error": ..., "error_type": ...}.

Lifecycle: the server exits itself after the idle timeout passes
with no tool calls (default ~10 min, CANHACKER_IDLE_TIMEOUT_S); the
next tool call transparently respawns it (~1 s). Device sessions do
not survive the exit -- call device_connect again.
"""


def build_server(state: ServerState | None = None) -> MCPServer:
    """Build the canhacker MCP server over the given state."""
    if state is None:
        state = ServerState()
    server = MCPServer(
        name="canhacker",
        title="CAN Hacker",
        version="0.2.0",
        description=("Drive the CAN-Hacker 3.2 device: channels, "
                     "capture, transmit, bombers, gateway, filters, "
                     "traces, DBC decode, firmware listing."),
        instructions=_INSTRUCTIONS,
    )
    register_device_tools(server, state)
    register_filters_tools(server, state)
    register_bomber_tools(server, state)
    register_gateway_tools(server, state)
    register_firmware_tools(server, state)
    register_trace_tools(server, state)
    register_dbc_tools(server, state)
    register_resources(server, state)
    register_prompts(server)
    return server


def main() -> None:
    state = ServerState()
    server = build_server(state)
    watchdog = build_watchdog(state)
    state.attach_idle_watchdog(watchdog)
    watchdog.start()
    server.run(transport="stdio")