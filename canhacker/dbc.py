"""DBC registry + decode service over cantools (P5.2/P5.3).

Wraps cantools 46 with the quirks discovered by the P5.1 spike
(``spikes/dbc_cantools_spike.py``):

- ``Database.messages`` (there is no ``.db`` in cantools 46).
- ``Message.is_multiplexed`` is a METHOD -- call it; ``Message.
  is_multiplexed`` bare is always truthy.
- Overlapping-signal DBCs (GolfMK4 ``Slave_1``) only parse with
  ``strict=False``; :func:`load_dbc` tries strict first, then loose.
- Encoding requires every signal of a message (no defaults), so
  :meth:`DbcDatabase.encode` callers must pass a full value dict.

Index semantics: ``message_by_id`` returns the FIRST message for a
frame id (duplicate ids are rare; the trace cross-check in the spike
treats ids as a set anyway).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import cantools
from cantools.database.namedsignalvalue import NamedSignalValue
from pydantic import BaseModel, ConfigDict

from .traces import TraceRow

#: cantools load order: real-world DBCs arrive in these encodings.
_ENCODINGS = ("utf-8", "cp1251", "latin-1")


class DbcError(Exception):
    """DBC load/index/decode failure."""


class SignalInfo(BaseModel):
    """Frozen index entry for one signal."""

    model_config = ConfigDict(frozen=True)

    name: str
    start: int
    length: int
    byte_order: str
    is_multiplexer: bool
    is_float: bool
    scale: float
    offset: float
    minimum: float | None
    maximum: float | None
    unit: str | None
    choices: dict[int, str]


class MessageInfo(BaseModel):
    """Frozen index entry for one message.

    ``dlc`` maps cantools' ``Message.length`` (None when the DBC does
    not declare a length).
    """

    model_config = ConfigDict(frozen=True)

    frame_id: int
    name: str
    dlc: int | None
    is_extended_frame: bool
    is_fd: bool
    is_multiplexed: bool
    cycle_time: float | None
    senders: tuple[str, ...]
    signals: tuple[SignalInfo, ...]


class DbcDatabase:
    """One loaded DBC: index + decode/encode over cantools."""

    def __init__(self, path: Path, database: Any, strict: bool) -> None:
        self._path = Path(path)
        self._db = database
        self._strict = strict
        self._messages = tuple(
            _message_info(message) for message in database.messages)
        self._by_id: dict[int, MessageInfo] = {}
        for message in self._messages:
            self._by_id.setdefault(message.frame_id, message)
        self._by_name: dict[str, MessageInfo] = {
            message.name: message for message in self._messages}

    @property
    def path(self) -> Path:
        return self._path

    @property
    def strict(self) -> bool:
        """True when the DBC parsed without loose-mode fallback."""
        return self._strict

    @property
    def messages(self) -> tuple[MessageInfo, ...]:
        return self._messages

    def message_by_id(self, frame_id: int) -> MessageInfo | None:
        return self._by_id.get(frame_id)

    def message_by_name(self, name: str) -> MessageInfo | None:
        return self._by_name.get(name)

    # ------------------------------------------------------------ decode

    def decode(self, frame_id: int, data: bytes) -> dict[str, Any]:
        """Decode one frame; value tables resolved to their labels.

        Choice labels arrive as cantools ``NamedSignalValue`` objects;
        they are normalized to plain strings so the result stays
        JSON-serializable for the MCP layer. Raises :class:`DbcError`
        for unknown ids and decode failures.
        """
        try:
            decoded = self._db.decode_message(frame_id, data)
        except Exception as error:
            raise DbcError(
                f"cannot decode 0x{frame_id:X} ({len(data)} bytes): "
                f"{error}") from error
        return {key: _plain(value) for key, value in decoded.items()}

    def encode(self, name: str, values: dict[str, Any]) -> bytes:
        """Encode one message; every signal must be present in values."""
        try:
            return bytes(self._db.encode_message(name, values))
        except Exception as error:
            raise DbcError(f"cannot encode {name}: {error}") from error

    def decode_row(self, row: TraceRow) -> dict[str, Any] | None:
        """Decode a trace row against this DBC; None when not decodable.

        None (structural skip) for: RTR rows, ids absent from the DBC,
        and DLC mismatches. Real decode failures raise :class:`DbcError`.
        """
        if row.is_rtr:
            return None
        message = self.message_by_id(row.frame_id)
        if message is None:
            return None
        if message.dlc is not None and message.dlc != len(row.data):
            return None
        return self.decode(row.frame_id, row.data)


class DbcRegistry:
    """Load/unload/list DBC databases by path (idempotent loads)."""

    def __init__(self) -> None:
        self._databases: dict[Path, DbcDatabase] = {}

    def load(self, path: str | Path) -> DbcDatabase:
        key = Path(path).resolve()
        existing = self._databases.get(key)
        if existing is not None:
            return existing
        database = load_dbc(key)
        self._databases[key] = database
        return database

    def unload(self, path: str | Path) -> None:
        self._databases.pop(Path(path).resolve(), None)

    def get(self, path: str | Path) -> DbcDatabase | None:
        return self._databases.get(Path(path).resolve())

    def list(self) -> tuple[DbcDatabase, ...]:
        return tuple(self._databases.values())


def load_dbc(path: str | Path) -> DbcDatabase:
    """Load a DBC file; strict first, then loose (strict=False).

    Raises :class:`DbcError` when the file is missing or parses in
    neither mode.
    """
    source = Path(path)
    if not source.exists():
        raise DbcError(f"DBC file not found: {source}")
    last_error: Exception | None = None
    for strict in (True, False):
        for encoding in _ENCODINGS:
            try:
                database = cantools.database.load_file(
                    str(source), encoding=encoding, strict=strict)
                return DbcDatabase(source, database, strict)
            except Exception as error:  # noqa: BLE001 -- cantools raises
                last_error = error     # assorted parse errors per pair
    raise DbcError(f"cannot parse {source.name}: {last_error}")


def _message_info(message: Any) -> MessageInfo:
    return MessageInfo(
        frame_id=message.frame_id,
        name=message.name,
        dlc=message.length,
        is_extended_frame=bool(message.is_extended_frame),
        is_fd=bool(message.is_fd),
        is_multiplexed=bool(message.is_multiplexed()),  # method in v46
        cycle_time=message.cycle_time,
        senders=tuple(message.senders),
        signals=tuple(_signal_info(signal) for signal in message.signals),
    )


def _signal_info(signal: Any) -> SignalInfo:
    return SignalInfo(
        name=signal.name,
        start=signal.start,
        length=signal.length,
        byte_order=str(signal.byte_order),
        is_multiplexer=bool(signal.is_multiplexer),
        is_float=bool(getattr(signal, "is_float", False)),
        scale=float(signal.scale),
        offset=float(signal.offset),
        minimum=(None if signal.minimum is None else float(signal.minimum)),
        maximum=(None if signal.maximum is None else float(signal.maximum)),
        unit=signal.unit,
        choices={int(key): str(value)
                 for key, value in (signal.choices or {}).items()},
    )


def _plain(value: Any) -> Any:
    """NamedSignalValue -> its name string; anything else passes through."""
    if isinstance(value, NamedSignalValue):
        return str(value)
    return value
