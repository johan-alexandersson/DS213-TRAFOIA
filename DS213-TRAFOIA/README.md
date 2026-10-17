# scope — DS213 factory oscilloscope, from source

**The firmware for the project's two-fold goal** (standalone scope + live LLM control
over USB). See `docs/DESIGN.md` for the full rationale.

## What this is

A working copy of the **OEM DS213 oscilloscope application source, V1.22** (by
Miniware / e-Design), whose pristine archive is `factory-images/DS213_APP_V1_22 code.zip`.
This copy exists to be **built on Linux and extended** with a host/LLM control hook —
*not* to fork the factory scope's behaviour.

This is the **resident OEM application**: it runs directly under the DS213 DFU bootloader,
links to `0x08008000`, and calls `__BiosInit @0x08000101` to populate the `HwDrvDef Hw`
hardware-driver struct (not a loadable ELF).

## Build

```bash
./build.sh            # -> build/DS213_GCC.{elf,hex,bin}
./build.sh clean      # remove build/ and generated symlinks
```

Requires `arm-none-eabi-gcc` on PATH (validated with 13.2.1). Flash size ~46 KB
(`build/DS213_GCC.bin`) into the 224 KB app slot — ample headroom for the control hook.

## Changes vs the pristine OEM source

**Build ports** (Windows/IAR → Linux/GCC):

1. `Makefile` — include paths converted from `-IProgram\APP` to forward slashes.
2. `build.sh` — creates case-fix symlinks (e.g. `STM32F10x.h`→`stm32f10x.h`) so
   includes resolve on a case-sensitive filesystem. Idempotent, self-maintaining,
   git-ignored. Windows/IAR didn't need these (case-insensitive FS).
3. Dropped the IAR project dirs (`Program/V*.*_IAR/`) and `.icf` to keep this copy
   GCC-focused. The IAR projects remain in the pristine archive.

**Behavioural additions** (kept as a tiny OEM diff, mostly `Control.c` + `Decode.c`):
the host/LLM control channel, on-device protocol decode, front-panel long-presses
(AUTO SET / ZERO ALL / decode), extended generator, zero-offset auto-cal, auto-saved
settings, PC-link toggle, 10x-probe display scaling. The sections below and the
canonical per-feature list in [`../../CLAUDE.md`](../../CLAUDE.md) ("Firmware behaviour
added on top of OEM") describe each.

## Status & next steps

- [x] **G1 (build):** compiles clean from source on Linux. ✅
- [x] **G1 (boot):** DFU-flashed `build/DS213_GCC.hex` (91768 B) to `0x08008000` via
      `recovery/dfuload/dfuload /dev/sdb cp ...`; **boots to the scope UI on real
      hardware (2026-06-12).** ✅ Foundation proven.
- [x] **G2a (control hook, no USB):** `PollControl()` (`Program/APP/Control.c`) wired
      into the main loop (`Main.c` while(1)); auto-steps the timebase via the factory
      `Menu[TIM]→CtrlUpdate→SetBase` path. **Verified on hardware (2026-06-12): the live
      scope changes its own timebase/waveform — injected control works.** ✅
- [x] **G2b (host channel, Transport A'):** host writes `magic + "SET <idx> <val>"`
      to a reserved disk sector (`SectorAmnt-2`); `ControlDiskWrite()` (`Control.c`)
      intercepts it in the MSD path (`AppDisk.c ProgDiskSect` hook) and `PollControl()`
      applies it via `Menu[idx]+UPDT`. Host tool: `host/ds213ctl.py`. **Verified on
      hardware (2026-06-12): `ds213ctl.py set TIM <n>` changes the live scope. No new
      USB descriptor (zero enumeration risk).** ✅
      Note: host mailbox LBA = `amnt-3` (firmware reports SectorAmnt as last-LBA, so
      Linux block count = firmware SectorAmnt + 1).
- [x] **G3a (read-back):** `ReadDiskData` hook returns a response sector;
      `ds213ctl.py get/ping` read config/status back. **Verified on hardware:
      `host/selftest.py` runs 11 set/get/clamp/error assertions unattended, 11/11 pass,
      ~290 ms/cmd round-trip (2026-06-12; later cut to ~95 ms via the O_DIRECT read path —
      see "Transport speed + data validation" below).** ✅
- [x] **G3b (capture export):** **DONE — verified on hardware (2026-06-12).** New control
      command `CAP <trk>` (`Program/APP/Control.c`) snapshots 360 samples of the on-screen
      waveform buffer (`Track[trk + x*4]`, Y-pixel positions 0..200, `0xFF`=no-data;
      trk 0=CH_A, 1=CH_B, 2/3=TRCK3/4) into the response sector (ASCII `CAP <trk> 360` at
      byte 12, 360 binary payload bytes at offset 128). Host:
      `host/ds213ctl.py capture <trk> [-o out.csv]` saves the trace as CSV; `Scope.capture()`
      is the API seam. After DFU-flashing the new firmware, **`host/selftest.py` runs 15/15
      (4 added capture assertions); both channels return 360 valid samples in range, and the
      captured baseline tracks live on-screen vertical-position changes.** Device-free
      `host/test_wire.py` pins the wire format (27/27). Also exposed to an LLM via the
      `host/mcp_factory.py` MCP server (`scope_capture`).
- [x] **G3c (full feature surface + measurement read-back + position/trigger):** **DONE —
      verified on hardware (2026-06-12).** Drives every real-time scope feature *and* reads the
      measurements back to validate against the built-in generator (CH A wired to OUT).
  - **Control all features:** the host names *every* enumerated menu item (coupling, V/div
    ranges, track sources, trigger types, sync mode, timebase, generator wave + frequency, the
    F/T and V meter selectors, run state) in `host/ds213ctl.py` `VALUES` + `ITEM_META`;
    `mcp_factory.scope_list_items` surfaces the whole surface to an LLM. Every enum round-trips
    on hardware (`selftest.py` §9, 47 checks).
  - **Measurement read-back (`MEAS <ch>`):** control command (`Program/APP/Control.c`,
    `MeasChannel`) recomputes the on-screen auto-measurements for an analog channel using the
    firmware's own math (`FPGA_ByteRd` VMAX/VMIN/VAVG, `EffectiveMeasur`, `TimeMeasur`,
    `Int32String`): Vpp/Vmax/Vmin/Vavg/Vrms + Frq/Cyc/Duty/TwH/TwL, returned as an ASCII
    `key=valUNIT` blob in the response sector. Host: `Scope.measure()`, `ds213ctl.py measure
    <A|B>`, `mcp_factory.scope_measure` (with `values_si` numeric conversion). Device-free
    `host/test_wire.py` pins the wire format (27/27). **Validated on hardware: a 20 kHz
    generator square into CH A reads back Frq 19.7 kHz, Duty 50 %, Vpp 3.34 V; 10 kHz reads
    10.0 kHz / 50 %.**
  - **Position + trigger (`YN`/`VT`):** the per-track vertical position `Yn[ch]` and trigger
    level `Vt[ch]` live in side arrays the factory UI updates outside `Menu[]`, so they are not
    reachable via `SET`. New `YN <ch> <val>` / `VT <ch> <val>` commands write them and re-apply
    (`Scope.position()` / `Scope.trigger_level()`; `ds213ctl.py ypos`/`trig`;
    `mcp_factory.scope_set_position`/`scope_set_trigger`). This is what moves a clipped DC trace
    on-screen — e.g. centre a DC square so it reads with flat tops instead of AC-coupling
    overshoot.
  - **Autoscale + screenshot (host):** `Scope.autoscale()` (`ds213ctl.py autoscale`,
    `mcp_factory.scope_autoscale`) picks the finest V/div at which the trace is fully on-screen
    (verified via the measurement itself, not just pixels) so Vmin/Frq/Duty are valid — a
    clipped trace yields false edges and a wrong frequency. `host/screenshot.py`
    (`ds213ctl.py screenshot`, `mcp_factory.scope_screenshot`) renders a device-faithful PNG
    (graticule + colored traces + the live measurement readouts) from `Scope.snapshot()`.
  - Full loop verified end to end by `selftest.py` (**75/75 on hardware, 2026-06-12**).
- [x] **G4 (PC GUI):** **DONE — verified against the live device (2026-06-13).** `host/gui.py` is a
      zero-dependency (stdlib `http.server`, no Qt/Tk/Flask/numpy) browser oscilloscope on top of the
      `Scope` control channel: a live `<canvas>` graticule + colored traces (same pixel mapping as
      `screenshot.py`), the scope's own measurement readouts, and a control panel built from
      `ds213ctl`'s `ITEMS`/`VALUES`/`ITEM_META` that drives every menu item, the generator,
      autoscale, run/hold and the position/trigger side-knobs. `--synthetic` runs the whole UI with
      no hardware. Trace refresh is a steady ~1-2 Hz (control channel is ~0.3 s/command). Endpoints
      (`/api/meta|menu|traces|meas`, POST `set|autoscale|position|trigger`) all validated on
      `/dev/sdb`, incl. live 4-track gating (TRK3/TRK4 appear when T3S/T4S enabled). This closes
      `docs/DESIGN.md` goal 3 — all three goals met.

## Automated testing

After a one-time `host/99-ds213.rules` install (udev, no more sudo), the control
surface is testable with no hardware fiddling and no reflash:

```bash
python3 host/test_wire.py            # 27 device-free wire-format assertions, exit 0/1
python3 host/selftest.py             # 75 live assertions (control surface + MEAS + YN/VT), exit 0/1
python3 host/ds213ctl.py ping        # PONG
python3 host/ds213ctl.py --list      # every controllable item + its named values
python3 host/ds213ctl.py set OUT SQR # named values, e.g. generator -> square wave
python3 host/ds213ctl.py set FRQ 20KHz
python3 host/ds213ctl.py capture 0 -o ch_a.csv   # waveform export (CSV)
python3 host/ds213ctl.py autoscale A # put CH A on-screen so its measurements are valid
python3 host/ds213ctl.py measure A   # Vpp/Frq/Duty/... — the scope's own numbers
python3 host/ds213ctl.py ypos A 100  # vertical position; trig A 128 = trigger level
python3 host/ds213ctl.py calibrate   # zero-offset auto-cal (CAL fw); ~15 s, inputs open
python3 host/ds213ctl.py screenshot -o shot.png  # render the scope view (static PNG)
python3 host/gui.py                   # live browser GUI -> http://127.0.0.1:8213 (stdlib only)
python3 host/gui.py --synthetic       # same GUI, no hardware (fake signal, for UI work)
python3 host/ds213ctl.py capall       # all 4 tracks in ONE round-trip (needs CAPA firmware)
python3 host/ds213ctl.py scrn         # probe: can the LCD GRAM be read back? (needs SCRN firmware)
python3 host/ds213ctl.py decode-log -o cap.txt   # export the last on-device UART/SPI/I2C decode (DLOG fw)
```

### Transport speed + data validation (2026-06-13)

The control channel was the GUI's bottleneck. Two host-side fixes (no reflash) cut a
2-channel live frame from **~880 ms to ~174 ms (~1.1 Hz -> ~5.7 Hz)**:
- **Reads via a persistent `O_DIRECT` fd** (`host/ds213ctl.py`) fetch the response sector
  straight off the USB device (~6 ms, always fresh) instead of flushing the whole block
  cache and re-fetching (~80 ms in the poll loop). Falls back to `BLKFLSBUF` where
  `O_DIRECT` is unavailable. Writes stay a fresh `O_RDWR|O_SYNC` fd (that is what reliably
  issues the command sector instead of letting the kernel coalesce it away).
- **Response validation** (`Scope._exchange`): a reply is accepted only when the sequence
  has advanced *and* the response verb + echoed args match the command sent. This fixes a
  stale-cache race where e.g. a `PING` could read back a leftover `MEAS` reply, and is the
  data-integrity guarantee the GUI surfaces per-frame. Dropped commands are re-issued
  (~250 ms) instead of stalling a full timeout.

The GUI shows a per-frame integrity line (valid sample count / range / clip flag) and a
**device PNG** button that renders the device-faithful view (`screenshot.py`) from device
data and downloads it — a real "what the scope is showing" screenshot for validation.

### Firmware speed-up + TRUE device-screen screenshot (flashed + HW-verified 2026-06-13)

`Program/APP/Control.c` adds three commands (in `build/DS213_GCC.hex`; the host auto-detects
each and falls back cleanly on older firmware):
- **`CAPA`** — all four track buffers in one response sector (`CPA 4 1440`). The GUI's
  `capture_all()` uses it when present, halving a live frame: **2-ch frame 206 ms -> 103 ms
  (~10 Hz)**. Host: `ds213ctl.py capall`, `Scope.capture_all()`.
- **`SCRN`** — 16 GRAM pixels back as RGB565 hex, the feasibility probe. On this unit it came
  back **LIVE** (real palette colours, e.g. `0x07FF` = the yellow trace), proving the LCD RD
  strobe works. Host: `ds213ctl.py scrn`, `Scope.screen_probe()`.
- **`SROW <y> <x0> <w> <n>`** — reads `n` LCD rows back from GRAM as binary RGB565. The host
  stitches all 240 rows into a **TRUE pixel-for-pixel screenshot of the physical screen**
  (graticule, traces, menu text, measurements — everything the device draws), 400x240 in
  ~6.7 s. The panel is **BGR565** and GRAM reads come out **bottom-to-top**, both undone in
  `screenshot.device_image()`. Host: `ds213ctl.py devshot -o screen.png`,
  `Scope.device_screen()`; the GUI **real LCD** button (`/api/devscreen`) downloads it.

```bash
python3 host/ds213ctl.py devshot -o screen.png   # TRUE LCD screenshot (real pixels)
python3 host/ds213ctl.py scrn                     # GRAM read-back probe (DEAD/LIVE)
python3 host/ds213ctl.py capall                   # all 4 tracks, one round-trip
```

This is distinct from the host **reconstruction** (`screenshot.py render`, the GUI *device PNG*
button), which redraws the view from the trace+menu data; `devshot` is the actual framebuffer.

Re-flash after a `build.sh`: enter DFU (remove any J-Link leads first — they cause `-71` USB
enum failures; power off, hold Pause, power on -> `/dev/sdb` shows "DFU Disk"), then
`recovery/dfuload/dfuload /dev/sdb cp build/DS213_GCC.hex`, power-cycle.

### Front-panel AUTO SET + ZERO ALL (flashed + HW-verified 2026-06-13)

Two front-panel long-presses make the **standalone** scope usable without a PC (`Program/APP/Control.c`,
long-press plumbing in `Program/APP/Sys.c` → `LongKey`, consumed in `PollControl()`):

- **Hold Run (K1) ~0.7 s → `AutoSet()`.** AC-couples both inputs, sweeps each channel's range
  coarse→fine to find the live one(s) (a real signal rails at fine gains, so the finest non-clipping
  range frames it), centres each trace so no edge is cut off, and arms a mid-trace rising trigger on the
  strongest channel. A short Run tap while it runs cancels; it shows `AUTO none`/`AUTO t/o` and restores
  the prior state if nothing is found or it times out (~6 s). Runs **blocking** (like the factory
  `Correction()`): drives hardware with `CtrlUpdate()` and reads live min/max with `FPGA_ByteRd`,
  re-arming each frame via `SmplStart()` + waiting `ScrnF` — the draw loop is paused so it can't rely on
  it. Every change also sets `Flg |= UPDT` so the on-screen menu indicators stay in sync.
  - **Auto-timebase is NOT in firmware** — the period math reads the drawn `Track[]`, which doesn't
    refresh while blocking. AutoSet leaves the user's timebase; use the GUI **Auto Set** button (host-side
    autoset, `gui.py`) or the encoder.
- **Hold Menu (K2) ~0.7 s → `ResetChannels()`.** All tracks back to screen centre (`Yn`→100, `Vt`→128);
  the V cursors straddle the middle (`V_1`=112, `V_2`=87 — 100 ±12/13, factory 25 px gap) and the T
  cursors go to the factory columns (`T_1`=90, `T_2`=120).

> The GUI/`screenshot.py` renderers were corrected this session too: `Track[]` Y-pixels are
> **bottom-origin** (high voltage = large value), so both now plot `Y_SIZE - sample` to match the
> physical screen. The GUI also gained an **Auto Set** button (host-side autoset: detect → autoscale →
> centre → trigger), a trigger-level line + per-channel ground markers, and grouped per-channel controls.

### Usability firmware additions (flashed + HW-verified 2026-06-13)

- **Trigger is single-channel + host-selectable.** The scope arms on ONE channel (`Menu[V_T].Src`),
  previously only changeable by the K3 button. `VT <ch> <val>` (`Scope.trigger_level`) now also
  selects `<ch>` as that source (mirrors the K3 sync of V_T/TRG/T_0), so setting a channel's level
  arms the trigger on it. The GUI replaced the two independent Trig A/B sliders with a **trigger-source
  selector + one level slider**.
- **PC link ON/OFF in the settings menu.** New `SPCL` entry in the long-press pop menu (`Menu.c` Pop[],
  `Draw.h` enum, drawn in `Draw.c`). When OFF, `Control.c` (`ControlDiskWrite/Read`, `PollControl`)
  bypasses the control channel entirely — the reserved sectors act as plain disk, zero host
  visibility. Default ON. Persisted.
- **Last-used settings persist across reboot.** The OEM only saved on a manual K4+K2 press, so normal
  changes were lost. `AutoSave()` (`Control.c`, called each main loop) writes the existing `{SN}PRM`
  profile via `SaveParam()` ~3 s after settings stop changing (checksum-debounced, plus once after
  boot). Verified: TIM/OUT/FRQ/SYN survive a power-cycle.
- **Speaker volume default 10%** (was 50%; `Menu.c` Pop[SVOL]). Migrated safely for existing units via
  a new app-schema version byte appended to the PRM — `PARAM_VER` is NOT bumped, so factory
  calibration (`Diff[][]`/`Gain[][]`/`Slope[]` in the same file) is preserved (`File.c` SaveParam/
  LoadParam, `APP_VER`).

> **Note on valid measurements:** the on-screen auto-measurements (Vmin/Vrms/Frq/Cyc/Duty) only
> read correctly when the *whole* waveform is within the visible band. A clipped trace returns
> the firmware's `----` overflow marker and produces false edges (wrong frequency). Run
> `autoscale` (or position with `ypos`) first. AC coupling centres a trace but adds the
> characteristic square-wave overshoot/droop; DC coupling + `ypos` gives flat tops. `SYN NORM`
> holds the display until a trigger event — use `SYN AUTO` for a free-running trace.
>
> **Over-range is worse than a clip:** if the signal Vpp exceeds the screen full-scale (`8 × V/div`)
> the analog front-end saturates and the reading *collapses to a small wrong value* (it does not rail or
> show `----`) — e.g. a 2.5 V square at 0.2V/div reads ~88 mV. The reading is correct at every range
> where the signal fits (2.5 V reads right at 2V/1V/0.5V/div); it breaks the moment you go finer than the
> signal. This also fools `autoscale`. `AC10`/`DC10` is display-scaling only and does **not** extend the
> input range — use a real 10x attenuating probe for large signals.

### Extended generator + on-device protocol decode (2026-06-13)

Turns the standalone scope into a fuller bench instrument — no PC needed.

- **Generator extras** (`Sys.c` `GenApply`/`GenTick`, OUT/FRQ knobs; **flashed + HW-verified**). The
  OUT wave list grows from 4 to 8: `Sin/Tri/Saw/Sqr` plus `Pul25`/`Pul75` (25%/75%-duty pulses — the
  square `CCR` is now `(ARR+1)*GenDuty/100`, OEM was a fixed 50%), `Noise` (analog DAC/DMA with `WfBuf`
  refilled by an xorshift PRNG each `GenTick`, in place so the DMA isn't churned), and `Sweep` (square
  walking the `DGTL` freq table; the FRQ knob sets the sweep rate). No `Menu[]`/`Pop[]` array resize
  (the bios PRM only persists the mutable `.Val`/`.Src`; `Menu[OUT].Max` is a const layout field).
  Verified on the loopback: SQR → exact 50% duty + 10.0 kHz/19.7 kHz (DC coupling), PUL25 high-time =
  25 % of the period, Noise → random samples (stdev ~16, Vpp 2.9 V), Sweep → output present. The live
  `selftest.py` gen check now measures under **DC** coupling (AC overshoot created false edges that read
  wrong Frq/Duty even though the output is exact) → **75/75**.
- **On-device protocol decode** (`Decode.c`, `DecodeMode()`; **hardened + flashed + HW-verified
  2026-06-14** on a live 9600 UART counter, decoded clean over USB). Hold **Ch (K3) ~0.7 s** → a blocking
  modal logic analyser: trigger-aligned deep-buffer capture (`CaptureRaw`, FPGA 4096-sample buffer), two-pass
  hysteresis thresholding for analog CH A/B, UART/SPI/I2C decode with a green shell terminal + hex grid view,
  auto-timebase, default baud 9600, single-acquisition anti-skip. Drivable headlessly (`DDEC`/`scope_decode`)
  and exportable (`DLOG`/`decode-log`). **Full canonical description** — keys, FrameOk quality gate, AUTO baud
  scan, anti-skip internals — is in [`../../CLAUDE.md`](../../CLAUDE.md) ("On-device protocol decode"); the
  control-channel commands (`DDEC`/`DLOG`/`DBIT`/`TBUF`) are in its "Control channel" section.
- **AutoSet first-pass fix** (`Control.c`): the first sweep read a small swing and picked too coarse a
  range, working only on a second run. Two causes, both fixed: (1) the one-time DC→AC settle was bumped
  400 → 900 ms (`AUTO_AC_mS`) for the high-pass cap to finish charging; (2) the per-range step itself —
  after `AutoItem` changes the gain, the *first* captured frame is still contaminated by the old gain, so
  `AutoMinMax()` now takes **two** captures and keeps the second (settled) one. (Built; first-pass HW
  re-verify pending a flash.)
- **Zero-offset auto-calibration, hardened** (`Main.c` K3 handler + `Calibrat.c`; **flashed + HW-verified
  2026-06-13, grounded CH A**: **8/10 ranges (50mV..10V) calibrate to ±2 px** of centre after `calibrate`).
  Three sub-fixes were needed beyond just re-enabling `Correction()`:
  1. **`Correction()` robustness** (`Calibrat.c`): the OEM per-range loop did `Diff += (n-VAVG)` once per
     `n`, which on a railed range pushes a ~-235 step that **u16-underflows** `Diff` and never converges,
     so the `if(AbsA>2) Diff=old` line **restored the bad default** — the most sensitive ranges never
     calibrated. Replaced with an **adaptive-step seek** (cap tapers 16→4→1 as the error shrinks, so the
     high-gain ranges don't overshoot), `Diff` floored to `[0,1023]`, and **always keep the best value
     seen** (never restore — best is seeded from the old coeff so it's never worse).
  2. **CAL trim clamp widened** (`Menu.c`): `Menu[CAL]` Min/Max 350/480 → **256/768** (~±62 px → ~±240 px
     of manual trim authority), so a far-off range can actually be pulled to centre by hand.
  3. **`GDIF`/`SDIF` control commands** (`Control.c`): read/set `Diff[ch][range]` over USB
     (`ds213ctl.py getdiff/setdiff`, `Scope.get_diff/set_diff`) — host-side per-range offset trim +
     diagnostics, more authority than the on-device knob.
  **Hardware limit found:** **10mV and 20mV cannot be zeroed on this unit** — even AC-coupled (input = true
  0) they sit railed/+55 px, and 10mV won't move with *any* offset or position. The front-end amplifier's
  intrinsic offset, referred through the high gain, needs `posn < Diff+CALIBRAT(Slope,100)`'s 211 floor,
  which the offset DAC can't reach at the centre detent (the OEM defaults railed them too). Not
  firmware-fixable; it's an analog-range limit of the two most sensitive ranges. Persist a calibration
  with **K4+K2** (SaveParam) or any menu change (AutoSave writes the full PRM incl. `Diff[]`). The
  factory `Correction()` cal (recomputes the per-range `Diff[]` offsets + `Slope[]`) was wired to
  **hold K4 + tap K3** but gated behind `Hw.LicenceOk` — on an unlicenced unit that combo *powered the
  scope off* instead of calibrating, so the per-range offsets stayed uncalibrated and the trace baseline
  jumped each time the V/div range changed (with no signal applied). The licence gate is removed: K4+K3
  now always runs `Correction()`. Also exposed over the control channel as `CAL` (`ds213ctl.py
  calibrate`, `Scope.calibrate()`, `mcp_factory.scope_calibrate`) — blocking ~15 s; leave the inputs
  open/grounded. `Menu[CAL]` is still the *manual* per-range trim (encoder → `Diff[Track][Range]`).

Flashing NEW firmware still needs DFU (power off, hold Pause, power on; then
`dfuload /dev/sdb cp build/DS213_GCC.hex` - no sudo). SWD (`host/flash.sh swd`)
does NOT avoid this: DS213 SWD shares the USB D+/D- lines, so it needs the 2-button
SWD-alive power-on and the leads off for USB - more fiddly than DFU, not less.

## Recovery

Flashing here uses the normal factory-update path and is reversible: DFU + reflash any
stock image from `factory-images/DS213 APP 1.2x .../DS213AppV1.2x.hex`.

## Suggestions & next steps

- [x] **Verify protocol decode on a live signal end-to-end** (`Decode.c`) — **done 2026-06-14**: live 9600
  Arduino UART counter on CH A decoded clean over USB (host `decode`/`TBUF`), consistent framing, default
  9600 + single-acquisition anti-skip, no AUTO flicker. SPI/I2C still only bench-checked, not on a live bus.
- [ ] **Confirm `CaptureRaw()`'s double buffer read is valid** (`Decode.c:CaptureRaw`) — pass 1 (peak
  min/max) and pass 2 (classify) each reset `SMPL_RPTR=0` and re-read the same acquisition. If the FPGA
  can't re-read a captured buffer, the thresholds degrade to an approximate second acquisition; verify on
  hardware that both passes see identical samples (else cache pass-1 analog bytes instead of re-reading).
- [ ] **Decode is snapshot-based, not a continuous monitor** — each capture is an independent FPGA
  acquisition, so the shell console can drop/duplicate data between frames (mitigated by the identical-
  snapshot dedup in `TermAppend`). True gap-free streaming would need continuous FPGA capture, which the
  hardware path here doesn't provide; note this for users expecting a real serial terminal.
- [ ] **Flag over-range in MEAS instead of reporting a collapsed number** — when the input exceeds
  `8 × V/div` the reading silently collapses small (see the over-range note above) and even fools
  `autoscale`. Hard to detect from min/max alone (it does not rail), but a heuristic — e.g. the trace
  pinned near centre with near-zero swing *after* a coarse range showed a large swing — could return an
  `OVER` marker (`Control.c MeasChannel`, `host autoscale` in `ds213ctl.py`).
- [ ] **Fix the dropped voltage unit on 3-digit sub-unit values** — a measurement like Vmin 160 mV
  renders as `+160` with no unit because `Int32String_sign` returns the `decPos=3` ("--"/empty) band;
  affects the device on-screen path (`Menu.c` `V_UNIT[Num.decPos]`) and host (`Control.c` `cVU`). Cosmetic.
- [ ] **Firmware auto-*timebase*** — `AutoSet()` deliberately leaves the timebase (period math reads the
  drawn `Track[]`, dead while it blocks). Either drive one acquisition+draw inside the loop, or convert
  AutoSet to a non-blocking state machine in `PollControl()` so `TimeMeasur` works, then frame ~3 cycles.
- [x] **GUI: graceful disconnect/reconnect** — `LiveBackend` no longer `SystemExit`s; it starts even with
  no disk and every device call runs through `_io()`, which catches `OSError` (unplug) + reconnects via
  `find_scope_disk()` and reports a connection state. `/api/traces` carries `conn`; the header shows
  "device disconnected — searching…" and recovers on its own.
- [x] **GUI: per-channel Autoscale centres Y + reflects it** — `backend.autoscale()` now also runs
  `_center_vertically()` and returns `{range, yn}`; the `Autoscale A/B` buttons move the Y-pos slider to
  the reported Yn (Yn stays write-only on the device, so the host reports what it picked).
- [x] **GUI: double-tap a slider → default** — `sliderRow(..., {dflt})` snaps V_T / Y-pos to 100 on
  double-tap and fires the device write.
- [x] **GUI: save-waveform CSV** — `Recorder` (manual / duration / single-shot) captures live frames
  server-side; `Save CSV` downloads `Time(s),CHA(V),CHB(V)` with a metadata header. Pixels → volts via the
  per-frame V/div (25 px/div) and Yn ground; time via TIM sec/div (30 px/div).
- [ ] **Verify the PCLink pop-menu layout on-screen** — the `Pop[]` y0 values were re-spaced and the
  `UpdtPopMenu` loop bumped to `i<8` (`Menu.c`, `Draw.c`) without seeing the panel; confirm rows aren't
  cramped/overlapping and tweak y0 if so (cosmetic only — gating/persistence already verified).
- [ ] **Add device-free wire tests for `CAPA`/`SROW`/screen-row parsing** — `host/test_wire.py` covers
  only `parse_cap_response`/`parse_meas_response`; the `capture_all()` and `screen_rows()` inline
  parsers and `gui.track_integrity()` have no unit coverage.
- [ ] **Speed up `devshot`** — 240 rows at 4/round-trip is ~6.7 s; `EXT_MAX=3200` already allows 4×400 px
  rows, so the limiter is round-trips. Consider a wider/region `SROW` or only re-reading changed rows
  (`Program/APP/Control.c` SROW, `host/ds213ctl.py:device_screen`).
- [ ] **Document the auto-save vs host-mounted-disk interaction** — `AutoSave()` rewrites the `{SN}PRM`
  file (+`BAK`) on the 8 MB USB disk; if the host OS has that disk mounted, a firmware-side write can
  desync the host's FAT cache. The debounce limits frequency, but note it for users who mount the disk.

> **Skill (scaffolded):** the build→DFU→power-cycle→`selftest` loop is codified as the `ds213-flash`
> skill (`.claude/skills/ds213-flash/SKILL.md`) — builds `scope`, walks DFU entry incl. the
> J-Link-leads `-71` gotcha, finds the DFU disk, `dfuload cp build/DS213_GCC.hex`, prompts the
> power-cycle, runs the tests. Fires on "flash the scope / reflash firmware".
