#!/usr/bin/env python3
"""plot_csv.py -- plot a DS213 scope waveform CSV (from the GUI recorder /
`gui.py` "save CSV", or POST /api/record/csv) as a PNG that looks like the scope.

The CSV is: a `#`-prefixed metadata header (backend, timebase, per-channel V/div,
px-per-div), then `Time(s),CHA(V),CHB(V)` rows. IMPORTANT about time: each recorded
FRAME is one 360-column screen snapshot whose columns span just one screen-width of
time (timebase x 12 div, e.g. 2.4 ms at 200uS/div), but consecutive frames are stamped
at their wall-clock capture times -- which are ~0.1-0.5 s apart (the recorder grabs
~10 frames/s). So on a raw wall-clock axis each 2.4 ms frame is a thin sliver and the
big gaps between them would be drawn as straight lines across nothing (a sine then
looks like sawtooth). We therefore SPLIT the file back into frames at the time gaps.

Two views:
  --view screen (default): overlay every frame on a common per-frame time axis
      (0..screen-width), i.e. exactly what one scope screen / the LCD shows -- ideal
      for comparing against a device screenshot. With a trigger armed the frames stack.
  --view strip: the wall-clock strip, but with the line BROKEN between frames so no
      false cross-gap lines -- useful for a slow/changing signal recorded over seconds.

Usage:
  .venv/bin/python DS213-TRAFOIA/host/plot_csv.py [in.csv] [-o out.png] [--view screen|strip]
  (needs matplotlib -- it lives in the repo .venv)
"""
import argparse
import csv as _csv
import sys

import matplotlib
matplotlib.use("Agg")                       # headless: render straight to a file
import matplotlib.pyplot as plt             # noqa: E402

# scope trace colours (match gui.py track_style / the LCD)
CHA_COL, CHB_COL = "#50a0ff", "#ffdc3c"
BG, GRID, FG = "#04060a", "#1b2530", "#9fb0c0"


def load(path):
    """Return (meta:dict, t:list, cha:list[float|None], chb:list[float|None])."""
    meta, t, cha, chb = {}, [], [], []
    with open(path, newline="") as f:
        rdr = _csv.reader(f)
        header_seen = False
        for row in rdr:
            if not row:
                continue
            if row[0].startswith("#"):                  # "# key,value" metadata
                key = row[0].lstrip("# ").strip()
                meta[key] = row[1].strip() if len(row) > 1 else ""
                continue
            if not header_seen and row[0].startswith("Time"):
                header_seen = True
                continue
            try:
                t.append(float(row[0]))
            except (ValueError, IndexError):
                continue
            cha.append(float(row[1]) if len(row) > 1 and row[1] != "" else None)
            chb.append(float(row[2]) if len(row) > 2 and row[2] != "" else None)
    return meta, t, cha, chb


def split_frames(t):
    """Frame boundaries = where the row-to-row time step jumps far beyond the steady
    within-frame column step (the wall-clock gap between snapshots). Returns a list of
    (start, end) index ranges."""
    if len(t) < 2:
        return [(0, len(t))]
    steps = sorted(t[i + 1] - t[i] for i in range(len(t) - 1) if t[i + 1] > t[i])
    col = steps[len(steps) // 2] if steps else 0.0      # median = within-frame dt
    thresh = max(col * 5, 1e-9)
    bounds, start = [], 0
    for i in range(1, len(t)):
        if t[i] - t[i - 1] > thresh:
            bounds.append((start, i)); start = i
    bounds.append((start, len(t)))
    return bounds


def _stats(name, vals):
    v = [x for x in vals if x is not None]
    if not v:
        return f"{name}: (no samples)"
    return (f"{name}: n={len(v)} min={min(v):.3g}V max={max(v):.3g}V "
            f"Vpp={max(v) - min(v):.3g}V")


def plot(path, out, view="screen"):
    meta, t, cha, chb = load(path)
    if not t:
        sys.exit(f"{path}: no data rows found")
    frames = split_frames(t)
    have_b = any(x is not None for x in chb)
    print(f"# {path}: {len(t)} points, {len(frames)} frame(s), "
          f"{(t[-1] - t[0]) * 1e3:.1f} ms wall-clock")
    print("#", _stats("CHA", cha)); print("#", _stats("CHB", chb))

    fig, ax = plt.subplots(figsize=(12, 5), facecolor=BG)
    ax.set_facecolor(BG)
    nan = float("nan")

    if view == "screen":
        # overlay every frame on a 0-based per-frame time axis (ms) -> one scope screen
        for k, (s, e) in enumerate(frames):
            t0 = t[s]
            xs = [(t[i] - t0) * 1e3 for i in range(s, e)]            # ms within frame
            a = [nan if cha[i] is None else cha[i] for i in range(s, e)]
            alpha = 0.45 if len(frames) > 1 and k < len(frames) - 1 else 1.0
            ax.plot(xs, a, color=CHA_COL, lw=1.3, alpha=alpha,
                    label="CH A" if k == len(frames) - 1 else None)
            if have_b:
                b = [nan if chb[i] is None else chb[i] for i in range(s, e)]
                ax.plot(xs, b, color=CHB_COL, lw=1.3, alpha=alpha,
                        label="CH B" if k == len(frames) - 1 else None)
        ax.set_xlabel("Time within sweep (ms)", color=FG)
        sub = f"{len(frames)} frame(s) overlaid (one scope screen)"
    else:  # strip: wall-clock, line broken between frames (no false cross-gap lines)
        xa, ya, yb = [], [], []
        for (s, e) in frames:
            for i in range(s, e):
                xa.append(t[i])
                ya.append(nan if cha[i] is None else cha[i])
                yb.append(nan if chb[i] is None else chb[i])
            xa.append(nan); ya.append(nan); yb.append(nan)          # break between frames
        ax.plot(xa, ya, color=CHA_COL, lw=1.2, label="CH A")
        if have_b:
            ax.plot(xa, yb, color=CHB_COL, lw=1.2, label="CH B")
        ax.set_xlabel("Time (s, wall-clock)", color=FG)
        sub = f"{len(frames)} frame(s) over {(t[-1] - t[0]) * 1e3:.0f} ms"

    tb, va, vb = meta.get("timebase", "?"), meta.get("CHA_Vdiv", "?"), meta.get("CHB_Vdiv", "?")
    ax.set_title(f"DS213 waveform   timebase {tb}/div   CH A {va}/div"
                 + (f"   CH B {vb}/div" if have_b else "") + f"   — {sub}",
                 color=FG, fontsize=11)
    ax.set_ylabel("Volts", color=FG)
    ax.grid(True, color=GRID, lw=0.7)
    ax.tick_params(colors=FG)
    for s in ax.spines.values():
        s.set_color(GRID)
    if have_b:
        ax.legend(facecolor="#10161e", edgecolor=GRID, labelcolor=FG)
    fig.tight_layout()
    fig.savefig(out, dpi=110, facecolor=BG)
    print(f"# wrote {out}")
    return out


def main():
    ap = argparse.ArgumentParser(description="plot a DS213 waveform CSV")
    ap.add_argument("csv", nargs="?", default="ds213_waveform.csv")
    ap.add_argument("-o", "--out", default=None, help="output PNG (default: <csv>.png)")
    ap.add_argument("--view", choices=["screen", "strip"], default="screen",
                    help="screen: overlay frames on one sweep (LCD-comparable, default); "
                         "strip: wall-clock, broken between frames")
    a = ap.parse_args()
    out = a.out or (a.csv.rsplit(".", 1)[0] + ".png")
    plot(a.csv, out, a.view)


if __name__ == "__main__":
    main()
