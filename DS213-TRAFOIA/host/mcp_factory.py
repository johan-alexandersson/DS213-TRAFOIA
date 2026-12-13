#!/usr/bin/env python3
"""MCP server exposing the DS213 *scope* firmware to LLMs.

This targets the working **scope** firmware line: the Miniware OEM scope built
from source + an added command/response control channel over a reserved USB-disk sector.

It wraps the `Scope` class from `ds213ctl.py`, which talks to the live device over its
USB mass-storage disk by reading/writing a reserved sector (no special RPC, no extra USB
descriptor). That means the host needs **read/write access to the scope block device**
(typically /dev/sdb): install the udev rule `host/99-ds213.rules`, or run with sudo.

The device is a single shared resource accessed via raw block I/O, so each tool below
opens the scope afresh (`open_scope()`) per call and does not hold the device open between calls.
The no-device / permission-denied case is reported as an error payload rather than crashing.

Tools (each opens the scope afresh and reports errors as a payload):
  scope_ping              -- liveness check (expects "PONG")
  scope_list_items        -- dump ITEMS / VALUES / META so the LLM knows what it can drive
  scope_get               -- read one menu item (by name, e.g. "TIM", or index)
  scope_set               -- set one menu item (accepts value names too, e.g. TIM=1mS;
                             CPA/CPB "AC10"/"DC10" engage the x10 probe)
  scope_measure           -- a channel's on-screen auto-measurements (Vpp/Frq/Duty/...)
  scope_autoscale         -- put a channel's trace on-screen so measurements are valid
  scope_set_position      -- vertical position Yn[ch] (side-array knob, not a menu item)
  scope_set_trigger       -- trigger level Vt[ch] + select that channel as the source
  scope_capture           -- one on-screen waveform track (360 px samples) + stats
  scope_capture_all       -- all 4 tracks in ONE round-trip (CAPA firmware)
  scope_screenshot        -- device-faithful PNG rebuilt from trace+menu+measurements
  scope_device_screenshot -- TRUE LCD-GRAM screenshot (SROW firmware; slow ~7 s)
  scope_decode            -- headless UART/SPI/I2C protocol decode over USB (DDEC firmware;
                             trigger-aligned + auto-timebase; device must be off the modal)
  scope_autoset           -- one-button AUTO SET: auto V/div + time/div + centre + trigger
  scope_zero              -- zero all traces + cursors to screen centre
  scope_reboot            -- warm-reboot the app (RST; into APP, not DFU)
  scope_decode_log        -- last protocol decode as a text log (DLOG firmware)
  scope_term_buffer       -- decode shell-terminal text over USB (TBUF firmware)
  scope_get_diff/set_diff -- read/trim a per-range zero-offset coeff (GDIF/SDIF firmware)

A typical LLM flow on an unknown signal: scope_list_items -> scope_autoscale("A")
-> scope_measure("A"). For a x10 probe, scope_set("CPA","AC10") first.

Run:  python3 DS213-TRAFOIA/host/mcp_factory.py
"""

from __future__ import annotations

import os
import sys
import threading
from contextlib import contextmanager
from typing import Union

# Allow importing ds213ctl.py from this same directory regardless of cwd.
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from ds213ctl import open_scope, ITEMS, VALUES, ITEM_META, meas_value  # noqa: E402

from mcp.server.fastmcp import FastMCP  # noqa: E402

mcp = FastMCP("ds213_factory")

# Raw block I/O to one shared device -> serialize all access.
_device_lock = threading.Lock()


@contextmanager
def device():
    """Serialized, fresh `Scope` per call.

    Raises SystemExit (no device / wrong disk / no rw permission) or other exceptions,
    which callers convert to an error payload via `_err`.
    """
    with _device_lock:
        scope = open_scope()
        try:
            yield scope
        finally:
            scope.close()


def _err(exc: Exception) -> dict:
    """Uniform error payload. Adds a hint for the common permission failure."""
    msg = str(exc) or exc.__class__.__name__
    out = {"ok": False, "error": msg}
    if isinstance(exc, PermissionError) or "Permission" in msg:
        out["hint"] = ('firmware without the serial port: need rw on the scope disk -- on macOS run: '
                       'sudo chown "$USER" /dev/rdiskN (again after each replug)'
                       if sys.platform == "darwin" else
                       "need rw on the scope block device -- install host/99-ds213.rules "
                       "or run with sudo")
    return out


def _resolve_value(item: str, value: Union[str, int]) -> int:
    """Map a value name (e.g. '1mS' for TIM) to its index, like ds213ctl's CLI does."""
    names = VALUES.get(item.upper())
    sval = str(value)
    if names and not sval.lstrip("-").isdigit():
        up = [n.upper() for n in names]
        if sval.upper() not in up:
            raise ValueError(f"unknown value {value!r} for {item} "
                             f"(valid: {', '.join(names)})")
        return up.index(sval.upper())
    return int(value)


# ----------------------------------------------------------------------------- tools

@mcp.tool()
def scope_ping() -> dict:
    """Liveness check: round-trips PING -> PONG over the control channel."""
    try:
        with device() as s:
            return {"ok": True, "response": s.ping()}
    except Exception as exc:  # noqa: BLE001 - report any device/permission failure
        return _err(exc)


@mcp.tool()
def scope_calibrate() -> dict:
    """Run the scope's zero-offset auto-calibration (the factory Correction() routine).

    Recomputes the per-range vertical offset (Diff[]) and slope (Slope[]) coefficients
    so the trace baseline no longer jumps when the V/div range is changed. Use this when
    a channel's zero level drifts across V/div settings with no signal applied.

    BLOCKING on the device (~15 s; the scope shows "Correction...."). Leave the inputs
    open or grounded first -- the routine assumes no applied signal. Needs the CAL
    firmware; older builds answer "ERR cmd".
    """
    try:
        with device() as s:
            return {"ok": True, "response": s.calibrate()}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_get(item: str) -> dict:
    """Read one scope menu item.

    `item` is a name from ITEMS (e.g. "TIM" for timebase, "OUT" for generator output)
    or a numeric index. Returns the raw integer value, plus the human label when the
    item has named values (see scope_list_items / VALUES).
    """
    try:
        with device() as s:
            val = s.get(item)
        out = {"ok": True, "item": item, "value": val}
        names = VALUES.get(str(item).upper())
        if names and 0 <= val < len(names):
            out["label"] = names[val]
        return out
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_set(item: str, value: Union[str, int]) -> dict:
    """Set one scope menu item.

    `item` is a name from ITEMS (or an index). `value` may be a raw integer or, for
    items with named values (e.g. TIM, SYN, OUT, RUN -- see VALUES), the value *name*
    such as "1mS" or "SINE". Returns the device's response text.

    Probe attenuation lives on the coupling item: CPA/CPB take "HIDE"/"DC"/"AC" (x1)
    and "DC10"/"AC10" (x10 probe). At x10 the device shows the true input -- its V/div
    label and every measurement (incl. scope_measure) scale x10; the analog calibration
    is unchanged.
    """
    try:
        item_name = str(item)
        resolved = _resolve_value(item_name, value)
        with device() as s:
            resp = s.set(item, resolved)
        return {"ok": True, "item": item, "value": resolved, "response": resp}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_capture(trk: int = 0) -> dict:
    """Capture one on-screen waveform track and return the samples + simple stats.

    `trk` selects the track: 0=CH_A, 1=CH_B, 2=TRCK3, 3=TRCK4. Returns 360 ints, each
    an on-screen Y-pixel value 0..200 (255 = no data for that column). Stats cover only
    the valid (non-255) samples: min, max, and `non_flat` (True if the trace varies).
    """
    try:
        with device() as s:
            samples = s.capture(trk)
        valid = [v for v in samples if v != 255]
        if valid:
            vmin, vmax = min(valid), max(valid)
            stats = {"min": vmin, "max": vmax, "non_flat": vmin != vmax,
                     "valid_count": len(valid)}
        else:
            stats = {"min": None, "max": None, "non_flat": False, "valid_count": 0}
        return {"ok": True, "trk": trk, "samples": samples, "stats": stats}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_capture_all() -> dict:
    """Capture ALL FOUR on-screen tracks in one round-trip (~4x faster than four
    scope_capture calls) -- the efficient way to grab the whole screen.

    Returns {"CHA":[...],"CHB":[...],"TRK3":[...],"TRK4":[...]}, each 360 ints (on-screen
    Y-pixel 0..200, 255 = no data), plus per-track stats (min/max/non_flat/valid_count).
    Needs the CAPA firmware; older firmware errors here -- fall back to scope_capture.
    """
    try:
        with device() as s:
            tracks = s.capture_all()
        stats = {}
        for nm, samples in tracks.items():
            valid = [v for v in samples if v != 255]
            stats[nm] = ({"min": min(valid), "max": max(valid),
                          "non_flat": min(valid) != max(valid), "valid_count": len(valid)}
                         if valid else
                         {"min": None, "max": None, "non_flat": False, "valid_count": 0})
        return {"ok": True, "tracks": tracks, "stats": stats}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_measure(ch: Union[str, int] = 0) -> dict:
    """Read a channel's on-screen auto-measurements (the scope's own numbers).

    `ch` is 0/"A" (Channel A) or 1/"B" (Channel B). Returns the measurements the
    device computes and displays: Vpp, Vmax, Vmin, Vavg, Vrms (voltages) and Frq,
    Cyc (cycle), Duty, TwH, TwL (timing). Each is a display string like "2.04V" /
    "19.9KHz" / "49%"; "----" means no measurable signal. `values_si` gives the same
    measurements as numbers in SI base units (volts / hertz / seconds / percent) for
    easy comparison -- e.g. to validate Channel A against the built-in generator.
    """
    try:
        with device() as s:
            meas = s.measure(ch)
        return {"ok": True, "ch": ch, "measurements": meas,
                "values_si": {k: meas_value(v) for k, v in meas.items()}}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_autoscale(ch: Union[str, int] = 0, coupling: str = "AC") -> dict:
    """Put a channel's trace fully on-screen so its measurements are valid.

    The auto-measurements (Vmin/Vrms/Frq/Cyc/Duty) only read correctly when the
    whole waveform is within the visible band; a clipped trace returns the '----'
    overflow marker. Call this before scope_measure on an unknown signal. `coupling`
    "AC" centres the trace (recommended); "DC" preserves the DC level. Returns the
    chosen V/div range.
    """
    try:
        with device() as s:
            rng = s.autoscale(ch, coupling=coupling)
        return {"ok": True, "ch": ch, "coupling": coupling.upper(), "range": rng}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_set_position(ch: Union[str, int], val: int) -> dict:
    """Set a track's vertical position Yn[ch] (5..195 px). ch: 0/"A" or 1/"B".

    This knob lives in the firmware's Yn[] array, not a menu item, so it is not
    reachable via scope_set -- it is how you move a trace up/down on-screen, e.g. to
    centre a DC-coupled square so its top and bottom are both visible (and therefore
    measurable). Lower px = higher on screen.
    """
    try:
        with device() as s:
            resp = s.position(ch, val)
        return {"ok": True, "ch": ch, "val": val, "response": resp}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_set_trigger(ch: Union[str, int], val: int) -> dict:
    """Set a track's trigger level Vt[ch] (0..255). ch: 0/"A" or 1/"B".

    Also a side-array knob (not a menu item). Pair with scope_set("TRG", ...) for the
    edge/pulse type and scope_set("SYN", "NORM"/"AUTO") for the sync mode to get a
    stable, locked waveform display.
    """
    try:
        with device() as s:
            resp = s.trigger_level(ch, val)
        return {"ok": True, "ch": ch, "val": val, "response": resp}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_screenshot(path: str = "ds213_screenshot.png") -> dict:
    """Render a device-faithful PNG of the current scope view and save it to `path`.

    The DS213 has no readable framebuffer, so this rebuilds the view from readable
    data: the on-screen pixel traces of every enabled track (exactly what the device
    draws), the live menu state, and the per-channel auto-measurements. Useful as a
    visual validation artifact. Returns the path, image size and what was captured.
    """
    try:
        import screenshot as shot  # local module, PIL-only
        with device() as s:
            snap = s.snapshot()
        size = shot.render(snap, path)
        return {"ok": True, "path": path, "size": list(size),
                "tracks": list(snap["tracks"]), "measured": list(snap["meas"]),
                "settings": snap["labels"]}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_device_screenshot(path: str = "ds213_device_screen.png") -> dict:
    """Grab a TRUE screenshot of the physical LCD (graticule, traces, menu text, the
    lot) by reading the panel's GRAM back over USB, and save it to `path`.

    Unlike scope_screenshot (which rebuilds the view from trace+menu data), this is the
    actual framebuffer. It is slow (~7 s; many small USB round-trips) and needs the SROW
    firmware -- older firmware errors here, in which case use scope_screenshot.
    """
    try:
        import screenshot as shot  # local module, PIL-only
        with device() as s:
            rows = s.device_screen()
        if not rows:
            return {"ok": False, "error": "no GRAM rows (needs SROW firmware / live LCD)"}
        size = shot.save_device_png(rows, path)
        return {"ok": True, "path": path, "size": list(size)}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_list_items() -> dict:
    """List the controllable surface: ITEMS (name->index), VALUES (named choices),
    and META (per-item min/max and kind: "enum" uses VALUES, "num" is a raw integer).

    Use this to discover what scope_get / scope_set can drive and which value names are
    accepted (e.g. TIM accepts "1mS", OUT accepts "SINE"/"SQR", CPA/CPB accept
    "DC"/"AC" and "DC10"/"AC10" for a x10 probe).
    """
    meta = {k: {"min": lo, "max": hi, "kind": kind}
            for k, (lo, hi, kind) in ITEM_META.items()}
    return {"ok": True, "items": ITEMS, "values": VALUES, "meta": meta}


@mcp.tool()
def scope_decode(protocol: str = "UART", baud: str = "9600",
                 source: str = "A", repeat: int = 1) -> dict:
    """Run the on-device protocol decoder HEADLESSLY over USB and return the bytes.

    Same trigger-aligned + auto-timebase engine as the front-panel decode screen
    (hold K3), but driven remotely so no button presses are needed -- lets you "jump
    into" the decoder, pick a protocol/rate, and read the decoded traffic.

    protocol: "UART" | "SPI" | "I2C".
    baud:     a standard UART rate "9600" (default)/"19200"/"38400"/"57600"/
              "115200", or "AUTO" (scan + lock by framing). AUTO only frames
              reliably up to 19200 at the fixed UART timebase, so prefer naming the
              rate when you know it. Ignored for SPI/I2C.
    source:   UART line "A"|"B"|"C"|"D" (A/B are analog inputs thresholded to logic;
              C/D are native digital). Default "A".
    repeat:   number of fresh captures to take (default 1); each is one acquisition.

    Wiring: drive the UART TX into the chosen input (default CH A), common ground.
    The decoder auto-sets coupling-independent logic thresholds and the capture
    timebase for the rate, so you do NOT need to set the scope time/div by hand.

    Returns {ok, captures:[{baud, hex, ascii, text, bytes}]}. An empty capture
    (n=0) means the window landed in an idle gap -- just take more (raise repeat).

    IMPORTANT: the device must be on the NORMAL scope screen. The on-device decode
    MODAL (entered by holding K3) freezes the USB control channel, so exit it (tap
    K2) before calling this. Needs the DDEC firmware.
    """
    try:
        with device() as s:
            caps = [s.decode(protocol, baud, source) for _ in range(max(1, repeat))]
            return {"ok": True, "captures": caps}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_autoset() -> dict:
    """Run the scope's one-button AUTO SET (the on-device routine, same as a front-panel
    Run/K1 long-press) and let the firmware frame the signal for you.

    It finds the live channel(s), picks the FINEST V/div whose full swing still fits
    on-screen without clipping, centres each trace vertically (moves it down/up so no
    edge is cut off), auto-picks the timebase so a few cycles are visible, and arms a
    mid-trace rising trigger on the strongest channel. Use this as the first move on an
    unknown signal instead of hand-tuning RNA/RNB/TIM/position/trigger.

    BLOCKING on the device (a few seconds; the scope shows "AUTO..."). Needs the AUTO
    firmware; older builds answer "ERR cmd". Returns the raw "OK AUTO" reply.
    """
    try:
        with device() as s:
            return {"ok": True, "response": s.autoset()}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_zero() -> dict:
    """Zero the display: move all four traces and the V/T cursors back to screen centre
    (the front-panel Menu/K2 long-press). A clean baseline to start from. Needs the ZERO
    firmware. Returns "OK ZERO".
    """
    try:
        with device() as s:
            return {"ok": True, "response": s.zero()}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_reboot() -> dict:
    """Warm-reboot the scope app (RST -> NVIC system reset). Persists settings first and
    reboots into the APP (NOT DFU -- the bootloader gates DFU on a physical button at
    power-on, so DFU cannot be entered from software). Fire-and-forget: the device resets
    before replying, so call scope_ping after ~3 s to confirm it is back.
    """
    try:
        with device() as s:
            return {"ok": True, "response": s.reboot()}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_decode_log() -> dict:
    """Fetch the LAST on-device protocol decode (UART/SPI/I2C) as a text log.

    Run a decode first -- either the front-panel decoder (hold K3) or scope_decode -- then
    this pulls the kept byte store back as a formatted text log (header + ASCII line +
    tagged hex line). The device has no filesystem, so the log rides the control channel
    and you save it host-side. Needs the DLOG firmware. Returns {ok, log}.
    """
    try:
        with device() as s:
            return {"ok": True, "log": s.decode_log()}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_term_buffer() -> dict:
    """Fetch the decode SHELL terminal's accumulated text (the green console) over USB.

    It persists after the on-device decode modal exits, so this returns exactly what the
    terminal displayed -- the decoded lines + spacing -- without a pixel screenshot. Run
    the decoder in shell view first. Needs the TBUF firmware. Returns {ok, text}.
    """
    try:
        with device() as s:
            return {"ok": True, "text": s.term_buffer()}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_get_diff(ch: Union[str, int], rng: int) -> dict:
    """Read Diff[ch][range], a channel's per-range zero-offset calibration coefficient.

    ch: 0/"A" or 1/"B". rng: 0..9 (10mV,20mV,50mV,0.1V,0.2V,0.5V,1V,2V,5V,10V). Diagnostic
    for baseline-drift issues -- pair with scope_calibrate (auto) or scope_set_diff (manual
    trim). Needs the GDIF firmware. Returns {ok, ch, range, diff}.
    """
    try:
        with device() as s:
            return {"ok": True, "ch": ch, "range": rng, "diff": s.get_diff(ch, rng)}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def scope_set_diff(ch: Union[str, int], rng: int, val: int) -> dict:
    """Set Diff[ch][range]=val (0..1023) and apply it live -- a manual per-range baseline
    offset trim with more authority than the on-device CAL knob.

    ch: 0/"A" or 1/"B". rng: 0..9 (10mV..10V). Use when one V/div range's zero sits off
    centre with no signal applied; prefer scope_calibrate to recompute all ranges at once.
    Persist with a device menu save / AutoSave. Needs the SDIF firmware. Returns the reply.
    """
    try:
        with device() as s:
            return {"ok": True, "ch": ch, "range": rng, "val": val,
                    "response": s.set_diff(ch, rng, val)}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


if __name__ == "__main__":
    mcp.run()
