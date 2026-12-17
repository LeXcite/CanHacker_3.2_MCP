"""Traces MCP tool tests (test_server split, cycle L)."""
from canhacker.server import build_server
from tests.helpers import AUDI, MQB, call, mock_state

# ---------------------------------------------------------------- traces

def test_trace_read_paging():
    server = build_server(mock_state())
    envelope = call(server, "trace_read", path=str(AUDI), limit=3)
    assert envelope["ok"] is True
    assert envelope["total"] > 3
    assert len(envelope["rows"]) == 3
    page2 = call(server, "trace_read", path=str(AUDI), offset=3, limit=3)
    assert page2["rows"][0] != envelope["rows"][0]


def test_trace_query_filters():
    server = build_server(mock_state())
    envelope = call(server, "trace_query", path=str(AUDI),
                    channels=[2], limit=5)
    assert envelope["ok"] is True
    assert all(row["channel"] == 2 for row in envelope["rows"])


def test_paged_tools_reject_negative_paging():
    """Cycle H: a negative offset/limit used to slice silently from
    the END of the collection (Python semantics); now a typed error."""
    server = build_server(mock_state())
    bad_offset = call(server, "trace_read", path=str(AUDI), offset=-1)
    assert bad_offset["ok"] is False
    assert "offset" in bad_offset["error"]
    bad_limit = call(server, "trace_query", path=str(AUDI), limit=-5)
    assert bad_limit["ok"] is False
    assert "limit" in bad_limit["error"]
    call(server, "dbc_load", path=str(MQB))
    bad_dbc = call(server, "dbc_list", path=str(MQB), offset=-1)
    assert bad_dbc["ok"] is False
    assert "offset" in bad_dbc["error"]

def test_trace_write_round_trip(tmp_path):
    server = build_server(mock_state())
    target = str(tmp_path / "written.trc")
    envelope = call(server, "trace_write", path=target, frames=[
        {"channel": 1, "frame_id": 0x123, "data_hex": "AABB",
         "timestamp_ms": 1000},
    ])
    assert envelope["ok"] is True
    assert envelope["rows"] == 1
    from canhacker.traces import read_trace
    trace = read_trace(target)
    assert trace.rows[0].data == bytes.fromhex("AABB")