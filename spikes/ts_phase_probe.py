"""Probe: do channel 1 and channel 2 RX frames share ONE timestamp
counter, or does each channel have its own epoch?

The ts_wrap_probe proved the device timestamp is ms mod 60000 (0xDEE8
-> 0x0810 at the boundary). The wrap-reconstruction design depends on
the channel question: a shared counter allows session-wide last-ts
tracking; per-channel counters would need per-channel tracking.

With the loopback cable, TX on ch1 echoes on ch2 and vice versa. Send
alternating frames on ch1/ch2 every ~100 ms for ~12 s and print both
echo timestamps: if they advance together (same phase), the counter is
shared.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from canhacker.transport import SerialTransport

PORT = "COM8"
DURATION = 12.0


def _read_until(transport: SerialTransport, window: float) -> bytes:
    deadline = time.monotonic() + window
    buf = b""
    while time.monotonic() < deadline:
        chunk = transport.read(0.05)
        if chunk:
            buf += chunk
            if b"\r" in buf:
                break
        else:
            time.sleep(0.01)
    return buf


def main() -> int:
    transport = SerialTransport(PORT)
    transport.open()

    def req(command: bytes) -> bytes:
        transport.write(command)
        return _read_until(transport, 0.5)

    print("V:", req(b"V\r"), flush=True)
    print("S1A:", req(b"S1A\r"), flush=True)
    print("S2A:", req(b"S2A\r"), flush=True)
    print("G10:", req(b"G10\r"), flush=True)
    print("G20:", req(b"G20\r"), flush=True)
    print("O10:", req(b"O10\r"), flush=True)
    print("O20:", req(b"O20\r"), flush=True)

    t_start = time.monotonic()
    index = 0
    while time.monotonic() - t_start < DURATION:
        index += 1
        wall = time.monotonic() - t_start
        # alternating: odd -> ch1 (echo on ch2), even -> ch2 (echo ch1)
        tx = b"t11234DEADBEEF\r" if index % 2 else b"t21234CAFEBABE\r"
        transport.write(tx)
        buf = _read_until(transport, 0.3)
        lines = [part for part in buf.split(b"\r") if part]
        print(f"wall={wall:6.2f}s tx#{index:02d} echo={lines!r}",
              flush=True)
        time.sleep(max(0.0, 0.1 - (time.monotonic() - t_start) % 0.1))

    transport.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())