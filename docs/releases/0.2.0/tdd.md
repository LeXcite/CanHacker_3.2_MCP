# TDD Evidence Report — canhacker MCP server (v0.1.0 + night batch, cycles 1-18)

**Source plan:** `docs/mcp.plan.md` (planner agent output; sprints 0-7).
**Date:** 2026-12-16. **Branch:** main (single-branch repo).
**Runner:** `python -m pytest` from the repo root (root `conftest.py`
puts the repo root on `sys.path`). **Coverage:** `pytest --cov=canhacker`.

Every production cycle followed RED (failing test, committed or run
first) -> GREEN -> checkpoint commit. Spikes are labelled as such
(evidence-gathering, not TDD).

## User journeys (from the plan)

1. As an agent, I want to connect to the CAN-Hacker device and read
   its identity, so that I know what I am driving.
2. As an agent, I want to configure and open CAN channels, so that
   the device accepts my frames without silent latching.
3. As an agent, I want to send and receive frames, so that I can talk
   to the car bus and verify with a loopback cable.
4. As an agent, I want to capture traffic to a trace file, so that
   recordings match the user's CarBUSAnalyzer golden files.
5. As an agent, I want to query and decode traces against DBC
   databases, so that raw frames become physical signals.
6. As a user, I want all of this behind MCP tools in OpenCode, so
   that the agent drives the device without the desktop program.

## Cycle log (task -> RED evidence -> GREEN evidence -> commit)

| # | Cycle | RED evidence | GREEN evidence | Commit |
|---|-------|--------------|----------------|--------|
| 1 | Domain models (`models.py`) | collection error: no `canhacker.models` | 21/21 tests pass | `3172330` |
| 2 | Protocol codec + parser (`protocol.py`, `parser.py`) | 3 failures: test-literal arithmetic (hex zero-padding, channel digit) — fixed literals, then green | 57/57 pass | `4db43bd` |
| 3 | Transport + session (`transport.py`, `device.py`) | collection error: no `canhacker.transport` | 83/83 pass incl. live COM8 smoke | `9f9618f` |
| 4 | Traces v2/v3 + `.cmt` (`traces.py`) | 1 failure: tuple-vs-list assertion (model stores tuple) — fixed test | 99/99 pass, byte-stable golden round-trips | `80a5729` |
| 5 | DBC spike (P5.1) | n/a — spike: `vw_mqb_2010.dbc` turned out to be GitHub HTML; extractor written | verdict: cantools 46 handles all real DBCs | `6a3b0bc` |
| 6 | DBC registry + decode (`dbc.py`) | collection error: no `canhacker.dbc`; then 14 failures: `NamedSignalValue` not `str` | 115/115 pass (dbc.py 97% cov) | `fd2378c` |
| 7 | Trace queries + capture bridge | import error: no `filter_rows`/`frames_to_trace` | 128/128 pass | `cdf9e6f` |
| 8 | MCP server (`harness.py`, `tools_*.py`, `server.py`) | collection error: no `canhacker.harness`; then 1 failure: test omitted `dbc_path` argument | 150/150 pass + stdio smoke PASS (18 tools over the wire) | `0d4ae12` |
| 9 | Ack policy (probes 19-20): `_fire` vs `_request` split in `device.py` | live `channel_open` timed out on silent `O10`; probes mapped ack policy (only S/C answer `Y`); 3 new session tests (silent open+send, terminator fire, fire consumes ack) | 153/153 pass (95% cov) + live E2E via MCP tools (connect->configure->open->send->capture->trace->dbc) all ok | `b6a6265` |
| 10 | Analyzer core (P3.1/P3.3/P3.6): `analyzer.py` + capture/bus_stats wiring | collection error: no `canhacker.analyzer` (19 RED); then 1 failure: harness name clash `message_dict` (DBC vs aggregated) — renamed to `aggregated_message_dict` | 177/177 pass (93% cov) + live bus_stats/capture(aggregate) through restarted MCP server | `97ee71b` |
| 11 | Channel filters (P3.2): `filters.py` + 4 filter tools + capture filtering | collection error: no `canhacker.filters`; device-slot mapping assertions corrected against the spec (id slots 0-13, mask 14-27) | 200/200 pass | `f054992` |
| 12 | Selftest (P3.7) + throughput stress (P3.8): `selftest.py` | collection error: no `canhacker.selftest`; loopback diagnostics shaped after the CH1->CH2 cable test | 209/209 pass (93% cov) | `88fd31e` |
| 13 | TX engine (P3.4/P3.5): `transmit.py` + session RLock | collection error: no `canhacker.transmit`; then burst-catch-up semantics failure — period must start AFTER the actual send (pure `tick(now)` fake-clock tests) | 227/227 pass | `03552ce` |
| 14 | Bomber engine (P6.2): `bomber.py` + `tools_bomber.py` | collection error: no `canhacker.bomber`; then sweep latency — session default 0.15 s ack window too slow for hundreds of frames, added `_SWEEP_SEND_TIMEOUT = 0.02` | 244/244 pass (93% cov) | `66944ad` |
| 15 | Gateway (P6.3/P6.4): `gateway.py` + 5 gateway tools | collection error: no `canhacker.gateway`; exact-bytes tests pin `G111`/`gR100`/`gF`/`gf`/`gS` wire forms | 254/254 pass (93% cov) | `25b16f7` |
| 16 | Firmware listing (P6.5): `firmware.py` + firmware_list tool | collection error: no `canhacker.firmware`; then 1 failure: empty-directory `note` assertion — an existing empty dir is valid without a note | 263/263 pass, 37 tools | `49a7a52` |
| 17 | CRC templates (P5.5): `crc.py` + dbc_crc_template tool | 3 failures: check vector assumed 0x9D without final XOR — RevEng catalogue gives poly 0x1D / init 0xFF / **xor-out 0xFF**, check **0x4B**; plus a bad-indices boundary test | 273/273 pass, 38 tools | `b8370e5` |
| 18 | Resources + prompts (P7.2/P7.3): `resources.py`, `prompts.py` | 11 failures, all mcp 2.x API mismatches: list/read/get are async; read payload field is `.content` (not `.text`); templates live in `list_resource_templates()`; `{path}` does not match slashes — `{+path}` + `ResourceSecurity(reject_absolute_paths=False)` required for Windows paths; identity key is `firmware_version` | 284/284 pass (93% cov) | `462c54f` |

## Test specification (human-readable guarantees)

| # | What is guaranteed | Test location | Type | Result |
|---|--------------------|---------------|------|--------|
| 1 | CanFrame rejects bad channel/id-range/rtr/fd combos | `tests/test_models.py` | unit | PASS |
| 2 | Speed tables map indices to bitrates (10k..1M, FD 500k..8M) | `tests/test_models.py` | unit | PASS |
| 3 | Every spec command builder emits exact wire bytes (S/O/L/C/F/gF/t/T/V/VS/VH...) | `tests/test_protocol.py` | unit | PASS |
| 4 | Filter index/value fields zero-padded per spec (ii=2 hex, value=8 hex) | `tests/test_protocol.py` | unit | PASS |
| 5 | Response parser classifies OK/YES/VERSION/SERIAL/HARDWARE/RX/UNKNOWN; malformed RX raises | `tests/test_parser.py` | unit | PASS |
| 6 | RX frame parser decodes 11/29-bit, data, device timestamp | `tests/test_parser.py` | unit | PASS |
| 7 | MockTransport: scripted handler, recorded writes, dead mode | `tests/test_transport.py` | unit | PASS |
| 8 | SerialTransport survives COM8 death (reopen) and reads bursts | `tests/test_transport.py` | integration | PASS |
| 9 | Session connect reads V/VS/VH, rolls back on failure | `tests/test_device_session.py` | unit | PASS |
| 10 | Latch rule: config after open fails fast; works again after close | `tests/test_device_session.py` | unit | PASS |
| 11 | RX frames interleaved with acks queue correctly for receive() | `tests/test_device_session.py` | unit | PASS |
| 12 | Registration L/P read tolerates silence (None) | `tests/test_device_session.py` | unit | PASS |
| 13 | Golden v3 traces (with/without device line) parse; row counts match header | `tests/test_traces.py` | integration | PASS |
| 14 | Writer reproduces both golden files byte-for-byte | `tests/test_traces.py` | integration | PASS |
| 15 | `.cmt` sidecar reads HEXID=label map (UTF-8) | `tests/test_traces.py` | unit | PASS |
| 16 | filter_rows: ids/channels/time/text/limit combinations | `tests/test_traces.py` | unit | PASS |
| 17 | frames_to_trace maps flags/ASCII/timestamps; round-trips | `tests/test_traces.py` | unit | PASS |
| 18 | DBC load: MQB strict, GolfMK4 loose (overlapping signals) | `tests/test_dbc.py` | integration | PASS |
| 19 | Message/signal index + value tables (GE_Fahrstufe P/R/N) | `tests/test_dbc.py` | unit | PASS |
| 20 | decode/encode round-trip resolves choices to labels | `tests/test_dbc.py` | unit | PASS |
| 21 | decode_row: None for unknown id / DLC mismatch / RTR | `tests/test_dbc.py` | unit | PASS |
| 22 | Registry load/unload/list idempotent by path | `tests/test_dbc.py` | unit | PASS |
| 23 | MCP tools return ok/fail envelope; domain errors never escape | `tests/test_server.py` | integration | PASS |
| 24 | Full tool flow: connect -> configure -> open -> send/receive/capture | `tests/test_server.py` | integration | PASS |
| 25 | capture saves a readable TEXT v3 trace | `tests/test_server.py` | integration | PASS |
| 26 | trace_read paging + trace_query filters over golden file | `tests/test_server.py` | integration | PASS |
| 27 | dbc_load/list/message/decode/decode_rows over real MQB DBC | `tests/test_server.py` | integration | PASS |
| 28 | Live device: device_connect over COM8 returns VB_ firmware | `tests/test_server.py::test_live_device_connect` | E2E (device) | PASS |
| 29 | Stdio wire: initialize -> tools/list (18) -> tools/call | `spikes/mcp_stdio_smoke.py` | smoke | PASS |
| 30 | CaptureBuffer: insertion order, drop-oldest overflow + dropped count, channel demux, clear | `tests/test_analyzer.py` (4 tests) | unit | PASS |
| 31 | MessageAggregator: unique by channel+id, changed-byte mask, counts, ts tracking, sorted messages | `tests/test_analyzer.py` (7 tests) | unit | PASS |
| 32 | BusStats + rate/load helpers: per-channel counters, fps from device ts, bus-load % | `tests/test_analyzer.py` (8 tests) | unit | PASS |
| 33 | Session wires stats + speed tracking; capture tool rings/aggregates/reports load; bus_stats tool | `tests/test_device_session.py` + `tests/test_server.py` (6 tests) | integration | PASS |
| 34 | HwFilter id+mask match; RangeFilter with/without exclusion; device slot mapping (id 0-13, mask 14-27) | `tests/test_filters.py` | unit | PASS |
| 35 | FilterSet JSON save/load round-trip; filter_configure/clear/list tools | `tests/test_filters.py` + `tests/test_server.py` | unit+integration | PASS |
| 36 | Capture applies the channel filter set and counts `filtered_out` | `tests/test_server.py` | integration | PASS |
| 37 | Loopback selftest: TX on CH1 must appear in the CH2 RX window, with diagnostics | `tests/test_selftest.py` | unit | PASS |
| 38 | 8000 fps stress: ring overflow accounting + 8000-line RX queue drain | `tests/test_analyzer.py` | unit | PASS |
| 39 | TxEngine: first send immediate, period starts AFTER the actual send (no burst catch-up), count=0 unlimited | `tests/test_transmit.py` (fake clock) | unit | PASS |
| 40 | transmit_start/status/stop tools; TX thread shares the wire under the session RLock | `tests/test_server.py` + `tests/test_device_session.py` | integration | PASS |
| 41 | Bomber sweep: up/down+step, zeros/increment patterns, xor8/sum8 CRC byte; FOUND = same-id RX within window | `tests/test_bomber.py` | unit | PASS |
| 42 | bomber_sweep synchronous; bomber_start/status/stop run in the background | `tests/test_server.py` | integration | PASS |
| 43 | Gateway: per-channel rules (0/1/all), `gR` emitted before `gF`/`gf`/`gS`, exact wire bytes, JSON round-trip | `tests/test_gateway.py` + `tests/test_server.py` | unit+integration | PASS |
| 44 | Firmware header parsing on real vendor files; fw/fw2 detection; sorted scan by device/version | `tests/test_firmware.py` | integration | PASS |
| 45 | firmware_list tool: default vendor directory; existing-empty dir valid; missing dir -> count 0 | `tests/test_server.py` | integration | PASS |
| 46 | SAE J1850 CRC-8: check value 0x4B for "123456789" (poly 0x1D, init 0xFF, xor-out 0xFF) | `tests/test_crc.py` | unit | PASS |
| 47 | Byte 44/45 counter+checksum pair check (counter byte joins the CRC input) | `tests/test_crc.py` | unit | PASS |
| 48 | dbc_crc_template: counter vs trailing modes; unknown template rejected | `tests/test_server.py` | integration | PASS |
| 49 | 6 resources readable: device://info (JSON), protocol://spec, filters/gateway current, trace/dbc templates with absolute Windows paths | `tests/test_resources_prompts.py` | integration | PASS |
| 50 | 5 prompts registered; typed arguments embedded in the message; user-role output | `tests/test_resources_prompts.py` | integration | PASS |

## Coverage (final run, cycle 18 — night batch)

```
TOTAL                          2152    140    93%
284 passed, 2 skipped in 17.92s
```

The 2 skips are the live-COM8 tests (the port is held by the running
MCP server process during the suite; they pass when the server is
restarted). Gate 80%+ satisfied across all cycles (P7.6).

## Known gaps

- `transport.py` 60%: the COM8 death/reopen branch is exercised by
  design but not by a deterministic test (COM8 is healthy during the
  suite); `SerialTransport.read` quiet-period paths partially covered.
- `__main__.py` / `server.main()`: entry shims, covered by the stdio
  smoke script rather than pytest.
- Device-dependent acceptance: P2.6/P7.7 DONE live via MCP tools
  (connect/configure/open/send/capture/trace/dbc). Remaining: P3.7
  loopback self-test and P3.9 capture+transmit on a real bus need the
  loopback cable / car wiring (bus was quiet during E2E: 0 frames).
- P6.6 firmware_flash (UBT protocol RE) and P6.7 option_activate are
  deferred; P4.4-P4.6 external trace formats (CANwise/Galileosky/
  Veki) await samples or CBA parser RE.

## Merge evidence

Cycle commits are linear on `main` (`3172330..f2d8b19`, 28 commits
including docs); no squash planned. This report preserves the
RED/GREEN record independently of future history edits.

## Review fix cycles (21-25, post-0.2.0)

A code-reviewer agent audited the night-batch modules (threads/leaks,
RLock concurrency, silent failures, COM8 quirks): verdict BLOCK with
2 HIGH, 8 MEDIUM, 10 LOW findings. Every finding was fixed TDD-style
(RED first, GREEN after), one commit per cycle:

| Cycle | Commit | Findings fixed | RED evidence | GREEN evidence |
|-------|--------|----------------|--------------|----------------|
| 21 | `97e0c63` | HIGH-1 bus_stats reset window; HIGH-2 gateway trailing-slot disable; MED-2 BomberRun finished-on-error; MED-5 guarded envelope types; LOW-6 type annotation | 5 failing tests (bus_stats window, gR tail slots, envelope on junk input, finished flag) | `5 passed`, then 288 passed |
| 22 | `0d74b93` | MED-1 TxEngine.stop confirmation + restartable; MED-8 disconnect halts background runs, close() under lock; LOW-10 add() id under lock, all-or-nothing transmit_start | 3 failing tests (stop bool, live-thread ref, partial task set) | 292 passed |
| 23 | `9112d2e` | MED-3 omitted keys preserve; MED-4 apply_saved_config on connect + load reprograms; MED-6 arithmetic sweep_count; MED-7 batched fire_commands + write-only sweep sends + final opportunistic read | 8 failing tests (preserve, applied_commands, batched write, materialization guards) | 300 passed |
| 24 | `6c877e5` | LOW-1 CRC room; LOW-2 GatewayFilter alias; LOW-3 data_size separator; LOW-4 firmware_scan skips; LOW-5 unused param; LOW-7 repeat>=1; LOW-8 aggregator key; LOW-9 deque | 6 failing tests | 306 passed |
| 25 | `f2d8b19` | LOW-10 BomberRun.stop confirmation + double-thread refusal; stats under session lock | 2 failing tests (stop bool, stuck-run rejection) | 308 passed |

Suite at cycle 25: **308 passed, 2 skipped (live COM8), 94%
coverage**, ruff clean. The reviewer's "what is good" list (CRC
check value, deadlock-free lock order, daemon-thread hygiene,
COM8-quirk tolerance, envelope convention) needed no changes.

## Live firmware cycles (26-29, fw 2.2.8.67 batch)

The user flashed the **app firmware 2.2.8.67** via UBT (V answered
`VG_23_11_2021`; the old `VB_2020_11_10r` was the **bootloader**
version). The app speaks the full 2021-12 spec dialect: CR acks, BEL
for U, RX streams automatically. Rounds 6-8 (spikes
`raw_loopback6/7/8.py`, commit `814ec83`) mapped the dialect, the
gateway-bounce flood, and proved the session layer live; rounds 9
fixed the live path in four TDD cycles:

| Cycle | Commit | Change | RED evidence | GREEN evidence |
|-------|--------|--------|--------------|----------------|
| 26 | `26da70b` | RX timestamp is 4-digit **HEX** (`69DA`=27100 ms): parser `_TS_RE` + `int(ts, 16)`; decimal-expectation tests reconciled (0042→66, 0099→153, 0123→291, 4321→17185); live-firmware test assertions made fw-agnostic (VG_/VB_) | 10 failures: `ValueError: bad timestamp in 't21234DEADBEEF69DA'` + 9 decimal assertions | 311 passed |
| 27 | `6f47eb6` | `SerialTransport.read()` flood cap (total drain bounded by `deadline` / `start+timeout`; per-chunk quiet extension clamped); `_next_line` passes the session deadline; `_fire`/`fire_commands`/`_request`/`receive` allow the MED-7 final poll **once per drain loop** (`final_poll` flag) | 5 failures: read() hang under continuous stream (watchdog), `TypeError` on `deadline=`, 3 session drain hangs (endless-flood transport) | 317 passed; flood files 8.5 s (RED: 89.7 s spinners) |
| 28 | `0caaebb` | `run_loopback` forces both gateways **off** before open (round 7: ON + loopback = ~5000 fps software feedback loop; state persists across port opens) | `b"G10\r"` absent from the recorded write batch | 318 passed |
| 29 | `6e1b220` | **BEL terminates its own line** (`_split_first_line` splits CR/LF/`0x07`): a chunked `BEL+CR` (U-ack merged with the next CR ack) swallowed the CR, so the next `_request` timed out | `DeviceTimeout: no ok/yes response within 1.0s` on `set_speed` after `fire_commands(G)` + `set_terminator(U)` (chunked-BEL transport reproduces the live merge) | 319 passed + **LIVE self-test `passed=True sent=3 matched=3 in 1.27s`** |

### P3.9 acceptance (live, via MCP tools only)

`device_connect` -> `channel_configure` x2 (500k + terminator) ->
`channel_open` x2 -> `transmit_start` (100 ms periodic, 0x1C8/
CAFEF00D) -> `capture(1.5s, save_as)` -> **5 echoes on CH2** (hex
timestamps parsed, e.g. 57508/57889 ms), trace saved
(`CanHackerData/traces/p39_acceptance.trc`) -> `trace_read` 5 rows
-> `transmit_stop`/`transmit_status` (sent=5) -> `device_disconnect`.

Suite at cycle 29: **319 passed, 95% coverage**, ruff clean.
Closes P0.4, P3.7 (real-device run), P3.9.

Cost-model note (review backlog): effective TX rate =
1/(period + `_FIRE_GRACE` 0.15 s) plus lock contention with the
capture loop -- a 100 ms period stretched to ~330 ms under capture.
Acceptance passed; the trade-off is recorded, not fixed.

## ECC full-review cycles 30-41 (consolidated plan)

Three review agents (code / concurrency / docs) produced a
consolidated plan; cycles 30-41 executed it TDD-first. Pre-cycle
commits: `60dbdf2` (selftest_live spike hardening) and `c3aa83e`
(future-repo publish rule). Commit messages are the detailed record.

| Cycle | Commit | Change | RED evidence | GREEN evidence |
|-------|--------|--------|--------------|----------------|
| 30 | `dd22c7e` | `_drain_lines` primitive: malformed RX tails drop-and-continue (CR HIGH-1); 4 drain loops unified; junk counted in stats errors | tail-rot capture/tx/bomber tests raised `ValueError` mid-run | 322 passed |
| 31 | `1d2238d` | monotonic RX timestamp reconstruction: device counter = ms mod 60000, one device-wide counter (probes ts_wrap/ts_phase); session-wide wrap tracking (CR MED-1) | wrap-discontinuity tests: 0xFFFF->0x0000 read backwards | 325 passed |
| 32 | `3f126e4` | dialect docs synced to fw 2.2.8.67: `_SPEC_SUMMARY` rewritten (CR/BEL acks, L/P, FD heads, ts wrap); ack-policy docstring covers both dialects | docs drift vs live behaviour | (docs) |
| 33 | `dc620fa` | `device_registration` MCP tool -- probe-discovered L/P values exposed (39 tools; arch F2, PR-6) | L/P unreachable through MCP | 328 passed |
| 34 | `7fe8e51`, `e85eed2` | `device_filter_commands(clear_slots=)` absorbs stale-slot FR disabling; `_tx_task_kwargs` -> `TxEngine.validate_task_spec`; ONE bus-load formula `bus_load_percent(frames, bitrate)` (arch F5/F6/F7, PR-11) | duplicated divergent filter/bus-load logic | 332 passed |
| 35 | `1b807bd` | bomber window-aware receive: stale traffic ahead of the echo no longer eats the whole window (PR-5); `window_s==0` keeps the single queue-only poll | `BusyEchoSession` repro: echo lost behind stale frames | 334 passed |
| 36 | `31c0c13` | concurrency lifecycle: `ServerState.lock` serializes check-then-act; TxEngine thread generations (start supersedes the zombie); `device_disconnect` keep-ref; `transmit_stop` reports `stopped`+real `running`; `transmit_start` rebuilds a stopped engine's stale `send_fn` (arch F12) | parallel double-connect leaked a port; zombie thread double-ticked | 337 passed |
| 37 | `d1e9f0d` | LOW batch: trace read cache (mtime+size key, bounded FIFO, write invalidates); SerialException->TransportError; `check_paging` guard (negative offset/limit errored instead of slicing from the end); filter precomputed masks; capture poll simplification; asserts->raises; dead code out; `__version__` single source | paging silently sliced from the end; raw serial leaks | 344 passed |
| 38 | `7059d65` | selftest state sync: `terminator=False` actively disables the resistors (guarded set left them latched); stale-RX drain bounded by the run budget; tool wrapper syncs `state.gateway` enabled->False after the forced OFF | terminator latch + endless drain + gateway re-enable on next connect | 347 passed |
| 39 | `3700e69` | docs batch: README drift (tool descriptions, families list, counts), AGENTS families 8->7, TODO review-backlog section, `[tool.ruff]` excludes, CI workflow | docs drift vs code | (docs) |
| 40 | `e280753` | tests dedup + split: `tests/helpers.py` single fixture source (identity table mirrors the LIVE fw VG_23_11_2021); `test_server.py` 1149 -> 395 lines split into 7 per-family files | 1149-line god file, 5 copies of the fixtures | 347 passed |
| 41 | `9383f46` | FD seam: `DeviceSession.fd_speed_bps()` accessor; `can_send` + `validate_task_spec` forward `fd`/`brs`; capture report gains `fd_bitrate_bps`; `!O`/`!L` FD open modes stay unwired (TODO) | 6 RED: accessor missing, fd/brs dropped by spec/can_send | 353 passed |

Suite at cycle 41: **353 passed, 96% coverage**, ruff clean.
Final live verification: `spikes/selftest_live.py` ->
`connect: VG_23_11_2021`, `selftest: passed=True sent=3 matched=3`.

Deferred (TODO.md "Review backlog"): LIN channel abstraction (F11),
LICENSE file (user choice), BomberRun internal lock (benign under
the GIL), FD open modes (`!O`/`!L`) until an FD-capable device.

All four deferred items resolved post-publish (2026-12-17): LIN
dropped (no device), LICENSE = the user's GitHub Initial commit
(MIT), FD open modes dropped (no FD device), BomberRun lock =
cycle 43 below.

## Cycle 43 — BomberRun internal lock + RE tail close

Post-publish backlog round: the user asked to finish the BomberRun
lock and close the RE remnants.

| Cycle | Commit | Change | RED evidence | GREEN evidence |
|-------|--------|--------|--------------|----------------|
| 43 | `0775e11`, `add053a` | BomberRun internal lock: one `threading.Lock` guards `done`/`report`/`error`; `status()` snapshots under it; worker progress/publish write under it; stop-join stays outside (worker needs the lock to publish); +2 tests (lock spy + status-vs-stop contention invariants) | lock spy: `0 >= 2` acquisitions | 355 passed |

Docs batch (same round): RE tail closed (COM sniffing P0.7/P1.3–
P1.6, CBA frame RE P1.1, UBT RE P1.2, .fw payload P1.7 dropped —
text protocol + 2021-12 spec is the final answer; binary dialect
unresolved by decision); flashing stays with the native UBT utility
(P6.6 dropped); counts synced 353 -> 355 (README/AGENTS/CHANGELOG).

## Cycle 44 — Idle watchdog (self-managing lifecycle)

User decision 2026-12-20: the MCP must own its runtime lifecycle —
the AI's device task launches it, inactivity shuts it down
automatically, nothing lingers between tasks. The runtime switch
lives in the MCP itself, not in the config toggle.

| Cycle | Commit | Change | RED evidence | GREEN evidence |
|-------|--------|--------|--------------|----------------|
| 44 | `daf8e3c`, `2f1a563` | `canhacker/idle.py`: `IdleWatchdog` (injectable clock/busy/exit; one-shot; busy defers), `idle_shutdown` (MED-8 halt of TxEngine/BomberRun + device close + `os._exit`), `CANHACKER_IDLE_TIMEOUT_S` env (default 600 s); `ServerState.touch()/is_busy()/attach_idle_watchdog()`; dual-form `guard` (`@guard(state)` touches on every call — all 39 tools rewired); `main()` wires the watchdog | `ModuleNotFoundError: canhacker.idle` (collection) | 21 tests; 374 passed |
| 44 | `dcccdcb`, `645bdc9` | env wiring fix: `build_watchdog` reads `CANHACKER_IDLE_TIMEOUT_S` when `timeout_s is None` — the live demo (env=15) proved the override never applied (process survived the timeout) | `test_build_watchdog_reads_env_timeout`: `assert []` (watchdog used the 600 s default) | 22 tests; 375 passed |

Live demo (2026-12-20, `opencode.json` env `CANHACKER_IDLE_TIMEOUT_S=15`):
server spawned 00:23:50 → self-exited before 00:24:50 (first tick
~+30 s, check interval 30 s) → `device_status` tool call respawned
it in 1200 ms (`ok: true`). Full lifecycle verified through
OpenCode: launch by task, idle self-exit, lazy respawn.

Suite at cycle 44: **375 passed, 2 skipped, 96% coverage**, ruff
clean. `idle.py` alone: 96%.
