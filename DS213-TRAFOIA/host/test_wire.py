#!/usr/bin/env python3
"""test_wire - device-free unit test of the control-channel wire format.

Builds response sectors byte-for-byte the way Program/APP/Control.c does, then
runs the host parser over them. This pins the host<->firmware contract WITHOUT a
device or a reflash, so the CAP (G3b) parsing is verified before hardware is
available. Run:  python3 host/test_wire.py   (exit 0 = all pass).
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from ds213ctl import (RSP_MAGIC, CAP_OFF, CAP_LEN, NODATA, parse_cap_response,
                      parse_meas_response, meas_value)

BS = 512
PASS = FAIL = 0
def check(name, ok, detail=""):
    global PASS, FAIL
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    PASS += ok; FAIL += (not ok)


def build_rsp_sector(seq, text, payload=b""):
    """Mirror Control.c ControlDiskRead: magic+seq+ASCII@12, CAP payload@128."""
    sec = bytearray(BS)
    sec[0:8] = RSP_MAGIC
    sec[8:12] = seq.to_bytes(4, "little")
    t = text.encode()
    sec[12:12 + len(t)] = t                      # NUL-terminated (buffer is zeroed)
    if payload:
        sec[CAP_OFF:CAP_OFF + len(payload)] = payload
    return bytes(sec)


def main():
    # firmware snapshots Track[trk + i*4]; emulate a known ramp+sentinel trace
    track = bytes((i % 201) if i % 37 else NODATA for i in range(CAP_LEN))
    sec = build_rsp_sector(7, f"CAP 1 {CAP_LEN}", track)

    # parser round-trips the payload exactly
    trk, samples = parse_cap_response(sec[12:CAP_OFF].split(b"\0", 1)[0].decode(), sec)
    check("CAP trk parsed", trk == 1, f"got {trk}")
    check("CAP length", len(samples) == CAP_LEN, f"got {len(samples)}")
    check("CAP payload byte-exact", bytes(samples) == track)
    check("sentinel (255) survives round-trip", NODATA in samples and samples[0] == NODATA,
          f"first={samples[0]}, has255={NODATA in samples}")

    # payload sits clear of the 64-byte text field (no overlap with byte 12 region)
    check("payload offset >= 76 (clears text field)", CAP_OFF >= 12 + 64)
    check("payload fits in sector", CAP_OFF + CAP_LEN <= BS, f"{CAP_OFF + CAP_LEN}")

    # malformed responses are rejected, not silently mis-parsed
    for bad in ("PONG", "OK 10 6", "VAL 10 6", "ERR cap", ""):
        try:
            parse_cap_response(bad, build_rsp_sector(1, bad))
            check(f"reject non-CAP {bad!r}", False, "did not raise")
        except ValueError:
            check(f"reject non-CAP {bad!r}", True)

    # truncated payload (firmware refused: len claimed but sector too short)
    try:
        parse_cap_response("CAP 0 4000", build_rsp_sector(1, "CAP 0 4000"))
        check("reject oversized len", False, "did not raise")
    except ValueError:
        check("reject oversized len", True)

    # ---- MEAS wire format (Control.c MeasChannel -> ASCII blob @ CAP_OFF) ----
    blob = (b"Vpp=2.04V Vmax=2.04V Vmin=0.00V Vavg=1.40V Vrms=1.44V "
            b"Frq=19.9KHz Cyc=50.0uS Duty=49% TwH=25.0uS TwL=25.0uS")
    msec = build_rsp_sector(8, f"MEA 0 {len(blob)}", blob)
    ch, meas = parse_meas_response(msec[12:CAP_OFF].split(b"\0", 1)[0].decode(), msec)
    check("MEAS ch parsed", ch == 0, f"got {ch}")
    check("MEAS keys complete",
          set(meas) == {"Vpp","Vmax","Vmin","Vavg","Vrms","Frq","Cyc","Duty","TwH","TwL"},
          f"got {sorted(meas)}")
    check("MEAS Vpp string", meas["Vpp"] == "2.04V", meas.get("Vpp"))
    check("MEAS Frq string", meas["Frq"] == "19.9KHz", meas.get("Frq"))
    # numeric SI conversion
    check("meas_value V", abs(meas_value("2.04V") - 2.04) < 1e-9)
    check("meas_value mV", abs(meas_value("500mV") - 0.5) < 1e-9)
    check("meas_value KHz", abs(meas_value("19.9KHz") - 19900.0) < 1e-6)
    check("meas_value uS", abs(meas_value("50.0uS") - 50e-6) < 1e-12)
    check("meas_value percent", meas_value("49%") == 49.0)
    check("meas_value void -> None", meas_value("----") is None)

    # void measurements (no signal) parse as the '----' marker
    vblob = b"Vpp=0uV Vrms=---- Frq=---- Duty=----"
    vsec = build_rsp_sector(9, f"MEA 1 {len(vblob)}", vblob)
    _, vmeas = parse_meas_response(vsec[12:CAP_OFF].split(b"\0", 1)[0].decode(), vsec)
    check("MEAS void marker preserved", vmeas["Frq"] == "----" and meas_value(vmeas["Frq"]) is None)

    # malformed / non-MEAS responses rejected
    for bad in ("PONG", "CAP 0 360", "ERR meas", ""):
        try:
            parse_meas_response(bad, build_rsp_sector(1, bad))
            check(f"reject non-MEAS {bad!r}", False, "did not raise")
        except ValueError:
            check(f"reject non-MEAS {bad!r}", True)

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
