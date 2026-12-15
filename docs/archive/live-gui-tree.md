# Design Tree: Faster live GUI for the DS213

## Destination
A **working prototype**, firmware plus host, on the user's own scope that:
1. connects to the computer **without a password**;
2. **streams captures live** to the browser GUI, with 26 or more new captures per second;
3. shows a **gapless roll mode** and makes **longer decoder recordings**, at the speeds the hardware allows.

- A capture counts once. Repeats of the same capture do not count.
- The capture target applies at time/div settings where the signal window itself is short enough to allow it.
- The scope's own LCD keeps its current redraw speed while the GUI streams.
- A new USB interface beside the USB disk is allowed.

**Status:** the first goal, 26 or more new captures per second, was reached on 2026-12-12 over the USB disk channel: 29.8 per second with the LCD at 44.5 or more redraws per second, at the two time/div settings tested that way ([result](../research/one-exchange.md)). The user widened the goal the same day to passwordless access, live streaming and gapless capture.

## Notes
**Starting point, before the prototype** (measured 2026-12-12 at 10 µs/div, see [round timing](../research/round-timing.md)):
- The GUI shows 12 frames per second. A round takes about 81 ms: `CAPA` 29, `GET` 28, `MEAS` 8 (spread over all rounds), a pause in the page 12, HTTP and page work 3.
- The page pauses at least 10 ms per round even at "Fastest". See `loop()` in `DS213-TRAFOIA/host/gui_page.html`.
- Every exchange costs about 28 to 32 ms, whatever the command: 9 ms to write, 6 ms per read, and the rest waiting for a loop pass and the next poll. No commands were lost.
- A loop pass takes about 23 ms with today's GUI running and 17 ms with the PC idle. Most of it is the LCD redraw ([loop timing](../research/loop-timing.md)).
- **LCD baseline: about 44 redraws per second while today's GUI runs.** The prototype must not fall below it. Fetching traces at full speed already gives only 39 to 43.
- Fetching only traces, 31 to 34 new captures per second reach the PC at 100 µs/div and faster, about 23 at 200 µs to 1 ms/div, and 14 at 2 ms/div.
- `PollControl()` handles at most one command per loop pass. Each pass also runs `DispSync()`, which redraws the whole waveform area.
- A frame is one 4 KB sector holding 1440 bytes of trace. Reading one takes 6 ms, so 26 per second would use about 16 % of the time.
- The GUI's frame counter counts replies, not captures. The released firmware's reply carries nothing that identifies the capture; the timing build adds a capture number to `CAPA`.

**Serial port and gapless capture** (read from the source or estimated 2026-12-12, not tested on the scope):
- The macOS password dialog appears because the host opens a raw disk, which only administrators may do. Serial ports are open to every user.
- The USB disk uses 280 of the chip's 512 bytes of USB buffer memory. A serial port needs about 136 more, plus a larger endpoint table.
- A mistake in the USB descriptors could stop the scope from being recognised until it is reflashed over DFU. Flashing does not touch the bootloader.
- One capture with settings is 1.9 KB, so 50 per second is about 96 KB/s.
- The FPGA holds 4096 samples per channel. The existing `SLOW` mode already reads them while the buffer fills.
- Reading one sample from all channels takes roughly 8 µs, so gapless capture is limited by the FPGA read, not by USB. The FPGA design cannot be changed, since only its compiled file is available.
- The decoder takes about 30 samples per bit, so one capture holds about 13 UART bytes.

**Constraints**
- DS213 only. Keep the OEM diff small (`CLAUDE.md`).
- Flashing needs the user's hands: hold Pause at power-on for DFU. Batch firmware experiments to save flashes.
- The user is on macOS. Arm's GCC 13.2.1 is in `~/.local/share/arm-gnu-toolchain/`, not on `PATH`. Homebrew's `arm-none-eabi-gcc` lacks the C library this build needs. Build with:
  `PATH="$(echo ~/.local/share/arm-gnu-toolchain/*/bin):$PATH" DS213-TRAFOIA/build.sh`
- `DS213-TRAFOIA/build.sh` needed a one-line fix for macOS: its header links overwrote nine real headers on a disk that ignores case.
- A build of the unchanged source matches `release/DS213_scope.hex` in every project function, apart from addresses. Only the C library build differs.
- Run `DS213-TRAFOIA/host/test_wire.py` after host changes, and `DS213-TRAFOIA/host/selftest.py` on the scope after firmware changes. The selftest needs the generator output wired to CH A, or 7 of its 75 checks fail.

**Skills**: `/research`, `/critique`, `/prototype`, and `ds213-flash` for flashing.

## Branches
- **Measurement** — find out where the 83 ms goes, and count captures honestly
  - [x] **[research: Time one round from the host]** — How long do a sector write, a sector read and each exchange take on this Mac, and how much does the browser add? → Exchanges average 28 to 32 ms and a round needs at least two, which explains the 12 frames per second; the browser adds about 15 ms, mostly a deliberate pause ([round timing](../research/round-timing.md))
  - [x] **[prototyping: Firmware timing build]** — How long does a loop pass take, and how many captures per second complete at each time/div? → 26 new per second is within reach at 100 µs/div and faster, but 200 µs to 1 ms/div gets about 23, because the sampler only restarts after the LCD redraw; LCD baseline 44 redraws per second ([loop timing](../research/loop-timing.md), [patch](../research/loop-timing/PROTOTYPE-timing-build.patch))
  - *Open threads*: at slow time/div the trace fills in gradually, so "new capture" needs an exact rule there
- **Build and flash setup** — be able to try firmware ideas safely
  - [x] **[task: Install the toolchain and rehearse a flash]** — Can this Mac build the unchanged source, flash it and pass the selftest? → Yes: built with Arm GCC 13.2.1, accepted over DFU (`A.RDY`), selftest 75 passed, 0 failed with the generator output wired to CH A (2026-12-12). The way back is `release/DS213_scope.hex`.
- **Fewer round trips** — get more out of the existing USB disk channel
  - [x] **[prototyping: One exchange per round]** — How far does the frame rate rise if a round is one exchange carrying traces, settings, measurements and a capture number? → To 30 to 34 frames per second by itself, and to a steady 30 new captures per second together with the sampler restart, without a new USB interface. Waiting 8 ms before the first read and limiting the GUI to 30 per second keeps the LCD at its baseline ([result](../research/one-exchange.md), [patch](../research/one-exchange/PROTOTYPE-one-exchange.patch))
- **Capture loop** — produce 26 new captures per second without slowing the LCD
  - [x] **[prototyping: Restart the sampler before the redraw]** — Does nearly every loop pass bring a new capture down to 1 ms/div, with the LCD at 44 or more redraws per second? → Yes: at 200 µs to 1 ms/div new captures rose from about 23 to 33 per second, and to 40 with the faster USB copy and answers during the redraw. The LCD stays at 44 or more only with the GUI limited to 30 per second. 2 ms/div reaches 23 ([result](../research/one-exchange.md))
- **Serial port beside the disk** — connect without a password, and let the scope send captures unasked
  - [x] **[prototyping: Serial port with live stream]** — With a USB serial port beside the disk, does macOS recognise both, does the GUI connect without a password, and do 30 or more new captures per second arrive unasked with the LCD at 44 or more redraws per second? → Yes to all: 51 to 53 new captures per second at 1 ms/div and faster with the LCD at 50 to 52, nothing lost, and commands answered in 7 to 12 ms ([result](../research/serial-port.md), [patch](../research/serial-port/PROTOTYPE-serial-port.patch))
  - [ ] **[critique: Choose the transport]** — Should the GUI, command line and MCP server use the serial port, with the disk channel as fallback, and is the risk of the scope not being recognised over USB acceptable? Depends on the serial port prototype. Settle it before integrating the speedup.
  - *Open threads*: access on Linux and Windows
- **Gapless capture** — record without losing signal between captures
  - [x] **[prototyping: Sampler test]** — Can the FPGA buffer be read while it wraps around, how many samples does a quick restart lose, and what is the highest gapless sample rate with the LCD at 44 or more redraws per second? → Yes, it can wrap, so no restart is needed. Nothing was lost up to 60,000 samples/s on all channels; with the LCD at 44 or more, about 30,000 on all channels or 50,000 on A and C ([result](../research/gapless.md), [patch](../research/gapless/PROTOTYPE-gapless.patch))
  - [ ] **[prototyping: First roll view]** *(in progress)* — Does a scrolling roll view in the GUI feel right, with scroll back, zoom and CSV export, and does the LCD keep 44 or more redraws per second while it records? The LCD part is answered: 51 redraws per second at 30,000 samples/s. Waiting for the user's verdict on the feel ([page](../research/gapless/gui_roll.py), [patch](../research/gapless/PROTOTYPE-gapless.patch)).
  - [ ] **[prototyping: Longer decoder captures]** — Does UART decoding stay reliable at about 8 samples per bit instead of 30? One capture would then hold about 50 bytes instead of 13, at any baud rate.
  - *Open threads*: gapless UART should fit at 9600 baud with about 5 samples per bit, is borderline at 19200, and does not fit at 38400 and above

- **Integration** — the proven prototypes as production code
  - [x] **[task: Split into branches]** — Six local branches, one pull request each, with texts in [pull-requests.md](../research/pull-requests.md). They build and pass the tests that need no scope. They use the serial port first and the disk as fallback, which the critique "Choose the transport" can still change.
  - [x] **[task: Test on the scope]** — The user flashed the firmware with all branches and reports it tested and working (2026-12-12). The task was: Flash `DS213-TRAFOIA/build/DS213_all_branches.hex`, run `selftest.py` from `feature/roll-view` with the generator output on CH A, and try Roll in the GUI.

## Seeds
- How far back a roll recording should reach, and whether recordings should be saved and reopened.
- Decoding a long gapless recording on the PC instead of on the scope.
- Sending all 4096 samples of a capture, so the GUI can zoom and scroll around the trigger.
- Whether two programs, such as the GUI and the MCP server, can use the scope while it streams.

## Out of scope
- **Push frames to the page** — not needed for 30 per second. FFT and persistence at that rate were not tested separately.
- **More speed at 2 ms/div** — one screen of signal lasts 24 ms, so 26 per second leaves little time for anything else.
- **Sending only the visible tracks** — the data is already small enough.
- **Release work** — new release hex, full docs, and fallback for older firmware. The destination is a prototype.
- **Slowing or pausing the scope's LCD** — ruled out by the user.
- **A guaranteed lag limit** — the user chose capture rate as the test. Lag should drop as a side effect.
