# CAN Hacker Project — Agent Knowledge

## Project Goal

Build a full-featured **MCP server** (`canhacker`) that replaces the native
**CarBUSAnalyzer** desktop program. The agent (OpenCode) must be able to drive
the CAN-Hacker 3.2 device fully autonomously: connect, configure channels,
capture/analyze/transmit CAN, run bombers, decode DBC databases, manage
traces — everything the native program does, minus the GUI. (Final scope
2026-12-17: 2x CAN only — LIN/FD/CAN-Coder dropped; firmware flashing stays
with the native UBT utility.)

## Hardware: CAN-Hacker 3.2 (CAN-Hacker v3.x family)

- Dual-channel CAN interface (ISO 11898-2), DB9 connector, no case (bare board).
- CAN voltage tolerance: -42...+42 V (manual says -48...+48 V on lines).
- CAN speed: 10 kbit/s ... 1 Mbit/s per channel.
- Throughput: 4000 or 8000 frames/s depending on firmware.
- USB 2.0 **Virtual COM Port** (CDC class, STMicroelectronics VCP driver on
  Win10/11). Power 5 V from USB, max 200 mA. → All host communication is a
  custom serial protocol over the COM port.
- 2x CAN channels with switchable 120 Ohm termination resistors (DIP switch on
  board, ON = resistor connected).
- Optional LIN analyzer: 1 channel, 2400...38400 bit/s, requires physical LIN
  module on connector XP3 + activation key + dedicated firmware.
- Optional CAN-Coder (KIA/Hyundai programming), OBD2 cable.
- J1939 compatible. CAN Gateway mode. Fault-tolerant CAN (ISO 11898-3) and
  SW-CAN (SAE J2411 / GMLAN) supported as bus types.
- Firmware loaded by **UBT** utility (ships with CarBUSAnalyzer). Force-boot:
  jumper CLK-GND on connector XP1, then flash, then remove jumper.
- Self-test: loop channel 1 to channel 2 with the supplied cable (yellow wire
  to orange wire, white to white), equal speeds, terminators ON, TX frame from
  CH1 must appear in CH2 RX window.
- DB9 pinout: 1=CAN Low ch1, 2=unused, 3=LIN, 4=+12V (for LIN), 5=CAN High
  ch2, 6=CAN High ch1, 7=GND, 8=GND, 9=CAN Low ch2.
- CAN cable wire colors: yellow/black=CAN Low ch1, yellow/white=CAN High ch1,
  orange/black=CAN Low ch2, orange/white=CAN High ch2, black=GND.
  LIN cable: red=+battery, blue=LIN bus, black=GND.
- Official site: https://canhacker.ru/проектy/can-hacker-3/
  (product page, firmware guide, trace format page, LIN analyzer page).
- Manual PDF: `C:\Users\LeX\Downloads\CH3x-RUS-20240531_COMMON.pdf`
  (v3.2/v3.3 manual, 29 pages, RU). Text extract: `docs/reference/device-manual.txt`.

## Software: CarBUSAnalyzer (the program being replaced)

- Current version: **0.10.40.919-r4399** (full Inno Setup installer in
  `C:\Users\LeX\Downloads\CarBUSAnalyzer-0.10.40.919-r4399-full.exe`).
- Extracted copy of the installed tree lives in `vendor/carbus-analyzer/`
  (CarBUSAnalyzer.exe, ChakraCore.dll, UBT/, Language/, Style/, Fonts/,
  changelog.rus, manuals).
- Implementation: native **x64 Free Pascal** app (FPC RTL markers in `.cca`
  section; custom sections `.ema`/`.cca`), unusual for Ghidra but workable.
- Hosts **ChakraCore.dll** — JavaScript engine used for CAN/LIN bomber scripts.
- UI strings/localization: INI-format `.lng` files (`Language/Russian.lng`,
  874 lines) — complete map of program features via form/component names
  (copy in `docs/reference/carbusanalyzer-ru.lng`).
- Feature surface (forms in Russian.lng):
  - Device: TdlgDeviceConfigure, TdlgDeviceInfo, TdlgChannelConfigure,
    TdlgBitRate, TdlgBitRateLIN, TdlgDevChanSpeedInfo, TFrameDeviceChannel.
  - Receive: TframeReceive, TframeReceiveChannel, TfrmStream, TfrmFilter,
    TdlgHWFilterEdit, TdlgRangeFilterEdit/Ex, TdlgMarker/List,
    TdlgLogSettings, aggregator of unique messages, changed-byte highlight.
  - Transmit: TfrmTransmit, TframeCANTasks, TframeBase8/64Tasks,
    TdlMsgIdEdit, TdlgComment, RTR flag support, send acknowledgment toggle.
  - Gateway: TdlgGatewayEdit (+ HW/range filters, saved to file).
  - Bomber (brute force): TfrmBruteForceCAN, TfrmBruteForceLIN — ID sweep with
    data patterns, JS scripts, mixed-format channels, computed CRC.
  - DBC: TfrmDBCManager, TfrmDBCSignalViewer — CANdb/OpenDBC decode:
    factor/offset, multiplexed signals, value tables (descriptions), Min/Max,
    float handling, CRC templates (Tank 500, Haval F7, byte 44/45 counters).
  - Tracer: TfrmTracer, TdlgTracerRow, TdlgTracerDelay, TdlgMarker —
    trace editor: edit rows, comments, markers, move decoded to raw.
  - License/registration (shareware), app settings (theme/style, fonts).
- External trace formats parsed: CANwise (Marathon), Galileosky 7GIS (v1/v2),
  Veki traces, 3-channel traces.
- Firmware files (UBT/Firmware files/): CH-105, CH-407, CH-4FD, CH-723;
  versions 2.2.8.67 and 2.3.24.122; `.fw` and `.fw2` variants. INI-like header
  (`[Firmware]` PkgVersion, Signature, Device=CH3x/CH-P, Index, Version,
  DeviceOptions, PkgOption) + `[Data]` binary payload (custom compression).
- Changelog (cp1251, converted): `docs/reference/carbusanalyzer-changelog.txt`.

## Trace File Format (TEXT, versions 2 and 3)

Documented on the site (https://canhacker.ru/can-trace-format/) is v2, but
the user's real recordings are **v3** (written by newer CarBUSAnalyzer):

- v2 header: `@ TEXT @ 2 @ <32|64> @ 1 @ <RowCount> @ <TimeMs> @ <hh:mm:ss.zzz> @`
- v3 header: `@ TEXT @ 3 @ <32|64> @ 0 @ <RowCount> @ <TimeMs> @ <hh:mm:ss.zzz> @`
  (extra `0` field after the bit-width; observed in all 7 user `.trc` files)
- v2 line 2 device: `# <DeviceGUID> # <DeviceName> # <Source/COM port> #
  <SourceBaudCode> # <Ch1Alias>,<Ch2Alias> # <Ch1BitrateCode>,<Ch2BitrateCode> #`
- Data rows TAB-separated: `TimeStamp` (seconds,ms comma-separated) `Channel`
  `Flags` (bitfield: 0001=29-bit, 0002=Error, 0004=CAN, 0008=RTR, 0020=BRS...)
  `MsgID` (hex) `DLC` `Data` (hex, space-separated) `CRC` (for LIN) `ASCII`
  `Comment`.
- Related sidecar files seen in the user archive: `.cmt` (comment map,
  `HEXID=label` per line) and `.canx` (XML `<CANbuseXport>` with `<mob>`
  frame/signal definitions — CANalyzer-ecosystem format, NOT referenced by
  CarBUSAnalyzer 0.10.40 strings; support is an open decision for P4).

## Reverse Engineering Setup (REA + Ghidra)

- **REA MCP** is connected in this harness (tools under `rea` namespace).
- Ghidra: `D:\Code\Reverse\Ghidra`
- JDK for Ghidra: `D:\Code\Reverse\jdk21`
- Skill: `reverse-engineer-anything` (already installed).
- **Rule: whenever something needs reverse engineering, use Ghidra through
  REA.** Primary RE targets for this project:
  1. `vendor/carbus-analyzer/CarBUSAnalyzer.exe` — host serial protocol with
     the device, trace parsing, DBC decoding, gateway/bomber logic.
  2. `vendor/carbus-analyzer/UBT/UBT.exe` — firmware upload protocol, device
     identification (serial number, options, bootloader version).
  3. Firmware `[Data]` payloads — device-side protocol implementation.

## Key Facts / Decisions

- **Device is connected: COM8**, `USB\VID_0483&PID_5740` (STM32 CDC VCP,
  "Устройство с последовательным интерфейсом USB"), STM VCP driver installed.
  Stale ghost entries exist for COM3/5/6/7 (previous ports of the same board).
- **App firmware 2.2.8.67 (user flashed via UBT, 2026-12-16):**
  V=`VG_23_11_2021` — the old `VB_2020_11_10r` was the **bootloader**
  version (UBT reports it as such), and its Y-ack/silence dialect
  masked RX for the whole probe era. The app speaks the full 2021-12
  spec dialect: config/TX -> `\r` acks, `U` -> BEL (`\x07`), RX
  streams automatically. **RX wire timestamps are 4-digit HEX**
  (`t21234DEADBEEF69DA`, 0x69DA=27100 ms — every RX field is HEX per
  spec). Gateway state persists across port opens: ON + physical
  loopback = ~5000 fps software bounce; `run_loopback` now forces
  gateways OFF. BEL terminates its own line in the session (a merged
  BEL+CR chunk once swallowed the next CR ack). Live self-test
  passes 3/3; P3.9 capture+transmit acceptance done via MCP tools.
  Full evidence: `docs/reference/device-session.md` "rounds 6-9"
  section + `docs/releases/0.2.0/tdd.md` cycles 26-29.
- Protocol probe evidence (2026-12-16), UPDATED after deeper probing:
  - The protocol IS short ASCII commands terminated by CRLF. Full
    single-char scan of all 95 printables (probe8) hit exactly **5**
    commands: `B`, `C`, `L`, `P`, `V`. Confirmed responses:
    - `V\r\n` -> `VB_2020_11_10r` (firmware build string; the `VB_` prefix
      also occurs 3x inside `UBT.old.exe` strings — host-side awareness).
      V answers WITHOUT CRLF too — terminator is optional/ignored.
    - `S\r\n` -> `Y` early in a session, then SILENT (see state note below).
    - `L\r\n` -> `pipvisicom_work` (registration Label; old CBA has 156x
      "Label" strings — Pascal registration dialogs use Label/Pass pairs)
    - `P\r\n` -> `AR09xF3ZoP` (registration Pass/key)
    - `B\r\n` / `C\r\n` -> `Y` early in a session, then SILENT. B-family
      (`B1`, `B2`, `B3`, `B500000`, `B1000000`, `B500K`, `BIN`, `BINMODE`)
      all answered `Y` early on — any argument accepted, semantics TBD.
    - `M*`, `R*`, `O*`, words (MODE, RAW, HEX, START, INFO, ID, SN,
      XYZZY) are silent — not commands. `?\r\n` -> `0x07` once (early
      probe), silent later — not a command.
  - **State-change finding (probe9, 3 cycles), UPDATED by probes 15-17:**
    V and L/P stay alive across the whole session, but S/B/C answer `Y`
    only early (first seconds after port open) and then go silent — and by
    probes 15-17 the `Y` window does not reproduce even on fresh port
    opens; ALL config commands, carbus-lib SYNC variants, and CBA binary
    records are silent (only V answers). Hypothesis: S/B/C toggle device
    STATE (e.g. B = binary mode, C = CAN control, S = status/sleep) and the
    device is now latched in a non-default state persisting across port
    opens/DTR pulses. Power-cycle is the decider experiment.
    `passive listen` after open: device emits nothing on its own.
  - **Ack policy (probes 19-20, live MCP session) -- BOOTLOADER-era
    dialect, superseded by the 2.2.8.67 app firmware above:** the
    firmware answered ONLY `S` (speed) and `C` (close) with `Y`, plus the V-family
    identity queries and L/P registration text. EVERYTHING ELSE IS
    SILENT even with a 2s window: `O`/`!O` (open), `L` (listen — `L1`
    returns the registration label, collides with the label query!),
    `t`/`T` (TX), `U` (terminator), `F`/`f`/`FR` (filters),
    `G`/`gF`/`gS`/`gR` (gateway). The 2021-12 spec promises `"\r"`
    for most of them; VB_2020_11_10r does not. Session design split:
    ack-required commands (`_request`: S, C, V-family) vs
    fire-and-forget (`_fire`: O/L/t/U/F/G — short grace drain, RX
    frames queue, stray ack lines consumed, silence = success).
    The old "Y window" mystery is explained: S/C always answer; the
    earlier silence came from probe ordering, not a latched state.
  - `visicom` / `AR09` strings are NOT in any host binary (new CBA, old CBA
    0.7.21, both UBTs, firmware files) -> Label/Pass values live in the
    device itself (license area in MCU flash).
  - Early conclusion "framed binary protocol" is WRONG — corrected.
    carbus-lib binary protocol v22 (SYNC `A5 00 A5 00` -> expect
    `5A 00 5A 00`) is silent on this firmware at EVERY baud 9600..921600,
    before/after text wake, in bursts of 5, and with variants
    (`5A 00 5A 00`, `A5 01`, 4x00, 4xFF) -> firmware VB_2020_11_10r
    predates v22, OR binary mode needs an unlock command (`B` -> `Y`
    prime candidate; test B-then-SYNC pending). Remaining mystery: the
    full command table (capture config, start/stop RX, TX, filters,
    stats...) — Phase 1 RE must enumerate it.
  - **RE round 2 (Ghidra CBA_EMA, probes 8-17 evidence):** full CBA class
    stack recovered from RTTI: `Device.Manager`, `Device.Binary`,
    `Proto.Device.Binary`, `Transport.Serial`, `Device.Keys256.GY`/
    `Keys128.GY`, **`Velthuis.XorShifts`** (cipher), device families
    CH_v3/CH_P(+FDL)/CH_OBD/CG + channel classes per STM32 clock. CBA
    binary record wire format decoded: `[cmd, seq, a1, len, payload]`,
    seq = auto counter mod 256; Init sends cmds 1 (a1=3), 5 (payload
    dword array 256/1024/3840/2/3/8/0/1), 2, 17, 7 (0x60-byte key-table
    record); feature bitmask marks cmds {1,7,17,255} special; key exchange
    confirmed by "Device can't decode keys for " + 512x0x60 key table +
    checksum-selected record. Five device classes share frame dispatcher
    0xaebb90. fw-changelog.rus is **UTF-8**; fw 2.3.24 changed the USB
    command handling mechanism (candidate for the dialect split).
    Full details: `docs/reference/device-session.md` (RE round 2 section).
  - **Architecture CONFIRMED (live E2E via MCP tools, 2026-12-16):**
    own text-protocol driver on the official 2021-12 spec works
    end-to-end: connect -> channel_configure -> channel_open ->
    can_send -> capture -> trace save -> DBC decode. Every binary-path
    variant stays silent on the live device; the text protocol is the
    driver. (No power-cycle was needed — probes 19-20 explained the
    "Y window" as probe ordering, not a latched state.)
  - No banner on port open (DTR reset produces nothing).
  - COM8 is flaky mid-session: after a burst of probe commands the port died
    (`ClearCommError failed ... The device does not recognize the command`)
    and recovered on its own. All probe code must tolerate death+reopen.
- Device identity (serial number, firmware model CH-105/407/4FD/723, options)
  is read via protocol/UBT, not assumed.
- **DECIDED (user):** MCP stack = **Python** (pyserial + mcp SDK + cantools +
  pydantic + pytest). TypeScript/Node rejected (serialport prebuild risk on
  Node 26; no cantools equivalent).
- **DECIDED (user, final 2026-12-17):** device has **2x CAN only** —
  no LIN module, no CAN-Coder, and no FD-capable device either:
  LIN (phase 6S) and the FD open modes (`!O`/`!L`) are dropped for
  good; the FD seam (fd_speed_bps, fd/brs frames) stays for spec
  parity. CAN-Coder dropped.
- **DECIDED (user):** working data in a folder separate from the repo:
  **`D:\Code\CanHackerData\`** (traces/, dbc/, protocol-samples/).
- **DECIDED (user, 2026-12-17):** GitHub repository =
  **https://github.com/LeXcite/CanHacker_3.2_MCP** — PUBLISHED
  2026-12-17 (remote `origin` configured, branch renamed
  master->main, full history pushed `70ff13c..f2de11c` on top of
  the user's Initial commit with the MIT LICENSE).
  **Publish rule: push/publish there ONLY on
  the user's direct instruction — never publish/push on our own
  initiative.** Creating the remote and the first push are also
  user-triggered unless stated otherwise.
- **SACRED RULE (user):** the device must stay fully working. Do NOT touch
  the firmware during development (no UBT rewrite, no force-boot jumper
  unless the user asks), do not break existing behavior. Probes against
  COM8 are read-only and must tolerate port resets. The user recently ran
  a firmware update themselves via UBT (2026-12-16) — after it the device
  answers `V` with `VB_2020_11_10r` and all commands work.
- **DECIDED (user, 2026-12-17):** firmware flashing stays with the
  native **UBT utility** — no firmware_flash MCP tool (P6.6 dropped);
  `firmware_list` remains for inventory/diagnostics.
- **DECIDED (user, 2026-12-17): RE tail CLOSED** — COM sniffing
  (P0.7/P1.3–P1.6), the CBA frame RE (P1.1, done to the point
  needed), the UBT RE (P1.2) and the .fw payload RE (P1.7; fw2 magic
  `PLKZGH` stays unresolved) are dropped: the live text-protocol
  driver + the 2021-12 spec are the final answer; the binary-dialect
  question (carbus-lib v22 silence) remains unresolved by decision,
  the RE record lives in device-session.md.
- **User trace archive: `D:\Base\Legion\Tuning\Can\` — READ-ONLY reference,
  never modify/move/delete.** Inventory:
  - `Can Streams\` — 7 `.trc` TEXT **v3** recordings: ECUMASTER (Skoda
    IgnitionON/OFF, WakeUp) and MQB (Audi A3 8V StartUp/Ignition/Ignition
    off, Skoda Octavia A7 2014 Simos 12.1); `MQB Comments.cmt` (comment
    map); `vw_mqb_2010.dbc` (551 KB — actually a GitHub blob-view HTML
    page, NOT a raw DBC; see DBC spike note below).
  - Root: `GolfMK4.dbc`, `mqb.dbc`, `M235iracing.canx` (XML CANbuseXport).
  - `CanHacker\CarBUSAnalyzer-0.7.21.65-r1649-64\` — OLD CBA version
    (UPX-packed UBT.old.exe, `fw-changelog.rus`, older firmware files).
  - These serve as golden files for the trace parser (P4) and DBC spike (P5).
- **DBC spike (P5.1, DONE — `spikes/dbc_cantools_spike.py`):**
  - Archive `vw_mqb_2010.dbc` is a saved GitHub HTML page; the clean DBC
    (97,159 bytes) was extracted by `spikes/extract_dbc_from_html.py`
    into `D:\Code\CanHackerData\dbc\` + `tests/fixtures/` and is
    **byte-identical to `mqb.dbc`** from the archive root.
  - cantools 46 handles all real DBCs: MQB = 108 messages / 1116
    signals (strict load, 0.05s), value tables (GE_Fahrstufe P/R/N),
    78 non-integer factors; **65/77** golden-trace IDs decode against
    it. `Airbag_01` carries `Airbag_01_CRC` + `Airbag_01_BZ` and
    `ACC_06` has COUNTER+CHECKSUM — the byte 44/45 counter / CRC
    template pattern from the CBA changelog, confirmed in real data.
  - `GolfMK4.dbc` (84 msgs / 1225 signals) needs **loose mode**
    (`strict=False`): signals overlap in `Slave_1`.
  - cantools 46 API gotchas: `Database.messages` (no `.db`);
    `Message.is_multiplexed` is True for EVERY message (unreliable) —
    count via `Signal.is_multiplexer` instead; `load_file(strict=)`.
- **Package status (fw 2.2.8.67 live batch + review cycles 30-44,
  375 tests, 96% cov, ruff clean; live self-test 3/3 + P3.9
  acceptance via MCP):**
  `canhacker/models.py` (frozen pydantic domain models),
  `protocol.py` (command builders per 2021-12 spec + probe-discovered
  L/P), `parser.py` (ParsedResponse/ResponseKind + RX line parser),
  `transport.py` (Transport protocol, MockTransport, SerialTransport
  with COM8-death reopen), `device.py` (DeviceSession state machine,
  latch rule, ack/fire-and-forget split per probes 19-20, RX
  interleaving, RLock for the TX thread), `analyzer.py` (CaptureBuffer
  ring, MessageAggregator changed-byte mask, BusStats + rate/load
  helpers), `filters.py` (HW id+mask slots 0-13/14-27, ranges with
  exclusion, JSON), `transmit.py` (TxEngine: periodic tasks, loop
  control, fake-clock tick), `bomber.py` (declarative ID sweep,
  patterns, xor8/sum8 CRC, background runs; BomberRun state guarded
  by an internal lock since cycle 43), `gateway.py` (per-channel
  forwarding rules, gR/gF/gf/gS, JSON), `crc.py` (SAE J1850 CRC-8,
  check 0x4B; Tank500/HavalF7 aliases; byte 44/45 counter pair),
  `firmware.py` ([Firmware] header parse + vendor scan), `selftest.py`
  (CH1->CH2 loopback), `traces.py` (TEXT v2/v3 reader/writer,
  byte-stable golden round-trips, `.cmt`, filter_rows,
  frames_to_trace), `dbc.py` (DbcRegistry + decode service over
  cantools 46), `harness.py` (ServerState, ok/fail envelope,
  serializers), `resources.py` (6 MCP resources; mcp 2.x quirk:
  templates need `{+path}` + ResourceSecurity(reject_absolute_paths=
  False); template list via list_resource_templates; payload field
  `.content`), `prompts.py` (5 guided prompts), 7 `tools_*.py`
  families = **39 MCP tools** (device+transmit 15 in tools_device.py,
  bomber 4, filters 4, gateway 5, firmware 1, traces 3, dbc 7),
  `server.py` +
  `__main__.py` (stdio entry, `python -m canhacker` / console script
  `canhacker`).
  TDD evidence: `docs/releases/0.2.0/tdd.md` (cycles 1-18 + review
  fix cycles 21-25 + consolidated cycles 30-44; FD seam:
  `fd_speed_bps()` accessor, `can_send`/transmit specs forward
  `fd`/`brs`, capture report exposes `fd_bitrate_bps`; the `!O`/`!L`
  FD open modes stay unwired for good — no FD-capable device is in
  the fleet (final decision 2026-12-17). Test suite
  is split per family (`tests/test_server_<family>.py`) with the
  shared fixtures in `tests/helpers.py` (cycle 40).
  OpenCode registration: repo-root `opencode.json` (local MCP,
  V2 form `mcp.servers.canhacker`, migrated 2026-12-17;
  `"disabled": false` committed default since 2026-12-20 -- the
  server self-manages its lifecycle (idle watchdog), see the
  lifecycle note below; config changes apply live).
  Stdio smoke: `spikes/mcp_stdio_smoke.py` (PASS: initialize ->
  tools -> call). Live E2E (P7.7, via MCP tools only): connect ->
  configure -> open -> send -> capture+save trace -> read back ->
  dbc_load/decode/decode_rows on the golden Audi trace — all ok.
  Release notes: `CHANGELOG.md`.
  Ops note: to reload server code in a live OpenCode session, kill the
  `python -m canhacker` processes; OpenCode respawns on the next tool
  call (COM8 is freed with the process).
  MCP lifecycle (VERIFIED 2026-12-20, supersedes the 12-19
  toggle model): the server is registered ENABLED
  (`"disabled": false` committed default) and SELF-MANAGES its
  runtime: an idle watchdog inside the server (`canhacker/idle.py`)
  exits the process after `CANHACKER_IDLE_TIMEOUT_S` (default
  600 s) without a tool call -- MED-8 halt of TxEngine/BomberRun,
  device close, `os._exit`. The next tool call transparently
  respawns it (lazy respawn by OpenCode, verified 1.2 s).
  Every tool call touches the watchdog (`guard(state)` ->
  `ServerState.touch()`); a running transmit/bomber defers the
  exit (`is_busy`). `disabled: true` remains a manual hard-off
  lever (catalog entry drops). Live demo 2026-12-20 (env=15):
  spawned 00:23:50 -> self-exited before 00:24:50 -> tool call
  respawned it in 1200 ms. Background
  context: the opencode service (`opencode-cli serve --service`,
  port 28894) is a daemon that survives closing the desktop
  client; the Telegram bot (Startup: OpenCodeTelegramBot.cmd)
  keeps it alive from PC boot. Project locations load on open and
  are evicted after ~1 h idle (`location services evicted`), which
  tears down their per-location MCP processes (backstop if a
  toggle-off is forgotten). Two python processes per server =
  Windows shim + child, ONE instance. An idle server costs ~0 CPU
  (0.0000 s over 5 s, ~86 MB RAM) and holds NO port: COM8 opens
  only on `device_connect` and is freed by `device_disconnect` (or
  process death) -- while connected an external COM8 open fails,
  after disconnect it succeeds. Nothing auto-connects at startup;
  TxEngine/BomberRun threads exist only after their start tools and
  stop on disconnect (MED-8 order).
  Test runner: `python -m pytest` from repo root (conftest.py sets
  sys.path).
- **DECIDED (user, "делай как будет лучше"):** bomber scripting = agent
  discretion -> adopt the plan's recommendation: **declarative-first**
  (ID sweep + data patterns cover ~90%), JS engine (quickjs) kept as a
  Phase 6.5 escape hatch.
- **DECIDED (user, 2026-12-19): MCP on-demand** -- superseded
  2026-12-20 by the self-managed lifecycle below (the toggle
  lever survives as `disabled` only).
- **DECIDED (user, 2026-12-20): MCP self-managed lifecycle** --
  the AI's device task launches the server (registered enabled;
  OpenCode respawns it lazily, ~1.2 s) and inactivity shuts it
  down automatically (idle watchdog, `CANHACKER_IDLE_TIMEOUT_S`,
  default 600 s): nothing lingers between tasks. The runtime
  switch lives in the MCP itself, not in the config. Mechanism +
  evidence: the lifecycle note in "Package status" above +
  cycle 44 in tdd.md.
- pyserial 3.5 already installed in the system Python 3.14.6.
- Plan document: `docs/mcp.plan.md` (planner agent output, ends with WAITING
  FOR CONFIRMATION). TODO list: `TODO.md`.
- All project files are English (global rule); chat is Russian.
