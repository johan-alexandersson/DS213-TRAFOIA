# Agent guide — DS213 scope workspace

**Read [`CLAUDE.md`](./CLAUDE.md)** — the full working reference (layout, build/flash/test, the control
command set, the mailbox-sector protocol, recovery/SWD gotchas). This file is just the entry point.

- **DS213 ONLY** — never build or flash for DS203, LA104, or any other device.
- The product is `DS213-TRAFOIA/` (OEM scope from source + a host control channel over a reserved
  USB-disk sector). It's self-contained. Build `build.sh`; verify with `host/selftest.py` (live) and
  `host/test_wire.py` (device-free) after any control-surface change.
- Hardware gotcha: SWD shares the USB D+/D- lines — **remove all J-Link leads before using USB**
  (`error -71`); enter SWD-alive mode by holding the **2 centre buttons at power-on**.
- Trace gotcha: `Track[]`/`FPGA_ByteRd` Y-pixels are **bottom-origin** (high voltage = large value); host
  renderers plot `Y_SIZE - sample` to match the screen. The standalone scope also has front-panel
  long-presses (hold Run = AUTO SET, hold Menu = ZERO ALL, hold Ch = UART/SPI/I2C protocol decode).
  See `docs/FINDINGS.md` "Firmware internals".
- Layout rules live in `CLAUDE.md` under "Repo layout" and `.layout.json`; document path changes in
  `docs/moves.md`. Run `python3 tools/checks/dev_checks.py` for hardware-free developer checks.
- Preserve source/build/host/recovery/release entry paths. Publication requires a final privacy audit
  and explicit approval; agent or screenshot checks must never flash or operate live hardware.
