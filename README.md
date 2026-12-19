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

Project config (`opencode.json` in the repo root), OpenCode V2 form
(`mcp.servers`). The server is registered **enabled** and manages
its own lifecycle: an idle watchdog inside the server exits the
process after `CANHACKER_IDLE_TIMEOUT_S` seconds without a tool
call (default 600 s), and OpenCode respawns it lazily on the next
call (~1 s). Nothing lingers between tasks. `"disabled": true`
stays available as a manual hard-off lever:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "canhacker": {
        "type": "local",
        "command": ["python", "-m", "canhacker"],
        "disabled": false
      }
    }
  }
}
```

## Tools (39)

Every tool returns the envelope `{"ok": true, ...}` or
`{"ok": false, "error": ..., "error_type": ...}`.

### Device (12)

| Tool | Purpose |
|------|---------|
| `device_connect` | Open the COM port, read identity (V/VS/VH); applies saved gateway/filter config |
| `device_disconnect` | Close the session |
| `device_status` | Session state, identity, per-channel states |
| `device_registration` | Read the device-side registration label/pass (L/P, probe-discovered; null when silent) |
| `channel_configure` | Speed / FD speed / terminator — **before** open (latch rule) |
| `channel_open` | Open a channel (`listen=True` for silent mode) |
| `channel_close` | Close a channel; config commands work again |
| `can_send` | Transmit one frame (11/29-bit, data, RTR, CAN-FD `fd`/`brs`) |
| `can_receive` | Next received frame, or null when quiet |
| `capture` | Ring-buffer capture for N seconds; per-channel rate + bus-load estimates, optional aggregate (unique messages + changed-byte mask), filtering and trace save |
| `bus_stats` | Per-channel RX/TX/error counters for the session |
| `selftest` | CH1->CH2 loopback check with diagnostics |

### Transmit (3)

| Tool | Purpose |
|------|---------|
| `transmit_start` | Periodic TX task (period, count; `count=0` = unlimited; `fd`/`brs` for CAN-FD) |
| `transmit_status` | Running tasks + progress |
| `transmit_stop` | Stop the TX thread; progress stays readable via `transmit_status` |

### Bomber (4)

| Tool | Purpose |
|------|---------|
| `bomber_sweep` | Synchronous ID sweep: patterns, step, direction, optional CRC byte (xor8/sum8); FOUND = same-id RX within the window |
| `bomber_start` | Background sweep (one run at a time; watch it via `bomber_status`) |
| `bomber_status` | Progress / results of a background run |
| `bomber_stop` | Cancel a running sweep |

### Filters (4)

| Tool | Purpose |
|------|---------|
| `filter_configure` | Per-channel HW filters (id+mask, device slots 0-13) and ranges with exclusion |
| `filters_status` | Current per-channel filter combination (host model) |
| `filter_save` | Persist the filter set to JSON |
| `filter_load` | Load a filter set from JSON |

### Gateway (5)

| Tool | Purpose |
|------|---------|
| `gateway_configure` | Per-source-channel forwarding rules + HW/range filters (device `gR`/`gF`/`gf`/`gS`) |
| `gateway_control` | Toggle forwarding on a channel (`G<ch><s>[r]`) |
| `gateway_status` | Current gateway config |
| `gateway_save` | Persist to JSON (CBA parity) |
| `gateway_load` | Load from JSON |

### Firmware (1)

| Tool | Purpose |
|------|---------|
| `firmware_list` | Inventory `.fw`/`.fw2` packages with parsed `[Firmware]` headers (defaults to the vendor UBT tree) |

### Traces (3)

| Tool | Purpose |
|------|---------|
| `trace_read` | Read TEXT v2/v3 trace: header + paged rows |
| `trace_query` | Filter rows by ID / channel / time / text |
| `trace_write` | Write frame dicts to a TEXT v3 trace |

### DBC (7)

| Tool | Purpose |
|------|---------|
| `dbc_load` | Load a DBC into the registry (idempotent) |
| `dbc_unload` | Unload from the registry |
| `dbc_list` | List messages (paged) |
| `dbc_message` | One message with its full signal index |
| `dbc_decode` | Decode one frame (value tables resolved) |
| `dbc_decode_rows` | Decode trace rows against a DBC |
| `dbc_crc_template` | CRC templates: SAE J1850 / Tank 500 / Haval F7; byte 44/45 counter+checksum pair |

## Resources & prompts

Resources (read via `resources/read`):

| URI | Content |
|-----|---------|
| `device://info` | Session state + identity (JSON) |
| `protocol://spec` | Text-protocol quick reference |
| `trace://{+path}` | Raw trace file content |
| `dbc://{+path}` | Raw DBC file content |
| `filters://current` | Live filter set (JSON) |
| `gateway://current` | Live gateway config (JSON) |

Prompts (guided workflows): `capture_session`, `dbc_explore`,
`trace_analysis`, `bomber_sweep`, `firmware_upgrade`.

## Architecture

```
canhacker/
  models.py      frozen domain models (CanFrame, identity, speeds)
  protocol.py    text-protocol command builders (2021-12 spec)
  parser.py      response + RX frame line parser
  transport.py   Transport protocol, MockTransport, SerialTransport
  device.py      DeviceSession state machine (latch rule, RX queue, RLock)
  analyzer.py    capture ring buffer, message aggregator, bus stats
  filters.py     HW + range filter model (device slots, JSON)
  transmit.py    TxEngine: periodic tasks, loop control, fake clock
  bomber.py      declarative ID sweep engine + background runs
  gateway.py     gateway routing model (JSON persistence)
  crc.py         SAE J1850 CRC-8 + byte 44/45 counter templates
  firmware.py    .fw/.fw2 [Firmware] header parsing + tree scan
  selftest.py    CH1->CH2 loopback scenario
  traces.py      TEXT v2/v3 reader/writer, queries, .cmt
  dbc.py         DBC registry + decode service (cantools 46)
  harness.py     server state, error envelope, serializers
  resources.py   MCP resources (device/protocol/trace/dbc/filters/gateway)
  prompts.py     MCP prompts (capture/dbc/trace/bomber/firmware)
  tools_*.py     MCP tool families (7 files: device+transmit /
                 filters / bomber / gateway / firmware / traces / dbc)
  server.py      build_server + stdio entry point
```

Design notes:

- The device enforces a **latch rule**: configuration commands are
  ignored after `channel_open`; the session mirrors it so mistakes
  fail fast instead of vanishing.
- **Ack policy (fw 2.2.8.67, live):** config/TX commands
  (`S`/`O`/`C`/`G`/`F`/`f`/`t`...) answer with a lone CR; `U`
  answers with BEL; identity queries answer with text. The driver
  also tolerates the older bootloader dialect (VB_2020_11_10r:
  only `S`/`C` with `Y`, everything else silent) -- commands are
  split ack-required vs fire-and-forget so either stays in sync.
- **RX timestamps** are a device-wide ms counter wrapping at 60000
  (probe evidence in `docs/reference/device-session.md`); the
  session reconstructs them to a monotonic value.
- The TX engine thread shares the wire with tool calls: the session
  wraps send/receive/fire in an `RLock`; periodic timing starts after
  the actual send (no burst catch-up).
- COM8 is flaky mid-burst (dies and recovers); the transport
  tolerates death by reopening.
- Trace files round-trip **byte-stably** against the user's golden
  recordings (CarBUSAnalyzer layout preserved).

## Development

```bash
python -m pytest              # 375 tests (COM8 smoke skips w/o device)
python -m pytest --cov=canhacker --cov-report=term
python -m ruff check canhacker tests   # lint (dev extra)
python spikes/mcp_stdio_smoke.py   # raw stdio JSON-RPC smoke
```

Coverage gate: 80%+ (currently 96%).

Docs: `docs/reference/device-session.md` (live probe evidence),
`docs/reference/text-protocol-ru.txt` (protocol spec),
`docs/mcp.plan.md` (plan), `TODO.md` (task list).

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 LeXcite.
