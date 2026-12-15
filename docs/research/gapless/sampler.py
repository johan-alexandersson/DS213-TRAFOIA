#!/usr/bin/env python3
"""PROTOTYPE - throwaway. The sampler test: can the scope record without gaps, and how fast? About 3 minutes.
Needs the gapless build flashed and the generator output wired to CH A. Close the GUI first.
   python3 docs/research/gapless/sampler.py
Menu settings, positions and trigger level are put back at the end."""
import json, os, statistics as st, struct, sys, time
from recording import *
from ds213ctl import VALUES
HERE = os.path.dirname(os.path.abspath(__file__)); R = {"lab": {}, "runs": []}; FULL, EMPTY, SCRNF, TRIGG, PSMPL = 8, 16, 64, 4, 2
s = SerialScope(*sys.argv[1:2]); x = s._exchange


def lst(n, us, clr): return x(f"LST {n} {us} {clr}", "LST", timeout=4, parse=lambda t, d: [struct.unpack_from("<II", d, CAP_OFF + 8 * i) for i in range(n)])
def lrd(ptr, n, reader=0, wait=999999):
    def parse(_, d):
        t0, t1 = struct.unpack_from("<II", d, CAP_OFF); p = d[CAP_OFF + 8:]
        return ((t1 - t0) & 0xFFFFFFFF) / 72 / n, p[:2 * n] if reader == 3 else [struct.unpack_from("<HH", p, 4 * i) for i in range(n)]
    return x(f"LRD {ptr} {n} {reader} {wait}", "LRD", timeout=4, parse=parse)
def lsu(rate, psmp, kind): p, a = divider(rate); x(f"LSU {p} {a} {psmp} {kind}", "OK", args=["LSU"])
def names(v): return "+".join(k for k, b in (("presampled", 2), ("trig", 4), ("FULL", 8), ("EMPTY", 16), ("SCREEN", 64)) if v & b) or "-"
def note(k, v, text): R["lab"][k] = v; print(f"  {text}", flush=True)
def steps(l):                                                # when the status changes
    out, last = [], None
    for t, v in l:
        if v & 0xDEDE != last: last = v & 0xDEDE; out.append((round(((t - l[0][0]) & 0xFFFFFFFF) / 72e3, 2), names(v & 255), names(v >> 8)))
    return out
data = lambda l: [(a >> 8, b >> 8, a & 1, b & 1) for a, b in l]
empty = lambda l: [bool((a | b) & EMPTY) for a, b in l]


def lab():
    print("1. Reading a full buffer"); x("LAB 1", "OK", args=["LAB"])
    cr = int(x("LSP 9", "LSP").split()[1]); br = cr >> 3 & 7; note("spi", cr, f"SPI clock: bus clock / {2 << br}")
    lsu(100e3, 0, 1); l = lst(300, 200, 1); note("fill", steps(l), f"status after a restart, 100,000 samples/s, trigger 'any': {steps(l)}")
    ref = {}; best = (0, br)
    for rd in (0, 1): ref[rd] = lrd(0, 700, rd)
    for rd in (0, 1): note(f"reader{rd}", ref[rd][0], f"reader {rd}: {ref[rd][0]:.2f} µs per sample (all channels), same data: {data(ref[rd][1]) == data(ref[0][1])}")
    ok = [rd for rd in (1,) if data(ref[rd][1]) == data(ref[0][1])]; rdr = max(ok) if ok else 0
    t, b = lrd(0, 700, 3); same = [(v[0]) for v in data(ref[0][1])]
    note("burst", b.hex()[:400], f"burst: {t:.2f} µs for a byte from both chips, {len(set(b[:700]))} different values in 700 bytes (one sample at a time gives {len(set(same))}; 1 or 2 = it does not step)")
    use = None
    if br:
        x(f"LSP {br - 1}", "LSP"); t, l = lrd(0, 700, rdr); good = data(l) == data(ref[0][1]); note("faster", (t, good), f"SPI twice as fast: {t:.2f} µs per sample, same data: {good}"); x(f"LSP {br}", "LSP")
    tail = [lrd(p, 780, rdr)[1] for p in (2340, 3120, 3900)]; e = [i for p, l in zip((2340, 3120, 3900), tail) for i, v in zip(range(p, p + 780), empty(l)) if v]
    note("depth", e[:3], f"buffer depth: first empty read at sample {e[0] if e else 'none'}")
    print("2. Reading while it samples")
    lsu(1000, 0, 1); t, l = lrd(0, 60, rdr, 20000); k = empty(l); n1 = k.index(True) if True in k else 60; time.sleep(.1)
    keep = lrd(9999, 20, rdr)[1]; back = lrd(n1, 20, rdr)[1]
    note("chase", (n1, data(keep), data(back)), f"20 ms after a restart at 1,000/s: {n1} samples, then empty. Empty reads move the pointer: {data(keep)[:8] != data(back)[:8]}")
    print("3. A trigger that never fires: does the sampler write round and round?")
    for psmp in (0, 1000, 4095):
        lsu(100e3, psmp, 0); l = lst(390, 300, 1); a = steps(l); p1 = lrd(0, 200, rdr)[1]; time.sleep(.0137); p2 = lrd(0, 200, rdr)[1]; l2 = lst(3, 10, 0)
        note(f"none{psmp}", (a, data(p1), empty(p1), data(p2), empty(p2)), f"presample {psmp}: status {a}; start of the buffer changes: {data(p1) != data(p2)}; empty reads {sum(empty(p1))}/200; now {names(l2[-1][1] & 255)}")
    return rdr


def run(label, rate, secs=3, **kw):
    """Records the generator's square wave and checks its period across every restart."""
    s._exchange("TIMR", "OK", args=["TIMR"]); r = Recording(s, rate, **kw); t = time.perf_counter(); time.sleep(secs); w = time.perf_counter() - t
    def parse(_, d):
        ls = d[CAP_OFF:].split(b"\0", 1)[0].decode().splitlines(); return {k: dict(zip(("n", "min", "max", "sum"), map(int, v))) for k, *v in (q.split() for q in ls[1:-1])}
    q = s._exchange("TIMG", "TMG", parse=parse); got = r.next; r.stop()
    lcd = q["pass"]["n"] / (q["pass"]["sum"] / 1e6); v = r.a if kw.get("chans", 3) & 1 else r.b
    good = [c for c in v if c != 255]; e = []
    if good:
        mid = (min(good) + max(good)) / 2; hy = max(3, (max(good) - min(good)) / 8); state = None
        for i, c in enumerate(v):
            if c == 255: state = None
            elif c > mid + hy:
                if state == 0: e.append(i)
                state = 1
            elif c < mid - hy: state = 0
    d = [y - z for z, y in zip(e, e[1:])]; P = r.rate / FREQ; cuts = [i for i, _ in r.slips]; cross, plain = [], []
    for z, y in zip(e, e[1:]):
        dev = (y - z) / P; k = max(1, round(dev)); (cross if any(z < c <= y for c in cuts) else plain).append((y - z) - k * P)
    out = dict(label=label, rate=r.rate, kw=kw, got=got, secs=w, lcd=lcd, restarts=r.seg, over=r.over, lost=r.lost, slips=[q for _, q in r.slips], cross=cross, plain=plain, edges=len(e), passmax=q["pass"]["max"] / 1e3, missed=s.skipped)
    R["runs"].append(out); m = lambda a: f"{st.mean(a):+6.2f} (worst {max(a, key=abs):+6.1f})" if a else "      -              "
    print(f"{label:22s} {r.rate:8.0f}/s | arrived {got / w:8.0f}/s  LCD/s {lcd:4.1f} | restarts {r.seg:4d}  overflows {r.over:3d} | at a restart: clock {m(out['slips'])}, signal {m(cross)} | elsewhere {m(plain)} samples", flush=True)
    return out


s.stream(); f0 = None
while not f0: f0 = s.next_frame(s.n, 2)
s.stream(False)
KEEP = os.path.join(HERE, "settings-before-sampler.json"); fresh = not os.path.exists(KEEP)
if fresh: json.dump({k: f0[k] for k in ("menu", "yn", "vt", "src")}, open(KEEP, "w"))
else: f0.update(json.load(open(KEEP))); print("an earlier run did not finish: its saved settings will be restored at the end")
try:
    s._exchange("TIMS 1", "OK", args=["TIMS"])
    for k, v in (("RUN", 1), ("SYN", 0), ("TRG", 1), ("OUT", 3), ("CPA", 1), ("RNA", 6), ("CPB", 1), ("T3S", 0), ("T4S", 0), ("TIM", VALUES["TIM"].index("10mS"))): s.set(k, v)
    s.position("A", 60); s.trigger_level("A", 100); s.set("FRQ", VALUES["FRQ"].index("1KHz")); FREQ = 1000; time.sleep(.5)
    rdr = lab(); x("LAB 0", "OK", args=["LAB"]); time.sleep(.3); R["reader"] = rdr
    print("4. Recording, with a 1 kHz square wave on CH A. 0 at a restart = nothing lost")
    for method, name, o in ((1, "restart", 2), (1, "restart+wait", 3), (2, "wrap", 0), (2, "wrap+pointer", 2)): run(name, 30e3, method=method, opts=o, reader=rdr)
    for rate in (10e3, 50e3, 70e3, 100e3, 130e3): run("restart+wait", rate, method=1, opts=3, reader=rdr)
    for rate in (10e3, 100e3, 130e3): run("wrap", rate, method=2, opts=0, reader=rdr)
    print("   one pair of channels (A and C)")
    for rate in (77e3, 100e3, 150e3, 200e3, 250e3): run("restart+wait A+C", rate, method=1, opts=3, reader=rdr, chans=1)
    for rate in (150e3, 250e3): run("wrap A+C", rate, method=2, opts=0, reader=rdr, chans=1)
    s.set("FRQ", VALUES["FRQ"].index("50Hz")); FREQ = 50; run("restart+wait slow", 1e3, 6, method=1, opts=3, reader=rdr)
except (TimeoutError, OSError) as e:
    json.dump(R, open(os.environ.get("OUT", os.path.join(HERE, "sampler.json")) + ".partial", "w"))
    sys.stdout.flush(); print(f"\nTHE SCOPE STOPPED ANSWERING: {e}\nSwitch it off and on, then run this again: your settings are saved and get restored at the end of a full run.", flush=True); os._exit(1)
finally:
    s.on_block = None
    for c in ("LAB 0", "GAP"): x(c, "OK")
    for k in NAMES:
        if k != "BTY":
            try: s.set(k, f0["menu"][k])
            except Exception as e: print("not restored", k, e)
    for c in (0, 1): s.position(c, f0["yn"][c])
    src = f0["src"]["V_T"]
    for c in [c for c in (0, 1) if c != src] + [src]: s.trigger_level(c, f0["vt"][c])
    x("TIMS 0", "OK", args=["TIMS"]); s.stream(); time.sleep(.2); f1 = None
    while not f1: f1 = s.next_frame(s.n, 2)
    print("settings restored:", all(f0[k] == f1[k] for k in ("yn", "vt")) and all(f0["menu"][k] == f1["menu"][k] for k in NAMES if k != "BTY"))
    json.dump(R, open(os.environ.get("OUT", os.path.join(HERE, "sampler.json")), "w")); s.close(); os.remove(KEEP)
