"""MCP prompts (P7.3): guided workflows for the agent.

Each prompt returns user-role messages that steer a session through
one of the CarBUSAnalyzer workflows: capture, DBC exploration, trace
analysis, bomber sweep, firmware upgrade.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


def _messages(text: str) -> list[dict]:
    return [{"role": "user", "content": text}]


def register_prompts(server: "MCPServer", state) -> None:

    @server.prompt()
    def capture_session(duration: float = 5.0, aggregate: bool = False,
                        save_as: str | None = None) -> list[dict]:
        """Guided capture: connect, configure, capture, report stats."""
        extra = ""
        if aggregate:
            extra += (" Fold the frames into unique messages with the "
                      "changed-byte mask (aggregate=True).\n")
        if save_as:
            extra += f" Save the kept frames as a trace: {save_as}\n"
        return _messages(
            "Run a CAN capture session on the CAN-Hacker device:\n"
            "1. device_connect (COM8) and read the identity.\n"
            "2. channel_configure both channels to the bus speed "
            "(speed_index 10 = 500 kbit/s unless told otherwise), "
            "then channel_open.\n"
            f"3. capture for {duration} seconds.{extra}"
            "4. Report the per-channel rate and bus-load estimates "
            "from the capture payload; if the bus was quiet, say so "
            "and suggest the loopback self-test.")

    @server.prompt()
    def dbc_explore(dbc_path: str) -> list[dict]:
        """Guided DBC exploration: load, list, inspect signals."""
        return _messages(
            f"Explore the DBC database {dbc_path}:\n"
            "1. dbc_load it and report message/signal counts and "
            "whether strict or loose parsing was needed.\n"
            "2. dbc_list the first pages of messages.\n"
            "3. Pick one interesting message (multiplexed or with a "
            "value table if present) and dbc_message it; explain its "
            "signals, factors, offsets and value descriptions.")

    @server.prompt()
    def trace_analysis(trace_path: str,
                       dbc_path: str | None = None) -> list[dict]:
        """Guided trace analysis: read, query, optionally decode."""
        decode = (f"\n4. dbc_load {dbc_path} and dbc_decode_rows the "
                  "trace against it; summarise the decoded signals."
                  if dbc_path else "")
        return _messages(
            f"Analyse the trace file {trace_path}:\n"
            "1. trace_read it; report the format version, row count "
            "and time span.\n"
            "2. trace_query to find the busiest IDs (or a specific "
            "ID range if relevant).\n"
            "3. Summarise the traffic: unique IDs, rates, "
            "comments/markers if any." + decode)

    @server.prompt()
    def bomber_sweep(id_start: int, id_end: int,
                     channel: int = 1) -> list[dict]:
        """Guided bomber sweep with progress reporting."""
        return _messages(
            f"Sweep CAN IDs 0x{id_start:X}..0x{id_end:X} on channel "
            f"{channel} with the bomber:\n"
            "1. device_connect + channel_open if not connected.\n"
            "2. bomber_start with the range (default pattern: zeros, "
            "dlc 8); for long ranges poll bomber_status until "
            "finished.\n"
            "3. Report the found IDs; for each found ID suggest a "
            "dbc_message lookup if a DBC is loaded.\n"
            "4. If nothing answers, suggest checking the bus wiring "
            "and the self-test loopback.")

    @server.prompt()
    def firmware_upgrade() -> list[dict]:
        """Guided firmware upgrade preparation (UBT)."""
        return _messages(
            "Prepare a firmware upgrade for the CAN-Hacker device:\n"
            "1. firmware_list to inventory the .fw/.fw2 packages in "
            "the vendor tree; report devices, versions and options.\n"
            "2. Identify the package matching the device identity "
            "(device_status: VH hardware code, current firmware "
            "version from V).\n"
            "3. Remember the sacred rule: flashing happens through "
            "the UBT utility (force-boot jumper CLK-GND on XP1) -- "
            "list the steps for the user rather than flashing "
            "blindly (P6.6 is still pending).")