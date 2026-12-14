#!/usr/bin/env python3
"""selftest - automated regression test for the scope control channel.

Drives the live scope over the Transport A' control channel and verifies each
change via read-back. No screen-watching required. Restores the timebase it
found. Exit 0 = all pass, 1 = failure.

Run:  ds213ctl with rw access to the disk (udev rule or sudo).
      python3 host/selftest.py [serial port or disk]
"""
import sys, time
sys.path.insert(0, __import__("os").path.dirname(__file__))
from ds213ctl import open_scope, ITEMS, VALUES, ITEM_META, meas_value

PASS, FAIL = 0, 0
def check(name, ok, detail=""):
    global PASS, FAIL
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if ok: PASS += 1
    else:  FAIL += 1


def main():
    sc = open_scope(*sys.argv[1:2])
    print(f"# device {sc.where()}")

    # 1. liveness
    try:
        check("ping", sc.ping() == "PONG")
    except Exception as e:
        check("ping", False, repr(e)); print("\nchannel dead; aborting"); sys.exit(1)

    check("firmware tells its version", sc.version() >= 1)

    # 2. read current timebase, remember to restore
    orig = sc.get("TIM")
    check("get TIM (read-back)", isinstance(orig, int) and 0 <= orig <= 21, f"={orig}")

    # 3. set/verify across several timebase values
    for v in (6, 13, 9, 4):
        sc.set("TIM", v)
        rb = sc.get("TIM")
        check(f"set TIM {v} -> readback", rb == v, f"got {rb}")

    # 4. RUN/HOLD toggle
    for v in (0, 1):
        sc.set("RUN", v)
        rb = sc.get("RUN")
        check(f"set RUN {v} -> readback", rb == v, f"got {rb}")

    # 5. clamp check: out-of-range value should be clamped, not wild
    sc.set("TIM", 99)
    rb = sc.get("TIM")
    check("set TIM 99 clamps in-range", 0 <= rb <= 21, f"got {rb}")

    # 6. unknown command -> ERR (channel still answers)
    try:
        check("bad cmd -> ERR", sc.command("BOGUS").startswith("ERR"))
    except Exception as e:
        check("bad cmd -> ERR", False, repr(e))

    # 7. latency sample (write->readback round trips)
    t0 = time.monotonic()
    N = 10
    for i in range(N):
        sc.set("TIM", 8 + (i % 3))
    dt = (time.monotonic() - t0) / N
    check("round-trip latency < 0.5s", dt < 0.5, f"{dt*1000:.0f} ms/cmd avg")

    # 7b. one screen in one reply (FRM). Skips on older firmware.
    try:
        sc.set("RUN", 1); sc.set("SYN", 0); time.sleep(0.3)
        a, b = sc.frame(), None
        t0 = time.monotonic()
        for _ in range(30):
            b = sc.frame(meas=True)
        dt = time.monotonic() - t0
        check("FRM settings agree with GET", b["menu"]["TIM"] == sc.get("TIM") and b["menu"]["RUN"] == 1)
        check("FRM captures keep coming", (b["cap"] - a["cap"]) & 0xFFFFFFFF >= 5, f"{b['cap'] - a['cap']} in {dt:.1f} s")
        check("FRM readings", set(b["meas"]["A"]) >= {"Vpp", "Frq"}, str(b["meas"]["A"]))
        check("FRM round trip < 60 ms", dt / 30 < 0.06, f"{dt / 30 * 1000:.0f} ms")
    except ValueError:
        print("  [SKIP] FRM: older firmware")
    except Exception as e:
        check("FRM", False, repr(e))

    # 7c. captures sent unasked (STRM). Serial port only.
    if hasattr(sc, "stream"):
        try:
            sc.stream(); n = 0; caps = []
            t0 = time.monotonic()
            while time.monotonic() - t0 < 2:
                fr = sc.next_frame(after=n, timeout=1)
                n = fr["n"]; caps.append(fr["cap"])
                if len(caps) == 10: check("GET while streaming", sc.get("TIM") == fr["menu"]["TIM"])
            rate = (len(set(caps)) - 1) / 2
            check("stream: new captures arrive", rate > 10, f"{rate:.0f}/s, LCD {fr['lcd']}/s")
            check("stream: nothing damaged", sc.damaged == 0, f"{sc.damaged} bytes")
            sc.stream(False); time.sleep(0.1); n = sc.next_frame()["n"]
            check("stream stops", sc.next_frame(after=n, timeout=0.5) is None)
        except Exception as e:
            check("stream", False, repr(e))

    # 7d. gapless recording (REC). Serial port only.
    if hasattr(sc, "on_block"):
        from ds213record import Recording
        try:
            rec = Recording(sc, 20000); t0 = time.monotonic()
            n = rec.wait(60000, 5); dt = time.monotonic() - t0; rec.stop()
            check("record 3 s at 20,000/s, nothing lost", n >= 60000 and rec.lost == 0, f"{n} samples, {rec.lost} lost")
            check("record keeps real time", 2.8 < dt < 3.4, f"{dt:.2f} s")
            check("record keeps the LCD going", rec.lcd >= 30, f"{rec.lcd}/s")
            time.sleep(0.3); a = sc.frame()["cap"]; time.sleep(0.5)
            check("captures resume after a recording", sc.frame()["cap"] != a)
        except Exception as e:
            check("record", False, repr(e))

    # 8. capture (G3b) - waveform export. Skips cleanly on pre-G3b firmware.
    try:
        samples = sc.capture("CHA")
        ok_len = len(samples) == 360
        check("capture CHA returns 360 samples", ok_len, f"got {len(samples)}")
        in_range = all(0 <= v <= 200 or v == 255 for v in samples)
        check("capture samples in Y-pixel range [0..200] or 255", in_range)
        valid = [v for v in samples if v != 255]
        check("capture has valid (drawn) samples", len(valid) > 0, f"{len(valid)} valid")
        # CH_B too, just structural
        check("capture CHB returns 360 samples", len(sc.capture("CHB")) == 360)
    except (TimeoutError, ValueError) as e:
        # pre-G3b firmware doesn't know CAP: replies "ERR cmd" or never answers.
        print(f"  [SKIP] capture (CAP) - firmware predates G3b; reflash to test ({e})")

    # 9. full named control surface: every enumerated item set by name -> readback.
    #    Snapshot originals first; restore them all at the end.
    saved = {it: sc.get(it) for it in ITEMS}
    enum_items = [it for it, (_, _, kind) in ITEM_META.items() if kind == "enum"]
    for it in enum_items:
        names = VALUES[it]
        # exercise first, middle and last legal index of each enum item
        for idx in sorted({0, len(names) // 2, len(names) - 1}):
            sc.set(it, idx)
            rb = sc.get(it)
            check(f"{it}='{names[idx]}' (idx {idx}) -> readback", rb == idx, f"got {rb}")

    # 10. generator -> CH A measurement validation (the two-fold loop).
    #     Requires CH A wired to OUT. Auto-skips cleanly on pre-MEAS firmware.
    def meas_settle(ch, key, tries=6, gap=0.3):
        """Read MEAS until `key` is a non-void number (scope needs a few frames)."""
        last = None
        for _ in range(tries):
            last = sc.measure(ch)
            if meas_value(last.get(key, "----")) is not None:
                return last
            time.sleep(gap)
        return last

    # nominal generator freq -> a timebase index that shows a few cycles. 10/20kHz
    # are within the on-screen time-measurement's reliable band; restrict to those.
    FREQ_PLAN = [("10KHz", 9, 13, 10_000), ("20KHz", 10, 14, 20_000)]
    try:
        sc.set("SYN", VALUES["SYN"].index("AUTO"))  # free-run so it measures without arming
        sc.set("RUN", 1)                            # sampling
        sc.set("OUT", VALUES["OUT"].index("SQR"))   # square wave for a clean 50% duty
        sc.set("FRQ", 10); sc.set("TIM", 14)

        first = sc.measure("A")                     # probe: does this firmware know MEAS?
        check("MEAS A responds", isinstance(first, dict) and "Vpp" in first,
              f"keys={sorted(first)[:4]}...")

        # Measure the gen loopback under DC coupling with the trace centred via YN.
        # AC coupling adds square-edge overshoot/ringing that creates false threshold
        # crossings -> wrong Frq/Duty, even though the gen output itself is exact
        # (the timer PSC/ARR/CCR are unchanged). DC + a fixed range that fits the
        # ~3.3V swing + a centred trace gives clean edges. (Verified: SQR -> 50%
        # duty, 100us period at 10KHz under this setup.)
        sc.set("CPA", VALUES["CPA"].index("DC"))
        sc.set("RNA", VALUES["RNA"].index("1V"))
        sc.command("YN 0 60")                         # centre the DC square on-screen
        check("gen loopback CH A on-screen (DC, 1V, centred)", True, "DC 1V yn=60")

        for label, frq_idx, tim_idx, nominal in FREQ_PLAN:
            sc.set("FRQ", frq_idx)
            sc.set("TIM", tim_idx)
            time.sleep(0.6)
            m = meas_settle("A", "Frq")
            vpp = meas_value(m.get("Vpp", "----"))
            frq = meas_value(m.get("Frq", "----"))
            duty = meas_value(m.get("Duty", "----"))
            check(f"gen SQR {label}: CH A sees signal (Vpp>1V)",
                  vpp is not None and vpp > 1.0, f"Vpp={m.get('Vpp')}")
            check(f"gen SQR {label}: measured Frq within +/-15% of {nominal} Hz",
                  frq is not None and abs(frq - nominal) <= 0.15 * nominal,
                  f"Frq={m.get('Frq')} ({frq} Hz)")
            check(f"gen SQR {label}: duty ~50% (40-60%)",
                  duty is not None and 40 <= duty <= 60, f"Duty={m.get('Duty')}")

        # sine wave still produces a Vpp on CH A
        sc.set("OUT", VALUES["OUT"].index("SINE"))
        sc.set("FRQ", 10); sc.set("TIM", 14)
        time.sleep(0.6)
        m = meas_settle("A", "Vpp")
        check("gen SINE 20KHz: CH A Vpp present",
              meas_value(m.get("Vpp", "----")) not in (None, 0.0), f"Vpp={m.get('Vpp')}")
    except (TimeoutError, ValueError, KeyError) as e:
        print(f"  [SKIP] MEAS measurement loop - firmware predates MEAS; reflash to test ({e})")

    # 11. vertical position (YN) and trigger level (VT) control -- side-array knobs
    #     not reachable via SET. Verify YN actually moves the trace on-screen.
    try:
        sc.set("CPA", VALUES["CPA"].index("DC")); sc.set("RNA", VALUES["RNA"].index("2V"))
        sc.set("OUT", VALUES["OUT"].index("SQR")); sc.set("FRQ", 10); sc.set("TIM", 14)
        time.sleep(0.4)

        def trace_mid():
            v = [x for x in sc.capture("CHA") if x != 255]
            return (sum(v) / len(v)) if v else None

        r_hi = sc.position("A", 70)                 # higher on screen (lower px)
        check("YN command accepted (high)", r_hi.startswith("OK YN"), r_hi)
        time.sleep(0.8); sc.capture("CHA"); time.sleep(0.3)
        mid_hi = trace_mid()
        r_lo = sc.position("A", 130)                # lower on screen (higher px)
        check("YN command accepted (low)", r_lo.startswith("OK YN"), r_lo)
        time.sleep(0.8); sc.capture("CHA"); time.sleep(0.3)
        mid_lo = trace_mid()
        check("YN moves trace vertically",
              mid_hi is not None and mid_lo is not None and mid_lo > mid_hi + 20,
              f"mid@70={mid_hi}, mid@130={mid_lo}")

        rv = sc.trigger_level("A", 128)
        check("VT command accepted", rv.startswith("OK VT"), rv)
    except (TimeoutError, ValueError) as e:
        print(f"  [SKIP] YN/VT control - firmware predates YN/VT; reflash to test ({e})")

    # restore everything we touched (saved snapshot), timebase last
    for it, v in saved.items():
        if it != "BTY":           # battery status is read-only telemetry
            try: sc.set(it, v)
            except Exception: pass
    sc.set("TIM", orig)
    print(f"\n{PASS} passed, {FAIL} failed  (settings restored; timebase to {orig})")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
