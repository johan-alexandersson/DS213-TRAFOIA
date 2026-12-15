# One exchange per round, with the sampler restarted before the redraw

Measured 2026-12-12 on the user's DS213 with a throwaway firmware build, generator square wave on CH A.
Terms follow `GLOSSARY.md`. Samples, scripts and the firmware patch are in `docs/research/one-exchange/`.

## Answer

- **The target is met over the existing USB disk channel.** Limited to 30 frames per second, the PC received
  29.8 new captures per second at both 1 ms/div and 10 µs/div. Every frame was a new capture.
- **The LCD keeps its speed.** It made 44.5 and 45.1 redraws per second in those runs, against 44.3 and 43.5
  with today's GUI pattern on the same firmware with the changes switched off.
- **In the browser**, the user reports a solid 30 frames per second at most time/div settings, and that the GUI
  feels very responsive.
- **There is room above 30.** Without a limit the PC got 39 to 40 new captures per second from 1 ms to 1 µs/div,
  but the LCD fell to 40 to 42 redraws per second.
- **2 ms/div falls short**, at 23 new captures per second. One screen of signal lasts 24 ms there.

## What changed

1. **One exchange per round** (`FRM`): traces, settings, positions, trigger levels, a capture number and, when
   asked, measurements come back in one reply.
2. **Sampler first** (mode bit 1): sampling restarts before the LCD redraw instead of after it.
3. **Fast copy** (bit 2): the USB read handler copies words instead of bytes.
4. **Answer during the redraw** (bit 4): `FRM` is also answered twice inside each redraw.
5. **Host:** waits 8 ms before the first look, so it reads about once per frame, and limits itself to 30 frames
   per second.

## Measurements

New captures per second at the PC / LCD redraws per second, with no speed limit:

| Time/div | Today's GUI pattern | 1 only | 1 and 2 | 1 to 3 | 1 to 4 |
|---|---|---|---|---|---|
| 2 ms | 12.3 / 43 | 18.8 / 40 | 28.3 / 36 | 23.2 / 41 | 23.2 / 40 |
| 1 ms | 12.2 / 44 | 22.6 / 41 | 32.9 / 37 | 38.0 / 41 | 40.0 / 40 |
| 500 µs | 11.9 / 45 | 23.1 / 41 | 32.5 / 37 | 36.9 / 41 | 39.9 / 41 |
| 200 µs | 12.2 / 45 | 24.6 / 41 | 33.5 / 37 | 36.6 / 41 | 40.1 / 41 |
| 100 µs | 12.7 / 44 | 34.5 / 37 | 34.9 / 37 | 37.8 / 41 | 40.0 / 40 |
| 10 µs | 12.9 / 44 | 33.0 / 39 | 33.6 / 38 | 36.9 / 42 | 40.1 / 41 |
| 1 µs | 12.6 / 43 | 33.5 / 39 | 33.4 / 39 | 35.2 / 43 | 39.0 / 42 |

Firmware changes 1 to 4, with an 8 ms wait and a speed limit:

| Limit | 1 ms/div: new / LCD | 10 µs/div: new / LCD |
|---|---|---|
| 27 | 27.0 / 45.3 | 27.0 / 46.1 |
| **30** (used by the prototype GUI) | 29.8 / 44.5 | 29.8 / 45.1 |
| 33 | 32.4 / 43.9 | 33.0 / 44.4 |

## Limits

- **With no PC traffic the LCD is slower than before:** about 52 to 54 redraws per second from 2 ms to 1 µs/div,
  against 53 to 60 with the timing build. From 2 ms to 10 µs/div it shows many more new captures (29 to 53
  per second, against 16 to 32).
- The speed-limited runs covered only 1 ms and 10 µs/div. Each run lasted 4 s (3 s idle), once, with one signal.
- The browser result is the user's report. The footer's new-capture and LCD figures were not noted down.
- `selftest.py` has not been run on this firmware. The build still contains the timing code.
