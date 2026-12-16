"""Round 6: WHAT does firmware 2.2.8.67 stream after a TX?

raw_loopback.py got STUCK in SerialTransport.read(): read() extends its
deadline by 0.3s per received chunk, so a CONTINUOUS stream never
returns. The new firmware (VG_23_11_2021, spec-dialect CR acks) clearly
emits a continuous stream now -- the old firmware was silent.

This probe bypasses the extending read with a HARD-capped raw read and
prints the byte count + content, to identify the stream: RX frame
lines (loopback works), an echo/feedback loop, error frames, or a
periodic status.

Run:  python spikes/raw_loopback6.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import serial  # noqa: E402

PORT = "COM8"


def hard_read(ser: serial.Serial, total_s: float) -> bytes:
    """Read for total_s seconds with a HARD cap (no deadline extension)."""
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

    def send(cmd: str, wait: float = 0.2) -> bytes:
        ser.write((cmd + "\r\n").encode("ascii"))
        time.sleep(0.03)
        return hard_read(ser, wait)

    def show(label: str, data: bytes, cap: int = 240) -> None:
        body = repr(data[:cap])
        if len(data) > cap:
            body += f" ...(+{len(data) - cap}B)"
        print(f"{label:<30} len={len(data):<6} {body}", flush=True)

    try:
        show("V", send("V", 0.4))

        # close both channels -- does a continuous stream stop?
        show("C1", send("C1"))
        show("C2", send("C2"))
        show("after-close drain 1s", hard_read(ser, 1.0))

        # reconfigure + open both
        for cmd in ("S1A", "S2A", "O10", "O20"):
            show(cmd, send(cmd))
        show("post-open drain 0.5s", hard_read(ser, 0.5))

        # single frame on CH1, then watch the stream for 3s
        ser.write(b"t11234DEADBEEF\r\n")
        time.sleep(0.3)
        stream = hard_read(ser, 3.0)
        show(f"stream after 1 TX CH1", stream, cap=400)

        # rate check: how many bytes in the next 2s with NO new TX?
        quiet = hard_read(ser, 2.0)
        show("quiet window 2s (no TX)", quiet, cap=200)
    finally:
        ser.close()


if __name__ == "__main__":
    main()
