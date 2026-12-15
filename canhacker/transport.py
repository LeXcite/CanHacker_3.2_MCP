"""Transport layer.

A ``Transport`` protocol (structural), a scripted ``MockTransport`` for
tests, and a pyserial-backed ``SerialTransport`` for the live device.

COM8 is flaky mid-burst (dies + recovers; probes 8-18): both write and
read of ``SerialTransport`` tolerate ``SerialException`` by reopening
the port once.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Protocol, runtime_checkable

import serial


class TransportError(Exception):
    """Transport-level failure (port dead, not open, ...)."""


@runtime_checkable
class Transport(Protocol):
    """Byte-oriented duplex transport with a read deadline."""

    @property
    def is_open(self) -> bool: ...

    def open(self) -> None: ...

    def close(self) -> None: ...

    def write(self, data: bytes) -> None: ...

    def read(self, timeout: float = 1.0) -> bytes: ...


class MockTransport:
    """Scripted transport for tests.

    ``handler(request) -> response | None`` is invoked on every write; a
    truthy response is queued for the next ``read()``. With no handler
    every command is acked with a lone CR. ``dead=True`` simulates the
    COM8 death mode (write/read raise ``TransportError``). All writes are
    recorded in ``writes``.
    """

    def __init__(
        self,
        handler: Callable[[bytes], bytes | None] | None = None,
        dead: bool = False,
    ) -> None:
        self._handler = handler
        self._dead = dead
        self._open = False
        self.writes: list[bytes] = []
        self._pending: list[bytes] = []

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def dead(self) -> bool:
        return self._dead

    @dead.setter
    def dead(self, value: bool) -> None:
        self._dead = value

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write(self, data: bytes) -> None:
        if self._dead:
            raise TransportError("mock transport is dead")
        if not self._open:
            raise TransportError("mock transport is not open")
        self.writes.append(data)
        if self._handler is not None:
            response = self._handler(data)
            if response:
                self._pending.append(response)
        else:
            self._pending.append(b"\r")  # default: success ack

    def read(self, timeout: float = 1.0) -> bytes:
        if self._dead:
            raise TransportError("mock transport is dead")
        if self._pending:
            return self._pending.pop(0)
        return b""


class SerialTransport:
    """pyserial-backed transport for the live CAN-Hacker device."""

    def __init__(self, port: str, baudrate: int = 115200,
                 timeout: float = 0.15) -> None:
        self.port = port
        self.baudrate = baudrate
        self._timeout = timeout
        self._serial: serial.Serial | None = None

    @property
    def is_open(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def open(self) -> None:
        if self.is_open:
            return
        self._serial = serial.Serial(self.port, self.baudrate,
                                     timeout=self._timeout)

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None

    def _reopen(self) -> None:
        """COM8 dies mid-burst; reopen so the caller can retry."""
        if self._serial is not None:
            try:
                self._serial.close()
            except (serial.SerialException, OSError):
                pass
        self._serial = serial.Serial(self.port, self.baudrate,
                                     timeout=self._timeout)

    def write(self, data: bytes) -> None:
        if self._serial is None:
            raise TransportError("serial transport is not open")
        try:
            self._serial.write(data)
            self._serial.flush()
        except (serial.SerialException, OSError):
            self._reopen()
            self._serial.write(data)
            self._serial.flush()

    def read(self, timeout: float = 1.0) -> bytes:
        """Collect available bytes for up to ``timeout`` seconds.

        Drain pattern from the probes: the deadline extends by a quiet
        period on each received chunk, so a burst is read completely.
        """
        if self._serial is None:
            raise TransportError("serial transport is not open")
        out = bytearray()
        end = time.monotonic() + timeout
        while True:
            try:
                available = self._serial.in_waiting
            except (serial.SerialException, OSError):
                if time.monotonic() >= end:
                    return bytes(out)
                self._reopen()
                continue
            if available:
                out += self._serial.read(available)
                end = time.monotonic() + 0.3
            elif time.monotonic() >= end:
                break
            else:
                time.sleep(0.005)
        return bytes(out)