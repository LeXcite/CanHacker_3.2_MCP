# Changelog

## Unreleased (post-publish scope close + BomberRun lock + idle watchdog)

User decisions 2026-12-17 closed the remaining backlog: flashing
stays with the native UBT utility (P6.6 dropped), the RE remnants
are dropped (the live text-protocol driver + the 2021-12 spec are
the final answer), the BomberRun internal lock is implemented
(cycle 43), and the MCP manages its own runtime lifecycle
(cycle 44). 375 tests, 96% coverage, ruff clean.

### Added

- Idle watchdog (`canhacker/idle.py`, cycle 44): the server exits
  itself after `CANHACKER_IDLE_TIMEOUT_S` (default 600 s) without
  a tool call -- background runs halt (MED-8 order), the device
  session closes, the process exits. Every tool call resets the
  idle window (`guard(state)` -> `ServerState.touch()`); a running
  transmit/bomber defers the exit. The next call respawns the
  server lazily (~1.2 s, verified live 2026-12-20).
- BomberRun internal lock: one `threading.Lock` guards
  `done`/`report`/`error`; `bomber_status` returns a consistent
  snapshot (free-threading-safe); the sweep worker publishes under
  the lock, the stop-join stays outside it (no deadlock).

### Changed

- MCP self-managed lifecycle (user decision 2026-12-20, supersedes
  the 2026-12-19 toggle model): `opencode.json` ships
  `"disabled": false` (committed default); the runtime switch lives
  in the MCP itself. The AI's device task launches the server,
  inactivity shuts it down automatically via the idle watchdog;
  OpenCode respawns it lazily on the next tool call. `disabled:
  true` remains a manual hard-off lever; idle locations still
  evict after ~1 h as a backstop.

### Decided (docs)

- Firmware flashing stays with the native UBT utility — no
  firmware_flash tool; `firmware_list` keeps its inventory role.
- RE tail closed: COM sniffing (P0.7/P1.3–P1.6), the CBA frame RE
  (P1.1, done to the point needed), the UBT RE (P1.2) and the .fw
  payload RE (P1.7; fw2 magic `PLKZGH` unresolved) are dropped —
  the binary-dialect question stays unresolved by decision; the RE
  record lives in device-session.md.
- MCP lifecycle (2026-12-20): the AI's device task launches the
  server, inactivity shuts it down (idle watchdog, default
  600 s); the runtime switch lives in the MCP itself, not in the
  config toggle.

## Unreleased (fw 2.2.8.67 live batch)

The user flashed the **app firmware 2.2.8.67** via UBT (V answers
`VG_23_11_2021`; the old `VB_2020_11_10r` was the **bootloader**).
The app speaks the full 2021-12 spec dialect: CR acks, BEL for U, RX
streams automatically. Four TDD cycles (26-29, commits
`26da70b..6e1b220`) fixed the live path; 319 tests, 95% coverage,
ruff clean. Live self-test passes 3/3; P3.9 capture+transmit
acceptance done via MCP tools only.

### Fixed

- **RX timestamp is 4-digit HEX** (`69DA` = 27100 ms): the parser was
  decimal-only and raised `ValueError` on the A-F digits, crashing
  the live RX path. (`parser.py` `_TS_RE` + `int(ts, 16)`; model
  docstring and test expectations reconciled.)
- **`SerialTransport.read()` flood cap**: the per-chunk +0.3 s quiet
  extension never returned under a continuous stream (gateway bounce
  ~5000 fps froze the session). Total drain is now capped by a
  `deadline` argument (or `start + timeout`); `_next_line` passes the
  session deadline through.
- **One-harvest final poll**: `_fire`/`fire_commands`/`_request`/
  `receive` allow the MED-7 deadline poll only on their first
  iteration, so an endless RX stream cannot make a drain loop
  harvest forever.
- **BEL terminates its own line**: fw 2.2.8.67 acks `U` with a lone
  BEL; when it merged with the next command's CR ack in one chunk the
  CR was swallowed as the BEL's terminator and the next `_request`
  timed out. `_split_first_line` now splits on CR/LF/BEL.
- **`run_loopback` forces both gateways off** before open: the device
  gateway state persists across port opens, and ON + physical
  loopback = ~5000 fps software feedback loop that drowns the echo.

### Added

- Live self-test acceptance (P3.7/P0.4): `passed=True sent=3
  matched=3 in 1.27s` on fw 2.2.8.67 with the CH1<->CH2 loopback
  cable.
- P3.9 capture+transmit acceptance via MCP tools only: periodic TX
  (0x1C8/CAFEF00D, 100 ms) -> capture 1.5 s -> 5 echoes on CH2 with
  parsed hex timestamps -> trace saved + read back (5 rows).
- Docs: `device-session.md` rounds 6-9 section (firmware flash, spec
  dialect, gateway bounce, response map), `tdd.md` cycles 26-29.

## Unreleased (post-0.2.0 review batch)

Full code review (code-reviewer agent) over the night-batch modules:
2 CRITICAL-free, 2 HIGH, 8 MEDIUM, 10 LOW findings — all fixed in
five TDD cycles (21-25, commits `97e0c63..f2d8b19`). 308 tests,
94% coverage, ruff clean.

### Fixed

- **HIGH-1:** `bus_stats(reset=True)` now returns the accumulated
  window and zeroes the counters afterwards (was: always zeros).
- **HIGH-2:** `gateway_configure` disables stale trailing filter
  slots when the set shrinks (`clear_slots`), matching the spec's
  "disable before reconfigure" rule.
- **MED-1:** `TxEngine.stop()` returns a confirmation bool, keeps
  the live-thread reference on join timeout, and resets the engine
  error (restartable after a COM death).
- **MED-2:** `BomberRun.status()` flips `finished` on the error path
  (the bomber_sweep prompt polls until then).
- **MED-3:** `filter_configure` omitted keys preserve the previous
  values (no silent hw-filter wipe); explicit `[]` clears a part.
- **MED-4:** `device_connect` reprograms the saved gateway/hw-filter
  config (`applied_commands`); `gateway_load`/`filter_load`
  reprogram a connected device instead of diverging silently.
- **MED-5:** `GUARDED_ERRORS` covers KeyError/TypeError/IndexError —
  the `{"ok": false}` envelope holds for junk dict input too.
- **MED-6:** bomber sweeps count arithmetically (`sweep_count`,
  O(1)); a full 29-bit sweep no longer materializes 33.5M ids.
- **MED-7:** `fire_commands` batches the whole burst into ONE write +
  one drain window (~55 ms instead of ~55 ms *per command*); sweep
  sends are write-only; `_next_line` keeps one opportunistic final
  read at the deadline so zero-window echoes are still caught.
- **MED-8:** `device_disconnect` halts TX/bomber threads and clears
  the state; `DeviceSession.close()` runs under the session lock.
- **LOW:** CRC room validation in `BomberConfig`; `GatewayFilter` is
  now an alias of `HwFilter` (one class, two domain names); firmware
  `data_size` excludes the `[Data]` separator; `firmware_scan`
  reports skipped corrupt packages instead of losing the listing;
  `register_prompts` drops its unused parameter; selftest rejects
  `repeat=0`; the aggregator key includes extended/rtr; the RX queue
  is a deque; `BomberRun.stop()` confirms thread death and
  `bomber_start` refuses to double-thread; stats snapshot/reset run
  under the session lock.

### Changed

- `device_connect` envelope gains `applied_commands`.
- `firmware_list` envelope gains `skipped` (path + error per corrupt
  package).
- Tooling: ruff adopted as the linter (dev extras); 142 lint fixes
  across the package (ECC refactor cycle `dc8a5a1`).

## Unreleased (consolidated review cycles 30-41)

Three review agents produced a consolidated plan; cycles 30-41
executed it TDD-first (`dd22c7e..9383f46`). 353 tests, 96%
coverage, ruff clean; live self-test 3/3 re-verified. Full cycle
table: `docs/releases/0.2.0/tdd.md`.

### Fixed

- **RX tail rot:** one malformed RX line used to tear a whole
  capture/tx/bomber run; the unified `_drain_lines` primitive
  drops-and-continues and counts junk in the channel error stats.
- **RX timestamp wrap:** the device counter is ms mod 60000 (one
  device-wide counter); the session reconstructs monotonic
  millisecond timestamps across wraps.
- **Concurrency lifecycle:** parallel `device_connect` is serialized
  by `state.lock`; a superseded TX thread exits via generation
  counter; `device_disconnect` keeps engine/run refs (status stays
  readable, a timed-out stop is finishable); `transmit_stop`
  confirms the join and reports the real post-stop state.
- **Bomber window:** stale bus traffic ahead of the echo no longer
  eats the whole detection window.
- **Selftest state sync:** `terminator=False` actively disables the
  device resistors; the stale-RX drain is bounded by the run budget;
  the saved gateway config follows the forced OFF.
- **Paging guard:** negative offset/limit error instead of silently
  slicing from the end of the collection.
- **Transport errors:** raw `serial.SerialException` becomes
  `TransportError` on open/reopen/write-retry/read.

### Added

- `device_registration` tool -- the probe-discovered L/P license
  values through MCP (39 tools total).
- FD seam: `DeviceSession.fd_speed_bps()`; `can_send` and
  `transmit_start` task specs forward `fd`/`brs`; the capture
  channel report exposes `fd_bitrate_bps`.
- Trace read cache (mtime+size key, bounded FIFO, invalidated on
  write).
- `tests/helpers.py` -- single fixture source for the test suite
  (identity table mirrors the live fw); `test_server.py` split into
  7 per-family files; CI workflow (`.github/workflows/ci.yml`).

### Changed

- One bus-load formula (`bus_load_percent(frames, bitrate)`) shared
  by the capture report and the tests.
- Filter stale-slot disabling absorbed into
  `device_filter_commands(clear_slots=)`.
- `__version__` single source (`canhacker/__init__.py` via
  setuptools dynamic).

## 0.2.0 (2026-12-16, night batch)

Completes the Phase 3/5/6/7 feature surface and the MCP polish layer
on top of the v0.1.0 skeleton. 38 tools, 6 resources, 5 prompts;
284 tests, 93% coverage.

### Added

- **Analyzer core (P3.1/P3.3/P3.6):** `analyzer.py` — CaptureBuffer
  ring (drop-oldest, per-channel demux), MessageAggregator (unique
  messages + changed-byte mask), BusStats (rate + bus-load);
  `capture` and `bus_stats` tools.
- **Channel filters (P3.2):** `filters.py` — HW id+mask filters
  (device slots 0-13/14-27) and ranges with exclusion, JSON
  persistence; `filter_configure` / `filters_status` / `filter_save`
  / `filter_load`; capture applies filters (`filtered_out`).
- **Loopback selftest + stress (P3.7/P3.8):** `selftest.py`
  CH1->CH2 scenario with diagnostics; 8000 fps throughput tests.
- **TX engine (P3.4/P3.5):** `transmit.py` TxEngine — periodic
  tasks, loop/count control (count=0 unlimited), fake-clock `tick`
  for tests + background thread; session RLock so the TX thread
  shares the wire; `transmit_start` / `transmit_status` /
  `transmit_stop`.
- **Bomber (P6.2):** `bomber.py` — declarative ID sweep (up/down +
  step, zeros/increment patterns, xor8/sum8 CRC byte), FOUND =
  same-id RX within the window; `bomber_sweep` (sync) +
  `bomber_start` / `bomber_status` / `bomber_stop` (background).
- **Gateway (P6.3/P6.4):** `gateway.py` — per-source-channel
  forwarding rules + HW/range filters, `gR`/`gF`/`gf`/`gS` device
  programming, JSON persistence; `gateway_configure` /
  `gateway_control` / `gateway_status` / `gateway_save` /
  `gateway_load`.
- **Firmware listing (P6.5):** `firmware.py` — `[Firmware]` header
  parsing + vendor-tree scan (13 packages); `firmware_list` tool.
- **CRC templates (P5.5):** `crc.py` — SAE J1850 CRC-8 (poly 0x1D,
  init 0xFF, xor-out 0xFF; check 0x4B verified against the RevEng
  catalogue), Tank 500 / Haval F7 family aliases, byte 44/45
  counter+checksum pair check; `dbc_crc_template` tool.
- **Resources (P7.2):** `device://info`, `protocol://spec`,
  `trace://{+path}`, `dbc://{+path}`, `filters://current`,
  `gateway://current`.
- **Prompts (P7.3):** `capture_session`, `dbc_explore`,
  `trace_analysis`, `bomber_sweep`, `firmware_upgrade`.

### Changed

- Session `send`/`receive`/`fire_commands` wrapped in an RLock
  (TX thread safety).
- Capture ring keeps the most recent `max_frames` and counts
  `dropped`; aggregate mode folds frames into unique messages.
- mcp 2.x API adopted for resources/prompts (async list/read/get;
  `{+path}` templates with lifted absolute-path security).

## 0.1.0 (2026-12-16)

- Domain models, text-protocol codec (2021-12 spec + probe
  discoveries), Mock/Serial transports, DeviceSession state machine
  (latch rule, ack/fire-and-forget split), TEXT v2/v3 trace
  reader/writer with byte-stable golden round-trips, DBC registry +
  decode over cantools 46, 18 MCP tools over the ok/fail envelope,
  stdio entry point, OpenCode registration.
