"""Shared test helpers -- one source for the repeated fixtures.

Every test file used to carry its own copy of the identity answer
table, the identity handler, a connected session, the mock state and
the MCP tool invocation helper. They live here now; the answer table
mirrors the LIVE device (fw 2.2.8.67: V -> ``VG_23_11_2021``).
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path

from canhacker.device import DeviceSession
from canhacker.harness import ServerState
from canhacker.transport import MockTransport

#: Identity answers of the live device (fw 2.2.8.67 dialect).
ID = {
    b"V\r": b"VG_23_11_2021\r",
    b"VS\r": b"S0000000000000E89\r",
    b"VH\r": b"H01\r",
    b"L\r": b"pipvisicom_work\r",
    b"P\r": b"AR09xF3ZoP\r",
}

#: Golden fixtures shipped in the repo (copies of the user archive).
FIXTURES = Path(__file__).parent / "fixtures"
MQB = FIXTURES / "vw_mqb_2010.dbc"
AUDI = FIXTURES / "audi_a3_ignition_off_v3.trc"


def identity_handler(extra: dict | None = None,
                     default: bytes | None = b"\r") -> Callable:
    """Handler answering identity commands; `extra`/`default` override.

    Unmatched requests fall through to `default` (a lone CR ack; None
    simulates the silent bootload-era device).
    """
    table = dict(ID)
    if extra:
        table.update(extra)

    def handler(request: bytes) -> bytes | None:
        for prefix, response in table.items():
            if request.startswith(prefix):
                return response
        return default
    return handler


def connected_session(handler: Callable | None = None,
                      extra: dict | None = None) -> DeviceSession:
    """A DeviceSession over MockTransport, already connected."""
    if handler is None:
        handler = identity_handler(extra=extra)
    session = DeviceSession(MockTransport(handler=handler))
    session.connect(timeout=0.5)
    return session


def com8_available() -> bool:
    """True when the live device answers on COM8 (skip guard)."""
    import serial
    try:
        with serial.Serial("COM8", 115200, timeout=0.1):
            return True
    except (serial.SerialException, OSError):
        return False


def mock_state(extra: dict | None = None) -> ServerState:
    """ServerState over a scripted MockTransport (identity answers)."""
    def factory(port: str) -> DeviceSession:
        return DeviceSession(MockTransport(handler=identity_handler(extra)))
    return ServerState(session_factory=factory)


def call(server, name: str, **arguments) -> dict:
    """Invoke a tool through the MCP path; return the parsed envelope."""
    result = asyncio.run(server.call_tool(name, arguments))
    assert not result.is_error, f"{name} errored: {result}"
    return json.loads(result.content[0].text)


def rx_lines(*specs: tuple[int, bytes, int]) -> bytes:
    """RX frame lines for a mock response: (frame_id, data, ts_ms).

    The timestamp goes on the wire as 4 HEX digits (device format), so
    ``ts_ms`` must be hex-encoded to round-trip through the parser.
    """
    out = bytearray()
    for frame_id, data, ts in specs:
        out += (f"t1{frame_id:03X}{len(data):X}"
                f"{data.hex()}{ts:04X}\r").encode()
    return bytes(out)
