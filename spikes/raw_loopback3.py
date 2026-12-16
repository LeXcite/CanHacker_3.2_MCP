"""Raw dump round 3: loopback mode, Lawicel commands, periodic TX.

Round 2 killed forwarding (G), the B-toggle, and binary SYNC. Round 3
tests the remaining leads from the fw-changelog and CBA RTTI:

  A. ``O<c>2`` -- undocumented mode value; CBA has cfCANModeLoopback,
     and a loopback mode would self-receive TX without any cable
     (isolates TX from the physical loop);
  B. Lawicel-style lowercase commands (fw 0.2.0: "modified Lawicel
     support"): ``s``/``e`` session start/end (fw 0.1.14, letters not
     in the spec), ``z`` timestamp toggle, ``v`` version;
  C. ``f`` periodic transmit (Lawicel) as an alternative TX path.

Run:  python spikes/raw_loopback3.py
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

    def tx(ch_data: bytes, count: int = 2, gap: float = 0.15) -> None:
        for _ in range(count):
            transport.write(ch_data + b"\r\n")
            time.sleep(gap)

    show("V (baseline)", send("V", 0.4))

    # -------------------------------------------------- phase A: mode 2
    for command in ("C1", "C2", "S1A", "S2A", "U11", "U21",
                    "O12", "O22"):
        show(command, send(command))
    time.sleep(0.2)
    show("pre-drain (A)", transport.read(0.4))
    tx(b"t11234DEADBEEF")
    show("TX CH1, mode O?2", transport.read(2.0))

    # -------------------------------------------------- phase B: Lawicel
    for command in ("C1", "C2", "s", "e", "z", "v"):
        show(command, send(command))
    # reconfigure after any session reset
    for command in ("S1A", "S2A", "U11", "U21", "O10", "O20"):
        show(command, send(command))
    time.sleep(0.2)
    tx(b"t11234DEADBEEF")
    show("TX CH1 after s/e/z/v", transport.read(2.0))

    # -------------------------------------------------- phase C: f-periodic
    # Lawicel periodic send: f<ch><id><dlc><period><data> (period hex)
    for command in ("f1123 4 0064 DEADBEEF",   # spaced guess
                    "f1123 40064DEADBEEF"):    # compact guess
        show(command, send(command, 0.3))
    time.sleep(0.5)
    show("periodic TX window", transport.read(2.0))

    transport.close()
    print("done", flush=True)


if __name__ == "__main__":
    main()
