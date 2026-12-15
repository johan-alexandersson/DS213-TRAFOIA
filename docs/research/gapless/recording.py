"""PROTOTYPE - throwaway. Gapless recording on the PC: starts the scope's engine and collects its blocks."""
import os, struct, sys, threading; sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../serial-port"))
from serialscope import SerialScope, find_ports, ds213ctl, NAMES, CAP_OFF, decode
CLOCK = 72e6                                                # the scope's cycle counter
RESTART, WRAP = 1, 2


def divider(rate):
    """(psc, arr) register values for about `rate` samples/s from the FPGA's 100 MHz."""
    t = max(1, round(1e8 / rate)); p = -(-t // 2048)         # arr has 11 bits: larger values lose their top bits
    return p - 1, round(t / p) - 1


class Recording:
    """A, B and D (bit 0 = C, bit 1 = D) grow together, one byte per sample; 255 = lost."""
    def __init__(self, scope, rate=10000, chans=3, method=RESTART, opts=3, psmp=0, budget=4000, reader=0):
        self.a, self.b, self.d, self.blocks = bytearray(), bytearray(), bytearray(), []
        self.s, self.chans, self.cv = scope, chans, threading.Condition(); self.next = self.over = self.seg = 0
        self.clr = None; self.segn = self.lost = 0; self.slips = []; self.set = None
        psc, arr = divider(rate); self.ticks = (psc + 1) * (arr + 1); self.rate = 1e8 / self.ticks
        scope.on_block = self._block
        scope._exchange(f"GAP {psc} {arr} {chans} {method} {opts} {psmp} {budget} {reader}", "OK", args=["GAP"])

    def _block(self, num, n, body):
        seg, clr, ticks, over, method, chans = struct.unpack_from("<IIIHBB", body); x = body[112:]
        if ticks != self.ticks or chans != self.chans: return                 # left over from an earlier recording
        with self.cv:
            gap = num - self.next                                             # blocks that never arrived
            if self.clr is None: self.clr = clr
            if seg != self.seg:                                               # restarted: compare the clock with the sample count
                t = ((clr - self.clr) & 0xFFFFFFFF) / CLOCK * self.rate - self.segn - gap
                self.slips.append((len(self.a) + gap, t)); self.seg, self.clr, self.segn = seg, clr, 0
                gap += max(0, int(t + .2))                        # under one sample: only a slightly long step
            elif over != self.over: gap += 4096                               # wrap: lapped, amount unknown
            self.over = over; self.segn += n
            if gap > 0:
                fill = b"\xff" * min(gap, 10_000_000); self.lost += gap; self.a += fill; self.b += fill; self.d += b"\0" * len(fill)
            if chans == 3: self.a += x[0::3]; self.b += x[1::3]; self.d += x[2::3]
            else:
                v, o = (self.a, self.b) if chans == 1 else (self.b, self.a)
                v += x[0::2]; o += b"\xff" * n; self.d += x[1::2] if chans == 1 else bytes(2 * k for k in x[1::2])
            self.next = num + n; self.blocks.append((num, n, seg, clr)); self.set = body[16:112]; self.cv.notify_all()

    def settings(self):
        if not self.set: return None
        f = decode("FRM 0 0", bytes(CAP_OFF + 1440) + self.set + bytes(400)); return {k: f[k] for k in ("menu", "src", "yn", "vt", "lcd")}

    def stop(self):
        self.s.on_block = None; self.s._exchange("GAP", "OK", args=["GAP"])
