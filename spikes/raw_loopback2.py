"""Raw dump round 2: forwarding, B-toggle, binary SYNC (P3.7 debug).

Round 1 (raw_loopback.py) showed total RX silence on the loopback.
Round 2 tests the remaining protocol hypotheses:

  A. inter-channel forwarding (G11/G21) -- the spec's "проброс"
     feature, never tried on the live device;
  B. the ``B`` command (probes 8-9: answers Y for ANY argument --
     semantics TBD; prime candidate for a binary-mode toggle);
  C. binary SYNC (``A5 00 A5 00`` -> expect ``5A 00 5A 00``) after
     B -- the carbus-lib v22 handshake, "test B-then-SYNC pending"
     in AGENTS.md;
  D. text TX again after B -- maybe B unlocks text RX streaming.

Run:  python spikes/raw_loopback2.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from canhacker.transport import SerialTransport  # noqa: E402


def show(label: str, data: bytes) -> None:
    """Print one labelled raw dump line (repr keeps CR/LF visible)."""
    print(f"{label:<28} {data!r}", flush=True)


def main() -> None:
    transport = SerialTransport("COM8", timeout=0.15)
    transport.open()

    def send(command: str, read_wait: float = 0.25) -> bytes:
        transport.write((command + "\r\n").encode("ascii"))
        time.sleep(0.03)
        return transport.read(read_wait)

    def send_raw(payload: bytes, read_wait: float = 0.25) -> bytes:
        transport.write(payload)
        time.sleep(0.03)
        return transport.read(read_wait)

    show("V (baseline)", send("V", 0.4))

    # -------------------------------------------------- phase A: G
    for command in ("C1", "C2", "S1A", "S2A", "U11", "U21",
                    "O10", "O20",
                    "G11", "G21"):        # forward ch1<->ch2, pass all
        show(command, send(command))
    time.sleep(0.2)
    show("pre-drain (A)", transport.read(0.4))

    for _ in range(2):
        transport.write(b"t11234DEADBEEF\r\n")
        time.sleep(0.15)
    time.sleep(0.3)
    show("TX CH1 x2 (with G)", transport.read(2.0))

    # -------------------------------------------------- phase B: B
    show("B (toggle?)", send("B", 0.4))
    show("V after B", send("V", 0.4))
    show("C1 after B", send("C1", 0.3))

    # -------------------------------------------------- phase C: SYNC
    show("SYNC A500A500", send_raw(b"\xA5\x00\xA5\x00", 0.5))
    show("SYNC again", send_raw(b"\xA5\x00\xA5\x00", 0.5))

    # -------------------------------------------------- phase D: TX
    # re-open channels in case B/close changed state
    for command in ("S1A", "S2A", "O10", "O20"):
        show(command, send(command))
    time.sleep(0.2)
    transport.write(b"t11234DEADBEEF\r\n")
    time.sleep(0.3)
    show("TX CH1 after B", transport.read(2.0))

    # binary mode TX attempt: a plausible framed record, if SYNC lived
    # (cmd=?, seq=1, a1=?, len=4, payload=DEADBEEF) -- guess shape
    show("raw 03 01 00 04 DEADBEEF",
         send_raw(b"\x03\x01\x00\x04\xDE\xAD\xBE\xEF", 0.5))

    transport.close()
    print("done", flush=True)


if __name__ == "__main__":
    main()
