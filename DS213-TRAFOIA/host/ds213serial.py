"""ds213serial - the scope over its USB serial port (firmware: Program/APP/Serial.c).

SerialScope has the same methods as ds213ctl.Scope, but opening it needs no password on
macOS and leaves the USB disk mounted. One program at a time can hold the port. Use
ds213ctl.open_scope(), which picks the port when the firmware has one.

The scope can also send every capture unasked: stream(), then next_frame(). For gapless
recordings see ds213record.py.
"""
import fcntl
import os
import select
import struct
import termios
import threading
import time
import tty

from ds213ctl import CAP_OFF, Scope, parse_frame

MAGIC = b"\xa5DS"              # every message: magic, type, u32 length, number, extra
HEADER = 16
TEXT_LEN = 112                 # result text at the start of a reply
MAX_BODY = 4000


class SerialScope(Scope):
    def __init__(self, port):
        self.dev, self.fd = port, None
        self._rfd = None                             # the disk's descriptor: not used here
        self._cv = threading.Condition()             # guards everything the reader fills in
        self._command_lock = threading.Lock()        # one command at a time
        self._replies, self._error = [], None
        self._frame, self._meas = None, None         # newest frame; newest one with readings
        self._frames = self._stale = 0               # frames received; those up to the last reply
        self.on_block = None                         # ds213record.Recording: takes 'G' messages
        self.damaged = 0                             # bytes skipped to find a message start
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, termios.TIOCEXCL)        # a second program gets "busy"
            tty.setraw(fd)
            termios.tcflush(fd, termios.TCIOFLUSH)
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        self._reader = threading.Thread(target=self._read_loop, args=(fd,), daemon=True)
        self._reader.start()
        try:
            os.write(fd, b"\n")                      # ends whatever an earlier program left
            self.ping()
        except TimeoutError:
            self.close()
            raise SystemExit(f"{port}: the scope does not answer. PC link may be OFF in its "
                             f"settings menu, or it is showing the decoder.") from None
        except BaseException:
            self.close()
            raise

    def where(self):
        return f"{self.dev} (serial port)"

    # -- reading ------------------------------------------------------------- #
    def _read_loop(self, fd):
        buf = bytearray()
        try:
            while self.fd == fd:
                if not select.select([fd], [], [], 0.2)[0]:
                    continue
                got = os.read(fd, 65536)
                if not got:
                    raise OSError("the serial port closed")
                buf += got
                while self._take_message(buf):
                    pass
        except (OSError, ValueError) as e:
            with self._cv:
                self._error = self._error or str(e)
                self._cv.notify_all()

    def _take_message(self, buf):
        """Handle the first message in buf and remove it. False = more bytes needed."""
        start = buf.find(MAGIC)
        skip = start if start >= 0 else max(0, len(buf) - len(MAGIC) + 1)
        if skip:
            self.damaged += skip
            del buf[:skip]
        if start < 0 or len(buf) < HEADER:
            return False
        kind = chr(buf[3])
        size, number, extra = struct.unpack_from("<III", buf, 4)
        if kind not in self._KINDS or size > MAX_BODY:       # not a real header
            self.damaged += 1
            del buf[:1]
            return True
        if len(buf) < HEADER + size:
            return False
        body = bytes(buf[HEADER:HEADER + size])
        del buf[:HEADER + size]
        with self._cv:
            self._KINDS[kind](self, number, extra, body)
            self._cv.notify_all()
        return True

    def _on_reply(self, number, extra, body):
        self._replies.append((number, body))
        self._stale = self._frames

    def _on_frame(self, number, extra, body):
        self._frames += 1
        self._frame = (self._frames, number, extra & 1, body)
        if extra & 1:
            self._meas = self._frame

    def _on_record_block(self, number, extra, body):
        if self.on_block:
            self.on_block(number, extra, body)

    _KINDS = {"R": _on_reply, "F": _on_frame, "G": _on_record_block}
                          # message type -> handler, called with _cv held

    # -- commands: one line out, one reply back -------------------------------- #
    def _write_cmd(self, text):
        if self._error:
            raise OSError(self._error)
        os.write(self.fd, text.encode() + b"\n")

    def _ask(self, text, accept, timeout):
        """Send `text`; the first reply that is an error or that accept(text) takes, as
        (text, data) with the payload where the disk channel has it."""
        with self._command_lock:
            with self._cv:
                self._replies.clear()
            self._write_cmd(text)
            deadline = time.monotonic() + timeout
            with self._cv:
                while True:
                    while self._replies:
                        self._last_seq, body = self._replies.pop(0)
                        txt = body[:TEXT_LEN].split(b"\0", 1)[0].decode("ascii", "replace")
                        if txt.startswith("ERR") or accept(txt):
                            return txt, bytes(CAP_OFF) + body[TEXT_LEN:]
                    if self._error:
                        raise OSError(self._error)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError(f"no reply to {text!r}")
                    self._cv.wait(left)

    def _exchange(self, text, verb, args=None, timeout=1.5, parse=None, first=0.0):
        txt, data = self._ask(text, lambda t: self._matches(t, verb, args), timeout)
        if txt.startswith("ERR"):
            raise ValueError(f"{text!r} rejected by device: {txt!r}")
        return parse(txt, data) if parse else txt

    def command(self, text, timeout=1.5):
        return self._ask(text, lambda t: True, timeout)[0]

    # -- the stream ---------------------------------------------------------- #
    def stream(self, on=True, rate=0):
        """Let the scope send captures by itself, at most `rate` a second (0 = every one).
        Raises ValueError on firmware without it."""
        gap = round(1000 / rate) if rate else 0
        self._exchange(f"STRM {int(on)} {gap}", "OK", args=["STRM", int(on)])

    @staticmethod
    def _parse(frame):
        n, number, meas, body = frame
        return {**parse_frame(f"FRM {meas} {number}", bytes(CAP_OFF) + body), "n": n}

    def next_frame(self, after=0, timeout=0.3):
        """The newest frame, as Scope.frame() returns it, once one numbered above `after`
        has come in; None on timeout. Extra keys: "n", the number to pass as `after` next
        time, and "stale", True if it was sent before the last command took effect.
        With nothing new to show, a frame still comes about ten times a second."""
        deadline = time.monotonic() + timeout
        with self._cv:
            while not self._frame or self._frame[0] <= after:
                if self._error:
                    raise OSError(self._error)
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cv.wait(left)
            frame, stale = self._frame, self._frame[0] <= self._stale
        return {**self._parse(frame), "stale": stale}

    def latest_meas(self):
        """Readings of both channels, sent along about twice a second; None before the first."""
        frame = self._meas
        return self._parse(frame)["meas"] if frame else None

    def close(self):
        fd, self.fd = getattr(self, "fd", None), None
        if fd is None:
            return
        if threading.current_thread() is not self._reader:
            self._reader.join(1)
        os.close(fd)
        with self._cv:
            self._error = self._error or "closed"
            self._cv.notify_all()
