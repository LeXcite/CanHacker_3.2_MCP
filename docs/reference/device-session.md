# Device Session Log — CAN-Hacker 3.2 (COM8)

Live probing + reverse-engineering session notes. Append-only evidence log;
decisions live in `AGENTS.md` / `TODO.md` / `docs/mcp.plan.md`.

## 2026-12-16 — session summary

### Device facts (confirmed live)

- Port **COM8** (`USB\VID_0483&PID_5740`, STM32 CDC VCP). Flaky mid-burst:
  `WriteFile failed ... The device does not recognize the command` (err 22)
  and it recovers on its own; every probe script must tolerate death + reopen.
- Firmware answers `V\r\n` with `VB_2020_11_10r` (build 2020-11-10).
- Registration data lives device-side: `L` -> `pipvisicom_work`,
  `P` -> `AR09xF3ZoP`. Neither string occurs in any host binary
  (new CBA, old CBA 0.7.21, both UBTs, firmware files).

### Text protocol (device-side command table)

Commands are short ASCII lines terminated by CRLF. First character = command;
trailing text = argument (semantics TBD). Observed responses:

| Command      | Response          | Guess |
|--------------|-------------------|-------|
| `V`          | `VB_2020_11_10r`  | firmware version |
| `S`          | `Y`               | status / "supported?" |
| `L`          | `pipvisicom_work` | registration Label |
| `P`          | `AR09xF3ZoP`      | registration Pass |
| `B`, `B1`, `B2`, `B0`, `B3`, `B500000`, `B1000000`, `B500K`, `BIN`, `BINMODE` | `Y` | **B-family answers Y to any argument** |
| `M*`, `R*`, `C*`, `O*`, `MODE`, `RAW`, `HEX`, `START` | (silent) | unknown commands |

Full single-char scan (probe8) — results appended below when finished.

### Binary protocol v22 (carbus-lib) — NOT answered by this firmware

- carbus-lib `sync()` sends `A5 00 A5 00`, expects `5A 00 5A 00`.
- Device silent to SYNC at **every** baud 9600..921600, before/after text
  wake (V/S), in bursts of 5, and with variants (`5A 00 5A 00`, `A5 01`,
  4x00, 4xFF). No banner on port open (DTR reset produces nothing).
- Conclusion: firmware `VB_2020_11_10r` predates protocol v22 (or the binary
  mode needs an unlock command — `B` -> `Y` is the prime candidate; test
  `B` then SYNC pending).
- Consequence: **carbus-lib cannot drive this device as-is**; its value is
  (a) the protocol/command vocabulary map, (b) higher layers (ISO-TP, UDS,
  periodic TX, hooks) that can be re-targeted at our own transport.

### CarBUSAnalyzer.exe unpacked (RE breakthrough)

- The exe is a **self-unpacking PE**: `.ema` section = 7.87 MB runtime image
  (raw=0 in file), `.cca` = 2.68 MB compressed program image + ~3.3 KB
  loader stub at its very end (entry RVA 0xa25300).
- Loader stub (decoded via REA/Ghidra): bit-loop decompressor `.cca` ->
  `.ema`, then **import resolution** (LoadLibraryA + GetProcAddress, names
  from a string table at 0xa41894 inside the unpacked image), VirtualProtect
  page-permission toggling during decompress, then `JMP 0xb531c0` = real
  program entry (validates as `push rbp; push rbx; sub rsp,0F8h`).
- **Dumped the unpacked image** via ReadProcessMemory while CBA ran:
  `vendor/carbus-analyzer/cba-ema-unpacked.bin` (7,958,528 bytes,
  entropy 5.773 = real code+data+RTTI).
- Wrapped it into a synthetic PE `cba-ema-pe.exe` (ImageBase 0x3a0000 =
  observed runtime base, so all baked-in runtime pointers resolve 1:1;
  entry RVA 0x7531c0) because the REA Ghidra provider on win32 accepts
  native PE only. Headless Ghidra 12.1.4 (`D:\Code\Reverse\Ghidra`)
  project `D:\Code\CanHackerData\ghidra-proj\CBA_EMA` +
  `ForceFunctions.java` postScript (prologue-pattern function seeding).
- Ghidra 12 API gotchas: `Program.getEntryPoint()` gone (hardcode entry),
  `Function.getEntry()` -> `getEntryPoint()`, `Instruction.getNumAddresses()`
  gone; section header fields: Name is 8 bytes (VirtualSize@8,
  VirtualAddress@12, SizeOfRawData@16, PointerToRawData@20).

### Program architecture from the unpacked image (RTTI strings)

Units/classes discovered in `cba-ema-unpacked.bin`:

- `Proto.Base`: `TChannelFeatureSet`, `TChannelState` (csFailure, csError,
  csClosed, csOpening, csOpened, csClosing, csDestroy), `PInMessage`,
  `TInMessagePool`, `TInMessageManager`, `TMessageQueue`,
  `TBaseDeviceAbstract`, `TBaseChannelAbstract`, `TInMessage`.
- `Device.Base`, `Device.Channel.Bitrate`, `Device.Channel.BaudRate.Base`
  (+ `TBaudRatesChangedNotify`), `Device.Channel.CAN.Base`,
  `Device.Channel.CAN.FD_120MHz.Base`, `CAN_FD_120MHz_Channel`,
  `CAN_CHP`, `CAN_CG` — device-family abstraction (CH-P, CAN-Coder, FD).
- `Transport.Types.TTransportBaseClass`, `Transport.Types.TTransportData` —
  transport layer abstraction.
- `Serial.TPortListThread`, `Serial` — port enumeration.
- `Ex.Lists` — extended containers (TDictionary<...> RTTI everywhere).
- Device model strings: `CH_V3`, `CH_v3` (the user's family).
- Channel feature enum (complete, from RTTI at 0x37575c..0x375a0f):
  cfNone, cfNeedOpen, cfCAN, cfLIN, cfCAN_FD, cfCAN_XL, cfFlex, cfCRC,
  cfListenMode, cfRTR, cfCANFrameFormat, cfBaudrate, cfDataBaudrate,
  cfBaudrateAutoDetect, cfSame, cfGateway, cfGatewayHW, cfFilter,
  cfFilterSingle, cfFilterMask, cfFilterRange, cfFilterDual,
  cfFilter8bit, cfFilter11bit, cfFilter29bit, cfGWFilterSingle,
  cfGWFilterMask, cfGWFilterRange, cfGWFilterDual, cfGWFilter8bit,
  cfGWFilter11bit, cfGWFilter29bit, cfRangeFilter, cfRangeFilterExclude,
  cfRangeFilterExcludeDynamic, cfCBinBits, cfCBinKBits, cfCBinMBits,
  cfCBinGBits, cfCustomBaudrate, cfCBPreScaler, cfCBSeg1, cfCBSeg2,
  cfSyncJumpWidth, cfCRC_CE_Mode, cfTerminator, cfPullUpDataLine,
  cfIDLEDelay, cfCANMode, cfCANModeNormal, cfCANModeSilent,
  cfCANModeLoopback, cfTxConfirm.
  This is the capability vocabulary the MCP server should mirror.
- Form names confirmed: `Gateway.Device.Edit`, `Gateway.Device.View`,
  `GatewayFilterRules`, LCL widget events (`tlGroupHeader*`).
- `@ TEXT @` trace marker is NOT a literal string in the image — the trace
  writer assembles it in code (RE target).

### carbus-lib architecture (vendor/carbus-lib, MIT, v0.1.9)

- `CarBusDevice` (async, pyserial-asyncio): sync handshake, seq-numbered
  commands (`CommandHeader` = cmd/seq/flags/dsize, 4 bytes; message frames
  use a 6-byte `MsgCommandHeader` with LE 16-bit flags/dsize), ACK =
  `cmd | 0x80`, per-channel RX queues, CAN hooks (rules + semaphore),
  device open/close, channel config with bitrate index tables
  (`NOMINAL_BITRATE_INDEX` 10k..1M idx 0..13 + 0xFF autodetect;
  `DATA_BITRATE_INDEX` 500k..5M idx 0..4; explicit bit-timing tables for a
  120 MHz CAN module: `CanTiming(prescaler, seg1, seg2, sjw)`).
- `DeviceInfo`: TLV-ish multiword params (`DI_HARDWARE_ID` 0x01...,
  `DI_FIRMWARE_VERSION` 0x02..., `DI_DEVICE_SERIAL` 0x03...,
  `DI_FEATURES` 0x11..., `DI_CHANNEL_MAP` 0x12..., `DI_CHANNEL_FEATURES`
  0x13..., `DI_FILTER` 0x14..., `DI_GATEWAY` 0x15...,
  `DI_CHANNEL_FREQUENCY` 0x16..., `DI_ISOTP` 0x21..., `DI_TX_BUFFER`
  0x22..., `DI_TX_TASK` 0x23...); CC_MULTIWORD = 0x80000000, length =
  (header >> 16) & 0xFF words.
- Higher layers: `periodic.py` (PeriodicJob: id/data/period/modify fn,
  echo/confirm flags), `can_router.py` (CanIdRouter: per-ID queues),
  `isotp_async` / `uds_async` packages, `tcp_bridge.py` +
  `remote/` (relay server/agent for network access).
- `CanMessage` dataclass: can_id, data, extended, rtr, fd, brs,
  timestamp_us; BusMessageFlags: EXTID/RTR/FDF/BRS/ESI, ERROR_FRAME,
  RX/TX/BLOCK_TX direction bits; HeaderFlags: CHANNEL_1..4 (0x2000<<n),
  CONFIRM_REQUIRED.

### PROTOCOL SPEC FOUND (the breakthrough)

The fw-changelog (0.2.0) links the official protocol doc:
https://docs.google.com/document/d/1UpuBGCdcuwace3Lu2KDONt2Rwti_cgk6BYXWdEzf_Uw
— "Описание протокола работы с CAN интерфейсом" (2021-12). Saved verbatim:
`docs/reference/text-protocol-ru.txt`. Full command table:

| Cmd        | Meaning                                   | Response on success |
|------------|-------------------------------------------|---------------------|
| `V\r`      | firmware version                          | `VG_...`/`VF_...`   |
| `VS\r`/`N\r` | serial number                           | `0123456789ABCDEF\r` |
| `VH\r`     | device identifier                         | `HYX\r` (Y=ext, X=family) |
| `S<c><i>\r` | set CAN speed (i=0..D index)             | `\r`                |
| `SFc ppp qq tt\r` | custom bit timing                  | `\r`                |
| `!S...`    | CAN-FD speed variants                     | `\r`                |
| `U<c><m>\r` | terminator on/off (resistor devices)     | `\r`                |
| `O<c><l>\r` | open channel (l: 0 normal / 1 listen)   | `\r`; **after this all config cmds ignored** |
| `L<c>\r`   | open channel in listen mode               | `\r`                |
| `!O<c><l><b>\r` | open FD channel (b=BRS)             | `\r`                |
| `C<c>\r`   | close channel                             | `\r`                |
| `F<i><i><t><value>\r` / `f...` | filter id / mask       | `\r`                |
| `FR<ii>\r` | filter off                                | `\r`                |
| `G<c><s><r?>\r` | gateway on/off + default rule       | `\r`                |
| `gR/gF/gf/gS...` | gateway filter cmds                 | `\r`                |
| `t<T><c><id><l><dd>\r` | send CAN (11/29-bit)        | `\r`                |
| `r<R>...`  | send RTR                                  | `\r`                |
| `d<D><b><B>...` | send CAN-FD (±BRS)                  | `\r`                |
| RX frames  | same format + 4-digit timestamp `tttt\r`  | —                   |

Speed index table: 0=10k, 1=20k, 2=33.333k, 3=50k, 4=62.5k, 5=83.333k,
6=100k, 7=125k, 8=250k, 9=400k, A=500k, B=800k, C=1000k, D=95.238k.
FD: 0=500k, 1=1M, 2=2M, 3=4M, 4=5M, 5=8M. FD DLC encoding: 9-12, A=16,
B=20, C=24, D=32, E=48, F=64.

### probe10/11/12 — spec applied to the live device

Identity commands WORK:
- `VS` -> `S0000000000000E89\r` (serial number, S-prefixed 16-hex).
- `VH` -> `H01\r` — Y=0 (no extensions, i.e. NO CAN-FD), X=1 (CAN-Hacker
  3.x family). Confirms CH_V3 = classic 2x CAN, no FD.
- `N` -> silent (the `N` alias is NOT in this firmware; only `VS`).
- `V` -> `VB_2020_11_10r` (note: spec says VG_/VF_ for 2ch/1ch; ours is
  VB_ + YYYY_MM_DD date format — firmware predates the 2021-12 doc).

Config commands ALL SILENT (probes 10-12, incl. 2s waits, DTR pulse,
lowercase, spaces, FD `!S`, bare/argued C, U, O, F, G, t, T, r, exact
doc formats `S1A`, `t1123100`, `T1234567800`):
- `S18`/`S1A` (different speed indices) -> silent.
- `U11`/`U10` -> silent. `O10`/`O20`/`O1` -> silent. `C1`/`C2`/`C` -> silent.
- Filters/gateway/transmit -> silent.
- No bus traffic on 3-4s listen (bus idle or channels closed).
- DTR pulse (close -> DTR False/True -> reopen) does NOT reset state.

**Leading hypothesis:** firmware VB_2020_11_10r speaks an EARLIER dialect
than the 2021-12 spec. Evidence: early in a session `S`/`B`/`C` answered
`Y` (a DIFFERENT response convention than the spec's `\r`), then went
silent after some state change; identity commands (V/VS/VH/L/P) always
work. The spec's "config ignored after O" rule may apply, but C (close)
is also ignored — circular. OR the 2020 firmware uses different config
syntax (the `Y` era). CBA RE must settle it: CBA 0.10.40 demonstrably
drives this device, so its protocol code is the ground truth.

### Ghidra status (headless, D:\Code\CanHackerData\ghidra-proj)

- Full analysis + ForceFunctions: **27 274 functions** (14 835 auto +
  12 441 prologue-seeded). Program saved in project CBA_EMA.
- REA's ephemeral Ghidra session (P0) re-imports the wrapper PE and sees
  0 procedures/strings — REA does NOT read the headless project DB.
  Headless postScripts are the working RE route.
- FindStringXrefs: "Pass" @dump 0x469401-ish -> FUN_0081c530 (registration
  code); most RTTI keywords have no code xrefs (RTTI data refs only).
- FindProtocolAnchors (running): keyword refs (data+code), CAN speed
  constants (int32+double64), decompile FUN_0081c530.

### Firmware facts

- .fw headers: Device=CH3x/CH-OBD/CH-P/CH-A (Index E0 = CH-105),
  versions 2.2.8.67 and 2.3.24.122 shipped with new CBA; DeviceOptions=000001.
- Old CBA archive: CH-105-0.1.21-U.fw (DeviceOptions=FF1), Coder/BomberFD
  2021 firmware files.
- fw-changelog 2.2.3: "В текстовый протокол добавлены команды более точной
  идентификации типа устройства и версии прошивки" — that is VS/VH, which
  our device HAS => firmware >= 2.2.3 era, consistent with a 2020-11 build.
- fw-changelog 0.1.14: start/end-of-session commands added ("последняя
  команда производит внутренний сброс структур") — candidate explanation
  for the stuck state; command letters not in the spec doc.
- Old CBA changelog: "Поддержка протокола Lawicel отключена и будет
  доступна при покупке лицензии" — Lawicel is a paid option, not our path.
- UBT.old.exe is NOT UPX-packed; its "VB" hits are random bytes.

### Pending experiments

1. FindProtocolAnchors results -> decompile the protocol/transport code.
2. Locate CBA's command-builder (single-char constants 'S','O','C','F','G',
   't','r','V','L','P') and response parser ('Y', '\r', frame lines).
3. Settle the 2020-firmware dialect vs 2021-12 spec; find the start/end
   session commands.
4. Decide architecture: own text-protocol driver vs carbus-lib re-target.
5. User: CH1<->CH2 loopback cable for self-test; what is wired to the CAN
   channels now; CANwise/Galileosky/Veki sample traces if they exist.

## Appendices

- probe8 full single-char scan: hits = B, C, L, P, V (5 of 95 printables);
  B/C -> `Y`, L -> label, P -> pass, V -> version. Argument probes
  (B0/B1/B2, C0/C1/C2) added no new hits.
- probe9: passive listen silent; SYNC/DEVICE_INFO/XYZZY silent; V answers
  without CRLF; bare CRLF silent.
- probe10: VS -> S0000000000000E89, VH -> H01; all config silent.
- probe11: close/config/open/close cycle — all silent.
- probe12: 2s waits, DTR pulse, alt syntaxes — all silent except V.

## 2026-12-16 — probes 13-17 + RE round 2 (Ghidra CBA_EMA)

### Probes 13-17 (live device)

- probe13/14: session-letter guesses (S/E/X/Z/K/W/!), argument variants,
  alternate config syntaxes — all silent.
- probe15 (decider round): bare S/B/C NO LONGER answer `Y` even immediately
  after port open — the early-session `Y` window of probes 8/9 does not
  reproduce. carbus-lib SYNC `5A 00 5A 00` silent. `V` still answers.
- probe16: full binary records in CBA wire format `[cmd,seq,a1,len]+payload`
  (Init cmds 1 a1=3, 2, 5 with payload dword-array, 17, 7) — all silent.
- probe17: back-to-back Init sequence in CBA order — last binary shot, silent.
- probe18 (baseline, device NOT power-cycled): V/VS/VH alive — note VS ->
  `S0000000000000E89\r` and VH -> `H01\r` carry a trailing CR while V ->
  `VB_2020_11_10r` does NOT (dialect quirk). Bare S/B/C, spec config
  (S1A/S2A/F/U/O10/O20/t/C1/C2), SYNC variants — ALL silent. Latch state
  confirmed independent of port opens.
- Passive listen after open: device emits nothing on its own.
- Net: on the live device only V/VS/VH/L/P answer; everything else silent.
  Device appears latched in a non-default state; power-cycle is the decider
  (latch hypothesis, spec-supported by the post-`O` latch rule).

### CBA host-side stack (RE round 2)

1. **Class table** (RTTI/unit-name data near 0xb133cc): `Device.Manager`,
   `Device.Base`, `Device.Binary`, `Proto.Device.Binary`, `Transport.Serial`,
   `Device.Keys256.GY`, `Device.Keys128.GY`, **`Velthuis.XorShifts`** (cipher),
   `Device.CH_v3` + `Device.Init.CH_v3`, `Device.CH_P` (+`FDL`/`FDL2`),
   `Device.CH_OBD` (+`M02`, `FD.M02`), `Device.CG.M03` + `Device.Init.CG.M03`,
   `Device.Channel.CAN.Base/Single/Dual/CHP/CG`, `FD_120MHz.Base/Single/Dual/
   Simple`, `Device.Channel.LIN(.CHP)`, `Device.Channel.BaudRate.STM32.
   Nominal.Clock_36MH` / `.Clock_120M` (+`Data.Clock_120MHz`),
   `Device.Configure.Data`.
2. **Record wire format** (FUN_00ad44a0 + sender raw disasm):
   `buffer[0]=cmd, [1]=seq` (auto counter at queue+0x8064, mod 256),
   `[2]=a1, [3]=len, [4..]=payload`. cmd 0x40 ('@') special — never sent.
   Transport call = `queue->vmt+0x48(transport, &buf, len+4, pending)`.
   Sender chain FUN_00aeaa30/FUN_00aeaa60 -> queue = `[self+0x48]+0x1a0`.
3. **Init sequence** (raw disasm 0xaea750..0xaea9f0): state checks via vmt
   (FUN_007ca1e0 = transport vmt+0x38; FUN_007ca200 = FUN_00ad9b30), then
   enqueue cmd 1 (a1=3), cmd 5 (payload ptr global 0xbc0f58 -> 0xb5d0dc;
   dword array at 0xb5d0d8 = **256, 1024, 3840, 2, 3, 8, 0, 1**), cmd 2
   (repeat), cmd 17, cmd 7 (0x60-byte table record; checksum selects record).
4. **Feature bitmask** DAT_00aeb208: 32-byte table marking cmds
   **{1, 7, 17, 255}** as special; queried by T_aeb1f0 via VMT+0x1f8.
5. **Key exchange**: format string `"Device can't decode keys for "` at
   0xaea9f0. Key table = **512 records x 0x60 bytes** at 0xb6b8ec; checksum
   byte computed from the value at 0xbc3030 -> 0xb15010 selects the record
   (0xf1 -> record 241). KEYREG FUN_003a9d50 registers
   `(0x7fffffff << 32) ^ key-value` via PTR_FUN_00b15080. With
   `Device.Keys256.GY`/`Keys128.GY` + `Velthuis.XorShifts`: binary payloads
   are likely encrypted.
6. **VMT layout** TDeviceCH_v3 @0xaeac68: +0x28 = frame dispatcher
   0xaebb90; +0x48 = start method FUN_00ad9f50 (bit-test of byte at
   obj+0x60 against mask DAT_00ad9f90, else FUN_00718e20); +0x50 delegates
   to VMT+0x1f0. **Five device classes share dispatcher 0xaebb90** (VMT data
   refs 0xaedaf0, 0xaee478, 0xaf19d8, 0xaf2130, 0xaf2b40; bases = ref-0x28)
   — mapping to CH_v3/CH_P/CH_OBD/CG + one more pending.
7. **"DECODER" FUN_00aeb310 corrected**: NOT a protocol decoder — bitrate
   formatter for the custom-speed dialog (double from prescaler/TQ1/TQ2
   ushorts, x1000.0, `%.0f`/`%.3f`).
8. **RSDISP FUN_00ad8d10**: result dispatch via callback
   `(**(p+0x100))(*(p+0x108), p, result-index, ...)`.
9. **fw facts**: fw-changelog.rus is **UTF-8** (not cp1251). Key entries:
   0.1.14 session start/end commands ("последняя команда производит
   внутренний сброс структур") + CAN bus error reporting; 0.1.21 CH-105 USB
   RX buffer up to 7000 fps; 2.2.3 VS/VH added to text protocol; 2.2.8
   "fixed for new bootloader"; 2.3.24 CAN/CANFD stack rework + **USB command
   handling mechanism changed**; 2.4.x-Dev ISO-TP. fw INI headers: Index
   E0/E1/E2 = CH-105/407/4FD; Version 2.2.8.67 / 2.3.24.122; DeviceOptions
   000001 (.fw) / 00000100 (.fw2); PkgVersion 2/3; no build dates in headers.
10. **VB_ build list** exists ONLY in the old bundle UBT.exe
    (0.7.21 tree, 507 392 B, not UPX): `Updater 20 06 2018 / System loader
    21 07 2018 / VB_08_04_2019 / VB_17_06_2019 / VB_20_08_2019`. Device's
    `VB_2020_11_10r` is newer than all of them. New UBT.exe (933 264 B) has
    0 `VB_` hits; `VB_` absent from the CBA image.
11. **fw payloads**: fw2 magic `PLKZGH` (50 4c 4b 5a 47 48) unresolved; .fw
    payload = 4-byte LE uncompressed-size header (0xc000 CH-105, 0xe800
    CH-4FD) + custom compression (entropy ~8.0; no zlib/lzma/bz2/gzip at
    offsets 0..12) — P1.7 open.
12. **Runtime layout**: module base 0x3a0000; .ema 0x3a1000..0xb38000;
    .cca range beyond — globals _DAT_00bc0f58..00bc32b8 live in the spill
    region (absent from the .ema-only Ghidra program -> UNMAPPED).

### Architecture lean (pending power-cycle confirmation)

Own **text-protocol driver** based on the official 2021-12 spec
(`text-protocol-ru.txt`): complete command set, device-verified for
identity commands (V/VS/VH/L/P). All binary-path variants (carbus-lib v22
SYNC, CBA raw records, bursts, baud sweep) are silent on the live device.
The CBA binary dialect (records + keys + XorShifts) may belong to a newer
fw generation or a different device mode (cf. fw 2.3.24 "USB command
handling mechanism changed").

### Pending experiments (updated — supersedes the earlier list above)

1. User: power-cycle USB ~5-10 s, then re-run bare S/B/C + config probe —
   expect the `Y` window restored if the latch hypothesis holds.
2. User: loopback cable CH1<->CH2 (yellow/white <-> orange/white), then
   S1A/S2A + O10/O20 + t1123100 — listen for `t21231000tttt`.
3. User: what is wired to the CAN channels now.
4. CANwise/Galileosky/Veki sample traces if they exist.
5. Decide architecture (own text driver vs carbus-lib re-target) after 1.
6. P1.7: which shipped fw (2.2.8.67 vs 2.3.24.122) carries build string
   `VB_2020_11_10r` — needs [Data] decompression.

## 2026-12-16/17 — rounds 6-9: fw 2.2.8.67 app firmware — RX awakens, spec dialect, self-test PASS

Supersedes the pending-experiments list above: the loopback cable was
found and wired (CH1<->CH2), the power-cycle question became moot,
and the architecture decision (own text driver) is confirmed live.

### The firmware flash (user, via UBT)

- UBT flashed the **app firmware 2.2.8.67** and reported "Bootloader
  version: 2020_11_10r" — the old `V` answer `VB_2020_11_10r` was the
  **bootloader** version all along; the Y-ack/silence dialect belonged
  to it, which is what masked RX for the whole probe era.
- CBA device selection "CAN-Hacker v3.x CCL (Dual channel CAN, LIN)"
  confirmed the host side: `COM8 | Opened | SN: 0000000000000E89 |
  HW: CH-3.2 / FW: 2.2.8.67`.
- After the flash `V` answers `VG_23_11_2021` (app version) and the
  device streams RX automatically.

### Round 6 (`spikes/raw_loopback6.py`) — spec dialect + RX works

- The app speaks the full 2021-12 spec dialect: config/TX commands
  ack with `\r`; `U` acks with BEL (`\x07`); identity V/VS/VH as
  documented. Every "silent command" probe result was a bootloader
  artifact.
- TX on CH1 -> RX stream on CH2: `t21234DEADBEEF<4hex-ts>\r` — the
  RX wire format from the spec, **timestamp in 4 HEX digits**
  (`69DA`/`3F1E` contain A-F; spec says every RX field is HEX).
- Found `SerialTransport.read()` hang: the per-chunk +0.3 s quiet
  extension never returns under a continuous stream.

### Round 7 (`spikes/raw_loopback7.py`) — gateway bounce identified

- Gateway ON + physical loopback = ~5000 fps software feedback loop
  (A baseline: 10686 frames in the window); the echo re-enters the
  gateway and bounces CH1<->CH2 forever, exceeding bus capacity.
- `G10 G20` (gateway OFF) -> exactly 1 echo per TX. Gateway state
  persists across port opens (DTR-independent), like the latch state.

### Round 8 (`spikes/raw_loopback8.py`) — session layer E2E

- `DeviceSession` over `SerialTransport` on the live device:
  connect OK (`VG_23_11_2021` / `S0000000000000E89` / `H01`),
  set_speed x2, open x2, 1 TX -> 1 RX echo `(2, 0x123, deadbeef)`,
  no hang (gateway OFF). The ack/fire split survives the dialect
  change (CR/BEL acks are consumed by `_fire` fine).

### Round 9 (`spikes/selftest_live.py`) — live-path fixes + self-test PASS

Four TDD cycles (see `docs/releases/0.2.0/tdd.md` cycles 26-29):

1. **RX timestamp = 4-digit HEX**: parser switched from
   `ts.isdigit()`/`int(ts)` to `_TS_RE` + `int(ts, 16)`; the live
   frame `t21234DEADBEEF69DA` (0x69DA = 27100 ms) used to raise
   `ValueError` and crash the whole self-test send() drain.
2. **read() flood cap**: total drain bounded by a `deadline` argument
   (or `start + timeout`); the per-chunk quiet extension is clamped
   to it; `_next_line` passes the session deadline through.
3. **One-harvest final poll**: `_fire`/`fire_commands`/`_request`/
   `receive` allow the MED-7 deadline poll only on their first
   iteration — an endless RX stream can no longer make a drain loop
   harvest forever (the OS buffer refills at ~120 KB/s).
4. **BEL terminates its own line**: `_split_first_line` splits on
   CR/LF/**BEL**. fw 2.2.8.67 acks `U` with a lone BEL; when it
   merged with the next command's CR ack in one chunk, the CR was
   swallowed as the BEL's terminator and the next `_request` timed
   out (live `set_speed` failure that motivated the fix).
5. **`run_loopback` forces both gateways OFF** before open (latch
   rule) so the self-test is clean regardless of the persisted
   device gateway state.

**Live self-test: `passed=True sent=3 matched=3 in 1.27s`.**

### P3.9 acceptance (live, via MCP tools only)

connect -> configure x2 (500k + terminator) -> open x2 ->
`transmit_start` (100 ms periodic 0x1C8/CAFEF00D) -> `capture(1.5s,
save_as)` -> **5 echoes on CH2** (hex timestamps parsed) -> trace
saved (`CanHackerData/traces/p39_acceptance.trc`) -> `trace_read`
5 rows -> `transmit_stop`/`status` (sent=5) -> disconnect clean.
Cost-model note: effective TX rate = 1/(period + 0.15 s fire grace)
plus capture-loop lock contention — a 100 ms period stretched to
~330 ms under capture. Recorded, not fixed.

### Live response map (fw 2.2.8.67 — supersedes the VB_ map above)

- `V` -> `VG_23_11_2021\r`; `VS` -> `S0000000000000E89\r`;
  `VH` -> `H01\r` (no CRLF on V was a bootloader quirk).
- Config/TX (S/O/C/G/F/f/t...) -> `\r`; `U` -> `\x07` (BEL).
- RX lines: `t/T/d/D/b/B` + channel + id(3|8 hex) + dlc char +
  data hex + **4-digit HEX ms timestamp** + CR.
- The old VB_ map (Y-acks, silence, no CRLF on V) = bootloader
  dialect, kept above for history.

## 2026-12-17 — round 10: ts wrap probes (CR MED-1 resolved)

Two live probes answered what the RX timestamp does past the 4-hex
range, settling the capture/report design for long recordings:

- `spikes/ts_wrap_probe.py` (95 s, one frame every 5 s): the device
  timestamp is **ms mod 60000** -- 0xDEE8 (57064) at wall=50 s ->
  0x0810 (2064) at wall=55 s -> 0x1B98 at wall=60 s (exactly the
  wall=0 value). Period is **60.000 s, not 65536**; 4 hex digits
  always suffice (max 59999 = 0xEA5F), so the parser needs no widening.
- `spikes/ts_phase_probe.py` (alternating ch1/ch2 TX, 12 s): echoes
  from BOTH channels advance **in lockstep** (+100-104 ms per 100 ms
  of wall time, single phase across channels) -- **one device-wide
  timestamp counter**, not per-channel epochs.
- Golden-trace recheck (all 9 `Can Streams\*.trc`): the TimeStamp
  column is `seconds,microseconds` (6-digit us: `25,944000` =
  25.944 s; AGENTS.md says "seconds,ms" -- drift to fix). Every trace
  stays under 60 s (headers max 58.807 s), so no wrap is visible in
  the goldens. An earlier "max 1058 s / 59 wraps" reading was a parse
  bug (us divided by 1000), not device behaviour.

Implementation (TDD cycle 30.5, tests `test_timestamp_wrap_*`,
`test_wrap_reference_is_shared_across_channels`,
`test_reconnect_resets_wrap_reference`): session-wide wrap
reconstruction in `DeviceSession._reconstruct_ts` -- track the last
RAW ts + a wrap count; a frame arriving after the wrap gets
`ts + wraps*60000` (monotonic). Zero-copy while no wrap has been
seen (the common case). Reference is session-wide because the
counter is device-wide and frames arrive in ts order; reset on
connect()/close(). Downstream (span/fps/bus-load/trace `time_ms`)
gets monotonic timestamps for free.
