"""MCP server layer tests -- device/capture family + registry pins.

Tools are invoked through the real MCPServer.call_tool path and the
JSON envelope ``{"ok": ...}`` is parsed back, so every test covers
schema validation, the guard, and serialization at once.

The other tool families live in test_server_<family>.py (cycle L
split); shared fixtures (identity table, mock state, call helper,
rx_lines) live in tests/helpers.py.
"""
import asyncio

import pytest

from canhacker.device import DeviceSession
from canhacker.harness import ServerState
from canhacker.server import build_server
from canhacker.transport import MockTransport
from tests.helpers import (
    call,
    com8_available,
    identity_handler,
    mock_state,
    rx_lines,
)


@pytest.fixture()
def connected():
    state = mock_state()
    server = build_server(state)
    envelope = call(server, "device_connect", port="COM8")
    assert envelope["ok"] is True
    return server, state

# ------------------------------------------------------------- connection

def test_connect_returns_identity():
    state = mock_state()
    server = build_server(state)
    envelope = call(server, "device_connect", port="COM8")
    assert envelope == {
        "ok": True,
        "port": "COM8",
        "applied_commands": 0,
        "identity": {
            "firmware_version": "VG_23_11_2021",
            "serial_number": "0000000000000E89",
            "hardware": {
                "extensions": 0,
                "family": 1,
                "family_name": "can-hacker-3.x",
                "can_fd": False,
            },
        },
    }


def test_connect_twice_fails_with_envelope():
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "device_connect", port="COM8")
    assert envelope["ok"] is False
    assert envelope["error_type"] == "DeviceError"


def test_status_before_connect():
    server = build_server(mock_state())
    envelope = call(server, "device_status")
    assert envelope["ok"] is True
    assert envelope["connected"] is False


def test_status_after_connect(connected):
    server, _ = connected
    envelope = call(server, "device_status")
    assert envelope["connected"] is True
    assert envelope["state"] == "identified"
    assert envelope["identity"]["firmware_version"] == "VG_23_11_2021"
    assert envelope["channels"] == {"1": "closed", "2": "closed"}


def test_disconnect():
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "device_disconnect")
    assert envelope["ok"] is True
    assert state.session is None


def test_device_registration(connected):
    # arch F2 / PR-6: the L/P registration values live in the device
    # license area (visicom/AR09 strings are in NO host binary) -- the
    # agent must be able to read them through MCP.
    server, _ = connected
    envelope = call(server, "device_registration")
    assert envelope == {
        "ok": True,
        "label": "pipvisicom_work",
        "pass": "AR09xF3ZoP",
    }


def test_device_registration_before_connect():
    server = build_server(mock_state())
    envelope = call(server, "device_registration")
    assert envelope["ok"] is False
    assert envelope["error_type"] == "DeviceError"


def test_device_registration_tolerates_silence():
    state = mock_state(extra={b"L\r": b"", b"P\r": b""})
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "device_registration")
    assert envelope == {"ok": True, "label": None, "pass": None}


def test_operations_without_connect_fail():
    server = build_server(mock_state())
    envelope = call(server, "channel_open", channel=1)
    assert envelope["ok"] is False
    assert "device_connect" in envelope["error"]

# --------------------------------------------------------------- channels

def test_channel_configure_then_open(connected):
    server, _ = connected
    assert call(server, "channel_configure", channel=1,
                speed_index=10)["ok"] is True
    assert call(server, "channel_open", channel=1)["ok"] is True
    status = call(server, "device_status")
    assert status["channels"]["1"] == "open"


def test_latch_rule_surfaces_as_error(connected):
    server, _ = connected
    call(server, "channel_open", channel=1)
    envelope = call(server, "channel_configure", channel=1,
                    speed_index=8)
    assert envelope["ok"] is False
    assert "latch" in envelope["error"]


def test_bad_channel_number_fails(connected):
    server, _ = connected
    envelope = call(server, "channel_open", channel=3)
    assert envelope["ok"] is False
    assert envelope["error_type"] == "DeviceError"

# ----------------------------------------------------------- send/receive

def test_send_and_receive_roundtrip():
    # C1 (close channel) makes the device emit one frame + ack
    extra = {b"C1\r": b"t11231000042\r\r"}
    state = mock_state(extra)
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)

    send_env = call(server, "can_send", channel=1, frame_id=0x123,
                    data_hex="00")
    assert send_env["ok"] is True

    call(server, "channel_close", channel=1)
    recv = call(server, "can_receive", timeout=0.3)
    assert recv["ok"] is True
    frame = recv["frame"]
    assert frame["channel"] == 1
    assert frame["frame_id"] == 0x123
    assert frame["data_hex"] == "00"
    assert frame["timestamp_ms"] == 0x42


def test_send_bad_data_hex_fails(connected):
    server, _ = connected
    call(server, "channel_open", channel=1)
    envelope = call(server, "can_send", channel=1, frame_id=0x1,
                    data_hex="zz")
    assert envelope["ok"] is False


def test_can_send_fd_brs_frame():
    """Cycle M: can_send forwards fd/brs; the wire head becomes
    b/B (FD+BRS) with the FD length code (12 bytes -> '9')."""
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    envelope = call(server, "can_send", channel=1, frame_id=0x123,
                    data_hex="00" * 12, fd=True, brs=True)
    assert envelope["ok"] is True
    assert envelope["sent"]["fd"] is True
    assert envelope["sent"]["brs"] is True
    burst = b"".join(transport.writes)
    assert b"b11239" + b"00" * 12 + b"\r" in burst


def test_can_send_brs_without_fd_fails(connected):
    """The CanFrame validator rejects brs-without-fd; the envelope
    must surface it (cycle M)."""
    server, _ = connected
    call(server, "channel_open", channel=1)
    envelope = call(server, "can_send", channel=1, frame_id=0x123,
                    brs=True)
    assert envelope["ok"] is False
    assert "brs" in envelope["error"]


def test_capture_collects_frames():
    extra = {b"C1\r": b"t11231000042\rt14561000043\r\r"}
    state = mock_state(extra)
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "channel_close", channel=1)

    envelope = call(server, "capture", duration=0.2)
    assert envelope["ok"] is True
    assert envelope["count"] == 2
    assert [f["frame_id"] for f in envelope["frames"]] == [0x123, 0x456]


def test_capture_saves_trace(tmp_path):
    extra = {b"C1\r": b"t11231000042\r\r"}
    state = mock_state(extra)
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "channel_close", channel=1)

    target = str(tmp_path / "cap.trc")
    envelope = call(server, "capture", duration=0.2, save_as=target)
    assert envelope["ok"] is True
    assert envelope["saved"] == target

    from canhacker.traces import read_trace
    trace = read_trace(target)
    assert trace.rows[0].frame_id == 0x123

# ------------------------------------------------------ analyzer (P3.x)

def test_capture_ring_buffer_keeps_recent_frames():
    # 5 frames arrive, max_frames=3 -> the LAST 3 survive, 2 dropped
    extra = {b"C1\r": rx_lines((0x123, b"\x00", 0), (0x124, b"\x00", 0),
                          (0x125, b"\x00", 0), (0x126, b"\x00", 0),
                          (0x127, b"\x00", 0)) + b"\r"}
    state = mock_state(extra)
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "channel_close", channel=1)

    envelope = call(server, "capture", duration=0.2, max_frames=3)
    assert envelope["ok"] is True
    assert envelope["count"] == 3
    assert envelope["dropped"] == 2
    assert [f["frame_id"] for f in envelope["frames"]] == \
        [0x125, 0x126, 0x127]


def test_capture_aggregate_option():
    extra = {b"C1\r": rx_lines((0x123, b"\xAA", 0), (0x123, b"\xBB", 100))
             + b"\r"}
    state = mock_state(extra)
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "channel_close", channel=1)

    envelope = call(server, "capture", duration=0.2, aggregate=True)
    assert envelope["ok"] is True
    messages = envelope["messages"]
    assert len(messages) == 1
    assert messages[0]["frame_id"] == 0x123
    assert messages[0]["count"] == 2
    assert messages[0]["data_hex"] == "BB"
    assert messages[0]["changed_hex"] == "01"  # byte 0 changed AA -> BB


def test_capture_reports_rate_and_bus_load():
    extra = {b"C1\r": rx_lines((0x123, b"\x00", 0), (0x124, b"\x00", 500),
                          (0x125, b"\x00", 1000)) + b"\r"}
    state = mock_state(extra)
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_configure", channel=1, speed_index=10)  # 500k
    call(server, "channel_open", channel=1)
    call(server, "channel_close", channel=1)

    envelope = call(server, "capture", duration=0.2)
    assert envelope["ok"] is True
    channel1 = envelope["channels"]["1"]
    assert channel1["frames"] == 3
    assert channel1["rate_fps"] == pytest.approx(2.0)  # 3 frames / 1 s
    assert channel1["bitrate_bps"] == 500_000
    # 3 frames * (47 + 8) bits over a 1 s window at 500 kbit/s
    assert channel1["load_percent"] == pytest.approx(3 * 55 / 5000)


def test_capture_reports_fd_bitrate():
    """Cycle M: an FD-configured channel reports its data-phase
    bitrate alongside the classic one (null until configured)."""
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_configure", channel=1, fd_speed_index=3)
    call(server, "channel_open", channel=1)
    call(server, "channel_close", channel=1)

    envelope = call(server, "capture", duration=0.1)
    assert envelope["ok"] is True
    channel1 = envelope["channels"]["1"]
    assert channel1["fd_bitrate_bps"] == 4_000_000
    assert channel1["bitrate_bps"] is None   # classic not configured


def test_bus_stats_counts_sends_and_resets():
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "channel_open", channel=2)
    call(server, "can_send", channel=1, frame_id=0x123, data_hex="00")
    call(server, "can_send", channel=1, frame_id=0x123, data_hex="00")
    call(server, "can_send", channel=2, frame_id=0x456)

    stats = call(server, "bus_stats")
    assert stats["ok"] is True
    assert stats["stats"]["1"]["tx"] == 2
    assert stats["stats"]["2"]["tx"] == 1

    # measurement-window pattern: reset=True returns the accumulated
    # window AND zeroes for the next one (HIGH-1 fix)
    reset = call(server, "bus_stats", reset=True)
    assert reset["stats"]["1"]["tx"] == 2
    assert reset["stats"]["2"]["tx"] == 1
    after = call(server, "bus_stats")
    assert after["stats"]["1"]["tx"] == 0
    assert after["stats"]["2"]["tx"] == 0


def test_bus_stats_before_connect_fails():
    server = build_server(mock_state())
    envelope = call(server, "bus_stats")
    assert envelope["ok"] is False
    assert "device_connect" in envelope["error"]

# ------------------------------------------------------ selftest (P3.7)


def test_selftest_tool_passes_with_echo():
    from tests.test_selftest import loopback_echo
    state = ServerState(session_factory=lambda port: DeviceSession(
        MockTransport(handler=loopback_echo)))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "selftest", repeat=2, timeout=0.5)
    assert envelope["ok"] is True
    assert envelope["passed"] is True
    assert envelope["sent"] == 2
    assert envelope["matched"] == 2
    assert envelope["diagnostics"] == []


def test_selftest_tool_fails_without_echo():
    state = mock_state()  # silent t commands
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "selftest", repeat=2, timeout=0.3)
    assert envelope["ok"] is True
    assert envelope["passed"] is False
    assert envelope["matched"] == 0
    assert envelope["diagnostics"]  # at least the cable hint


def test_selftest_repeat_zero_is_rejected():
    """LOW-7: repeat=0 was an empty victory (passed with 0 frames)."""
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "selftest", repeat=0)
    assert envelope["ok"] is False
    assert "repeat" in envelope["error"]

def test_selftest_syncs_gateway_state_off():
    """Cycle J: run_loopback forces the DEVICE gateways OFF; the
    saved config must follow, or the next device_connect silently
    re-enables the bounce (round 7). Rules/filters survive -- only
    the enable flag flips."""
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    configured = call(server, "gateway_configure", channel=1,
                      enabled=True, filters=[{"id": 0x123}])
    assert configured["ok"] is True
    assert state.gateway.get(1).enabled is True
    call(server, "selftest")
    synced = state.gateway.get(1)
    assert synced.enabled is False
    assert synced.filters          # the rule set survived
    assert state.gateway.get(2).enabled is False

# ------------------------------------------------------------- registry

def test_server_lists_all_tools():
    server = build_server(mock_state())
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    expected = {
        "device_connect", "device_disconnect", "device_status",
        "device_registration",
        "channel_configure", "channel_open", "channel_close",
        "can_send", "can_receive", "capture", "bus_stats",
        "selftest",
        "transmit_start", "transmit_status", "transmit_stop",
        "bomber_sweep", "bomber_start", "bomber_status",
        "bomber_stop",
        "filter_configure", "filters_status", "filter_save",
        "filter_load",
        "gateway_configure", "gateway_control", "gateway_status",
        "gateway_save", "gateway_load",
        "firmware_list",
        "trace_read", "trace_query", "trace_write",
        "dbc_load", "dbc_unload", "dbc_list", "dbc_message",
        "dbc_decode", "dbc_decode_rows", "dbc_crc_template",
    }
    assert expected <= names


@pytest.mark.skipif(not com8_available(), reason="COM8 not present")
def test_live_device_connect():
    server = build_server(ServerState())  # real SerialTransport
    envelope = call(server, "device_connect", port="COM8")
    assert envelope["ok"] is True
    # fw 2.2.8.67 answers V with the app version (VG_...); the old
    # bootloader answered VB_... -- assert the version marker, not the fw.
    assert envelope["identity"]["firmware_version"].startswith("V")
    call(server, "device_disconnect")