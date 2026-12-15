# Where the time of one GUI round goes

Measured 2026-12-12 on the user's DS213 with its current firmware, macOS 27.2.1, M1 Pro. Terms follow
`GLOSSARY.md`.

## Answer

- **An exchange takes about 28 to 33 ms on average, not 40 ms.** `PING`, `GET`, `CAPA` and `MEAS` cost
  nearly the same, so the cost is the channel, not the command.
- **A sector write takes 8.6 ms and a sector read 6.0 ms.** One write and one read set a floor near
  15 ms. The rest is waiting for a loop pass and for the next poll.
- **The browser adds about 15 ms per round:** about 3 ms of HTTP and page work, and a deliberate pause of
  10 ms that takes 11 to 12 ms in practice.
- **This explains the 12 frames/s.** The measured rounds predict about 12.4.
- **No command was lost** in 3,752 exchanges, so the 250 ms resend costs nothing here.
- **Dropping the `GET` is the largest host-side saving**, 28 ms per round. `CAPA` alone ran at 33.5
  exchanges/s with no browser. That counts frames. It does not prove 33.5 new captures/s.

## Timings

Milliseconds. "Back to back" sends each command as soon as the previous reply is read. [L] is the live
run and [H] the synthetic browser run; see [Sources](#sources).

| What | n | median | p10 | p90 | p99 | max | mean |
|---|---|---|---|---|---|---|---|
| Sector read, 4096 bytes [L] | 200 | 5.97 | 5.92 | 6.03 | 6.11 | 6.39 | 5.97 |
| Sector write, 4096 bytes [L] | 200 | 8.61 | 8.39 | 8.93 | 9.48 | 10.02 | 8.66 |
| `time.sleep(0.004)`, the poll pause [L] | 200 | 5.00 | 4.54 | 5.01 | 5.03 | 5.04 | 4.91 |
| `PING`, back to back [L] | 200 | 35.82 | 25.28 | 36.76 | 47.60 | 47.71 | 31.65 |
| `GET TIM`, back to back [L] | 200 | 35.82 | 25.35 | 36.87 | 47.68 | 48.04 | 31.47 |
| `CAPA`, back to back [L] | 200 | 25.93 | 25.41 | 37.01 | 48.03 | 48.10 | 29.84 |
| `MEAS A`, back to back [L] | 200 | 24.51 | 24.08 | 35.10 | 45.59 | 45.95 | 28.02 |
| `MEAS B`, back to back [L] | 200 | 24.53 | 24.11 | 35.21 | 45.56 | 45.90 | 27.99 |
| `PING`, no poll pause [L] | 200 | 19.92 | 19.30 | 35.72 | 41.63 | 48.03 | 24.06 |
| `CAPA`, no poll pause [L] | 200 | 26.72 | 25.06 | 38.67 | 44.95 | 45.10 | 28.59 |

Exchange times come in steps of about 11 ms (25, 36, 47), because each extra poll costs a 6 ms read plus
a 5 ms pause. Means are therefore safer to compare than medians. Exchanges needed 2.3 to 2.6 polls on
average with the normal pause.

## What one round does

1. `GET /api/traces` (`DS213-TRAFOIA/host/gui_page.html` line 724) runs one `CAPA`
   (`DS213-TRAFOIA/host/gui.py` line 832, `gui.py:266`, `DS213-TRAFOIA/host/ds213ctl.py` line 497).
2. If 500 ms have passed, `/api/meas` (`gui_page.html:727`) runs `MEAS 0` and `MEAS 1` (`gui.py:283-285`).
3. `/api/menu?items=<one>` (`gui_page.html:731`) runs one `GET` (`gui.py:831`, `gui.py:241`).
4. The page sleeps for at least 10 ms (`gui_page.html:738`), even at the "Fastest" setting, which is the
   default rate 0 (`gui_page.html:228`, `gui_page.html:403`).

The page requests run one after another, and device access is serialised by a lock (`gui.py:219`).

Each exchange is one sector write (`ds213ctl.py:425`), then a read of the response sector
(`ds213ctl.py:429`) and a 4 ms pause (`ds213ctl.py:440`) until the reply matches. A command unanswered for
250 ms is sent again (`ds213ctl.py:427`, `ds213ctl.py:438-439`).

In the firmware, the USB write only stores the command (`DS213-TRAFOIA/Program/APP/Control.c` line 121-125).
`PollControl()` handles it, at most one per loop pass (`Control.c:748`), at the top of the main loop
(`DS213-TRAFOIA/Program/APP/Main.c` line 141-145). The same pass then runs `DispSync()`, which redraws the
waveform area whether or not there is new data (`DS213-TRAFOIA/Program/APP/Process.c` line 128).

## Budget of one round

Averages over 258 rounds in 20.1 s, repeating the page's sequence without HTTP [L]. `MEAS` is spread over
all rounds, since only 38 of them included it.

| Part | ms per round |
|---|---|
| `CAPA` | 29.3 |
| `GET` | 28.2 |
| `MEAS A` and `MEAS B`, spread | 8.3 |
| The 10 ms pause, as it ran | 12.0 |
| **Round without browser, measured** | **77.9 (12.8 rounds/s)** |
| HTTP and page requests, from the synthetic run [H] | + 3.3 |
| Pause runs slightly shorter in the page [H] | - 0.6 |
| **Predicted with browser** | **80.6 (12.4 frames/s)** |
| Observed by the user | about 83 (12 frames/s) |

The 2 to 3 ms difference is within how precisely the footer was read: anything from 12.0 to 12.9
frames/s means 77 to 83 ms. Page load with FFT or persistence on was not measured.

- A typical round without `MEAS` takes 64 ms and one with `MEAS` 123 ms (medians), so frames arrive
  unevenly, with a hitch twice a second.
- The parts do not add up exactly when something is removed. Taking out the 12 ms pause saved only
  9.4 ms (68.5 ms, 14.6 rounds/s), because the next command then waits longer for a loop pass.

### Browser share

Measured against `gui.py --synthetic` in headless Chrome, 1,284 rounds [H]:

| Part | mean ms |
|---|---|
| `/api/traces` as seen by the page | 2.99, of which about 1.0 is generating the fake signal |
| `/api/menu?items=<one>` | 1.15 |
| `/api/meas` | 1.21 |
| Between requests: the pause plus page code | 11.4 (median) |
| Whole round | 15.6 (64 frames/s) |

The server never keeps connections alive: it answers as HTTP/1.0 [H], since the handler sets no protocol
version (`gui.py:802-812`). Over loopback this is cheap. From Python with a new connection each time, the
medians are 1.53, 0.27 and 0.28 ms for the three requests.

## Loop pass length (inference, not a measurement)

**A loop pass probably averages 22 to 24 ms, with some passes of 30 ms or more.** The evidence [L]:

- **Upper limit on the average.** Each exchange needs its own loop pass (`Control.c:748`). `PING` without
  a poll pause sustained 41.6 exchanges/s, so there were at least 41.6 passes/s, or at most 24.0 ms each.
- **Distribution of waiting times.** 300 `PING` and 300 `CAPA` were sent at random moments, without a
  poll pause. The reply was first seen on poll 2, 3 and 4 in roughly equal shares (26, 28 and 27 % for
  `PING`; 27, 27 and 29 % for `CAPA`), then fell to 10 to 12 % on poll 5 and 6 % or less later. A flat
  start that then drops is what waiting for a pass of fairly constant length looks like. The flat part,
  at one poll per 6.1 ms, implies an average near 22.5 ms.
- **Long passes exist.** About 5 % of commands waited more than 24 ms, and the longest at least 36.9 ms.

This holds only for the settings used. The firmware timing build must confirm it.

## Limits

- **One setting only:** TIM 10uS, SYN AUTO, RUN SMPL, both channels AC at 10 V/div. Slow time/div,
  other sync modes and other tracks may change the loop pass.
- **New captures were not counted.** In the four series checked (200, 200, 258 and 292 `CAPA` replies),
  every reply had trace bytes different from the one before [L]. Noise and partly refreshed traces also
  cause differences, so this is a hint only. The reply carries no capture number (`Control.c:277-284`).
- Waiting times are known only to within one poll, about 6 ms.
- The browser share was measured separately with a fake signal, not together with the scope.
- One run on one Mac, under normal desktop load.

## How it was measured

- A script used the repository's own `Scope` class unchanged and time-stamped each sector write and read
  it made with `time.perf_counter`. It sent only `PING`, `GET`, `CAPA` and `MEAS`. Nothing was flashed
  and no setting was changed; the settings read before and after were the same.
- The GUI was closed during the run. The DS213 volume was mounted again afterwards.
- The browser part used a separate synthetic server on a loopback port and a headless Chrome with a
  temporary profile, timing the page's own `fetch` calls for 20 s.

### Sources

Samples and throwaway scripts are kept in `docs/research/round-timing/`.

- **[L]** `round-timing-live-185221.json`, with the printed summary in `live-summary.txt`. Script:
  `time_round.py`. Averages and shares: `analyse.py`.
- **[H]** `http-leg.json`. Scripts: `http_leg.py` and `page_rate.mjs`.
