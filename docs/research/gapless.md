# Gapless recording: the sampler test and a first roll view

Measured 2026-12-12 on the user's DS213 with a throwaway firmware build. Terms follow `GLOSSARY.md`.
Scripts, data and the firmware patch are in `docs/research/gapless/`.

## Answer

- **Yes, the buffer can be read while it wraps around.** With a trigger that never fires, the sampler keeps writing
  round its 4096 samples and never has to restart. Nothing was lost in the runs below, up to 60,000 samples/s on
  all channels and 77,000 on A and C only.
- **The LCD sets the practical limit.** To keep 44 redraws per second: about 30,000 samples/s on all channels
  (40,000 gave 43), or about 50,000 on A and C only.
- **The hard limit** is about 81,000 samples/s on all channels and 125,000 on A and C. The scope cannot read faster.
- **A quick restart also works**, but loses up to about one sample each time at higher rates. Wrapping is better.

## Measurements

1 kHz sine on CH A, channels C and D switched off, about 5 s per run, once each. Every run showed 1000 Hz.

| Samples/s | Channels | LCD redraws/s | Lost, wrapping | Lost, restarting |
|---|---|---|---|---|
| 10,000 | all | 62 | 0 | 0 |
| 20,000 | all | 58 | - | 0 |
| 30,000 | all | 51 | 0 | 0 |
| 40,000 | all | 43 | - | 0 |
| 60,000 | all | 29 | 0 | 106 |
| 30,000 | A and C | 58 | 0 | 0 |
| 50,000 | A and C | 48 | - | 0 |
| 77,000 | A and C | 36 | 0 | 63 |
| 90,000 | A and C | 30 | - | 473 |

The LCD showed about 60 redraws per second with the normal view in this setup. `rates.py` repeats these runs.
The roll page was also run on the scope: 30,000 samples/s for 9 s, nothing lost, LCD at 51.

## What this means for UART decoding (calculated, not tried)

| Baud | At 5 samples per bit | Verdict |
|---|---|---|
| 9,600 | 48,000/s | fits on one channel pair with the LCD at full speed |
| 19,200 | 96,000/s | only at about 4 samples per bit, with the LCD at about 36 |
| 38,400 and up | 192,000/s and up | not gapless; use single captures |

## Facts about the sampler

- The `TDIV` register has 11 bits (0 to 2047). Larger values lose their top bits and the sampler runs too fast.
- The "empty" flag is reliable, and an empty read does not move the read pointer.
- One chip can be empty while the other is not, so the read pointer must be set again after an empty read.
- Reading all channels takes 6.7 µs per sample with the original routine and 5.5 µs with a tighter one. The SPI bus
  already runs at its fastest setting. Holding the chip selected does not step to the next sample.
- Never queue two SPI bytes at once: an interrupt in between loses one, and the scope freezes until restarted.
  The first version of this build did that.

## Limits

- Runs were short, with one signal, on one Mac. Hours of recording have not been tried.
- `sampler.json` is from before the divider fix: its runs at 30,000/s and below really ran at 55,000 to 78,000/s.
- The build the measurements used still contains the faulty fast reader, unused. The patch and hex have it removed.
- `selftest.py` has not been run on this firmware.
