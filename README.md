# canhacker

MCP server that replaces **CarBUSAnalyzer** for the CAN-Hacker 3.2
device (dual-channel CAN over USB CDC). The agent drives the device
fully autonomously: connect, configure channels, capture/analyze/
transmit CAN, run bombers, decode DBC databases, manage traces.

- **Transport:** stdio (JSON-RPC), Python 3.12+
- **Device:** CAN-Hacker 3.2 (CH 3.x family), 2x CAN, COM port
  (default `COM8`); text protocol per the official 2021-12 spec
- **Stack:** pyserial + mcp 2.x + cantools 46 + pydantic 2

## Run

```bash
# from the repo root (no install needed)
python -m canhacker

# or install and use the console script
pip install -e ".[mcp,dev]"
canhacker
```

## OpenCode registration

Project config (`opencode.json` in the repo root):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "canhacker": {
      "type": "local",
      "command": ["python", "-m", "canhacker"],
      "enabled": true
    }
  }
}
```

## Tools (19)

Every tool returns the envelope `{"ok": true, ...}` or
`{"ok": false, "error": ..., "error_type": ...}`.

### Device

| Tool | Purpose |
|------|---------|
| `device_connect` | Open the COM port, read identity (V/VS/VH) |
| `device_disconnect` | Close the session |
| `device_status` | Session state, identity, per-channel states |
| `channel_configure` | Speed / FD speed / terminator — **before** open (latch rule) |
| `channel_open` | Open a channel (`listen=True` for silent mode) |
| `channel_close` | Close a channel; config commands work again |
| `can_send` | Transmit one frame (11/29-bit, data, RTR) |
| `can_receive` | Next received frame, or null when quiet |
| `capture` | Ring-buffer capture for N seconds; per-channel rate + bus-load estimates, optional aggregate (unique messages + changed-byte mask) and trace save |
| `bus_stats` | Per-channel RX/TX/error counters for the session |

### Traces

| Tool | Purpose |
|------|---------|
| `trace_read` | Read TEXT v2/v3 trace: header + paged rows |
| `trace_query` | Filter rows by ID / channel / time / text |
| `trace_write` | Write frame dicts to a TEXT v3 trace |

### DBC

| Tool | Purpose |
|------|---------|
| `dbc_load` | Load a DBC into the registry (idempotent) |
| `dbc_unload` | Unload from the registry |
| `dbc_list` | List messages (paged) |
| `dbc_message` | One message with its full signal index |
| `dbc_decode` | Decode one frame (value tables resolved) |
| `dbc_decode_rows` | Decode trace rows against a DBC |

## Architecture

```
canhacker/
  models.py      frozen domain models (CanFrame, identity, speeds)
  protocol.py    text-protocol command builders (2021-12 spec)
  parser.py      response + RX frame line parser
  transport.py   Transport protocol, MockTransport, SerialTransport
  device.py      DeviceSession state machine (latch rule, RX queue)
  analyzer.py    capture ring buffer, message aggregator, bus stats
  traces.py      TEXT v2/v3 reader/writer, queries, .cmt
  dbc.py         DBC registry + decode service (cantools 46)
  harness.py     server state, error envelope, serializers
  tools_*.py     MCP tool families (device / traces / dbc)
  server.py      build_server + stdio entry point
```

Design notes:

- The device enforces a **latch rule**: configuration commands are
  ignored after `channel_open`; the session mirrors it so mistakes
  fail fast instead of vanishing.
- **Ack policy (live probes):** firmware VB_2020_11_10r answers only
  `S`/`C` (speed/close) with `Y` plus identity queries; `O`/`t`/`U`/
  filters/gateway are silent. The session splits commands into
  ack-required vs fire-and-forget accordingly.
- COM8 is flaky mid-burst (dies and recovers); the transport
  tolerates death by reopening.
- Trace files round-trip **byte-stably** against the user's golden
  recordings (CarBUSAnalyzer layout preserved).

## Development

```bash
python -m pytest              # 177 tests
python -m pytest --cov=canhacker --cov-report=term
python spikes/mcp_stdio_smoke.py   # raw stdio JSON-RPC smoke
```

Coverage gate: 80%+ (currently 93%).

Docs: `docs/reference/device-session.md` (live probe evidence),
`docs/reference/text-protocol-ru.txt` (protocol spec),
`docs/mcp.plan.md` (plan), `TODO.md` (task list).
