"""Filters MCP tool tests (test_server split, cycle L)."""
from canhacker.device import DeviceSession
from canhacker.harness import ServerState
from canhacker.server import build_server
from canhacker.transport import MockTransport
from tests.helpers import call, identity_handler, mock_state, rx_lines

# ------------------------------------------------------- filters (P3.2)


def test_filter_configure_and_capture_filters_frames():
    extra = {b"C1\r": rx_lines((0x123, b"\x00", 0), (0x456, b"\x00", 10))
             + b"\r"}
    state = mock_state(extra)
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "channel_close", channel=1)

    configured = call(server, "filter_configure", channel=1,
                      hw=[{"id": 0x123, "mask": 0x7FF}])
    assert configured["ok"] is True
    assert configured["filter"]["hw"] == [{"id": 291, "mask": 2047}]

    envelope = call(server, "capture", duration=0.2)
    assert envelope["ok"] is True
    assert envelope["count"] == 1
    assert envelope["frames"][0]["frame_id"] == 0x123
    assert envelope["filtered_out"] == 1


def test_filters_status_and_json_roundtrip(tmp_path):
    state = mock_state()
    server = build_server(state)
    call(server, "filter_configure", channel=2, ranges=[[0x100, 0x1FF]])
    status = call(server, "filters_status")
    assert status["ok"] is True
    assert status["filters"]["2"]["ranges"] == [[256, 511, False]]
    assert status["filters"]["1"]["hw"] == []

    path = str(tmp_path / "filters.json")
    saved = call(server, "filter_save", path=path)
    assert saved["ok"] is True

    server2 = build_server(mock_state())
    loaded = call(server2, "filter_load", path=path)
    assert loaded["ok"] is True
    assert loaded["filters"]["2"] == status["filters"]["2"]


def test_filter_configure_clear_resets_channel():
    state = mock_state()
    server = build_server(state)
    call(server, "filter_configure", channel=1,
         exclude_ranges=[[0x100, 0x200]])
    call(server, "filter_configure", channel=1, clear=True)
    status = call(server, "filters_status")
    assert status["filters"]["1"] == {"hw": [], "ranges": [],
                                      "exclude_ranges": []}


def test_filter_configure_programs_device():
    from canhacker.transport import MockTransport
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "filter_configure", channel=1,
                    hw=[{"id": 0x123, "mask": 0x7FF}])
    assert envelope["ok"] is True
    assert envelope["device_commands"] == 2
    burst = b"".join(transport.writes)      # MED-7: one batched write
    assert b"F00000000123\r" in burst
    assert b"f000000007FF\r" in burst


def test_filter_configure_omitted_keys_preserve_previous():
    """MED-3: an omitted key keeps the previous value (no silent wipe).

    Only an explicit empty list (or ``clear=True``) resets a part.
    """
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "filter_configure", channel=1,
         hw=[{"id": 0x100, "mask": 0x700}], ranges=[[0x100, 0x200]])
    call(server, "filter_configure", channel=1, ranges=[[0x300, 0x400]])
    channel = call(server, "filters_status")["filters"]["1"]
    assert channel["hw"] == [{"id": 0x100, "mask": 0x700}]  # preserved
    assert channel["ranges"] == [[0x300, 0x400, False]]     # replaced
    call(server, "filter_configure", channel=1, hw=[])      # explicit
    channel = call(server, "filters_status")["filters"]["1"]
    assert channel["hw"] == []


def test_filter_load_reprograms_connected_device(tmp_path):
    """MED-4: filter_load must not leave host/device state diverged."""
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "filter_configure", channel=1,
         hw=[{"id": 0x123, "mask": 0x7FF}])
    path = str(tmp_path / "filters.json")
    call(server, "filter_save", path=path)
    transport.writes.clear()
    loaded = call(server, "filter_load", path=path)
    assert loaded["ok"] is True
    assert loaded["device_commands"] == 2
    burst = b"".join(transport.writes)
    assert b"F00000000123\r" in burst