"""TX task engine (P3.4/P3.5): periodic frames with loop control.

CarBUSAnalyzer parity (TframeCANTasks / TframeBase8Tasks /
TframeBase64Tasks): a task = one frame shape + period + repeat count.
``count=0`` means "until stopped". Tasks send on their own schedule;
the engine is either stepped manually (``tick``, fake clock -- the
default for tests) or run on a background thread (``start``/``stop``,
the mode used by the MCP tools).

Thread safety: the engine has its own lock; ``send_fn`` is whatever
the caller wires (in production: ``DeviceSession.send``). A send
failure is recorded on the engine (``error``) and halts the loop, so
a dead COM port cannot spin forever.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .models import CanFrame

#: Loop sleep when running on the background thread.
_LOOP_SLEEP = 0.005


@dataclass(frozen=True)
class TxTask:
    """Declarative periodic-task definition (user-facing snapshot)."""

    task_id: int
    channel: int
    frame_id: int
    data: bytes = b""
    extended_id: bool = False
    rtr: bool = False
    fd: bool = False
    brs: bool = False
    dlc: int | None = None
    period_s: float = 0.1
    count: int = 0          # 0 = unlimited (until stopped)

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "channel": self.channel,
            "frame_id": self.frame_id,
            "data_hex": self.data.hex().upper(),
            "extended_id": self.extended_id,
            "rtr": self.rtr,
            "fd": self.fd,
            "brs": self.brs,
            "dlc": self.dlc,
            "period_ms": self.period_s * 1000.0,
            "count": self.count,
        }


@dataclass
class _Record:
    """Internal per-task scheduling state."""

    task: TxTask
    frame: CanFrame
    next_due: float = 0.0
    sent: int = 0
    done: bool = False
    error: str | None = None


class TxEngine:
    """Schedules and transmits periodic TX tasks.

    ``send_fn(frame)`` performs the actual transmission; ``clock()``
    returns the current time (inject a fake clock for deterministic
    tests). First send is due immediately when a task is added.
    """

    def __init__(self, send_fn: Callable[[CanFrame], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._send_fn = send_fn
        self._clock = clock
        self._lock = threading.RLock()
        self._records: dict[int, _Record] = {}
        self._next_id = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._error: str | None = None
        # Thread generation: start() bumps it and passes the value to
        # _loop; a superseded thread sees the mismatch at its next
        # check and exits instead of double-ticking (CR-LOW zombie).
        self._generation = 0

    # ------------------------------------------------------ properties

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def error(self) -> str | None:
        """Last send failure (e.g. dead COM port), if any."""
        with self._lock:
            return self._error

    @property
    def all_done(self) -> bool:
        """True when no task has pending sends (empty set: trivially)."""
        with self._lock:
            return all(record.done
                       for record in self._records.values())

    # --------------------------------------------------------- tasks

    def add(self, channel: int, frame_id: int, data_hex: str = "",
            period_ms: float = 100.0, count: int = 0,
            extended_id: bool = False, rtr: bool = False,
            fd: bool = False, brs: bool = False,
            dlc: int | None = None) -> TxTask:
        """Register a task; returns it. First send is due immediately."""
        if period_ms <= 0:
            raise ValueError(f"period_ms must be > 0, got {period_ms}")
        if count < 0:
            raise ValueError(f"count must be >= 0, got {count}")
        data = bytes.fromhex(data_hex) if data_hex else b""
        try:
            frame = CanFrame(channel=channel, frame_id=frame_id,
                             data=data, extended_id=extended_id,
                             rtr=rtr, fd=fd, brs=brs, dlc=dlc)
        except ValueError as exc:
            raise ValueError(f"bad frame shape: {exc}") from exc
        # task_id is assigned UNDER the lock: mcp runs sync tools in
        # threads, so two parallel adds must not collide on an id.
        with self._lock:
            task = TxTask(task_id=self._next_id, channel=channel,
                          frame_id=frame_id, data=data,
                          extended_id=extended_id, rtr=rtr, fd=fd,
                          brs=brs, dlc=dlc,
                          period_s=period_ms / 1000.0, count=count)
            record = _Record(task=task, frame=frame,
                             next_due=self._clock())
            self._records[task.task_id] = record
            self._next_id += 1
        return task

    @staticmethod
    def validate_task_spec(spec: dict) -> dict:
        """Validate one declarative task spec; return ``add()`` kwargs.

        Mirrors :meth:`add`'s own validation so ``transmit_start`` can
        be all-or-nothing: every spec is checked BEFORE the first task
        is registered (LOW-10), and a junk spec late in the list
        cannot leave earlier tasks partially registered.
        """
        if "channel" not in spec:
            raise ValueError("task spec needs a 'channel' key")
        if "frame_id" not in spec:
            raise ValueError("task spec needs a 'frame_id' key")
        dlc = spec.get("dlc")
        kwargs = {
            "channel": int(spec["channel"]),
            "frame_id": int(spec["frame_id"]),
            "data_hex": str(spec.get("data_hex", "")),
            "period_ms": float(spec.get("period_ms", 100.0)),
            "count": int(spec.get("count", 0)),
            "extended_id": bool(spec.get("extended", False)),
            "rtr": bool(spec.get("rtr", False)),
            "dlc": (int(dlc) if dlc is not None else None),
        }
        # validate the frame shape exactly like TxEngine.add does
        data = (bytes.fromhex(kwargs["data_hex"])
                if kwargs["data_hex"] else b"")
        try:
            CanFrame(channel=kwargs["channel"],
                     frame_id=kwargs["frame_id"],
                     data=data, extended_id=kwargs["extended_id"],
                     rtr=kwargs["rtr"], dlc=kwargs["dlc"])
        except ValueError as exc:
            raise ValueError(f"bad frame shape: {exc}") from exc
        if kwargs["period_ms"] <= 0:
            raise ValueError(
                f"period_ms must be > 0, got {kwargs['period_ms']}")
        if kwargs["count"] < 0:
            raise ValueError(f"count must be >= 0, got {kwargs['count']}")
        return kwargs

    def remove(self, task_id: int) -> None:
        """Delete a task (its sends stop)."""
        with self._lock:
            if task_id not in self._records:
                raise ValueError(f"unknown task {task_id}")
            del self._records[task_id]

    def clear(self) -> None:
        """Delete all tasks."""
        with self._lock:
            self._records.clear()

    def status(self) -> list[dict]:
        """Per-task progress snapshot."""
        with self._lock:
            rows = []
            for record in self._records.values():
                row = record.task.to_dict()
                row.update({"sent": record.sent, "done": record.done,
                            "error": record.error})
                rows.append(row)
            return rows

    # ----------------------------------------------------- scheduler

    def tick(self, now: float | None = None) -> list[CanFrame]:
        """Send every task due at ``now``; returns the sent frames.

        Pure scheduling step -- the deterministic test entry point.
        Period starts after the actual send, so a slow host degrades
        into fewer frames per second, never a burst catch-up.
        """
        current = now if now is not None else self._clock()
        sent: list[CanFrame] = []
        with self._lock:
            for record in self._records.values():
                if record.done or current < record.next_due:
                    continue
                try:
                    self._send_fn(record.frame)
                except Exception as exc:          # noqa: BLE001
                    record.error = str(exc)
                    record.done = True
                    self._error = str(exc)
                    continue
                record.sent += 1
                sent.append(record.frame)
                if record.task.count and record.sent >= record.task.count:
                    record.done = True
                else:
                    record.next_due = current + record.task.period_s
        return sent

    # --------------------------------------------------- thread mode

    def start(self) -> None:
        """Run the schedule on a background thread (idempotent).

        A genuinely running thread (alive, ``_stop`` clear) keeps the
        engine -- second call is a no-op. A ZOMBIE -- alive from a
        stop() that timed out, ``_stop`` already set, typically
        blocked inside a send -- does NOT count as running: start()
        supersedes it with a fresh generation; the zombie exits at its
        next loop check instead of dying mid-flight and orphaning the
        task set (CR-LOW).
        """
        with self._lock:
            if (self._thread is not None and self._thread.is_alive()
                    and not self._stop.is_set()):
                return
            self._stop.clear()
            self._generation += 1
            generation = self._generation
            self._thread = threading.Thread(
                target=self._loop, args=(generation,),
                name="canhacker-tx", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> bool:
        """Signal the thread to stop and wait for it.

        Returns True when the thread is confirmed stopped, False when
        the join timed out (the thread is still alive and ticking --
        the reference is kept so a later stop() can finish the job).
        A clean stop also clears the engine-level error, making the
        engine restartable after a COM death (MED-1).
        """
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            if thread.is_alive():
                return False
        with self._lock:
            self._thread = None
            self._error = None
        return True

    def _loop(self, generation: int) -> None:
        while not self._stop.is_set():
            with self._lock:
                if generation != self._generation:
                    return      # superseded by a newer start()
                halted = self._error is not None
                nothing_left = (bool(self._records) and self.all_done)
            if halted or nothing_left:
                return
            self.tick()
            self._stop.wait(_LOOP_SLEEP)