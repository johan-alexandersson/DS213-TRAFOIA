# A USB serial port beside the disk, with live streaming

Measured 2026-12-12 on the user's DS213 with a throwaway firmware build, generator square wave on CH A.
Terms follow `GLOSSARY.md`. Samples, scripts and the firmware patch are in `docs/research/serial-port/`.

## Answer

- **macOS recognises both the disk and the serial port.** The port is open to every user, so connecting needs no
  password, and the disk stays mounted.
- **Every capture can reach the PC.** With no limit, 51 to 53 new captures per second arrived at 1 ms/div and
  faster, with the LCD at 50 to 52 redraws per second.
- **Streaming costs the LCD almost nothing:** 0 to 2 redraws per second less than with the port open and quiet.
  The earlier baseline was 44.
- **Nothing was lost or damaged** in any run.
- **Commands are faster.** A `GET` during the stream took 7 to 12 ms (median per run), 20 ms at worst. Over the
  disk an exchange took about 28 to 32 ms.
- **2 ms/div now reaches 28** new captures per second, up from 23 over the disk.

## Measurements

| Time/div | LCD, quiet | New/s, no limit | LCD, no limit | New/s, limit 30 | LCD, limit 30 |
|---|---|---|---|---|---|
| 2 ms | 53.3 | 28.0 | 52.0 | 28.9 | 52.0 |
| 1 ms | 52.5 | 50.7 | 50.5 | 30.4 | 51.0 |
| 500 µs | 52.6 | 51.2 | 51.0 | 30.4 | 51.7 |
| 200 µs | 53.0 | 51.1 | 51.0 | 30.4 | 51.7 |
| 100 µs | 52.5 | 50.7 | 50.6 | 30.4 | 51.2 |
| 10 µs | 53.0 | 51.3 | 51.3 | 30.5 | 52.2 |
| 1 µs | 54.4 | 52.5 | 52.3 | 30.4 | 53.1 |

The stream carries about 100 KB/s with no limit. The longest pause between frames was 29 to 55 ms.

## How it works

- The device has three USB interfaces: the unchanged disk, plus a control and a data interface for the port (CDC ACM).
  The port is named `/dev/cu.usbmodemDS213…`.
- Commands are the same text as on the disk channel, one line each. Replies and frames share the port.
- `STRM 1 <ms>` starts the stream with a shortest gap between frames, `STRM 0 0` stops it. Closing the port also stops it.
- A frame goes out right after a capture is read, before the redraw. If the previous frame is still going out, the
  capture is skipped. With no new capture, a frame still goes out 10 times a second to carry settings.

## Limits

- Each run lasted 4 s (3 s quiet), once, with one signal, on one Mac. Linux and Windows are untested.
- Only one program can use the port at a time.
- `selftest.py` has not been run on this firmware. The build still contains the timing code.
