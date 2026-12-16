"""Text protocol command builders (CAN-Hacker protocol, spec 2021-12).

Every builder returns the exact wire bytes, CRLF-terminated. The device
answers a successful command with a lone CR (or ``Y`` on this firmware's
state-toggle commands); response parsing lives in :mod:`canhacker.parser`.

Spec source (verbatim RU): ``docs/reference/text-protocol-ru.txt``.
"""
from __future__ import annotations

from .models import CanFrame

#: FD payload length -> wire DLC character (spec: 9-12, A-16, B-20, C-24,
#: D-32, E-48, F-64). Classic lengths 0..8 encode as their own hex digit.
_FD_LEN_CHARS = {12: "9", 16: "A", 20: "B", 24: "C", 32: "D", 48: "E",
                 64: "F"}


def dlc_to_char(length: int) -> str:
    """Encode a payload length as the single wire DLC character."""
    if 0 <= length <= 8:
        return f"{length:X}"
    if length in _FD_LEN_CHARS:
        return _FD_LEN_CHARS[length]
    raise ValueError(f"dlc {length} is not a legal CAN/CAN-FD length")


def _crlf(text: str) -> bytes:
    return (text + "\r").encode("ascii")


def _check_channel(channel: int) -> int:
    if channel not in (1, 2):
        raise ValueError(f"channel must be 1 or 2, got {channel}")
    return channel


def _check_range(name: str, value: int, low: int, high: int) -> int:
    if not low <= value <= high:
        raise ValueError(f"{name} must be {low}..{high}, got {value}")
    return value


def _check_filter_index(index: int) -> int:
    # "ii" is two hex digits on the wire.
    return _check_range("filter index", index, 0x00, 0xFF)


def _check_filter_value(value: int) -> int:
    # "12345678" is eight hex digits on the wire.
    return _check_range("filter value", value, 0, 0xFFFF_FFFF)


def _check_filter_type(frame_type: int) -> int:
    value = int(frame_type)
    if value not in (0, 1):
        raise ValueError(f"filter type must be 0 or 1, got {frame_type}")
    return value


# ----------------------------------------------------------- identity

def cmd_version() -> bytes:
    """``V`` -- firmware version string."""
    return _crlf("V")


def cmd_serial() -> bytes:
    """``VS`` -- serial number (``N`` is the documented alternative)."""
    return _crlf("VS")


def cmd_hardware_id() -> bytes:
    """``VH`` -- hardware id ``H<Y><X>`` (extensions flag + family)."""
    return _crlf("VH")


def cmd_label() -> bytes:
    """``L`` -- registration label (device-side; probe-discovered, NOT
    in the 2021-12 spec: probes 8-18 answer ``pipvisicom_work``)."""
    return _crlf("L")


def cmd_pass() -> bytes:
    """``P`` -- registration pass/key (device-side; probe-discovered)."""
    return _crlf("P")


# ------------------------------------------------------------- speeds

def cmd_set_speed(channel: int, index: int) -> bytes:
    """``S<channel><index>`` -- classic CAN speed by index (0..D)."""
    _check_channel(channel)
    _check_range("speed index", index, 0, 13)
    return _crlf(f"S{channel}{index:X}")


def cmd_set_speed_custom(channel: int, prescaler: int, tq1: int,
                         tq2: int) -> bytes:
    """``SF<channel><ppp><qq><tt>`` -- custom classic speed.

    ppp = prescaler (3 hex digits), qq = TQ1, tt = TQ2 (2 hex digits).
    Device-side computation depends on the 120 MHz / 36 MHz timer clock.
    """
    _check_channel(channel)
    _check_range("prescaler", prescaler, 0, 0xFFF)
    _check_range("tq1", tq1, 0, 0xFF)
    _check_range("tq2", tq2, 0, 0xFF)
    return _crlf(f"SF{channel}{prescaler:03X}{tq1:02X}{tq2:02X}")


def cmd_set_fd_speed(channel: int, index: int) -> bytes:
    """``!S<channel><index>`` -- CAN-FD speed by index (0..5)."""
    _check_channel(channel)
    _check_range("fd speed index", index, 0, 5)
    return _crlf(f"!S{channel}{index:X}")


def cmd_set_fd_speed_custom(channel: int, prescaler: int, tq1: int,
                            tq2: int) -> bytes:
    """``!SF<channel><ppp><qq><tt>`` -- custom CAN-FD speed (120 MHz)."""
    _check_channel(channel)
    _check_range("prescaler", prescaler, 0, 0xFFF)
    _check_range("tq1", tq1, 0, 0xFF)
    _check_range("tq2", tq2, 0, 0xFF)
    return _crlf(f"!SF{channel}{prescaler:03X}{tq1:02X}{tq2:02X}")


def cmd_terminator(channel: int, on: bool) -> bytes:
    """``U<channel><m>`` -- termination resistor on/off (m: 0/1)."""
    _check_channel(channel)
    return _crlf(f"U{channel}{1 if on else 0}")


# ------------------------------------------------------------ channels

def cmd_open(channel: int, *, listen: bool = False) -> bytes:
    """``O<channel><l>`` -- open channel (l: 0 normal, 1 listen-only).

    Spec latch rule: after this command any configuration command is
    ignored until the channel is closed.
    """
    _check_channel(channel)
    return _crlf(f"O{channel}{1 if listen else 0}")


def cmd_open_fd(channel: int, *, listen: bool = False,
                brs: bool = False) -> bytes:
    """``!O<channel><l><b>`` -- open CAN-FD channel (b: BRS on/off)."""
    _check_channel(channel)
    return _crlf(f"!O{channel}{1 if listen else 0}{1 if brs else 0}")


def cmd_listen(channel: int) -> bytes:
    """``L<channel>`` -- open channel in listen (silent) mode."""
    _check_channel(channel)
    return _crlf(f"L{channel}")


def cmd_listen_fd(channel: int, *, brs: bool = False) -> bytes:
    """``!L<channel><b>`` -- open CAN-FD channel in listen mode."""
    _check_channel(channel)
    return _crlf(f"!L{channel}{1 if brs else 0}")


def cmd_close(channel: int) -> bytes:
    """``C<channel>`` -- close channel."""
    _check_channel(channel)
    return _crlf(f"C{channel}")


# ------------------------------------------------------------- filters

def cmd_filter_id(index: int, frame_type: int, value: int) -> bytes:
    """``F<ii><t><value>`` -- set hardware filter identifier."""
    _check_filter_index(index)
    _check_filter_type(frame_type)
    _check_filter_value(value)
    return _crlf(f"F{index:02X}{int(frame_type)}{value:08X}")


def cmd_filter_mask(index: int, frame_type: int, value: int) -> bytes:
    """``f<ii><t><value>`` -- set hardware filter mask (lowercase f)."""
    _check_filter_index(index)
    _check_filter_type(frame_type)
    _check_filter_value(value)
    return _crlf(f"f{index:02X}{int(frame_type)}{value:08X}")


def cmd_filter_off(index: int) -> bytes:
    """``FR<ii>`` -- disable hardware filter."""
    _check_filter_index(index)
    return _crlf(f"FR{index:02X}")


# ------------------------------------------------------------ gateway

def cmd_gateway(channel: int, on: bool, *, rule: int | None = None) -> bytes:
    """``G<channel><s>`` or ``G<channel><s><r>`` -- message forwarding.

    s: 0 off / 1 on. r (optional): 0 pass only allowed, 1 pass all except
    forbidden; omitted = pass everything.
    """
    _check_channel(channel)
    if rule is not None:
        _check_range("gateway rule", rule, 0, 1)
    text = f"G{channel}{1 if on else 0}"
    if rule is not None:
        text += str(rule)
    return _crlf(text)


def cmd_gw_filter_id(channel: int, index: int, value: int) -> bytes:
    """``gF<channel><ii><value>`` -- forwarding filter identifier."""
    _check_channel(channel)
    _check_filter_index(index)
    _check_filter_value(value)
    return _crlf(f"gF{channel}{index:02X}{value:08X}")


def cmd_gw_filter_mask(channel: int, index: int, value: int) -> bytes:
    """``gf<channel><ii><value>`` -- forwarding filter mask."""
    _check_channel(channel)
    _check_filter_index(index)
    _check_filter_value(value)
    return _crlf(f"gf{channel}{index:02X}{value:08X}")


def cmd_gw_filter_enable(channel: int, index: int, frame_type: int) -> bytes:
    """``gS<channel><ii><t>`` -- enable forwarding filter."""
    _check_channel(channel)
    _check_filter_index(index)
    _check_filter_type(frame_type)
    return _crlf(f"gS{channel}{index:02X}{int(frame_type)}")


def cmd_gw_filter_disable(channel: int, index: int) -> bytes:
    """``gR<channel><ii>`` -- disable forwarding filter."""
    _check_channel(channel)
    _check_filter_index(index)
    return _crlf(f"gR{channel}{index:02X}")


# --------------------------------------------------------------- send

def cmd_send(frame: CanFrame) -> bytes:
    """Transmit one frame.

    Wire heads: ``t``/``T`` classic 11/29-bit, ``tR``/``TR`` RTR,
    ``d``/``D`` CAN-FD, ``b``/``B`` CAN-FD with BRS. Ids are 3 (11-bit)
    or 8 (29-bit) hex digits; length is one hex/DLC char; data bytes are
    concatenated hex (upper case).
    """
    channel = frame.channel
    if frame.rtr:
        head = "TR" if frame.extended_id else "tR"
        id_text = (f"{frame.frame_id:08X}" if frame.extended_id
                   else f"{frame.frame_id:03X}")
        if frame.dlc is None:
            # the CanFrame validator guarantees dlc on RTR frames;
            # this guard fires for frames built via model_construct
            # and survives `python -O` where an assert would not
            raise ValueError("rtr frame requires dlc")
        return _crlf(f"{head}{channel}{id_text}{frame.dlc:X}")
    if frame.fd:
        if frame.brs:
            head = "B" if frame.extended_id else "b"
        else:
            head = "D" if frame.extended_id else "d"
        id_text = (f"{frame.frame_id:08X}" if frame.extended_id
                   else f"{frame.frame_id:03X}")
        data_hex = frame.data.hex().upper()
        return _crlf(f"{head}{channel}{id_text}"
                     f"{dlc_to_char(len(frame.data))}{data_hex}")
    head = "T" if frame.extended_id else "t"
    id_text = (f"{frame.frame_id:08X}" if frame.extended_id
               else f"{frame.frame_id:03X}")
    data_hex = frame.data.hex().upper()
    return _crlf(f"{head}{channel}{id_text}"
                 f"{dlc_to_char(len(frame.data))}{data_hex}")