"""Round 9: the REAL self-test (run_loopback) live on fw 2.2.8.67.

Round 8 proved the session works (connect/open/send/receive, 1 TX -> 1
echo on CH2) with the gateway OFF. This runs the actual P3.7 scenario
(selftest.run_loopback) over the live device to confirm passed=True.

Current device gateway state is OFF (leftover from round 7 G10/G20), so
a clean run is expected. A watchdog thread flags a hang if the gateway
were ON (flood -> read() would block).

Hardened after the round-9 first run: a worker-thread exception used to
crash the script with KeyError 'report'; it now surfaces as FAILED
(exit 1), a connect failure before the worker starts no longer NameErrors
in the finally block, and the exit code reports self-test failure.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from canhacker.device import DeviceSession          # noqa: E402
from canhacker.selftest import run_loopback         # noqa: E402
from canhacker.transport import SerialTransport     # noqa: E402

PORT = "COM8"


def main() -> int:
    session = DeviceSession(SerialTransport(PORT))
    result: dict[str, object] = {}
    failure: BaseException | None = None
    worker: threading.Thread | None = None
    try:
        ident = session.connect(timeout=2.0)
        print(f"connect: {ident.firmware_version} / "
              f"{ident.serial_number} / {ident.hardware}", flush=True)

        def run() -> None:
            nonlocal failure
            t0 = time.monotonic()
            try:
                result["report"] = run_loopback(
                    session, speed_index=10, frame_id=0x123,
                    data=bytes.fromhex("DEADBEEF"), repeat=3,
                    timeout=2.0, terminator=True)
            except Exception as error:  # noqa: BLE001 -- thread swallows all
                failure = error
            else:
                result["dt"] = time.monotonic() - t0

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=15.0)
        if worker.is_alive():
            print("SELFTEST HANGS (blocked)", flush=True)
            return 2
        if failure is not None:
            print(f"selftest: FAILED -- "
                  f"{type(failure).__name__}: {failure}", flush=True)
            return 1
        report = result["report"]
        print(f"selftest: passed={report.passed} sent={report.sent} "
              f"matched={report.matched} in {result['dt']:.2f}s",
              flush=True)
        print(f"diagnostics: {report.diagnostics}", flush=True)
        return 0 if report.passed else 1
    finally:
        if worker is None or not worker.is_alive():
            try:
                session.close()
            except Exception as error:
                print(f"close: {error}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
