#!/usr/bin/env python3
"""PROTOTYPE - throwaway. Compares the old and new firmware behaviour. About 5 minutes.
Needs the one-exchange build flashed and the generator output wired to CH A.
   python3 docs/research/one-exchange/measure.py
Menu settings, positions and trigger level are put back at the end."""
import json, os, sys, time
from frame import frame, reads, ds213ctl, CAP_OFF, NAMES
from ds213ctl import VALUES
HERE = os.path.dirname(os.path.abspath(__file__)); pc = time.perf_counter; out = []; T = VALUES["TIM"].index


def stats(s):
    def parse(_, d):
        ls = d[CAP_OFF:].split(b"\0", 1)[0].decode().splitlines(); r = {k: int(v) for k, v in (x.split("=") for x in ls[0].split())}
        for l in ls[1:-1]: k, *v = l.split(); r[k] = dict(zip(("n", "min", "max", "sum"), map(int, v)))
        return r
    return s._exchange("TIMG", "TMG", parse=parse)


def old_gui(s, secs):                                      # today's page: CAPA, one GET, MEAS twice a second, 10 ms pause
    caps, end, m = [], pc() + secs, 0
    while pc() < end:
        caps.append(s._exchange("CAPA", "CPA", args=[4], parse=lambda t, d: int(t.split()[3])))
        if pc() - m > .5: m = pc(); s.measure("A"); s.measure("B")
        s.get("TIM"); time.sleep(.010)
    return caps


def new_gui(s, secs, first, pace, poll):
    caps, end, m, nxt = [], pc() + secs, 0, pc()
    while pc() < end:
        w = pc() - m > .5
        if w: m = pc()
        caps.append(frame(s, w, first, poll)["cap"])
        if pace: nxt = max(nxt + 1 / pace, pc()); time.sleep(max(0, nxt - pc()))
    return caps


def run(s, label, mode, kind="new", first=0.0, pace=0, poll=.004, secs=4):
    s._exchange(f"TIMO {mode}", "OK", args=["TIMO"]); time.sleep(.3); s._exchange("TIMR", "OK", args=["TIMR"])
    a, r0 = pc(), reads[0]
    caps = old_gui(s, secs) if kind == "old" else time.sleep(secs) or [] if kind == "idle" else new_gui(s, secs, first, pace, poll)
    w = pc() - a; n = reads[0] - r0; r = stats(s); win = r["pass"]["sum"] / 1e6
    r.update(label=label, mode=mode, kind=kind, first=first, pace=pace, poll=poll, caps=caps, frames_s=len(caps) / w, new_s=len(set(caps)) / w,
             lcd_s=r["pass"]["n"] / win, caps_s=r["full"] / win, reads=n / max(1, len(caps))); out.append(r)
    print(f"{label:9s} mode {mode} {kind:4s} wait {first*1e3:2.0f} poll {poll*1e3:.0f} pace {pace:2d} | PC frames/s {r['frames_s']:5.1f}  NEW/s {r['new_s']:5.1f}"
          f" | scope captures/s {r['caps_s']:5.1f} (+{r['part']})  LCD/s {r['lcd_s']:5.1f}  reads/frame {r['reads']:.1f}", flush=True)


s = ds213ctl.Scope(); f0 = None
try:
    f0 = frame(s); s._exchange("TIMS 1", "OK", args=["TIMS"]); print("mode bits: 1 sampler first, 2 fast copy, 4 answer during redraw")
    for k, v in (("RUN", 1), ("SYN", 0), ("TRG", 0), ("OUT", 3), ("CPA", 1), ("RNA", 6), ("CPB", 2), ("T3S", 0), ("T4S", 0)): s.set(k, v)
    s.position("A", 60); s.trigger_level("A", 100)
    def tim(t): s.set("FRQ", VALUES["FRQ"].index("1KHz" if T(t) <= T("200uS") else "10KHz")); s.set("TIM", T(t)); time.sleep(1)
    for t in ("2mS", "1mS", "500uS", "200uS", "100uS", "10uS", "1uS"):
        tim(t); run(s, t, 0, "old"); run(s, t, 7, "idle", secs=3)
        for mode in (0, 1, 3, 7): run(s, t, mode)
    for t in ("1mS", "10uS"):
        tim(t); print("-- how long to wait before the first look")
        for first in (.004, .008, .012, .016): run(s, t, 7, first=first)
        run(s, t, 7, poll=0); print("-- with a speed limit")
        for pace in (27, 30, 33):
            for first in (0, .008, .012): run(s, t, 7, first=first, pace=pace)
finally:
    if f0:
        for k in NAMES:
            if k != "BTY":
                try: s.set(k, f0["menu"][k])
                except Exception as e: print("not restored", k, e)
        for c in (0, 1): s.position(c, f0["yn"][c])
        src = f0["src"]["V_T"]
        for c in [c for c in (0, 1) if c != src] + [src]: s.trigger_level(c, f0["vt"][c])
        s._exchange("TIMO 7", "OK", args=["TIMO"]); s._exchange("TIMS 0", "OK", args=["TIMS"])
        f1 = frame(s); print("settings restored:", all(f0[k] == f1[k] for k in ("yn", "vt")) and all(f0["menu"][k] == f1["menu"][k] for k in NAMES if k != "BTY"))
        json.dump(out, open(os.path.join(HERE, "one-exchange.json"), "w"))
    dev = s.dev; s.close(); ds213ctl._mac_diskutil("mountDisk", dev)
