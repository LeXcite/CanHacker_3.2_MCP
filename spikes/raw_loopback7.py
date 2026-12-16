"""Round 7: tame the loopback flood -- what makes 0x123 repeat ~5000 fps?

Round 6: one TX on CH1 -> ~5000 fps of the SAME frame (t21234DEADBEEF...)
on CH2, continuing with no new TX. Candidates:
  (a) gateway/forwarding bounce (loopback cable + forward = feedback),
  (b) CH1 retransmits forever because CH2 never ACKs,
  (c) firmware echoes received frames back onto the bus.

Trials (each: close both, run setup, drain, ONE TX on CH1, hard-read
2s, count frames by the DEADBEEF signature):
  A baseline    : S1A S2A O10 O20
  B gateway off : G10 G20 S1A S2A O10 O20
  C ch2 closed  : S1A O10            (CH2 closed -> no ACK peer)
  D ch2 listen  : S1A S2A O10 O21    (CH2 silent -> no ACK)
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import serial  # noqa: E402

PORT = "COM8"
TX = "t11234DEADBEEF"


def hard_read(ser: serial.Serial, total_s: float) -> bytes:
    out = bytearray()
    end = time.monotonic() + total_s
    while time.monotonic() < end:
        try:
            n = ser.in_waiting
        except (serial.SerialException, OSError):
            break
        if n:
            out += ser.read(n)
        else:
            time.sleep(0.005)
    return bytes(out)


def main() -> None:
    ser = serial.Serial(PORT, 115200, timeout=0.15)

    def send(cmd: str) -> None:
        ser.write((cmd + "\r\n").encode("ascii"))
        time.sleep(0.03)

    def trial(label: str, setup: list[str]) -> None:
        send("C1")
        send("C2")
        for cmd in setup:
            send(cmd)
        hard_read(ser, 0.3)                 # drain stale stream
        ser.write((TX + "\r\n").encode("ascii"))
        time.sleep(0.2)
        stream = hard_read(ser, 2.0)
        frames = stream.count(b"DEADBEEF")
        rate = frames / 2.0
        print(f"{label:<16} bytes={len(stream):<8} frames={frames:<7}"
              f" ~{rate:.0f} fps", flush=True)
        if 0 < frames < 60:
            print(f"{'':16} content: {stream[:200]!r}", flush=True)

    try:
        trial("A baseline", ["S1A", "S2A", "O10", "O20"])
        trial("B gateway off",
              ["G10", "G20", "S1A", "S2A", "O10", "O20"])
        trial("C ch2 closed", ["S1A", "O10"])
        trial("D ch2 listen", ["S1A", "S2A", "O10", "O21"])
    finally:
        ser.close()


if __name__ == "__main__":
    main()
