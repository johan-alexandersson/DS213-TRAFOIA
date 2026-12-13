"""ds213record - gapless recording over the serial port (firmware: Program/APP/Record.c).

Up to about 30,000 samples/s on all channels, or 50,000 on one pair, the scope's own
screen keeps its speed. Above roughly 80,000 (pair: 120,000) samples get lost.
"""
import struct
import threading

from ds213ctl import CAP_OFF, FRM_LEN, VALUES, parse_frame

CLOCK = 100e6                  # the FPGA's sample clock
MAX_DIVIDER = 2048             # its second divider has 11 bits; larger values are cut off silently
DEPTH = 4096                   # samples lost when the scope falls a whole buffer behind
LOST = 255                     # level of a sample that never arrived
CHANNELS = {"AC": 1, "BD": 2, "ALL": 3}
PREFIX = struct.Struct("<IHBx96s")         # sample period, overflows, channels, settings


def divider(rate):
    """Register values (psc, arr) for about `rate` samples/s."""
    ticks = max(1, round(CLOCK / rate))
    psc = -(-ticks // MAX_DIVIDER)
    if psc > 65536:
        raise ValueError("too slow a sample rate")
    return psc - 1, round(ticks / psc) - 1


def volts_per_step(menu, ch):
    """Volts per level step (25 steps = 1 division) of channel 'A'/'B', x10 probe included."""
    label = VALUES["RN" + ch][menu["RN" + ch]]
    volts = float(label[:-2]) / 1000 if label.endswith("mV") else float(label[:-1])
    return volts / 25 * (10 if menu["CP" + ch] >= 3 else 1)


class Recording:
    """A running recording. a, b (levels 0..200 as in a trace) and digital (bit 0 = C,
    bit 1 = D) grow together, one byte per sample; a channel that is not recorded and a
    lost sample read LOST. Hold `cv` while reading them."""

    def __init__(self, scope, rate=10000, channels="ALL"):
        if not hasattr(scope, "on_block"):
            raise ValueError("recording needs the scope's USB serial port (newer firmware)")
        self.a, self.b, self.digital = bytearray(), bytearray(), bytearray()
        self.lost = 0
        self.changes = []                  # (first sample, settings), one entry per change
        self.lcd = None                    # redraws per second of the scope's own screen
        self.cv = threading.Condition()
        self._scope, self._next, self._over = scope, 0, 0
        psc, arr = divider(rate)
        self._chans = CHANNELS[channels.upper()]
        self._ticks = (psc + 1) * (arr + 1)
        self.rate = CLOCK / self._ticks
        scope.on_block = self._on_block
        try:
            scope._exchange(f"REC {psc} {arr} {self._chans}", "OK", args=["REC"])
        except BaseException:
            scope.on_block = None
            raise

    def _on_block(self, number, n, body):
        ticks, over, chans, settings = PREFIX.unpack_from(body)
        data = body[PREFIX.size:]
        if ticks != self._ticks or chans != self._chans:
            return                                         # left over from an earlier recording
        with self.cv:
            missing = number - self._next + ((over - self._over) & 0xFFFF) * DEPTH
            self._next, self._over = number + n, over
            if missing > 0:
                self.lost += missing
                for part, value in ((self.a, LOST), (self.b, LOST), (self.digital, 0)):
                    part += bytes([value]) * missing
            if settings[:86] != (self._raw if self.changes else None):
                self._raw = settings[:86]
                self.changes.append((len(self.a), self._settings(settings)))
            self.lcd = settings[86]
            if chans == 3:
                self.a += data[0::3]; self.b += data[1::3]; self.digital += data[2::3]
            else:
                mine, other = (self.a, self.b) if chans == 1 else (self.b, self.a)
                mine += data[0::2]
                other += bytes([LOST]) * n
                self.digital += data[1::2] if chans == 1 else bytes(2 * x for x in data[1::2])
            self.cv.notify_all()

    @staticmethod
    def _settings(raw):
        f = parse_frame("FRM 0 0", bytes(CAP_OFF + 1440) + raw + bytes(FRM_LEN - 1440 - len(raw)))
        return {k: f[k] for k in ("menu", "src", "yn", "vt")}

    @property
    def settings(self):
        """The scope's settings now, or None before the first block."""
        return self.changes[-1][1] if self.changes else None

    def wait(self, samples, timeout):
        """Wait until there are `samples` samples; returns how many there are."""
        with self.cv:
            self.cv.wait_for(lambda: len(self.a) >= samples, timeout)
            return len(self.a)

    def stop(self):
        self._scope.on_block = None
        self._scope._exchange("REC", "OK", args=["REC"])

    def csv_rows(self, first=0, last=None):
        """Header, then time, A and B in volts and C and D for samples first..last-1; empty
        cells where a sample is lost."""
        yield "Time(s),CHA(V),CHB(V),CHC,CHD"
        last = len(self.a) if last is None else min(last, len(self.a))
        ends = [i for i, _ in self.changes[1:]] + [last]
        for (start, s), end in zip(self.changes, ends):
            va, vb = volts_per_step(s["menu"], "A"), volts_per_step(s["menu"], "B")
            ya, yb = s["yn"][:2]
            for i in range(max(start, first), min(end, last)):
                a, b, d = self.a[i], self.b[i], self.digital[i]
                yield (f"{i / self.rate:.7f},{'' if a == LOST else f'{(a - ya) * va:.5g}'},"
                       f"{'' if b == LOST else f'{(b - yb) * vb:.5g}'},"
                       + (f"{d & 1},{d >> 1}" if a != LOST or b != LOST else ","))
