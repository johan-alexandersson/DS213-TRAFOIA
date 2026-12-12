---
name: ds213-flash
description: Build the scope firmware and flash it to the DS213 over DFU, then verify on hardware. Use when the user asks to flash/reflash the scope, ship firmware, DFU-load a new build, or "build and flash the DS213". Covers the build → DFU-entry → dfuload → power-cycle → selftest loop and the J-Link-leads -71 gotcha. DS213 ONLY.
---

# ds213-flash — build, DFU-flash, verify the DS213

The repeatable way to ship firmware in this repo. **DS213 ONLY** — never build/flash for DS203,
LA104, or any other device. Canonical references: root `CLAUDE.md`, `DS213-TRAFOIA/README.md`,
`docs/FINDINGS.md` ("Recovery / DFU notes").

## What this does

`build.sh` → `build/DS213_GCC.hex` → DFU-load to the APP slot `0x08008000` → power-cycle → run
`selftest.py` on the live device. The DFU bootloader at `0x08000000` is never touched, so a bad app
flash is fully reversible (re-flash any APP `.hex`).

## Hard prerequisites

- **`arm-none-eabi-gcc`** on PATH (13.2.1 verified).
- **Remove ALL J-Link / SWD flying leads from the scope before USB.** The SWD pads are the USB D+/D−
  lines; stray leads corrupt enumeration (`descriptor read/64, error -71`). This is the #1 flash failure.
- DFU **cannot** be entered from software. `RST`/`Scope.reboot()` reboots into the APP, not DFU — the
  bootloader gates DFU on the physical Pause-at-power-on. **The user must hold a button.** Do not promise
  a button-free flash.

## Procedure

### 1. Build
```bash
DS213-TRAFOIA/build.sh            # -> DS213-TRAFOIA/build/DS213_GCC.hex
```
Stop here if the build fails — report the compiler error; do not attempt to flash a stale hex.

### 2. Enter DFU mode (USER does this — instruct, then wait)
Tell the user, verbatim:
> Power the DS213 **off**. **Hold Pause** and power it **on**. It enumerates as a removable
> "DFU Disk". (Remove any J-Link/SWD leads first.)

### 3. Find the DFU disk
Do not assume `/dev/sdb`. Identify the freshly-appeared removable disk:
```bash
lsblk -dno NAME,SIZE,RM,MODEL | grep -i ' 1 '    # RM=1 removable; the DFU disk is small (~8 MB)
```
On macOS use `diskutil list external physical` and look for `DFU_V3_…` (2.1 MB, 512-byte blocks).
Confirm the device node (e.g. `/dev/sdb`) with the user if more than one removable disk is present.
Flashing the wrong block device is destructive — when unsure, ask.

### 4. Flash
```bash
recovery/dfuload/dfuload /dev/sdb cp DS213-TRAFOIA/build/DS213_GCC.hex
```
(`dfuload` is built from source under `recovery/dfuload/`; build it there if missing.)

On macOS, unmount first, and have the user run it in their own terminal (sudo needs a password):
`diskutil unmountDisk /dev/diskN && sudo recovery/dfuload/dfuload /dev/diskN cp <hex>`

**Check the bootloader's verdict before power-cycling:** once the DFU disk remounts, its root holds
`A.RDY` (accepted) or `A.ERR` (rejected). `dfuload` finishing without errors does not prove success.

### 5. Power-cycle (USER does this)
> Power the DS213 off and on again (**no buttons**) — it boots the scope.

### 6. Verify on hardware
```bash
python3 DS213-TRAFOIA/host/test_wire.py     # device-free wire format (fast sanity, exit 0/1)
python3 DS213-TRAFOIA/host/selftest.py      # live HW regression (~75 assertions, exit 0/1)
```
`selftest.py` needs the generator OUT looped to CH A for the gen-signal assertions; without the
loopback wire those specific checks fail as expected (environmental, not a firmware regression — say so).
Report the PASS/FAIL line verbatim. No sudo needed once `host/99-ds213.rules` (udev) is installed.

## Recovery if it goes wrong

A bad app flash is reversible (DFU never touches the bootloader): re-flash any APP `.hex` the same way,
or run the full stock restore — `recovery/factory_ds213/FLASH_PROCEDURE.md`.

## Rules

- DS213 only. Never flash a DS203/LA104 image or linker layout.
- Never flash an unbuilt or failed-build hex.
- Confirm the block device before `dfuload cp` — it writes raw to the node.
- The two button steps (DFU entry, power-cycle) are the user's; instruct and wait, don't fake them.
