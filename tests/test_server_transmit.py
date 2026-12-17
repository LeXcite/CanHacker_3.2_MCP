"""Transmit + lifecycle MCP tool tests (test_server split, cycle L).

Includes the cross-family lifecycle tests (disconnect stops
background runs, parallel connect, saved-config replay, batched fire
commands) that grew up inside the transmit section.
"""
import time

from canhacker.device import DeviceSession
from canhacker.harness import ServerState
from canhacker.server import build_server
from canhacker.transport import MockTransport
from tests.helpers import call, identity_handler, mock_state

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


def test_transmit_task_fd_brs_passthrough():
    """Cycle M: a task spec with fd/brs reaches the engine and the
    status snapshot -- the spec keys used to be dropped."""
    state = mock_state()
    server = build_server(state)
    call(server, "device_connect", port="COM8")
    call(server, "channel_open", channel=1)
    started = call(server, "transmit_start", tasks=[
        {"channel": 1, "frame_id": 0x123, "data_hex": "00" * 12,
         "period_ms": 1000, "fd": True, "brs": True}])
    assert started["ok"] is True
    task = started["tasks"][0]
    assert task["fd"] is True
    assert task["brs"] is True