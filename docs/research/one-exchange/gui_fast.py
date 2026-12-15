#!/usr/bin/env python3
"""PROTOTYPE - throwaway. The normal browser GUI, fed by one FRM exchange per round.
   python3 docs/research/one-exchange/gui_fast.py      -> http://127.0.0.1:8214
The footer shows frames/s, NEW captures/s and the scope's own LCD speed.
--first / --pace tune the wait before the first look (ms) and the speed limit (frames/s)."""
import argparse, time
from http.server import ThreadingHTTPServer
from frame import frame
import gui


class FastBackend(gui.LiveBackend):
    first, pace = .008, 30
    meas, at, meas_at, nxt = None, 0.0, 0.0, 0.0
    def read_traces(self):
        time.sleep(max(0, min(self.nxt - time.monotonic(), .1)))
        def fn(s):
            now = time.monotonic(); self.nxt = max(self.nxt + 1 / self.pace, now) if self.pace else 0
            want = now - self.meas_at > .45; f = frame(s, want, self.first)
            self.menu.update(f["menu"]); self.at = time.monotonic()
            self.ypos = {"A": f["yn"][0], "B": f["yn"][1]}; self.trig_src = "B" if f["src"]["V_T"] == 1 else "A"
            if want: self.meas, self.meas_at = f["meas"], now
            self.conn.update(cap=f["cap"], lcd=f["lcd"]); return {n: f["tracks"][n] for n in self._track_names()}
        return self._io(fn, {n: [] for n in self._track_names()})
    def read_meas(self): return self.meas or {"A": None, "B": None}
    def read_menu(self, items=None):
        items = items or gui.CONTROL_ITEMS
        if time.monotonic() - self.at > 1 or any(i not in self.menu for i in items): return super().read_menu(items)
        return {i: self.menu[i] for i in items}


def page(orig=gui.page):
    h = orig()
    def once(a, b):
        nonlocal h; assert h.count(a) == 1, a; h = h.replace(a, b)
    once("sync(); await sleep(Math.max(10, wait - (performance.now() - t0)));",
         "sync(); { const w = wait - (performance.now() - t0); await (w > 4 ? sleep(w) : new Promise(r => { const c = new MessageChannel(); c.port1.onmessage = r; c.port2.postMessage(0); })); }")
    once("frames.push(t0);", "frames.push(t0); CAPS.push([t0, CONN.cap]); while (CAPS[0][0] < t0 - 3000) CAPS.shift();")
    once("let pausePoll = false,", "const CAPS = []; let pausePoll = false,")
    once(".toFixed(1)} frames/s` : '';", ".toFixed(1)} frames/s · ${((new Set(CAPS.map(c => c[1])).size - 1) / (CAPS.at(-1)[0] - CAPS[0][0]) * 1000).toFixed(1)} NEW captures/s · scope LCD ${CONN.lcd}/s` : '';")
    return h


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8214)
    ap.add_argument("--first", type=float, default=8); ap.add_argument("--pace", type=float, default=30); a = ap.parse_args()
    FastBackend.first, FastBackend.pace = a.first / 1e3, a.pace; gui.page = page
    print(f"PROTOTYPE GUI -> http://127.0.0.1:{a.port}   (Ctrl-C to stop)")
    try: ThreadingHTTPServer(("127.0.0.1", a.port), gui.make_handler(FastBackend())).serve_forever()
    except KeyboardInterrupt: print()
