"""Tests for the MCP server layer (P7.1 + P2.4 error shape).

Tools are invoked through the real MCPServer.call_tool path and the
JSON envelope ``{"ok": ...}`` is parsed back, so every test covers
schema validation, the guard, and serialization at once.
"""
import asyncio
import json
import time
from pathlib import Path

import pytest

from canhacker.device import DeviceSession
from canhacker.harness import ServerState
from canhacker.server import build_server
from canhacker.transport import MockTransport

ID = {
    b"V\r": b"VB_2020_11_10r\r",
    b"VS\r": b"S0000000000000E89\r",
    b"VH\r": b"H01\r",
    b"L\r": b"pipvisicom_work\r",
    b"P\r": b"AR09xF3ZoP\r",
}

FIXTURES = Path(__file__).parent / "fixtures"
MQB = FIXTURES / "vw_mqb_2010.dbc"
AUDI = FIXTURES / "audi_a3_ignition_off_v3.trc"


def _com8_available() -> bool:
    import serial
    try:
        with serial.Serial("COM8", 115200, timeout=0.1):
            return True
    except (serial.SerialException, OSError):
        return False


def identity_handler(extra: dict | None = None):
    table = dict(ID)
    if extra:
        table.update(extra)

    def handler(request: bytes) -> bytes | None:
        for prefix, response in table.items():
            if request.startswith(prefix):
                return response
        return b"\r"
    return handler


def mock_state(extra: dict | None = None) -> ServerState:
    def factory(port: str) -> DeviceSession:
        return DeviceSession(MockTransport(handler=identity_handler(extra)))
    return ServerState(session_factory=factory)


def call(server, name: str, **arguments) -> dict:
    """Invoke a tool through the MCP path; return the parsed envelope."""
    result = asyncio.run(server.call_tool(name, arguments))
    assert not result.is_error, f"{name} errored: {result}"
    return json.loads(result.content[0].text)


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
            "firmware_version": "VB_2020_11_10r",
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
    assert envelope["identity"]["firmware_version"] == "VB_2020_11_10r"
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


def _rx(*specs: tuple[int, bytes, int]) -> bytes:
    """RX frame lines for a mock response: (frame_id, data, ts_ms).

    The timestamp goes on the wire as 4 HEX digits (device format), so
    ``ts_ms`` must be hex-encoded to round-trip through the parser.
    """
    out = bytearray()
    for frame_id, data, ts in specs:
        out += (f"t1{frame_id:03X}{len(data):X}"
                f"{data.hex()}{ts:04X}\r").encode()
    return bytes(out)


def test_capture_ring_buffer_keeps_recent_frames():
    # 5 frames arrive, max_frames=3 -> the LAST 3 survive, 2 dropped
    extra = {b"C1\r": _rx((0x123, b"\x00", 0), (0x124, b"\x00", 0),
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
    extra = {b"C1\r": _rx((0x123, b"\xAA", 0), (0x123, b"\xBB", 100))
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
    extra = {b"C1\r": _rx((0x123, b"\x00", 0), (0x124, b"\x00", 500),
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


# ------------------------------------------------------- filters (P3.2)


def test_filter_configure_and_capture_filters_frames():
    extra = {b"C1\r": _rx((0x123, b"\x00", 0), (0x456, b"\x00", 10))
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


# ------------------------------------------------- transmit (P3.4/P3.5)


def test_transmit_start_requires_session():
    server = build_server(mock_state())
    envelope = call(server, "transmit_start",
                    tasks=[{"channel": 1, "frame_id": 0x123}])
    assert envelope["ok"] is False
    assert "device_connect" in envelope["error"]


def test_transmit_start_status_stop_cycle():
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)

    started = call(server, "transmit_start", tasks=[{
        "channel": 1, "frame_id": 0x123, "data_hex": "DEAD",
        "period_ms": 10, "count": 0}])
    assert started["ok"] is True
    assert started["running"] is True
    assert len(started["tasks"]) == 1

    time.sleep(0.15)
    status = call(server, "transmit_status")
    assert status["ok"] is True
    assert status["tasks"][0]["sent"] >= 2

    stopped = call(server, "transmit_stop")
    assert stopped["ok"] is True
    assert stopped["running"] is False
    assert stopped["tasks"][0]["sent"] >= 2  # progress kept for status


def test_transmit_status_without_tasks():
    server = build_server(mock_state())
    envelope = call(server, "transmit_status")
    assert envelope == {"ok": True, "running": False,
                        "tasks": [], "error": None}


def test_transmit_stop_reports_confirmation():
    """CR-LOW: transmit_stop must report whether the join confirmed
    (``stopped``) plus the REAL post-stop running state -- a timed-out
    stop leaves the thread alive and the agent must be able to see it
    (``running`` stays True, call again later)."""
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "transmit_start", tasks=[
        {"channel": 1, "frame_id": 0x111, "period_ms": 10}])
    stopped = call(server, "transmit_stop")
    assert stopped["ok"] is True
    assert stopped["stopped"] is True     # join confirmed
    assert stopped["running"] is False
    assert stopped["tasks"]               # progress still readable


def test_transmit_start_rejects_bad_task():
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "transmit_start", tasks=[
        {"channel": 1, "frame_id": 0x123, "period_ms": 0}])
    assert envelope["ok"] is False
    assert "period_ms" in envelope["error"]


def test_transmit_start_is_all_or_nothing():
    """LOW-10: a bad spec later in the list leaves no partial tasks."""
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    envelope = call(server, "transmit_start", tasks=[
        {"channel": 1, "frame_id": 0x111, "period_ms": 100},
        {"frame_id": 0x222, "period_ms": 100},   # no channel key
    ])
    assert envelope["ok"] is False
    assert "channel" in envelope["error"]
    status = call(server, "transmit_status")
    assert status["tasks"] == []          # no partial task set
    assert state.transmit is None


def test_device_disconnect_stops_background_runs():
    """MED-8 + keep-ref: disconnect halts TX/bomber threads FIRST (they
    share the wire), but the engine/run references STAY on the state:
    status stays readable, and a stop() that timed out leaves a stuck
    thread a later transmit_stop / bomber_stop can still finish."""
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "transmit_start", tasks=[
        {"channel": 1, "frame_id": 0x111, "period_ms": 10}])
    call(server, "bomber_start", channel=1, id_start=0, id_end=3,
         window_ms=50)
    disconnected = call(server, "device_disconnect")
    assert disconnected["ok"] is True
    status = call(server, "transmit_status")
    assert status["running"] is False        # thread halted
    assert status["tasks"]                   # ref kept for status
    bomber_status = call(server, "bomber_status")
    assert bomber_status["running"] is False
    assert bomber_status["finished"] is True


def test_parallel_connect_lets_one_winner():
    """arch F12: check-then-act on state.session used to let two
    parallel connects both through -- the second overwrote the first,
    leaking an open port. The state lock serializes them."""
    import threading

    hold = threading.Event()

    def factory(port):
        session = DeviceSession(MockTransport(handler=identity_handler()))
        hold.wait(0.3)        # first connect sits inside the factory
        return session

    state = ServerState(session_factory=factory)
    server = build_server(state)
    results: list[dict] = []

    def do_connect():
        results.append(call(server, "device_connect", port="COM8"))

    t1 = threading.Thread(target=do_connect)
    t1.start()
    time.sleep(0.05)          # t1 is now inside the locked section
    t2 = threading.Thread(target=do_connect)
    t2.start()
    t1.join(3.0)
    t2.join(3.0)
    hold.set()
    oks = sum(1 for r in results if r["ok"])
    assert oks == 1           # exactly one winner, one "already connected"


def test_device_connect_applies_saved_gateway_and_filters():
    """MED-4: config saved BEFORE connect must reach the device."""
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "gateway_configure", channel=1, enabled=True, rule=0,
         filters=[{"id": 0x100}])
    call(server, "filter_configure", channel=2,
         hw=[{"id": 0x200, "mask": 0x700}])
    transport.writes.clear()
    connected = call(server, "device_connect", port="COM8")
    assert connected["ok"] is True
    assert connected["applied_commands"] > 0
    burst = b"".join(transport.writes)
    assert b"G110\r" in burst            # ch1 gateway on, rule 0
    assert b"gF10000000100\r" in burst   # ch1 slot-0 filter id
    assert b"F0E000000200\r" in burst    # ch2 hw filter slot 14 (0x0E)


def test_fire_commands_batches_into_one_write():
    """MED-7: a command burst is ONE write + one drain window."""
    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    transport.writes.clear()
    call(server, "gateway_configure", channel=1, enabled=True,
         filters=[{"id": 0x100}, {"id": 0x101}, {"id": 0x102}])
    assert len(transport.writes) == 1        # was 13 (1 + 3*4)
    burst = transport.writes[0]
    assert b"G11\r" in burst
    assert b"gS1020\r" in burst


def test_bomber_start_rejects_when_old_run_stuck():
    """LOW-10: a previous run that won't stop must not be double-threaded."""
    import threading

    from canhacker.bomber import BomberConfig
    from canhacker.tools_bomber import BomberRun

    release = threading.Event()

    class StuckSession:
        def send(self, frame, timeout=None):
            release.wait(5.0)

        def receive(self, timeout: float = 0.0):
            return None

    transport = MockTransport(handler=identity_handler())
    state = ServerState(
        session_factory=lambda port: DeviceSession(transport))
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    stuck = BomberRun(StuckSession(),
                      BomberConfig(channel=1, id_start=0, id_end=3))
    stuck.start()
    state.bomber = stuck
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and not stuck.running:
        time.sleep(0.01)
    envelope = call(server, "bomber_start", channel=1,
                    id_start=0, id_end=3)
    assert envelope["ok"] is False
    assert "stop" in envelope["error"].lower()
    release.set()
    assert stuck.stop(timeout=2.0) is True


# ------------------------------------------------------------ bomber


def _bomber_echo_state(echo_ids: set[int]) -> ServerState:
    """State whose device echoes swept t1 frames back as RX lines."""

    def handler(request: bytes) -> bytes | None:
        if request.startswith(b"t1") and request.endswith(b"\r"):
            body = request[2:-1]      # id hex + dlc hex + data hex
            frame_id = int(body[:-17], 16)   # drop dlc+8-byte data
            if frame_id in echo_ids:
                return _rx((frame_id, b"\x00", 0)) + b"\r"
            return b"\r"
        return identity_handler()(request)

    def factory(port: str) -> DeviceSession:
        return DeviceSession(MockTransport(handler=handler))

    return ServerState(session_factory=factory)


def test_bomber_sweep_tool_finds_echoing_ids():
    state = _bomber_echo_state({0x101})
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    envelope = call(server, "bomber_sweep", channel=1,
                    id_start=0x100, id_end=0x102)
    assert envelope["ok"] is True
    assert envelope["swept"] == 3
    assert envelope["found_ids"] == [0x101]
    assert envelope["config"]["channel"] == 1


def test_bomber_start_status_finishes():
    state = _bomber_echo_state({0x105})
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    started = call(server, "bomber_start", channel=1,
                   id_start=0x100, id_end=0x10F)
    assert started["ok"] is True
    assert started["total"] == 16
    deadline = time.monotonic() + 3.0
    status = call(server, "bomber_status")
    while time.monotonic() < deadline and not status["finished"]:
        time.sleep(0.05)
        status = call(server, "bomber_status")
    assert status["finished"] is True
    assert status["found_ids"] == [0x105]
    assert status["done"] == status["total"]


def test_bomber_stop_halts_early():
    state = _bomber_echo_state(set())
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    call(server, "bomber_start", channel=1, id_start=0, id_end=0x7FF,
         window_ms=50)
    time.sleep(0.3)                    # ~6 ids at 50ms window each
    stopped = call(server, "bomber_stop")
    assert stopped["ok"] is True
    assert stopped["done"] < stopped["total"]
    assert stopped["finished"] is True


def test_bomber_status_without_run():
    server = build_server(mock_state())
    envelope = call(server, "bomber_status")
    assert envelope["ok"] is True
    assert envelope["finished"] is True
    assert envelope["found_ids"] == []


def test_bomber_sweep_requires_session():
    server = build_server(mock_state())
    envelope = call(server, "bomber_sweep", channel=1,
                    id_start=0, id_end=1)
    assert envelope["ok"] is False
    assert "device_connect" in envelope["error"]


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


# -------------------------------------------------- firmware (P6.5)


def test_firmware_list_tool_default_directory():
    server = build_server(mock_state())
    envelope = call(server, "firmware_list")
    assert envelope["ok"] is True
    assert envelope["count"] == 13
    versions = {entry["version"] for entry in envelope["firmware"]}
    assert "2.2.8.67" in versions and "2.3.24.122" in versions
    formats = {entry["format"] for entry in envelope["firmware"]}
    assert formats <= {"fw", "fw2"}


def test_firmware_list_tool_explicit_directory(tmp_path):
    server = build_server(mock_state())
    envelope = call(server, "firmware_list", directory=str(tmp_path))
    assert envelope["ok"] is True
    assert envelope["count"] == 0
    assert envelope["firmware"] == []


def test_firmware_list_tool_reports_skipped(tmp_path):
    """LOW-4: the tool surfaces skipped corrupt packages."""
    (tmp_path / "good.fw").write_bytes(
        b"[Firmware]\nVersion=1.0\n[Data]\r\n\x00")
    (tmp_path / "bad.fw").write_bytes(b"no section")
    server = build_server(mock_state())
    envelope = call(server, "firmware_list", directory=str(tmp_path))
    assert envelope["ok"] is True
    assert envelope["count"] == 1
    assert len(envelope["skipped"]) == 1


def test_firmware_list_tool_missing_directory(tmp_path):
    server = build_server(mock_state())
    envelope = call(server, "firmware_list",
                    directory=str(tmp_path / "nowhere"))
    assert envelope["ok"] is True
    assert envelope["count"] == 0


# -------------------------------------------------- crc templates (P5.5)


def test_dbc_crc_template_trailing_mode():
    server = build_server(mock_state())
    body = bytes(range(8))
    from canhacker.crc import sae_j1850_crc8
    good = body.hex().upper() + f"{sae_j1850_crc8(body):02X}"
    envelope = call(server, "dbc_crc_template", data_hex=good,
                    template="tank500")
    assert envelope["ok"] is True
    assert envelope["match"] is True
    assert envelope["mode"] == "trailing"
    broken = body.hex().upper() + \
        f"{(sae_j1850_crc8(body) ^ 0xFF):02X}"
    envelope2 = call(server, "dbc_crc_template", data_hex=broken,
                     template="haval_f7")
    assert envelope2["match"] is False


def test_dbc_crc_template_counter_mode():
    server = build_server(mock_state())
    from canhacker.crc import sae_j1850_crc8
    body = bytes(range(45))               # counter at 44 included
    data = body + bytes([sae_j1850_crc8(body)])
    envelope = call(server, "dbc_crc_template",
                    data_hex=data.hex().upper())
    assert envelope["ok"] is True
    assert envelope["mode"] == "counter"
    assert envelope["match"] is True


def test_dbc_crc_template_rejects_unknown_template():
    server = build_server(mock_state())
    envelope = call(server, "dbc_crc_template", data_hex="0102",
                    template="magic")
    assert envelope["ok"] is False
    assert "template" in envelope["error"]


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


# -------------------------------------------------------------------- dbc

def test_dbc_load_list_message_decode():
    server = build_server(mock_state())
    loaded = call(server, "dbc_load", path=str(MQB))
    assert loaded["ok"] is True
    assert loaded["messages"] == 108
    assert loaded["strict"] is True

    listing = call(server, "dbc_list", path=str(MQB), limit=5)
    assert listing["ok"] is True
    assert len(listing["messages"]) == 5

    message = call(server, "dbc_message", path=str(MQB), frame_id=0x40)
    assert message["ok"] is True
    assert message["message"]["name"] == "Airbag_01"
    signal_names = [s["name"] for s in message["message"]["signals"]]
    assert "Airbag_01_CRC" in signal_names

    decoded = call(server, "dbc_decode", path=str(MQB), frame_id=0x40,
                   data_hex="00" * 8)
    assert decoded["ok"] is True
    assert decoded["decoded"]["Airbag_01_CRC"] == 0


def test_dbc_decode_rows():
    server = build_server(mock_state())
    call(server, "dbc_load", path=str(MQB))
    envelope = call(server, "dbc_decode_rows", path=str(AUDI),
                    dbc_path=str(MQB), limit=5)
    assert envelope["ok"] is True
    assert envelope["count"] == 5
    assert any(row["decoded"] is not None for row in envelope["rows"])


def test_dbc_missing_file_error_envelope():
    server = build_server(mock_state())
    envelope = call(server, "dbc_load", path="no_such_file.dbc")
    assert envelope["ok"] is False
    assert envelope["error_type"] == "DbcError"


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


@pytest.mark.skipif(not _com8_available(), reason="COM8 not present")
def test_live_device_connect():
    server = build_server(ServerState())  # real SerialTransport
    envelope = call(server, "device_connect", port="COM8")
    assert envelope["ok"] is True
    # fw 2.2.8.67 answers V with the app version (VG_...); the old
    # bootloader answered VB_... -- assert the version marker, not the fw.
    assert envelope["identity"]["firmware_version"].startswith("V")
    call(server, "device_disconnect")
