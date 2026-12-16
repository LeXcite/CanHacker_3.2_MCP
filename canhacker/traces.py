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

from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .models import CanFrame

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


# Read cache (cycle H decision -- IMPLEMENT): golden traces are MBs and
# one agent session hammers the same file through trace_read/
# trace_query/dbc_decode_rows. Key: (mtime_ns, size); write_trace
# invalidates explicitly so same-content rewrites never serve stale
# bytes. Bounded FIFO so a long session cannot grow it unboundedly.
_TRACE_CACHE: dict[str, tuple[int, int, Trace]] = {}
_CACHE_MAX = 32


def _cache_key(path: str | Path) -> str:
    return str(Path(path))


def read_trace(path: str | Path) -> Trace:
    """Read a TEXT v2/v3 trace file (cached by mtime+size)."""
    resolved = Path(path)
    stat = resolved.stat()
    key = _cache_key(resolved)
    hit = _TRACE_CACHE.get(key)
    if (hit is not None and hit[0] == stat.st_mtime_ns
            and hit[1] == stat.st_size):
        return hit[2]
    lines = _split_lines(resolved.read_bytes())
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
    trace = Trace(header=header,
                  rows=tuple(_parse_row(line) for line in row_lines))
    if len(_TRACE_CACHE) >= _CACHE_MAX:
        _TRACE_CACHE.pop(next(iter(_TRACE_CACHE)))   # oldest insert
    _TRACE_CACHE[key] = (stat.st_mtime_ns, stat.st_size, trace)
    return trace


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
    body = body.removesuffix(" @")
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

    flags = int(flags_s, 16)
    dlc = int(dlc_s, 16)
    data = bytes.fromhex("".join(data_s.split()))
    # RTR rows carry no payload: their dlc may exceed len(data).
    if len(data) != dlc and not (flags & _FLAG_RTR):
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


def write_trace(trace: Trace, path: str | Path) -> None:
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
    resolved = Path(path)
    resolved.write_bytes(("\r".join(out) + "\r").encode("latin-1"))
    # explicit invalidation: mtime/size alone could collide on a
    # same-content fast rewrite (cycle H)
    _TRACE_CACHE.pop(_cache_key(resolved), None)


def read_comments(path: str | Path) -> dict[int, str]:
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


# ---------------------------------------------------------------- queries

def filter_rows(
    rows: Iterable[TraceRow],
    *,
    ids: Iterable[int] | None = None,
    channels: Iterable[int] | None = None,
    start_s: float | None = None,
    end_s: float | None = None,
    text: str | None = None,
    limit: int | None = None,
) -> tuple[TraceRow, ...]:
    """Filter trace rows (P4.7); all active criteria must match.

    ``text`` is a case-insensitive substring search over the comment
    and ASCII fields. ``limit`` caps the result after filtering.
    """
    id_set = frozenset(ids) if ids is not None else None
    channel_set = frozenset(channels) if channels is not None else None
    needle = text.lower() if text else None

    result: list[TraceRow] = []
    for row in rows:
        if id_set is not None and row.frame_id not in id_set:
            continue
        if channel_set is not None and row.channel not in channel_set:
            continue
        if start_s is not None and row.timestamp_s < start_s:
            continue
        if end_s is not None and row.timestamp_s > end_s:
            continue
        if needle is not None:
            haystack = (row.comment + " " + row.ascii_field).lower()
            if needle not in haystack:
                continue
        result.append(row)
        if limit is not None and len(result) >= limit:
            break
    return tuple(result)


# ----------------------------------------------------------- frame -> trace

def _frame_timestamp_raw(frame: CanFrame) -> str:
    """``timestamp_ms`` -> the golden ``sec,frac6`` field format."""
    ms = frame.timestamp_ms or 0
    return f"{ms // 1000},{ms % 1000:03d}000"


def _frame_ascii(data: bytes) -> str:
    """Printable-ASCII view padded to 8 characters (golden rule:
    bytes outside 0x20..0x7E become spaces)."""
    return "".join(chr(byte) if 0x20 <= byte <= 0x7E else " "
                   for byte in data).ljust(8)


def _format_start_time(time_ms: int) -> str:
    hours, rest = divmod(time_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def frames_to_trace(
    frames: Iterable[CanFrame],
    *,
    device_lines: Iterable[str] = (),
) -> Trace:
    """Build a TEXT v3 Trace from captured frames (capture -> trace).

    ``header.time_ms`` is the largest frame timestamp; ``start_time``
    is that duration formatted ``hh:mm:ss.mmm`` (the convention seen
    in the golden recordings). Rows keep the CarBUSAnalyzer field
    layout so ``write_trace`` round-trips byte-stably.
    """
    frames = tuple(frames)
    rows = tuple(
        TraceRow(
            timestamp_raw=_frame_timestamp_raw(frame),
            timestamp_s=(frame.timestamp_ms or 0) / 1000.0,
            channel=frame.channel,
            flags=(0x0004
                   | (0x0001 if frame.extended_id else 0)
                   | (0x0008 if frame.rtr else 0)
                   | (0x0020 if frame.brs else 0)),
            frame_id=frame.frame_id,
            dlc=frame.dlc if frame.rtr else len(frame.data),
            data=frame.data,
            crc=0,
            ascii_field=_frame_ascii(frame.data),
            comment="",
        )
        for frame in frames
    )
    time_ms = max((frame.timestamp_ms or 0) for frame in frames) \
        if frames else 0
    header = TraceHeader(
        format="TEXT",
        version=3,
        bit_width=64 if any(frame.fd for frame in frames) else 32,
        extra_field=0,
        row_count=len(rows),
        time_ms=time_ms,
        start_time=_format_start_time(time_ms),
        device_lines=tuple(device_lines),
    )
    return Trace(header=header, rows=rows)