"""TEXT v2/v3 trace reader/writer + `.cmt` comment maps.

Format source: the user's golden recordings in ``D:\\Base\\Legion\\Tuning\\
Can\\Can Streams\\`` (read-only archive; two files copied into
``tests/fixtures/``) and AGENTS.md.

Header (tokenised by " @ "):
  v2: ``@ TEXT @ 2 @ <32|64> @ 1 @ <RowCount> @ <TimeMs> @ <hh:mm:ss.zzz> @``
  v3: ``@ TEXT @ 3 @ <32|64> @ 0 @ <RowCount> @ <TimeMs> @ <hh:mm:ss.zzz> @``
(v3 carries the extra ``0`` field after the bit width.)

Device line (optional, ``#``-prefixed) follows the header.

Data rows are TAB-separated: ``TimeStamp Channel Flags MsgID DLC Data
CRC ASCII Comment`` where TimeStamp is ``sec,frac`` (comma decimal),
Flags is a hex bitfield (0001=29-bit, 0002=Error, 0004=CAN, 0008=RTR,
0020=BRS), MsgID/DLC/Data/CRC are hex (Data space-separated, padded to
8-byte width), ASCII is the printable view padded to 8, Comment is
usually empty (trailing TAB kept for byte-stable round-trips).
"""
from __future__ import annotations

from pathlib import Path
from typing import Union

from pydantic import BaseModel, ConfigDict

# Flag bits (AGENTS.md, trace format page).
_FLAG_29BIT = 0x0001
_FLAG_ERROR = 0x0002
_FLAG_CAN = 0x0004
_FLAG_RTR = 0x0008
_FLAG_BRS = 0x0020

#: Width (in characters) the Data field is space-padded to: 8 bytes.
_DATA_FIELD_WIDTH = 23  # "00 00 00 00 00 00 00 00"


class TraceHeader(BaseModel):
    model_config = ConfigDict(frozen=True)

    format: str
    version: int
    bit_width: int
    extra_field: int
    row_count: int
    time_ms: int
    start_time: str
    device_lines: tuple[str, ...] = ()


class TraceRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    timestamp_raw: str
    timestamp_s: float
    channel: int
    flags: int
    frame_id: int
    dlc: int
    data: bytes
    crc: int
    ascii_field: str
    comment: str

    @property
    def is_extended(self) -> bool:
        return bool(self.flags & _FLAG_29BIT)

    @property
    def is_error(self) -> bool:
        return bool(self.flags & _FLAG_ERROR)

    @property
    def is_can(self) -> bool:
        return bool(self.flags & _FLAG_CAN)

    @property
    def is_rtr(self) -> bool:
        return bool(self.flags & _FLAG_RTR)

    @property
    def is_brs(self) -> bool:
        return bool(self.flags & _FLAG_BRS)


class Trace(BaseModel):
    model_config = ConfigDict(frozen=True)

    header: TraceHeader
    rows: tuple[TraceRow, ...]


def _parse_timestamp(raw: str) -> float:
    """``sec,frac`` (comma decimal separator) -> float seconds."""
    if "," in raw:
        sec, frac = raw.split(",", 1)
        fraction = int(frac) / (10 ** len(frac)) if frac else 0.0
        return int(sec) + fraction
    return float(raw)


def _split_lines(data: bytes) -> list[str]:
    """Normalise CR/CRLF/LF line endings and drop blank lines.

    latin-1 decoding keeps the bytes round-trip stable.
    """
    normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return [line.decode("latin-1")
            for line in normalized.split(b"\n") if line.strip()]


def _parse_header(line: str) -> tuple[TraceHeader, int]:
    """Parse the header line; returns (header-without-device-lines,
    index of the first line after the header)."""
    if not line.startswith("@ TEXT @"):
        raise ValueError(f"trace: bad header line {line!r}")
    body = line[len("@ "):]
    if body.endswith(" @"):
        body = body[:-2]
    tokens = body.split(" @ ")
    if len(tokens) != 7:
        raise ValueError(f"trace: header has {len(tokens)} tokens, want 7")
    fmt, version, bit_width, extra, row_count, time_ms, start_time = tokens
    return TraceHeader(
        format=fmt,
        version=int(version),
        bit_width=int(bit_width),
        extra_field=int(extra),
        row_count=int(row_count),
        time_ms=int(time_ms),
        start_time=start_time,
    ), 1


def _parse_row(line: str) -> TraceRow:
    fields = line.split("\t")
    if len(fields) < 8:
        raise ValueError(
            f"trace row: {len(fields)} TAB fields, want at least 8: "
            f"{line!r}")
    ts_raw, channel_s, flags_s, id_s, dlc_s, data_s, crc_s = fields[0:7]
    ascii_field = fields[7]
    comment = fields[8] if len(fields) > 8 else ""

    dlc = int(dlc_s, 16)
    data = bytes.fromhex("".join(data_s.split()))
    if len(data) != dlc:
        raise ValueError(
            f"trace row: dlc {dlc} but {len(data)} data bytes: {line!r}")

    return TraceRow(
        timestamp_raw=ts_raw,
        timestamp_s=_parse_timestamp(ts_raw),
        channel=int(channel_s),
        flags=int(flags_s, 16),
        frame_id=int(id_s, 16),
        dlc=dlc,
        data=data,
        crc=int(crc_s, 16),
        ascii_field=ascii_field,
        comment=comment,
    )


def read_trace(path: Union[str, Path]) -> Trace:
    """Read a TEXT v2/v3 trace file."""
    lines = _split_lines(Path(path).read_bytes())
    if not lines:
        raise ValueError("trace: empty file")
    header, index = _parse_header(lines[0])

    device_lines: list[str] = []
    row_lines: list[str] = []
    for line in lines[index:]:
        if line.startswith("#"):
            device_lines.append(line)
        else:
            row_lines.append(line)

    header = header.model_copy(update={"device_lines": tuple(device_lines)})
    return Trace(header=header,
                 rows=tuple(_parse_row(line) for line in row_lines))


def _format_row(row: TraceRow) -> str:
    data_hex = " ".join(f"{byte:02X}" for byte in row.data)
    pad_width = 8 if row.is_extended else 3
    id_field = f"{row.frame_id:0{pad_width}X}"
    fields = [
        row.timestamp_raw,
        str(row.channel),
        f"{row.flags:04X}",
        id_field,
        f"{row.dlc:X}",
        data_hex.ljust(_DATA_FIELD_WIDTH),
        f"{row.crc:08X}",
        row.ascii_field,
        row.comment,
    ]
    return "\t".join(fields)


def write_trace(trace: Trace, path: Union[str, Path]) -> None:
    """Write a TEXT v3 trace (byte-stable round-trip of golden files).

    The Data field is space-padded to 8-byte width and the Comment field
    keeps its trailing TAB, reproducing the CarBUSAnalyzer layout.
    """
    header = trace.header
    out: list[str] = [
        (f"@ {header.format} @ {header.version} @ {header.bit_width} @ "
         f"{header.extra_field} @ {len(trace.rows)} @ {header.time_ms} @ "
         f"{header.start_time} @")
    ]
    out.extend(header.device_lines)
    out.extend(_format_row(row) for row in trace.rows)
    Path(path).write_bytes(("\r".join(out) + "\r").encode("latin-1"))


def read_comments(path: Union[str, Path]) -> dict[int, str]:
    """Read a `.cmt` sidecar: ``HEXID=label`` per line (UTF-8)."""
    text = Path(path).read_text(encoding="utf-8")
    comments: dict[int, str] = {}
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line or "=" not in line:
            continue
        hex_id, label = line.split("=", 1)
        comments[int(hex_id, 16)] = label
    return comments