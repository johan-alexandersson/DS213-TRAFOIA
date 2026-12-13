# Features & patches

Everything below is **added on top of the Miniware OEM DS213 scope** — the device still works as a
standalone scope on its own screen; these extend it and add live USB/LLM control. Screenshots are from
a real DS213 driven over USB.

| The browser GUI (everything in one place) |
|---|
| ![GUI](screenshots/gui.png) |

---

## 1. One-button AUTO SET (the headline feature)

Press **Run-long** on the device, the **FW Auto** button in the GUI, `ds213ctl.py autoset`, or
`scope_autoset` (MCP). It frames an unknown signal end-to-end:

- **V/div** — picks the finest range that fills the screen **without clipping**. It tracks the
  *calibrated* peak-to-peak (raw swing × per-range scale), so the DS213's **over-range collapse**
  (a too-fine range folds to a near-full pixel swing but a tiny true voltage) can't fool it.
- **Timebase** — drives the FPGA capture itself while blocking, measures the period, and steps the
  time/div so ~2–4 cycles show. Verified tracking **100 Hz → 2 MHz** (2 mS → 100 nS/div).
- **Vertical centre** — moves the trace so its midpoint sits at screen centre (no clipped peaks).
- **Trigger** — arms a mid-trace rising edge on the strongest channel.

Validated on the built-in generator: a 1 kHz sine lands on 0.5 V/div, 200 µS/div, centred — the same
view whether you read the LCD or the GUI:

| GUI canvas | True device LCD (read back over USB) |
|---|---|
| ![GUI sine](screenshots/gui.png) | ![LCD sine](screenshots/lcd.png) |

> The OEM firmware had no working auto-set for unlicensed units. This one is licence-gate-free and adds
> the timebase + over-range handling the original lacked.

## 2. Protocol decode (UART / SPI / I2C)

- **On device:** hold **Ch** → a modal logic analyser. It walks the deep FPGA sample buffer
  (4096 samples, far beyond the 360-px trace), thresholds analog channels with hysteresis, is
  **trigger-aligned** (arms on a start bit so a bursty line is caught mid-byte), and shows a rolling
  green "shell" terminal or a colour-tagged hex grid.
- **Over USB:** the same engine driven headlessly — `ds213ctl.py decode`, `scope_decode` (MCP), and a
  **streaming decoder in the GUI** (protocol / baud / source selectors + a *stream* toggle that
  accumulates packets). Single shots often land in an idle gap; streaming reads a live UART cleanly:

```
[17:24:01] 10375
           32 35 33 37 35 0D 0A
[17:24:01] 10433..10
           31 30 34 33 33 0D 0A 31 30
```

UART defaults to 9600 8N1; AUTO baud, SPI (CLK/MOSI/MISO/CS) and I2C (START/STOP/ACK) are supported.

## 3. Full remote control (the control channel)

Commands and replies travel over a **USB serial port** beside the scope's disk. Opening it needs no driver and, on
macOS, no password. Firmware without the port is driven through a **reserved sector of the USB disk** instead, with
the same commands. From `ds213ctl.py` / the `Scope` class:

- `set`/`get` **any** menu item (named enums: `set OUT SQR`, `set TIM 1mS`, `set CPA AC10`).
- `measure` — the scope's own Vpp/Vmax/Vmin/Vavg/Vrms + Frq/Cyc/Duty/TwH/TwL.
- `record` — a **gapless recording** of any length to CSV in volts, at up to 30,000 samples/s on all channels with
  the scope's own screen at full speed. Serial port only.
- `capture` / `capall` — on-screen waveform samples (1 or all 4 tracks).
- `ypos` / `trig` — vertical position and trigger level (side-array knobs the menu can't reach).
- `autoset`, `zero`, `calibrate`, `reboot`.
- `getdiff`/`setdiff` — per-range zero-offset calibration coefficients.
- `screenshot` (reconstructed) and `devshot` (**true LCD GRAM read-back** → real device PNG).

| Reconstructed view (`screenshot`) | True LCD GRAM (`devshot`) |
|---|---|
| ![reconstructed](screenshots/scope_reconstructed.png) | ![lcd](screenshots/lcd.png) |

## 4. Browser GUI (`gui.py`, stdlib only)

![Browser GUI with a synthetic signal](screenshots/public-gui.png)

Open `http://127.0.0.1:8213`. Screenshots elsewhere in this document show the
earlier design.

**Oscilloscope**
- **Run/Stop, Single, Auto** and the traces on a 12 × 8 division grid, every capture the scope makes, over 50
  per second at 1 ms/div and faster (up to 30 on firmware without the serial port).
- **Drag on the plot:** the A and B tags move the traces, the T tag sets the trigger level, the top marker sets the
  trigger position.
- **Measurement table** with min, max, mean and σ. Choose up to 8 of 20 readouts.
- **Cursors** (time, level or both), **FFT**, **X-Y**, **persistence** and a frozen **reference trace** per channel.
- While stopped: zoom with the wheel, drag to pan.
- **Export** the screen as CSV (volts) or PNG. The **Recorder** section saves consecutive screens as CSV.
- **Keys:** Space Run/Stop, S Single, ←/→ time/div, ↑/↓ volts/div, A/B pick the channel, Esc ends the zoom.

**Decoder** — UART, SPI and I²C, one capture or a stream, in a table you can save as CSV.

**Generator** — eight waveforms and the scope's fixed frequencies. Type `10k` and it picks the nearest. Analog
waveforms stop at 20 kHz, where the firmware's frequency table ends.

**Roll** — records without gaps and scrolls as it goes, like a paper chart recorder. Drag to scroll back, zoom with the
wheel, click the strip at the bottom to jump, and save what you see as CSV in volts. 1,000 to 60,000 samples/s; the
scope's own screen slows down above 30,000. While it records, the other views stand still. It needs the serial port,
and stops after 100 million samples (55 minutes at 30,000 samples/s).

**Everywhere** — the camera button shows the scope's own screen (about 7 s, no Pillow needed). The ⋮ menu has
on-scope auto set, centring, calibration, restart and the colour theme.

**What the scope does not report:** trace position, trigger level and trigger source. The GUI works positions out from
each trace and its Vmax/Vmin readings. A trigger level or source set on the scope itself is not seen until you set it
in the GUI.

## 5. Recorded-waveform plotting (`plot_csv.py`)

The GUI recorder exports a CSV of consecutive screen snapshots. `plot_csv.py` splits it back into frames
and overlays them into one scope-sweep view (`--view screen`, default) that matches the LCD, or a
wall-clock strip (`--view strip`). A recorded 1 kHz sine, plotted:

![plot](screenshots/waveform_plot.png)

## 6. MCP surface (21 tools)

`mcp_factory.py` exposes the whole `Scope` class to an LLM: `ping`, `list_items`, `get`, `set`,
`measure`, `autoscale`, `autoset`, `zero`, `calibrate`, `set_position`, `set_trigger`, `capture`,
`capture_all`, `screenshot`, `device_screenshot`, `decode`, `decode_log`, `term_buffer`, `get_diff`,
`set_diff`, `reboot`. A typical flow on an unknown signal: `scope_autoset("A")` → `scope_measure("A")`.

## 7. Firmware quality-of-life (on top of OEM)

- **Settings auto-persist** across reboot (OEM only saved on a manual key combo).
- **Zero-offset auto-calibration re-enabled** — the factory `Correction()` was licence-gated so
  unlicensed units couldn't calibrate; now reachable via **Run+Ch**, the `calibrate` command and MCP.
- **10× probe** — `DC10`/`AC10` coupling scales the shown V/div and every measurement ×10 (display-only).
- **Extended signal generator** — 8 waveforms: Sine/Tri/Saw/Square + 25 %/75 % pulse, **noise** and
  **sweep** (the OEM had 4 and a fixed 50 % square).
- **Anti-freeze fixes** — bounded the unbounded "FPGA buffer full" polls in SaveBuf/SaveCSV.
- **PC-link toggle** + **APP_VER migration** that preserves calibration across updates.

## Patches in this line (recent)

| Fix | What it solved |
|---|---|
| AUTO over-range + step budget | AUTO picked 10 mV/10 V at random on a 3 Vpp input; high-freq stalled at 2 µS. Now calibrated-Vpp range pick + a step budget that reaches 100 nS. |
| GUI reboot rediscovery | The reboot button hung the GUI ~280 s on a half-dead USB node. Now a grace window + clean reconnect (~14 s). |
| Trigger-drag lag | Dragging the trigger lagged a step (a device read reverted it mid-drag). Now held during drag + pushed live. |
| Hidden-channel draw | A HIDE-coupled channel kept showing on the GUI. Now gated to match the LCD. |
| Decode single-shot | One capture usually hit an idle gap ("decodes nothing"). Added a streaming decoder. |
| CSV plot artifacts | Naive plotting drew lines across inter-frame time gaps (sine → sawtooth). Now split by frame. |

See the git history for the exact commits.
