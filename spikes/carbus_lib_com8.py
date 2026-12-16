"""Run carbus-lib (Protocol v22) against the live device on COM8.

The README says carbus-lib is "tested on devices with Protocol version
22" and its quickstart does send_can -> receive_can on COM6 -- the same
board (a previous port). This script points it at COM8 to settle the
open question: does the live firmware speak the binary v22 protocol at
all, and does a loopback frame come back as an RX record?

sync() blocks on readexactly(4), so every stage is wrapped in a
timeout. Wire logging shows the raw SYNC / RX records.

Run:  python spikes/carbus_lib_com8.py
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "vendor" / "carbus-lib"))

from carbus_async import CanMessage, CarBusDevice  # noqa: E402

PORT = "COM8"


async def main() -> None:
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(name)s: %(message)s",
    )
    logging.getLogger("carbus_async.wire").setLevel(logging.DEBUG)

    print(f"=== opening {PORT} (sync must answer 5A 00 5A 00) ===",
          flush=True)
    try:
        dev = await asyncio.wait_for(
            CarBusDevice.open(PORT, baudrate=115200), timeout=6.0)
    except asyncio.TimeoutError:
        print("SYNC/OPEN TIMEOUT -- device silent to the v22 handshake",
              flush=True)
        return
    except Exception as error:  # noqa: BLE001
        print(f"OPEN FAILED: {type(error).__name__}: {error}", flush=True)
        return
    print("=== OPEN + SYNC OK ===", flush=True)

    try:
        info = await asyncio.wait_for(dev.get_device_info(), timeout=4.0)
        print(f"HW={info.hardware_name} FW={info.firmware_version} "
              f"serial={info.serial_int}", flush=True)
        print(f"channels={info.channel_types} "
              f"freqs={info.channel_frequencies}", flush=True)
    except Exception as error:  # noqa: BLE001
        print(f"DEVICE_INFO FAILED: {type(error).__name__}: {error}",
              flush=True)

    for channel in (1, 2):
        try:
            await asyncio.wait_for(
                dev.open_can_channel(channel=channel,
                                     nominal_bitrate=500_000),
                timeout=4.0)
            print(f"CH{channel} open OK", flush=True)
        except Exception as error:  # noqa: BLE001
            print(f"CH{channel} open FAILED: "
                  f"{type(error).__name__}: {error}", flush=True)
        try:
            await dev.ensure_terminator(channel=channel, enabled=True)
            print(f"CH{channel} terminator ON", flush=True)
        except Exception as error:  # noqa: BLE001
            print(f"CH{channel} terminator: "
                  f"{type(error).__name__}: {error}", flush=True)

    msg = CanMessage(can_id=0x123, data=bytes.fromhex("DEADBEEF"))
    try:
        await dev.send_can(msg, channel=1)
        print("SENT 0x123 DEADBEEF on CH1", flush=True)
    except Exception as error:  # noqa: BLE001
        print(f"SEND FAILED: {type(error).__name__}: {error}", flush=True)

    try:
        ch, rx = await asyncio.wait_for(dev.receive_can(), timeout=3.0)
        print(f"RX: ch={ch} id={hex(rx.can_id)} data={rx.data.hex()}",
              flush=True)
    except asyncio.TimeoutError:
        print("RX TIMEOUT -- loopback frame did not come back",
              flush=True)
    except Exception as error:  # noqa: BLE001
        print(f"RECEIVE FAILED: {type(error).__name__}: {error}",
              flush=True)

    await dev.close()
    print("done", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
