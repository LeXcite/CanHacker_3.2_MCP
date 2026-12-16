"""Round 4: RX unlock hunt -- latch probe, filter clear, CR-only TX.

Rounds 1-3 proved the device emits nothing on RX after TX, but never
tested:

  1. The spec's post-open latch rule ("after O all config commands are
     ignored"). Send S1A and C1 AFTER O10/O20: a `Y` answer means the
     command still applied (O did not latch); silence means the rule
     fired, i.e. O really opened the channels.
  2. A leftover hardware filter blocking every frame: clear all 28
     filter slots (FR00..FR1B) before the loopback TX.
  3. Command terminator: the spec says commands end with CR, but every
     probe used CRLF. Fire-and-forget commands may parse-fail on the
     extra LF and be dropped silently.

Fallbacks: gateway path (G11), listen-mode channel, and a sweep of
never-probed command letters with per-letter RX detection.

Run:  python spikes/raw_loopback4.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from canhacker.transport import SerialTransport  # noqa: E402

FRAME = "t11234DEADBEEF"          # t + ch1 + 0x123 + dlc 4 + DEADBEEF
SWEEP_LETTERS = "ADEhjkmnoqwxyz"  # never probed as single-char commands


def show(label: str, data: bytes) -> None:
    """Print one labelled raw dump line (repr keeps CR/LF visible)."""
    print(f"{label:<30} {data!r}", flush=True)


def main() -> None:
    transport = SerialTransport("COM8", timeout=0.15)
    transport.open()

    def send(command: str, read_wait: float = 0.25) -> bytes:
        transport.write((command + "\r\n").encode("ascii"))
        time.sleep(0.03)
        return transport.read(read_wait)

    def fire(command: str) -> None:
        transport.write((command + "\r\n").encode("ascii"))
        time.sleep(0.03)

    def tx(frame: str = FRAME, crlf: bool = True) -> None:
        transport.write((frame + ("\r\n" if crlf else "\r")).encode("ascii"))

    def listen(label: str, wait: float) -> bytes:
        data = transport.read(wait)
        show(label, data)
        return data

    def alive(data: bytes) -> bool:
        return bool(data.strip(b"\r\n"))

    show("V (identity)", send("V", 0.4))

    # ---- Phase A: known-good cycle + filter clear + latch probes ----
    for command in ("C1", "C2", "S1A", "S2A", "U11", "U21"):
        show(command, send(command))
    for index in range(0x00, 0x1C):          # FR00..FR1B: all 28 slots
        fire(f"FR{index:02X}")
    show("filters cleared (FR00..FR1B)", transport.read(0.4))
    for command in ("O10", "O20"):
        show(command, send(command))

    # Latch probes: per spec, config commands are ignored after O.
    show("S1A AFTER O10 (latch?)", send("S1A"))
    show("C1  AFTER O10 (latch?)", send("C1"))
    show("O10 (reopen ch1)", send("O10"))

    time.sleep(0.3)
    listen("pre-drain", 0.5)
    for _ in range(3):
        tx()
        time.sleep(0.15)
    time.sleep(0.3)
    rx = listen("3x TX CH1 CRLF (expect RX)", 3.0)

    if not alive(rx):
        # CR-only terminator variant (spec: commands end with \r).
        tx(crlf=False)
        time.sleep(0.3)
        rx = listen("TX CH1, CR-only", 2.0)

    # ---- Phase B: gateway + listen-mode variants ----
    if not alive(rx):
        show("G11 (gateway 1->2)", send("G11"))
        tx()
        time.sleep(0.3)
        rx = listen("TX CH1 via gateway", 1.5)

    if not alive(rx):
        show("C2", send("C2"))
        show("O21 (ch2 listen)", send("O21"))
        tx()
        time.sleep(0.3)
        rx = listen("TX CH1, CH2 listen", 1.5)

    # ---- Phase C: never-probed letter sweep with RX detection ----
    if not alive(rx):
        for command in ("C1", "C2", "O10", "O20"):
            send(command, 0.12)
        time.sleep(0.2)
        transport.read(0.3)
        for letter in SWEEP_LETTERS:
            fire(letter)
            time.sleep(0.05)
            transport.read(0.1)
            tx()
            time.sleep(0.15)
            hit = transport.read(0.4)
            if alive(hit):
                print(f"  SWEEP HIT {letter!r} -> {hit!r}", flush=True)
                rx = hit
                break

    transport.close()
    verdict = "RX ALIVE" if alive(rx) else "RX SILENT"
    print(f"=== {verdict} ===", flush=True)


if __name__ == "__main__":
    main()
