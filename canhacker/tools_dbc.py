"""DBC MCP tools (registry, message index, decode)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .crc import counter_crc_check, template_crc
from .dbc import DbcDatabase, DbcError, MessageInfo
from .harness import (
    ServerState,
    check_paging,
    guard,
    message_dict,
    signal_dict,
)
from .traces import read_trace

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


def _require(state: ServerState, path: str) -> DbcDatabase:
    return state.dbc.load(path)


def _find_message(db: DbcDatabase, frame_id: int | None,
                  name: str | None) -> MessageInfo:
    if frame_id is not None:
        message = db.message_by_id(frame_id)
    elif name is not None:
        message = db.message_by_name(name)
    else:
        raise DbcError("provide frame_id or name")
    if message is None:
        raise DbcError("message not found in this DBC")
    return message


def register_dbc_tools(server: MCPServer,
                       state: ServerState) -> None:

    @server.tool()
    @guard(state)
    def dbc_load(path: str) -> dict:
        """Load a DBC file into the registry (idempotent by path)."""
        db = _require(state, path)
        signals = sum(len(message.signals) for message in db.messages)
        return {"path": str(db.path), "strict": db.strict,
                "messages": len(db.messages), "signals": signals}

    @server.tool()
    @guard(state)
    def dbc_unload(path: str) -> dict:
        """Unload a DBC from the registry."""
        state.dbc.unload(path)
        return {"unloaded": True, "loaded": len(state.dbc.list())}

    @server.tool()
    @guard(state)
    def dbc_list(path: str, offset: int = 0, limit: int = 100) -> dict:
        """List messages of a DBC (paged)."""
        check_paging(offset, limit)
        db = _require(state, path)
        messages = (db.messages[offset:offset + limit] if limit
                    else db.messages[offset:])
        return {"messages": [message_dict(message)
                             for message in messages],
                "total": len(db.messages)}

    @server.tool()
    @guard(state)
    def dbc_message(path: str, frame_id: int | None = None,
                    name: str | None = None) -> dict:
        """One message with its full signal index."""
        db = _require(state, path)
        message = _find_message(db, frame_id, name)
        return {"message": {**message_dict(message),
                            "signals": [signal_dict(signal)
                                        for signal in message.signals]}}

    @server.tool()
    @guard(state)
    def dbc_decode(path: str, frame_id: int, data_hex: str) -> dict:
        """Decode one frame against a DBC (value tables resolved)."""
        db = _require(state, path)
        decoded = db.decode(frame_id, bytes.fromhex(data_hex))
        return {"frame_id": frame_id, "decoded": decoded}

    @server.tool()
    @guard(state)
    def dbc_decode_rows(path: str, dbc_path: str,
                        limit: int | None = None) -> dict:
        """Decode trace rows against a DBC.

        ``decoded`` is null for rows the DBC cannot decode (unknown
        id, DLC mismatch, RTR).
        """
        if limit is not None:
            check_paging(0, limit)
        db = _require(state, dbc_path)
        trace = read_trace(path)
        rows = trace.rows if limit is None else trace.rows[:limit]
        decoded_rows = [{
            "frame_id": row.frame_id,
            "frame_id_hex": f"{row.frame_id:X}",
            "decoded": db.decode_row(row),
        } for row in rows]
        return {"rows": decoded_rows, "count": len(decoded_rows)}

    @server.tool()
    @guard(state)
    def dbc_crc_template(data_hex: str, template: str = "sae_j1850",
                         counter_index: int = 44,
                         crc_index: int = 45) -> dict:
        """CRC template check (P5.5): Tank 500 / Haval F7 / 44-45.

        ``template``: sae_j1850 / tank500 / haval_f7 (Tank 500 and
        Haval F7 are the SAE J1850 CRC-8 family in CarBUSAnalyzer,
        changelog 0.10.15). Two modes:
        - counter mode (payload longer than ``crc_index``):
          data[crc_index] must equal the CRC over data[:crc_index]
          (the counter byte at ``counter_index`` joins the input);
        - trailing mode (short payloads): the last byte must equal
          the CRC over the preceding bytes.
        Returns ``{"match", "expected", "actual", "mode"}``.
        """
        data = bytes.fromhex(data_hex)
        template_crc(template, b"")     # validates the template name
        if len(data) > crc_index:
            match, expected, actual = counter_crc_check(
                data, counter_index=counter_index, crc_index=crc_index)
            mode = "counter"
        else:
            if len(data) < 2:
                raise ValueError(
                    "crc template needs at least 2 bytes (data + crc)")
            expected = template_crc(template, data[:-1])
            actual = data[-1]
            match = expected == actual
            mode = "trailing"
        return {"match": match, "expected": expected,
                "actual": actual, "mode": mode}
