#!/usr/bin/env python3
"""gui.py - zero-dependency live web GUI for the DS213 scope.

The PC-side oscilloscope view (DESIGN.md goal 3). Serves a browser page with a
live graticule + colored traces + the scope's own measurements, plus a full
control panel that drives every menu item, the generator, autoscale, run/hold and
the position/trigger side-knobs -- all over the existing USB control channel
(ds213ctl.open_scope: the serial port, or the USB disk on older firmware). Stdlib only (http.server): no Qt / Tk /
Flask / numpy, so it runs anywhere Python does.

  python3 gui.py                 # drive the real device (auto-find /dev/sdX)
  python3 gui.py --synthetic     # no hardware: a moving fake signal, for UI work
  python3 gui.py --port 9000 --dev /dev/sdb --host 0.0.0.0

Then open http://127.0.0.1:8213 . Over the serial port the scope sends every capture with
its settings by itself. Over the USB disk they come in one exchange (FRM), up to FRAME_RATE
times a second. Older firmware needs one command for each, so the page is slower there.
The page is gui_page.html. /roll (gui_roll.html) records without gaps and scrolls; it needs
the serial port.
Pairs with ds213ctl.py (CLI / API) and screenshot.py (static PNG of the same data).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import ds213ctl
import ds213record
from ds213ctl import ITEMS, VALUES, ITEM_META, MEAS_CH, NODATA, meas_value

# Control items surfaced in the GUI panel (curated subset of ITEMS -- the live
# scope knobs, not the cursor/cal internals like CAL/V_1/T_0/XNP/BTY).
CONTROL_ITEMS = ["CPA", "RNA", "CPB", "RNB", "TIM", "TRG", "SYN", "V_T",
                 "OUT", "FRQ", "T3S", "T4S", "TM1", "TM2", "VM1", "VM2", "RUN",
                 "T_0", "XNP"]
MEAS_ORDER = ["Frq", "Cyc", "Vpp", "Vmax", "Vmin", "Vavg", "Vrms", "Duty", "TwH", "TwL"]
FRAME_RATE = 30                  # over the disk, asking faster slows the scope's own screen
ANALOG_OUT = (0, 1, 2, 6)        # SINE TRIAN SAW NOISE: DAC path
ANALOG_FRQ_MAX = 10              # 20KHz; the firmware's DAC frequency table ends here

_TIM_UNIT = {"S": 1.0, "mS": 1e-3, "uS": 1e-6, "nS": 1e-9}


def tim_seconds(label):
    """'500mS' / '2uS' / '1S' -> seconds-per-division as a float."""
    m = re.match(r"([\d.]+)\s*([a-zA-Z]+)", label)
    return float(m.group(1)) * _TIM_UNIT[m.group(2)]


def pick_tim(frq, cycles=3, divs=12):
    """TIM index that shows ~`cycles` periods across the `divs`-division screen for
    a signal of `frq` Hz. Picks the timebase whose sec/div is closest to the ideal."""
    if not frq or frq <= 0:
        return None
    target = cycles / (frq * divs)
    secs = [tim_seconds(lbl) for lbl in VALUES["TIM"]]
    return min(range(len(secs)), key=lambda i: abs(secs[i] - target))


def _is_flat(samples):
    """A capture with no usable swing (off-screen, hidden, or no signal)."""
    valid = [v for v in samples if v != NODATA and 0 <= v <= 200]
    return (not valid) or (max(valid) - min(valid) < 5)


def track_integrity(tracks):
    """Per-track sanity of a capture, so the user can SEE the data is real and not
    a clipped/empty/garbled frame: valid sample count (!= no-data), value range
    (must be 0..200 px), and whether the trace is flat (off-screen or no signal).
    A track is 'ok' when it has a healthy number of in-range samples."""
    out, all_ok = {}, True
    for name, s in tracks.items():
        n = len(s)
        valid = [v for v in s if v != NODATA]
        inrange = [v for v in valid if 0 <= v <= 200]
        lo, hi = (min(inrange), max(inrange)) if inrange else (0, 0)
        ok = n > 0 and len(inrange) == len(valid) and len(valid) >= n // 3
        out[name] = {"n": n, "valid": len(valid), "bad": len(valid) - len(inrange),
                     "lo": lo, "hi": hi, "flat": hi == lo, "ok": ok}
        all_ok = all_ok and ok
    return {"tracks": out, "ok": all_ok}


def volts_per_px(menu, ch):
    """Volts per trace pixel (25 px = 1 div) of channel 'A'/'B', x10 probe included."""
    rn, cp = menu.get("RN" + ch), menu.get("CP" + ch)
    if rn is None:
        return None
    return range_volts(VALUES["RN" + ch][rn]) / PX_PER_DIV_Y * (10 if (cp or 0) >= 3 else 1)


def estimate_yn(samples, meas, vpp_px):
    """The vertical position Yn[ch], which the firmware never reports. It computes
    Vmax/Vmin as (pixel - Yn) * scale, so a trace and its readings give Yn back.
    None when the trace touches an edge or a reading is missing."""
    v = [s for s in samples if s != NODATA]
    hi, lo = meas_value((meas or {}).get("Vmax")), meas_value((meas or {}).get("Vmin"))
    if not v or hi is None or lo is None or not vpp_px or min(v) <= 2 or max(v) >= 198:
        return None
    yn = round((min(v) + max(v)) / 2 - (hi + lo) / 2 / vpp_px)
    return yn if 5 <= yn <= 195 else None


def safe_generator(menu, item, val):
    """(item, value) writes for a menu change, keeping FRQ inside the DAC table when
    an analog waveform is on (the front panel does the same; SET does not)."""
    if item == "FRQ" and menu.get("OUT") in ANALOG_OUT:
        return [("FRQ", min(val, ANALOG_FRQ_MAX))]
    if item == "OUT" and val in ANALOG_OUT and (menu.get("FRQ") or 0) > ANALOG_FRQ_MAX:
        return [("FRQ", ANALOG_FRQ_MAX), ("OUT", val)]
    return [(item, val)]


def lcd_png(rows):
    """PNG bytes of raw LCD rows (ds213ctl device_screen) without Pillow: BGR565,
    read bottom row first -- the same two quirks screenshot.device_image undoes."""
    raw = bytearray()
    for row in reversed(rows):
        raw.append(0)                                # PNG filter: none
        for v in row:
            r, g, b = (v & 0x1F) << 3, ((v >> 5) & 0x3F) << 2, ((v >> 11) & 0x1F) << 3
            raw += bytes((r | r >> 5, g | g >> 6, b | b >> 5))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


# --------------------------------------------------------------------------- #
# Backends: a live one wrapping Scope, and a hardware-free synthetic one. Both
# expose the same surface; the HTTP layer never touches the device directly.
# --------------------------------------------------------------------------- #
class Roll:
    """The Roll view's recording: at most one runs, and the last one is kept. A backend
    supplies _record(rate), which starts one, and _record_end(rec)."""

    LONGEST = 100_000_000                    # samples; 3 bytes each here, and again in the page
    CHUNK = 400_000                          # most samples in one answer to the page
    PAGE_GONE = 120.0                        # seconds; browsers wake hidden pages once a minute
    QUIET = 4.0                              # seconds without a sample: the scope stopped
    rec, rolling, roll_id, roll_msg, _asked = None, False, 0, "", 0.0

    def roll_start(self, rate):
        rate = float(rate)
        if not 100 <= rate <= 200_000:
            raise ValueError("A recording takes 100 to 200,000 samples per second")
        self.roll_stop()
        rec = self._record(rate)
        if rec is None:
            raise ValueError("The scope is not connected")
        self.rec, self.rolling, self.roll_msg = rec, True, ""
        self.roll_id += 1
        self._asked = time.monotonic()
        threading.Thread(target=self._watch_roll, args=(rec, self.roll_id), daemon=True).start()
        return {"ok": True, "id": self.roll_id, "rate": rec.rate}

    def roll_stop(self, msg="", number=None):
        """Stop recording `number`, or whichever runs."""
        rec = self.rec
        if self.rolling and number in (None, self.roll_id):
            self.rolling, self.roll_msg = False, msg
            self._record_end(rec)
        return {"ok": True}

    def _watch_roll(self, rec, number):
        """Ends a recording that nobody looks at, that the scope ended or that is full."""
        had, since = 0, time.monotonic()
        while self.rolling and self.rec is rec:
            time.sleep(0.25)
            n, now = len(rec.a), time.monotonic()
            if n != had:
                had, since = n, now
            if now - self._asked > self.PAGE_GONE:
                self.roll_stop("Stopped: the page was closed", number)
            elif n >= self.LONGEST:
                self.roll_stop("Stopped: the recording is full", number)
            elif now - since > self.QUIET:
                self.roll_stop("Stopped by the scope", number)

    def roll_data(self, number, start):
        """Samples from `start` on of recording `number` (from 0 if that is not the newest):
        length of a JSON header, the header, then A, B and the digital bits."""
        self._asked = time.monotonic()
        rec, out, parts = self.rec, {"on": self.rolling, "msg": self.roll_msg, "conn": self.conn}, []
        if rec:
            start = max(0, start) if number == self.roll_id else 0
            if self.rolling:
                rec.wait(start + 1, 0.15)
            with rec.cv:
                end = min(len(rec.a), start + self.CHUNK)
                parts = [bytes(part[start:end]) for part in (rec.a, rec.b, rec.digital)]
                settings = rec.settings
            out.update(id=self.roll_id, start=start, n=len(parts[0]), total=len(rec.a),
                       rate=rec.rate, lost=rec.lost, lcd=rec.lcd)
            if settings:
                out.update(menu=settings["menu"], yn=settings["yn"])
                if self.rolling:
                    self._take_settings(settings)
        head = json.dumps(out).encode()
        return struct.pack("<I", len(head)) + head + b"".join(parts)

    def _take_settings(self, settings):
        pass


class LiveBackend(Roll):
    """Serialised access to a real DS213 over the control channel, resilient to the
    device disappearing: the DS213 re-enumerates on a power blip (/dev/sdb<->sdc,
    transient size 0), so every device call runs under _io(), which transparently
    reconnects and degrades to a clean 'disconnected' state instead of crashing."""

    def __init__(self, dev=None):
        self._dev_arg = dev
        self.scope = None
        self.lock = threading.Lock()
        self.menu = {}                       # last-read menu values, for track gating
        self.ypos = {"A": 100, "B": 100}     # Yn: last sent, else estimated (read_meas)
        self.trig_src = "A"                  # last-sent trigger source (write-only too)
        self._tracks = {}                    # last frame and its time, for the Yn estimate
        self._tracks_at = self._moved_at = 0.0
        self._yn_seen = {"A": None, "B": None}
        self._capa = None                    # None=unknown, True/False=CAPA support
        self._frm = None                     # None=unknown, True/False=FRM support
        self._meas, self._meas_at = None, 0.0    # readings that came with a frame
        self._frame_at = self._frame_due = 0.0
        self._streaming, self._seen = False, {}  # the scope sends frames; last one per reader
        self._shown = None
        self._reboot_until = 0.0             # don't touch the block device until this time
        self.conn = {"state": "connecting", "dev": None, "msg": ""}
        self._connect()                      # best-effort; never fatal at startup

    @property
    def label(self):
        return f"device {self.scope.dev}" if self.scope else "device (waiting…)"

    # -- connection lifecycle ------------------------------------------------ #
    def _connect(self):
        """(Re)find and open the scope disk. Returns True on success; never raises
        (Scope() SystemExits on a missing/renamed/size-0 disk -- caught here so the
        server stays up and the UI shows 'disconnected' while it waits).

        After a reboot the device re-enumerates and can briefly present BOTH a stale
        node (size 0 / old /dev/sdb) and the fresh one (e.g. /dev/sdc). find_scope_disk
        then returns a LIST, which Scope() rejects ('multiple candidates'). So when no
        explicit --dev was given, resolve the candidates ourselves and open the first
        that constructs cleanly (the stale node fails Scope()'s size/vendor checks and
        is skipped) -- this is what lets the GUI rediscover the scope after a reboot."""
        if self._dev_arg is not None:
            cands = [self._dev_arg]
        else:
            found = ds213ctl.find_serial_ports() or ds213ctl.find_scope_disk()
            cands = found if isinstance(found, list) else ([found] if found else [])
        last = "no scope disk found"
        for d in cands:
            try:
                sc = ds213ctl.open_scope(d)
            except (SystemExit, OSError, ValueError) as e:
                last = str(e); continue
            self.scope = sc
            self._frm = None
            self._frame_at = 0.0
            self._seen, self._shown = {}, None
            self._streaming = False
            try:
                if hasattr(sc, "stream"):
                    sc.stream()
                    self._streaming = True
            except (TimeoutError, ValueError):
                pass                         # serial port, but no stream: ask for frames
            except OSError as e:             # unplugged again
                sc.close(); self.scope = None; last = str(e)
                continue
            self._capa = None                # re-probe CAPA on the fresh device
            self.conn = {"state": "live", "dev": sc.dev, "msg": ""}
            return True
        self.scope = None
        self.conn = {"state": "disconnected", "dev": None, "msg": last}
        return False

    def _drop(self, e):
        """Tear down after an I/O error (unplug); the next call re-finds the disk."""
        try:
            if self.scope:
                self.scope.close()
        except OSError:
            pass
        self.scope = None
        self.rolling = False
        self.conn = {"state": "disconnected", "dev": None, "msg": str(e)}

    def _record(self, rate):
        def fn(s):
            try:
                rec = ds213record.Recording(s, rate)
            except ValueError as e:          # _io would swallow it
                return e
            self.conn = {**self.conn, "state": "recording"}
            return rec
        rec = self._io(fn, None)
        if isinstance(rec, ValueError):
            raise ValueError("This scope's firmware cannot record. Flash the current one."
                             if "rejected" in str(rec) else f"The Roll view cannot start: {rec}")
        return rec

    def _record_end(self, rec):
        def fn(s):
            if rec._scope is not s:          # reconnected since: nothing to end
                return
            self.conn = {**self.conn, "state": "live"}
            rec.stop()
            s.stream()
        self._io(fn, None)

    def _io(self, fn, default):
        """Run fn(scope) under the lock, reconnecting first if needed. An OSError
        (device gone) drops the link and returns `default`; per-command TimeoutError/
        ValueError are left for fn to swallow item-by-item.

        During the post-reboot grace window we do NOT touch the block device at all:
        right after RST the old /dev/sdX node lingers in a half-dead state and an
        O_DIRECT read on it BLOCKS for the kernel USB I/O timeout (tens of seconds)
        while holding this lock -- which stalls every GUI request and is why the GUI
        appeared unable to rediscover the scope. Waiting the window out lets the device
        finish re-enumerating, then the first reconnect opens the fresh node cleanly."""
        with self.lock:
            if time.monotonic() < self._reboot_until:
                self.conn = {"state": "rebooting", "dev": None,
                             "msg": "device rebooting…"}
                return default
            if self.scope is None and not self._connect():
                return default
            try:
                return fn(self.scope)
            except OSError as e:
                self._drop(e)
                return default
            except (TimeoutError, ValueError):
                return default

    def read_menu(self, items=None):
        items = items or CONTROL_ITEMS
        if self._fresh() and all(it in self.menu for it in items):
            return {it: self.menu[it] for it in items}

        def fn(s):
            out = {}
            for it in items:
                try:
                    out[it] = s.get(it)
                except (TimeoutError, ValueError):
                    out[it] = None
            self.menu.update({k: v for k, v in out.items() if v is not None})
            return out
        return self._io(fn, {it: None for it in items})

    def _track_names(self):
        names = ["CHA", "CHB"]
        if self.menu.get("T3S", 0):
            names.append("TRK3")
        if self.menu.get("T4S", 0):
            names.append("TRK4")
        return names

    def _fresh(self):
        """True while frames are coming in: menu, positions and readings are current."""
        return time.monotonic() - self._frame_at < 1.0

    def _take_frame(self, f):
        """Keep the settings and readings of a frame; returns the tracks to show."""
        if not f.get("stale"):
            self._take_settings(f)
        self.conn.update(cap=f["cap"], lcd=f["lcd"])
        return {nm: f["tracks"][nm] for nm in self._track_names()}

    def _take_settings(self, f):
        self._frame_at = time.monotonic()
        self.menu.update(f["menu"])
        self.ypos = {"A": f["yn"][0], "B": f["yn"][1]}
        self.trig_src = "B" if f["src"]["V_T"] == 1 else "A"
        if f.get("meas"):
            self._meas, self._meas_at = f["meas"], self._frame_at

    def _read_stream(self, sc, reader):
        """The next frame the scope sends. Does not take the lock, so commands get in."""
        try:
            f = sc.next_frame(after=self._seen.get(reader, 0))
        except OSError as e:
            with self.lock:
                if self.scope is sc:
                    self._drop(e)
            return {nm: [] for nm in self._track_names()}
        if f:
            self._seen[reader] = f["n"]
            self._shown = f["tracks"]
            self._meas = sc.latest_meas()
            return self._take_frame(f)
        shown = self._shown or {}                # busy with a long command: keep the picture
        return {nm: shown.get(nm, []) for nm in self._track_names()}

    def read_traces(self, reader="page"):
        """One trace frame. Each `reader` gets every streamed frame for itself."""
        sc = self.scope
        if self.rolling:                         # the Roll view has the sampler: keep the picture
            time.sleep(0.2)
            return {nm: (self._shown or {}).get(nm, []) for nm in self._track_names()}
        if sc and self._streaming:
            return self._read_stream(sc, reader)
        names = self._track_names()
        if self._frm:                            # outside the lock, so commands get in
            time.sleep(max(0.0, min(self._frame_due - time.monotonic(), 0.1)))

        def keep(tracks):
            self._tracks, self._tracks_at = tracks, time.monotonic()
            return tracks

        def fn(s):
            if self._frm is not False:
                now = time.monotonic()
                self._frame_due = max(self._frame_due + 1 / FRAME_RATE, now)
                try:
                    f = s.frame(meas=now - self._meas_at > 0.45)
                    self._frm = True
                    return self._take_frame(f)
                except ValueError:
                    self._frm = False            # older firmware: one command for each
            if self._capa is not False:          # try the 1-round-trip batch first
                try:
                    allt = s.capture_all()
                    self._capa = True
                    return keep({nm: allt[nm] for nm in names if nm in allt})
                except (TimeoutError, ValueError):
                    self._capa = False           # firmware lacks CAPA -> per-track
            out = {}
            for nm in names:
                try:
                    out[nm] = s.capture(nm)
                except (TimeoutError, ValueError):
                    out[nm] = []
            return keep(out)
        return self._io(fn, {nm: [] for nm in names})

    def read_meas(self):
        if self._fresh() and self._meas:
            return self._meas

        def fn(s):
            out = {}
            for ch in ("A", "B"):
                try:
                    out[ch] = s.measure(ch)
                except (TimeoutError, ValueError):
                    out[ch] = None
            self._follow_yn(out)
            return out
        return self._io(fn, {"A": None, "B": None})

    def _follow_yn(self, meas):
        """Follow positions changed on the scope itself: take an estimate that is 3+ px
        away from the known value and repeats, unless something was just changed here."""
        now = time.monotonic()
        if now - self._tracks_at > 1.0 or now - self._moved_at < 2.0:
            return
        for ch in ("A", "B"):
            est = estimate_yn(self._tracks.get("CH" + ch, []), meas[ch],
                              volts_per_px(self.menu, ch))
            last, self._yn_seen[ch] = self._yn_seen[ch], est
            if est is None or last is None or abs(est - last) > 2:
                continue
            if abs(est - self.ypos[ch]) >= 3:
                self.ypos[ch] = est

    def set_item(self, item, val):
        def fn(s):
            if item in ("OUT", "FRQ"):             # the limit depends on both, read live
                for it in ("OUT", "FRQ"):
                    self.menu[it] = s.get(it)
            for it, v in safe_generator(self.menu, item, val):
                s.set(it, v)
                try:
                    self.menu[it] = s.get(it)      # read back the clamped value
                except (TimeoutError, ValueError):
                    self.menu[it] = v
            self._moved_at = time.monotonic()
            return self.menu[item]
        return self._io(fn, val)

    def snapshot(self):
        return self._io(lambda s: s.snapshot(), None)

    def device_screen(self):
        """TRUE LCD screenshot rows, or None if the SROW firmware isn't present."""
        return self._io(lambda s: s.device_screen(), None)

    def autoscale(self, ch, coupling):
        """Autoscale a channel AND centre its trace, returning both the chosen range
        and the Yn it was parked at so the GUI's Y-pos slider can follow (Yn is
        write-only on the device, so the host must report what it picked)."""
        ch0 = ch in ("A", "a", 0, "0")
        rnit, trk = ("RNA", "CHA") if ch0 else ("RNB", "CHB")
        key = "A" if ch0 else "B"

        def fn(s):
            rng = s.autoscale(ch, coupling=coupling)
            yn = self._center_vertically(ch, rnit, trk)
            self.ypos[key] = yn
            rng = VALUES[rnit][s.get(rnit)]        # range may have widened on centre
            return {"range": rng, "yn": yn}
        return self._io(fn, {"range": None, "yn": self.ypos[key]})

    def position(self, ch, val):
        key = "A" if ch in ("A", "a", 0, "0") else "B"
        val = max(5, min(195, int(val)))
        self.ypos[key] = val
        self._moved_at = time.monotonic()
        return self._io(lambda s: (s.position(ch, val), val)[1], val)

    def trigger(self, ch, val):
        """Arm channel `ch` at trace pixel `val`. Vt[] uses the same 0..200 units as the
        trace and Yn (firmware Menu.c VTH: (Vt - Yn) * scale). V_T, a plain menu
        number, keeps the level readable, as the firmware's own AUTO does."""
        val = max(5, min(195, int(val)))
        self.trig_src = "A" if ch in ("A", "a", 0, "0") else "B"
        self.menu["V_T"] = val

        def fn(s):
            s.trigger_level(self.trig_src, val)
            s.set("V_T", val)
            return val
        return self._io(fn, val)

    def _center_vertically(self, ch, rnit, trk):
        """Centre a channel's swing on screen so neither peak is cut off. Parks the
        baseline mid-screen, finds the captured swing's pixel midpoint, then moves
        Yn so that midpoint sits at screen centre (Yn<->pixel is ~unit-slope per
        selftest: Yn70->mid105, Yn130->mid166, so Yn = 200 - mid). If a peak still
        hugs an edge, widens one V/div and retries so the full swing stays visible.
        Returns the Yn it ended on (the value the host now believes the trace sits at)."""
        s = self.scope
        yn = 100
        for _ in range(3):
            s.position(ch, 100); yn = 100; time.sleep(0.4)
            s.capture(trk); time.sleep(0.2)              # flush stale frame
            samp = [v for v in s.capture(trk) if v != NODATA and 0 <= v <= 200]
            if not samp:
                return yn
            lo, hi = min(samp), max(samp)
            rn = s.get(rnit)
            if (lo <= 6 or hi >= 194) and rn < len(VALUES[rnit]) - 1:
                s.set(rnit, rn + 1); time.sleep(0.5)     # clipping -> widen, retry
                continue
            mid = (lo + hi) / 2
            yn = max(5, min(195, round(200 - mid)))
            s.position(ch, yn)
            time.sleep(0.3)
            return yn
        return yn

    def autoset(self, src="A"):
        """One-button signal hunt: find which input has a signal, autoscale it,
        centre its swing so no edge is clipped, pick a timebase that frames ~3
        cycles, and arm a mid-screen rising trigger on it. Returns a summary the UI
        narrates. Runs AUTO sync so it free-runs."""
        def fn(s):
            s.set("RUN", 1)                          # SMPL
            s.set("SYN", 0)                          # AUTO (free-running)
            s.set("TRG", 1)                          # RISE
            best, found = None, []
            for ch, cpit, rnit, trk in (("A", "CPA", "RNA", "CHA"),
                                        ("B", "CPB", "RNB", "CHB")):
                # Detect at the COARSEST range first: nothing clips there, so a
                # real (even off-screen) signal shows swing, while a dead input
                # stays flat. Autoscale would otherwise be fooled by a rail-pinned
                # clipped trace looking "flat".
                s.set(cpit, VALUES[cpit].index("AC"))
                s.set(rnit, len(VALUES[rnit]) - 1)   # 10V/div
                time.sleep(0.6)
                s.capture(trk); time.sleep(0.2)      # flush one stale frame
                if _is_flat(s.capture(trk)):
                    continue
                s.autoscale(ch, coupling="AC")
                yn = self._center_vertically(ch, rnit, trk)  # full swing on-screen
                self.ypos["A" if ch == "A" else "B"] = yn
                rng = VALUES[rnit][s.get(rnit)]          # range may have widened
                try:
                    m = s.measure(ch)
                except (TimeoutError, ValueError):
                    m = {}
                vpp = meas_value(m.get("Vpp")) or 0.0
                cand = {"ch": ch, "range": rng, "frq": meas_value(m.get("Frq")),
                        "vpp": vpp}
                found.append(cand)
                if best is None or vpp > best["vpp"]:
                    best = cand
            if best is None:
                return {"ok": False, "msg": "no signal on CH A or CH B"}
            if best["frq"]:
                idx = pick_tim(best["frq"])
                if idx is not None:
                    s.set("TIM", idx)
                    best["tim"] = VALUES["TIM"][idx]
            s.set("V_T", 100)                        # trigger level mid-screen
            s.trigger_level(best["ch"], 100)         # arm + select source
            self.trig_src = best["ch"]
            self._moved_at = time.monotonic()
            self.menu["V_T"] = 100
            best["channels"] = [c["ch"] for c in found]
            return best
        best = self._io(fn, None)
        if best is None:
            return {"ok": False, "msg": "device not connected"}
        if best.get("ok") is False:
            return best
        best["ok"] = True
        return best

    # --- on-device routines exposed straight from the firmware control channel ---
    def fw_autoset(self):
        """Run the FIRMWARE auto set (on-device AUTO: auto V/div + time/div + centre +
        trigger). Blocking on the device (~few s). Distinct from autoset() above, which
        is the host-side hunt; both frame the signal but this one runs entirely on-chip."""
        return self._io(lambda s: {"ok": True, "msg": s.autoset()},
                        {"ok": False, "msg": "device not connected"})

    def zero(self):
        def fn(s):
            msg = s.zero()
            self.ypos = {"A": 100, "B": 100}
            self._moved_at = time.monotonic()
            return {"ok": True, "msg": msg}
        return self._io(fn, {"ok": False, "msg": "device not connected"})

    def calibrate(self):
        return self._io(lambda s: {"ok": True, "msg": s.calibrate()},
                        {"ok": False, "msg": "device not connected"})

    def reboot(self):
        r = self._io(lambda s: {"ok": True, "msg": s.reboot()},
                     {"ok": False, "msg": "device not connected"})
        # RST is fire-and-forget: the device resets + re-enumerates (often on a new
        # /dev/sdX), so the current Scope's O_DIRECT fd is now stale. Drop it AND set a
        # grace window so _io() leaves the block device completely alone until the USB
        # re-enumeration settles (~10 s) -- otherwise a read on the half-dead old node
        # blocks for the kernel I/O timeout under the lock and the GUI hangs for minutes
        # instead of rediscovering. After the window the first poll reconnects cleanly.
        with self.lock:
            self._drop(Exception("device rebooting"))
            self._reboot_until = time.monotonic() + 10.0
            self.conn = {"state": "rebooting", "dev": None, "msg": "device rebooting…"}
        return r

    def decode(self, proto="UART", baud="9600", src="A"):
        return self._io(lambda s: {"ok": True, **s.decode(proto, baud, src)},
                        {"ok": False, "msg": "device not connected"})


def _si(v, units):
    """A value as the firmware writes it: three significant digits and a unit."""
    for mul, u in units:
        if abs(v) >= mul:
            break
    return f"{v / mul:.3g}{u}"


_VOLTS = ((1.0, "V"), (1e-3, "mV"))
_HERTZ = ((1e6, "MHz"), (1e3, "KHz"), (1.0, "Hz"))
_SECS = ((1.0, "S"), (1e-3, "mS"), (1e-6, "uS"), (1e-9, "nS"))


class SyntheticRecording(ds213record.Recording):
    """SyntheticBackend's signals, 1000 times slower: 10 Hz and 20 Hz suit a rolling trace."""

    def __init__(self, backend, rate):
        psc, arr = ds213record.divider(rate)
        self.rate = ds213record.CLOCK / ((psc + 1) * (arr + 1))
        self.a, self.b, self.digital = bytearray(), bytearray(), bytearray()
        self.lost, self.lcd, self.changes = 0, None, []
        self.cv = threading.Condition()
        self._backend, self._start = backend, time.monotonic()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        be = self._backend
        period = round(self.rate / 10)                     # of A, in samples
        while self._backend:
            time.sleep(0.03)
            settings = {"menu": dict(be.menu), "yn": [be.ypos["A"], be.ypos["B"], 60, 20]}
            with self.cv:
                first = len(self.a)
                n = int((time.monotonic() - self._start) * self.rate) - first
                if not self.changes or self.changes[-1][1] != settings:
                    self.changes.append((first, settings))
                    self._cycle = [bytes(be._pixel(ch, i / period / 10e3) for i in range(period))
                                   for ch in ("A", "B")]
                for part, cycle in zip((self.a, self.b), self._cycle):
                    at = first % period
                    part += (cycle * (n // period + 2))[at:at + n]
                self.digital += bytes((i * 80 // period & 1) | (i * 40 // period & 1) << 1
                                      for i in range(first, first + n))
                self.cv.notify_all()

    def stop(self):
        self._backend = None


class SyntheticBackend(Roll):
    """No device: a 10 kHz sine (CH A) and a 20 kHz square (CH B) that respond to the
    controls -- ranges, positions, coupling, timebase, trigger, hold -- so the page can
    be built and demoed with nothing plugged in. Mirrors the live surface."""

    #        shape   Hz      V amplitude  V DC offset
    SIGNAL = {"A": ("sine", 10e3, 1.65, 0.5), "B": ("square", 20e3, 2.5, 2.5)}

    def __init__(self):
        self.lock = threading.Lock()
        self.menu = {it: (ITEM_META[it][0]) for it in CONTROL_ITEMS}
        self.menu.update({"RNA": 6, "RNB": 7, "TIM": 14, "OUT": 3, "FRQ": 10, "TRG": 1,
                          "RUN": 1, "CPA": 2, "CPB": 2, "V_T": 130, "T_0": 6})
        self.ypos = {"A": 130, "B": 55}
        self.trig_src = "A"
        self.frame = None

    label = "synthetic (no device)"
    conn = {"state": "synthetic", "dev": "synthetic", "msg": ""}

    def _record(self, rate):
        return SyntheticRecording(self, rate)

    def _record_end(self, rec):
        rec.stop()

    def read_menu(self, items=None):
        items = items or CONTROL_ITEMS
        return {it: self.menu.get(it) for it in items}

    def _volts(self, ch, t):
        shape, hz, amp, dc = self.SIGNAL[ch]
        s = math.sin(2 * math.pi * hz * t)
        v = amp * (s if shape == "sine" else (1 if s >= 0 else -1))
        return v + (dc if self.menu["CP" + ch] in (1, 3) else 0)

    def _pixel(self, ch, t):
        px = self.ypos[ch] + self._volts(ch, t) / (volts_per_px(self.menu, ch))
        return max(0, min(200, round(px + random.uniform(-.6, .6))))

    def _trigger_time(self):
        """First crossing of the trigger level in the chosen direction, else 0 (untriggered)."""
        ch = self.trig_src
        period = 1 / self.SIGNAL[ch][1]
        level = (self.menu["V_T"] - self.ypos[ch]) * volts_per_px(self.menu, ch)
        rise = self.menu["TRG"] % 2 == 1
        prev = self._volts(ch, 0)
        for i in range(1, 401):
            t = i / 200 * period
            v = self._volts(ch, t)
            if (prev < level <= v) if rise else (prev >= level > v):
                return t
            prev = v
        return random.uniform(0, period)

    def read_traces(self, reader="page"):
        if self.frame and not self.menu["RUN"]:
            return self.frame
        dt = tim_seconds(VALUES["TIM"][self.menu["TIM"]]) / PX_PER_DIV_X
        x0 = (self.menu["T_0"] - self.menu["XNP"]) * PX_PER_DIV_X
        t0 = self._trigger_time()
        out = {"CH" + ch: [self._pixel(ch, t0 + (x - x0) * dt) for x in range(360)]
               for ch in ("A", "B")}
        a, b = out["CHA"], out["CHB"]
        if self.menu.get("T3S", 0):
            out["TRK3"] = [(av + bv) // 2 for av, bv in zip(a, b)]
        if self.menu.get("T4S", 0):
            out["TRK4"] = [200 - av for av in a]
        self.frame = out
        if self.menu["SYN"] == 2:                    # SNGL holds after one frame
            self.menu["RUN"] = 0
        return out

    def read_meas(self):
        out = {}
        for ch, (shape, hz, amp, dc) in self.SIGNAL.items():
            dc = dc if self.menu["CP" + ch] in (1, 3) else 0
            jit = amp * random.uniform(.99, 1.01)
            rms = math.hypot(jit / (math.sqrt(2) if shape == "sine" else 1), dc)
            f = hz * random.uniform(.998, 1.002)
            out[ch] = {"Vpp": _si(2 * jit, _VOLTS), "Vmax": _si(dc + jit, _VOLTS),
                       "Vmin": _si(dc - jit, _VOLTS), "Vavg": _si(dc, _VOLTS),
                       "Vrms": _si(rms, _VOLTS), "Frq": _si(f, _HERTZ),
                       "Cyc": _si(1 / f, _SECS), "Duty": "50%",
                       "TwH": _si(.5 / f, _SECS), "TwL": _si(.5 / f, _SECS)}
        return out

    def _clamp(self, item, val):
        lo, hi, _ = ITEM_META[item]
        return max(lo, min(hi, int(val)))

    def set_item(self, item, val):
        for it, v in safe_generator(self.menu, item, self._clamp(item, val)):
            self.menu[it] = v
        if item == "RUN" and val:
            self.frame = None
        return self.menu[item]

    def snapshot(self):
        tracks = self.read_traces()
        labels = {it: (VALUES[it][self.menu[it]] if it in VALUES
                       and 0 <= self.menu.get(it, 0) < len(VALUES[it]) else self.menu.get(it))
                  for it in CONTROL_ITEMS}
        return {"tracks": tracks, "meas": self.read_meas(), "labels": labels}

    def device_screen(self):
        return None                              # no hardware to read GRAM from

    def autoscale(self, ch, coupling):
        key = "A" if ch in ("A", "a", 0, "0") else "B"
        self.ypos[key] = 100
        rng = 5 if key == "A" else 6
        self.menu.update({"RN" + key: rng, "CP" + key: VALUES["CPA"].index(coupling)})
        return {"range": VALUES["RNA"][rng], "yn": 100}

    def position(self, ch, val):
        key = "A" if ch in ("A", "a", 0, "0") else "B"
        self.ypos[key] = max(5, min(195, int(val)))
        return self.ypos[key]

    def trigger(self, ch, val):
        self.trig_src = "A" if ch in ("A", "a", 0, "0") else "B"
        self.menu["V_T"] = max(5, min(195, int(val)))
        return self.menu["V_T"]

    def autoset(self, src="A"):
        self.autoscale("A", "AC")
        self.autoscale("B", "AC")
        self.trig_src = "A"
        self.menu.update({"RUN": 1, "SYN": 0, "TRG": 1, "TIM": 14, "V_T": 100})
        return {"ok": True, "ch": "A", "range": "0.5V", "tim": VALUES["TIM"][14],
                "frq": 10000.0, "vpp": 3.3, "channels": ["A", "B"]}

    def fw_autoset(self):
        self.autoset()
        return {"ok": True, "msg": "OK AUTO (synthetic)"}

    def zero(self):
        self.ypos = {"A": 100, "B": 100}
        return {"ok": True, "msg": "OK ZERO (synthetic)"}

    def calibrate(self):
        return {"ok": True, "msg": "OK CAL (synthetic)"}

    def reboot(self):
        return {"ok": True, "msg": "RST (synthetic)"}

    def decode(self, proto="UART", baud="9600", src="A"):
        return {"ok": True, "baud": 9600, "bytes": list(b"hello\r\n"),
                "hex": "68 65 6C 6C 6F 0D 0A", "ascii": "hello..",
                "text": "hello\r\n"}


# --------------------------------------------------------------------------- #
# Waveform recorder: server-side capture of live frames -> standard scope CSV.
# Pixels are converted to engineering units using the live menu state -- the
# screen is 12 horizontal divisions of TIM sec/div (30 px/div) and 8 vertical
# divisions of V/div (25 px/div), with ground at the tracked Yn.
# --------------------------------------------------------------------------- #
PX_PER_DIV_X = ds213ctl.CAP_LEN / 12.0     # 360 px / 12 div = 30 px/div
PX_PER_DIV_Y = 200 / 8.0                    # 200 px / 8 div  = 25 px/div
_V_UNIT = {"uV": 1e-6, "mV": 1e-3, "V": 1.0}


def range_volts(label):
    """'10mV' / '0.5V' / '10V' -> volts-per-division as a float."""
    m = re.match(r"([\d.]+)\s*([a-zA-Z]+)", label)
    return float(m.group(1)) * _V_UNIT[m.group(2)]


def _idx_label(item, idx):
    return VALUES[item][idx] if (idx is not None and 0 <= idx < len(VALUES[item])) else None


class Recorder:
    """Capture live frames over time and export a standard oscilloscope CSV
    (metadata header + Time(s),CHA(V),CHB(V)). Three modes:
      manual   -- record until stop()
      duration -- record for N seconds then stop on its own
      single   -- capture one armed frame then stop (the 'trigger-armed' shot)
    A background thread pulls backend.read_traces() at ~the channel rate; each
    frame stamps the live V/div + Yn so the CSV converts pixels to volts even if
    the user changes ranges mid-record."""

    def __init__(self, backend):
        self.backend = backend
        self.lock = threading.Lock()
        self.frames = []
        self.active = False
        self.mode = None
        self.seconds = 0.0
        self.t_start = 0.0
        self._thread = None

    def start(self, mode="manual", seconds=10.0):
        with self.lock:
            if self.active:
                return self._status_locked()
            self.frames = []
            self.mode = mode if mode in ("manual", "duration", "single") else "manual"
            self.seconds = max(0.1, float(seconds))
            self.active = True
            self.t_start = time.monotonic()
        # latch the current ranges/timebase so the header is right even if changed
        self.backend.read_menu(["RNA", "RNB", "CPA", "CPB", "TIM"])
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self.status()

    def _run(self):
        while True:
            with self.lock:
                if not self.active:
                    break
                if self.mode == "duration" and \
                        time.monotonic() - self.t_start >= self.seconds:
                    self.active = False
                    break
            t = time.monotonic() - self.t_start
            tracks = self.backend.read_traces("recorder")
            menu = getattr(self.backend, "menu", {})
            yp = getattr(self.backend, "ypos", {"A": 100, "B": 100})
            with self.lock:
                if not self.active and self.mode != "single":
                    break
                self.frames.append({
                    "t": t,
                    "CHA": tracks.get("CHA", []), "CHB": tracks.get("CHB", []),
                    "rna": menu.get("RNA"), "rnb": menu.get("RNB"),
                    "tim": menu.get("TIM"),
                    "va": volts_per_px(menu, "A"), "vb": volts_per_px(menu, "B"),
                    "yna": yp.get("A", 100), "ynb": yp.get("B", 100),
                })
                if self.mode == "single":
                    self.active = False
                    break
            time.sleep(0.05)

    def stop(self):
        with self.lock:
            self.active = False
        return self.status()

    def _status_locked(self):
        return {"recording": self.active, "frames": len(self.frames),
                "mode": self.mode,
                "elapsed": round(time.monotonic() - self.t_start, 2) if self.t_start else 0.0}

    def status(self):
        with self.lock:
            return self._status_locked()

    def csv(self):
        """Render the recorded frames as CSV text. Pixels -> volts via the
        per-frame V/div and Yn ground; time = frame start + column*sec/div/30."""
        with self.lock:
            frames = list(self.frames)
        out = ["# DS213 scope waveform export",
               f"# backend,{self.backend.label}",
               f"# mode,{self.mode}", f"# frames,{len(frames)}"]
        if frames:
            f0 = frames[0]
            out += [f"# timebase,{_idx_label('TIM', f0['tim']) or '?'}",
                    f"# CHA_Vdiv,{_idx_label('RNA', f0['rna']) or '?'}",
                    f"# CHB_Vdiv,{_idx_label('RNB', f0['rnb']) or '?'}",
                    f"# px_per_div_x,{PX_PER_DIV_X:g}", f"# px_per_div_y,{PX_PER_DIV_Y:g}"]
        out.append("Time(s),CHA(V),CHB(V)")

        def to_v(sample, yn, vpp):
            if sample is None or sample == NODATA or not (0 <= sample <= 200):
                return ""
            return f"{(sample - yn) * vpp:.5g}"

        for fr in frames:
            tl = _idx_label("TIM", fr["tim"])
            dt = (tim_seconds(tl) / PX_PER_DIV_X) if tl else 0.0
            va, vb = fr["va"] or 0.0, fr["vb"] or 0.0      # x10 probe included
            a, b = fr["CHA"], fr["CHB"]
            for i in range(max(len(a), len(b))):
                t = fr["t"] + i * dt
                ca = to_v(a[i], fr["yna"], va) if i < len(a) else ""
                cb = to_v(b[i], fr["ynb"], vb) if i < len(b) else ""
                out.append(f"{t:.7g},{ca},{cb}")
        return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- #
# HTTP layer
# --------------------------------------------------------------------------- #
def _meta():
    """Static description of the control surface for the frontend to build itself."""
    controls = []
    for it in CONTROL_ITEMS:
        lo, hi, kind = ITEM_META[it]
        controls.append({"id": it, "kind": kind, "min": lo, "max": hi,
                         "values": VALUES.get(it)})
    return {"controls": controls, "meas_order": MEAS_ORDER,
            "x_size": ds213ctl.CAP_LEN, "y_size": 200, "nodata": ds213ctl.NODATA,
            "analog_out": ANALOG_OUT, "analog_frq_max": ANALOG_FRQ_MAX}


def make_handler(backend):
    recorder = Recorder(backend)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):                 # quiet; we narrate ourselves
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj))

        def _side(self):
            """Knobs the firmware cannot report; every poll carries them."""
            return {"ypos": backend.ypos, "trig_src": backend.trig_src}

        def do_GET(self):
            url = urlsplit(self.path)
            p = url.path
            if p == "/":
                return self._send(200, page(), "text/html; charset=utf-8")
            if p == "/roll":
                return self._send(200, roll_page(), "text/html; charset=utf-8")
            if p in ("/api/roll/data", "/api/roll/csv"):
                q = {k: int(v[0]) for k, v in parse_qs(url.query).items()}
                if p == "/api/roll/data":
                    return self._send(200, backend.roll_data(q.get("id", 0), q.get("from", 0)),
                                      "application/octet-stream")
                if not backend.rec:
                    return self._json({"error": "nothing recorded"}, 404)
                rows = backend.rec.csv_rows(q.get("from", 0), q.get("to"))
                return self._send(200, "\n".join(rows) + "\n", "text/csv")
            if p == "/api/meta":
                return self._json({"backend": backend.label, "conn": backend.conn,
                                   **_meta(), **self._side()})
            if p == "/api/menu":
                want = parse_qs(url.query).get("items", [""])[0].split(",")
                return self._json(backend.read_menu([i for i in want if i in CONTROL_ITEMS]))
            if p == "/api/traces":
                tracks = backend.read_traces()
                return self._json({"tracks": tracks,
                                   "integrity": track_integrity(tracks),
                                   "conn": backend.conn, **self._side()})
            if p == "/api/meas":
                return self._json({"meas": backend.read_meas(), **self._side()})
            if p == "/api/record/status":
                return self._json(recorder.status())
            if p == "/api/record/csv":
                csv = recorder.csv()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition",
                                 "attachment; filename=ds213_waveform.csv")
                data = csv.encode()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if p == "/api/screenshot":
                try:
                    import screenshot                # needs Pillow; the rest is stdlib
                    png = screenshot.render_bytes(backend.snapshot())
                except ImportError as e:
                    return self._json({"error": f"{e} (pip install pillow)"}, 501)
                except (ValueError, TimeoutError, OSError) as e:
                    return self._json({"error": str(e)}, 500)
                return self._send(200, png, "image/png")
            if p == "/api/devscreen":
                try:
                    rows = backend.device_screen()
                except (ValueError, TimeoutError, OSError) as e:
                    return self._json({"error": str(e)}, 500)
                if not rows:
                    return self._json({"error": "no device screen to read (demo mode, or "
                                       "the scope did not answer)"}, 501)
                return self._send(200, lcd_png(rows), "image/png")
            return self._json({"error": "not found"}, 404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            try:
                req = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._json({"error": "bad json"}, 400)
            try:
                return self._json(self._dispatch(self.path, req))
            except KeyError as e:
                return self._json({"error": f"unknown {e}"}, 400)
            except (ValueError, TimeoutError, OSError) as e:
                return self._json({"error": str(e)}, 500)

        def _dispatch(self, path, req):
            if path == "/api/set":
                item = req["item"].upper()
                if item not in ITEMS:
                    raise KeyError(item)
                names = VALUES.get(item)
                raw = req["value"]
                if names and isinstance(raw, str) and not raw.lstrip("-").isdigit():
                    val = [n.upper() for n in names].index(raw.upper())
                else:
                    val = int(raw)
                return {"item": item, "value": backend.set_item(item, val)}
            if path == "/api/autoscale":
                ch = req.get("ch", "A")
                return {"ch": ch, **backend.autoscale(ch, req.get("coupling", "AC"))}
            if path == "/api/position":
                return {"ch": req["ch"], "value": backend.position(req["ch"], int(req["value"]))}
            if path == "/api/trigger":
                return {"ch": req["ch"], "value": backend.trigger(req["ch"], int(req["value"]))}
            if path == "/api/autoset":
                return backend.autoset(req.get("src", "A"))
            if path == "/api/fw_autoset":
                return backend.fw_autoset()
            if path == "/api/zero":
                return backend.zero()
            if path == "/api/calibrate":
                return backend.calibrate()
            if path == "/api/reboot":
                return backend.reboot()
            if path == "/api/decode":
                return backend.decode(req.get("proto", "UART"),
                                      req.get("baud", "9600"), req.get("src", "A"))
            if path == "/api/roll/start":
                recorder.stop()
                return backend.roll_start(req.get("rate", 10000))
            if path == "/api/roll/stop":
                return backend.roll_stop(number=req.get("id"))
            if path == "/api/record/start":
                if backend.rolling:
                    raise ValueError("The Roll view is recording")
                return recorder.start(req.get("mode", "manual"),
                                      req.get("seconds", 10))
            if path == "/api/record/stop":
                return recorder.stop()
            raise KeyError(path)

    return Handler


# The page itself (HTML + CSS + JS in one file, no external assets).
HERE = os.path.dirname(os.path.abspath(__file__))


def page(name="gui_page.html"):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def roll_page():
    """The Roll view, with the main page's style sheet."""
    css = page().split("<style>", 1)[1].split("</style>", 1)[0]
    return page("gui_roll.html").replace("/*GUI CSS*/", css)


def main():
    ap = argparse.ArgumentParser(description="DS213 scope live web GUI (stdlib only)")
    ap.add_argument("--synthetic", action="store_true", help="no hardware: fake signal")
    ap.add_argument("--dev", help="serial port or disk (default: auto-find)")
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8213, help="port (default 8213)")
    a = ap.parse_args()

    backend = SyntheticBackend() if a.synthetic else LiveBackend(a.dev)
    httpd = ThreadingHTTPServer((a.host, a.port), make_handler(backend))
    url = f"http://{a.host}:{a.port}"
    print(f"DS213 web GUI  [{backend.label}]  ->  {url}")
    print("Ctrl-C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
        httpd.shutdown()


if __name__ == "__main__":
    main()
