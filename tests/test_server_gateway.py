"""Gateway MCP tool tests (test_server split, cycle L)."""
from canhacker.device import DeviceSession
from canhacker.harness import ServerState
from canhacker.server import build_server
from canhacker.transport import MockTransport
from tests.helpers import call, identity_handler, mock_state

# ------------------------------------------------------- gateway (P6.3/4)


def test_gateway_configure_programs_device():
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "gateway_configure", channel=1,
                    enabled=True, rule=1,
                    filters=[{"id": 0x123, "mask": 0x7FF}])
    assert envelope["ok"] is True
    assert envelope["device_commands"] == 5
    burst = b"".join(transport.writes)      # MED-7: one batched write
    assert b"G111\r" in burst
    assert b"gR100\r" in burst               # disable before config
    assert b"gF10000000123\r" in burst
    assert b"gf100000007FF\r" in burst
    assert b"gS1000\r" in burst


def test_gateway_control_toggles_without_touching_filters():
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "gateway_configure", channel=2, enabled=True)
    transport.writes.clear()
    envelope = call(server, "gateway_control", channel=2, on=False)
    assert envelope["ok"] is True
    assert envelope["device_commands"] == 1
    assert b"G20\r" in transport.writes
    status = call(server, "gateway_status")
    assert status["gateway"]["2"]["enabled"] is False


def test_gateway_json_roundtrip_via_tools(tmp_path):
    state = mock_state()
    server = build_server(state)
    call(server, "gateway_configure", channel=1, enabled=True, rule=0,
         filters=[{"id": 0x100, "mask": 0x7FF}])
    path = str(tmp_path / "gw.json")
    saved = call(server, "gateway_save", path=path)
    assert saved["ok"] is True

    server2 = build_server(mock_state())
    loaded = call(server2, "gateway_load", path=path)
    assert loaded["ok"] is True
    assert loaded["gateway"]["1"]["enabled"] is True
    assert loaded["gateway"]["1"]["rule"] == 0
    assert loaded["gateway"]["1"]["filters"] == \
        [{"id": 256, "mask": 2047}]


def test_gateway_load_reprograms_connected_device(tmp_path):
    """MED-4: gateway_load must reprogram a connected device."""
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "gateway_configure", channel=1, enabled=True,
         filters=[{"id": 0x100}])
    path = str(tmp_path / "gw.json")
    call(server, "gateway_save", path=path)
    transport.writes.clear()
    loaded = call(server, "gateway_load", path=path)
    assert loaded["ok"] is True
    assert loaded["device_commands"] > 0
    burst = b"".join(transport.writes)
    assert b"G111\r" not in burst           # rule=None -> G11, not G111
    assert b"gS1000\r" in burst             # filter re-enabled on device


def test_gateway_configure_without_session_still_saves():
    state = mock_state()  # no connect yet
    server = build_server(state)
    envelope = call(server, "gateway_configure", channel=1,
                    enabled=True)
    assert envelope["ok"] is True
    assert envelope["device_commands"] == 0
    status = call(server, "gateway_status")
    assert status["gateway"]["1"]["enabled"] is True


def test_gateway_configure_shrinks_disables_trailing_slots():
    """HIGH-2: old slots 2-4 must be disabled when the set shrinks."""
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "gateway_configure", channel=1, enabled=True,
         filters=[{"id": 0x100 + i} for i in range(5)])
    transport.writes.clear()
    call(server, "gateway_configure", channel=1, enabled=True,
         filters=[{"id": 0x100}, {"id": 0x101}])
    burst = b"".join(transport.writes)     # MED-7: one batched write
    assert b"gR102\r" in burst
    assert b"gR103\r" in burst
    assert b"gR104\r" in burst


def test_gateway_filter_without_id_returns_envelope():
    """MED-5: junk dict input must yield the envelope, not is_error."""
    server = build_server(mock_state())
    envelope = call(server, "gateway_configure", channel=1,
                    enabled=True, filters=[{"mask": 5}])
    assert envelope["ok"] is False
    assert envelope["error_type"]
    assert "id" in envelope["error"]