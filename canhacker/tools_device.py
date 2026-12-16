"""Device + capture MCP tools (connect, channels, send/receive, capture)."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from .analyzer import (
    CaptureBuffer,
    MessageAggregator,
    frame_bits,
    frames_per_second,
    span_seconds,
)
from .device import DeviceError, DeviceSession
from .harness import (
    ServerState,
    aggregated_message_dict,
    apply_saved_config,
    frame_dict,
    guard,
    identity_dict,
)
from .models import CanFrame
from .selftest import run_loopback
from .traces import frames_to_trace, write_trace
from .transmit import TxEngine

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

#: Capture polls the session with a short per-read deadline so a quiet
#: bus does not stall the whole window.
_POLL = 0.05

#: Ring-buffer capacity when the caller does not set max_frames.
_DEFAULT_CAPACITY = 10_000


def _channel_report(session: DeviceSession,
                    buffer: CaptureBuffer) -> dict:
    """Per-channel frame count, measured rate, and bus-load estimate."""
    report: dict = {}
    for channel in (1, 2):
        channel_frames = buffer.frames(channel=channel)
        fps = frames_per_second(channel_frames)
        bitrate = session.speed_bps(channel)
        load: float | None = None
        if bitrate is not None and channel_frames:
            span = span_seconds(channel_frames)
            if span > 0:
                bits = sum(frame_bits(frame)
                           for frame in channel_frames)
                load = bits / span / bitrate * 100.0
        report[str(channel)] = {
            "frames": len(channel_frames),
            "rate_fps": fps,
            "bitrate_bps": bitrate,
            "load_percent": load,
        }
    return report


def _tx_task_kwargs(spec: dict) -> dict:
    """Validate one task spec up front; return TxEngine.add kwargs.

    Mirrors the engine's own validation so ``transmit_start`` can be
    all-or-nothing: every spec is checked BEFORE the first task is
    registered (LOW-10), and a junk spec late in the list cannot
    leave earlier tasks partially registered.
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
    data = bytes.fromhex(kwargs["data_hex"]) if kwargs["data_hex"] else b""
    try:
        CanFrame(channel=kwargs["channel"], frame_id=kwargs["frame_id"],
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


def register_device_tools(server: MCPServer,
                          state: ServerState) -> None:

    @server.tool()
    @guard
    def device_connect(port: str = "COM8", timeout: float = 2.0) -> dict:
        """Connect to the CAN-Hacker device and read its identity.

        Any gateway/hw-filter config saved before connecting (via
        gateway_configure, gateway_load, filter_configure,
        filter_load) is reprogrammed on the device right after the
        handshake; ``applied_commands`` reports how many went out.
        """
        if state.session is not None:
            raise DeviceError(
                "already connected -- device_disconnect first")
        session = state.make_session(port)
        identity = session.connect(timeout=timeout)  # rolls back on fail
        state.session = session
        state.port = port
        applied = apply_saved_config(session, state)
        return {"port": port, "identity": identity_dict(identity),
                "applied_commands": applied}

    @server.tool()
    @guard
    def device_disconnect() -> dict:
        """Close the device session (halts TX/bomber background threads)."""
        was_connected = state.session is not None
        # MED-8: stop the background runs FIRST -- they share the wire
        # and would otherwise linger against a closing transport.
        if state.transmit is not None:
            state.transmit.stop()
            state.transmit = None
        if state.bomber is not None:
            state.bomber.stop()
            state.bomber = None
        if state.session is not None:
            state.session.close()
        state.session = None
        state.port = None
        return {"was_connected": was_connected}

    @server.tool()
    @guard
    def device_status() -> dict:
        """Session state, identity, and per-channel states."""
        if state.session is None:
            return {
                "connected": False,
                "port": None,
                "state": "disconnected",
                "identity": None,
                "channels": {"1": "closed", "2": "closed"},
            }
        session = state.session
        identity = session.identity
        return {
            "connected": True,
            "port": state.port,
            "state": session.state.value,
            "identity": (identity_dict(identity) if identity else None),
            "channels": {str(channel):
                         session.channel_state(channel).value
                         for channel in (1, 2)},
        }

    @server.tool()
    @guard
    def device_registration(timeout: float = 1.0) -> dict:
        """Read the device-side registration label and pass (L/P).

        Probe-discovered commands (not in the 2021-12 spec): the values
        live in the device license area -- ``visicom``/``AR09`` appear
        in NO host binary. Silence is tolerated: a missing value comes
        back as null.
        """
        session = state.require_session()
        label, pass_key = session.read_registration(timeout=timeout)
        return {"label": label, "pass": pass_key}

    @server.tool()
    @guard
    def channel_configure(
        channel: int,
        speed_index: int | None = None,
        fd_speed_index: int | None = None,
        terminator: bool | None = None,
    ) -> dict:
        """Configure a channel BEFORE opening it (latch rule).

        ``speed_index``: 0=10k ... 10=500k ... 12=1M (see SPEED_BPS).
        ``fd_speed_index``: 0=500k ... 5=8M (CAN-FD devices only).
        ``terminator``: 120 Ohm termination resistor on/off.
        """
        session = state.require_session()
        applied: list[str] = []
        if speed_index is not None:
            session.set_speed(channel, speed_index)
            applied.append("speed_index")
        if fd_speed_index is not None:
            session.set_fd_speed(channel, fd_speed_index)
            applied.append("fd_speed_index")
        if terminator is not None:
            session.set_terminator(channel, terminator)
            applied.append("terminator")
        return {"channel": channel, "applied": applied}

    @server.tool()
    @guard
    def channel_open(channel: int, listen: bool = False) -> dict:
        """Open a channel (``listen=True`` for silent/listen-only)."""
        session = state.require_session()
        if listen:
            session.listen_channel(channel)
        else:
            session.open_channel(channel)
        return {"channel": channel,
                "state": session.channel_state(channel).value}

    @server.tool()
    @guard
    def channel_close(channel: int) -> dict:
        """Close a channel; configuration commands work again after."""
        session = state.require_session()
        session.close_channel(channel)
        return {"channel": channel,
                "state": session.channel_state(channel).value}

    @server.tool()
    @guard
    def can_send(
        channel: int,
        frame_id: int,
        data_hex: str = "",
        extended: bool = False,
        rtr: bool = False,
        dlc: int | None = None,
        timeout: float = 1.0,
    ) -> dict:
        """Transmit one CAN frame.

        ``data_hex``: space-free hex string. RTR frames need ``dlc``
        and carry no data. ``extended`` selects the 29-bit ID space.
        """
        session = state.require_session()
        frame = CanFrame(
            channel=channel,
            frame_id=frame_id,
            data=bytes.fromhex(data_hex),
            extended_id=extended,
            rtr=rtr,
            dlc=dlc,
        )
        session.send(frame, timeout=timeout)
        return {"sent": frame_dict(frame)}

    @server.tool()
    @guard
    def can_receive(timeout: float = 1.0) -> dict:
        """Return the next received frame, or null when the bus is quiet."""
        session = state.require_session()
        frame = session.receive(timeout=timeout)
        return {"frame": frame_dict(frame) if frame is not None else None}

    @server.tool()
    @guard
    def capture(duration: float = 5.0, max_frames: int | None = None,
                aggregate: bool = False,
                save_as: str | None = None) -> dict:
        """Collect received frames for ``duration`` seconds.

        A ring buffer keeps the most recent ``max_frames`` frames
        (default 10000); evictions are counted in ``dropped``. Frames
        rejected by the channel filters (filter_configure) are counted
        in ``filtered_out``. The payload carries per-channel frame
        counts, measured rates, and bus-load estimates (when a
        channel speed was configured). With ``aggregate`` the frames
        are also folded into unique messages with a per-byte changed
        mask. With ``save_as`` the kept frames are written as a TEXT
        v3 trace file.
        """
        session = state.require_session()
        capacity = (max_frames if max_frames is not None
                    else _DEFAULT_CAPACITY)
        buffer = CaptureBuffer(capacity=capacity)
        aggregator = MessageAggregator()
        filtered_out = 0
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            remaining = max(_POLL, deadline - time.monotonic())
            frame = session.receive(timeout=min(_POLL, remaining))
            if frame is None:
                continue
            if state.filters.accepts(frame.channel, frame.frame_id):
                buffer.add(frame)
                aggregator.update(frame)
            else:
                filtered_out += 1
        frames = buffer.frames()
        payload: dict = {
            "frames": [frame_dict(frame) for frame in frames],
            "count": len(frames),
            "dropped": buffer.dropped,
            "filtered_out": filtered_out,
            "channels": _channel_report(session, buffer),
        }
        if aggregate:
            payload["messages"] = [aggregated_message_dict(message)
                                   for message in aggregator.messages()]
        if save_as:
            write_trace(frames_to_trace(frames), save_as)
            payload["saved"] = save_as
        return payload

    @server.tool()
    @guard
    def bus_stats(reset: bool = False) -> dict:
        """Per-channel RX/TX/error counters for this session.

        Counters cover the whole session; ``reset=True`` returns the
        accumulated window and zeroes the counters for the next one
        (measurement-window pattern).
        """
        session = state.require_session()
        stats = session.stats_snapshot()
        if reset:
            session.stats_reset()
        return {"stats": stats}

    @server.tool()
    @guard
    def selftest(speed_index: int = 10, repeat: int = 3,
                 frame_id: int = 0x123, data_hex: str = "DEADBEEF",
                 timeout: float = 2.0, terminator: bool = True) -> dict:
        """CH1<->CH2 loopback self-test (P3.7).

        Closes and reconfigures both channels (equal speed, optional
        terminators), transmits on CH1, and verifies the frames echo
        back on CH2. Requires the loopback cable; reports pass/fail
        plus diagnostics for cable/terminator/bitrate problems.
        """
        session = state.require_session()
        report = run_loopback(
            session, speed_index=speed_index, frame_id=frame_id,
            data=bytes.fromhex(data_hex), repeat=repeat,
            timeout=timeout, terminator=terminator)
        return {"passed": report.passed, "sent": report.sent,
                "matched": report.matched,
                "diagnostics": list(report.diagnostics)}

    @server.tool()
    @guard
    def transmit_start(tasks: list[dict], replace: bool = True) -> dict:
        """Start periodic TX tasks on a background thread (P3.5).

        Each task: ``{"channel": 1|2, "frame_id": int, "data_hex": "",
        "period_ms": 100, "count": 0, "extended": false, "rtr": false,
        "dlc": null}`` -- ``count=0`` repeats until stopped. The first
        send of every task is immediate; later sends follow the
        period. ``replace=True`` (default) stops and clears any
        previous task set; ``replace=False`` adds to the running set.
        All specs are validated before the first task registers --
        a junk spec later in the list leaves no partial set.
        """
        session = state.require_session()
        prepared = [_tx_task_kwargs(spec) for spec in tasks]
        if state.transmit is not None and replace:
            state.transmit.stop()
            state.transmit = None
        engine = state.transmit if (state.transmit is not None
                                    and not replace) else \
            TxEngine(send_fn=session.send)
        for kwargs in prepared:
            engine.add(**kwargs)
        engine.start()
        state.transmit = engine
        return {"running": engine.running, "tasks": engine.status()}

    @server.tool()
    @guard
    def transmit_status() -> dict:
        """Progress of the current TX task set (sent counts, errors)."""
        engine = state.transmit
        if engine is None:
            return {"running": False, "tasks": [], "error": None}
        return {"running": engine.running, "tasks": engine.status(),
                "error": engine.error}

    @server.tool()
    @guard
    def transmit_stop() -> dict:
        """Stop the TX thread; task progress stays readable via status."""
        engine = state.transmit
        if engine is None:
            return {"running": False, "tasks": [], "error": None}
        engine.stop()
        return {"running": False, "tasks": engine.status(),
                "error": engine.error}
