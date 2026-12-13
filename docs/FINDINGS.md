# Findings — DS213 hardware, flash map, recovery, status

Technical facts and constraints discovered working with the Miniware DS213. Canonical status for the
firmware is here; the live feature/gate detail is in `DS213-TRAFOIA/README.md`.

## Status (2026-06-13): scope — WORKING, all goals met

`DS213-TRAFOIA/` builds the Miniware OEM scope app (V1.22) from source on Linux (`build.sh`,
`arm-none-eabi-gcc` 13.2.1), DFU-flashed to `0x08008000`, and boots the scope UI. A host **control
channel** (`Program/APP/Control.c`) sets/reads every config item, captures waveforms, reads the scope's
own measurements, drives position/trigger, and grabs a true device screenshot — live, while the screen
keeps running. It rides a **reserved sector of the USB mass-storage disk** (no new USB descriptor → no
enumeration risk). Verified on hardware: `host/selftest.py` ~75/75, device-free `host/test_wire.py`
27/27. Both project goals (standalone scope + live LLM control), plus the PC GUI (`host/gui.py`), are
met. Mailbox LBAs (8 MB / 4096-block disk): cmd `blkcount-3` (=2045), rsp `blkcount-4` (=2044) —
firmware reports `SectorAmnt` as the LAST LBA, so the Linux block count = firmware `SectorAmnt + 1`.

The standalone scope also gained **front-panel long-presses** (HW-verified 2026-06-13): hold **Run** =
AUTO SET (autoscale + centre + trigger), hold **Menu** = ZERO ALL (tracks + cursors to default), hold
**Ch** = UART/SPI/I2C protocol decode (modal logic analyser with a live "shell" terminal view + host
log export; **hardened + HW-verified 2026-06-14** on a live 9600 UART counter decoded clean over USB,
default baud 9600 + single-acquisition anti-skip; also drivable headlessly via `DDEC`/`scope_decode`).
See "Firmware internals" below, `DS213-TRAFOIA/README.md`, and the canonical decode description in
`CLAUDE.md`.

**Zero-offset auto-calibration** (HW-verified 2026-06-13): the trace baseline shifted when changing V/div
because the per-range offset coefficients `Diff[CH][Range]` were uncalibrated. The factory `Correction()`
routine fixes this — re-enabled (was licence-gated on **K4+K3**, also `CAL` over USB / `scope_calibrate`)
and hardened so it converges on the sensitive ranges (the OEM single-pass `Diff += (n-VAVG)` underflowed
on a railed range and the restore-on-fail then put the bad default back). Result: **ranges 50mV..10V
calibrate to within ±2 px** of centre. **Hardware limit:** 10mV and 20mV cannot be zeroed on this unit —
even AC-coupled (input = true 0) they sit railed/+55 px and 10mV won't move with any offset or position.
The front-end amp's intrinsic offset, referred through the high gain, needs a DAC position below the
`Diff + CALIBRAT(Slope,100)` = 211 floor at the centre detent; the offset DAC can't reach it (the OEM
defaults railed them too). An analog-range limit of the two most sensitive ranges, not firmware-fixable.
`Diff[ch][range]` is readable/settable over USB via `GDIF`/`SDIF` (`ds213ctl.py getdiff/setdiff`).

Selected OEM-changelog features were back-ported (HW-verified 2026-06-13, no vendor source): **10x
probe** as two extra coupling stops `DC10`/`AC10` on `CPA`/`CPB` (`Val>=3` → shown V/div label and
every measured voltage scale x10; display-only, calibration untouched — confirmed exactly ×10 on
hardware), and a **SaveBuf/SaveCSV anti-freeze** bound on the FPGA buffer-full poll. The ADC-model
parameter-table selection (V1.24/V1.26) was *not* reproduced: it needs the vendor's per-ADC
`Diff[]`/`Gain[]`/`Slope[]` constants, absent from any source here. Live `selftest.py` = **75/75** with
the generator OUT looped to CH A (the gen check now measures under DC — AC overshoot used to red 3 of
them); with no loopback wire the gen-signal assertions fail as expected (environmental, not firmware).

The custom-kernel "llmshell" WebUSB-RPC line that was once carried as a fallback has been removed (it
never enumerated RPC on hardware); it is recoverable from git history if ever needed.

## Hardware & architecture

- **Device:** Miniware DS213 (PCB rev V2.0, see `DS213 V2.0_SCH.pdf`).
- **MCU:** STM32F103VET6 (Cortex-M3, 512 KB flash, 64 KB RAM). DPIDR `0x1BA01477`, IDCODE `0x10036414`
  (STM32F103 high-density), Cortex-M3 r1p1.
- **FPGA:** SRAM-based, drives ADC sampling/timebase. Reconfigured **every boot** from a bitstream in
  flash at `0x08070000`, by the resident bootloader routine `BiosInit @0x08000101` (the app calls it).
- **Flash map:** DFU bootloader `0x08000000`, APP `0x08008000`, FPGA bitstream `0x08070000`
  (size `0x0D800`), LOGO `0x0807D800`.
- **Screen:** 400×240 LCD; its GRAM is readable, which is what makes the true-screenshot path possible.

## Pinout (physical ↔ MCU)

- **Digital ports P1–P4** (top side, 3.3 V): P1 = `PB10` (I2C SDA / UART RX default), P2 = `PB11`
  (I2C SCL / UART TX), P3 = `PB8`, P4 = `PB9`.
- **Analog inputs:** CH1 (A, yellow) and CH2 (B, blue).
- **SWD / USB (shared):** `SWD` pad = SWDIO = `PA13` (pin 72), `SWC` pad = SWCLK = `PA14` (pin 76).
  Tied to the USB data lines via `R59`/`R60` (USB D+ = PA13, D− = PA14) — see the SWD section below for
  why only one of USB/SWD is active at a time.

## FPGA bitstream — SWD write latches, DFU does NOT

The FPGA bitstream cannot be reliably programmed via the DFU disk on this unit: a DFU `.ADR`/`.bin`
write reports the full clean success markers (`FPGA_CFG.SET`→`.USE`, `STMU_213_018.rdy`) but the FPGA
never configures ("FPGA configuration error" persists). **The fix: write the bitstream directly to flash
`0x08070000` over SWD with J-Link** (`verifybin` = byte-for-byte match), then flash a factory app. After
that the device boots the stock UI normally.

- Recovery tooling: `recovery/factory_ds213/swd_flash.ps1` (`-Probe` to verify attach, no arg to
  flash), `swd_probe.jlink`, `swd_flash_factory.jlink`. Flashes `STMU_213_018.bin` → `0x08070000`
  (verified) + a factory app `.hex`; leaves the DFU bootloader untouched.
- The factory FPGA payload is version-independent: `STMU_213_018.bin` is byte-identical across factory
  APP 1.24/1.26/1.27, and `FPGA_CFG.ADR` = `0x08070000` in all. Only the write *method* (SWD vs DFU)
  matters, not the app version.

## SWD attach — the 2-centre-button trick

**USB and SWD share the same MCU lines** (USB D+ = SWDIO/PA13, D− = SWCLK/PA14, via `R59`/`R60`), so
only one can be active at a time. In a normal boot AND in DFU mode, SWD fails ("Failed to initialize
DAP") even though VTref reads ~3.29 V. **SWD only comes alive when you hold the TWO CENTRE buttons at
power-on** — that mode keeps SWJ enabled. No NRST needed (there is no NRST breakout pad). Wire J-Link
VTref→3V3, SWDIO→`SWD` pad, SWCLK→`SWC` pad, GND→GND. BOOT0→3V3 (ROM bootloader) is an alternative
SWD-alive method if the 2-button mode ever fails.

- **Gotcha:** the J-Link tristates SWDIO/SWCLK when no session is open, but **stray flying leads left on
  the SWD pads corrupt USB enumeration** (`descriptor read/64, error -71`) — the pads are the USB D+/D−
  lines. Remove all leads before using USB.

## Recovery / DFU notes

- DFU mode = power off, hold **Pause**, power on → a removable `DFU_V3` disk appears.
- DFU writes only the APP/FPGA/STMU regions; the bootloader at `0x08000000` is never touched, so a bad
  app flash is fully reversible — re-flash any APP `.hex` (e.g. `DS213-TRAFOIA/build/DS213_GCC.hex`)
  or run the full stock restore: `recovery/factory_ds213/FLASH_PROCEDURE.md`.
- On Linux flashing uses `recovery/dfuload/dfuload`; on Windows, `recovery/dfu_write_windows.py`
  (large `.hex` needs the raw writer — a plain Windows file copy is renamed `.ERR`). `.ADR` files copy
  fine; `.bin` needs the raw writer too.

- **The result is in the file name:** after a flash the disk remounts with `A.RDY` (accepted) or `A.ERR`
  (rejected). The host finishing its writes proves nothing.
- **HEX sectors must arrive in order** (seen on `DFU_V3_73C0`, 2026-12-12). Reads of the data area all
  return the last sector received, so the bootloader appears to keep one 512-byte buffer and parse on the
  fly. Writing through macOS's buffered `/dev/diskN` ended in `A.ERR`, with file sector 263 of 0..279
  received last. Writing whole sectors in order to `/dev/rdiskN` gave `A.RDY`; `dfuload` now does this.

## Firmware build notes

- `-Os` plus `-fno-unwind-tables` / `-fno-asynchronous-unwind-tables` keep the image small and free of
  unsupported exception metadata; the linker script `STM32F103VCT6_APP.ld` links the APP at
  `0x08008000`. The scope tree builds with `arm-none-eabi-gcc` via its own `Makefile`/`build.sh`
  on Linux (Windows→Linux build fixes are documented inline in `build.sh`).

## Firmware internals (key scan, acquisition, trace orientation)

Non-obvious facts learned adding the front-panel AUTO SET:

- **Keys / long-press.** `Sys.c SysInt()` is the 1 ms tick; keys are scanned every 20 ms into `nKeySt`
  (active-low bits K1=0x1..K4=0x8), with press edges in `KeyAct` bits 4–7 (`Kn_ACTn`) and release in
  bits 8–11. K1 = Run/Hold, K2 = pop menu, K3 = trigger-source, K4 = the shift modifier (`K4+Kx` combos).
  Long-press is a project addition: a key held ~0.7 s (35 × 20 ms) sets the `LongKey` global, consumed
  in `PollControl()` → `AutoSet()` (K1) / `ResetChannels()` (K2) / `DecodeMode()` (K3). The **K4+K3**
  short combo (in `Main.c`) runs `Correction()` (zero-offset auto-calibration); the factory gated it
  behind `Hw.LicenceOk`, now removed.
- **VMAX/VMIN need a completed capture — and a settled one after a gain change.**
  `FPGA_ByteRd(dev, VMAX/VMIN)` is only valid **after** the FPGA raises `ScrnF` (screen-full); the factory
  re-arms the next capture with `SmplStart()` from `DispSync()` in the draw loop. A **blocking** routine
  (`Correction()`, `AutoSet()`) freezes that loop, so it must re-arm and wait for `ScrnF` itself before
  each read — otherwise it reads stale registers (this is why the first AutoSet once "never detected" a
  signal). Additionally, the **first** captured frame right after a range/gain change (`SetRange` via
  `CtrlUpdate`) is still contaminated by the previous gain (analog settle + the frame already in flight),
  so it under-reads the swing. `AutoMinMax()` (`Control.c`) therefore takes **two** captures and keeps the
  second; without that, AutoSet's first sweep saw a small swing and picked too coarse a range until a
  second run. (The one-time DC→AC settle is a separate `AUTO_AC_mS` = 900 ms delay.)
- **Over-range collapses small, it does not rail.** When the input Vpp exceeds the screen full-scale
  (`8 × V/div`), the analog front-end saturates and its output **collapses toward mid-scale** (small bumps
  near centre) instead of railing top/bottom — so VMAX−VMIN, and every Vpp built from it, reads a tiny
  wrong value (e.g. a 2.5 V square at 0.2V/div reads ~88 mV). Device on-screen and host `MEAS` agree, so
  it is the analog input-range limit, not a firmware/scale bug; the reading is correct at every range
  where the signal fits. This also fools autoscale (it measures the collapsed value). The menu
  `AC10`/`DC10` is display-scaling only and does **not** extend input range — large signals need a real
  10x attenuating probe.
- **`Track[]` Y-pixels are bottom-origin.** Trace samples (and `FPGA_ByteRd` min/max) run **0 = bottom,
  200 = top** — higher voltage is a *larger* value. The device LCD draws them that way; the host
  renderers (`gui.py`, `screenshot.py`) must plot `Y_SIZE - sample` or the trace shows upside-down.
- **`CtrlUpdate(item)` applies one menu item to hardware immediately** (range/coupling/offset/timebase/
  trigger), independent of the draw loop — which is what lets AutoSet drive the scope while blocked. But
  the on-screen menu indicator only refreshes when `Menu[item].Flg |= UPDT` is also set; changing `.Val`
  + `CtrlUpdate` alone leaves the displayed value (e.g. RUN/HOLD) stale.

## Open / optional

- **Transport B (a composite CDC/WebUSB interface) is not implemented and probably not needed.** The
  reserved-sector channel is ~95 ms/cmd host-bound and a live GUI frame is one round-trip (`CAPA`,
  ~10 Hz) — fine for control + the browser GUI. A composite interface would only buy a much
  higher-framerate PC GUI, at the cost of reintroducing USB-descriptor / enumeration risk.

## Known bug — front-panel dial occasionally reverses direction (UNFIXED, 2026-06-15)

One of the two rotary encoders occasionally registers a step in the **wrong direction** while turning.
Cause: the decode in `Sys.c` `SysInt()` (2 ms sample) derives direction from a single A-falling /
B-rising edge with **no quadrature state validation and no bounce rejection** — at a detent, mechanical
contact bounce produces a stray edge that decodes as a reverse step.

The two encoders are **different types** and must be handled differently: one behaves as a normal
quadrature encoder; the other (call it **dial X**) effectively changes *both* lines per detent, so any
decoder that splits that into an intermediate `01`/`10` state misreads the direction (this is *also* the
mechanism of the occasional reversal). Two blind fixes were tried and **reverted** because each broke
dial X — a quadrature transition-table + accumulator (dial X netted to zero → **dead**), and a 2-sample
input glitch-filter (split dial X's both-line change → **one direction only**). A uniform decoder can't
serve both.

**To fix properly:** flash an instrumented build that keeps the stock decode (so the device stays usable)
and adds a hidden ring buffer logging the raw 4-bit encoder state (`EncdInp >> 12`) on every change, plus
a control command to dump it (mirror `TBUF`/`DLOG` in `Control.c`). Capture dial X turning one detent CW
then one CCW, read the two state sequences over USB, and from them build a **per-encoder state machine**
tuned to each dial's actual pattern + rest state. Do NOT attempt another blind/uniform decoder change.
Stock decode is currently shipped (both dials work both ways, reversal present).

## Sampler facts (measured 2026-12-12 on one DS213)

- With trigger type 0 ("none") the FPGA keeps writing round its 4096-sample buffer, and it can be read meanwhile.
  This is how `Record.c` records without gaps.
- The `SMPL_TDIV` register has **11 bits** (0 to 2047). Larger values lose their top bits without an error, and the
  sampler runs too fast. Use `SMPL_PSCL` for slow rates.
- The status bit "empty" is reliable. An empty read does not move the read pointer, but one FPGA can be empty while
  the other is not, so set `SMPL_RPTR` again after one.
- Reading one sample of all channels takes 6.7 µs with `FPGA_SmplRd()` and 5.5 µs with the version in `Record.c`.
  The SPI bus is at its fastest setting, and holding the chip selected does not step to the next sample.
- **Never queue a second SPI byte before reading the first.** An interrupt in between loses one, and the wait for it
  never ends: the scope freezes until it is restarted.

Recording speed, with channels C and D hidden (about 5 s per run, 1 kHz sine, prototype firmware):

| Samples/s | Channels | LCD redraws/s | Lost |
|---|---|---|---|
| 10,000 | all | 62 | 0 |
| 30,000 | all | 51 | 0 |
| 60,000 | all | 29 | 0 |
| 30,000 | A and C | 58 | 0 |
| 77,000 | A and C | 36 | 0 |

The reading limit is about 81,000 samples/s on all channels and 125,000 on one pair.
