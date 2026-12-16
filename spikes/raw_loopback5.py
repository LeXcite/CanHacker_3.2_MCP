"""Round 5: B unlock, well-formed reverse TX, BIN binary mode.

Round 4 exhausted the obvious text commands (latch probes, filter
clear, CR-only, gateway, listen mode, letter sweep) -- all silent.
Round 5 tests the three remaining protocol hypotheses:

  1. B is the RX unlock. B answers Y for ANY argument (B1, B500000,
     BIN, BINMODE ...), which is a loose-parser signature; maybe B
     (re)starts the RX streamer that the spec assumes is automatic.
  2. The reverse direction CH2 TX -> CH1 RX with a WELL-FORMED frame.
     Round 1 used t2321AABBCCDD where 'A' fell into the dlc slot, so
     that test was malformed. Well-formed: t 2 321 4 AABBCCDD.
  3. BIN switches to binary v22 mode (BIN/BINMODE answered Y in
     probe8); after BIN the binary SYNC (A5 00 A5 00 -> 5A 00 5A 00)
     and DEVICE_OPEN might come alive.

Run:  python spikes/raw_loopback5.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from canhacker.transport import SerialTransport  # noqa: E402

FRAME_CH1 = "t11234DEADBEEF"     # t ch1 0x123 dlc4 DEADBEEF
FRAME_CH2 = "t23214AABBCCDD"     # t ch2 0x321 dlc4 AABBCCDD (well-formed)


def show(label: str, data: bytes) -> None:
    print(f"{label:<30} {data!r}", flush=True)


def alive(data: bytes) -> bool:
    return bool(data.strip(b"\r\n"))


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

    def tx(frame: str) -> None:
        transport.write((frame + "\r\n").encode("ascii"))

    def listen(label: str, wait: float) -> bytes:
        data = transport.read(wait)
        show(label, data)
        return data

    def fresh_cycle() -> None:
        for command in ("C1", "C2", "S1A", "S2A", "O10", "O20"):
            send(command, 0.12)
        time.sleep(0.2)
        transport.read(0.3)

    show("V (identity)", send("V", 0.4))

    # ---- Phase 1: B as RX unlock ----
    fresh_cycle()
    show("B (unlock?)", send("B"))
    transport.read(0.2)
    tx(FRAME_CH1)
    time.sleep(0.3)
    rx = listen("after B + TX CH1", 2.0)

    # ---- Phase 2: well-formed reverse CH2 TX -> CH1 RX ----
    if not alive(rx):
        fresh_cycle()
        tx(FRAME_CH2)
        time.sleep(0.3)
        rx = listen("well-formed TX CH2 (expect CH1 RX)", 2.0)

    # ---- Phase 3: BIN binary mode ----
    if not alive(rx):
        fresh_cycle()
        show("BIN (binary mode?)", send("BIN"))
        transport.read(0.2)
        transport.write(b"\xA5\x00\xA5\x00")     # binary SYNC
        time.sleep(0.1)
        rx = listen("SYNC after BIN", 1.5)
        if not alive(rx):
            # try DEVICE_OPEN binary record after BIN
            transport.write(bytes([0x08, 0x01, 0x00, 0x04,
                                   0x01, 0x00, 0x00, 0x01]))
            time.sleep(0.1)
            rx = listen("DEVICE_OPEN after BIN", 1.5)

    transport.close()
    verdict = "RX ALIVE" if alive(rx) else "RX SILENT"
    print(f"=== {verdict} ===", flush=True)


if __name__ == "__main__":
    main()
