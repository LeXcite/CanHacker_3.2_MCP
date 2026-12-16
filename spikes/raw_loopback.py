"""Raw byte dump for the CH1<->CH2 loopback experiment (P3.7 debug).

Bypasses the session + parser layers: sends exact wire commands and
prints every byte the device emits. Questions answered:

  1. Does the device echo CH1 frames as RX lines at all?
  2. What is the exact RX line format (channel tag, spacing,
     timestamp width)?
  3. Does listen-only mode change anything?
  4. Does the reverse direction (CH2 -> CH1) work?

Run:  python spikes/raw_loopback.py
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
    print(f"{label:<26} {data!r}", flush=True)


def main() -> None:
    transport = SerialTransport("COM8", timeout=0.15)
    transport.open()

    def send(command: str, read_wait: float = 0.25) -> bytes:
        transport.write((command + "\r\n").encode("ascii"))
        time.sleep(0.03)
        return transport.read(read_wait)

    show("V (identity)", send("V", 0.4))

    # reset to a known state: close both channels, reconfigure fresh
    show("C1 (close ch1)", send("C1"))
    show("C2 (close ch2)", send("C2"))
    for command in ("S1A", "S2A",     # 500 kbit/s on both channels
                    "U11", "U21",     # 120 Ohm terminators on
                    "O10", "O20"):    # open both, normal mode
        show(command, send(command))

    time.sleep(0.3)
    show("pre-drain", transport.read(0.5))

    # three frames on CH1 (t1 123 4 DEADBEEF), generous collect window
    for _ in range(3):
        transport.write(b"t11234DEADBEEF\r\n")
        time.sleep(0.15)
    time.sleep(0.3)
    show("after 3x TX CH1", transport.read(2.0))

    # single frame + long window (rules out timing races)
    transport.write(b"t11234DEADBEEF\r\n")
    time.sleep(1.0)
    show("single TX CH1 +1s", transport.read(2.0))

    # reverse direction: TX on CH2, expect echo on CH1
    transport.write(b"t2321AABBCCDD\r\n")
    time.sleep(1.0)
    show("single TX CH2 +1s", transport.read(2.0))

    # listen-only CH2 variant (O2 1): close, reopen listening
    show("C2", send("C2"))
    show("O21 (listen)", send("O21"))
    time.sleep(0.2)
    transport.write(b"t11234DEADBEEF\r\n")
    time.sleep(1.0)
    show("TX CH1, CH2 listen", transport.read(2.0))

    transport.close()
    print("done", flush=True)


if __name__ == "__main__":
    main()
