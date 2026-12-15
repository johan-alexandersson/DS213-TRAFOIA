#!/usr/bin/env python3
"""PROTOTYPE - throwaway. Times the firmware's loop pass and counts new captures.
Needs the timing build flashed and the generator output wired to CH A. About 5 minutes.
   python3 docs/research/loop-timing/time_loop.py          (--fake = dry run, no scope)
Changes settings while it runs and restores the menu settings at the end. CH A's position
and trigger level cannot be read back; they end at the ZERO defaults (100 and 128)."""
import sys; sys.dont_write_bytecode = True
import json, os, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../DS213-TRAFOIA/host"))
import ds213ctl
from ds213ctl import VALUES, CAP_OFF
pc = time.perf_counter
SEG = ["pass", "poll", "menu", "read", "draw", "lcdwait", "meas", "rest", "capgap"]
SAVE = ["CPA","RNA","CPB","RNB","T3S","T4S","TRG","SYN","TIM","OUT","FRQ","TM1","TM2","VM1","VM2","RUN","XNP","T_0"]
DIV = [1,.5,.2,.1,.05,.02,.01,.005,.002,.001,5e-4,2e-4,1e-4,5e-5,2e-5,1e-5,5e-6,2e-6,1e-6,5e-7,2e-7,1e-7]


class Fake:
    dev = "fake"
    def __init__(self): self.m = {k: 1 for k in SAVE}; self.t = pc()
    def get(self, i): return self.m[i]
    def set(self, i, v): self.m[i] = v
    def ping(self): return "PONG"
    def position(self, *a): pass
    trigger_level = position
    def measure(self, ch): time.sleep(.028)
    def close(self): pass
    def _exchange(self, text, verb, args=None, parse=None, **k):
        time.sleep(.002 if SMOKE else .028)
        if text == "TIMR": self.t = pc()
        if text == "TIMG":
            n = int((pc() - self.t) / .023) + 1
            body = f"cyc=1 seq=9 full={n} part=0 fps=43 win={int((pc()-self.t)*72e6)}\n"
            body += "".join(f"{s} {n} 100 23000 {n*23000}\n" for s in SEG) + "hist" + " 1" * 40 + "\n"
            return parse("TMG 1", b"\0" * CAP_OFF + body.encode() + b"\0")
        if text == "CAPA": return parse(f"CPA 4 1440 {int(pc()/.023)}", b"")
        return "OK"


def stats(s):
    def parse(_, d):
        ls = d[CAP_OFF:].split(b"\0", 1)[0].decode().splitlines()
        r = {k: int(v) for k, v in (x.split("=") for x in ls[0].split())}
        for l in ls[1:-1]:
            k, n, lo, hi, tot = l.split(); r[k] = dict(n=int(n), min=int(lo), max=int(hi), sum=int(tot))
        r["hist"] = [int(x) for x in ls[-1].split()[1:]]; return r
    return s._exchange("TIMG", "TMG", parse=parse)


def capa(s): return s._exchange("CAPA", "CPA", args=[4], parse=lambda t, d: int(t.split()[3]))


def load(s, kind, secs):
    """Run one host load for secs; returns the capture numbers that CAPA delivered."""
    seqs, end, meas = [], pc() + secs, 0
    if kind == "idle": time.sleep(secs); return seqs
    while pc() < end:
        seqs.append(capa(s))
        if kind == "gui":                                  # what today's page does per round
            if pc() - meas > .5: meas = pc(); s.measure("A"); s.measure("B")
            s.get("TIM"); time.sleep(.010)
    return seqs


def run(s, label, kind, secs, out):
    s._exchange("TIMR", "OK", args=["TIMR"]); a = pc()
    seqs = load(s, kind, secs); r = stats(s); b = pc()
    win = r["pass"]["sum"] / 1e6 or 1e-9
    r.update(label=label, kind=kind, wall=b - a, seqs=seqs, passes_s=r["pass"]["n"] / win, caps_s=r["full"] / win,
             frames_s=len(seqs) / (b - a), new_s=len(set(seqs)) / (b - a))
    out.append(r); ms = lambda k: r[k]["sum"] / max(1, r["pass"]["n"]) / 1e3
    print(f"{label:22s} {kind:5s} redraws/s {r['passes_s']:5.1f}  captures/s {r['caps_s']:5.1f} (+{r['part']} partial)"
          f"  PC frames/s {r['frames_s']:5.1f} new/s {r['new_s']:5.1f} | ms/pass {ms('pass'):5.1f} (max {r['pass']['max']/1e3:5.1f}):"
          f" read {ms('read'):4.1f} draw {ms('draw'):4.1f} (lcd wait {ms('lcdwait'):4.1f}) menu {ms('menu'):4.1f}"
          f" poll {ms('poll'):4.1f} meas {ms('meas'):4.1f} rest {ms('rest'):4.1f}", flush=True)


def main():
    global SMOKE; SMOKE = "--fake" in sys.argv
    s = Fake() if SMOKE else ds213ctl.Scope(); out = []; saved = {}
    sec = (lambda x: .05) if SMOKE else (lambda x: x)
    try:
        try: s._exchange("TIMS 1", "OK", args=["TIMS"])
        except ValueError: sys.exit("the timing build is not running on the scope")
        saved = {k: s.get(k) for k in SAVE}; print("settings before:", saved)
        for k, v in (("RUN", 1), ("SYN", 0), ("TRG", 0), ("OUT", VALUES["OUT"].index("SQR")), ("CPA", VALUES["CPA"].index("DC")),
                     ("RNA", VALUES["RNA"].index("1V")), ("CPB", 2), ("T3S", 0), ("T4S", 0)): s.set(k, v)
        s.position("A", 60); s.trigger_level("A", 100)
        def tim(i, f="10KHz"):
            s.set("FRQ", VALUES["FRQ"].index(f)); s.set("TIM", i); time.sleep(sec(max(1, DIV[i] * 26)))
        T = VALUES["TIM"].index
        for i in range(T("100mS"), len(DIV)):               # every time/div from 100 ms down
            tim(i, "10Hz" if DIV[i] >= .05 else "100Hz" if DIV[i] >= .002 else "1KHz" if DIV[i] >= 2e-4 else "10KHz" if DIV[i] >= 2e-5 else "100KHz" if "100KHz" in VALUES["FRQ"] else "50KHz")
            for kind in ("idle", "capa"): run(s, VALUES["TIM"][i] + "/div", kind, sec(max(4, DIV[i] * 60)), out)
        for t in ("1mS", "100uS", "10uS"):
            tim(T(t), "1KHz" if t == "1mS" else "10KHz"); run(s, t + " as today's GUI", "gui", sec(6), out)
        for t in ("2mS", "100uS", "10uS"):                   # NORM counts triggered captures only
            tim(T(t), "1KHz"if t == "2mS" else "10KHz"); s.set("SYN", 1); time.sleep(sec(1)); run(s, t + " NORM", "capa", sec(4), out); s.set("SYN", 0)
        s.trigger_level("A", 190)
        for t in ("2mS", "100uS", "10uS"): tim(T(t)); run(s, t + " no trigger", "capa", sec(4), out)
        s.trigger_level("A", 100); tim(T("100uS"))
        s.set("T3S", 2); s.set("VM1", VALUES["VM1"].index("Vrms") if "Vrms" in VALUES["VM1"] else 1); time.sleep(sec(1))
        run(s, "100uS A+B and Vrms on", "capa", sec(4), out)
    finally:
        if saved:
            for k, v in saved.items():
                try: s.set(k, v)
                except Exception as e: print("not restored:", k, v, e)
            s.position("A", 100); s.trigger_level("A", 128)
            s._exchange("TIMS 0", "OK", args=["TIMS"])
            print("settings restored:", {k: s.get(k) for k in SAVE} == saved)
        dev = s.dev; s.close()
        if not SMOKE:
            json.dump(out, open(os.path.join(HERE, "loop-timing.json"), "w")); ds213ctl._mac_diskutil("mountDisk", dev)


main()
