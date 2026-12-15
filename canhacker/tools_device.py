"""Device + capture MCP tools (connect, channels, send/receive, capture)."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from .device import DeviceError
from .harness import (
    ServerState,
    frame_dict,
    guard,
    identity_dict,
)
from .models import CanFrame
from .traces import frames_to_trace, write_trace

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

#: Capture polls the session with a short per-read deadline so a quiet
#: bus does not stall the whole window.
_POLL = 0.05


def register_device_tools(server: "MCPServer",
                          state: ServerState) -> None:

    @server.tool()
    @guard
    def device_connect(port: str = "COM8", timeout: float = 2.0) -> dict:
        """Connect to the CAN-Hacker device and read its identity."""
        if state.session is not None:
            raise DeviceError(
                "already connected -- device_disconnect first")
        session = state.make_session(port)
        identity = session.connect(timeout=timeout)  # rolls back on fail
        state.session = session
        state.port = port
        return {"port": port, "identity": identity_dict(identity)}

    @server.tool()
    @guard
    def device_disconnect() -> dict:
        """Close the device session."""
        was_connected = state.session is not None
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
                save_as: str | None = None) -> dict:
        """Collect received frames for ``duration`` seconds.

        Stops early at ``max_frames``. With ``save_as`` the frames are
        also written as a TEXT v3 trace file.
        """
        session = state.require_session()
        deadline = time.monotonic() + duration
        frames: list[CanFrame] = []
        while time.monotonic() < deadline:
            if max_frames is not None and len(frames) >= max_frames:
                break
            remaining = max(0.01, deadline - time.monotonic())
            frame = session.receive(timeout=min(_POLL, remaining))
            if frame is not None:
                frames.append(frame)
        payload: dict = {"frames": [frame_dict(frame) for frame in frames],
                         "count": len(frames)}
        if save_as:
            write_trace(frames_to_trace(frames), save_as)
            payload["saved"] = save_as
        return payload
