#!/usr/bin/env python3
"""gui.py - zero-dependency live web GUI for the DS213 scope.

The PC-side oscilloscope view (DESIGN.md goal 3). Serves a browser page with a
live graticule + colored traces + the scope's own measurements, plus a full
control panel that drives every menu item, the generator, autoscale, run/hold and
the position/trigger side-knobs -- all over the existing USB control channel
(ds213ctl.Scope, no new USB interface). Stdlib only (http.server): no Qt / Tk /
Flask / numpy, so it runs anywhere Python does.

  python3 gui.py                 # drive the real device (auto-find /dev/sdX)
  python3 gui.py --synthetic     # no hardware: a moving fake signal, for UI work
  python3 gui.py --port 9000 --dev /dev/sdb --host 0.0.0.0

Then open http://127.0.0.1:8213 . The control channel is ~0.3 s/command, so the
trace refresh is a steady ~1-2 Hz, not a CRT -- honest to what the channel gives.
Pairs with ds213ctl.py (CLI / API) and screenshot.py (static PNG of the same data).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ds213ctl
import screenshot
from ds213ctl import ITEMS, VALUES, ITEM_META, MEAS_CH, NODATA, meas_value

# Control items surfaced in the GUI panel (curated subset of ITEMS -- the live
# scope knobs, not the cursor/cal internals like CAL/V_1/T_0/XNP/BTY).
CONTROL_ITEMS = ["CPA", "RNA", "CPB", "RNB", "TIM", "TRG", "SYN", "V_T",
                 "OUT", "FRQ", "T3S", "T4S", "TM1", "TM2", "VM1", "VM2", "RUN"]
MEAS_ORDER = ["Vpp", "Vmax", "Vmin", "Vavg", "Vrms", "Frq", "Cyc", "Duty"]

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


# --------------------------------------------------------------------------- #
# Backends: a live one wrapping Scope, and a hardware-free synthetic one. Both
# expose the same surface; the HTTP layer never touches the device directly.
# --------------------------------------------------------------------------- #
class LiveBackend:
    """Serialised access to a real DS213 over the control channel, resilient to the
    device disappearing: the DS213 re-enumerates on a power blip (/dev/sdb<->sdc,
    transient size 0), so every device call runs under _io(), which transparently
    reconnects and degrades to a clean 'disconnected' state instead of crashing."""

    def __init__(self, dev=None):
        self._dev_arg = dev
        self.scope = None
        self.lock = threading.Lock()
        self.menu = {}                       # last-read menu values, for track gating
        self.ypos = {"A": 100, "B": 100}     # last-sent Yn (write-only on the device)
        self._capa = None                    # None=unknown, True/False=CAPA support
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
            found = ds213ctl.find_scope_disk()
            cands = found if isinstance(found, list) else ([found] if found else [])
        last = "no scope disk found"
        for d in cands:
            try:
                sc = ds213ctl.Scope(d)
            except (SystemExit, OSError, ValueError) as e:
                last = str(e); continue
            self.scope = sc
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
        self.conn = {"state": "disconnected", "dev": None, "msg": str(e)}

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

    def read_traces(self):
        names = self._track_names()

        def fn(s):
            if self._capa is not False:          # try the 1-round-trip batch first
                try:
                    allt = s.capture_all()
                    self._capa = True
                    return {nm: allt[nm] for nm in names if nm in allt}
                except (TimeoutError, ValueError):
                    self._capa = False           # firmware lacks CAPA -> per-track
            out = {}
            for nm in names:
                try:
                    out[nm] = s.capture(nm)
                except (TimeoutError, ValueError):
                    out[nm] = []
            return out
        return self._io(fn, {nm: [] for nm in names})

    def read_meas(self):
        def fn(s):
            out = {}
            for ch in ("A", "B"):
                try:
                    out[ch] = s.measure(ch)
                except (TimeoutError, ValueError):
                    out[ch] = None
            return out
        return self._io(fn, {"A": None, "B": None})

    def set_item(self, item, val):
        def fn(s):
            s.set(item, val)
            try:
                cur = s.get(item)                  # read back the clamped value
            except (TimeoutError, ValueError):
                cur = val
            self.menu[item] = cur
            return cur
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
        self.ypos[key] = int(val)
        return self._io(lambda s: (s.position(ch, val), int(val))[1], int(val))

    def trigger(self, ch, val):
        return self._io(lambda s: (s.trigger_level(ch, val), int(val))[1], int(val))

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
            s.trigger_level(best["ch"], 128)         # arm + select source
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
        return self._io(lambda s: {"ok": True, "msg": s.zero()},
                        {"ok": False, "msg": "device not connected"})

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


class SyntheticBackend:
    """No device: a slowly drifting sine (CH A) + square (CH B) so the UI and
    canvas can be built/demoed with nothing plugged in. Mirrors the live surface."""

    def __init__(self):
        self.lock = threading.Lock()
        self.menu = {it: (ITEM_META[it][0]) for it in CONTROL_ITEMS}
        self.menu.update({"RNA": 8, "RNB": 8, "TIM": 14, "OUT": 3, "FRQ": 10,
                          "RUN": 1, "CPA": 2, "CPB": 2, "V_T": 100})
        self.ypos = {"A": 100, "B": 100}
        self.phase = 0.0

    label = "synthetic (no device)"
    conn = {"state": "synthetic", "dev": "synthetic", "msg": ""}

    def read_menu(self, items=None):
        items = items or CONTROL_ITEMS
        return {it: self.menu.get(it) for it in items}

    def read_traces(self):
        self.phase += 0.35
        a = [int(100 + 80 * math.sin(x / 14 + self.phase)) for x in range(360)]
        period = 40
        b = [60 if ((x + int(self.phase * 6)) // (period // 2)) % 2 else 150
             for x in range(360)]
        out = {"CHA": a, "CHB": b}
        if self.menu.get("T3S", 0):
            out["TRK3"] = [(av + bv) // 2 for av, bv in zip(a, b)]
        if self.menu.get("T4S", 0):
            out["TRK4"] = [200 - av for av in a]
        return out

    def read_meas(self):
        return {"A": {"Vpp": "1.60V", "Vmax": "1.80V", "Vmin": "0.20V",
                      "Vavg": "1.00V", "Vrms": "1.13V", "Frq": "13.3KHz",
                      "Cyc": "75.0uS", "Duty": "50%"},
                "B": {"Vpp": "2.20V", "Vmax": "1.10V", "Vmin": "-1.10V",
                      "Vavg": "0.00V", "Vrms": "1.10V", "Frq": "20.0KHz",
                      "Cyc": "50.0uS", "Duty": "50%"}}

    def _clamp(self, item, val):
        lo, hi, _ = ITEM_META[item]
        return max(lo, min(hi, int(val)))

    def set_item(self, item, val):
        self.menu[item] = self._clamp(item, val)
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
        return {"range": "2V", "yn": 100}

    def position(self, ch, val):
        key = "A" if ch in ("A", "a", 0, "0") else "B"
        self.ypos[key] = int(val)
        return int(val)

    def trigger(self, ch, val):
        return int(val)

    def autoset(self, src="A"):
        self.menu.update({"RUN": 1, "SYN": 0, "TRG": 1, "TIM": 14, "V_T": 100})
        return {"ok": True, "ch": "A", "range": "1V", "tim": VALUES["TIM"][14],
                "frq": 13300.0, "vpp": 1.6, "channels": ["A", "B"]}

    def fw_autoset(self):
        self.menu.update({"RUN": 1, "SYN": 0, "TRG": 1, "TIM": 14})
        return {"ok": True, "msg": "OK AUTO (synthetic)"}

    def zero(self):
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
        self.backend.read_menu(["RNA", "RNB", "TIM"])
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
            tracks = self.backend.read_traces()      # ~100 ms on real hardware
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
            ra, rb = _idx_label("RNA", fr["rna"]), _idx_label("RNB", fr["rnb"])
            va = range_volts(ra) / PX_PER_DIV_Y if ra else 0.0
            vb = range_volts(rb) / PX_PER_DIV_Y if rb else 0.0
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
            "track_style": {"CHA": "#50a0ff", "CHB": "#ffdc3c",
                            "TRK3": "#dc6ee6", "TRK4": "#5adc78"}}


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

        def do_GET(self):
            p = self.path.split("?", 1)[0]
            if p == "/":
                return self._send(200, PAGE, "text/html; charset=utf-8")
            if p == "/api/meta":
                return self._json({"backend": backend.label, **_meta()})
            if p == "/api/menu":
                return self._json(backend.read_menu())
            if p == "/api/traces":
                tracks = backend.read_traces()
                return self._json({"tracks": tracks,
                                   "integrity": track_integrity(tracks),
                                   "conn": getattr(backend, "conn", None)})
            if p == "/api/meas":
                return self._json({"meas": backend.read_meas()})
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
                    png = screenshot.render_bytes(backend.snapshot())
                except (ValueError, TimeoutError, OSError) as e:
                    return self._json({"error": str(e)}, 500)
                return self._send(200, png, "image/png")
            if p == "/api/devscreen":
                try:
                    rows = backend.device_screen()
                except (ValueError, TimeoutError, OSError) as e:
                    return self._json({"error": str(e)}, 500)
                if not rows:
                    return self._json({"error": "true LCD screenshot needs the SROW "
                                       "firmware flashed (or no hardware)"}, 501)
                return self._send(200, screenshot.device_png_bytes(rows), "image/png")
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
            if path == "/api/record/start":
                return recorder.start(req.get("mode", "manual"),
                                      req.get("seconds", 10))
            if path == "/api/record/stop":
                return recorder.stop()
            raise KeyError(path)

    return Handler


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DS213 scope</title>
<style>
  :root { --bg:#0a0c10; --panel:#12161d; --panel2:#161b23; --line:#222b38;
          --ink:#d2dbe4; --dim:#7b8794; --acc:#50a0ff; --ok:#5adc78;
          --warn:#ffb454; --err:#ff6b6b; --cha:#50a0ff; --chb:#ffdc3c; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink);
         font:13px/1.4 ui-monospace,Menlo,Consolas,monospace; }
  header { display:flex; align-items:center; gap:14px; padding:9px 16px;
           border-bottom:1px solid var(--line); background:var(--panel);
           position:sticky; top:0; z-index:5; }
  header b { font-size:15px; letter-spacing:1px; color:#fff; }
  #backend { color:var(--dim); }
  #status { font-weight:600; }
  #status.live { color:var(--ok); } #status.err { color:var(--err); }
  #status.busy { color:var(--warn); }
  #integrity { color:var(--dim); font-size:11px; }
  main { display:flex; gap:16px; padding:16px; align-items:flex-start;
         flex-wrap:wrap; }
  #left { flex:1 1 560px; min-width:520px; }
  #scopebox { background:var(--panel); border:1px solid var(--line);
              border-radius:8px; padding:12px; }
  canvas { display:block; width:100%; aspect-ratio:1440/800; background:#04060a;
           border-radius:4px; border:1px solid #0d1218; }
  #decodebox { margin-top:12px; background:var(--panel); border:1px solid var(--line);
               border-radius:8px; padding:10px 12px; }
  #decodehdr { display:flex; align-items:center; gap:6px; flex-wrap:wrap;
               color:var(--dim); font-size:12px; margin-bottom:6px; }
  #decodehdr b { color:var(--ink); }
  #decodehdr select { font-size:11px; padding:2px 4px; background:var(--panel2);
                      color:var(--ink); border:1px solid var(--line); border-radius:4px; }
  #decodehdr button { font-size:11px; padding:2px 9px; }
  #decodemeta { flex:1; min-width:80px; }
  #decodeclear { font-size:11px; padding:2px 8px; }
  #decodeout { margin:0; max-height:180px; overflow:auto; white-space:pre-wrap;
               word-break:break-all; font:12px/1.45 ui-monospace,monospace;
               color:var(--ok); background:#04060a; border:1px solid var(--line);
               border-radius:5px; padding:8px; min-height:38px; }
  #readout { display:flex; gap:12px; margin-top:12px; }
  .card { flex:1; background:var(--panel2); border:1px solid var(--line);
          border-left-width:3px; border-radius:6px; padding:8px 11px; }
  .card .ttl { font-weight:700; margin-bottom:4px; letter-spacing:.5px; }
  .card .grid { display:grid; grid-template-columns:repeat(4,1fr); gap:3px 10px;
                font-size:11.5px; }
  .card .grid span b { color:var(--ink); font-weight:600; }
  .card .grid span { color:var(--dim); }
  .nosig { color:var(--dim); font-style:italic; }
  #side { width:430px; display:grid; grid-template-columns:1fr 1fr; gap:12px;
          align-content:start; }
  .sect { background:var(--panel); border:1px solid var(--line);
          border-radius:8px; padding:11px 13px; }
  .sect.wide { grid-column:1 / -1; }
  .sect h3 { margin:0 0 9px; font-size:10.5px; text-transform:uppercase;
             letter-spacing:1.2px; color:var(--dim);
             display:flex; align-items:center; gap:7px; }
  .sect h3::before { content:""; width:7px; height:7px; border-radius:2px;
                     background:var(--acc); opacity:.7; }
  .sect.chA h3::before { background:var(--cha); }
  .sect.chB h3::before { background:var(--chb); }
  .sect.wide .body { display:grid; grid-template-columns:1fr 1fr; gap:0 18px; }
  .row { display:flex; align-items:center; justify-content:space-between;
         gap:8px; margin:6px 0; min-height:24px; }
  .row > label { color:var(--dim); font-size:12px; }
  select, input[type=range] { background:#0a0e14; color:var(--ink);
         border:1px solid var(--line); border-radius:5px; }
  select { padding:3px 5px; min-width:96px; max-width:118px; cursor:pointer; }
  select:hover, input[type=range]:hover { border-color:#33404f; }
  input[type=range] { -webkit-appearance:none; height:5px; width:108px;
         padding:0; accent-color:var(--acc); }
  .sld { display:flex; align-items:center; gap:8px; }
  .num { width:34px; text-align:right; color:var(--acc); font-size:12px; }
  button { background:#1b2735; color:var(--ink); border:1px solid var(--line);
           border-radius:5px; padding:5px 11px; cursor:pointer; font:inherit; }
  button:hover:not(:disabled) { border-color:var(--acc); background:#22354a; }
  button:disabled { opacity:.5; cursor:default; }
  button.primary { background:#1d3b28; border-color:#2f6b46; color:#aef0c4;
                   font-weight:700; letter-spacing:.5px; }
  button.primary:hover:not(:disabled) { background:#27502f; border-color:var(--ok); }
  button.full { width:100%; margin-top:4px; }
  .btnrow { display:flex; gap:8px; margin-top:6px; }
  .btnrow button { flex:1; }
  .hint { color:var(--dim); font-size:10.5px; margin-top:9px; line-height:1.45; }
</style></head>
<body>
<header>
  <b>DS213</b><span id="backend">…</span>
  <span id="status">connecting…</span>
  <span id="integrity" title="per-frame data validation"></span>
  <span style="flex:1"></span>
  <button id="runstop" title="run/pause acquisition (RUN: SMPL/HOLD)">⏸ pause</button>
  <button id="auto" class="primary" title="host-side auto-detect: autoscale, pick timebase, arm trigger">⚡ Auto Set</button>
  <button id="fwauto" title="on-device firmware AUTO SET (auto V/div + time/div + centre + trigger, runs on the scope)">⚡ FW Auto</button>
  <button id="zero" title="zero all traces + cursors to screen centre">⦵ Zero</button>
  <button id="cal" title="zero-offset auto-calibration (~15s; leave inputs open)">cal</button>
  <button id="decode" title="headless UART decode of CH A over USB (DDEC firmware)">decode</button>
  <button id="reboot" title="warm-reboot the scope app (RST; into APP, not DFU)">reboot</button>
  <button id="shot" title="render a PNG of the device view from trace+menu data">device PNG</button>
  <button id="lcd" title="grab the TRUE LCD framebuffer over USB (~7s; needs SROW firmware)">real LCD</button>
  <label style="color:var(--dim)">rate
    <select id="rate"><option value="150">fast</option>
      <option value="350" selected>normal</option>
      <option value="1000">slow</option>
      <option value="0">paused</option></select></label>
</header>
<main>
  <div id="left">
    <div id="scopebox"><canvas id="scope" width="1440" height="800"></canvas>
      <div id="readout"></div></div>
    <div id="decodebox">
      <div id="decodehdr"><b>Decode</b>
        <select id="dproto" title="protocol"><option>UART</option><option>SPI</option><option>I2C</option></select>
        <select id="dbaud" title="baud (UART)"><option>9600</option><option>19200</option><option>38400</option><option>57600</option><option>115200</option><option>AUTO</option></select>
        <select id="dsrc" title="source line"><option>A</option><option>B</option><option>C</option><option>D</option></select>
        <button id="dstream" title="stream: keep capturing until stopped">▶ stream</button>
        <button id="donce" title="one capture">once</button>
        <span id="decodemeta"></span>
        <button id="decodeclear" title="clear">clear</button></div>
      <pre id="decodeout"></pre></div>
  </div>
  <div id="side"></div>
</main>
<script>
const X=360, Y=200, NODATA=255;
let META=null, MENU={}, MEAS={}, polling=false, CMAP={};
const TRIG={src:'A'};                 // active trigger source (single-channel)
const YPOS={A:100,B:100};             // last-sent vertical positions (write-only)
const YSLD={};                        // Y-pos slider refs, so autoscale can follow Yn
const $ = s => document.querySelector(s);

async function getJSON(u){ const r=await fetch(u); return r.json(); }
async function postJSON(u,b){ const r=await fetch(u,{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}); return r.json(); }

function setStatus(t,cls){ const s=$('#status'); s.textContent=t; s.className=cls||''; }

// ---- canvas: graticule + traces + trigger/ground overlay ------------------
// a channel is hidden on the device when its coupling is "HIDE" (CPA/CPB index 0);
// the device stops drawing it, so the GUI must too (the sample buffer still carries
// live data, which is why a hidden CHB used to keep showing on the GUI but not the LCD).
function chHidden(name){
  if(name==='CHA') return MENU['CPA']===0;
  if(name==='CHB') return MENU['CPB']===0;
  return false;
}
let LASTTRACKS=null;                   // last drawn frame, so trigger-drag can redraw live
function draw(tracks){
  LASTTRACKS=tracks;
  const c=$('#scope'), g=c.getContext('2d'), W=c.width, H=c.height;
  const sx=W/X, sy=H/Y;
  g.fillStyle='#04060a'; g.fillRect(0,0,W,H);
  g.strokeStyle='#161c24'; g.lineWidth=1;
  for(let i=1;i<12;i++){ const x=Math.round(W*i/12)+.5;
    g.beginPath(); g.moveTo(x,0); g.lineTo(x,H); g.stroke(); }
  for(let i=1;i<8;i++){ const y=Math.round(H*i/8)+.5;
    g.beginPath(); g.moveTo(0,y); g.lineTo(W,y); g.stroke(); }
  g.strokeStyle='#283340'; g.beginPath(); g.moveTo(0,H/2); g.lineTo(W,H/2); g.stroke();
  g.strokeStyle='#39434d'; g.strokeRect(.5,.5,W-1,H-1);
  const style=META.track_style;
  for(const [name,samples] of Object.entries(tracks||{})){
    if(!samples||!samples.length||chHidden(name)) continue;   // skip hidden channels
    g.strokeStyle=style[name]||'#cccccc'; g.lineWidth=2;
    g.lineJoin='round'; g.beginPath();
    let pen=false;
    for(let x=0;x<samples.length;x++){ const yv=samples[x];
      if(yv===NODATA||yv>Y){ pen=false; continue; }
      const px=x*sx, py=(Y-yv)*sy;        // device Y origin is bottom -> flip
      if(pen) g.lineTo(px,py); else { g.moveTo(px,py); pen=true; }
    }
    g.stroke();
  }
  drawOverlay(g,W,H,sy);
}

// channel ground markers (left edge) + the single trigger-level line (V_T).
function drawOverlay(g,W,H,sy){
  g.font='bold 17px ui-monospace,monospace';
  g.textAlign='center'; g.textBaseline='middle';
  for(const ch of ['A','B']){
    if(chHidden('CH'+ch)) continue;     // hidden channel: no ground marker either
    const col = ch==='A'?META.track_style.CHA:META.track_style.CHB;
    const y = (Y-YPOS[ch])*sy;          // match the flipped trace orientation
    g.fillStyle=col;
    g.beginPath(); g.moveTo(0,y); g.lineTo(15,y-9); g.lineTo(15,y+9); g.closePath(); g.fill();
    g.fillStyle='#04060a'; g.fillText(ch,8,y+1);
  }
  const vt=MENU['V_T'];
  if(vt!=null){
    const y=(Y-vt)*sy;                  // match the flipped trace orientation
    const col=TRIG.src==='A'?META.track_style.CHA:META.track_style.CHB;
    g.strokeStyle=col; g.globalAlpha=.85; g.setLineDash([10,7]); g.lineWidth=1.5;
    g.beginPath(); g.moveTo(0,y); g.lineTo(W,y); g.stroke();
    g.setLineDash([]); g.globalAlpha=1;
    g.fillStyle=col;
    g.beginPath(); g.moveTo(W,y); g.lineTo(W-17,y-9); g.lineTo(W-17,y+9); g.closePath(); g.fill();
    g.fillStyle='#04060a'; g.fillText('T',W-9,y+1);
  }
}

function drawReadout(){
  const order=META.meas_order;
  const box=$('#readout'); box.innerHTML='';
  for(const ch of ['A','B']){
    if(chHidden('CH'+ch)) continue;       // hidden channel: no measurement card
    const m=MEAS[ch];
    const color = ch==='A'?META.track_style.CHA:META.track_style.CHB;
    const card=document.createElement('div'); card.className='card';
    card.style.borderLeftColor=color;
    let inner=`<div class="ttl" style="color:${color}">CH ${ch}</div>`;
    if(!m){ inner+='<span class="nosig">no signal — autoscale or Auto Set</span>'; }
    else { inner+='<div class="grid">'+order.filter(k=>k in m)
      .map(k=>`<span>${k} <b>${m[k]}</b></span>`).join('')+'</div>'; }
    card.innerHTML=inner; box.appendChild(card);
  }
}

// ---- control widgets ------------------------------------------------------
function menuRow(id){
  const c=CMAP[id]; if(!c) return null;
  const row=document.createElement('div'); row.className='row';
  const lab=document.createElement('label'); lab.textContent=id; row.appendChild(lab);
  if(c.values){
    const sel=document.createElement('select'); sel.id='c_'+id;
    c.values.forEach((v,i)=>{ const o=document.createElement('option');
      o.value=i; o.textContent=v; sel.appendChild(o); });
    sel.onchange=()=>sendSet(id, parseInt(sel.value));
    row.appendChild(sel);
  } else {
    const wrap=document.createElement('span'); wrap.className='sld';
    const rng=document.createElement('input'); rng.type='range'; rng.id='c_'+id;
    rng.min=c.min; rng.max=c.max;
    const num=document.createElement('span'); num.className='num'; num.id='n_'+id;
    rng.oninput=()=>num.textContent=rng.value;
    rng.onchange=()=>sendSet(id, parseInt(rng.value));
    wrap.appendChild(rng); wrap.appendChild(num); row.appendChild(wrap);
  }
  return row;
}

// opts: {id, dflt}. If dflt is given, double-tap/click the slider snaps it back to
// that midpoint (and fires oninput+onchange so the device follows).
function sliderRow(label,min,max,val,oninput,onchange,opts){
  opts=opts||{};
  const row=document.createElement('div'); row.className='row';
  const l=document.createElement('label'); l.textContent=label; row.appendChild(l);
  const wrap=document.createElement('span'); wrap.className='sld';
  const rng=document.createElement('input'); rng.type='range';
  rng.min=min; rng.max=max; rng.value=val; if(opts.id) rng.id=opts.id;
  const num=document.createElement('span'); num.className='num'; num.textContent=val;
  if(opts.id) num.id='n_'+opts.id.replace(/^c_/,'');
  const apply=v=>{ rng.value=v; num.textContent=v;
    if(oninput) oninput(parseInt(v)); onchange(parseInt(v)); };
  rng.oninput=()=>{ num.textContent=rng.value; if(oninput) oninput(parseInt(rng.value)); };
  rng.onchange=()=>onchange(parseInt(rng.value));
  if(opts.dflt!=null){ rng.title='double-tap to reset to '+opts.dflt;
    rng.ondblclick=()=>apply(opts.dflt); }
  wrap.appendChild(rng); wrap.appendChild(num); row.appendChild(wrap);
  return {row,rng,num,apply};
}

function section(title,cls){
  const s=document.createElement('div'); s.className='sect'+(cls?' '+cls:'');
  const h=document.createElement('h3'); h.textContent=title; s.appendChild(h);
  const body=document.createElement('div'); body.className='body'; s.appendChild(body);
  s.body=body; return s;
}

function autoscaleBtn(ch){
  const b=document.createElement('button'); b.className='full';
  b.textContent='Autoscale '+ch;
  b.onclick=async()=>{ setStatus('autoscaling '+ch+'…','busy'); b.disabled=true;
    const r=await postJSON('/api/autoscale',{ch,coupling:'AC'});
    if(r.yn!=null){ YPOS[ch]=r.yn;                 // backend centred + reported Yn
      const sld=YSLD[ch]; if(sld){ sld.rng.value=r.yn; sld.num.textContent=r.yn; } }
    setStatus('CH '+ch+' → '+(r.range||r.error)+(r.yn!=null?' @Y'+r.yn:''),
      r.error?'err':'live');
    b.disabled=false; refreshMenu(); };
  return b;
}

// pixel-space V_T (5..195, top=high) -> hardware Vt[] (0..255). Approximate; the
// drawn line uses V_T directly, which is exact and read-back-able.
const vtPixToAdc=v=>Math.max(0,Math.min(255,Math.round((200-v)*255/200)));

// Single place to move the trigger level: keeps the on-screen line, the slider and
// (when send=true) the device in sync. Visual-only while dragging; the device write
// fires once on release so a drag doesn't spam the control channel.
let TRIGSLD=null;                      // the Level slider ref, set in buildTrigger()
function setTriggerLevel(v, send){
  v=Math.max(5,Math.min(195,Math.round(v)));
  MENU['V_T']=v;
  if(TRIGSLD){ TRIGSLD.rng.value=v; TRIGSLD.num.textContent=v; }
  if(LASTTRACKS) draw(LASTTRACKS);     // live redraw of the dashed trigger line
  if(send){ sendSet('V_T',v); postJSON('/api/trigger',{ch:TRIG.src,value:vtPixToAdc(v)}); }
}

// Drag the trigger level up/down with the mouse, like a bench scope. Grab anywhere
// near the dashed line; the cursor turns to a vertical-resize arrow when in range.
// The line follows the mouse every frame and the device is updated LIVE (throttled),
// so the scope's trigger tracks the drag in real time instead of lagging a step.
let DRAGGING=false;
function initCanvasDrag(){
  const c=$('#scope'); if(!c) return;
  let lastSend=0;
  const evToV=e=>{ const r=c.getBoundingClientRect();
    const cy=(e.clientY-r.top)*(c.height/r.height);   // client px -> canvas px
    return 200 - cy/(c.height/Y); };                  // canvas px -> device V (5..195)
  c.addEventListener('mousedown',e=>{
    const v=evToV(e), vt=MENU['V_T'];
    if(vt!=null && Math.abs(v-vt)<14){ DRAGGING=true; lastSend=0; e.preventDefault();
      setTriggerLevel(v,false); }});
  window.addEventListener('mousemove',e=>{
    if(DRAGGING){
      const v=evToV(e), now=performance.now(), send=now-lastSend>=90;  // throttle device writes
      if(send) lastSend=now;
      setTriggerLevel(v,send);                         // line follows every move; device ~11Hz
      return;
    }
    const r=c.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom) return;
    const vt=MENU['V_T'];
    c.style.cursor=(vt!=null && Math.abs(evToV(e)-vt)<14)?'ns-resize':'crosshair'; });
  window.addEventListener('mouseup',e=>{ if(DRAGGING){ DRAGGING=false; setTriggerLevel(evToV(e),true); }});
}

function buildTrigger(){
  const s=section('Trigger');
  const srow=document.createElement('div'); srow.className='row';
  const sl=document.createElement('label'); sl.textContent='Source'; srow.appendChild(sl);
  const ssel=document.createElement('select'); ssel.id='trigsrc';
  ['A','B'].forEach(c=>{const o=document.createElement('option');
    o.value=c;o.textContent='CH '+c;ssel.appendChild(o);});
  srow.appendChild(ssel); s.body.appendChild(srow);

  // Level drives V_T (the on-screen trigger line) and arms the source channel.
  // setTriggerLevel keeps the line, this slider and the device in lock-step, and is
  // shared with the mouse-drag handler on the canvas.
  const armLevel=v=>setTriggerLevel(v,true);
  const lv=sliderRow('Level',5,195,100,null,armLevel,{id:'c_V_T',dflt:100});
  TRIGSLD=lv;                     // expose to the canvas drag handler
  s.body.appendChild(lv.row);     // id/dflt: syncControl updates it; dbl-tap centres

  ssel.onchange=()=>{ TRIG.src=ssel.value;
    postJSON('/api/trigger',{ch:TRIG.src,value:vtPixToAdc(MENU['V_T']??100)}); };

  const h=document.createElement('div'); h.className='hint';
  h.textContent='Triggers on ONE channel. The dashed line on screen is the level; '
    +'its colour follows the source. Drag the line up/down on the scope to set it.';
  s.appendChild(h);
  return s;
}

function buildSide(){
  const side=$('#side');
  CMAP={}; META.controls.forEach(c=>CMAP[c.id]=c);

  const chA=section('Channel A','chA');
  chA.body.appendChild(menuRow('CPA')); chA.body.appendChild(menuRow('RNA'));
  YSLD.A=sliderRow('Y pos',5,195,YPOS.A,
    v=>YPOS.A=v, v=>{YPOS.A=v; postJSON('/api/position',{ch:'A',value:v});},
    {id:'c_YN_A',dflt:100});
  chA.body.appendChild(YSLD.A.row);
  chA.body.appendChild(autoscaleBtn('A'));

  const chB=section('Channel B','chB');
  chB.body.appendChild(menuRow('CPB')); chB.body.appendChild(menuRow('RNB'));
  YSLD.B=sliderRow('Y pos',5,195,YPOS.B,
    v=>YPOS.B=v, v=>{YPOS.B=v; postJSON('/api/position',{ch:'B',value:v});},
    {id:'c_YN_B',dflt:100});
  chB.body.appendChild(YSLD.B.row);
  chB.body.appendChild(autoscaleBtn('B'));

  const acq=section('Acquire');
  ['TIM','TRG','SYN','RUN'].forEach(id=>acq.body.appendChild(menuRow(id)));

  const gen=section('Generator');
  ['OUT','FRQ'].forEach(id=>gen.body.appendChild(menuRow(id)));

  const trk=section('Tracks');
  ['T3S','T4S'].forEach(id=>trk.body.appendChild(menuRow(id)));

  const met=section('Meters','wide');
  ['VM1','VM2','TM1','TM2'].forEach(id=>met.body.appendChild(menuRow(id)));

  [chA,chB,acq,buildTrigger(),gen,trk,met,buildRecorder()].forEach(s=>side.appendChild(s));
}

// ---- waveform recorder (CSV) ----------------------------------------------
let RECTIMER=null;
function buildRecorder(){
  const s=section('Recorder','wide');
  const mrow=document.createElement('div'); mrow.className='row';
  const ml=document.createElement('label'); ml.textContent='Mode'; mrow.appendChild(ml);
  const msel=document.createElement('select'); msel.id='rec_mode';
  [['manual','manual (stop)'],['duration','duration (s)'],['single','single shot']]
    .forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;msel.appendChild(o);});
  mrow.appendChild(msel); s.body.appendChild(mrow);

  const srow=document.createElement('div'); srow.className='row';
  const sl=document.createElement('label'); sl.textContent='Seconds'; srow.appendChild(sl);
  const sec=document.createElement('input'); sec.type='number'; sec.id='rec_sec';
  sec.min=1; sec.max=3600; sec.value=10; sec.style.cssText=
    'width:64px;background:#0a0e14;color:var(--ink);border:1px solid var(--line);border-radius:5px;padding:3px 5px;';
  srow.appendChild(sec); s.body.appendChild(srow);

  const br=document.createElement('div'); br.className='btnrow';
  const start=document.createElement('button'); start.id='rec_start'; start.textContent='● Rec';
  start.className='primary'; start.onclick=recStart;
  const stop=document.createElement('button'); stop.id='rec_stop'; stop.textContent='■ Stop';
  stop.disabled=true; stop.onclick=recStop;
  const save=document.createElement('button'); save.id='rec_save'; save.textContent='Save CSV';
  save.onclick=recSave;
  br.appendChild(start); br.appendChild(stop); br.appendChild(save); s.body.appendChild(br);

  const st=document.createElement('div'); st.className='hint'; st.id='rec_status';
  st.textContent='idle — capture live frames, then Save CSV (Time,CHA(V),CHB(V)).';
  s.appendChild(st);
  return s;
}
function recUI(r){
  const act=!!r.recording;
  $('#rec_start').disabled=act; $('#rec_stop').disabled=!act;
  $('#rec_status').textContent=(act?'● recording':'stopped')
    +` — ${r.frames||0} frame(s)`+(r.mode?' ['+r.mode+']':'')
    +(act&&r.elapsed?` ${r.elapsed}s`:'');
}
async function recStart(){
  const mode=$('#rec_mode').value, seconds=parseInt($('#rec_sec').value)||10;
  recUI(await postJSON('/api/record/start',{mode,seconds}));
  clearInterval(RECTIMER);
  RECTIMER=setInterval(async()=>{ const r=await getJSON('/api/record/status');
    recUI(r); if(!r.recording) clearInterval(RECTIMER); },500);
}
async function recStop(){ clearInterval(RECTIMER);
  recUI(await postJSON('/api/record/stop',{})); }
function recSave(){ const a=document.createElement('a');
  a.href='/api/record/csv'; a.download='ds213_waveform.csv'; a.click(); }

async function sendSet(item,value){
  const r=await postJSON('/api/set',{item,value});
  if(r.error){ setStatus('set '+item+': '+r.error,'err'); return; }
  MENU[item]=r.value; syncControl(item);            // reflect clamp
}

function syncControl(id){
  const v=MENU[id]; if(v==null) return;
  const el=$('#c_'+id); if(!el) return;
  if(el.tagName==='SELECT'){ el.value=v; return; }
  el.value=v; const n=$('#n_'+id); if(n) n.textContent=v;
}

async function refreshMenu(){
  const m=await getJSON('/api/menu');
  // Don't let a device read clobber an in-progress trigger drag: the device's V_T
  // hasn't caught up to the dragged value yet, so keeping the device value would
  // snap the line back and make the drag look one step behind.
  if(DRAGGING && MENU['V_T']!=null) m['V_T']=MENU['V_T'];
  MENU=m;
  Object.keys(CMAP).forEach(syncControl);
  updateRunStop();                  // keep the Run/Stop button in sync with device RUN
}

// ---- live loop ------------------------------------------------------------
function drawIntegrity(integ){
  const el=$('#integrity'); if(!integ){ el.textContent=''; return; }
  const parts=Object.entries(integ.tracks).map(([k,v])=>
    v.bad? `${k} ${v.bad} BAD` : v.flat? `${k} flat` : `${k} ${v.valid}/${v.n} ${v.lo}-${v.hi}`);
  el.textContent = (integ.ok?'✓ ':'⚠ ') + parts.join('  ·  ');
  el.style.color = integ.ok ? 'var(--ok)' : 'var(--warn)';
}

let measTick=0;
async function tick(){
  if(polling){ schedule(); return; }
  const period=parseInt($('#rate').value);
  if(period===0){ schedule(); return; }
  polling=true;
  try{
    const t=await getJSON('/api/traces'); draw(t.tracks); drawIntegrity(t.integrity);
    const c=t.conn;
    if(c && c.state==='rebooting'){
      setStatus('↻ device rebooting — reconnecting…','busy');
    } else if(c && c.state==='disconnected'){
      setStatus('⚠ device disconnected — searching…','err');
    } else {
      if(measTick++ % 3===0){ const m=await getJSON('/api/meas'); MEAS=m.meas; drawReadout(); }
      setStatus(c && c.state==='synthetic' ? '● synthetic' : '● live','live');
    }
  }catch(e){ setStatus('error: '+e,'err'); }
  finally{ polling=false; schedule(); }
}

async function autoSet(){
  const btn=$('#auto'); const old=btn.textContent;
  btn.disabled=true; btn.textContent='detecting…'; setStatus('auto-detecting…','busy');
  try{
    const r=await postJSON('/api/autoset',{src:TRIG.src});
    if(r.ok===false){ setStatus('auto: '+(r.msg||'no signal'),'err'); }
    else {
      if(r.ch){ TRIG.src=r.ch; const ss=$('#trigsrc'); if(ss) ss.value=r.ch; }
      setStatus('auto → CH'+r.ch+' '+(r.range||'')+(r.tim?' '+r.tim:'')
        +(r.frq?' '+(r.frq>=1e3?(r.frq/1e3).toFixed(1)+'kHz':r.frq.toFixed(0)+'Hz'):''),'live');
    }
    await refreshMenu();
    const m=await getJSON('/api/meas'); MEAS=m.meas; drawReadout();
  }catch(e){ setStatus('auto error: '+e,'err'); }
  finally{ btn.disabled=false; btn.textContent=old; }
}

async function grabPNG(btn, endpoint, fname, label){
  const old=btn.textContent; btn.textContent=label; btn.disabled=true;
  try{
    const r=await fetch(endpoint);
    if(!r.ok){ setStatus('screenshot: '+((await r.json()).error||r.status),'err'); return; }
    const blob=await r.blob(), url=URL.createObjectURL(blob);
    const a=document.createElement('a'); a.href=url; a.download=fname; a.click();
    URL.revokeObjectURL(url); setStatus('saved '+fname,'live');
  }catch(e){ setStatus('screenshot error: '+e,'err'); }
  finally{ btn.textContent=old; btn.disabled=false; }
}
const saveDevicePNG = ()=>grabPNG($('#shot'),'/api/screenshot','ds213_device.png','rendering…');
const saveRealLCD   = ()=>grabPNG($('#lcd'),'/api/devscreen','ds213_lcd.png','grabbing ~7s…');

// Generic blocking on-device action button: POST endpoint, narrate result, refresh.
async function fwAction(btn, endpoint, busy, body){
  const old=btn.textContent; btn.disabled=true; btn.textContent=busy;
  setStatus(busy,'busy');
  try{
    const r=await postJSON(endpoint, body||{});
    if(r.ok===false){ setStatus((r.msg||r.error||'failed'),'err'); }
    else { setStatus(r.msg||r.ascii||r.text||'ok','live'); }
    await refreshMenu();
    try{ const m=await getJSON('/api/meas'); MEAS=m.meas; drawReadout(); }catch(e){}
    return r;
  }catch(e){ setStatus('error: '+e,'err'); }
  finally{ btn.disabled=false; btn.textContent=old; }
}
const fwAutoSet = ()=>fwAction($('#fwauto'),'/api/fw_autoset','FW auto…');
const fwZero    = ()=>fwAction($('#zero'),'/api/zero','zeroing…');
const fwCal     = ()=>fwAction($('#cal'),'/api/calibrate','calibrating ~15s…');
const fwReboot  = ()=>fwAction($('#reboot'),'/api/reboot','rebooting…');
// ---- protocol decode: single capture + continuous stream ------------------
let DSTREAM=false, DSTIMER=null, DEMPTY=0;
function dparams(){ return {proto:$('#dproto').value, baud:$('#dbaud').value, src:$('#dsrc').value}; }
function appendDecode(r,p){
  const meta=$('#decodemeta'), out=$('#decodeout');
  const tag = p.proto==='UART' ? `CH${p.src} @${r.baud||p.baud} 8N1` : p.proto;
  meta.textContent = `${tag} — last ${(r.bytes||[]).length}B`;
  if(r.bytes && r.bytes.length){
    DEMPTY=0;
    const ts=new Date().toLocaleTimeString();
    out.textContent += `[${ts}] ${r.ascii||''}\n          ${r.hex||''}\n`;
    if(out.textContent.length>20000) out.textContent=out.textContent.slice(-16000);
    out.scrollTop=out.scrollHeight;          // keep the newest line in view
  } else { DEMPTY++; }
}
async function decodeOnce(announce){
  const p=dparams();
  let r; try{ r=await postJSON('/api/decode',{proto:p.proto,baud:p.baud,src:p.src}); }
  catch(e){ if(announce) setStatus('decode error: '+e,'err'); return null; }
  if(!r || r.ok===false){ if(announce) setStatus('decode: '+((r&&(r.msg||r.error))||'failed'),'err'); return r; }
  appendDecode(r,p);
  if(announce) setStatus('decode '+p.proto+': '+((r.bytes||[]).length?(r.ascii||''):'(idle window — try stream)'),'live');
  return r;
}
function setStream(on){
  DSTREAM=on; DEMPTY=0;
  const b=$('#dstream'); if(b){ b.textContent=on?'■ stop':'▶ stream'; b.classList.toggle('primary',on); }
  if(on) streamTick(); else if(DSTIMER){ clearTimeout(DSTIMER); DSTIMER=null; }
}
async function streamTick(){
  if(!DSTREAM) return;
  await decodeOnce(false);
  if(DEMPTY && DEMPTY%25===0) setStatus('decode streaming — no bytes yet (check source line / baud)','busy');
  if(DSTREAM) DSTIMER=setTimeout(streamTick, 120);   // ~8 captures/s, accumulating
}
// the header 'decode' button = one capture; the panel has once + stream.
async function fwDecode(){ await decodeOnce(true); }

// ---- run / pause acquisition (RUN: SMPL=run, HOLD=hold) -------------------
function updateRunStop(){
  const b=$('#runstop'); if(!b) return;
  const running = MENU['RUN']===1;
  b.textContent = running ? '⏸ pause' : '▶ run';
  b.classList.toggle('primary', !running);   // green 'run' when currently paused
}
async function toggleRunStop(){
  const nv = MENU['RUN']===1 ? 0 : 1;         // SMPL<->HOLD
  MENU['RUN']=nv; updateRunStop();
  await postJSON('/api/set',{item:'RUN',value:nv});
  setStatus(nv?'running':'paused (HOLD)', nv?'live':'busy');
}
let timer=null;
function schedule(){ clearTimeout(timer);
  const p=parseInt($('#rate').value)||500; timer=setTimeout(tick,p); }

async function init(){
  META=await getJSON('/api/meta');
  $('#backend').textContent=META.backend;
  buildSide();
  $('#auto').onclick=autoSet;
  $('#fwauto').onclick=fwAutoSet;
  $('#zero').onclick=fwZero;
  $('#cal').onclick=fwCal;
  $('#decode').onclick=fwDecode;
  $('#reboot').onclick=fwReboot;
  $('#shot').onclick=saveDevicePNG;
  $('#lcd').onclick=saveRealLCD;
  $('#decodeclear').onclick=()=>{ $('#decodeout').textContent=''; };
  $('#donce').onclick=()=>decodeOnce(true);
  $('#dstream').onclick=()=>setStream(!DSTREAM);
  $('#dsrc').value='A';
  $('#runstop').onclick=toggleRunStop;
  initCanvasDrag();                 // mouse-drag the trigger level on the canvas
  await refreshMenu();
  updateRunStop();
  drawReadout();
  tick();
}
init();
</script>
</body></html>
"""


def main():
    ap = argparse.ArgumentParser(description="DS213 scope live web GUI (stdlib only)")
    ap.add_argument("--synthetic", action="store_true", help="no hardware: fake signal")
    ap.add_argument("--dev", help="block device (default: auto-find)")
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
