# CLAUDE.md

Guidance for Claude Code (claude.ai/code) working in this repo.

## What this is

Build/extension workspace for the **Miniware DS213 oscilloscope** — **DS213 ONLY**. It builds the
Miniware OEM scope app from full source and adds a host/LLM control channel, so the device is a
standalone scope on its own screen **and** live-controllable over USB at the same time. Goal +
rationale: `docs/DESIGN.md`. Hardware facts / flash map / recovery: `docs/FINDINGS.md`.

**Critical mandate:** never build or flash for DS203, LA104, or any other device. Every linker script,
pin map and image here assumes DS213 hardware.

## Layout

- `DS213-TRAFOIA/` — **the product.** OEM scope from source + control channel. Self-contained
  (own `Libraries/`, `Makefile`, `STM32F103VCT6_APP.ld`); depends on nothing else in the repo.
  - `Program/APP/Control.c` — host command/response hook + front-panel long-press actions.
  - `Program/APP/Serial.c` — USB serial port beside the disk, carrying the same commands.
  - `Program/APP/Record.c` — gapless recording, streamed over the serial port.
  - `Program/APP/Decode.c` — on-device logic capture + UART/SPI/I2C decoders (K3 long-press modal).
  - `host/` — PC tools: `ds213ctl.py` (the `Scope` class + CLI), `ds213serial.py` (the same over the serial port),
    `ds213record.py` (gapless recordings), `gui.py` (browser scope server; the page is
    `gui_page.html`, one dependency-free file; `gui_roll.html` is the Roll view at `/roll`, where `gui.Roll` keeps
    the recording and ends it when its page is gone),
    `mcp_factory.py` (LLM/MCP surface), `screenshot.py`, `plot_csv.py` (plot a recorded
    waveform CSV; `--view screen` overlays frames into one LCD-comparable sweep),
    `selftest.py`, `test_wire.py`.
  - `build.sh` → `build/DS213_GCC.hex`. See `DS213-TRAFOIA/README.md`.
- `recovery/` — un-brick tooling. `dfuload/` (DFU writer used to flash, built from source),
  `dfu_write_windows.py` (Windows DFU writer), `factory_ds213/` (DFU + SWD factory restore).
- `factory-images/` — stock factory images + FPGA bitstream; recovery payloads consumed by
  `recovery/factory_ds213/`. Keep the zips **and** the extracted trees (tooling reads the latter).
- `release/` — ready-to-use artifacts: `DS213_scope.hex`, `SHA256SUMS.txt`, `run-gui.sh`, `mcp.json`.
- `docs/` — `DESIGN.md` (goal/rationale), `FINDINGS.md` (hardware, pinout, flash map, recovery,
  status), `INSTALL.md` (flash + deps + MCP setup), `FEATURES.md` (annotated feature/patch tour),
  `CREDITS.md`. Board schematic: `DS213 V2.0_SCH.pdf` (root).

## Build / flash / test

```bash
DS213-TRAFOIA/build.sh                                   # -> build/DS213_GCC.hex (arm-none-eabi-gcc)
# Flash over DFU (SWD shares the USB lines, so flashing is NOT button-free):
#   1. power off, hold Pause, power on  (device = a "DFU Disk", e.g. /dev/sdb)
recovery/dfuload/dfuload /dev/sdb cp DS213-TRAFOIA/build/DS213_GCC.hex
#   2. power-cycle (no buttons) -> scope
# This build->DFU->power-cycle->selftest loop is codified as the `ds213-flash` skill
# (.claude/skills/ds213-flash/SKILL.md) -- it walks DFU entry + the J-Link-leads -71 gotcha.

# Host control + tests (no reflash needed to drive the control surface):
python3 DS213-TRAFOIA/host/ds213ctl.py set OUT SQR        # set any Menu[] item (named values)
python3 DS213-TRAFOIA/host/ds213ctl.py get TIM           # read any item back
python3 DS213-TRAFOIA/host/ds213ctl.py --list            # every item + its named values
python3 DS213-TRAFOIA/host/ds213ctl.py measure A          # the scope's own Vpp/Frq/Duty/...
python3 DS213-TRAFOIA/host/ds213ctl.py record -r 10000 -s 5 -o rec.csv  # no gaps, volts
python3 DS213-TRAFOIA/host/ds213ctl.py autoscale A        # put a trace on-screen
python3 DS213-TRAFOIA/host/ds213ctl.py set CPA AC10       # x10 probe: AC coupling, V/div+measure x10
python3 DS213-TRAFOIA/host/ds213ctl.py screenshot -o s.png    # render the scope view (Pillow)
python3 DS213-TRAFOIA/host/ds213ctl.py devshot -o lcd.png     # TRUE LCD-GRAM device screenshot
python3 DS213-TRAFOIA/host/gui.py                        # browser scope -> :8213 (stdlib only)
python3 DS213-TRAFOIA/host/selftest.py                   # ~75 live assertions on HW, exit 0/1
python3 DS213-TRAFOIA/host/test_wire.py                  # device-free assertions
```

- **No sudo** once `DS213-TRAFOIA/host/99-ds213.rules` is installed (udev rw on `0483:5720`).
- **macOS**: the serial port needs nothing. Without it, `Scope` finds `/dev/rdiskN` via `ioreg`, unmounts the volume, and opens it directly or through
  `authopen` (password dialog; `sudo chown "$USER" /dev/rdiskN` per replug avoids it). It refuses to write
  unless the response sector already carries `DS213RSP`. Flashing: `docs/INSTALL.md` ("On macOS").
- `selftest.py` is the live regression suite — run it after any control-surface change (unattended,
  exit 0/1). `test_wire.py` runs the wire-format checks with no device. `gui.py --synthetic` runs the
  GUI with no hardware.
- **MCP/LLM surface**: `host/mcp_factory.py` wraps the `Scope` class as 21 `scope_*` tools —
  `ping`, `list_items`, `get`, `set` (CPA/CPB `AC10`/`DC10` = x10 probe), `measure`, `autoscale`,
  `set_position`, `set_trigger`, `capture`, `capture_all`, `calibrate` (zero-offset auto-cal),
  `autoset` (on-device AUTO: V/div + time/div + centre + trigger), `zero` (traces+cursors to centre),
  `reboot` (RST warm-reboot, into APP not DFU), `decode_log` / `term_buffer` (last decode text / shell),
  `get_diff` / `set_diff` (per-range zero-offset trim), `screenshot` (reconstructed),
  `device_screenshot` (true LCD GRAM), and `decode` (headless UART/SPI/I2C protocol decode over USB —
  the on-device decode engine, driven remotely; the device must be off the front-panel decode modal,
  which freezes the control channel). Registered in root `.mcp.json`, launched via `.venv/bin/python`.

## Control channel (`Program/APP/Control.c` + `host/ds213ctl.py`)

The same commands arrive two ways; `ds213ctl.open_scope()` picks one:

- **USB serial port** (`Program/APP/Serial.c`, `host/ds213serial.py`) — used when the firmware has it. CDC ACM
  beside the disk on endpoints 3 and 4, named `DS213` + 8 hex digits. Commands are ASCII lines, replies are
  messages with a 16-byte header (`Serial.h`). No password on macOS; the disk stays mounted. One program at a
  time: on Linux a second one falls back to the disk, on macOS it gets a "busy" message.
- **Reserved sector of the USB mass-storage disk** — older firmware, or `--dev <disk>`. Hooks in `AppDisk.c`
  (`ControlDiskWrite`/`ControlDiskRead`). Mailbox LBAs on the 8 MB disk: cmd `blkcount-3`, rsp `blkcount-4`
  (firmware reports `SectorAmnt` as the LAST LBA, so the Linux block count = firmware `SectorAmnt + 1`).

USB buffer memory is 512 bytes and full up to `0x1C8` (`USB_conf.h`). A mistake in the descriptors can stop the
scope from being recognised at all; DFU still works then.

Command set:
- `SET`/`GET <idx> <val>` — any `Menu[]` item (host names every enum in `ds213ctl.py` VALUES).
- `CAP <trk>` — one waveform snapshot (360 samples); `CAPA` — all 4 tracks in one reply (~10 Hz GUI).
  `Track[]` Y-pixels run **0=bottom .. 200=top** (high voltage = large value), so the host renderers
  (`gui.py` canvas, `screenshot.py`) plot `Y_SIZE - sample` to match the physical screen right-side-up.
- `FRM <meas>` — everything a GUI needs for one screen in **one** reply: all tracks, every `Menu[]` value,
  `Yn`/`Vt`, a capture number, the LCD redraw rate and (with `meas`=1) the `MEAS` text of A and B. Also answered
  twice inside each redraw (`PollFrame()` from `Draw.c`), so it must only read state. `Scope.frame()`; layout at
  the top of `Control.c`. The GUI falls back to `CAPA` + `GET` + `MEAS` on older firmware.
- `STRM <on> <ms>` — serial port only: every new capture is sent unasked as an `F` message (the `FRM` payload), at
  most one per `<ms>` (0 = all), and ten a second when nothing is new. Sent from `DispSync()` before the draw and
  from `PollFrame()`; commands go first. `SerialScope.stream()`/`next_frame()`; the GUI uses it.
- `REC <psc> <arr> <chans>` — serial port only: gapless recording (`Record.c`), sent as `G` messages; `REC` alone
  stops. While `Recording` is set the sampler belongs to `Record.c` and `SmplStart()`/`SetBase()`/… do nothing.
  Anything that needs the sampler must call `RecordStop()` first. `host/ds213record.py` (`Recording`),
  `ds213ctl.py record`. 30,000 samples/s (a pair: 50,000) keep the LCD at full speed; limits in `docs/FINDINGS.md`.
- `MEAS <ch>` — on-screen auto-measurements (Vpp/Vmax/Vmin/Vavg/Vrms + Frq/Cyc/Duty/TwH/TwL).
- `Vt[ch]`, `Yn[ch]` and `Track[]` share one 0..200 bottom-up scale: trigger volts = `(Vt - Yn) / 25 * V/div`.
  `FRM` reports both. On older firmware neither can be read back, and `gui.estimate_yn()` recovers `Yn` from a trace and its Vmax/Vmin.
- `YN <ch> <val>` / `VT <ch> <val>` — vertical position `Yn[ch]` / trigger level `Vt[ch]`; `VT` also
  selects that channel as the single trigger source `Menu[V_T].Src` (the scope triggers on one channel
  at a time). These drive side-array knobs the factory UI keeps outside `Menu[]`, so they are **not**
  reachable via `SET`.
- `GDIF`/`SDIF <ch> <range> [val]` — read/set the per-range zero-offset coeff `Diff[ch][range]` over USB
  (host-side offset trim + cal diagnostics, more authority than the on-device `Menu[CAL]` knob). Host:
  `ds213ctl.py getdiff/setdiff`, `Scope.get_diff()`/`set_diff()`. Not exposed over MCP.
- `SCRN`/`SROW` — LCD GRAM read-back → true device-screen screenshot (`devshot`; 400×240 in ~6.7 s;
  panel is BGR565 and GRAM reads bottom-to-top, both undone in `screenshot.device_image`).
- `CAL` — run the factory zero-offset auto-calibration (`Correction()`): recomputes the per-range
  `Diff[]` offsets + `Slope[]` so the baseline stops shifting when V/div changes. Blocking (~15 s);
  leave inputs open/grounded. Same routine as the front-panel **K4+K3** combo (`ds213ctl.py calibrate`).
- `DLOG` — export the **last on-device protocol decode** (UART/SPI/I2C) as a text log (header + ASCII
  line + tagged hex line) into the response sector. The modal `DecodeMode()` keeps its byte store after
  exit, so the host fetches it post-decode (no FatFs on the device → the host writes the file). Host:
  `ds213ctl.py decode-log [-o file]`, `Scope.decode_log()`. Not exposed over MCP.
- `DDEC <proto> <baudIx> <src>` — run ONE protocol decode **headlessly** (no front-panel modal,
  same trigger-aligned + auto-timebase engine as `DecodeMode()`) and return the decoded data bytes
  raw in the response sector. proto 0=UART/1=SPI/2=I2C; baudIx 0=AUTO else index into
  9600/19200/38400/57600/115200; src 0=A..3=D. Host: `ds213ctl.py decode [--proto/--baud/--src/-n]`,
  `Scope.decode()`, MCP `scope_decode`. The device must be on the normal scope screen (the modal
  freezes the control channel).
- `DBIT <ch>` — debug: one fresh logic acquisition, return that channel's RAW pre-threshold analog
  bytes (ch 0=A 1=B) for off-device threshold/bit-slice analysis. `Scope._exchange("DBIT …")`.
- `TBUF` — dump the decode **shell terminal** text (persists after the modal exits) so the on-screen
  console is inspectable over USB without a pixel screenshot. `Scope.term_buffer()`.
- `RST` — warm-reboot the app (`NVIC_SystemReset`, persists settings first). Reboots into the APP, **not
  DFU** (the bootloader gates DFU on the physical Pause-at-power-on, so DFU can't be entered from software —
  flashing still needs the button). No reply (device resets); `Scope.reboot()` is fire-and-forget.
- `AUTO` — run the one-button AUTO SET on-device (same as a Run/K1 long-press): auto V/div + time/div +
  vertical centre + trigger. Blocking (~few s). Host: `ds213ctl.py autoset`, `Scope.autoset()`,
  `scope_autoset` MCP, GUI **FW Auto** button.
- `ZERO` — all traces + cursors back to screen centre (Menu/K2 long-press). Host: `ds213ctl.py zero`,
  `Scope.zero()`, `scope_zero` MCP, GUI **Zero** button.
- `PING` → `PONG`.
- `VER` → `VER <n>`, the firmware version (`FW_VERSION` in `Control.h`; add 1 for every firmware change that is
  released). Older firmware answers `ERR cmd`. Host: `ds213ctl.py version`, `Scope.version()` (0 = too old to say).

`CAPA`/`SCRN`/`SROW` need the rebuilt hex flashed; the host auto-detects and falls back on older
firmware. Transport is fast + validated: response reads use a persistent `O_DIRECT` fd (~6 ms, fresh)
and every reply is matched to its command (verb+args+seq) — a 2-ch GUI frame is ~103 ms (~10 Hz).

## Firmware behaviour added on top of OEM

- **Settings auto-persist** across reboot (`AutoSave()` in `Control.c`, debounced ~3 s; the OEM only
  saved on K4+K2). Persistence lives in a **fixed reserved SPI-flash sector** (`SaveParam`/`LoadParam`
  in `File.c`, sector `SectorAmnt-5` via `Hw.pSpiFlashSecW/Read`), **not** a FAT `<SN>.PRM` file. The
  OEM stored it as a directory file; under the project's frequent `AutoSave` the OEM FAT12 dir code piled
  up duplicate `<SN>.PRM`/`.BAK` entries until `OpenFileRd` returned a junk match → `LoadParam` read a
  bad cluster, checksum failed, and **every reboot fell back to defaults** (the "settings not kept" bug,
  fixed 2026-06-15). A fixed sector has no dir entry, so no save frequency can corrupt the FAT.
  `CleanParamDir()` (called at boot from `Main.c`) one-time-purges the stale `<SN>.PRM`/`.BAK` dir
  entries (writes a dir sector only when it changed → no wear once clean). `SettingsSum()` excludes the
  live `BTY` battery item so a battery voltage on a threshold can't churn the dirty-check.
- **PC link is togglable** in the long-press settings menu (`SPCL` Pop entry) — OFF makes the control
  sectors behave as plain disk (host can't talk; only the device menu can re-enable).
- **Zero-offset auto-calibration is reachable again** (`Main.c` K3 handler): the factory wired its
  `Correction()` cal to **hold K4 + tap K3**, but gated it behind `Hw.LicenceOk` — unlicenced units
  *powered off* on that combo instead of calibrating, leaving the per-range `Diff[]`/`Slope[]` offsets
  uncalibrated, so the trace baseline jumped when V/div changed. The licence gate is removed: K4+K3 now
  always runs `Correction()`. Also exposed over the control channel (`CAL`) / `scope_calibrate` MCP tool.
  (`Menu[CAL]` remains the *manual* per-range offset trim — encoder adjusts `Diff[Track][Range]`.)
- **The sampler restarts before the LCD redraw**, not after it (`DispSync()`/`CaptureDone()` in `Process.c`), so
  nearly every redraw shows a new capture. The FPGA's min/max/average belong to the *next* capture from then on:
  read `MaxA`/`MinA`/`AvgAB[]`, not `FPGA_ByteRd(.., VMAX)`. `SLOW` mode keeps the OEM order. `CapSeq` counts captures.
- **Views away from the trigger stay triggered** (`DispSync()` in `Process.c`). The FPGA buffer is circular: reading past where
  the sampler writes gives the previous pass, so a view that starts after the trigger is read only once the record is `FULL`
  (fewer captures out there, ~12/s at 500 µs/div). The sampler re-arms only after the whole view is read, and not while no
  capture is shown, so Normal can trigger far back. Auto draws without a trigger only after the history before the trigger
  has had time to fill (`AutoGivesUp()`, at most 1 s); at the factory 6 divisions that is the OEM `ScrnF`.
- Default speaker volume 10%. Migration uses an `APP_VER` byte in the PRM so calibration is preserved
  (no `PARAM_VER` bump).
- **10x probe attenuation** (OEM V1.26/V1.27 changelog): the per-channel coupling item (`CPA`/`CPB`)
  gains two entries — `DC10`/`AC10` (`COUPLER[]` is now 5 wide, `Menu[CPx].Max`=4). When a channel's
  coupling is `Val>=3` the SHOWN V/div label (`V_RANGE_X10[]`) and every computed/measured voltage
  scale x10 (`UpdtMainMenu` and `Control.c MeasChannel`) — display-only; the analog gain/`Gain[]`/
  `Diff[]`/`Slope[]` calibration is unchanged. `Value & 1` already maps DC10→DC, AC10→AC in
  `CtrlUpdate`, so the hardware path is untouched. Selectable on the device coupling knob, via the GUI
  coupling dropdown, or `SET CPA AC10`; persists with the normal menu save (no extra PRM field).
- **SaveBuf/SaveCSV anti-freeze** (OEM V1.26 changelog): the `while(~St & FULL)` FPGA "buffer full"
  polls in `File.c` `SaveBuf`/`SaveCsv` were unbounded (a stuck FPGA hung the UI). Now capped by
  `SMPL_WAIT` and abort with `WR_ERR` instead of hanging.
- **Not reproduced** (OEM V1.24/V1.26 "ADC-model param tables by DFU string"): the DFU bios fills
  `Hw.pAdcTypStr`, but selecting per-ADC calibration needs the vendor's per-ADC `Diff[]`/`Gain[]`/
  `Slope[]` constants, which are not in any source here — inventing them would mis-calibrate real
  hardware, so it is intentionally left out. (Boot already loads the U-disk PRM via `LoadParam()` in
  `Main.c` before the main loop.)
- **Front-panel one-button AUTO SET** (`Control.c` `AutoSet()`): **hold Run (K1) ~0.7 s** (or the `AUTO`
  control command / `scope_autoset` MCP / GUI **FW Auto** button) — finds the live channel(s), picks the
  **finest non-clipping V/div** (sweeps ranges tracking the *calibrated* Vpp = raw swing × `cYSCALE[r]`, so
  the **over-range collapse can't fool it** — an over-ranged range folds to a near-full raw swing but a
  much smaller true voltage; the coarsest range anchors the true amplitude and it takes the finest range
  whose Vpp stays ≥ half that, swing ≤ `AUTO_SWING_MAX`=176 of 200px), centres each trace (midpoint→Y 100,
  no clipped edges), **auto-picks the timebase** and arms a mid-trace rising trigger on the strongest. A short Run tap
  cancels; gives up after ~12 s (`AUTO none`/`AUTO t/o`). Blocking, like the factory `Correction()` —
  drives hardware via `CtrlUpdate()` and reads live min/max via `FPGA_ByteRd`, re-arming each frame with
  `SmplStart()` + waiting `ScrnF` (the draw loop is paused while it runs, so it can't lean on it).
  **Auto-timebase** (`AutoTimebase()`/`AutoCycle()`): it now drives `WaveFormExtract()` itself to fill
  `Track[]` while blocking, then `TimeMeasur()` for the primary channel's cycle width in px, and steps
  `TIM` so a period spans ~`AUTO_CYC_MIN..MAX` (80..220 of 360px ≈ 2-4 cycles) — a faster timebase widens
  each cycle, slower narrows it; when <1 cycle frames (cycle reads 0) it steps slower to pull cycles in,
  and on a genuinely aperiodic line (e.g. UART) it restores the entry timebase. The host-side GUI **Auto
  Set** button (`gui.py` `autoset()`) remains as an alternative (frequency-table timebase pick).
- **Front-panel ZERO ALL** (`Control.c` `ResetChannels()`): **hold Menu (K2) ~0.7 s** — all tracks back
  to screen centre (`Yn`→100, `Vt`→128). The V cursors also move to the screen middle (`V_1`=112,
  `V_2`=87 — straddling 100, factory 25px gap kept); the T cursors stay at the factory columns
  (`T_1`=90, `T_2`=120).
- **Extended signal generator** (`Sys.c` `GenApply`/`GenTick`, OUT/FRQ knobs): the OUT wave list grows
  from 4 to 8 — `Sin/Tri/Saw/Sqr` plus `Pul25`/`Pul75` (25%/75%-duty pulses; the square `CCR` is now
  `(ARR+1)*GenDuty/100`, OEM was a fixed 50%), `Noise` (analog DAC/DMA path with `WfBuf` refilled by a
  PRNG each `GenTick`), and `Sweep` (square that walks the `DGTL` freq table; the FRQ knob = sweep rate).
  No `Menu[]`/`Pop[]` array resize (the bios PRM layout only persists the mutable `.Val`/`.Src`, and
  `Menu[OUT].Max` is a const layout field = `SWEEP`). `GenInit()` re-applies after `LoadParam()`.
  `GEN_DGTL()` (Menu.h) marks the square-family outputs that may use the full FRQ table up to 8 MHz.
- **On-device protocol decode** (`Decode.c`, `DecodeMode()`): **hold Ch (K3) ~0.7 s** → a blocking modal
  logic analyser. `CaptureRaw(trigCh)` walks the FPGA's raw 4096-sample buffer (`SMPL_RPTR`+`FPGA_SmplRd`, far
  deeper than the 360-px `Track[]`) and reduces each sample to a 4-bit logic word in `gLogic[]` — CH C/D
  native digital, CH A/B 8-bit analog thresholded by a **two-pass scan**: pass 1 finds the channel's actual
  peak min/max in the captured buffer, pass 2 reclassifies at the **midpoint with a ±span/8 hysteresis band**
  (≥2 LSB) so noise near the crossing can't fake edges. **Capture is trigger-aligned** (`DecAcquire`): for UART
  it arms a FALLING-edge trigger on the source line at the auto-measured midpoint with ~120 samples of
  pre-trigger, so a bursty idle-high line is captured starting AT a start bit instead of landing in the idle
  gap; SPI/I2C free-run (clock-driven, self-framing). Default UART source is **CH A** (analog, thresholded).
  Decoders: **UART** (async, idle-high 8N1; each frame is **stop-bit verified** and re-seeks by one sample on a
  bad stop, with an **idle-gated initial lock** so a window opening mid-byte can't latch onto a data edge —
  this killed the old AA/6A garbage. The **default baud is 9600** (fixed); AUTO is demoted from the default
  (K4 still cycles to it) because at the fixed UART timebase it only frames ≤19200 and a wrong pick forces a
  recapture = a skipped stream window. AUTO *scans every standard rate ≥10 samples/bit and keeps whichever
  frames the most stop-verified bytes, printable count breaking ties*. **SPI** (CLK=C MOSI=A MISO=B CS=D,
  mode 0, MSB-first, sampled on the clock edge), **I2C** (SCL=C SDA=D, START/STOP, addr + ACK/NAK). The
  **capture timebase is auto-set** to ~30 samples/bit for the active UART rate (`PickTimebase`; 100 µs default
  for AUTO), restored on exit — so the UART page works without touching time/div. **Anti-skip**: each capture
  takes ONE acquisition, not two — `DecAcquire` caches the A/B line midpoint (`gLvlMid`/`DecLvlReset`) and
  arms the FALL trigger straight off it, dropping the separate level-measuring pre-fill (~halves the blind gap
  between snapshots); in LIVE streaming `DecRun` takes one capture per frame (no retry — each retry discards a
  whole stream window) and the live loop tick drops to 2 ms (20 ms when held), so the continuous-counter skip
  is much reduced (snapshotting is still inherent — a fast source still skips between windows). The single-shot
  /headless path keeps the full `DEC_UART_TRIES` retry budget. Two views, **default = the green "shell"
  terminal** (header shows `UART CHx <baud> 8N1 L<lines> LIVE/HOLD`), hold K4 → hex grid: a colour-tagged
  hex+ASCII byte grid (10/row, paged), or the shell — a rolling 4 KB console that accumulates bytes across
  captures, **single-spaced** (one newline per frame, not doubled when data already carries CR/LF), **drops
  non-printable bytes**, and skips frames that fail a **`FrameOk` quality gate** (a real line = CR/LF
  terminator + printable text, even "1\r\n"; rejects 1-2-byte burst-tail mis-locks like "H" and high-bit junk).
  The shell has a **left line-number gutter** (running received-line count). Controls: **K1**=run
  (live/hold), **K2** tap=clear console / **hold=exit** (a tap can't exit), **K3** tap=protocol / **hold=UART
  source (A/B/C/D)**, **K4** tap=baud (9600 / 19200 / 38400 / 57600 / 115200 / AUTO) / **hold=view (grid↔shell)**,
  **encoder**=scroll (shell) / page (grid). Exportable via `DLOG`
  (`ds213ctl.py decode-log`); drivable headlessly via `DDEC` (`ds213ctl.py decode`, `scope_decode` MCP; host
  default baud now 9600); the shell text is fetchable post-exit via `TBUF` (`Scope.term_buffer()`). Note: it
  SNAPSHOTS ~13 ms windows of a continuous stream, so a fast continuously-printing source has values skipped
  between captures (inherent). **Decoder hardened + flashed + validated 2026-06-14 (default 9600 +
  single-acquisition anti-skip): live 9600 Arduino counter decoded clean over USB, consistent framing,
  no AUTO flicker.**
- Long-press is detected in the key scanner (`Sys.c` `SysInt`, 20 ms tick): a held key for ~0.7 s sets
  the `LongKey` global (1=K1…4=K4), consumed once in `PollControl()`: K1 `AutoSet`, K2 `ResetChannels`,
  K3 `DecodeMode`.

## Recovery / hardware safety

- Flashing app firmware needs DFU (physical Pause + power-cycle). The host test loop does **not** reflash.
- DFU never touches the bootloader at `0x08000000`, so a bad app flash is recoverable: re-flash any APP
  `.hex`, or do the full stock restore — `recovery/factory_ds213/FLASH_PROCEDURE.md`.
- **FPGA bitstream** (flash `0x08070000`) can only be reliably written over **SWD**, not DFU
  (`docs/FINDINGS.md`). **SWD shares the USB D+/D- lines** — enter SWD-alive mode by holding the **2
  centre buttons at power-on**, and **remove all J-Link leads before using USB** (stray leads →
  `error -71`).

## Conventions

- Keep the OEM diff tiny: `Control.c` is the behavioural addition; touch other `Program/` files only
  when necessary.
- After any control-surface change: rebuild if firmware changed, then run `selftest.py` (live) and
  `test_wire.py` (device-free).
- No new top-level dirs for small tests.

## Repo layout

- Keep the stable `DS213-TRAFOIA/` firmware/package root, build entry point, host imports, recovery scripts and release paths in place. Never move them merely to satisfy layout conventions.
- Root files and allowed docs/groups are declared in `.layout.json`. New support scripts belong under `tools/<job>/`; document them in `docs/code.md` and the README Repo map.
- Keep the README a quick introduction and entry point, with a Docs index and Repo map. Preserve technical detail in topic docs; retain third-party notices and original licence scopes.
- Record moves in `docs/moves.md` and update in-repo references. Report cross-repo dependencies; do not edit other repos without approval.
- Run `python3 tools/checks/dev_checks.py` for layout plus device-free host checks. Live selftests and firmware flashing are separate, hardware-affecting operations; never run them as part of documentation checks.
- Enable the staged-snapshot hook once per clone with `git config core.hooksPath .githooks`, preserving any existing hook chain. The hook checks staged docs/config/content, not unstaged fixes. Local hooks can be bypassed; they are not a security boundary.
- Keep generated build/cache/scratch output out of git. Screenshot generators must use an owned loopback-only synthetic backend and page-only headless capture, never desktop capture or private hardware data.
- Before publication, audit the exact candidate tree, image metadata and commit identities. MIT applies only to original contributions; official vendor source publication does not itself establish an MIT grant for vendor material.
