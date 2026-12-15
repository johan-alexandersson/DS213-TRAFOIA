#!/usr/bin/env python3
"""PROTOTYPE - throwaway. The normal browser GUI, fed by the live stream over the serial port. No password.
   python3 docs/research/serial-port/gui_serial.py      -> http://127.0.0.1:8215
--pace limits the frames per second the scope sends (0 = every capture)."""
import argparse, threading, time
from http.server import ThreadingHTTPServer
from serialscope import SerialScope, find_ports, ds213ctl
import gui, gui_fast
ds213ctl.find_scope_disk = find_ports; ds213ctl.Scope = SerialScope


class StreamBackend(gui_fast.FastBackend):
    pace = 30
    def __init__(self, dev=None): self.seen = {}; self.shown = None; super().__init__(dev)
    def _connect(self):
        if not super()._connect(): return False
        self.seen = {}; self.shown = None
        try: self.scope.stream(True, self.pace); return True
        except (OSError, TimeoutError, ValueError) as e: self._drop(e); return False
    def read_meas(self): return (self.scope and self.scope.meas()) or {"A": None, "B": None}
    def read_traces(self):                                 # waits for the next frame without blocking commands
        s, empty = self.scope, {n: [] for n in self._track_names()}
        if s is None: self._io(lambda s: None, None); return empty
        who = "rec" if threading.current_thread().name.startswith("Thread-") and "process_request" not in threading.current_thread().name else "page"
        try: f = s.next_frame(self.seen.get(who, 0))
        except OSError as e:
            with self.lock:
                if self.scope is s: self._drop(e)
            return empty
        if f is None:                                      # a long command is running: keep the last picture
            return {n: self.shown["tracks"][n] for n in self._track_names()} if self.shown else empty
        self.seen[who] = f["n"]; self.shown = f
        if not f["stale"]:                                 # sent after the last command's reply, so it has the change
            self.menu.update(f["menu"]); self.at = time.monotonic()
            self.ypos = {"A": f["yn"][0], "B": f["yn"][1]}; self.trig_src = "B" if f["src"]["V_T"] == 1 else "A"
        self.conn.update(cap=f["cap"], lcd=f["lcd"])
        return {n: f["tracks"][n] for n in self._track_names()}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8215); ap.add_argument("--dev")
    ap.add_argument("--pace", type=float, default=30); a = ap.parse_args()
    StreamBackend.pace = a.pace; gui.page = gui_fast.page
    print(f"PROTOTYPE GUI over the serial port -> http://127.0.0.1:{a.port}   (Ctrl-C to stop)")
    b = StreamBackend(a.dev); print(b.label, b.conn["msg"])
    try: ThreadingHTTPServer(("127.0.0.1", a.port), gui.make_handler(b)).serve_forever()
    except KeyboardInterrupt: print()
    finally:
        if b.scope: b.scope.close()
