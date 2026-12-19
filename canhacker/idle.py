"""Idle watchdog: the server shuts itself down when unused.

Lifecycle model (user decision 2026-12-20): the MCP server is
registered enabled, so every tool call can reach it -- and OpenCode
respawns a dead server lazily on the next call (verified live
~1.1 s). The "off" half lives inside the server: after
``CANHACKER_IDLE_TIMEOUT_S`` seconds (default 600) without a tool
call, the watchdog halts the background runs, closes the device
session (MED-8 order) and exits the process. Nothing lingers
between tasks; a later call transparently respawns the server.

``disabled: true`` in opencode.json stays available as a manual
hard-off lever (catalog entry drops; tool calls need a re-enable).
"""
from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable

from .device import DeviceError
from .harness import ServerState
from .transport import TransportError

#: Default idle timeout in seconds; CANHACKER_IDLE_TIMEOUT_S overrides.
DEFAULT_IDLE_TIMEOUT_S = 600.0

#: Environment variable carrying the idle timeout override (seconds).
ENV_IDLE_TIMEOUT = "CANHACKER_IDLE_TIMEOUT_S"


def idle_timeout_from_env() -> float:
    """Idle timeout from the environment; junk or <=0 -> default."""
    raw = os.environ.get(ENV_IDLE_TIMEOUT)
    if raw is None:
        return DEFAULT_IDLE_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_IDLE_TIMEOUT_S
    if value <= 0:
        return DEFAULT_IDLE_TIMEOUT_S
    return value


def idle_shutdown(
    state: ServerState,
    *,
    exit_fn: Callable[[int], None] = os._exit,
) -> None:
    """Close the device session and exit -- mirrors device_disconnect.

    MED-8 order: halt the background runs first (they share the
    wire), then close the session. A failing close must not keep
    the process alive: a dead COM port is tolerated, the device
    stays usable and the next device_connect re-applies the saved
    config. ``exit_fn`` is injectable for tests.
    """
    with state.lock:
        session = state.session
        transmit = state.transmit
        bomber = state.bomber
        state.session = None
        state.port = None
    if transmit is not None:
        transmit.stop()
    if bomber is not None:
        bomber.stop()
    if session is not None:
        try:
            session.close()
        except (DeviceError, TransportError, OSError):
            pass
    sys.stdout.flush()
    sys.stderr.flush()
    exit_fn(0)


class IdleWatchdog:
    """Fires ``on_idle`` once the server sat idle for ``timeout_s``.

    ``touch()`` records activity (every tool call goes through
    ``ServerState.touch``). While ``is_busy()`` reports a background
    run (transmit/bomber), firing is postponed -- the watchdog
    re-checks on the next tick. One-shot: after ``on_idle`` fires
    the watchdog stays fired. ``clock`` is injectable for tests.
    """

    def __init__(
        self,
        timeout_s: float,
        on_idle: Callable[[], None],
        *,
        is_busy: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
        check_interval: float = 30.0,
    ) -> None:
        self._timeout_s = timeout_s
        self._on_idle = on_idle
        self._is_busy = is_busy or (lambda: False)
        self._clock = clock
        self._check_interval = check_interval
        self._last = clock()
        self._fired = False
        self._stopped = False
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def touch(self) -> None:
        """Record activity; resets the idle window."""
        self._last = self._clock()

    def check_once(self) -> None:
        """One tick: fire when idle long enough and nothing is busy."""
        if self._stopped or self._fired:
            return
        if self._is_busy():
            return
        if self._clock() - self._last >= self._timeout_s:
            self._fired = True
            self._on_idle()

    def _run(self) -> None:
        while not self._stopped:
            self._wake.wait(self._check_interval)
            if self._stopped:
                break
            self.check_once()
            if self._fired:
                break

    def start(self) -> None:
        """Spawn the daemon tick thread."""
        self._thread = threading.Thread(
            target=self._run, name="canhacker-idle", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Signal the tick thread to exit (best-effort join)."""
        self._stopped = True
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)


def build_watchdog(
    state: ServerState,
    *,
    timeout_s: float | None = None,
    exit_fn: Callable[[int], None] = os._exit,
    clock: Callable[[], float] = time.monotonic,
    check_interval: float = 30.0,
) -> IdleWatchdog:
    """Wire the state-scoped watchdog (the main() entry point).

    Without an explicit ``timeout_s`` the CANHACKER_IDLE_TIMEOUT_S
    env override applies (default 600 s) -- main() passes nothing.
    """
    timeout = (idle_timeout_from_env() if timeout_s is None
               else timeout_s)
    return IdleWatchdog(
        timeout,
        lambda: idle_shutdown(state, exit_fn=exit_fn),
        is_busy=state.is_busy,
        clock=clock,
        check_interval=check_interval,
    )