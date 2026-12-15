#!/usr/bin/env python3
"""PROTOTYPE - throwaway. Measures the serial port and the live stream. About 2.5 minutes, no password.
Needs the serial build flashed and the generator output wired to CH A.
   python3 docs/research/serial-port/measure.py
Menu settings, positions and trigger level are put back at the end."""
import json, os, statistics as st, subprocess, sys, time
from serialscope import SerialScope, find_ports, NAMES, CAP_OFF
from ds213ctl import VALUES
HERE = os.path.dirname(os.path.abspath(__file__)); pc = time.perf_counter; T = VALUES["TIM"].index; out = []


def stats(s):
    def parse(_, d):
        ls = d[CAP_OFF:].split(b"\0", 1)[0].decode().splitlines(); r = {k: int(v) for k, v in (x.split("=") for x in ls[0].split())}
        for l in ls[1:-1]: k, *v = l.split(); r[k] = dict(zip(("n", "min", "max", "sum"), map(int, v)))
        return r
    return s._exchange("TIMG", "TMG", parse=parse)


def run(s, label, stream, pace=0, asks=False, secs=4):
    s.stream(stream, pace); time.sleep(.4); s._exchange("TIMR", "OK", args=["TIMR"])
    a, by, mi, sk = pc(), s.bytes, s.missed, s.skipped; n, caps, at, lat, q = s.n, [], [], [], a
    while pc() < a + secs:
        f = s.next_frame(n, .05) if stream else time.sleep(.02)
        if f: n = f["n"]; caps.append(f["cap"]); at.append(f["at"])
        if asks and pc() > q: t = pc(); s.get("TIM"); lat.append((pc() - t) * 1e3); q = pc() + .1
    w = pc() - a; by, mi, sk = s.bytes - by, s.missed - mi, s.skipped - sk; r = stats(s); win = r["pass"]["sum"] / 1e6
    gaps = [(y - x) * 1e3 for x, y in zip(at, at[1:])]
    r.update(label=label, stream=stream, pace=pace, asks=asks, caps=caps, gaps=gaps, lat=lat, frames_s=len(caps) / w, new_s=len(set(caps)) / w,
             lcd_s=r["pass"]["n"] / win, caps_s=r["full"] / win, kB_s=by / w / 1e3, missed=mi, damaged=sk); out.append(r)
    print(f"{label:6s} {'stream' if stream else 'quiet ':6s} limit {pace:2d} | frames/s {r['frames_s']:5.1f}  NEW/s {r['new_s']:5.1f} | scope captures/s {r['caps_s']:5.1f}"
          f"  LCD/s {r['lcd_s']:5.1f} | {r['kB_s']:5.1f} kB/s  missed {mi}  damaged {sk}"
          + (f"  longest gap {max(gaps):.0f} ms" if gaps else "") + (f" | command {st.median(lat):.1f} ms, worst {max(lat):.1f}" if lat else ""), flush=True)


print("ports:", find_ports()); t = pc(); s = SerialScope(*sys.argv[1:2]); print(f"opened {s.dev} in {(pc() - t) * 1e3:.0f} ms, no password")
if sys.platform == "darwin": print("the disk beside it:", "found" if "DS213" in subprocess.run(["diskutil", "list", "external"], capture_output=True, text=True).stdout else "NOT FOUND")
s.stream(); f0 = None
while not f0: f0 = s.next_frame(s.n, 2)
try:
    s._exchange("TIMS 1", "OK", args=["TIMS"])
    for k, v in (("RUN", 1), ("SYN", 0), ("TRG", 0), ("OUT", 3), ("CPA", 1), ("RNA", 6), ("CPB", 2), ("T3S", 0), ("T4S", 0)): s.set(k, v)
    s.position("A", 60); s.trigger_level("A", 100)
    def tim(t): s.set("FRQ", VALUES["FRQ"].index("1KHz" if T(t) <= T("200uS") else "10KHz")); s.set("TIM", T(t)); time.sleep(1)
    for t in ("2mS", "1mS", "500uS", "200uS", "100uS", "10uS", "1uS"):
        tim(t); run(s, t, False, secs=3); run(s, t, True); run(s, t, True, 30)
    for t in ("1mS", "10uS"):
        tim(t)
        for pace in (30, 35, 40, 0): run(s, t, True, pace, asks=True)
finally:
    s.stream(False)
    for k in NAMES:
        if k != "BTY":
            try: s.set(k, f0["menu"][k])
            except Exception as e: print("not restored", k, e)
    for c in (0, 1): s.position(c, f0["yn"][c])
    src = f0["src"]["V_T"]
    for c in [c for c in (0, 1) if c != src] + [src]: s.trigger_level(c, f0["vt"][c])
    s._exchange("TIMS 0", "OK", args=["TIMS"]); s.stream(); time.sleep(.2); f1 = None
    while not f1: f1 = s.next_frame(s.n, 2)
    print("settings restored:", all(f0[k] == f1[k] for k in ("yn", "vt")) and all(f0["menu"][k] == f1["menu"][k] for k in NAMES if k != "BTY"))
    json.dump(out, open(os.environ.get("OUT", os.path.join(HERE, "serial-port.json")), "w")); s.close()
