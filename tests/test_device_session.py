"""Tests for canhacker.device -- session state machine over transport.

Covers: connect/identify, the post-open config latch rule, channel
states, send/receive with interleaved RX frames, registration reads.
"""
import threading

import pytest

from canhacker.device import (
    ChannelState,
    DeviceError,
    DeviceSession,
    DeviceState,
    DeviceTimeout,
)
from canhacker.models import CanFrame
from canhacker.transport import MockTransport

ID = {
    b"V\r": b"VB_2020_11_10r\r",
    b"VS\r": b"S0000000000000E89\r",
    b"VH\r": b"H01\r",
    b"L\r": b"pipvisicom_work\r",
    b"P\r": b"AR09xF3ZoP\r",
}


def identity_handler(extra: dict | None = None,
                     default: bytes | None = b"\r"):
    """Handler answering identity commands; `extra`/`default` override."""
    table = dict(ID)
    if extra:
        table.update(extra)

    def handler(request: bytes) -> bytes | None:
        for prefix, response in table.items():
            if request.startswith(prefix):
                return response
        return default

    return handler


def connected_session(handler=None, extra: dict | None = None) -> DeviceSession:
    if handler is None:
        handler = identity_handler(extra=extra)
    session = DeviceSession(MockTransport(handler=handler))
    session.connect(timeout=0.5)
    return session


# ------------------------------------------------------------- connect

def test_connect_reads_identity():
    t = MockTransport(handler=identity_handler())
    s = DeviceSession(t)
    ident = s.connect(timeout=0.5)
    assert ident.firmware_version == "VB_2020_11_10r"
    assert ident.serial_number == "0000000000000E89"
    assert ident.hardware is not None
    assert ident.hardware.family == 1
    assert ident.hardware.can_fd is False
    assert s.state == DeviceState.IDENTIFIED
    assert t.writes[:3] == [b"V\r", b"VS\r", b"VH\r"]
    s.close()
    assert s.state == DeviceState.DISCONNECTED
    assert not t.is_open


def test_connect_without_version_fails():
    # device answers only acks -- no version string
    t = MockTransport(handler=lambda request: b"\r")
    s = DeviceSession(t)
    with pytest.raises(DeviceError):
        s.connect(timeout=0.3)
    assert s.state == DeviceState.DISCONNECTED
    assert not t.is_open  # rolled back


def test_connect_with_silent_serial_fails():
    def handler(request: bytes):
        if request.startswith(b"V\r"):
            return ID[b"V\r"]
        return b""  # VS/VH silent (latched-device pattern)

    s = DeviceSession(MockTransport(handler=handler))
    with pytest.raises(DeviceTimeout):
        s.connect(timeout=0.3)
    assert s.state == DeviceState.DISCONNECTED


def test_operations_before_connect_fail():
    s = DeviceSession(MockTransport(handler=identity_handler()))
    with pytest.raises(DeviceError):
        s.set_speed(1, 10)
    with pytest.raises(DeviceError):
        s.send(CanFrame(channel=1, frame_id=0x100))


def test_bad_channel_numbers_fail():
    s = connected_session()
    with pytest.raises(DeviceError):
        s.set_speed(3, 10)
    with pytest.raises(DeviceError):
        s.open_channel(3)
    with pytest.raises(DeviceError):
        s.close_channel(0)
    s.close()


# ------------------------------------------------------- channel state

def test_channel_states_and_latch_rule():
    s = connected_session()
    assert s.channel_state(1) == ChannelState.CLOSED

    s.set_speed(1, 10)  # 500k before open: ok
    s.open_channel(1)
    assert s.channel_state(1) == ChannelState.OPEN

    # spec latch rule: after O the device ignores config commands
    with pytest.raises(DeviceError):
        s.set_speed(1, 8)
    with pytest.raises(DeviceError):
        s.open_channel(1)  # already open

    s.close_channel(1)
    assert s.channel_state(1) == ChannelState.CLOSED
    s.set_speed(1, 8)  # ok again after close

    s.listen_channel(2)
    assert s.channel_state(2) == ChannelState.LISTEN
    with pytest.raises(DeviceError):
        s.set_speed(2, 8)
    s.close()


def test_open_channel_wire_bytes():
    t = MockTransport(handler=identity_handler())
    s = DeviceSession(t)
    s.connect(timeout=0.5)
    s.open_channel(1)
    assert b"O10\r" in t.writes
    s.listen_channel(2)
    assert b"L2\r" in t.writes
    s.close_channel(1)
    assert b"C1\r" in t.writes
    s.close()


def test_set_speed_wire_bytes():
    t = MockTransport(handler=identity_handler())
    s = DeviceSession(t)
    s.connect(timeout=0.5)
    s.set_speed(1, 10)
    assert b"S1A\r" in t.writes
    s.set_speed(2, 7)
    assert b"S27\r" in t.writes
    s.close()


# ---------------------------------------------------------------- send

def test_send_frame():
    s = connected_session()
    s.open_channel(1)
    s.send(CanFrame(channel=1, frame_id=0x123, data=b"\x01\x02"),
           timeout=0.5)
    s.close()


def test_send_on_closed_channel_fails():
    s = connected_session()
    with pytest.raises(DeviceError):
        s.send(CanFrame(channel=1, frame_id=0x123), timeout=0.5)
    s.close()


def test_send_on_silent_device_succeeds():
    # probes 19-20: O and t are SILENT on VB_2020_11_10r -- both are
    # fire-and-forget, so a silent device still opens and sends.
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        return None  # everything else silent

    s = connected_session(handler=handler)
    s.open_channel(1)
    assert s.channel_state(1) == ChannelState.OPEN
    s.send(CanFrame(channel=1, frame_id=0x123, data=b"\x01\x02"),
           timeout=0.2)
    s.close()


def test_terminator_is_fire_and_forget():
    # U is silent on CH 3.x (physical DIP terminator; probes 19-20)
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        return None

    s = connected_session(handler=handler)
    s.set_terminator(1, True)  # must not raise
    s.set_terminator(1, False)
    s.close()


def test_fire_consumes_ack_so_state_stays_in_sync():
    # Spec-style firmware acks O with a CR; C1 stays silent. If _fire
    # leaked the CR, close_channel would consume the phantom line and
    # pass instead of timing out.
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        if request.startswith(b"O"):
            return b"\r"
        return None  # C1 silent

    s = connected_session(handler=handler)
    s.open_channel(1)  # consumes the CR ack
    assert s.channel_state(1) == ChannelState.OPEN
    with pytest.raises(DeviceTimeout):
        s.close_channel(1, timeout=0.2)
    s.close()


def test_send_queues_interleaved_rx():
    # a t command answered with a frame line (bus echo simulation):
    # _fire must queue it for receive() instead of eating it
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        if request.startswith(b"t"):
            return b"t11231000042\r"
        return b"\r"

    s = connected_session(handler=handler)
    s.open_channel(1)
    s.send(CanFrame(channel=1, frame_id=0x123), timeout=0.3)
    frame = s.receive(timeout=0.3)
    assert frame is not None
    assert frame.frame_id == 0x123
    assert frame.timestamp_ms == 0x42
    s.close()


# ------------------------------------------------------- stats + speed


def test_session_stats_track_tx_and_rx():
    extra = {b"C1\r": b"t11231000042\r\r"}  # close emits one RX frame
    s = connected_session(extra=extra)
    s.open_channel(1)
    s.send(CanFrame(channel=1, frame_id=0x123, data=b"\x00"), timeout=0.2)
    assert s.stats.counters(1).tx == 1
    s.close_channel(1)
    assert s.receive(timeout=0.3) is not None
    assert s.stats.counters(1).rx == 1
    s.close()


def test_session_speed_bps_tracking():
    s = connected_session()
    assert s.speed_bps(1) is None  # nothing configured yet
    s.set_speed(1, 10)
    assert s.speed_bps(1) == 500_000
    s.set_speed(2, 7)
    assert s.speed_bps(2) == 125_000
    s.close()


def test_session_queues_8000_rx_frames():
    # P3.8 throughput: one 8000-line RX burst must queue completely
    # (parser + queue path), then drain one by one.
    blob = b"".join(
        f"t1{i % 0x800:03X}1{i & 0xFF:02X}0000\r".encode()
        for i in range(8000))
    extra = {b"C1\r": blob + b"\r"}
    s = connected_session(extra=extra)
    s.open_channel(1)
    s.close_channel(1)  # C1 -> blob queues, trailing CR is the ack
    count = 0
    while s.receive(timeout=1.0) is not None:
        count += 1
    assert count == 8000
    s.close()


# ------------------------------------------------------------- receive

def test_receive_returns_interleaved_frame():
    # close_channel(1) triggers a frame + ack in one chunk: the session
    # must queue the frame and return on the ack.
    s = connected_session(extra={b"C1\r": b"t11231000042\r\r"})
    s.open_channel(1)
    s.close_channel(1)
    frame = s.receive(timeout=0.3)
    assert frame is not None
    assert frame.channel == 1
    assert frame.frame_id == 0x123
    assert frame.data == b"\x00"
    assert frame.timestamp_ms == 0x42
    s.close()


def test_receive_returns_none_on_silence():
    s = connected_session()
    assert s.receive(timeout=0.2) is None
    s.close()


def test_receive_multiple_frames_in_order():
    s = connected_session(extra={
        b"C1\r": b"t11231000042\rt1456200000043\r\r",
    })
    s.open_channel(1)
    s.close_channel(1)
    first = s.receive(timeout=0.3)
    second = s.receive(timeout=0.3)
    assert first is not None and first.frame_id == 0x123
    assert second is not None and second.frame_id == 0x456
    assert second.timestamp_ms == 0x43
    s.close()


# -------------------------------------------------------- registration

def test_read_registration():
    s = connected_session()
    label, key = s.read_registration()
    assert label == "pipvisicom_work"
    assert key == "AR09xF3ZoP"
    s.close()


def test_read_registration_tolerates_silence():
    def handler(request: bytes):
        if request in (b"V\r", b"VS\r", b"VH\r"):
            return ID[request]
        return b""  # L/P silent

    s = connected_session(handler=handler)
    label, key = s.read_registration()
    assert label is None
    assert key is None
    s.close()


# -------------------------------------------------------- endless flood

class _FloodTransport:
    """Transport with an endless instant RX stream (gateway bounce).

    Identity commands get queued answers from ``ID``; every other read
    yields one more RX frame line, instantly and forever -- the shape
    that froze the session when the device echoed ~5000 fps on the
    physical loopback (round 6).
    """

    def __init__(self) -> None:
        self._open = False
        self._pending: list[bytes] = []
        self.writes: list[bytes] = []

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write(self, data: bytes) -> None:
        self.writes.append(data)
        for prefix, response in ID.items():
            if data.startswith(prefix):
                self._pending.append(response)
                return

    def read(self, timeout: float = 1.0,
             deadline: float | None = None) -> bytes:
        if self._pending:
            return self._pending.pop(0)
        return b"t112300000042\r"


def _flood_session() -> DeviceSession:
    session = DeviceSession(_FloodTransport())
    session.connect(timeout=0.5)
    return session


def _run_bounded(fn, timeout: float = 2.0):
    """Run fn() on a daemon thread; the test fails if it hangs."""
    done = threading.Event()
    box: dict = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as error:  # noqa: BLE001
            box["error"] = error
        finally:
            done.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert done.wait(timeout), f"did not finish within {timeout}s (hang)"
    if "error" in box:
        raise box["error"]
    return box.get("value")


def test_send_terminates_under_endless_flood():
    # round 6: with the gateway echoing ~5000 fps every read yielded
    # data, so the _fire drain loop re-harvested forever and froze.
    s = _flood_session()

    def run():
        s.open_channel(1)  # _fire drain under the flood
        s.send(CanFrame(channel=1, frame_id=0x123), timeout=0.3)

    _run_bounded(run)
    frame = s.receive(timeout=0.3)  # frames queued during the drains
    assert frame is not None
    assert frame.frame_id == 0x123
    s.close()


def test_request_times_out_bounded_under_flood():
    # _request must terminate too: no ack ever arrives, only frames.
    s = _flood_session()

    def run():
        with pytest.raises(DeviceTimeout):
            s.set_speed(2, 10, timeout=0.3)

    _run_bounded(run)
    s.close()


def test_fire_commands_terminates_under_endless_flood():
    s = _flood_session()
    _run_bounded(lambda: s.fire_commands([b"G10\r"]))
    s.close()


def test_receive_returns_flooded_frame():
    # regression guard: receive() still harvests the first frame
    s = _flood_session()
    frame = _run_bounded(lambda: s.receive(timeout=0.5))
    assert frame is not None
    assert frame.frame_id == 0x123
    s.close()


def test_chunked_bel_ack_does_not_swallow_the_next_ack():
    # live round 9: U11's BEL ack and S1A's CR ack arrived in ONE
    # chunk (b"\x07\r"); CR/LF-only splitting let the BEL swallow the
    # CR as its terminator, the OK line never appeared and set_speed
    # timed out ("no ok/yes response within 1.0s"). BEL must terminate
    # its own line so the following CR still parses as an ack.
    class _ChunkTransport(MockTransport):
        """read() returns all queued responses as one chunk, like the
        real serial when commands go back to back."""

        def read(self, timeout: float = 1.0,
                 deadline: float | None = None) -> bytes:
            if self._pending:
                chunk = b"".join(self._pending)
                self._pending.clear()
                return chunk
            return b""

    def handler(request: bytes):
        if request in ID:
            return ID[request]
        if request == b"G10\rG20\r":
            return b"\r\r"        # two acks: one consumed, one left
        if request.startswith(b"U"):
            return b"\x07"        # BEL terminator ack (fw 2.2.8.67)
        return b"\r"

    t = _ChunkTransport(handler=handler)
    s = DeviceSession(t)
    s.connect(timeout=0.5)
    s.fire_commands([b"G10\r", b"G20\r"])
    s.set_terminator(1, True)
    s.set_speed(1, 10)            # regression guard: the ack survives
    assert s.speed_bps(1) == 500_000
    s.close()


# ------------------------------------------------------ junk / tails

def test_truncated_rx_tail_does_not_tear_open_channel():
    # CR HIGH-1 (probe 1): a partial RX tail at a flush boundary (the
    # bus went quiet mid-line) used to raise ValueError out of the
    # _fire drain -- O was already on the wire, so the host thought
    # CLOSED while the device sat OPEN+latched. The drain must drop
    # the junk tail, count it, and finish the command.
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        if request.startswith(b"O"):
            return b"t21234DEADBEEF6"   # truncated echo: no CR, 1 ts digit
        return b"\r"

    s = connected_session(handler=handler)
    s.open_channel(1)                   # junk tail must not tear it
    assert s.channel_state(1) == ChannelState.OPEN
    assert s.stats.counters(2).errors == 1   # junk counted, not fatal
    s.close()


def test_junk_rx_line_is_dropped_and_good_frame_survives():
    # PR-1: one bad line (ZZ data) used to tear the whole send(); the
    # good echo in the same chunk must still reach receive().
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        if request.startswith(b"t"):
            return (b"t11234ZZ000042\r"       # junk: data not hex
                    b"t21234DEADBEEF0042\r")  # good echo, ts=0x42
        return b"\r"

    s = connected_session(handler=handler)
    s.set_speed(1, 10)
    s.set_speed(2, 10)
    s.open_channel(1)
    s.open_channel(2)
    s.send(CanFrame(channel=1, frame_id=0x123,
                    data=bytes.fromhex("DEADBEEF")),
           timeout=0.3)                 # junk line must not tear it
    frame = s.receive(timeout=0.3)
    assert frame is not None
    assert frame.channel == 2
    assert frame.frame_id == 0x123
    assert frame.data == bytes.fromhex("DEADBEEF")
    assert frame.timestamp_ms == 0x42
    assert s.stats.counters(1).errors == 1   # junk counted
    s.close()


def test_junk_line_before_ack_does_not_tear_set_speed():
    # _request path: junk (bad channel char) ahead of the CR ack must
    # be skipped, not fatal.
    def handler(request: bytes):
        if request in ID:
            return ID[request]
        if request.startswith(b"S"):
            return b"t3123400000042\r" + b"\r"   # junk channel, then ack
        return b"\r"

    s = connected_session(handler=handler)
    s.set_speed(1, 10)                  # junk before ack must not tear it
    assert s.speed_bps(1) == 500_000
    s.close()


# ---------------------------------------------------- timestamp wrap

def test_timestamp_wrap_is_reconstructed_monotonic():
    # probe 2026-12-17 (ts_wrap_probe): the device timestamp is a ms
    # counter wrapping at 60000 (0xDEE8 -> 0x0810 across the boundary).
    # A capture over 60 s would see ts go backwards -- span/fps collapse
    # and trace time_ms undercounts -- so the session reconstructs a
    # monotonic counter instead.
    extra = {b"C1\r": (b"t11234DEADBEEFDEE8\r"
                       b"t11234DEADBEEF0810\r"
                       b"\r")}
    s = connected_session(extra=extra)
    s.open_channel(1)
    s.close_channel(1)             # both frames queued, ack consumed
    first = s.receive(timeout=0.3)
    second = s.receive(timeout=0.3)
    assert first is not None and first.timestamp_ms == 0xDEE8
    assert second is not None
    assert second.timestamp_ms == 0x0810 + 60000      # 62064
    assert second.timestamp_ms > first.timestamp_ms  # monotonic
    s.close()


def test_wrap_reference_is_shared_across_channels():
    # probe 2026-12-17 (ts_phase_probe): ch1/ch2 echoes advance in
    # lockstep -- ONE device-wide counter. The wrap reference must be
    # session-wide: a channel quiet across the wrap still gets shifted.
    extra = {b"C1\r": (b"t11234DEADBEEF0010\r"   # ch1 ts=16
                       b"t21234DEADBEEFEA5F\r"   # ch2 ts=59999
                       b"t11234DEADBEEF0110\r"   # ch1 ts=272 -> wrap
                       b"t21234DEADBEEF0120\r"   # ch2 ts=288 -> 60288
                       b"\r")}
    s = connected_session(extra=extra)
    s.open_channel(1)
    s.open_channel(2)
    s.close_channel(1)
    stamps = []
    for _ in range(4):
        frame = s.receive(timeout=0.3)
        assert frame is not None
        stamps.append((frame.channel, frame.timestamp_ms))
    assert stamps == [(1, 16), (2, 59999), (1, 60272), (2, 60288)]
    s.close()


def test_reconnect_resets_wrap_reference():
    # connect() restarts the reconstruction: a fresh epoch must not
    # inherit the previous session's wrap count (0xDEE8 would come
    # back as 117064 otherwise).
    extra = {b"C1\r": (b"t11234DEADBEEFDEE8\r"
                       b"t11234DEADBEEF0810\r"
                       b"\r")}
    s = connected_session(extra=extra)
    s.open_channel(1)
    s.close_channel(1)
    assert s.receive(timeout=0.3) is not None   # 57064, sets reference
    assert s.receive(timeout=0.3) is not None   # 62064 (wrapped)
    s.close()
    s.connect(timeout=0.5)               # same object, new epoch
    s.open_channel(1)
    s.close_channel(1)
    first = s.receive(timeout=0.3)
    second = s.receive(timeout=0.3)
    assert first is not None and first.timestamp_ms == 0xDEE8
    assert second is not None and second.timestamp_ms == 0x0810 + 60000
    s.close()