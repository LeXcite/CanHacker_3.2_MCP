"""Probe: what does the RX timestamp do past 0xFFFF ms (65.535 s)?

CR MED-1: the parser accepts exactly 4 hex digits (_TS_RE). A capture
longer than 65.535 s either wraps (FFFF -> 0000) or widens (5+ digits),
and the golden traces sit at 59.999 s -- close to the ceiling. Open
CH1+CH2 at 500k, send one frame every STEP seconds for DURATION seconds,
print every echo line VERBATIM (raw transport, no parser interference).
The answer decides between monotonic wrap reconstruction and a wider
timestamp parse; record the outcome in docs/reference/device-session.md.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from canhacker.transport import SerialTransport

PORT = "COM8"
DURATION = 95.0   # > 65.535 s ceiling + margin for one wrap
STEP = 5.0


def _read_until(transport: SerialTransport, window: float) -> bytes:
    """Collect bytes until a CR appears or the window expires."""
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
    print("U11:", req(b"U11\r"), flush=True)
    print("U21:", req(b"U21\r"), flush=True)
    print("G10:", req(b"G10\r"), flush=True)   # gateway ch1 OFF
    print("G20:", req(b"G20\r"), flush=True)   # gateway ch2 OFF
    print("O10:", req(b"O10\r"), flush=True)   # open ch1
    print("O20:", req(b"O20\r"), flush=True)   # open ch2

    t_start = time.monotonic()
    index = 0
    while time.monotonic() - t_start < DURATION:
        index += 1
        wall = time.monotonic() - t_start
        transport.write(b"t11234DEADBEEF\r")
        buf = _read_until(transport, 0.4)
        lines = [part for part in buf.split(b"\r") if part]
        print(f"wall={wall:6.2f}s tx#{index:02d} echo={lines!r}",
              flush=True)
        time.sleep(max(0.0, STEP - (time.monotonic() - t_start) % STEP))

    transport.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())