"""Trace MCP tools (read, query, write)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .harness import (
    ServerState,
    check_paging,
    guard,
    header_dict,
    row_dict,
)
from .models import CanFrame
from .traces import filter_rows, frames_to_trace, read_trace, write_trace

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


def register_trace_tools(server: MCPServer,
                         state: ServerState) -> None:

    @server.tool()
    @guard(state)
    def trace_read(path: str, offset: int = 0, limit: int = 50) -> dict:
        """Read a TEXT v2/v3 trace: header plus a page of rows."""
        check_paging(offset, limit)
        trace = read_trace(path)
        rows = (trace.rows[offset:offset + limit] if limit
                else trace.rows[offset:])
        return {
            "header": header_dict(trace.header),
            "rows": [row_dict(row) for row in rows],
            "total": len(trace.rows),
        }

    @server.tool()
    @guard(state)
    def trace_query(
        path: str,
        ids: list[int] | None = None,
        channels: list[int] | None = None,
        start_s: float | None = None,
        end_s: float | None = None,
        text: str | None = None,
        limit: int | None = None,
    ) -> dict:
        """Filter trace rows by ID / channel / time range / text.

        ``text`` searches comments and the ASCII field
        case-insensitively; all active criteria must match.
        """
        check_paging(0, limit if limit is not None else 0)
        trace = read_trace(path)
        rows = filter_rows(trace.rows, ids=ids, channels=channels,
                           start_s=start_s, end_s=end_s, text=text,
                           limit=limit)
        return {"rows": [row_dict(row) for row in rows],
                "count": len(rows)}

    @server.tool()
    @guard(state)
    def trace_write(path: str, frames: list[dict]) -> dict:
        """Write frames to a TEXT v3 trace file.

        ``frames`` are the dicts returned by can_receive/capture
        (channel, frame_id, data_hex, extended, rtr, dlc,
        timestamp_ms).
        """
        can_frames = tuple(
            CanFrame(
                channel=item["channel"],
                frame_id=item["frame_id"],
                data=bytes.fromhex(item.get("data_hex") or ""),
                extended_id=item.get("extended", False),
                rtr=item.get("rtr", False),
                dlc=item.get("dlc"),
                timestamp_ms=item.get("timestamp_ms"),
            )
            for item in frames
        )
        trace = frames_to_trace(can_frames)
        write_trace(trace, path)
        return {"saved": path, "rows": len(trace.rows)}
