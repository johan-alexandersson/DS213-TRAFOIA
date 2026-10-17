# DESIGN.md — DS213 two-fold scope (target & rationale)

> This file is the *target & rationale*. **All three goals below are built and hardware-verified.**
> Canonical status: `docs/FINDINGS.md`; live gate checklist: `DS213-TRAFOIA/README.md`.

## The goal (two-fold, one device)

1. **Standalone oscilloscope.** Boots and shows live CH1/CH2 on the device's own
   screen, fully usable with **no PC attached**. Factory-scope UX.
2. **Live LLM control over USB.** A host/LLM can **read and change** scope config
   (timebase, trigger, input range/couple, channel, gen freq/duty) **while the device
   screen keeps updating in real time** — concurrent view+edit, not exclusive modes.
3. **PC GUI** — same control surface from the desktop. **DONE** — `DS213-TRAFOIA/host/gui.py`
   (stdlib-only browser GUI on the `Scope` control channel; live traces + measurements + control panel).

## Decision: extend the factory scope source (Path FACTORY)

We have the **complete OEM source** for the factory app, V1.22 (archive
`factory-images/DS213_APP_V1_22 code.zip`; working copy committed at `DS213-TRAFOIA/`) —
`Program/APP/{Main,Menu,Sys,Draw,Process,Calibrat}.c`, BIOS/HW layer in `Program/PUBLIC/`,
USB stack in `Program/MSD/`, a GCC `Makefile`, and linker `STM32F103VCT6_APP.ld`. Builds on this host with
`arm-none-eabi-gcc 13.2.1` (already installed) → `.hex` for DFU to `0x08008000`.

This was chosen over the alternative custom-kernel route (reimplement the scope UI as a loadable ELF,
build an `OSC::*` RPC stack, and fight the ELF loader / RAM ceiling / WebUSB enumeration): the factory
path delivers goal 1 **for free** (it *is* the real scope, native UI always live), exposes config as
existing C setters, builds with `make`/GCC today, and flashes via the normal reversible DFU path. The
kernel route was prototyped and removed (recoverable from git history) — its WebUSB RPC never enumerated.

Same hardware world either way: resident DFU bootloader at `0x08000000`,
`__BiosInit @0x08000101` fills `HwDrvDef Hw` (`Main.c:80`). The factory app is the
resident APP at `0x08008000` (linker `ROM ORIGIN=0x08008000, LEN=224K`).

## Architecture (Path FACTORY)

The factory main loop is a clean cooperative `while(1)` (`Main.c:138`): update menu,
sync display, handle keys/encoder. **Goal 2 = inject one `PollControl()` call into
that loop** — it reads any pending host command, calls the existing setter, optionally
streams samples back. The native scope keeps drawing every iteration (goal 1 + "see
while controlling", both free).

```
boot → __BiosInit @0x08000101 → device init → USB_Init (MSD) → FAT init
while(1):
  UpdtMainMenu(); DispSync();   // native scope UI — always live on screen
  handle keys/encoder           // physical controls still work
  PollControl();                // NEW: read host cmd → Set*/stream → reply
```

### Config surface already in-source (`Program/APP/Sys.h`)
- **Scope:** `SetRangeA/B`, `SetBase` (timebase), `SetOffsetA/B`, `SetTriggTyp`,
  `SetPreSmplDpth`. Live state lives in `Menu[]`.
- **Capture readout:** `SmplStart`, `FPGA_SmplRd`, `FPGA_DataRd`, `FPGA_WordRd`
  (the trace-draw path already reads the sample buffer ⇒ export is reachable).
- **Signal gen:** `SetDgtlFrq`, `SetAnlgFrq` (+ `Hw.pFout_*` registers).
- An LLM "edits config" = call these setters; "reads config" = report `Menu[]`.

### USB control channel — the only net-new subsystem
Factory USB is **mass-storage only**: `0483:5720`, class 0x08, bulk EP1-IN / EP2-OUT
(`Program/MSD/USB_desc.c:45–73`). Two transports:
- **Transport A — command-file over the existing FAT disk** (low risk, no descriptor
  change). Host writes `CMD.TXT`; `PollControl()` parses it, runs setters, writes
  `RESULT`/`CSV`. Reuses working `File.c`/`FAT12.c`/`AppDisk`. No driver/Zadig. Use
  first to prove the loop end-to-end.
- **Transport B — composite device: add CDC or vendor/WebUSB interface** alongside MSD
  for real-time RPC. More USB work, but it's the live channel the **PC GUI** rides on.

> **As shipped (Transport A′):** the command/response channel uses a **reserved sector** of
> the existing MSD disk (mailbox LBAs, `Control.c` `ControlDiskWrite/Read`), not `CMD.TXT`/FAT
> files — same low-risk, no-new-descriptor path. Transport B was never needed (`FINDINGS.md`
> "Open / optional"). The PC GUI rides Transport A′. Wire detail: `CLAUDE.md` "Control channel".

## Delivered beyond the core goal
The control channel proved out, so the host stack is real (not synthetic-only): the PC GUI
(`DS213-TRAFOIA/host/gui.py`), the MCP/LLM surface (`host/mcp_factory.py`), one-round-trip
all-track capture (`CAPA`), and a true device screenshot read back from LCD GRAM are all done and
hardware-verified.

Goal 1 (standalone) also gained usability the OEM lacked: **front-panel long-presses** — hold Run =
AUTO SET (find signal → autoscale → centre → trigger), hold Menu = ZERO ALL (tracks + cursors to
default), hold Ch = UART/SPI/I2C protocol decode — plus an **extended signal generator** (8 waveforms
incl. pulse/noise/sweep), zero-offset auto-calibration, auto-saved settings and a PC-link on/off toggle.
These run entirely on-device, no PC. Details: `DS213-TRAFOIA/README.md`, `docs/FINDINGS.md`
("Firmware internals").

## Version note
Source is V1.22; restored hardware ran factory V1.27 (`FINDINGS.md`). V1.22 is close
enough to build/modify/flash; can move to 1.27 later if a delta matters. Recovery from
a bad flash = DFU + reflash any stock `factory-images/.../DS213AppV1.2x.hex`.
