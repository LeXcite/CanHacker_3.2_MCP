"""Round 8: does the SESSION layer survive fw 2.2.8.67 + gateway flood?

Round 7: gateway ON -> ~5000 fps bounce flood on the loopback; the
gateway OFF -> 1 clean frame. The new firmware (V=VG_23_11_2021, CR
acks, RX streaming) is the SPEC dialect -- the old VB_2020_11_10r the
session was tuned for answered Y / silence instead.

This drives the real path: DeviceSession over SerialTransport.
  (a) does connect() parse the new identity (VG_/S/H01)?
  (b) does receive() hang under the gateway-bounce flood?
  (c) how many frames actually arrive in a 2s window after 1 TX?
A watchdog thread flags a blocked receive().
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from canhacker.device import DeviceSession          # noqa: E402
from canhacker.models import CanFrame                # noqa: E402
from canhacker.transport import SerialTransport      # noqa: E402

PORT = "COM8"


def main() -> None:
    session = DeviceSession(SerialTransport(PORT))
    hung = False
    try:
        # (a) identity -- does the parser accept the new dialect?
        try:
            ident = session.connect(timeout=2.0)
            print(f"connect OK: fw={ident.firmware_version!r} "
                  f"sn={ident.serial_number!r} hw={ident.hardware!r}",
                  flush=True)
        except Exception as error:
            print(f"connect FAILED: {type(error).__name__}: {error}",
                  flush=True)
            return

        session.set_speed(1, 10)
        session.set_speed(2, 10)
        session.open_channel(1)
        session.open_channel(2)
        print("channels open", flush=True)

        # drain stale RX before the run
        drained = 0
        while session.receive(timeout=0.01) is not None:
            drained += 1
            if drained > 200000:
                break
        print(f"drained {drained} stale frames", flush=True)

        # 1 TX on CH1
        session.send(CanFrame(channel=1, frame_id=0x123,
                              data=bytes.fromhex("DEADBEEF")))
        print("sent 1 frame on CH1", flush=True)

        # (b/c) count RX for 2s; watchdog flags a blocked receive()
        result: dict[str, object] = {"count": 0, "first": None}

        def collect() -> None:
            count = 0
            first = None
            end = time.monotonic() + 2.0
            while time.monotonic() < end:
                frame = session.receive(timeout=0.1)
                if frame is not None:
                    count += 1
                    if first is None:
                        first = (frame.channel, hex(frame.frame_id),
                                 frame.data.hex())
            result["count"] = count
            result["first"] = first

        worker = threading.Thread(target=collect, daemon=True)
        worker.start()
        worker.join(timeout=6.0)
        hung = worker.is_alive()
        if hung:
            print(f"RECEIVE HANGS -- blocked in read() "
                  f"(got {result['count']} frames before blocking)",
                  flush=True)
        else:
            print(f"RX in 2s: {result['count']} frames, "
                  f"first={result['first']}", flush=True)
    finally:
        if not hung:
            try:
                session.close()
            except Exception as error:
                print(f"close: {error}", flush=True)


if __name__ == "__main__":
    main()
