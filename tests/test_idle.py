"""Idle watchdog + self-managing lifecycle (cycle 44).

The server is registered enabled and OpenCode respawns a dead server
lazily on the next tool call (verified live 2026-12-20, ~1.1 s). The
watchdog inside the server is the "off" half of that lifecycle: after
CANHACKER_IDLE_TIMEOUT_S without a tool call it halts the background
runs, closes the device (MED-8 order) and exits, so nothing lingers
between tasks.
"""
import time
from types import SimpleNamespace

import pytest

from canhacker.device import DeviceState
from canhacker.harness import guard
from canhacker.idle import (
    DEFAULT_IDLE_TIMEOUT_S,
    ENV_IDLE_TIMEOUT,
    IdleWatchdog,
    build_watchdog,
    idle_shutdown,
    idle_timeout_from_env,
)
from canhacker.server import build_server
from tests.helpers import call, mock_state


class FakeClock:
    """Deterministic monotonic clock for watchdog tests."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# ---------------------------------------------------------- IdleWatchdog

def test_watchdog_fires_after_timeout_without_activity():
    clock = FakeClock()
    fired = []
    wd = IdleWatchdog(100.0, lambda: fired.append(True), clock=clock)
    clock.advance(99.9)
    wd.check_once()
    assert fired == []
    clock.advance(0.2)
    wd.check_once()
    assert fired == [True]


def test_watchdog_touch_resets_idle_window():
    clock = FakeClock()
    fired = []
    wd = IdleWatchdog(100.0, lambda: fired.append(True), clock=clock)
    clock.advance(99.0)
    wd.touch()
    clock.advance(99.0)
    wd.check_once()
    assert fired == []
    clock.advance(1.0)
    wd.check_once()
    assert fired == [True]


def test_watchdog_defers_while_busy():
    clock = FakeClock()
    fired = []
    busy = {"on": True}
    wd = IdleWatchdog(100.0, lambda: fired.append(True),
                      is_busy=lambda: busy["on"], clock=clock)
    clock.advance(200.0)
    wd.check_once()
    assert fired == []
    busy["on"] = False
    wd.check_once()
    assert fired == [True]


def test_watchdog_fires_only_once():
    clock = FakeClock()
    fired = []
    wd = IdleWatchdog(10.0, lambda: fired.append(True), clock=clock)
    clock.advance(11.0)
    wd.check_once()
    wd.check_once()
    wd.check_once()
    assert fired == [True]


def test_watchdog_stop_prevents_firing():
    clock = FakeClock()
    fired = []
    wd = IdleWatchdog(10.0, lambda: fired.append(True), clock=clock)
    wd.stop()
    clock.advance(100.0)
    wd.check_once()
    assert fired == []


def test_watchdog_start_stop_thread_smoke():
    fired = []
    wd = IdleWatchdog(1000.0, lambda: fired.append(True))
    wd.start()
    time.sleep(0.05)
    wd.stop()
    assert fired == []


# ------------------------------------------------------ env configuration

def test_idle_timeout_default(monkeypatch):
    monkeypatch.delenv(ENV_IDLE_TIMEOUT, raising=False)
    assert idle_timeout_from_env() == DEFAULT_IDLE_TIMEOUT_S


def test_idle_timeout_env_override(monkeypatch):
    monkeypatch.setenv(ENV_IDLE_TIMEOUT, "120")
    assert idle_timeout_from_env() == 120.0


@pytest.mark.parametrize("raw", ["abc", "0", "-5", ""])
def test_idle_timeout_junk_falls_back_to_default(monkeypatch, raw):
    monkeypatch.setenv(ENV_IDLE_TIMEOUT, raw)
    assert idle_timeout_from_env() == DEFAULT_IDLE_TIMEOUT_S


# --------------------------------------------------------- idle_shutdown

def test_idle_shutdown_closes_device_and_exits():
    state = mock_state()
    session = state.make_session("COM8")
    session.connect(timeout=0.5)
    state.session = session
    state.port = "COM8"
    stopped = []
    state.transmit = SimpleNamespace(stop=lambda: stopped.append("tx"))
    state.bomber = SimpleNamespace(stop=lambda: stopped.append("bomber"))
    exits = []
    idle_shutdown(state, exit_fn=exits.append)
    assert exits == [0]
    assert state.session is None
    assert state.port is None
    assert stopped == ["tx", "bomber"]
    assert session.state == DeviceState.DISCONNECTED


def test_idle_shutdown_tolerates_failing_close():
    state = mock_state()

    def boom():
        raise OSError("dead COM port")

    state.session = SimpleNamespace(close=boom)
    exits = []
    idle_shutdown(state, exit_fn=exits.append)
    assert exits == [0]
    assert state.session is None


# --------------------------------------------------- ServerState wiring

def test_state_touch_without_watchdog_is_noop():
    state = mock_state()
    state.touch()


def test_state_touch_delegates_to_watchdog():
    state = mock_state()
    touched = []
    state.attach_idle_watchdog(
        SimpleNamespace(touch=lambda: touched.append(True)))
    state.touch()
    assert touched == [True]


def test_state_is_busy_reads_engine_flags():
    state = mock_state()
    assert state.is_busy() is False
    state.transmit = SimpleNamespace(running=True)
    assert state.is_busy() is True
    state.transmit = None
    state.bomber = SimpleNamespace(running=True)
    assert state.is_busy() is True
    state.bomber = None
    assert state.is_busy() is False


# -------------------------------------------------- guard + build wiring

def test_guard_bound_to_state_touches_on_every_call():
    state = mock_state()
    touched = []
    state.attach_idle_watchdog(
        SimpleNamespace(touch=lambda: touched.append(True)))
    decorated = guard(state)

    @decorated
    def some_tool():
        return {"value": 1}

    assert some_tool() == {"ok": True, "value": 1}
    assert touched == [True]


def test_guard_bare_form_unchanged():
    @guard
    def bare():
        return {"value": 2}

    assert bare() == {"ok": True, "value": 2}


def test_tool_call_through_server_touches_watchdog():
    state = mock_state()
    touched = []
    state.attach_idle_watchdog(
        SimpleNamespace(touch=lambda: touched.append(True)))
    server = build_server(state)
    envelope = call(server, "device_status")
    assert envelope["ok"] is True
    assert touched


def test_build_watchdog_end_to_end():
    clock = FakeClock()
    state = mock_state()
    session = state.make_session("COM8")
    session.connect(timeout=0.5)
    state.session = session
    state.port = "COM8"
    exits = []
    wd = build_watchdog(state, timeout_s=50.0,
                        exit_fn=exits.append, clock=clock)
    clock.advance(50.0)
    wd.check_once()
    assert exits == [0]
    assert state.session is None


def test_build_watchdog_reads_env_timeout(monkeypatch):
    """main() passes no timeout -- build_watchdog must read the env."""
    monkeypatch.setenv(ENV_IDLE_TIMEOUT, "20")
    clock = FakeClock()
    state = mock_state()
    exits = []
    wd = build_watchdog(state, exit_fn=exits.append, clock=clock)
    clock.advance(20.0)
    wd.check_once()
    assert exits == [0]