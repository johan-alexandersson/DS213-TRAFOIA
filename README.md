# DS213-TRAFOIA Custom Firmware, MCP, Webui, Plotting and analysis for the DS213 oscilloscope

> Scope on its own screen **+** live USB/LLM control.
> *DS213-TRAFOIA* is the project name (deliberately distinct from the stock firmware and other repos);
> the **hardware it runs on is the Miniware DS213**.

A from-source build of the **Miniware DS213** pocket oscilloscope's firmware, with a host
control channel bolted on. The result is a **two-fold instrument**:

1. a **standalone oscilloscope** on the device's own LCD — no PC needed, **and**
2. **live control over USB at the same time** — read/set every setting, capture waveforms,
   run measurements, auto-set, calibrate, decode UART/SPI/I2C, and grab a true screenshot,
   all from a **browser GUI**, a **CLI**, or an **LLM (MCP)**.

> **DS213 only.** Every linker script, pin map and image here assumes DS213 hardware. Do not
> flash this to a DS203 / LA104 / anything else.

![Synthetic browser GUI driving a DS213 session](docs/screenshots/public-gui.png)
<sub>Synthetic demo from `tools/screenshots/generate_public_gui_screenshot.py` (no real acquisition data). Real GUI behaviour is described in the docs and exercised in tests, not inferred from this image.</sub>

---

## Features & patches (all added on top of the OEM scope)

- **One-button AUTO SET** — auto V/div **+** timebase **+** vertical centre **+** trigger, on the
  device (hold Run) or over USB. Robust against the over-range collapse; tracks 100 Hz → 2 MHz.
- **Protocol decode** — on-device UART/SPI/I2C logic analyser, **and** headless/streaming decode over USB.
- **Full remote control** — every menu item, generator, trigger, position, calibration, capture and
  measurement over a reserved USB-disk sector (no extra USB descriptor, no driver).
- **Browser GUI** — live traces with drag handles, measurement statistics, cursors, FFT, X-Y, decoder,
  generator, CSV/PNG export and true LCD screenshot.
- **MCP surface** — 21 tools so an LLM can see and drive the scope.
- **Zero-offset auto-calibration** re-enabled, **settings auto-persist**, **10× probe**, **extended
  signal generator** (8 waveforms incl. noise/sweep), anti-freeze fixes.

Full annotated feature tour **and the patch log** (with screenshots): **[docs/FEATURES.md](docs/FEATURES.md)**.

### A captured waveform, three ways

| Live GUI | True LCD (over USB) | Recorded CSV, plotted |
|---|---|---|
| ![](docs/screenshots/gui.png) | ![](docs/screenshots/lcd.png) | ![](docs/screenshots/waveform_plot.png) |

---

## Quick start — pick a path

### 1. Flash the firmware (≈2 min)
Grab `release/DS213_scope.hex` (or build it), then DFU-flash it.

- **Linux (supported host transport)** — build the `recovery/dfuload` writer as documented in INSTALL, then use it with the correct device:

```bash
# Enter DFU: power OFF, hold the Pause button, power ON  -> it mounts as a small "DFU Disk" (e.g. /dev/sdb)
recovery/dfuload/dfuload /dev/sdb cp release/DS213_scope.hex
# Power-cycle (no buttons) -> the scope boots with the new firmware.
```

- **Windows (DFU helper only)** — `recovery/dfu_write_windows.py` is provided; see
  [INSTALL](docs/INSTALL.md) for its command line and caveats. It was not exercised during this preparation.
  The current GUI/CLI transport imports POSIX `fcntl` and uses Linux block-device interfaces;
  native Windows live control is **not supported by the current implementation**.
- **macOS** — flashing, CLI and browser GUI verified on macOS 27. Device names and permissions differ
  from Linux; see [On macOS](docs/INSTALL.md#on-macos).

Full steps incl. dependencies and the J-Link gotcha: **[docs/INSTALL.md](docs/INSTALL.md)**.

### 2. Run the browser GUI (no reflash needed to drive a flashed device)
```bash
python3 DS213-TRAFOIA/host/gui.py        # -> open http://127.0.0.1:8213
```
Stdlib-only (no pip installs). Plug in the scope, install the udev rule once (so no sudo), and go.
No hardware? `python3 DS213-TRAFOIA/host/gui.py --synthetic`.

### 3. Control it from an LLM (MCP)
`DS213-TRAFOIA/host/mcp_factory.py` exposes 21 `scope_*` tools (ping, get/set, measure, autoset,
calibrate, capture, decode, screenshot…). Point any MCP client at it — see
**[the MCP section in INSTALL](docs/INSTALL.md#use-it-from-an-llm-mcp)**.

---

## Docs

| Doc | Read it for |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | Project goals and why this is a "two-fold scope". |
| [docs/FINDINGS.md](docs/FINDINGS.md) | Hardware notes, pinout, flash map and recovery status. |
| [docs/INSTALL.md](docs/INSTALL.md) | Install / flashing / MCP wiring for Linux, macOS and Windows DFU. |
| [docs/FEATURES.md](docs/FEATURES.md) | Feature and patch tour with screenshots. |
| [docs/CREDITS.md](docs/CREDITS.md) | Third-party projects, licences and attributions. |
| [docs/code.md](docs/code.md) | Code map for `tools/checks/` and `tools/screenshots/`. |
| [docs/moves.md](docs/moves.md) | Log of any future path moves in this repo. |
| [GLOSSARY.md](GLOSSARY.md) | Terms used in the research notes below. |
| [docs/research/serial-port.md](docs/research/serial-port.md) | The USB serial port and the capture stream. |
| [docs/research/gapless.md](docs/research/gapless.md) | Recording without gaps, and the first roll view. |
| [docs/research/one-exchange.md](docs/research/one-exchange.md) | A whole GUI round in one reply. |
| [docs/research/loop-timing.md](docs/research/loop-timing.md) | How fast the scope captures and redraws. |
| [docs/research/round-timing.md](docs/research/round-timing.md) | Where the time of one GUI round goes. |
| [docs/research/pull-requests.md](docs/research/pull-requests.md) | Order and text of the planned pull requests. |
| [docs/archive/live-gui-tree.md](docs/archive/live-gui-tree.md) | The finished design tree for the faster browser GUI. |

## Repo map

- `.claude/` — local Claude skills for this workspace (e.g. `ds213-flash`).
- `.githooks/` — local Git hooks: `layout_check.py`, `staged_layout_check.py`, `pre-commit`.
- `DS213-TRAFOIA/` — the product: self-contained firmware + host tools (see `DS213-TRAFOIA/README.md`).
- `factory-images/` — stock factory images + FPGA bitstream (recovery payloads).
- `recovery/` — un-brick tooling (DFU writer + SWD factory restore).
- `release/` — ready-to-use artifacts: `DS213_scope.hex`, `SHA256SUMS.txt`, `run-gui.sh`, `mcp.json`.
- `docs/` — DESIGN, FINDINGS, INSTALL, FEATURES, CREDITS, user manual PDF and screenshots.
- `tools/` — support scripts such as `tools/checks/dev_checks.py` and tools/screenshots (screenshot helpers).

---

## Front panel (no PC)

Three long-presses on the standalone scope:

- **Hold Run** → **AUTO SET** (auto V/div + timebase + centre + trigger).
- **Hold Menu** → **ZERO ALL** (traces + cursors back to centre).
- **Hold Ch** → **PROTOCOL DECODE** (on-screen UART/SPI/I2C logic analyser).

## Build it yourself

```bash
DS213-TRAFOIA/build.sh        # needs arm-none-eabi-gcc  ->  build/DS213_GCC.hex
```
The firmware tree under `DS213-TRAFOIA/` is self-contained (own `Libraries/`, `Makefile`, linker
script) and depends on nothing else in the repo.

## Tests

```bash
python3 DS213-TRAFOIA/host/test_wire.py    # device-free wire-format checks (27)
python3 DS213-TRAFOIA/host/selftest.py     # ~75 live assertions on real hardware (exit 0/1)
```

For a quick local sanity check that does **not** touch hardware or DFU, run:

```bash
python3 tools/checks/dev_checks.py         # layout + device-free tests in one go (no flashing)
```

## Recovery

A bad **app** flash is always recoverable over DFU (the bootloader at `0x08000000` is never touched) —
re-flash any app `.hex`, or do the full stock restore in `recovery/`. **Remove all SWD/J-Link
leads before using USB** — the pads share the USB D+/D- lines (`error -71` otherwise). See
[`docs/FINDINGS.md`](docs/FINDINGS.md).

## Credits — this is built on others' work

DS213-TRAFOIA would not be possible without the projects it stands on:

- **Miniware / e-Design Co.** — the DS213 hardware + OEM firmware source · <https://www.minidso.com>
- **[DS213_ECHO](https://github.com/xjtuecho/DS213_ECHO)** (`xjtuecho`) — the open DS213 firmware this
  builds on and the stock-restore image
- **[gabonator/LA104](https://github.com/gabonator/LA104)** — the `dfuload` USB mass-storage DFU writer
  that makes flashing possible, based on **[qihaiyan/fat12](https://github.com/qihaiyan/fat12)**
- **STMicroelectronics** — STM32F10x StdPeriph + CMSIS

Please star/support them. Full acknowledgements: **[docs/CREDITS.md](docs/CREDITS.md)**.

## License

The **firmware** is built from Miniware's DS213 OEM application source (
© e-Design Co./Miniware),
published by the vendor for DS213 owners (see the V1.22 source thread on the Miniware forum:
https://forum.minidso.com/forum.php?mod=viewthread&tid=3357). That OEM code, the stock images and
FPGA bitstream remain under Miniware's original terms; this repo does **not** relicense them as MIT
or claim that the entire firmware is open-source.

The contributions original to this project — `Control.c`, `Decode.c` and everything under
`DS213-TRAFOIA/host/`, plus the docs in this repo — are released under the **MIT license**
([`LICENSE`](LICENSE)), with copyright (c) 2026 `theriseandfallofitall` and other
DS213 two-fold-scope contributors.

`recovery/dfuload/` is derived from the MIT-licensed LA104 project by Gabriel Valky
(<https://github.com/gabonator/LA104>), and the factory restore image under
`recovery/factory_ds213/` is an optional direct-upstream download from the GPLv3-licensed DS213_ECHO project, not a bundled binary. See
[docs/CREDITS.md](docs/CREDITS.md) for full third-party notices and licence texts.

Use on hardware is at your own risk; this is an independent enthusiast project, **not** affiliated
with or endorsed by Miniware or any of the upstream projects.
