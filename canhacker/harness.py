"""Shared harness for the MCP tools: state, error envelope, serializers.

The envelope is the P2.4 "typed error model mapped to MCP error
shape": every tool returns ``{"ok": True, ...}`` or
``{"ok": False, "error": ..., "error_type": ...}`` instead of raising
across the wire.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from functools import wraps
from typing import TYPE_CHECKING, Any

from .analyzer import AggregatedMessage
from .dbc import DbcError, DbcRegistry, MessageInfo, SignalInfo
from .device import DeviceError, DeviceSession
from .filters import FilterSet, device_filter_commands
from .gateway import GatewayConfig, gateway_commands
from .models import CanFrame, DeviceIdentity
from .traces import TraceHeader, TraceRow
from .transmit import TxEngine
from .transport import SerialTransport, TransportError

if TYPE_CHECKING:
    from .idle import IdleWatchdog  # cycle-breaker: idle imports harness
    from .tools_bomber import BomberRun  # cycle-breaker: types only


class ServerState:
    """Server-scoped mutable state: the device session + DBC registry."""

    def __init__(
        self,
        session_factory: Callable[[str], DeviceSession] | None = None,
    ) -> None:
        self._session_factory = (
            session_factory or _default_session_factory)
        self.session: DeviceSession | None = None
        self.port: str | None = None
        self.dbc = DbcRegistry()
        self.filters = FilterSet()
        self.transmit: TxEngine | None = None
        self.gateway = GatewayConfig()
        # Background bomber run; TYPE_CHECKING import breaks the
        # harness <-> tools_bomber cycle (tools_bomber imports harness).
        self.bomber: BomberRun | None = None
        # Check-then-act guard for the lifecycle tools (arch F12):
        # mcp runs sync tools in threads, so device_connect's
        # "already connected?" check + assignment, device_disconnect's
        # ref capture + nulling, and the transmit/bomber start
        # replace-or-append decisions must not interleave. Ordering
        # rule: state.lock is always taken BEFORE engine/session
        # locks -- no code path takes them in the other order.
        self.lock = threading.RLock()
        # Idle watchdog (cycle 44): attached by main() before the
        # server runs; touch() is a no-op without it, so tool tests
        # that build a server directly never need one.
        self._idle_watchdog: IdleWatchdog | None = None

    def make_session(self, port: str) -> DeviceSession:
        return self._session_factory(port)

    def require_session(self) -> DeviceSession:
        if self.session is None:
            raise DeviceError(
                "no device session -- call device_connect first")
        return self.session

    def attach_idle_watchdog(self, watchdog: IdleWatchdog) -> None:
        self._idle_watchdog = watchdog

    def touch(self) -> None:
        """Record activity; forwards to the watchdog when attached."""
        watchdog = self._idle_watchdog
        if watchdog is not None:
            watchdog.touch()

    def is_busy(self) -> bool:
        """True while a transmit task or bomber run is active.

        Lock-free read: the running properties only check thread
        liveness, so the state-lock ordering rule is not involved.
        """
        transmit = self.transmit
        bomber = self.bomber
        return ((transmit is not None and transmit.running)
                or (bomber is not None and bomber.running))


def _default_session_factory(port: str) -> DeviceSession:
    return DeviceSession(SerialTransport(port))


def apply_saved_config(session: DeviceSession,
                       state: ServerState) -> int:
    """Reprogram the saved gateway + hw-filter config on the device.

    Called right after ``device_connect`` so a configuration saved
    BEFORE connecting is not silently lost (host/device parity, MED-4;
    CBA writes the gateway config to a file and applies it). A fresh
    device has no stale filter slots, so no trailing clears here --
    the configure/load tools handle shrinking sets themselves.
    Returns the number of device commands sent.
    """
    commands: list[bytes] = []
    for channel in (1, 2):
        gateway_config = state.gateway.get(channel)
        if gateway_config.enabled or gateway_config.filters:
            commands += gateway_commands(gateway_config)
        channel_filter = state.filters.get(channel)
        if channel_filter.hw:
            commands += device_filter_commands(channel, channel_filter.hw)
    if commands:
        session.fire_commands(commands)
    return len(commands)


# ------------------------------------------------------------- envelope

#: Errors that become an envelope instead of escaping the tool.
#: KeyError/TypeError/IndexError cover junk dict input from LLM
#: clients reaching tool internals (MED-5): the envelope convention
#: must hold for every tool, not just the domain ones.
GUARDED_ERRORS = (
    DeviceError, DbcError, TransportError, OSError, ValueError,
    KeyError, TypeError, IndexError,
)


def ok(**payload: Any) -> dict:
    return {"ok": True, **payload}


def fail(error: BaseException) -> dict:
    return {"ok": False,
            "error": str(error),
            "error_type": type(error).__name__}


def check_paging(offset: int, limit: int) -> None:
    """Guard paged reads: a negative offset/limit would silently slice
    from the END of the collection (Python semantics) instead of
    erroring; ``limit=0`` stays the documented "no cap" value."""
    if offset < 0:
        raise ValueError(f"offset must be >= 0, got {offset}")
    if limit < 0:
        raise ValueError(f"limit must be >= 0, got {limit}")


def guard(
    target: Callable | ServerState,
    state: ServerState | None = None,
) -> Callable:
    """Wrap a tool: dict payload -> ok envelope; domain error -> fail.

    Bare (``@guard``) or bound to state (``@guard(state)``): the
    bound form records activity on every call, so the idle watchdog
    (cycle 44) does not fire while the server is in use.
    """
    if isinstance(target, ServerState):
        def decorate(fn: Callable) -> Callable:
            return _guarded(fn, target)

        return decorate
    return _guarded(target, state)


def _guarded(fn: Callable, state: ServerState | None) -> Callable:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict:
        if state is not None:
            state.touch()
        try:
            return ok(**fn(*args, **kwargs))
        except GUARDED_ERRORS as error:
            return fail(error)

    return wrapper


# ---------------------------------------------------------- serializers

def identity_dict(identity: DeviceIdentity) -> dict:
    hardware = identity.hardware
    return {
        "firmware_version": identity.firmware_version,
        "serial_number": identity.serial_number,
        "hardware": {
            "extensions": hardware.extensions,
            "family": hardware.family,
            "family_name": hardware.family_name,
            "can_fd": hardware.can_fd,
        },
    }


def frame_dict(frame: CanFrame) -> dict:
    return {
        "channel": frame.channel,
        "frame_id": frame.frame_id,
        "frame_id_hex": f"{frame.frame_id:X}",
        "data_hex": frame.data.hex().upper(),
        "dlc": frame.dlc if frame.rtr else len(frame.data),
        "extended": frame.extended_id,
        "rtr": frame.rtr,
        "fd": frame.fd,
        "brs": frame.brs,
        "timestamp_ms": frame.timestamp_ms,
    }


def aggregated_message_dict(message: AggregatedMessage) -> dict:
    """Serialized aggregated (unique) message with changed-byte mask."""
    return {
        "channel": message.channel,
        "frame_id": message.frame_id,
        "frame_id_hex": f"{message.frame_id:X}",
        "extended": message.extended,
        "rtr": message.rtr,
        "dlc": message.dlc,
        "data_hex": message.data.hex().upper(),
        "changed_hex": message.changed.hex().upper(),
        "count": message.count,
        "first_ts_ms": message.first_ts_ms,
        "last_ts_ms": message.last_ts_ms,
    }


def row_dict(row: TraceRow) -> dict:
    return {
        "timestamp_s": row.timestamp_s,
        "channel": row.channel,
        "flags": row.flags,
        "flags_hex": f"{row.flags:04X}",
        "frame_id": row.frame_id,
        "frame_id_hex": f"{row.frame_id:X}",
        "dlc": row.dlc,
        "data_hex": row.data.hex().upper(),
        "ascii": row.ascii_field,
        "comment": row.comment,
    }


def header_dict(header: TraceHeader) -> dict:
    return {
        "format": header.format,
        "version": header.version,
        "bit_width": header.bit_width,
        "row_count": header.row_count,
        "time_ms": header.time_ms,
        "start_time": header.start_time,
        "device_lines": list(header.device_lines),
    }


def message_dict(message: MessageInfo) -> dict:
    return {
        "frame_id": message.frame_id,
        "frame_id_hex": f"{message.frame_id:X}",
        "name": message.name,
        "dlc": message.dlc,
        "is_extended_frame": message.is_extended_frame,
        "is_fd": message.is_fd,
        "is_multiplexed": message.is_multiplexed,
        "cycle_time": message.cycle_time,
        "signal_count": len(message.signals),
    }


def signal_dict(signal: SignalInfo) -> dict:
    return {
        "name": signal.name,
        "start": signal.start,
        "length": signal.length,
        "byte_order": signal.byte_order,
        "scale": signal.scale,
        "offset": signal.offset,
        "minimum": signal.minimum,
        "maximum": signal.maximum,
        "unit": signal.unit,
        "is_multiplexer": signal.is_multiplexer,
        "choices": {str(key): value
                    for key, value in signal.choices.items()},
    }
