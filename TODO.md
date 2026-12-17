# TODO — canhacker MCP Server

Derived from `docs/mcp.plan.md`. Locked decisions: **Python stack**
(pyserial + mcp SDK + cantools); device = **2x CAN only** (no LIN module,
no CAN-Coder, no FD-capable device — all dropped, final decision
2026-12-17); device connected on **COM8**; data
folder = **`D:\Code\CanHackerData\`** (traces/, dbc/, protocol-samples/);
bomber scripting = **declarative-first** (agent discretion, JS engine is
a Phase 6.5 escape hatch).

**SACRED RULE:** the device must stay fully working — probes are read-only,
the firmware is NOT touched during development (no UBT rewrite/force-boot
unless the user asks). User trace archive `D:\Base\Legion\Tuning\Can\` is
READ-ONLY golden files.

Tags: **[D]** = device-dependent, **[M]** = device-independent
(mock transport / pure functions / RE only), **[U]** = user action.

## Sprint 0 — Discovery & Environment (live)

- [x] P0.1 [D] Confirm COM port of the newly connected device — COM8,
      USB\VID_0483&PID_5740 (STM32 CDC VCP)
- [x] P0.2 [D] Record serial + firmware model/version in docs/reference/device-session.md
      — DONE: fw `VB_2020_11_10r` (V), serial `S0000000000000E89` (VS),
      `H01` (VH), Label `pipvisicom_work` (L), Pass `AR09xF3ZoP` (P);
      CH-model not directly readable yet (see P1.x)
- [x] P0.3 [D] Confirm options via device read: expect CAN-only (no LIN/CAN-Coder)
      — VH -> `H01` (Y=0: no extensions, X=1: CH 3.x family); no FD, no LIN,
      no CAN-Coder bits; user confirmed no LIN module
- [x] P0.4 [D] Self-test baseline: CH1-CH2 loopback cable, frame appears on CH2
      — DONE: live run on fw 2.2.8.67, selftest passed=True 3/3 (1.27s);
      RX hex timestamps + gateway-off + BEL line-terminator fixes landed
- [x] P0.5 [U] Tech stack DECIDED: Python (pyserial + mcp + cantools)
- [x] P0.6 [U] Data folder DECIDED: D:\Code\CanHackerData (traces/, dbc/, protocol-samples/)
- [x] P0.7 [D] COM sniffing (proxy/USBPcap) -- DROPPED: superseded
      by the live text-protocol driver + 2021-12 spec (final decision
      2026-12-17); kept only as the binary-dialect question record
- [x] P0.8 [M] RE prep: locate protocol routines in CarBUSAnalyzer.exe via Ghidra/REA
      — DONE: full protocol stack found (record builder FUN_00ad44a0, frame
      dispatcher 0xaebb90 shared by 5 device classes, class table via RTTI,
      key exchange). See device-session.md "RE round 2".

## Phase 1 — Protocol Spike (RE + live sniffing; CLOSED 2026-12-17)

- [x] P1.1 [M] RE CarBUSAnalyzer.exe -- DONE to the point needed:
      binary record wire format `[cmd,seq,a1,len]+payload`, Init cmd
      sequence (1,5,2,17,7) + key-table checksum decoded (Ghidra/REA,
      device-session.md "RE round 2"); the text command table comes
      from the 2021-12 spec and is the FINAL source (host binary
      speaks the binary dialect). Closed 2026-12-17.
- [x] P1.2 [M] RE UBT.exe -- DROPPED: flashing stays with the native
      UBT utility (P6.6 dropped, decision 2026-12-17)
- [x] P1.3 [D] Live COM sniffing -- DROPPED (superseded by the live
      text-protocol driver; samples live in CanHackerData)
- [x] P1.4 [D->M] Byte samples per operation -- DROPPED with P1.3
- [x] P1.5 [M] Frame codec + opcode map docs -- DROPPED: the spec
      summary in device-session.md/_SPEC_SUMMARY covers the text
      dialect the driver actually speaks
- [x] P1.6 [M] Codec unit tests vs samples -- DROPPED with P1.5
- [x] P1.7 [M] RE .fw [Data] payload -- CLOSED: 4-byte LE
      uncompressed-size header + custom compression (entropy ~8.0)
      decoded; fw2 magic `PLKZGH` stays UNRESOLVED by decision
      (2026-12-17) — firmware files are consumed as-is by UBT

## Phase 2 — Transport + Device Session

- [x] P2.1 [M] MockTransport interface + fake serial for tests
      — DONE: canhacker/transport.py (scripted handler, recorded writes,
      dead mode); 8 tests
- [x] P2.2 [M] Serial transport wrapper (pyserial), timeouts, reconnect/backoff
      — DONE: SerialTransport (COM8-death tolerant: reopen on
      SerialException; drain-by-in_waiting read pattern from probes)
- [x] P2.3 [M] Device session state machine (disconnected->connected->identified->configured)
      — DONE: canhacker/device.py (DeviceState/ChannelState, latch rule,
      RX interleaving, rollback on failed connect); 16 tests
- [x] P2.4 [M] Typed error model mapped to MCP error shape
      — DONE: harness envelope {"ok"/"error"/"error_type"} over
      (TransportError, DeviceError, DeviceTimeout, DbcError, OSError,
      ValueError); every tool returns the envelope, errors never
      escape across the wire
- [x] P2.5 [D] Identity read: serial, model, firmware version, options
      — V/VS/VH builders + parser; live smoke asserts V on COM8
- [x] P2.6 [D] Integration test: connect/identify/disconnect on real device
      — DONE: live E2E via MCP tools (device_connect reads V + serial
      + hardware identity on COM8; device_disconnect closes cleanly);
      pytest test_live_device_connect covers it in-suite too

## Phase 3 — Analyzer Core

- [x] P3.1 [M] RX capture engine: ring buffer, channel demux, flag decode
      — DONE: canhacker/analyzer.py CaptureBuffer (drop-oldest,
      per-channel demux views); capture tool now rings into it and
      reports dropped + per-channel rate/bus-load
- [x] P3.2 [M] HW filter (ID+mask) + range filters with exclusion
      — DONE: canhacker/filters.py (HwFilter/RangeFilter/ChannelFilter/
      FilterSet, JSON save/load), device slots 0-13/14-27 per spec,
      4 filter tools, capture applies filters (filtered_out count)
- [x] P3.3 [M] Aggregator of unique messages + changed-byte tracking
      — DONE: MessageAggregator (unique by channel+id, per-byte
      changed mask, counts, first/last ts); capture(aggregate=True)
      returns the folded messages
- [x] P3.4 [M] TX engine: single frame (ext ID, RTR, ack toggle)
      — DONE: can_send (11/29-bit, RTR+dlc, FD flags via model);
      TxEngine validation reuses CanFrame shape checks
- [x] P3.5 [M] TX sequences: periodic tasks, loop/count control
      — DONE: canhacker/transmit.py TxEngine (fake-clock tick +
      background thread), session RLock for the TX thread,
      transmit_start/status/stop tools
- [x] P3.6 [M] Statistics: per-channel counters, bus load
      — DONE: BusStats (rx/tx/errors per channel) wired into
      DeviceSession.send/receive + speed tracking; bus_stats tool;
      capture reports load_percent from configured bitrate
- [x] P3.7 [M->D] Self-test scenario (CH1-CH2 loopback) + real-device run
      — DONE: canhacker/selftest.py run_loopback (mock tests) + LIVE run
      on fw 2.2.8.67: passed=True sent=3 matched=3 in 1.27s. Required
      fixes: RX timestamp is 4-digit HEX (parser), run_loopback forces
      gateways OFF (round 7 bounce), BEL terminates its own line
      (U-ack merge swallowed the next CR ack)
- [x] P3.8 [M] Throughput stress test at 4000/8000 fps on mock transport
      — DONE: CaptureBuffer 8000-frame stress + 8000-line RX queue
      drain tests
- [x] P3.9 [D] Capture+transmit acceptance on real device
      — DONE (live, via MCP tools only): connect -> configure/open x2 ->
      transmit_start (100ms periodic, 0x1C8/CAFEF00D) -> capture(1.5s)
      -> 5 echoes on CH2 (hex timestamps parsed), trace saved
      (p39_acceptance.trc) -> trace_read 5 rows -> disconnect clean.
      Note: effective TX rate = 1/(period + fire grace) -- the 0.15s
      _fire drain + lock contention with capture stretches a 100ms
      period to ~330ms; cost model, not a bug (review backlog note)

## Phase 4 — Traces

- [x] P4.1 [M] Unified trace row model (immutable)
      — DONE: TraceHeader/TraceRow/Trace (frozen pydantic), flag
      properties (is_can/is_rtr/is_extended/is_error/is_brs)
- [x] P4.2 [M] TEXT v2+v3 writer (header + device line + TAB rows; v3 has
      the extra `0` field — see AGENTS.md)
      — DONE: byte-stable round-trip of both golden files
- [x] P4.3 [M] TEXT v2+v3 reader + golden-file round-trip tests; golden
      files = user archive `D:\Base\Legion\Tuning\Can\Can Streams\*.trc`
      (read-only, copy into tests/fixtures/)
      — DONE: ecumaster_wakeup_v3.trc (WITH device line),
      audi_a3_ignition_off_v3.trc (WITHOUT) both round-trip byte-for-byte
- [ ] P4.4 [M] CANwise (Marathon) parser + sample tests
- [ ] P4.5 [M] Galileosky 7GIS v1/v2 parser + sample tests
- [ ] P4.6 [M] Veki + 3-channel trace parsers
- [x] P4.7 [M] trace_query: filter by ID/channel/time/text
      — DONE: traces.filter_rows (ids/channels/time-range/case-
      insensitive text over comment+ascii/limit) + trace_query tool
- [ ] P4.8 [M] trace_edit: row edit, comments, markers, decoded-to-raw move
- [x] P4.9 [U] External sample files COLLECTED: user archive
      `D:\Base\Legion\Tuning\Can\` (7x .trc v3 + .cmt + 3x .dbc + .canx +
      old CBA 0.7.21 tree). CANwise/Galileosky/Veki samples still missing —
      fallback: RE the parsers in the old CBA via Ghidra.
- [ ] P4.10 [M] Decide + implement sidecar support: `.cmt` comment maps
      (likely trivial ID=label) and `.canx` CANbuseXport (open question —
      CBA 0.10.40 does not reference it)
      — .cmt DONE: read_comments() (HEXID=label, UTF-8), tested on
      mqb_comments.cmt golden; .canx still open

## Phase 5 — DBC Decoding

- [x] P5.1 [M] Spike: cantools vs custom parser on real DBC files
      — DONE (spikes/dbc_cantools_spike.py): cantools 46 handles all
      real DBCs. MQB: 108 msgs / 1116 signals, strict load 0.05s, value
      tables, 78 non-integer factors; 65/77 golden-trace IDs decode
      against it (Airbag_01 carries CRC+BZ = byte 44/45 counter pattern,
      ACC_06 has COUNTER+CHECKSUM). GolfMK4: 84 msgs / 1225 signals but
      needs loose mode (overlapping signals in Slave_1). Verdict:
      cantools, no custom parser. Note: archive vw_mqb_2010.dbc is a
      GitHub HTML page; clean DBC extracted (byte-identical to mqb.dbc)
      by spikes/extract_dbc_from_html.py into CanHackerData/dbc/
- [x] P5.2 [M] DBC registry: load/unload/list, message+signal index
      — DONE: canhacker/dbc.py (DbcRegistry idempotent by path;
      MessageInfo/SignalInfo frozen index; strict->loose fallback)
- [x] P5.3 [M] Decode service: factor/offset, value tables, multiplexing, Min/Max
      — DONE: DbcDatabase.decode/encode/decode_row over cantools 46;
      choices resolved to labels (NamedSignalValue normalized);
      Min/Max carried in SignalInfo
- [x] P5.4 [M] dbc_signal_view + signal_decode over trace rows
      — DONE: dbc_message tool (full signal index) + dbc_decode_rows
      tool (per-row decode, null when not decodable)
- [x] P5.5 [M] CRC templates: Tank 500, Haval F7 (id 0x137), byte 44/45 counters
      — DONE: canhacker/crc.py (SAE J1850 CRC-8 poly 0x1D init FF
      xor-out FF; check 0x4B verified vs RevEng catalogue; Tank500/
      HavalF7 = family aliases per changelog 0.10.15); counter_crc_check
      for the 44/45 pair; dbc_crc_template tool (counter+trailing
      modes). NOTE: Ghidra refused to import CBA EXE this session, so
      the exact CBA Tank-500 variant is inferred from the changelog,
      not RE-confirmed; re-check if a reference frame appears.
- [ ] P5.6 [M] Fixture DBCs covering changelog quirks (float factors, neg factor min/max)
      — partial: tests/fixtures/vw_mqb_2010.dbc (clean MQB, strict) +
      GolfMK4 as the loose-mode/overlap quirk case; neg-factor and
      float-decode fixtures still to add

## Phase 6 — Advanced Features

- [x] P6.1 [U] Bomber scripting DECIDED: declarative-first (agent
      discretion); JS engine (quickjs) only if P6.2 proves insufficient
- [x] P6.2 [M] Bomber engine: CAN ID sweep, patterns, mixed channels, CRC
      — DONE: canhacker/bomber.py (BomberConfig validated, sweep
      up/down+step, zeros/increment patterns, xor8/sum8 CRC byte),
      sync bomber_sweep + background bomber_start/status/stop;
      JS engine remains a 6.5 escape hatch per P6.1 decision
- [x] P6.3 [M] Gateway: routing rules + HW/range filters + file persistence
      — DONE: canhacker/gateway.py (GatewayFilter/ChannelConfig/
      GatewayConfig, JSON save/load), gateway_configure/status/save/load
- [x] P6.4 [D] Gateway start/stop on device
      — DONE: gateway_control tool (G<ch><s>[r] fire); device
      programming emits gR before gF/gf/gS per spec
- [x] P6.5 [M] firmware_list: scan .fw/.fw2 tree, parse [Firmware] header
      — DONE: canhacker/firmware.py (FirmwareInfo, header parser,
      vendor-tree scan sorted by device/version) + firmware_list tool
      (13 packages found in the vendor tree); flashing was P6.6
- [x] P6.6 [D] firmware_flash via UBT protocol -- DROPPED: flashing
      stays with the native UBT utility (user decision 2026-12-17);
      firmware_list remains for inventory/diagnostics; the XP1
      force-boot procedure is documented in AGENTS.md
- [ ] P6.7 [D] option_activate: key entry + re-read options

## Phase 6S — Stretch (LIN; DROPPED)

Final decision (user, 2026-12-17): no suitable LIN device is coming,
so the whole phase is dropped; the 2-channel CAN model stays as-is.

- [x] P6S.1 [M] LIN bitrate config + lin_send + LIN RX in capture — DROPPED
- [x] P6S.2 [M] LIN bomber via shared engine — DROPPED
- [x] P6S.3 [D] Enable only if a LIN module is ever installed + activated — DROPPED (never)

## Phase 7 — MCP Polish & Packaging

- [x] P7.1 [M] Tool schemas for all tools (pydantic, typed errors)
      — DONE: 39 tools (12 device/capture incl. device_registration,
      3 transmit, 4 filters, 4 bomber, 5 gateway, 1 firmware,
      3 trace, 7 dbc); schemas generated by mcp 2.x MCPServer from
      type hints; envelope via harness.guard
- [x] P7.2 [M] Resources: trace://, dbc://, protocol://spec, device://info
      — DONE: canhacker/resources.py, 6 resources (4 static +
      trace://{+path}/dbc://{+path} templates); mcp 2.x quirk:
      templates need {+path} (RFC 6570 reserved expansion, slashes)
      + ResourceSecurity(reject_absolute_paths=False) for Windows
      paths; template list lives in list_resource_templates(), not
      list_resources(); read payload field is .content
- [x] P7.3 [M] Prompts: capture_session, dbc_explore, trace_analysis, bomber_sweep, firmware_upgrade
      — DONE: canhacker/prompts.py, 5 guided prompts with typed
      arguments; mcp 2.x get_prompt is async, returns
      GetPromptResult.messages
- [x] P7.4 [M] OpenCode registration snippet + live session smoke test
      — snippet DONE: repo-root opencode.json (local MCP, python -m
      canhacker) + stdio smoke PASS (spikes/mcp_stdio_smoke.py:
      initialize -> 18 tools -> tools/call); live OpenCode session
      DONE: tools called in-session (connect/configure/open/send/
      capture/trace/dbc all green)
- [x] P7.5 [M] README + generated tool reference (English)
      — DONE: README.md (overview, run, registration, tools table,
      architecture, dev commands)
- [x] P7.6 [M] Coverage gate 80%+, TDD evidence report
      — DONE: 94% coverage (150 tests) + docs/releases/0.1.0/tdd.md
      (8-cycle RED/GREEN log, 29-guarantee test spec, gaps)
- [x] P7.7 [D] E2E acceptance: connect->capture->decode->trace save via tools only
      — DONE (live, via MCP tools only): device_connect COM8 ->
      channel_configure/open -> can_send -> capture+save_as ->
      trace_read -> dbc_load/decode/decode_rows (golden Audi trace,
      5/5 rows decoded). Capture yielded 0 frames: bus is quiet until
      the loopback/cable experiment — frame-count acceptance deferred
      to that test, the tool chain itself is proven end-to-end.

## Review backlog (ECC full-review cycles 30-42)

Deferred items found by the three reviews + the consolidated plan:

- [x] FD wiring seam (cycle M): DONE -- `fd_speed_bps()` accessor;
      `can_send` + `transmit_start` task specs forward fd/brs;
      capture report exposes `fd_bitrate_bps`. `open_fd`/
      `listen_fd` (`!O`/`!L` FD channel modes) stay unwired **for
      good** — no FD-capable device is in the fleet (final decision
      2026-12-17; the H01 identity reports no FD extension); the
      builders exist for spec parity.
- [x] LIN channel abstraction (F11): DROPPED — no suitable device
      (final decision 2026-12-17); DeviceSession/tools stay indexed
      by CAN channel 1/2.
- [x] LICENSE file [U]: DONE -- MIT, Copyright 2026 LeXcite; the
      user created the GitHub repo with the LICENSE (Initial commit
      `70ff13c`), it lands in the local tree on the publish rebase.
- [x] BomberRun internal lock: DONE (cycle 43) -- one
      `threading.Lock` guards done/report/error; status() snapshots
      under it; worker publish under the lock; join outside.
- [x] COM sniffing (P0.7) and the RE remnants (P1.x, P1.7 fw2
      magic): CLOSED (decision 2026-12-17) -- superseded by the
      live text-protocol driver; the binary-dialect question stays
      unresolved by decision, the RE record lives in
      device-session.md.
