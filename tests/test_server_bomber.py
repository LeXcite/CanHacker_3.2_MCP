"""Bomber MCP tool tests (test_server split, cycle L)."""
import threading
import time
from typing import Self

from canhacker.device import DeviceSession
from canhacker.harness import ServerState
from canhacker.server import build_server
from canhacker.transport import MockTransport
from tests.helpers import call, identity_handler, mock_state, rx_lines


def test_bomber_start_rejects_when_old_run_stuck():
    """LOW-10: a previous run that won't stop must not be double-threaded."""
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


class _CountingLock:
    """Lock spy: records every acquisition (BomberRun lock test)."""

    def __init__(self) -> None:
        self._inner = threading.Lock()
        self.acquisitions: list[bool] = []

    def __enter__(self) -> Self:
        self._inner.acquire()
        self.acquisitions.append(True)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._inner.release()
        return False


def test_bomber_run_lock_guards_shared_state():
    """Cycle 43: one internal lock guards done/report/error --
    status() snapshots and the worker's progress/publish writes all
    acquire it (consistent snapshots even without the GIL)."""
    from canhacker.bomber import BomberConfig
    from canhacker.tools_bomber import BomberRun

    class QuietSession:
        def send(self, frame, timeout=None):
            pass

        def receive(self, timeout: float = 0.0):
            return None

    run = BomberRun(QuietSession(),
                    BomberConfig(channel=1, id_start=0, id_end=3))
    lock = _CountingLock()
    run._lock = lock
    run.start()
    deadline = time.monotonic() + 2.0
    while run.running and time.monotonic() < deadline:
        run.status()
        time.sleep(0.005)
    status = run.status()
    assert status["finished"] is True
    assert status["done"] == status["total"] == 4
    # at least one status read + the worker's report publish
    assert len(lock.acquisitions) >= 2


def test_bomber_status_stop_contention_invariants():
    """Backlog scenario: status polled from a second thread while a
    stop races -- every snapshot stays internally consistent."""
    from canhacker.bomber import BomberConfig
    from canhacker.tools_bomber import BomberRun

    class SlowSession:
        def send(self, frame, timeout=None):
            time.sleep(0.001)

        def receive(self, timeout: float = 0.0):
            return None

    run = BomberRun(SlowSession(),
                    BomberConfig(channel=1, id_start=0, id_end=0x7FF,
                                 window_s=0.005))
    run.start()
    errors: list[BaseException] = []

    def hammer() -> None:
        try:
            for _ in range(200):
                snap = run.status()
                assert snap["done"] <= snap["total"]
                if snap["finished"]:
                    assert (snap["duration_s"] is not None
                            or snap["error"] is not None)
                time.sleep(0.001)
        except BaseException as exc:           # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=hammer)
    thread.start()
    time.sleep(0.05)
    assert run.stop(timeout=2.0) is True
    thread.join(timeout=2.0)
    assert errors == []


# ------------------------------------------------------------ bomber


def _bomber_echo_state(echo_ids: set[int]) -> ServerState:
    """State whose device echoes swept t1 frames back as RX lines."""

    def handler(request: bytes) -> bytes | None:
        if request.startswith(b"t1") and request.endswith(b"\r"):
            body = request[2:-1]      # id hex + dlc hex + data hex
            frame_id = int(body[:-17], 16)   # drop dlc+8-byte data
            if frame_id in echo_ids:
                return rx_lines((frame_id, b"\x00", 0)) + b"\r"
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