"""Bomber MCP tools (P6.2): synchronous sweep + background runs."""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from .bomber import (
    BomberConfig,
    BomberReport,
    run_bomber,
    sweep_count,
)
from .device import DeviceError
from .harness import ServerState, guard

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

#: Fire grace per frame inside a sweep: 0 = send WITHOUT draining
#: (write-only; the _READ_CHUNK floor made every drained command cost
#: ~55 ms on the live COM8 -- MED-7). The per-ID ``receive(window)``
#: inside run_bomber still consumes any stray ack lines, so nothing
#: desynchronizes.
_SWEEP_SEND_TIMEOUT = 0.0


def _build_config(channel: int, id_start: int, id_end: int,
                  direction: str, step: int, dlc: int, data_hex: str,
                  pattern: str, crc: str | None, extended: bool,
                  window_ms: float) -> BomberConfig:
    return BomberConfig(
        channel=channel, id_start=id_start, id_end=id_end,
        direction=direction, step=step, dlc=dlc, data_hex=data_hex,
        pattern=pattern, crc=crc, extended=extended,
        window_s=window_ms / 1000.0)


class BomberRun:
    """Background sweep state: thread + progress counters.

    ``done``/``report``/``error`` are shared between the sweep worker
    thread and caller threads polling ``status()``; the internal lock
    keeps every status() a consistent snapshot even without the GIL's
    accidental atomics (free-threaded builds). ``total``/``config``
    are immutable after construction; ``_stop`` is a thread-safe
    Event; ``_thread`` is written once by ``start()``.
    """

    def __init__(self, session, config: BomberConfig) -> None:
        self._session = session
        self.config = config
        # arithmetic count: a full 29-bit sweep is 33.5M ids (MED-6)
        self.total = sweep_count(
            config.id_start, config.id_end,
            direction=config.direction, step=config.step)
        self.done = 0
        self.report: BomberReport | None = None
        self.error: str | None = None
        #: guards done/report/error (status snapshot + worker publish)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run,
                                        name="canhacker-bomber",
                                        daemon=True)
        self._thread.start()

    def _progress(self, done: int, total: int) -> None:
        with self._lock:
            self.done = done

    def _run(self) -> None:
        try:
            report = run_bomber(
                self._session, self.config, progress=self._progress,
                send_timeout=_SWEEP_SEND_TIMEOUT, stop_event=self._stop)
        except Exception as exc:               # noqa: BLE001
            with self._lock:
                self.error = str(exc)
        else:
            with self._lock:
                self.report = report

    def stop(self, timeout: float = 2.0) -> bool:
        """Signal the sweep to stop between IDs.

        Returns True when the thread is confirmed stopped, False
        when the join timed out (the sweep thread is still alive --
        ``bomber_start`` refuses to double-thread in that case).

        The join stays OUTSIDE the lock: the worker still needs the
        lock to publish its report while the join waits for it.
        """
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            return not self._thread.is_alive()
        return True

    def status(self) -> dict:
        with self._lock:      # one consistent snapshot (cycle 43)
            running = self.running
            done = self.done
            report = self.report
            error = self.error
        return {
            "running": running,
            "done": done,
            "total": self.total,
            "config": self.config.to_dict(),
            "found_ids": (report.found_ids if report else []),
            # the error path must flip ``finished`` too -- the
            # bomber_sweep prompt tells the agent to poll until then
            "finished": (report is not None
                         or error is not None),
            "duration_s": (report.duration_s if report
                           else None),
            "error": error,
        }


def register_bomber_tools(server: MCPServer,
                          state: ServerState) -> None:

    @server.tool()
    @guard(state)
    def bomber_sweep(channel: int, id_start: int, id_end: int,
                     direction: str = "up", step: int = 1, dlc: int = 8,
                     data_hex: str = "", pattern: str = "zeros",
                     crc: str | None = None, extended: bool = False,
                     window_ms: float = 0.0) -> dict:
        """Synchronous ID sweep (P6.2): send every ID, collect answers.

        An ID is FOUND when a frame with the same ID arrives within
        ``window_ms`` after its send. ``pattern``: zeros (default) or
        increment (0,1,2,...). ``crc``: xor8/sum8 appended as the
        last payload byte. For long ranges prefer ``bomber_start``
        (background) over this blocking call.
        """
        session = state.require_session()
        config = _build_config(channel, id_start, id_end, direction,
                               step, dlc, data_hex, pattern, crc,
                               extended, window_ms)
        report = run_bomber(session, config,
                            send_timeout=_SWEEP_SEND_TIMEOUT)
        return {"swept": report.swept, "found_ids": report.found_ids,
                "duration_s": report.duration_s,
                "config": config.to_dict()}

    @server.tool()
    @guard(state)
    def bomber_start(channel: int, id_start: int, id_end: int,
                     direction: str = "up", step: int = 1, dlc: int = 8,
                     data_hex: str = "", pattern: str = "zeros",
                     crc: str | None = None, extended: bool = False,
                     window_ms: float = 0.0) -> dict:
        """Start a background sweep; watch it via ``bomber_status``."""
        session = state.require_session()
        config = _build_config(channel, id_start, id_end, direction,
                               step, dlc, data_hex, pattern, crc,
                               extended, window_ms)
        with state.lock:      # stop-old + replace must not interleave
            if state.bomber is not None and not state.bomber.stop():
                raise DeviceError(
                    "previous sweep is still stopping (join timed out) "
                    "-- retry in a moment")
            run = BomberRun(session, config)
            run.start()
            state.bomber = run
        return {"started": True, "total": run.total,
                "config": config.to_dict()}

    @server.tool()
    @guard(state)
    def bomber_status() -> dict:
        """Progress of the background sweep (done/total, found IDs)."""
        run = state.bomber
        if run is None:
            return {"running": False, "done": 0, "total": 0,
                    "found_ids": [], "finished": True,
                    "duration_s": None, "error": None}
        return run.status()

    @server.tool()
    @guard(state)
    def bomber_stop() -> dict:
        """Stop the background sweep between IDs; status stays readable."""
        run = state.bomber
        if run is None:
            return {"running": False, "done": 0, "total": 0,
                    "found_ids": [], "finished": True,
                    "duration_s": None, "error": None}
        run.stop()
        return run.status()