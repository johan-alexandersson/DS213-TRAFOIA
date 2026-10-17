# DS213 factory firmware restore (DFU, no SWD)

Restores a working stock-style scope. Firmware = **DS213_ECHO** (official Miniware v1.27 base
+ bug fixes + roll mode; the closest readily-available stock image — full official set). For
pure Miniware stock instead, download from www.minidso.com and use the same procedure.

Before restoring, follow [the recovery download instructions](README.md) to obtain and verify
the optional DS213_ECHO application image. It is no longer bundled. This does not affect the
project's included custom firmware at `release/DS213_scope.hex`.

Files (ADR/BIN remain bundled; download the HEX from upstream):
- `FPGA_CFG.ADR` (11 B) - sets the FPGA flash start address
- `STMU_213_018.bin` (46808 B) - STMU / system firmware
- `DS213_ECHO_v20.11.26.hex` (90802 B upstream CRLF form; 88780 B in the former LF-normalised copy) - APP (flashes to 0x08008000, over the custom kernel)

This overwrites whatever APP currently sits at 0x08008000 (e.g. the scope build). The
DFU bootloader at 0x08000000 is NOT touched (it's the flash channel), so it is fully reversible:
re-flash any APP `.hex` the same way (e.g. `DS213-TRAFOIA/build/DS213_GCC.hex`).

## Procedure

1. **Enter DFU mode:** power the DS213 OFF. Hold **Pause** and power it ON. A removable
   disk appears on the PC (the Minidso `DFU_V3` volume). Unplug the J-Link from the USB port
   first - use a normal USB data cable to the PC.

2. **Copy `FPGA_CFG.ADR`** to the root of the DFU disk. The disk restarts/remounts.

3. **Copy `STMU_213_018.bin`** to the DFU disk root. It restarts/remounts again.

4. **Copy `DS213_ECHO_v20.11.26.hex`** to the DFU disk root. The bootloader flashes it and
   renames it `.RDY` on success (if Windows renames it `.ERR`, the copy was rejected - see
   fallback below).

5. **Restart the DS213** (power off/on, no button). It should boot the stock scope UI.

> If your DS213 already runs official latest firmware (FPGA 018), steps 2-3 can be skipped.
> Coming from the custom kernel, do the **full** sequence (2->3->4) to be safe.

## Fallback if a file is rejected (renamed `.ERR`)

Windows sometimes corrupts the copy. Use the repo's direct writer (replace `F:` with the
actual DFU drive letter):

```powershell
python recovery/dfu_write_windows.py F: recovery/factory_ds213/DS213_ECHO_v20.11.26.hex
```

(The `.ADR` and `.bin` are small raw files - plain copy normally works; the writer targets
HEX specifically.)

## Source

- DS213_ECHO: https://github.com/xjtuecho/DS213_ECHO (Release/)
- Pure Miniware stock: https://www.minidso.com
