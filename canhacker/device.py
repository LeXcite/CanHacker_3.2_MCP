"""Device session: state machine over the transport + text codec.

States: DISCONNECTED -> CONNECTED (port open) -> IDENTIFIED (V/VS/VH
read). Per-channel states: CLOSED -> OPEN/LISTEN. The device enforces a
latch rule (spec: "после применения данной команды любые настроечные
команды игнорируются" after O/L) -- the session mirrors it so a config
command sent after open fails fast instead of being silently dropped.

Ack policy (fw 2.2.8.67, V answers "VG_23_11_2021", live session
rounds 6-9): config/TX commands (S/O/C/G/F/f/t...) answer with a
lone CR; U answers with BEL (``\\x07``); identity queries answer
with text. The driver tolerates both dialects -- the older
bootloader fw (VB_2020_11_10r) answered only S/C with "Y" and was
silent for everything else -- so commands are split in two:

- **ack-required** (S, C, V-family): :meth:`DeviceSession._request`
  waits for a matching line, raises DeviceTimeout on silence.
- **fire-and-forget** (O, L, t, U, ...): :meth:`DeviceSession._fire`
  drains a short grace window -- RX frames seen there queue for
  receive(), an ack/unknown line is consumed (so either dialect
  stays in sync), silence means success.

Response handling: RX frames may interleave with acks; they are queued
for :meth:`DeviceSession.receive`.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from enum import Enum

from . import protocol
from .analyzer import BusStats
from .models import FD_SPEED_BPS, SPEED_BPS, CanFrame, DeviceIdentity
from .parser import ParsedResponse, ResponseKind, parse_response
from .transport import Transport, TransportError

_POLL = 0.005        # poll interval while waiting for response lines
_IDLE_FLUSH = 0.08   # quiet period: unterminated burst = complete line
_READ_CHUNK = 0.05   # per-read deadline handed to the transport
_MIN_READ = 0.002    # final opportunistic poll at the deadline (MED-7)
_FIRE_GRACE = 0.15   # drain window for fire-and-forget commands
# Device RX timestamp period in ms. Probe 2026-12-17 (ts_wrap_probe):
# the counter wraps at exactly 60000 ms (0xDEE8=57064 -> 0x0810=2064
# across the boundary), and ts_phase_probe showed ONE counter serves
# both channels (ch1/ch2 echoes advance in lockstep). 4 hex digits
# always suffice (max 59999 = 0xEA5F); reconstruction below rebuilds
# a monotonic counter.
_TS_WRAP_MS = 60000


class DeviceState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTED = "connected"
    IDENTIFIED = "identified"


class ChannelState(Enum):
    CLOSED = "closed"
    OPEN = "open"
    LISTEN = "listen"


class DeviceError(Exception):
    """Device session failure (bad state, transport death, bad answer)."""


class DeviceTimeout(DeviceError):
    """No expected response line within the deadline."""


def _split_first_line(buffer: bytes) -> tuple[bytes | None, bytes]:
    """Split at the first CR, LF, or BEL. Returns (line, rest)/(None, buf).

    BEL (0x07) terminates its own (empty) line: fw 2.2.8.67 acks U
    with a lone BEL, and when it merges with the next command's CR
    ack in one chunk the CR must not be swallowed as the BEL's
    terminator (round 9 live failure).
    """
    for index, byte in enumerate(buffer):
        if byte in (0x0D, 0x0A, 0x07):
            return buffer[:index], buffer[index + 1:]
    return None, buffer


class DeviceSession:
    """One device, one transport, line-oriented protocol."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._state = DeviceState.DISCONNECTED
        self._identity: DeviceIdentity | None = None
        self._channels: dict[int, ChannelState] = {
            1: ChannelState.CLOSED,
            2: ChannelState.CLOSED,
        }
        self._buffer = b""
        self._rx: deque[CanFrame] = deque()
        self._stats = BusStats()
        self._speeds: dict[int, int] = {}
        self._fd_speeds: dict[int, int] = {}
        # RX timestamp wrap reconstruction (_TS_WRAP_MS): the device
        # counter wraps at 60000 ms and ONE counter serves both
        # channels, so the reference is session-wide (last RAW value
        # seen + how many wraps it absorbed).
        self._last_raw_ts: int | None = None
        self._ts_wraps = 0
        # The TX engine runs its own thread; the wire (transport +
        # line buffer + rx queue) is shared with the tool threads, so
        # every wire-touching public method takes this reentrant lock.
        self._lock = threading.RLock()

    # ------------------------------------------------------ properties

    @property
    def state(self) -> DeviceState:
        return self._state

    @property
    def identity(self) -> DeviceIdentity | None:
        return self._identity

    def channel_state(self, channel: int) -> ChannelState:
        return self._channels[channel]

    @property
    def stats(self) -> BusStats:
        """Per-channel RX/TX/error counters (P3.6)."""
        return self._stats

    def stats_snapshot(self) -> dict:
        """Per-channel counters snapshotted under the session lock.

        ``record_tx``/``record_rx`` run on the TX engine and tool
        threads under the same lock; an unlocked read could
        interleave mid-update (LOW-10).
        """
        with self._lock:
            return self._stats.snapshot()

    def stats_reset(self) -> None:
        """Zero the counters under the session lock."""
        with self._lock:
            self._stats.reset()

    def speed_bps(self, channel: int) -> int | None:
        """Classic-CAN bitrate configured for a channel, or None.

        Records what :meth:`set_speed` asked for (the device acks S);
        the FD data-phase bitrate is tracked separately and reported
        by :meth:`fd_speed_bps` (cycle M).
        """
        index = self._speeds.get(channel)
        return SPEED_BPS.get(index) if index is not None else None

    def fd_speed_bps(self, channel: int) -> int | None:
        """CAN-FD data-phase bitrate configured for a channel, or None.

        Records what :meth:`set_fd_speed` asked for (the device acks
        ``!S``); the classic bitrate is tracked separately. The H01
        identity of the current device reports no FD extension -- the
        seam is wired for spec parity (cycle M).
        """
        index = self._fd_speeds.get(channel)
        return FD_SPEED_BPS.get(index) if index is not None else None

    # --------------------------------------------------------- connect

    def connect(self, timeout: float = 2.0) -> DeviceIdentity:
        """Open the transport and read V/VS/VH; roll back on failure."""
        self._transport.open()
        self._state = DeviceState.CONNECTED
        self._last_raw_ts = None   # new epoch: restart wrap tracking
        self._ts_wraps = 0
        try:
            version = self._request(protocol.cmd_version(),
                                    expect=ResponseKind.VERSION,
                                    timeout=timeout)
            serial_number = self._request(protocol.cmd_serial(),
                                          expect=ResponseKind.SERIAL,
                                          timeout=timeout)
            hardware = self._request(protocol.cmd_hardware_id(),
                                     expect=ResponseKind.HARDWARE,
                                     timeout=timeout)
        except (DeviceError, TransportError):
            try:
                self._transport.close()
            except TransportError:
                pass
            self._state = DeviceState.DISCONNECTED
            raise
        missing = [name
                   for name, value in (
                       ("version", version.text),
                       ("serial number", serial_number.text),
                       ("hardware", hardware.hardware))
                   if value is None]
        if missing:
            # parser guarantees these for the three identity kinds;
            # the check keeps a parser regression loud instead of
            # building a half-empty identity (cycle H: assert -> raise)
            raise DeviceError(
                f"identity response missing: {', '.join(missing)}")
        self._identity = DeviceIdentity(
            firmware_version=version.text,
            serial_number=serial_number.text,
            hardware=hardware.hardware,
        )
        self._state = DeviceState.IDENTIFIED
        return self._identity

    def read_registration(self,
                          timeout: float = 1.0) -> tuple[str | None, str | None]:
        """Read the device-side registration label/pass (L/P commands).

        Probe-discovered commands (not in the 2021-12 spec). Silence is
        tolerated: each missing value comes back as None.
        """
        self._require_identified()
        return (self._try_text(protocol.cmd_label(), timeout=timeout),
                self._try_text(protocol.cmd_pass(), timeout=timeout))

    def close(self) -> None:
        """Close the transport and reset all state."""
        with self._lock:
            self._transport.close()
            self._state = DeviceState.DISCONNECTED
            self._identity = None
            self._channels = {1: ChannelState.CLOSED,
                              2: ChannelState.CLOSED}
            self._buffer = b""
            self._rx.clear()
            self._stats.reset()
            self._speeds.clear()
            self._fd_speeds.clear()
            self._last_raw_ts = None
            self._ts_wraps = 0

    # -------------------------------------------------------- channels

    def set_speed(self, channel: int, index: int,
                  timeout: float = 1.0) -> None:
        """Classic CAN speed by index (0..D); must precede open."""
        self._require_identified()
        self._check_channel(channel)
        self._config(protocol.cmd_set_speed(channel, index),
                     channel=channel, timeout=timeout)
        self._speeds[channel] = index

    def set_fd_speed(self, channel: int, index: int,
                     timeout: float = 1.0) -> None:
        """CAN-FD speed by index (0..5); must precede open."""
        self._require_identified()
        self._check_channel(channel)
        self._config(protocol.cmd_set_fd_speed(channel, index),
                     channel=channel, timeout=timeout)
        self._fd_speeds[channel] = index

    def set_terminator(self, channel: int, on: bool,
                       timeout: float = 1.0) -> None:
        """Termination resistor on/off; must precede open.

        Fire-and-forget: U is silent on CH 3.x (physical DIP-switch
        terminator; probes 19-20).
        """
        self._require_identified()
        self._check_channel(channel)
        self._latch_check(channel)
        self._fire(protocol.cmd_terminator(channel, on), timeout=timeout)

    def open_channel(self, channel: int, *, listen: bool = False,
                     timeout: float = _FIRE_GRACE) -> None:
        """Open a channel (normal or listen-only).

        Fire-and-forget: O is silent on this firmware (probes 19-20),
        so the channel state is set optimistically after the grace
        window.

        FD seam (cycle M): the FD channel modes --
        ``!O<ch><l><b>`` (:func:`protocol.cmd_open_fd`) and
        ``!L<ch><b>`` (:func:`protocol.cmd_listen_fd`) -- stay
        unwired for good: no FD-capable device is in the fleet
        (user decision 2026-12-17; the H01 identity reports no FD
        extension). The builders stay for spec parity; an
        ``fd: bool`` parameter here would select them.
        """
        self._require_identified()
        self._check_channel(channel)
        self._require_channel_closed(channel)
        self._fire(protocol.cmd_open(channel, listen=listen),
                   timeout=timeout)
        self._channels[channel] = (ChannelState.LISTEN if listen
                                   else ChannelState.OPEN)

    def listen_channel(self, channel: int,
                       timeout: float = _FIRE_GRACE) -> None:
        """Open a channel in listen (silent) mode via L.

        Quirk: L1 collides with the registration-label command -- the
        device answers the label text (probe 19); _fire consumes it.
        """
        self._require_identified()
        self._check_channel(channel)
        self._require_channel_closed(channel)
        self._fire(protocol.cmd_listen(channel), timeout=timeout)
        self._channels[channel] = ChannelState.LISTEN

    def close_channel(self, channel: int, timeout: float = 1.0) -> None:
        """Close a channel; config commands work again afterwards."""
        self._require_identified()
        self._check_channel(channel)
        self._request(protocol.cmd_close(channel),
                      expect=(ResponseKind.OK, ResponseKind.YES),
                      timeout=timeout)
        self._channels[channel] = ChannelState.CLOSED

    # ------------------------------------------------------------ data

    def send(self, frame: CanFrame, timeout: float = _FIRE_GRACE) -> None:
        """Transmit one frame; the channel must be open.

        Fire-and-forget: t/T is silent on this firmware (probes 19-20).
        Safe to call from the TX engine thread.
        """
        with self._lock:
            self._require_identified()
            if self._channels[frame.channel] == ChannelState.CLOSED:
                raise DeviceError(
                    f"channel {frame.channel} is closed -- open it first")
            self._fire(protocol.cmd_send(frame), timeout=timeout)
            self._stats.record_tx(frame)

    def receive(self, timeout: float = 1.0) -> CanFrame | None:
        """Return the next received frame, or None on timeout.

        Frames queued by earlier commands (RX lines seen while waiting
        for an ack) are returned first.
        """
        with self._lock:
            self._require_identified()
            frame = self._pop_rx()
            if frame is not None:
                return frame
            deadline = time.monotonic() + timeout
            self._drain_lines(
                deadline,
                lambda parsed: parsed.kind == ResponseKind.RX_FRAME)
            return self._pop_rx()

    def _pop_rx(self) -> CanFrame | None:
        """Pop the oldest queued RX frame, counting it once (P3.6)."""
        if not self._rx:
            return None
        frame = self._rx.popleft()
        self._stats.record_rx(frame)
        return frame

    def fire_commands(self, commands: Iterable[bytes],
                      timeout: float = 0.02) -> None:
        """Send fire-and-forget commands (filter/gateway programming).

        The whole batch goes out as ONE write followed by a single
        short grace drain: CRLF-terminated commands concatenate into a
        valid serial stream, and per-command draining cost a _READ_CHUNK
        (~55 ms) each on the live COM8 -- a 16-filter gateway config
        held the session lock for seconds that way (MED-7). RX frames
        seen during the drain queue for receive(); any other line (ack
        or unknown text) is consumed so spec-compliant firmware that
        DOES answer stays in sync; silence means success.
        """
        with self._lock:
            self._require_identified()
            batch = b"".join(commands)
            if not batch:
                return
            self._transport.write(batch)
            deadline = time.monotonic() + timeout
            self._drain_lines(
                deadline,
                lambda parsed: parsed.kind != ResponseKind.RX_FRAME)

    # --------------------------------------------------------- internal

    def _require_connected(self) -> None:
        if self._state == DeviceState.DISCONNECTED:
            raise DeviceError("session is not connected")

    def _require_identified(self) -> None:
        if self._state != DeviceState.IDENTIFIED:
            raise DeviceError("device is not identified -- connect() first")

    def _require_channel_closed(self, channel: int) -> None:
        state = self._channels[channel]
        if state != ChannelState.CLOSED:
            raise DeviceError(f"channel {channel} is already {state.value}")

    def _check_channel(self, channel: int) -> None:
        if channel not in (1, 2):
            raise DeviceError(f"channel must be 1 or 2, got {channel}")

    def _latch_check(self, channel: int) -> None:
        """Reject config commands while the channel is not CLOSED."""
        state = self._channels[channel]
        if state != ChannelState.CLOSED:
            raise DeviceError(
                f"channel {channel} is {state.value}: the device "
                "ignores config commands after O/L (latch rule)")

    def _config(self, command: bytes, channel: int | None,
                timeout: float) -> None:
        """Send an ack-required configuration command (latch rule).

        After O/L the device ignores config commands (spec); sending
        one anyway would fail silently, so the session rejects it up
        front.
        """
        if channel is not None:
            self._latch_check(channel)
        self._request(command,
                      expect=(ResponseKind.OK, ResponseKind.YES),
                      timeout=timeout)

    def _fire(self, command: bytes,
              timeout: float = _FIRE_GRACE) -> None:
        """Send a command without waiting for a specific ack (O/t/U...).

        Drains a short grace window: RX frames seen there queue for
        receive(); any other line (ack or unknown text) is consumed so
        both dialects stay in sync -- fw 2.2.8.67 answers with CR/BEL,
        the old bootloader firmware was silent (probes 19-20); either
        way, silence means success.
        """
        with self._lock:
            self._require_connected()
            self._transport.write(command)
            deadline = time.monotonic() + timeout
            self._drain_lines(
                deadline,
                lambda parsed: parsed.kind != ResponseKind.RX_FRAME)

    def _drain_lines(self, deadline: float,
                     on_line: Callable[[ParsedResponse], bool]
                     ) -> ParsedResponse | None:
        """Read lines until ``on_line`` stops the drain or the deadline.

        Returns the parsed line that stopped the drain, or None when
        the deadline expired first. RX frames seen on the way are
        queued for :meth:`receive`. A malformed line -- the idle or
        deadline flush of a PARTIAL tail when the bus goes quiet
        mid-line (CR HIGH-1) -- is counted against its channel and
        dropped, so one bit-rot line cannot tear a whole capture, TX
        task or bomber sweep.

        The MED-7 one-harvest rule lives here: ``final_poll`` is
        granted only on the first iteration, so an endless RX stream
        cannot make the loop harvest forever (round 6 freeze).
        """
        polled = False
        while True:
            line = self._next_line(deadline, final_poll=not polled)
            polled = True
            if line is None:
                return None
            try:
                parsed = parse_response(line)
            except ValueError:
                self._record_junk(line)
                continue
            if (parsed.kind == ResponseKind.RX_FRAME
                    and parsed.frame is not None):
                self._rx.append(self._reconstruct_ts(parsed.frame))
            if on_line(parsed):
                return parsed

    def _reconstruct_ts(self, frame: CanFrame) -> CanFrame:
        """Rebuild a monotonic ms timestamp across the 60 s wrap.

        The device counter wraps at 60000 ms (probe 2026-12-17); a
        capture longer than a minute would otherwise see ts go
        backwards -- span/fps collapse to zero and trace ``time_ms``
        undercounts. The reference is session-wide: ONE counter serves
        both channels and frames arrive in ts order, so a channel that
        stays quiet across the wrap still gets the shift. Returns the
        same frame untouched while no wrap has been seen (the common
        case -- no pydantic copy on the hot path).
        """
        ts = frame.timestamp_ms
        if ts is None:
            return frame
        if self._last_raw_ts is not None and ts < self._last_raw_ts:
            self._ts_wraps += 1
        self._last_raw_ts = ts
        if self._ts_wraps:
            return frame.model_copy(update={
                "timestamp_ms": ts + self._ts_wraps * _TS_WRAP_MS})
        return frame

    def _record_junk(self, line: bytes) -> None:
        """Count an unparseable RX line against its channel, when known.

        Only RX-head lines fail to parse (the parser raises ValueError
        solely from ``_parse_rx_frame``), so the channel char is at
        ``line[1]`` whenever the line is long enough; anything else is
        dropped silently.
        """
        if (len(line) > 1 and line[0:1] in b"tTrRdDbB"
                and line[1:2] in b"12"):
            self._stats.record_error(1 if line[1] == 0x31 else 2)

    def _try_text(self, command: bytes, timeout: float = 1.0) -> str | None:
        """Read a free-text answer (L/P); None when the device is silent."""
        try:
            answer = self._request(command,
                                   expect=(ResponseKind.UNKNOWN,),
                                   timeout=timeout)
        except DeviceTimeout:
            return None
        return answer.text

    def _request(self, command: bytes, *,
                 expect: ResponseKind | tuple[ResponseKind, ...],
                 timeout: float) -> ParsedResponse:
        """Send one command; wait for a line of an expected kind.

        RX frames seen on the way are queued for receive(); other lines
        (acks, unknown text) are skipped.
        """
        with self._lock:
            self._require_connected()
            self._transport.write(command)
            deadline = time.monotonic() + timeout
            kinds = expect if isinstance(expect, tuple) else (expect,)
            stopping = self._drain_lines(
                deadline, lambda parsed: parsed.kind in kinds)
            if stopping is None:
                pretty = "/".join(kind.value for kind in kinds)
                raise DeviceTimeout(
                    f"no {pretty} response within {timeout}s")
            return stopping

    def _next_line(self, deadline: float, *,
                   final_poll: bool = True) -> bytes | None:
        """Return the next complete line from the buffer/transport.

        Line terminators: CR, LF, or BEL (see ``_split_first_line``).
        An unterminated burst is flushed
        after a quiet period -- this firmware answers V without CRLF
        (probe18 quirk) -- and once more at the deadline. At the
        deadline one final opportunistic harvest is allowed (MED-7)
        unless ``final_poll`` is False: a caller draining in a loop
        passes it only on its first iteration, so an endless RX
        stream cannot make the loop harvest forever (round 6 freeze).
        """
        last_byte_at: float | None = None
        while True:
            line, rest = _split_first_line(self._buffer)
            if line is not None:
                self._buffer = rest
                return line
            now = time.monotonic()
            if (self._buffer and last_byte_at is not None
                    and now - last_byte_at >= _IDLE_FLUSH):
                line, self._buffer = self._buffer, b""
                return line
            if now >= deadline:
                if not self._buffer and final_poll:
                    # One final opportunistic poll: a frame already in
                    # flight when the window closed still counts. Without
                    # it, receive(timeout=0) would never touch the
                    # transport and a zero-window sweep would miss every
                    # echo (MED-7).
                    try:
                        final = self._transport.read(_MIN_READ)
                    except TransportError as error:
                        raise DeviceError(
                            f"transport died: {error}") from error
                    if final:
                        self._buffer += final
                        final_poll = False  # one harvest per call
                        continue
                if self._buffer:
                    line, self._buffer = self._buffer, b""
                    return line
                return None
            try:
                chunk = self._transport.read(_READ_CHUNK, deadline=deadline)
            except TransportError as error:
                raise DeviceError(f"transport died: {error}") from error
            if chunk:
                self._buffer += chunk
                last_byte_at = time.monotonic()
            else:
                time.sleep(_POLL)