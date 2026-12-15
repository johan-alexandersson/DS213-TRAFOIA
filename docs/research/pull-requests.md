# Pull requests

Open them in this order. Each one is based on the branch above it, so it shows only its own changes.

## 0. `macos-and-gui-redesign` → `main`

Already on its own branch, two commits: macOS support with the redesigned browser GUI, and the GUI's colour themes.

## 1. `fix/macos-build` → `macos-and-gui-redesign`

**Fix the firmware build on macOS**

One line in `build.sh`, so the firmware builds on macOS.

Tested: builds on macOS.

## 2. `feature/faster-captures` → `fix/macos-build`

**Send a whole GUI round in one reply, and capture during the redraw**

The browser GUI needed several commands for each picture, and the scope did not capture while it redrew its screen.

- New command `FRM`: all four traces, the settings and the readings in one reply.
- The sampler restarts before the redraw, and the scope answers the PC in the middle of it.
- The GUI falls back to the old commands on older firmware. The footer shows real captures per second.

Review first: the changed capture order in `Process.c`, which also affects Single.

## 3. `feature/serial-port` → `feature/faster-captures`

**Add a USB serial port beside the disk, so macOS asks for no password**

The scope now shows up as a disk and a serial port. The same commands work on both. The GUI, the command line tool, the
MCP server and the selftest use the port when there is one, and the disk otherwise.

- USB descriptors change, so computers see a new device. It now has a serial number.
- One program at a time can use the port. Others get a message saying so on macOS, and use the disk on Linux.
- Linux needs the updated udev rule.

Review first: the USB descriptors, and `Serial.c`.

## 4. `feature/live-stream` → `feature/serial-port`

**Stream every capture to the GUI**

The scope sends each capture by itself instead of being asked. Commands still work in between. New command `STRM`,
serial port only.

## 5. `feature/gapless-recording` → `feature/live-stream`

**Record without gaps**

New command `REC` and `ds213ctl.py record -r 10000 -s 5 -o rec.csv`. Lost samples are counted and left empty in the CSV.
30,000 samples/s on all channels, or 50,000 on a pair, keep the scope's own screen at full speed. Measurements are in
`docs/FINDINGS.md`.

Review first: `Record.c`, and the places that must stop a recording before they use the sampler.

## 6. `feature/roll-view` → `feature/gapless-recording`

**Add a Roll view to the browser GUI**

Shows a recording as it scrolls, with scroll back, zoom, an overview strip and CSV. Computer side only: the firmware is
the same as in 5. Try it without a scope: `python3 DS213-TRAFOIA/host/gui.py --synthetic`, then Roll.

## Testing, for 2 to 6

- Each branch builds on macOS and passes `test_wire.py` and `dev_checks.py`.
- Recording and the Roll view ran against a simulated scope with the real `Serial.c` and `Record.c`.
- [x] The firmware with all branches was flashed and works on a scope.
- [x] `selftest.py` passes on the scope (generator output wired to CH A).
- [ ] Tried on Linux.

Add this line at the end of each pull request:

🤖 Generated with [Claude Code](https://claude.com/claude-code)
