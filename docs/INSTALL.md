# Install & setup

Everything below is Linux-first (tested there). macOS works too, with
the differences in [On macOS](#on-macos); Windows host tooling is partial (a Windows DFU writer exists in `recovery/`).

## 0. What you need

| For | Install |
|---|---|
| Running the GUI / CLI / tests | **Python 3.10+** (stdlib only — no pip) |
| Screenshots (`screenshot`, `devshot`, `scope_screenshot`) | **Pillow** — `pip install pillow` |
| Plotting recorded CSVs (`plot_csv.py`) | **matplotlib** — `pip install matplotlib` |
| Building the firmware | **`arm-none-eabi-gcc`** (13.2.x verified) |
| Flashing | the prebuilt **`dfuload`** in `recovery/dfuload/` (or `make` it there) |
| Recovery only | a **J-Link / ST-Link** SWD probe |

The DS213 shows up as a USB mass-storage disk (`0483:5720`, "MiniWare"/"8MB Disk"). The host tools talk
to it through a USB serial port beside that disk, or through a reserved sector of the disk on firmware without
the port. **No special driver.**

## 1. USB access without sudo (one time)

```bash
sudo cp DS213-TRAFOIA/host/99-ds213.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
```
This grants your user (in group `plugdev`) read/write on the scope's disk and serial port. Copy it again if you
installed it before the serial port was added: older versions covered only the disk. Without it, run the host tools with `sudo`.

## 2. Flash the firmware

Use the release image (or `DS213-TRAFOIA/build.sh` to build your own):

```bash
# 1. Enter DFU: power the scope OFF, HOLD the Pause button, power ON (keep holding ~1 s).
#    It enumerates as a small "DFU Disk", e.g. /dev/sdb  (check: lsblk -o NAME,SIZE,MODEL)
recovery/dfuload/dfuload /dev/sdb cp release/DS213_scope.hex

# 2. Power-cycle the scope (no buttons). It boots into the new firmware as an 8 MB disk.
```

Verify it's alive:
```bash
python3 DS213-TRAFOIA/host/ds213ctl.py ping     # -> PONG
python3 DS213-TRAFOIA/host/selftest.py          # ~75 live checks, exit 0/1
```

### On macOS

Flashing, the CLI and the GUI were verified on macOS 27 (Apple silicon) on 2026-12-12.

**Flash.** Enter DFU mode as above, then find the disk named `DFU_V3_…` (2.1 MB) with
`diskutil list external physical`. Replace `N` with its number, which can change on every replug:
```bash
(cd recovery/dfuload && sh build.sh)         # once: builds dfuload with the Xcode command line tools
diskutil unmountDisk /dev/diskN && sudo recovery/dfuload/dfuload /dev/diskN cp release/DS213_scope.hex
ls /Volumes/DFU*                             # A.RDY = accepted, A.ERR = rejected
```
Check for `A.RDY` before power-cycling: "Finished writing" only means the Mac sent the file.

**Control.** With the serial port there is nothing to set up, no password, and the `DS213` volume stays mounted.
One program can use the port at a time.

Firmware without the port is driven through the disk. The tools find the scope themselves, unmount its `DS213`
volume while they use it (replug to mount it again), and show the macOS password dialog to open the raw
disk. To avoid a dialog per command, run this after each replug or scope restart:
```bash
sudo chown "$USER" /dev/rdiskN
```
Do this for the MCP server in particular, because it reopens the scope on every call.

> **Gotcha:** flashing/SWD shares the USB D+/D- lines. **Remove all J-Link/ST-Link leads before using
> USB**, or enumeration fails with `error -71`.

DFU never touches the bootloader at `0x08000000`, so a bad app flash is always recoverable — re-flash
any app `.hex`, or do the full stock restore under `recovery/`.

## 3. Run the browser GUI

```bash
python3 DS213-TRAFOIA/host/gui.py        # then open http://127.0.0.1:8213
# options: --port 9000   --host 0.0.0.0   --dev /dev/sdb   --synthetic (no hardware)
```
Or the launcher: `release/run-gui.sh`.

## 4. Use it from an LLM (MCP)

`mcp_factory.py` is an MCP server exposing 21 `scope_*` tools. It needs the `mcp` Python package:

```bash
python3 -m venv .venv && .venv/bin/pip install "mcp[cli]" pillow
```

Register it with your MCP client. A ready config is in **`release/mcp.json`**:

```json
{
  "mcpServers": {
    "ds213": {
      "command": "/ABSOLUTE/PATH/DS213_Oscilliscope/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/DS213_Oscilliscope/DS213-TRAFOIA/host/mcp_factory.py"]
    }
  }
}
```
Edit the two absolute paths. For **Claude Code**: `claude mcp add ds213 -- /ABS/.venv/bin/python /ABS/DS213-TRAFOIA/host/mcp_factory.py`.
Tools: `scope_ping/list_items/get/set/measure/autoscale/autoset/zero/calibrate/set_position/set_trigger/
capture/capture_all/screenshot/device_screenshot/decode/decode_log/term_buffer/get_diff/set_diff/reboot`.

## 5. (Optional) Auto-launch the GUI when the scope is plugged in

**Can the GUI "live on the scope" and start on connect?** Not literally — modern OSes disable USB
autorun for security, and the DS213 is a mass-storage device that can't launch PC code. **But on Linux
you can auto-start the GUI on plug-in** with a udev rule + a systemd user service that match the scope's
USB ID. Install it:

```bash
DS213-TRAFOIA/host/install-autostart.sh        # installs the rule + user service
```
Now plugging in the scope launches `gui.py` on `http://127.0.0.1:8213`; unplugging stops it. Remove with
`DS213-TRAFOIA/host/install-autostart.sh --uninstall`. (You can also copy the host scripts onto the
scope's 8 MB FAT disk so they travel with the device — but they still need Python on the PC to run.)

## Troubleshooting

- **`scope disk not found`** → not plugged in / not flashed with this firmware / udev rule missing (try sudo).
- **`Resource busy`** → another program, usually the GUI, holds the scope's serial port. Close it.
- **`the scope does not answer`** → turn **PCLink** on in the scope's settings menu, or leave its decoder screen.
- **`no control channel` (macOS)** → the scope answers as a disk but not as this firmware: flash it, or turn
  **PCLink** on in the scope's settings menu.
- **`error -71` / flaky enumeration** → J-Link leads attached. Remove them.
- **GUI shows "rebooting…" forever** → give it ~15 s after a reboot; the device re-enumerates.
- **`decode` returns nothing** → use the GUI's decode **stream** (single shots land in idle gaps), and
  pick the right source line + baud.
- **Measurements read wrong / clip** → the trace must be fully on-screen; press **Auto Set** first.
