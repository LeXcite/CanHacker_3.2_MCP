"""Raw replay of the carbus-lib Protocol-v22 binary sequence on COM8.

Previous binary probes used either carbus-lib's SYNC alone or CBA's own
record format (cmd 1/5/2/17/7). This replays carbus-lib's FULL open
sequence byte-for-byte (SYNC -> DEVICE_OPEN -> DEVICE_INFO ->
CHANNEL_OPEN x2 -> MESSAGE TX) and logs whatever the board emits, to
settle: does the live firmware speak Protocol v22 at all?

Wire bytes (from device.py):
  SYNC         A5 00 A5 00                       -> 5A 00 5A 00
  DEVICE_OPEN  08 <seq> 00 04 | 01 00 00 01      -> ack 88
  DEVICE_INFO  06 <seq> 00 00                    -> resp 06 ...
  CHANNEL_OPEN 18 <seq> <chflg> 0C |             -> ack 98
               00 00 00 11 00 00 00 12 0A 00 00 01
               (can_mode normal, frame classic, speed idx A=500k;
                chflg = 0x20 ch1 / 0x40 ch2)

Run:  python spikes/raw_binary_replay.py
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
    print(f"{label:<24} {data!r}", flush=True)


def main() -> None:
    transport = SerialTransport("COM8", timeout=0.15)
    transport.open()

    seq = [0]

    def nxt() -> int:
        seq[0] += 1
        return seq[0] & 0xFF

    def step(label: str, data: bytes, wait: float = 0.6) -> None:
        transport.write(data)
        time.sleep(0.04)
        show(label, transport.read(wait))

    def dev_open() -> bytes:
        return bytes([0x08, nxt(), 0x00, 0x04, 0x01, 0x00, 0x00, 0x01])

    def dev_info() -> bytes:
        return bytes([0x06, nxt(), 0x00, 0x00])

    def chan_open(channel: int) -> bytes:
        chflg = 0x20 if channel == 1 else 0x40
        payload = bytes([0x00, 0x00, 0x00, 0x11,
                         0x00, 0x00, 0x00, 0x12,
                         0x0A, 0x00, 0x00, 0x01])
        return bytes([0x18, nxt(), chflg, len(payload)]) + payload

    def msg_tx_ch1() -> bytes:
        # MESSAGE 0x40, MsgCommandHeader (6B) + 16B payload hdr + data
        import struct
        mflags = 0x30000000          # BLOCK_TX (echo=False)
        hdr = struct.pack("<IIII", mflags, 0, 0x123, 4)
        body = hdr + bytes.fromhex("DEADBEEF")
        head = bytes([0x40, nxt()]) + (0x2000).to_bytes(2, "little") \
            + len(body).to_bytes(2, "little")
        return head + body

    print("=== pass 1: pure binary, no text wake ===", flush=True)
    step("SYNC", b"\xA5\x00\xA5\x00")
    step("DEVICE_OPEN", dev_open())
    step("DEVICE_INFO", dev_info(), 0.8)

    print("=== pass 2: B text wake, then binary ===", flush=True)
    step("B", b"B\r\n", 0.4)
    step("SYNC (after B)", b"\xA5\x00\xA5\x00")
    step("DEVICE_OPEN (B)", dev_open())
    step("DEVICE_INFO (B)", dev_info(), 0.8)
    step("CHAN_OPEN ch1", chan_open(1))
    step("CHAN_OPEN ch2", chan_open(2))
    step("MESSAGE TX ch1", msg_tx_ch1())
    time.sleep(0.3)
    show("RX window", transport.read(2.0))

    transport.close()
    print("done", flush=True)


if __name__ == "__main__":
    main()
