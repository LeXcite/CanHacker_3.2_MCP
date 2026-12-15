"""P5.1 spike: can cantools load and decode the user's real DBC files?

Run:  python spikes/dbc_cantools_spike.py

Targets (read-only user archive ``D:\\Base\\Legion\\Tuning\\Can\\``):
  - vw_mqb_2010.dbc -- in the archive this is a GitHub HTML page; the
    clean DBC (97,159 bytes, byte-identical to mqb.dbc) was extracted
    by ``spikes/extract_dbc_from_html.py`` into the data folder.
  - GolfMK4.dbc (archive root)
  - mqb.dbc (archive root)

API note: cantools 46 exposes ``Database.messages`` (no ``.db``),
``Message.is_multiplexed``, ``Signal.choices`` / ``Signal.scale``.

Checks per file: load time, message/signal counts, zero-frame decode
(factor/offset path), value tables (choices), multiplexed signals,
float factors. Cross-check: do golden trace IDs decode against the
vw_mqb database?
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import cantools

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

ARCHIVE = Path(r"D:\Base\Legion\Tuning\Can")
FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
DATA_DBC = Path(r"D:\Code\CanHackerData\dbc")
# vw_mqb_2010.dbc in the archive is a GitHub HTML page; the clean DBC
# was extracted by spikes/extract_dbc_from_html.py into the data folder.
TARGETS = [
    DATA_DBC / "vw_mqb_2010.dbc",
    ARCHIVE / "GolfMK4.dbc",
    ARCHIVE / "mqb.dbc",
]
ENCODINGS = ("utf-8", "cp1251", "latin-1")


def load_db(path: Path) -> tuple[cantools.database.Database, bool]:
    """Load a DBC; returns (database, strict).

    Strict first, then ``strict=False``: GolfMK4-style DBCs with
    overlapping signals only parse in loose mode.
    """
    last_error: Exception | None = None
    for encoding in ENCODINGS:
        try:
            return cantools.database.load_file(str(path),
                                               encoding=encoding), True
        except Exception as error:
            last_error = error
    for encoding in ENCODINGS:
        try:
            return cantools.database.load_file(str(path), encoding=encoding,
                                               strict=False), False
        except Exception as error:
            last_error = error
    raise RuntimeError(f"cannot load {path.name}: {last_error}")


def spike(path: Path) -> dict:
    print(f"=== {path.name} ({path.stat().st_size:,} bytes) ===")
    started = time.monotonic()
    db, strict = load_db(path)
    load_s = time.monotonic() - started

    n_messages = len(db.messages)
    n_signals = sum(len(m.signals) for m in db.messages)
    print(f"  loaded in {load_s:.2f}s ({'strict' if strict else 'loose'}): "
          f"{n_messages} messages, {n_signals} signals")

    # zero-frame decode on the first message with signals
    decoded_example = None
    for message in db.messages:
        if not message.signals or message.length is None:
            continue
        data = bytes(message.length)
        try:
            decoded_example = db.decode_message(message.frame_id, data)
            print(f"  decode 0x{message.frame_id:X} ({message.name}, "
                  f"{message.length} bytes): "
                  f"{dict(list(decoded_example.items())[:4])}")
            break
        except Exception as error:
            print(f"  decode 0x{message.frame_id:X} failed: {error}")

    # value tables
    choice_example = None
    for message in db.messages:
        for signal in message.signals:
            if getattr(signal, "choices", None):
                choice_example = (message.name, signal.name,
                                  list(signal.choices.items())[:3])
                break
        if choice_example:
            break
    if choice_example:
        msg, sig, choices = choice_example
        print(f"  value tables: {msg}.{sig} -> {choices}")
    else:
        print("  value tables: none found")

    # multiplexing: count messages carrying a multiplexer signal
    # (cantools 46 Message.is_multiplexed is True for every message;
    # Signal.is_multiplexer is the reliable marker)
    n_mux = sum(1 for message in db.messages
                if any(signal.is_multiplexer for signal in message.signals))
    print(f"  multiplexed messages: {n_mux}")

    # float factors
    n_float = sum(
        1 for message in db.messages for signal in message.signals
        if isinstance(signal.scale, float)
        and not signal.scale.is_integer())
    print(f"  non-integer factors: {n_float}")

    return {"messages": n_messages, "signals": n_signals,
            "decoded": decoded_example is not None,
            "choices": choice_example is not None, "mux": n_mux}


def cross_check_with_trace(db: cantools.database.Database) -> None:
    """Do golden trace IDs decode against this database?"""
    trace_path = FIXTURES / "audi_a3_ignition_off_v3.trc"
    if not trace_path.exists():
        print("  cross-check: fixture missing, skipped")
        return
    from canhacker.traces import read_trace
    trace = read_trace(trace_path)
    known = {m.frame_id for m in db.messages}
    ids = {row.frame_id for row in trace.rows}
    hit = ids & known
    print(f"  cross-check: {len(hit)}/{len(ids)} trace IDs present in "
          f"{trace_path.name} decode against this DBC")
    if hit:
        sample_id = min(hit)
        message = db.get_message_by_frame_id(sample_id)
        row = next(r for r in trace.rows if r.frame_id == sample_id)
        if message.length is not None and message.length == len(row.data):
            decoded = db.decode_message(sample_id, row.data)
            print(f"  sample decode 0x{sample_id:X} ({message.name}): "
                  f"{dict(list(decoded.items())[:4])}")
        else:
            print(f"  sample 0x{sample_id:X}: length mismatch "
                  f"(dbc {message.length} vs trace {len(row.data)})")


def main() -> int:
    results = {}
    for path in TARGETS:
        if not path.exists():
            print(f"=== {path.name}: MISSING ===")
            continue
        results[path.name] = spike(path)
        if path.name == "vw_mqb_2010.dbc":
            cross_check_with_trace(load_db(path)[0])
    print("\n=== verdict ===")
    for name, res in results.items():
        print(f"  {name}: messages={res['messages']} "
              f"signals={res['signals']} decode={res['decoded']} "
              f"choices={res['choices']} mux_msgs={res['mux']}")
    print("cantools handles the real DBC files" if results else
          "no DBC loaded -- investigate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())