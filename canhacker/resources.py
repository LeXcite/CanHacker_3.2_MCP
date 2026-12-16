"""MCP resources (P7.2): device info, protocol spec, traces, DBCs, configs.

Resource URIs:
- ``device://info``      -- session state + identity (JSON)
- ``protocol://spec``    -- text-protocol quick reference (English)
- ``trace://{+path}``    -- raw TEXT v2/v3 trace file content
- ``dbc://{+path}``      -- raw DBC file content
- ``filters://current``  -- live channel filter set (JSON)
- ``gateway://current``  -- live gateway config (JSON)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from mcp.server.mcpserver import ResourceSecurity

from .harness import ServerState, identity_dict

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

# Client URIs carry absolute Windows paths (user archive, fixtures),
# so the default reject-absolute-paths policy is lifted for {+path}.
_PATH_SECURITY = ResourceSecurity(reject_absolute_paths=False)

#: Embedded quick reference so the resource works without the repo.
_SPEC_SUMMARY = """\
CAN-Hacker 3.2 text protocol (2021-12 spec; live device fw 2.2.8.67,
V answers "VG_23_11_2021")

Commands are short ASCII strings terminated by CRLF on the USB CDC
port. Ack policy (fw 2.2.8.67, live probes): config/TX commands
(S/O/C/U/G/F/f/t...) answer with a lone CR; U answers with BEL
(\\x07); identity queries answer with text. The driver tolerates both
dialects -- the older bootloader fw (VB_2020_11_10r) answered only
S/C with "Y" and stayed silent for everything else -- so
fire-and-forget commands consume any ack that arrives, and silence
means success.

Command map (see docs/reference/text-protocol-ru.txt for the full RU
spec; "!"-prefixed variants are CAN-FD, not wired on this H01 device):
  V / VS / VH           identity queries (version / serial / hardware)
  L / P                 registration label / pass (probe-discovered)
  S<c><ii>              set channel speed (index into SPEED_BPS)
  C<c>                  close channel
  O<c><0|1>             open channel (0 normal, 1 listen-only)
  L<c>                  listen-only open (collides with the L label!)
  t<c><id><l><data>     send frame: t 11-bit, T 29-bit, d/D FD, b/B
                        FD+BRS, r/R RTR (no data)
  U<c><0|1>             120 Ohm terminator on/off
  F<ii><t><val> / f...  hardware filter id/mask; FR<ii> disable
  G<c><s>[r]            gateway forwarding from channel c (0/1, rule)
  gF/gf/gS/gR<c><ii>    gateway filter id/mask/enable/disable

RX frames arrive as lines: <head><channel><id-hex><dlc-hex>
<data-hex><4-digit HEX ms timestamp>. The timestamp is a device-wide
counter wrapping at 60000 ms; the session reconstructs it to a
monotonic value. Unterminated bursts are flushed after a quiet
period (the firmware answers V without CRLF sometimes).
"""


def register_resources(server: MCPServer,
                       state: ServerState) -> None:

    @server.resource("device://info", name="device-info",
                     description="Device session state + identity",
                     mime_type="application/json")
    def device_info() -> str:
        session = state.session
        if session is None:
            payload = {"connected": False, "port": state.port}
        else:
            identity = session.identity
            payload = {
                "connected": True,
                "port": state.port,
                "state": session.state.value,
                "identity": (identity_dict(identity) if identity
                             else None),
                "channels": {str(channel):
                             session.channel_state(channel).value
                             for channel in (1, 2)},
            }
        return json.dumps(payload, indent=2, sort_keys=True)

    @server.resource("protocol://spec", name="protocol-spec",
                     description="CAN-Hacker text protocol quick reference",
                     mime_type="text/plain")
    def protocol_spec() -> str:
        return _SPEC_SUMMARY

    @server.resource("trace://{+path}", name="trace-file",
                     description="Raw TEXT v2/v3 trace file content",
                     mime_type="text/plain", security=_PATH_SECURITY)
    def trace_file(path: str) -> str:
        return Path(path).read_text(encoding="utf-8", errors="replace")

    @server.resource("dbc://{+path}", name="dbc-file",
                     description="Raw DBC file content",
                     mime_type="text/plain", security=_PATH_SECURITY)
    def dbc_file(path: str) -> str:
        return Path(path).read_text(encoding="utf-8", errors="replace")

    @server.resource("filters://current", name="filters-current",
                     description="Live per-channel filter set",
                     mime_type="application/json")
    def filters_current() -> str:
        return state.filters.to_json()

    @server.resource("gateway://current", name="gateway-current",
                     description="Live gateway forwarding config",
                     mime_type="application/json")
    def gateway_current() -> str:
        return state.gateway.to_json()