# How fast the scope captures and redraws

Measured 2026-12-12 on the user's DS213 with the throwaway timing build, generator square wave on CH A.
Terms follow `GLOSSARY.md`. Samples, script and firmware patch are in `docs/research/loop-timing/`.

## Answer

- **The scope can produce 26 new captures per second, but not at every time/div.** With the PC fetching
  traces as fast as it can, 31 to 34 new captures per second reached it at 100 µs/div and faster, about 23 at
  200 µs to 1 ms/div, and 14 at 2 ms/div.
- **LCD baseline: about 44 redraws per second while today's GUI runs**, and about 58 with the PC idle.
- **Fetching at full speed costs LCD speed.** It drops to 39 to 43 redraws per second, at or below the
  baseline. USB work interrupts the main loop.
- **Most of a loop pass is the LCD redraw:** 14 of 17 ms when idle. Reading the samples takes 1 to 3 ms.
- **Captures are lost to timing, not to a lack of speed.** The sampler is restarted only after the redraw.
  From 5 µs to 1 ms/div, only about every second pass finds a finished capture when the PC is idle.

## Measurements

"Full load" is back-to-back `CAPA`, without a browser. New per second counts different capture numbers
received by the PC.

| Time/div | Redraws/s idle | Captures/s idle | Redraws/s full load | Captures/s full load | New/s at the PC |
|---|---|---|---|---|---|
| 5 ms | 60 | 8 | 44 | 8 | 8 |
| 2 ms | 60 | 16 | 43 | 14 | 14 |
| 1 ms | 58 | 31 | 42 | 23 | 22 |
| 500 µs | 58 | 32 | 42 | 24 | 23 |
| 200 µs | 58 | 31 | 43 | 24 | 24 |
| 100 µs | 57 | 31 | 39 | 33 | 32 |
| 50 µs | 58 | 32 | 39 | 35 | 34 |
| 20 µs | 58 | 32 | 40 | 34 | 33 |
| 10 µs | 58 | 32 | 39 | 36 | 34 |
| 5 µs | 58 | 32 | 39 | 37 | 33 |
| 2 µs | 53 | 53 | 39 | 39 | 34 |
| 1 µs, 500 ns | 54 | 54 | 40 | 40 | 34 |
| 200 ns, 100 ns | 59 | 59 | 43 | 43 | 31 |

Time per loop pass at 10 µs/div, in ms:

| Part | PC idle | Today's GUI | Full load |
|---|---|---|---|
| Read samples | 1.6 | 2.4 | 3.4 |
| Redraw LCD | 14.4 | 17.9 | 18.9 |
| of which waiting for the LCD | 4.2 | 5.1 | 5.3 |
| Menu | 1.1 | 1.8 | 2.3 |
| Commands, measurements, rest | 0.2 | 0.7 | 1.2 |
| **Whole pass** | **17.3** | **22.8** | **25.9** |
| Longest pass | 28 | 39 | 39 |

With today's GUI's request pattern, the PC received 12.4 to 12.9 frames per second and every one was a new
capture. The scope completed 24 to 32 per second in the same time, so about half were never fetched.

## What it suggests (inference, not tested)

`DispSync()` reads the samples, redraws, and only then calls `SmplStart()`. The next pass checks for a
finished capture about a millisecond later, often too early, and then spends a whole pass redrawing the old
one. Restarting the sampler right after the samples are read would let it capture during the redraw. That
could give a new capture on nearly every pass down to about 1 ms/div, without slowing the LCD.

At 2 ms/div one screen of signal lasts 24 ms, so 26 per second would leave only about 14 ms for everything
that is not capturing. Slower settings cannot reach 26 with a full screen per capture: 5 ms/div takes 60 ms.

## Limits

- A capture is counted when the sampler reports a full screen and the whole trace was read. At 2 ms/div and
  slower, some captures completed without the trace being fully read, so the counts there are too low.
- 4 seconds per setting (6 for today's GUI), one run, one signal. Other triggers and tracks were only
  sampled: no trigger gave 23 to 30 new per second at 100 and 10 µs/div, and A+B with Vrms gave 35.
- The timing code adds a little work to each pass. Its cost was not measured separately.
- No browser was involved. "Today's GUI" imitates the page's request pattern.
