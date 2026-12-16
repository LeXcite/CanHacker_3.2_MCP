"""Response parser for the CAN-Hacker text protocol.

The device answers a command with one of:
  - a lone CR (success ack per spec; this firmware may also answer
    ``Y`` on state-toggle commands -- probes 8/9);
  - an identity string (``V``/``VS``/``VH`` responses);
  - an RX frame line: the same wire format as TX commands plus a
    4-digit HEX millisecond timestamp (spec section "Приём данных из
    CAN"; every RX field is HEX -- fw 2.2.8.67 streams e.g. 0x69DA).

Parsing is line-based; line splitting belongs to the transport/session
layer. Malformed frame lines raise ``ValueError`` so the caller can
decide whether to resync or fail. DeviceSession's drain loops take the
resync branch: a malformed line is dropped (counted against its
channel), never fatal to the operation in progress.
"""
from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, ConfigDict

from .models import CanFrame, HardwareId


class ResponseKind(str, Enum):
    OK = "ok"                # lone CR -- success ack
    YES = "yes"              # "Y" -- state-toggle ack (semantics TBD)
    VERSION = "version"      # firmware version string
    SERIAL = "serial"        # serial number
    HARDWARE = "hardware"    # H<Y><X> hardware id
    RX_FRAME = "rx_frame"    # received CAN/CAN-FD/RTR frame
    UNKNOWN = "unknown"      # anything else (verbatim text kept)


class ParsedResponse(BaseModel):
    """One parsed device response line."""

    model_config = ConfigDict(frozen=True)

    kind: ResponseKind
    text: str | None = None
    hardware: HardwareId | None = None
    frame: CanFrame | None = None


_HW_RE = re.compile(r"^H(\d)(\d)$")
_SERIAL_RE = re.compile(r"^S?([0-9A-Fa-f]{16})$")
_VERSION_RE = re.compile(r"^V[A-Z]_")
_TS_RE = re.compile(r"^[0-9A-Fa-f]{4}$")

#: FD length characters (spec: 9-12, A-16, B-20, C-24, D-32, E-48, F-64).
_FD_LEN_FROM_CHAR = {"9": 12, "A": 16, "B": 20, "C": 24, "D": 32,
                     "E": 48, "F": 64}


def _dlc_from_char(char: str) -> int:
    if char in _FD_LEN_FROM_CHAR:
        return _FD_LEN_FROM_CHAR[char]
    value = int(char, 16)  # raises ValueError on garbage
    if value > 8:
        raise ValueError(f"dlc char {char!r} out of classic range")
    return value


def _parse_rx_frame(text: str) -> ParsedResponse:
    """Parse one RX frame line (no CRLF).

    Layouts (spec "Приём данных из CAN"):
      t/T/d/D/b/B: head + channel + id(3|8 hex) + l(1) + data(2*l hex)
                   + timestamp(4 HEX digits, ms)
      r/R:         head + channel + id(3|8 hex) + l(1) + timestamp(4 HEX)
    """
    head = text[0]
    extended = head in "TRDB"
    rtr = head in "rR"
    fd = head in "dDbB"
    brs = head in "bB"

    body = text[1:]
    if not body or body[0] not in "12":
        raise ValueError(f"rx frame: bad channel in {text!r}")
    channel = int(body[0])

    id_width = 8 if extended else 3
    if len(body) < 1 + id_width + 1:
        raise ValueError(f"rx frame: truncated header in {text!r}")
    frame_id = int(body[1:1 + id_width], 16)
    pos = 1 + id_width

    dlc = _dlc_from_char(body[pos])
    pos += 1

    if rtr:
        data = b""
    else:
        end = pos + 2 * dlc
        if end > len(body):
            raise ValueError(f"rx frame: truncated data in {text!r}")
        data = bytes.fromhex(body[pos:end])
        pos = end

    ts = body[pos:pos + 4]
    if not _TS_RE.match(ts):
        raise ValueError(f"rx frame: bad timestamp in {text!r}")

    frame = CanFrame(
        channel=channel,
        frame_id=frame_id,
        data=data,
        extended_id=extended,
        rtr=rtr,
        fd=fd,
        brs=brs,
        dlc=dlc if rtr else None,
        timestamp_ms=int(ts, 16),
    )
    return ParsedResponse(kind=ResponseKind.RX_FRAME, frame=frame)


def parse_response(line: bytes | str) -> ParsedResponse:
    """Parse one response line (CRLF optional, surrounding space trimmed)."""
    text = line.decode("ascii", errors="replace") \
        if isinstance(line, bytes) else line
    text = text.strip()

    if not text:
        return ParsedResponse(kind=ResponseKind.OK)
    if text == "Y":
        return ParsedResponse(kind=ResponseKind.YES)

    if _HW_RE.match(text):
        return ParsedResponse(kind=ResponseKind.HARDWARE,
                              hardware=HardwareId.parse(text))
    serial_match = _SERIAL_RE.match(text)
    if serial_match:
        # Live device prefixes the serial with "S"; the spec example does
        # not. The model stores the bare 16 hex digits either way.
        return ParsedResponse(kind=ResponseKind.SERIAL,
                              text=serial_match.group(1))
    if _VERSION_RE.match(text):
        return ParsedResponse(kind=ResponseKind.VERSION, text=text)

    if text[0] in "tTrRdDbB":
        return _parse_rx_frame(text)

    return ParsedResponse(kind=ResponseKind.UNKNOWN, text=text)