# Implementation Plan: canhacker MCP Server

## Overview

Build an MCP server (`canhacker`, stdio transport) for the OpenCode harness that
fully replaces the CarBUSAnalyzer desktop program, so the agent can drive the
CAN-Hacker 3.2 device autonomously: connect, configure channels, capture/analyze/
transmit CAN, run bombers, decode DBC (LIN is stretch scope — this device has only 2x CAN)
databases, manage traces, and update firmware. The device speaks a **custom
serial protocol over USB CDC** that is not yet documented anywhere — the single
biggest unknown is reverse engineering it from CarBUSAnalyzer.exe, UBT.exe and
the firmware payloads (Ghidra via REA), confirmed by live COM sniffing.

## Requirements Restatement

### Functional parity surface (CarBUSAnalyzer -> MCP)

| # | CarBUSAnalyzer feature | Source surface | MCP equivalent |
|---|---|---|---|
| 1 | Device discovery, connect/disconnect, COM port management | TdlgDeviceConfigure, TdlgDeviceInfo | `device_discover`, `device_connect`, `device_disconnect` |
| 2 | Device identity: serial, model (CH-105/407/4FD/723), firmware version, activated options | TdlgDeviceInfo, UBT | `device_info`, `option_activate` |
| 3 | Channel configuration: CAN1/CAN2 bitrates (10k-1M, incl. custom bitrate tables), sample point, aliases; LIN bitrate (2400-38400) | TFrameDeviceChannel, TdlgBitRate, TdlgBitRateLIN, TdlgDevChanSpeedInfo | `channel_configure`, `channel_speeds` |
| 4 | RX capture: continuous receive on CH1/CH2/LIN, frame stream with flags (29-bit, RTR, error, BRS...) | TframeReceive, TframeReceiveChannel, TfrmStream | `capture_start/stop/poll/clear` |
| 5 | Receive filters: HW filter (ID+mask), range filters incl. exclusion lists, per-channel filters | TfrmFilter, TdlgHWFilterEdit, TdlgRangeFilterEdit/Ex, TdlgFHProperties | `filter_configure` |
| 6 | Aggregator of unique messages + changed-byte highlight | cbFrameCounter, cbMarkChangedBytes | `frame_aggregate` |
| 7 | Receive statistics (frame counts, bus load, errors) | TfrmDetails | `receive_stats` |
| 8 | TX: single frame (extended ID, RTR flag, data), send acknowledgment toggle | TfrmTransmit, TdlMsgIdEdit, TdlgComment | `transmit_frame` |
| 9 | TX sequences: base-8/base-64 tasks, periodic send, loop control | TframeCANTasks, TframeBase8Tasks, TframeBase64Tasks | `transmit_sequence`, `transmit_control`, `transmit_status` |
| 10 | Gateway CH1<->CH2 with HW/range filters, rules saved to file | TdlgGatewayEdit | `gateway_configure`, `gateway_control` |
| 11 | Bombers: CAN/LIN ID sweep, data patterns, mixed-format channels, computed CRC, JS scripts | TfrmBruteForceCAN, TfrmBruteForceLIN | `bomber_start/stop/status`, `bomber_script` |
| 12 | (Stretch) LIN transmit (header + data, schedule) and LIN RX — device has NO LIN module | TFrameLINTransmit, TframeLINResponse | `lin_send` (stretch phase), capture via `capture_poll` |
| 13 | DBC / CANdb: load, messages/signals, factor/offset, value tables, multiplexed signals, Min/Max, float handling | TfrmDBCManager, TfrmDBCSignalViewer | `dbc_load`, `dbc_info`, `dbc_decode`, `dbc_signal_view` |
| 14 | CRC templates (Tank 500, Haval F7, byte 44/45 counters) | changelog 0.10.15/0.10.16 | `dbc_crc_template` |
| 15 | Trace save/load: native TEXT v2 format | canhacker.ru/can-trace-format | `trace_save`, `trace_load` |
| 16 | External trace import: CANwise (Marathon), Galileosky 7GIS v1/v2, Veki, 3-channel | changelog 0.10.13/0.10.30 | `trace_import` |
| 17 | Trace editing: row edit, comments, markers, decoded->raw move, sorting | TfrmTracer, TdlgTracerRow, TdlgMarker, TdlgTracerDelay | `trace_query`, `trace_edit` |
| 18 | Firmware update via UBT protocol, force-boot jumper XP1 | UBT/, CH-*.fw/.fw2 | `firmware_list`, `firmware_flash` |
| 19 | Option activation (LIN module, CAN-Coder keys) | manual ch. 14 | `option_activate` |
| 20 | Self-test (CH1->CH2 loopback) | manual, self-test procedure | `selftest_run` |
| 21 | CAN-Coder mode (KIA/Hyundai programming) | manual ch. 15 | dropped — device has no CAN-Coder; UBT/analyzer firmware only |

Not in scope: GUI/theme/localization, shareware registration, app update checks, CAN-Coder (no such firmware on this device), LIN module (stretch scope only — protocol layer stays device-agnostic),
CAN-FD (belongs to CH-OBD-FD / CH-P FDL2 devices — keep the codec
device-agnostic where cheap, but parity is scoped to CAN-Hacker 3.2).

## Architecture

```
canhacker/
  server.py            # MCP entry point (stdio), tool dispatch
  protocol/            # frame codec, serial protocol spec impl
    codec.py           # host<->device frame encode/decode
    serial_transport.py# pyserial wrapper, reconnect logic
  device/              # device session state machine, identity, options
  engine/
    capture.py         # RX capture engine, filters, aggregation
    transmit.py        # TX engine, sequences, RTR
    gateway.py         # CH1<->CH2 routing rules
    bomber.py          # ID sweep engine (+ script hooks)
    stats.py           # counters, bus load
  traces/
    text_v2.py         # native TEXT v2 reader/writer
    external.py        # CANwise / Galileosky / Veki / 3-channel parsers
    model.py           # unified trace row model
  dbc/                 # DBC load/decode (cantools or custom)
  firmware/            # UBT protocol, .fw/.fw2 header+payload
  tools/               # MCP tool definitions (one module per area)
  tests/               # pytest, mock transport
docs/
  mcp.plan.md          # this file
  protocol.md          # RE deliverable: serial protocol spec
  reference/           # existing extracts
TODO.md
```

## Implementation Phases

### Phase 0 — Environment & Discovery (Sprint 0)

Proceeding LIVE — the device is being connected now; both RE and sniffing are available.

1. **Plug the device in and identify the COM port.**
   - Action: connect CAN-Hacker 3.2 via USB; confirm STMicroelectronics VCP
     driver appears; note the COM port number.
   - Deliverable: COM port recorded in `docs/reference/device-session.md`.
   - Acceptance: Device Manager shows a new COM port on plug-in.
   - TDD: n/a (environment step).
2. **Read device identity and options via native app.**
   - Action: run CarBUSAnalyzer (or UBT) once; record serial number, firmware
     model (CH-105/407/4FD/723), firmware version, activated options
     (LIN module? CAN-Coder?).
   - Deliverable: identity record in `device-session.md`.
   - Acceptance: firmware model confirmed (options already known: CAN only, no LIN/CAN-Coder).
   - TDD: n/a.
3. **Verify self-test baseline manually.**
   - Action: loop CH1<->CH2 with the supplied cable, equal speeds, terminators
     ON; observe RX in native app.
   - Acceptance: TX frame from CH1 visible in CH2.
   - TDD: n/a.
4. **Protocol reconnaissance prep.**
   - Action: locate protocol-relevant routines in CarBUSAnalyzer.exe (string
     cross-references: COM handling, bitrate tables, "UBT", option keys);
     prepare Ghidra import plan via REA.
   - Deliverable: RE notes in `docs/protocol-notes.md`.
   - TDD: n/a.

### Phase 1 — Protocol Layer Spike (the critical path)

Reverse engineering the host<->device serial protocol. Primary targets via Ghidra
through REA: `vendor/carbus-analyzer/CarBUSAnalyzer.exe` (x64 FPC) and
`vendor/carbus-analyzer/UBT/UBT.exe` (32-bit FPC). Both approaches run in parallel since the device is connected now: live COM
sniffing via a COM proxy or USBPcap while the native app runs, and Ghidra/REA
RE of the binaries; firmware-side RE of the `.fw` `[Data]` payload (custom
compression — unknown) remains a fallback.

1. **RE the host protocol handler in CarBUSAnalyzer.exe.**
   - Locate serial open/configure calls, packet framing (start/end markers,
     length, checksum), command/opcode tables, frame packing for RX/TX.
   - Deliverable: command map + frame structure sketch.
   - Acceptance: at least connect handshake + RX frame + TX frame structures
     identified in decompiled code.
   - TDD: n/a (RE phase). Risk: HIGH (FPC binaries, no symbols).
2. **RE UBT.exe for bootloader/firmware protocol.**
   - Deliverable: firmware upload sequence documented (subset of main protocol
     or separate bootloader protocol).
   - Acceptance: .fw -> device upload flow reconstructible.
3. **Live COM sniffing validation.**
   - Action: while the device is connected, sniff the wire (COM proxy or
     USBPcap) running known operations in CarBUSAnalyzer; correlate with RE
     findings.
   - Deliverable: recorded byte samples per operation in
     `tests/samples/` (connect, identify, configure bitrate, RX frame, TX
     frame, error, stats, options read).
   - Acceptance: every sample byte-stream has a documented interpretation.
   - TDD: device-dependent (samples), but tests run offline from samples.
4. **Write the protocol spec.**
   - Deliverable: `docs/protocol.md` — frame format, opcodes, checksums,
     timing, error codes, device identification, firmware protocol.
   - Acceptance: a third party could implement a client from the doc alone.
5. **Implement the codec module (stack chosen in Phase 0/2 decision).**
   - `protocol/codec.py`: pure encode/decode of frames, no I/O.
   - Deliverable: codec + unit tests against every recorded sample (RED on
     missing opcodes -> GREEN as spec grows).
   - Acceptance: round-trip tests pass for all samples; 90%+ codec coverage.

### Phase 2 — Core Transport + Device Session

1. **Serial transport wrapper** (`protocol/serial_transport.py`).
   - pyserial-based; open/close, read/write with timeouts, reconnect with
     backoff; injectable for tests (MockTransport).
   - TDD: device-independent via mock; integration test on real device.
   - Acceptance: unexpected disconnect/reconnect handled without crash
     (cf. changelog 0.10.4 transport robustness).
2. **Device session state machine** (`device/session.py`).
   - States: disconnected -> discovering -> connected -> identified -> configured.
   - Identity read: serial number, model, firmware version, options.
   - TDD: mock transport replays recorded sessions.
3. **Error model.**
   - Typed errors: PortBusy, DeviceNotFound, BadChecksum, UnknownOpcode,
     Timeout, NotConnected, OptionMissing. Mapped to MCP tool error results.
   - TDD: one test per error path.
4. **Acceptance (device-dependent):** connect, identify, disconnect round-trip
   works on the real device; `device_info` returns serial + model.

### Phase 3 — Analyzer Core

1. **RX capture engine** (`engine/capture.py`).
   - Ring buffer of frames; channel demux; flag decoding (29-bit, RTR,
     error, BRS); timestamps from device clock.
   - TDD: mock transport feeds synthetic frame streams; no device needed.
2. **Filters** (`engine/filters.py`).
   - HW filter (ID + mask), range filters with exclusion, per-channel filters;
     filter set serialized to/from JSON (parity: filters saved to file).
   - TDD: pure functions, fully device-independent.
3. **TX engine** (`engine/transmit.py`).
   - Single frame (ext ID, RTR, data), task sequences with period/loop/count,
     send-acknowledgment toggle, ALS (arbitration lost) retry per device
     firmware.
   - TDD: mock transport records TX bytes; period timing asserted with fake
     clock.
4. **Statistics** (`engine/stats.py`).
   - Per-channel counters: RX/TX frames, errors, bus load estimation.
5. **Self-test** (`selftest_run`).
   - CH1<->CH2 loopback scenario; pass/fail with diagnostics (terminators,
     bitrate mismatch).
   - TDD: mock; device acceptance: real loopback cable test passes.
6. **Acceptance:** capture+transmit against mock transport at 4000/8000 fps
   workload without buffer loss (throughput stress test).

### Phase 4 — Traces

1. **Unified trace row model** (`traces/model.py`).
   - Fields: timestamp, channel, flags, ID, DLC, data, CRC (LIN), comment,
     markers. Immutable rows.
2. **TEXT v2 reader/writer** (`traces/text_v2.py`).
   - Exact header format `@ TEXT @ 2 @ ...`, device line `# ... #`,
     TAB-separated rows; time format `s,ms` (comma).
   - TDD: golden-file round-trip tests (write->read->write identity); fully
     device-independent.
3. **External format parsers** (`traces/external.py`).
   - CANwise (Marathon), Galileosky 7GIS v1/v2, Veki, 3-channel traces.
   - Sample files needed — request from user or extract from vendor tree;
     RE of CarBUSAnalyzer parsers via Ghidra if samples unavailable.
   - TDD: parse sample files -> unified model; device-independent.
4. **Trace query/edit operations.**
   - Filter rows by ID/channel/time/text; edit row data; set comments; add
     markers; move decoded->raw; sort.
   - TDD: pure operations on in-memory traces.
5. **Acceptance:** a real recorded trace loads, decodes with DBC (Phase 5),
   saves back as TEXT v2 and re-loads identically.

### Phase 5 — DBC Decoding

Recommendation: **cantools** (Python) over a custom parser — mature DBC
parsing (factor/offset, multiplexing, value tables, named signals) is the
single biggest reuse win. Custom code only for CarBUSAnalyzer-specific bits:
CRC templates (Tank 500, Haval F7 id 0x137), byte 44/45 counter templates,
multiplexed-value editing quirks.

1. **Decision spike:** cantools vs custom; verify cantools handles the user's
   real DBC files (multiplexed, float factor, value tables). 1 day.
2. **DBC registry** (`dbc/registry.py`).
   - Load/unload/list DBC files; message/signal index; resource `dbc://`.
3. **Decode service** (`dbc/decode.py`).
   - Frame -> physical values; value-table lookup with description; multiplexer
     handling; Min/Max validation.
   - TDD: fixture DBC files with all quirks; device-independent.
4. **Signal query tools.**
   - `dbc_signal_view` (browse a message's signals), `signal_decode` over
     trace rows (batch decode).
5. **CRC templates.**
   - Tank 500 / Haval F7 templates incl. byte 44/45 counters.
   - TDD: reference vectors from CarBUSAnalyzer behavior (changelog 0.10.15/16).
6. **Acceptance:** decode a known frame with a known DBC matches expected
   physical values incl. value-table descriptions.

### Phase 6 — Advanced Features

1. **Bomber engine decision** (JS scripting parity):
   - Option A: run scripts in the chosen host language's JS engine (Python:
     quickjs binding; TS: native V8). ChakraCore-specific quirks checked
     against ChakraCore.dll behaviour via RE.
   - Option B: declarative script model (sweep ranges + CRC formulas), JS
     only as escape hatch.
   - Recommendation: **Option B first** (covers 90% of use), JS engine as
     Phase 6.5 if scripts from the field are needed. Decision point for user.
2. **Bomber engine** (`engine/bomber.py`).
   - CAN/LIN ID sweep with direction, data patterns, mixed-format channels,
     computed CRC, progress events.
   - TDD: mock transport, synthetic ID space; device-independent.
3. **Gateway** (`engine/gateway.py`).
   - Routing rules CH1<->CH2 with HW/range filters; rules file save/load;
     start/stop.
4. **LIN support — STRETCH** (user device has NO LIN module; keep the protocol layer device-agnostic, move all LIN tools to a later stretch phase):
   - LIN bitrate config, schedule/header send (`lin_send`), LIN RX frames
     merged into capture; LIN bomber via the same engine.
5. **Firmware/UBT tools.**
   - Parse `.fw`/`.fw2` INI-like header (`[Firmware]` PkgVersion,
     Signature, Device, Index, Version, DeviceOptions, PkgOption) +
     `[Data]` payload; RE of the payload compression if flashing needs it.
   - `firmware_list` (scan vendor tree), `firmware_flash` (UBT protocol,
     bootloader mode, XP1 force-boot instructions surfaced in tool output).
6. **Option activation.**
   - Key entry -> `option_activate`; re-read options.
7. **Acceptance:** firmware flash + boot cycle completes on the real device;
   bomber sweep finds a known ID on the bus.

### Phase 7 — MCP Polish & Packaging

1. **Tool schemas** — typed JSON schemas for all tools (pydantic), docstrings
   as tool descriptions, consistent error shape `{success, data, error}`.
2. **Resources** — `trace://`, `dbc://`, `protocol://spec`, `device://info`.
3. **Prompts** — capture_session, dbc_explore, trace_analysis, bomber_sweep,
   firmware_upgrade.
4. **OpenCode registration snippet** — opencode.json MCP server entry.
5. **Docs** — README (EN), tool reference auto-generated from schemas.
6. **Coverage gate** — 80%+ overall, RED/GREEN checkpoints per phase, TDD
   evidence report.
7. **Acceptance:** agent session can complete an end-to-end journey
   (connect -> configure -> capture -> decode -> trace save) driven only by MCP
   tools.

## MCP Tool Surface

### Tools (39)

| Category | Tool | Maps to | TDD mode |
|---|---|---|---|
| Device | `device_discover` | COM port scan (TdlgDeviceConfigure) | mock |
| Device | `device_connect` | connect + identify | mock + device |
| Device | `device_disconnect` | disconnect | mock |
| Device | `device_info` | TdlgDeviceInfo (serial, model, FW, options) | mock + device |
| Device | `option_activate` | activation keys (LIN, CAN-Coder) | mock + device |
| Channels | `channel_configure` | TFrameDeviceChannel, TdlgBitRate(+LIN), aliases | mock + device |
| Channels | `channel_speeds` | TdlgBitRate presets, sample point, custom rates | mock |
| RX | `capture_start` | TframeReceive per channel | mock + device |
| RX | `capture_stop` | stop capture | mock |
| RX | `capture_poll` | batch frame fetch (cursor, filter, channel) | mock |
| RX | `capture_clear` | buffer/counter reset | mock |
| RX | `receive_stats` | TfrmDetails counters | mock |
| RX | `filter_configure` | TfrmFilter, HW/range filters | pure |
| RX | `frame_aggregate` | aggregator of unique messages + byte-diff | pure |
| TX | `transmit_frame` | TfrmTransmit single (ext ID, RTR, ack) | mock |
| TX | `transmit_sequence` | TframeCANTasks (base 8/64 tasks, period) | mock |
| TX | `transmit_control` | start/stop/clear TX tasks | mock |
| TX | `transmit_status` | TX progress | mock |
| LIN (stretch) | `lin_send` | TFrameLINTransmit schedule/header+data | mock + device |
| Gateway | `gateway_configure` | TdlgGatewayEdit rules + filters, file persistence | pure |
| Gateway | `gateway_control` | gateway start/stop | mock + device |
| Bomber | `bomber_start` | TfrmBruteForceCAN/LIN sweep | mock |
| Bomber | `bomber_stop` | stop sweep | mock |
| Bomber | `bomber_status` | progress, found IDs | mock |
| Bomber | `bomber_script` | attach/validate JS script | mock |
| DBC | `dbc_load` | TfrmDBCManager load | pure |
| DBC | `dbc_info` | messages/signals/value tables | pure |
| DBC | `dbc_decode` | frame -> physical values | pure |
| DBC | `dbc_signal_view` | TfrmDBCSignalViewer browse | pure |
| DBC | `dbc_crc_template` | Tank 500 / Haval F7 / byte 44-45 CRC | pure |
| Traces | `trace_save` | capture -> TEXT v2 | pure |
| Traces | `trace_load` | TEXT v2 -> session | pure |
| Traces | `trace_import` | CANwise/Galileosky/Veki/3-ch | pure |
| Traces | `trace_query` | row filter/search | pure |
| Traces | `trace_edit` | row edit, comments, markers, decoded->raw | pure |
| Firmware | `firmware_list` | scan .fw/.fw2 tree | pure |
| Firmware | `firmware_flash` | UBT upload, force-boot guidance | mock + device |
| Self-test | `selftest_run` | CH1<->CH2 loopback | mock + device |
| Session | `session_status` | full session snapshot (device+engine) | mock |

### Resources

- `trace://{name}` — trace rows as JSON (queryable via tools first).
- `dbc://{name}` — loaded DBC message/signal map.
- `protocol://spec` — the reverse-engineered protocol doc.
- `device://info` — current device identity + options snapshot.

### Prompts

- `capture_session` — guided receive: configure filters -> start -> poll -> aggregate.
- `dbc_explore` — load DBC -> inspect signals -> decode sample frames.
- `trace_analysis` — load/import trace -> query -> decode -> summarize.
- `bomber_sweep` — configure ID sweep + CRC -> run -> report found IDs.
- `firmware_upgrade` — list firmware -> flash -> verify boot.

## Dependencies — Runtime: Python (DECIDED)

**Decision: Python 3.14.6** — pyserial + mcp SDK + cantools.
TypeScript/Node 26 was considered and rejected: serialport's native-addon
prebuild coverage on Node 26 is unproven (node-gyp fallback risk) and DBC
parsing would need a custom parser instead of cantools.

Runtime deps: `pyserial` (pure Python, zero build risk), `mcp` SDK,
`cantools` (DBC), `pydantic` (tool schemas), `pytest`; optional `quickjs`
only if open decision (e) picks a JS engine for bombers.

Data layout (proposed default, pending confirmation of the exact path):
`D:\Code\CanHackerData\` with `traces\`, `dbc\`, `protocol-samples\` —
kept separate from the repo. Firmware sources stay in
`vendor/carbus-analyzer/UBT/firmware files/`; recorded protocol samples live
in `tests/samples/` for TDD, raw captures in `CanHackerData\protocol-samples\`.

## Risks

| Level | Risk | Mitigation |
|---|---|---|
| **HIGH** | Unknown serial protocol — biggest unknown; FPC binaries without symbols | Ghidra via REA + live COM sniffing + firmware-side RE; Phase 1 is a spike with a hard deliverable (docs/protocol.md) before any feature work |
| **HIGH** | Device not currently connected; COM driver state unknown | Sprint 0 user task: plug in, verify VCP driver, record identity/options |
| RESOLVED | LIN option — user device has NO LIN module and no CAN-Coder | LIN tools moved to a stretch phase; protocol layer stays device-agnostic; CAN-Coder dropped |
| **HIGH** | .fw `[Data]` payload compression unknown | Only needed for firmware flash; can ship `firmware_list` before decoding payload; UBT.exe RE as fallback |
| MEDIUM | Bomber JS parity with ChakraCore scripts | Declarative script model first; JS engine later (open decision) |
| MEDIUM | External trace formats (CANwise/Galileosky/Veki) need samples/RE | Ask user for sample files; Ghidra RE of parsers as fallback |
| MEDIUM | 4000/8000 fps throughput over CDC | Batch reads, buffered writer, stress test in Phase 3 acceptance |
| MEDIUM | DBC quirks (multiplexed editing, float factors, value tables) beyond cantools | Fixture-driven tests from changelog quirks list; custom layer on top |
| LOW | Shareware license/registration | Not needed for MCP server |
| LOW | CAN-FD devices (CH-OBD-FD, CH-P) | Codec kept device-agnostic where cheap; parity scoped to 3.2 |
| LOW | Firmware model mismatch (CH-105 vs 407 vs 4FD vs 723) | Identity read in Phase 0 fixes the target; bitrate tables per model |

## Estimated Complexity

**Overall: HIGH.** Rough sizing (relative, not calendar):

| Phase | Size | Notes |
|---|---|---|
| 0 — Discovery | S | user-dependent, days |
| 1 — Protocol spike | **XL** | the whole project hinges on it |
| 2 — Transport/session | M | straightforward after Phase 1 |
| 3 — Analyzer core | L | engine + throughput |
| 4 — Traces | M | mostly pure, well-specified format |
| 5 — DBC | M | cantools shrinks it |
| 6 — Advanced | L | bomber/gateway/firmware conditional |
| 7 — MCP polish | M | schemas, resources, docs |

Most phases are testable via TDD with a mock transport; only acceptance checks
and protocol validation need the physical device.

## Open Decisions

- **(a) Tech stack:** DECIDED — Python (pyserial + mcp SDK + cantools). TS/Node rejected (serialport prebuild risk on Node 26).
- **(b) Device options:** DECIDED — the user's CAN-Hacker 3.2 has ONLY 2x CAN; no LIN module, no CAN-Coder. LIN tools become stretch scope; CAN-Coder drops out.
- **(c) Data folder:** proposed default `D:\Code\CanHackerData\` (traces/, dbc/, protocol-samples/) — pending user confirmation of the exact path.
- **(d) Device availability:** DECIDED — the device is being connected now; Sprint 0 proceeds live (COM port, identity/options, protocol sniffing alongside Ghidra/REA RE).
- **(e) Bomber scripting:** declarative-only vs JS engine (Phase 6.1 decision).
- **(f) Sample trace files:** user-provided CANwise/Galileosky/Veki samples for Phase 4, or RE-only?

## Success Criteria

- [ ] Agent completes: connect -> identify -> configure -> capture -> filter ->
      aggregate -> DBC-decode -> trace save/reload — entirely via MCP tools.
- [ ] `docs/protocol.md` covers connect, identify, channel config, RX, TX,
      error, stats, options, firmware.
- [ ] TEXT v2 round-trip is byte-stable on real traces.
- [ ] 80%+ test coverage; all phases have RED/GREEN evidence.
- [ ] OpenCode registration snippet verified with a live agent session.

WAITING FOR CONFIRMATION

---

## Amendments (2026-12-16, post-confirmation)

User confirmed the plan and resolved all open questions:

1. **Data folder = `D:\Code\CanHackerData\`** (traces/, dbc/,
   protocol-samples/ — created).
2. **Bomber scripting:** agent discretion -> declarative-first (P6.2);
   JS engine (quickjs) deferred to an optional Phase 6.5.
3. **Trace/DBC samples found** in the user's read-only archive
   `D:\Base\Legion\Tuning\Can\` (7x `.trc` TEXT **v3**, `.cmt`, `.dbc` x3,
   `.canx`, old CBA 0.7.21 tree) — golden files for P4/P5.
4. **Scope corrections from live findings:**
   - User traces are TEXT **v3** (header `@ TEXT @ 3 @ <32|64> @ 0 @ ...`),
     not v2 — P4 reader/writer must cover both (see AGENTS.md).
   - The device protocol IS short ASCII CRLF-terminated commands
     (`V`->`VB_2020_11_10r`, `S`->`Y`, `L`->label, `P`->pass) — the
     "framed binary protocol" risk is downgraded; P1 now enumerates the
     full command table via Ghidra/REA instead of decoding a frame format.
   - COM8 is flaky mid-burst (dies + recovers) — P2 transport needs
     robust reopen/re-handshake.
5. **Sacred rule added to acceptance:** the device stays fully working;
   firmware is not touched during development; probes are read-only.
6. **RE round 2 (2026-12-16, Ghidra CBA_EMA):** CBA host-side protocol
   stack decoded — class table (Device.Manager/Device.Binary/
   Proto.Device.Binary/Transport.Serial/Keys256.GY/Keys128.GY/
   Velthuis.XorShifts + device families CH_v3/CH_P/CH_OBD/CG), binary
   record wire format `[cmd,seq,a1,len]+payload`, Init cmd sequence
   (1,5,2,17,7) with key-table checksum + 512x0x60 key table, five device
   classes sharing frame dispatcher 0xaebb90. Device identity now fully
   read: serial `S0000000000000E89` (VS), `H01` (VH, no FD). Evidence:
   `docs/reference/device-session.md` (RE round 2). **Architecture lean:**
   own text-protocol driver on the 2021-12 spec; the CBA binary dialect
   stays silent on the live device — final call pending the power-cycle
   experiment (user).




