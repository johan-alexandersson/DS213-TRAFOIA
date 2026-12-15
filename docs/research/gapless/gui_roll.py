#!/usr/bin/env python3
"""PROTOTYPE - throwaway. The fast serial GUI plus a Roll page: gapless recording with scroll back.
   python3 docs/research/gapless/gui_roll.py      -> http://127.0.0.1:8216   (Roll is in the header)
--pace limits the normal page's frames per second (0 = every capture)."""
import argparse, json, os, struct, sys, time
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
import recording
from recording import Recording, RESTART, WRAP
import gui_serial, gui_fast, gui
HERE = os.path.dirname(os.path.abspath(__file__))


class RollBackend(gui_serial.StreamBackend):
    rec, asked, wrap, reader = None, 0.0, True, 1
    def roll_start(self, rate, chans=3):
        self.roll_stop()
        def fn(s):
            self.rec = Recording(s, rate, chans, WRAP if self.wrap else RESTART, 2 if self.wrap else 3, reader=self.reader); self.asked = time.monotonic(); return True
        return bool(self._io(fn, False))
    def roll_stop(self):
        rec, self.rec = self.rec, None
        if rec is None: return
        def fn(s):
            if rec.s is s: rec.stop()
            s.stream(True, self.pace)
        self._io(fn, None)
    def _drop(self, e): self.rec = None; super()._drop(e)
    def set_item(self, item, val):                         # no frames while rolling: remember the change here
        out = super().set_item(item, val); self.at = time.monotonic(); return out
    def read_traces(self):
        if self.rec:                                       # another tab shows the normal page: the Roll page has the scope
            if time.monotonic() - self.asked > 3: self.roll_stop()
            else: time.sleep(.2)
        return super().read_traces()
    def roll_data(self, start):
        """Samples from number `start`: length of a JSON header, the header, then A, B and the digital bits."""
        self.asked = time.monotonic(); r = self.rec; out = {"on": r is not None, "conn": self.conn}; a = b = d = b""
        if r:
            with r.cv:
                if len(r.a) <= start: r.cv.wait(.15)
                end = min(len(r.a), start + 400_000); a, b, d = bytes(r.a[start:end]), bytes(r.b[start:end]), bytes(r.d[start:end])
                q = r.settings(); out.update(start=start, n=len(a), total=len(r.a), rate=r.rate, lost=r.lost, over=r.over, restarts=r.seg)
            if r.s.err: self._io(lambda s: s.ping(), None)
            if q: self.menu.update(q["menu"]); self.ypos = {"A": q["yn"][0], "B": q["yn"][1]}; out.update(menu=q["menu"], yn=q["yn"], lcd=q["lcd"])
        h = json.dumps(out).encode(); h += b" " * (-len(h) % 4); return struct.pack("<I", len(h)) + h + a + b + d


def handler(backend):
    class H(gui.make_handler(backend)):
        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/roll":
                css = gui.page().split("<style>", 1)[1].split("</style>", 1)[0]
                return self._send(200, open(os.path.join(HERE, "roll_page.html"), encoding="utf-8").read().replace("/*GUI CSS*/", css), "text/html; charset=utf-8")
            if u.path == "/api/roll/data": return self._send(200, backend.roll_data(int(parse_qs(u.query).get("from", ["0"])[0])), "application/octet-stream")
            return super().do_GET()
        def _dispatch(self, path, req):
            if path == "/api/roll/start": return {"ok": backend.roll_start(float(req.get("rate", 10000)), int(req.get("chans", 3)))}
            if path == "/api/roll/stop": backend.roll_stop(); return {"ok": True}
            return super()._dispatch(path, req)
    return H


def page(orig=gui_fast.page):
    h = orig(); a = "  $('#shot').append(icon('cam'));"; assert h.count(a) == 1
    return h.replace(a, "  $('#tabs').append(h('button', { onclick:() => { location.href = '/roll'; } }, icon('wave'), 'Roll'));\n" + a)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8216); ap.add_argument("--dev")
    ap.add_argument("--pace", type=float, default=0); ap.add_argument("--restart", action="store_true", help="restart the sampler when its buffer is empty, instead of reading round the buffer"); a = ap.parse_args()
    RollBackend.pace, RollBackend.wrap = a.pace, not a.restart
    gui.page = page; print(f"PROTOTYPE GUI with Roll -> http://127.0.0.1:{a.port}   Roll: http://127.0.0.1:{a.port}/roll   (Ctrl-C to stop)")
    b = RollBackend(a.dev); print(b.label, b.conn["msg"])
    try: ThreadingHTTPServer(("127.0.0.1", a.port), handler(b)).serve_forever()
    except KeyboardInterrupt: print()
    finally:
        if b.scope: b.scope.close()
