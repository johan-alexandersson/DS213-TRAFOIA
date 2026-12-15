"""PROTOTYPE - throwaway. The scope over its USB serial port: commands, plus a live stream. No password."""
import fcntl, glob, os, select, struct, sys, termios, threading, time, tty; sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../one-exchange"))
from frame import decode, ds213ctl, NAMES
from ds213ctl import CAP_OFF
MAGIC = b"\xa5DS"
PORTS = ["/dev/cu.usbmodemDS213*", "/dev/serial/by-id/*DS213*"]      # macOS, Linux


def find_ports(): return sorted(p for g in PORTS for p in glob.glob(g))


class SerialScope(ds213ctl.Scope):
    def __init__(self, port=None):
        self._rfd = None; self.fd = None
        ports = [port] if port else find_ports()
        if not ports: raise SystemExit("no DS213 serial port found (is the serial prototype flashed?)")
        self.dev, self.bs, self._poll, self._last_seq = ports[0], 4096, 0, 0
        self.cv = threading.Condition(); self.cmd = threading.Lock()
        self.with_meas = self.on_block = None; self.replies, self.last, self.n, self.stale, self.err = [], None, 0, 0, None
        self.skipped = self.bytes = self.missed = 0                  # damaged bytes, traffic, frames lost on the way
        fd = os.open(self.dev, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, termios.TIOCEXCL); tty.setraw(fd); termios.tcflush(fd, termios.TCIOFLUSH)
        except BaseException: os.close(fd); raise
        self.fd = fd; self.thread = threading.Thread(target=self._reader, args=(fd,), daemon=True); self.thread.start()
        try:
            os.write(fd, b"\n"); self.ping()
        except BaseException: self.close(); raise

    def _reader(self, fd):
        buf = bytearray()
        try:
            while self.fd == fd:
                if not select.select([fd], [], [], .2)[0]: continue
                got = os.read(fd, 65536)
                if not got: raise OSError("the serial port closed")
                self.bytes += len(got); buf += got
                while True:
                    i = buf.find(MAGIC)
                    if i < 0: cut = max(0, len(buf) - 2); self.skipped += cut; del buf[:cut]; break
                    if i: self.skipped += i; del buf[:i]
                    if len(buf) < 16: break
                    kind = buf[3]; size, num, extra = struct.unpack_from("<III", buf, 4)
                    if kind not in b"RFG" or size > 4000: self.skipped += 1; del buf[:1]; continue
                    if len(buf) < 16 + size: break
                    body = bytes(buf[16:16 + size]); del buf[:16 + size]
                    with self.cv:
                        if kind == 0x52: self.replies.append((num, body)); self.stale = self.n
                        elif kind == 0x47:
                            if self.on_block: self.on_block(num, extra, body)
                        else:
                            if self.last and (extra >> 8) > 1: self.missed += (extra >> 8) - 1 - (self.last[2] >> 8)
                            if extra & 1: self.with_meas = (num, body)
                            self.n += 1; self.last = (self.n, num, extra, body, time.perf_counter())
                        self.cv.notify_all()
        except (OSError, ValueError) as e:
            with self.cv: self.err = self.err or e; self.cv.notify_all()

    # commands: one line out, one reply back; never sent twice
    def _write_cmd(self, text):
        if self.err: raise OSError(str(self.err))
        os.write(self.fd, text.encode() + b"\n")

    def _ask(self, text, ok, timeout):
        with self.cmd:
            with self.cv: self.replies.clear()
            self._write_cmd(text); end = time.monotonic() + timeout
            with self.cv:
                while True:
                    while self.replies:
                        seq, body = self.replies.pop(0); self._last_seq = seq
                        txt = body[:112].split(b"\0", 1)[0].decode("ascii", "replace")
                        if txt.startswith("ERR") or ok(txt): return txt, (bytes(CAP_OFF) + body[112:]).ljust(4096, b"\0")
                    if self.err: raise OSError(str(self.err))
                    left = end - time.monotonic()
                    if left <= 0: raise TimeoutError(f"no reply to {text!r}")
                    self.cv.wait(left)

    def _exchange(self, text, verb, args=None, timeout=1.5, parse=None):
        txt, data = self._ask(text, lambda t: self._matches(t, verb, args), timeout)
        if txt.startswith("ERR"): raise ValueError(f"{text!r} rejected by device: {txt!r}")
        return parse(txt, data) if parse else txt

    def command(self, text, timeout=1.5): return self._ask(text, lambda t: True, timeout)[0]

    # the stream
    def stream(self, on=True, pace=0):
        """pace = most frames per second, 0 = every capture."""
        ms = round(1000 / pace) if pace else 0
        self._exchange(f"STRM {int(on)} {ms}", "OK", args=["STRM"])

    def next_frame(self, after=0, timeout=.3):
        """The newest frame that came in after number `after`, or None."""
        end = time.monotonic() + timeout
        with self.cv:
            while not self.last or self.last[0] <= after:
                if self.err: raise OSError(str(self.err))
                left = end - time.monotonic()
                if left <= 0: return None
                self.cv.wait(left)
            n, num, extra, body, at = self.last
        f = decode(f"FRM {extra & 1} {num}", bytes(CAP_OFF) + body); f.update(n=n, at=at, stale=n <= self.stale); return f

    def meas(self):
        """The latest measurements; they come with about two frames a second."""
        m = self.with_meas; return decode(f"FRM 1 {m[0]}", bytes(CAP_OFF) + m[1])["meas"] if m else None

    def close(self):
        fd, self.fd = getattr(self, "fd", None), None
        if fd is None: return
        if not self.err:
            try: os.write(fd, b"STRM 0 0\n")
            except OSError: pass
        if threading.current_thread() is not self.thread: self.thread.join(1)
        os.close(fd)
        with self.cv: self.err = self.err or "closed"; self.cv.notify_all()
