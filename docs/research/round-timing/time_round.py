#!/usr/bin/env python3
"""Time DS213 exchanges from the host. Only PING, GET, CAPA and MEAS are sent.
   time_round.py            one run against the scope
   time_round.py --fake     dry run with a simulated firmware, touches no disk"""
import sys; sys.dont_write_bytecode = True
import argparse, collections, hashlib, json, os, random, re, subprocess, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "~/Downloads/DS213-TRAFOIA-1.0.0"
sys.path.insert(0, REPO + "/DS213-TRAFOIA/host")
import ds213ctl
pc = time.perf_counter
ITEMS = ["CPA","RNA","CPB","RNB","TIM","TRG","SYN","V_T","OUT","FRQ","T3S","T4S",
         "TM1","TM2","VM1","VM2","RUN","T_0","XNP"]             # gui.py CONTROL_ITEMS
ALLOWED = re.compile(r"PING|CAPA|GET \d+|MEAS [01]")


class FakeScope(ds213ctl.Scope):
    """Firmware stand-in: one command per 40 ms pass, 5 ms reads, 4 ms writes, 1 % lost."""
    PASS = 0.040
    def __init__(self):
        self.dev, self.bs, self._poll, self._rfd = "fake", 4096, 0.004, None
        self._last_seq = self.seq = 5; self.txt = "PONG"; self.ext = b""; self.cmd = None
    def _tick(self):
        if self.cmd and pc() >= self.due:
            c, self.cmd = self.cmd.split(), None
            self.txt = {"PING": "PONG", "CAPA": "CPA 4 1440"}.get(c[0]) or (
                f"VAL {c[1]} 1" if c[0] == "GET" else f"MEA {c[1]} 10")
            self.ext = (bytes([int(self.due / .08) % 200]) * 1440 if c[0] == "CAPA" else b"Vpp=1.0V \0")
            self.seq += 1
    def _write_cmd(self, text):
        time.sleep(.004); self._tick()
        if random.random() > .01 and not self.cmd:
            self.cmd, self.due = text, (pc() // self.PASS + 1) * self.PASS
    def _read_rsp_raw(self):
        self._tick(); d = b"DS213RSP" + self.seq.to_bytes(4, "little") + self.txt.encode()
        seq, txt = self.seq, self.txt
        time.sleep(.005)
        return seq, txt, d.ljust(128, b"\0") + self.ext.ljust(4096 - 128, b"\0")


class Probe:
    """Timestamps every sector write and read that the scope object makes itself."""
    def __init__(self, s):
        self.s, self.ev, self.data = s, [], b""
        w, r = s._write_cmd, s._read_rsp_raw
        def write(text):
            if not ALLOWED.fullmatch(text): raise RuntimeError(f"blocked command {text!r}")
            a = pc(); w(text); self.ev.append(("w", a, pc(), None))
        def read():
            a = pc(); out = r(); self.ev.append(("r", a, pc(), out[0])); self.data = out[2]
            return out
        s._write_cmd, s._read_rsp_raw = write, read
    def run(self, name, fn):
        self.ev = []; a = pc(); err = None
        try: fn()
        except (TimeoutError, ValueError) as e: err = str(e)
        b = pc(); rec = {"cmd": name, "t": a, "ms": (b - a) * 1e3, "err": err}
        ws = [e for e in self.ev if e[0] == "w"]; rs = [e for e in self.ev if e[0] == "r"]
        rec["polls"], rec["resends"] = len(rs), len(ws) - 1
        rec["write_ms"] = (ws[0][2] - ws[0][1]) * 1e3
        rec["read_ms"] = [(e[2] - e[1]) * 1e3 for e in rs]
        if err is None:                       # reply appeared between two reads' starts and ends
            w = ws[0][2]
            rec["seen_ms"] = (rs[-1][2] - w) * 1e3                 # write done -> reply in hand
            rec["hold_hi"] = (rs[-1][2] - w) * 1e3
            rec["hold_lo"] = (rs[-2][1] - w) * 1e3 if len(rs) > 1 else 0.0
            rec["done"] = rs[-1][2]
        if name == "CAPA" and err is None:
            rec["hash"] = hashlib.md5(self.data[128:128 + 1440]).hexdigest()
        return rec


def pct(v, p):
    v = sorted(v); k = (len(v) - 1) * p; i = int(k)
    return v[i] + (v[min(i + 1, len(v) - 1)] - v[i]) * (k - i)
def stat(v):
    return {"n": len(v), **{k: round(pct(v, p), 2) for k, p in
            (("min",0),("p10",.1),("median",.5),("p90",.9),("p99",.99),("max",1))}, "mean": round(sum(v)/len(v), 2)} if v else {"n": 0}
def row(name, v):
    s = stat(v)
    print(f"{name:34s}" + " ".join(f"{k}={s[k]}" for k in s))
def hist(v, step=2):
    c = collections.Counter(int(x // step) * step for x in v)
    for k in range(min(c), min(max(c), 120) + step, step): print(f"   {k:4d} ms {'#' * c[k]}{c[k] or ''}")


def same_runs(recs):
    h = [r["hash"] for r in recs if r.get("hash")]
    same = sum(a == b for a, b in zip(h, h[1:])); best = cur = 1
    for a, b in zip(h, h[1:]): cur = cur + 1 if a == b else 1; best = max(best, cur)
    return {"replies": len(h), "same_as_previous": same, "longest_identical_run": best, "distinct": len(set(h))}


def others_running():
    ps = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return [l for l in ps.splitlines() if re.search(r"(^|[/ ])(gui|mcp_factory|ds213ctl|selftest)\.py", l)
            and "--synthetic" not in l and str(os.getpid()) not in l.split()[:1]]


def measure(s, out, n, secs):
    p, R = Probe(s), out["raw"]
    ops = {"PING": s.ping, "GET": lambda: s.get("TIM"), "CAPA": s.capture_all,
           "MEAS A": lambda: s.measure("A"), "MEAS B": lambda: s.measure("B")}
    def context():
        c = {}
        for it in ("TIM", "SYN", "RUN", "CPA", "RNA", "CPB", "RNB", "VM1", "VM2"):
            v = s.get(it); c[it] = ds213ctl.VALUES[it][v]
        return c
    out["context_before"] = context(); print("settings:", out["context_before"], flush=True)

    v = []
    for _ in range(n): a = pc(); s._read_rsp_raw(); v.append((pc() - a) * 1e3)
    R["idle_read_ms"] = v; row("idle sector read", v)
    v = []
    for _ in range(n): a = pc(); time.sleep(.004); v.append((pc() - a) * 1e3)
    R["sleep4_ms"] = v; row("time.sleep(4 ms) really takes", v)

    v, lost = [], 0                           # lone writes; each PING reply is drained first
    for _ in range(n):
        base = s._last_seq; a = pc(); s._write_cmd("PING"); v.append((pc() - a) * 1e3)
        end = pc() + .5
        while True:
            seq = s._read_rsp_raw()[0]
            if seq is not None and s._forward(base, seq): s._last_seq = seq; break
            if pc() > end: lost += 1; break
        time.sleep(random.uniform(0, .02))
    R["lone_write_ms"] = v; out["lone_writes_lost"] = lost; row("lone sector write", v); print("   writes never answered:", lost)

    def batch(key, cmd, count, poll, rnd):
        s._poll = poll; recs = []
        try:
            for _ in range(count):
                if rnd: time.sleep(random.uniform(0, .1))
                recs.append(p.run(cmd, ops[cmd]))
        finally: s._poll = .004; R[key] = recs
        ok = [r for r in recs if not r["err"]]
        row(key, [r["ms"] for r in ok])
        print(f"   polls median {pct([r['polls'] for r in recs], .5)}, resends {sum(r['resends'] for r in recs)}, errors {len(recs) - len(ok)}", flush=True)
        row("   write done -> reply read", [r["seen_ms"] for r in ok if not r["resends"]])
        return ok
    for c in ops: batch(f"{c} poll4 back-to-back", c, n, .004, False)
    for c in ops: batch(f"{c} poll4 random-phase", c, n // 2, .004, True)
    for c in ("PING", "CAPA"):
        ok = batch(f"{c} poll0 back-to-back", c, n, 0, False)
        gaps = [(b["done"] - a["done"]) * 1e3 for a, b in zip(ok, ok[1:]) if not b["resends"]]
        print("   spacing of successive replies:"); hist(gaps)
    for c in ("PING", "CAPA"):
        ok = batch(f"{c} poll0 random-phase", c, n * 3 // 2, 0, True)
        print("   firmware hold, midpoint of bracket:")
        hist([(r["hold_lo"] + r["hold_hi"]) / 2 for r in ok if not r["resends"]])
    print("CAPA back-to-back trace bytes (hint only):", same_runs(R["CAPA poll4 back-to-back"]), same_runs(R["CAPA poll0 back-to-back"]))

    for key, page in (("rounds page-like", True), ("rounds no-wait", False)):
        rounds, recs, meas_at, i, t00 = [], [], -1, 0, pc()
        while pc() - t00 < secs:
            t0 = pc(); m = False
            recs.append(p.run("CAPA", ops["CAPA"]))
            if t0 - meas_at > .5:
                meas_at = t0; m = True
                recs += [p.run("MEAS A", ops["MEAS A"]), p.run("MEAS B", ops["MEAS B"])]
            it = ITEMS[i % len(ITEMS)]; i += 1
            recs.append(p.run("GET", lambda: s.get(it)))
            work = (pc() - t0) * 1e3
            if page: time.sleep(max(.010, 0))          # gui_page.html:738 with P.rate 0
            rounds.append({"t0": t0, "work_ms": work, "ms": (pc() - t0) * 1e3, "meas": m})
        el = pc() - t00; R[key] = {"rounds": rounds, "exchanges": recs}
        out[key] = {"fps": round(len(rounds) / el, 2), "seconds": round(el, 2), "resends": sum(r["resends"] for r in recs),
                    "errors": sum(bool(r["err"]) for r in recs), "same": same_runs(recs)}
        print(key, out[key])
        row("   round without MEAS", [r["ms"] for r in rounds if not r["meas"]]); row("   round with MEAS", [r["ms"] for r in rounds if r["meas"]])
        for c in ops:
            x = [r["ms"] for r in recs if r["cmd"] == c]
            if x: row("   " + c, x)
        sys.stdout.flush()
    out["context_after"] = context(); print("settings:", out["context_after"])


def main():
    a = argparse.ArgumentParser(); a.add_argument("--fake", action="store_true"); a.add_argument("-n", type=int, default=200)
    a.add_argument("--secs", type=float, default=20); a = a.parse_args()
    if not a.fake and others_running(): sys.exit("another host program may be using the scope:\n" + "\n".join(others_running()))
    out = {"started": time.strftime("%F %T %z"), "fake": a.fake, "python": sys.version, "raw": {}}
    path = os.path.join(HERE, f"round-timing-{'fake' if a.fake else 'live'}-{time.strftime('%H%M%S')}.json")
    s, code = None, 0
    try:
        s = FakeScope() if a.fake else ds213ctl.Scope(); out["dev"], out["sector_bytes"] = s.dev, s.bs
        measure(s, out, a.n, a.secs)
    except (Exception, KeyboardInterrupt, SystemExit) as e:
        traceback.print_exc(); out["error"] = repr(e); code = 1
    finally:
        if s:
            s.close()
            if not a.fake:
                r = ds213ctl._mac_diskutil("mountDisk", s.dev); out["remount"] = (r.stdout + r.stderr).strip(); print(out["remount"])
        with open(path, "w") as f: json.dump(out, f)
        print("raw samples:", path)
    sys.exit(code)
main()
