#!/usr/bin/env python3
"""test_wire - device-free unit test of the control-channel wire format.

Builds response sectors byte-for-byte the way Program/APP/Control.c does, then
runs the host parser over them. This pins the host<->firmware contract WITHOUT a
device or a reflash, so the CAP (G3b) parsing is verified before hardware is
available. Run:  python3 host/test_wire.py   (exit 0 = all pass).
"""
import sys, os, plistlib, pty, struct, threading, tty
sys.path.insert(0, os.path.dirname(__file__))
from ds213ctl import (RSP_MAGIC, CAP_OFF, CAP_LEN, NODATA, parse_cap_response,
                      parse_meas_response, meas_value, parse_frame, FRM_LEN, ITEMS,
                      parse_ioreg_disks, mac_scope_disks)
import gui
from ds213serial import SerialScope
import ds213record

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

    # ---- FRM: one screen in one reply (Control.c FrameFill) ----
    pay = bytearray(FRM_LEN)
    for t in range(4):
        pay[t * CAP_LEN:(t + 1) * CAP_LEN] = bytes([t + 1]) * CAP_LEN
    for i in range(len(ITEMS)):
        pay[1440 + 2 * i], pay[1441 + 2 * i], pay[1492 + i] = i, i == ITEMS["CAL"], i % 2
    pay[1518:1527] = bytes([90, 110, 50, 20, 100, 101, 102, 103, 45])
    pay[1536:1536 + 10], pay[1728:1728 + 10] = b"Vpp=1.00V ", b"Vpp=2.00V "
    f = parse_frame("FRM 1 4000000000", bytes(CAP_OFF) + bytes(pay))
    check("FRM tracks", [f["tracks"][n][0] for n in ("CHA", "CHB", "TRK3", "TRK4")] == [1, 2, 3, 4]
          and len(f["tracks"]["TRK4"]) == CAP_LEN)
    check("FRM menu, 16 bits per item", f["menu"]["TIM"] == 10 and f["menu"]["CAL"] == 256 + 19)
    check("FRM sources, positions, levels", f["src"]["V_T"] == 1 and f["yn"] == [90, 110, 50, 20]
          and f["vt"] == [100, 101, 102, 103])
    check("FRM capture number and LCD speed", f["cap"] == 4000000000 and f["lcd"] == 45)
    check("FRM readings", f["meas"] == {"A": {"Vpp": "1.00V"}, "B": {"Vpp": "2.00V"}}
          and parse_frame("FRM 0 1", bytes(CAP_OFF) + bytes(pay))["meas"] is None)
    for bad, size in (("ERR cmd", FRM_LEN), ("FRM 1 7", 512)):
        try:
            parse_frame(bad, bytes(CAP_OFF) + bytes(size)); check(f"reject FRM {bad!r}", False)
        except ValueError:
            check(f"reject FRM {bad!r}, {size} bytes", True)

    # ---- macOS disk discovery (ioreg plist -> scope disk) ----
    def ioreg(*disks):
        return plistlib.dumps([
            {"Device Characteristics": {"Vendor Name": v, "Product Name": m},
             "IORegistryEntryChildren": [{"IORegistryEntryChildren": [
                 {"BSD Name": n, "Whole": True, "Size": size, "Preferred Block Size": 4096,
                  "Removable": rem, "BSD Major": 1, "BSD Minor": 36, "IORegistryEntryID": 7}]}]}
            for n, v, m, size, rem in disks])
    ssd = ("disk0", "", "APPLE SSD", 500 * 10**9, False)
    ds213 = ("disk12", "MiniWare", "8MB_Disk", 8388608, True)
    hits = mac_scope_disks(parse_ioreg_disks(ioreg(ssd, ds213)))
    check("macOS: finds only the scope disk", [d["dev"] for d in hits] == ["/dev/rdisk12"], f"{hits}")
    check("macOS: geometry + device number", hits and hits[0]["size"] // hits[0]["bs"] == 2048
          and hits[0]["rdev"] == (1, 36))
    check("macOS: no disks -> none", parse_ioreg_disks(b"") == [])
    check("macOS: oversized / fixed / size-0 disks refused", mac_scope_disks(parse_ioreg_disks(ioreg(
        ("disk5", "MiniWare", "8MB_Disk", 10**9, True), ("disk6", "MiniWare", "8MB_Disk", 8388608, False),
        ("disk7", "MiniWare", "8MB_Disk", 0, True)))) == [])
    two = mac_scope_disks(parse_ioreg_disks(ioreg(ds213, ("disk13",) + ds213[1:])))
    check("macOS: two scopes -> two candidates", len(two) == 2)

    # three-digit values are padded by the firmware; the unit must survive (real reply)
    blob = b"Vpp=+240 mV Vmax=-120 mV Vavg=-1.80V Vrms=---- Frq=---- "
    _, m = parse_meas_response(f"MEA 1 {len(blob)}", build_rsp_sector(9, "", blob))
    check("MEAS padded unit kept", m["Vmax"] == "-120mV" and abs(meas_value(m["Vmax"]) + .12) < 1e-9)
    check("MEAS void and plain values unchanged", m["Vavg"] == "-1.80V" and m["Vrms"] == "----")

    # ---- gui.py: knobs the firmware does not report, and its limits ----
    menu = {"RNA": 8, "CPA": 2, "OUT": 3, "FRQ": 19}
    check("GUI volts per pixel, x1 and x10", abs(gui.volts_per_px(menu, "A") - .2) < 1e-9
          and abs(gui.volts_per_px({"RNA": 8, "CPA": 4}, "A") - 2) < 1e-9)
    check("GUI recovers Yn from a trace and its readings",      # live capture, 5 V/div
          gui.estimate_yn([121, 123, NODATA], {"Vmax": "-1.60V", "Vmin": "-2.00V"}, .2) == 131)
    check("GUI gives no Yn for a clipped trace",
          gui.estimate_yn([0, 123], {"Vmax": "1.00V", "Vmin": "0.00V"}, .2) is None)
    check("GUI caps FRQ before an analog waveform", gui.safe_generator(menu, "OUT", 0) == [("FRQ", 10), ("OUT", 0)]
          and gui.safe_generator({"OUT": 0}, "FRQ", 15) == [("FRQ", 10)]
          and gui.safe_generator(menu, "FRQ", 15) == [("FRQ", 15)])

    class FakeScope:
        def __init__(self): self.log = []
        def trigger_level(self, ch, v): self.log.append(("VT", ch, v))
        def set(self, it, v): self.log.append((it, v))
    live = gui.LiveBackend.__new__(gui.LiveBackend)
    live.menu, fake = {}, FakeScope()
    live._io = lambda fn, default: fn(fake)
    live.trigger("B", 124)
    check("GUI sends the trigger level in trace units", fake.log == [("VT", "B", 124), ("V_T", 124)])
    # one exchange per round, and the old commands when the firmware has no FRM
    class FrameScope:
        def __init__(self, new): self.new, self.log = new, []
        def frame(self, meas):
            self.log.append("FRM")
            if not self.new: raise ValueError("ERR cmd")
            return {**f, "meas": f["meas"] if meas else None}
        def capture_all(self): self.log.append("CAPA"); return dict.fromkeys(("CHA", "CHB"), [1])
        def get(self, it): self.log.append("GET"); return 3
        def measure(self, ch): self.log.append("MEAS"); return {}
    for new, want in ((True, ["FRM", "FRM"]), (False, ["FRM", "CAPA", "GET", "MEAS", "MEAS", "CAPA"])):
        fs = FrameScope(new)
        gui.LiveBackend._connect = lambda self: False
        live = gui.LiveBackend()
        live.conn, live._io = {"state": "live"}, lambda fn, default: fn(fs)
        live.read_traces(); live.read_menu(["TIM"]); live.read_meas(); live.read_traces()
        check(f"GUI round, {'new' if new else 'older'} firmware", fs.log == want, str(fs.log))

    # ---- serial port: a fake scope on a pseudo terminal ----
    def message(kind, num, extra, body):
        return b"\xa5DS" + kind + struct.pack("<III", len(body), num, extra) + body

    def reply(num, text, payload=b""):
        return message(b"R", num, 0, text.encode().ljust(112, b"\0") + payload)

    sets = bytearray(pay[1440:1536]); sets[2] = 6; sets[6] = 5                  # A 1 V/div, B 0.5 V/div
    sets[0] = sets[4] = 1; sets[1] = sets[3] = sets[5] = sets[7] = 0; sets[78:80] = bytes([100, 100])

    def block(first, over, data):
        return message(b"G", first, len(data) // 3, struct.pack("<IHBx", 10000, over, 3) + sets + data)

    # the Roll view, with the synthetic signals
    import json
    syn = gui.SyntheticBackend()
    def roll(number, start):
        b = syn.roll_data(number, start)
        n = 4 + struct.unpack_from("<I", b)[0]
        return json.loads(b[4:n]), b[n:]
    num = syn.roll_start(10000)["id"]
    syn.rec.wait(1000, 3)
    head, body = roll(num, 600)
    check("roll: samples from where the page is", head["on"] and head["start"] == 600
          and len(body) == 3 * head["n"] > 0 and body[:head["n"]] == syn.rec.a[600:600 + head["n"]], str(head)[:200])
    check("roll: another recording's number starts at 0", roll(num - 1, 600)[0]["start"] == 0)
    syn.roll_stop(number=num - 1)
    check("roll: a page stops only its own recording", syn.rolling)
    syn.roll_stop(number=num)
    head, body = roll(num, 0)
    check("roll: stopped, and still there", not head["on"] and head["n"] == head["total"] >= 1000)
    live._io = lambda fn, default: fn(fs)                                        # a scope on the disk channel
    try: live.roll_start(10000); check("roll: says it needs the serial port", False)
    except ValueError as e: check("roll: says it needs the serial port", "serial port" in str(e), str(e))
    for rate in (0, 1e6):
        try: syn.roll_start(rate); check("roll: refuses impossible rates", False)
        except ValueError: check("roll: refuses impossible rates", True)
    check("roll: page gets the main page's style sheet", "--cha:" in gui.roll_page() and "GUI CSS" not in gui.roll_page())

    master, slave = pty.openpty(); knows_ver = []
    tty.setraw(master)

    def fake_scope():
        n, buf = 0, b""
        while True:
            try: buf += os.read(master, 100)
            except OSError: return
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line: continue
                n += 1; line = line.decode()
                out = {"PING": reply(n, "PONG"),
                       "VER": reply(n, "VER 3" if knows_ver else "ERR cmd"),
                       "GET 10": b"noise\xa5DS" + reply(n, "VAL 9 1") + reply(n, "VAL 10 6"),
                       "FRM 1": reply(n, "FRM 1 7", bytes(pay)),
                       "STRM 1 33": message(b"F", 5, 1 | 1 << 8, bytes(pay)) + reply(n, "OK STRM 1 33")
                                    + message(b"F", 6, 2 << 8, bytes(pay[:1536]) + bytes(384)),
                       "REC 4 1999 3": reply(n, "OK REC") + block(0, 0, b"\x64\x7d\x01" * 4)
                                       + block(6, 0, b"\x4b\x64\x02" * 2) + block(8, 1, b"\x64\x64\x03"),
                       "REC": reply(n, "OK REC"),
                       "CAP 0": reply(n, f"CAP 0 {CAP_LEN}", track)}.get(line, reply(n, "ERR cmd"))
                for i in range(0, len(out), 700): os.write(master, out[i:i + 700])
    threading.Thread(target=fake_scope, daemon=True).start()
    ser = SerialScope(os.ttyname(slave))
    check("serial: noise and a late reply are skipped", ser.get("TIM") == 6 and ser.damaged > 0, f"{ser.damaged}")
    check("serial: payloads arrive whole", bytes(ser.capture(0)) == track and ser.frame(meas=True) == {**f, "cap": 7})
    try: ser.get("CPA"); check("serial: ERR raises", False)
    except ValueError: check("serial: ERR raises", True)
    old = ser.version(); knows_ver.append(1)
    check("serial: firmware version, 0 if it has none", (old, ser.version()) == (0, 3))
    check("serial: command() returns ERR", ser.command("BOGUS") == "ERR cmd")
    ser.stream(rate=30)
    fr = ser.next_frame(after=1)
    check("serial: the newest streamed frame", (fr["n"], fr["cap"], fr["stale"], fr["meas"]) == (2, 6, False, None))
    check("serial: readings of the last frame that had them", ser.latest_meas() == f["meas"])
    check("record: dividers stay within 11 bits", all(ds213record.divider(r)[1] < 2048
          and abs(1e8 / ((ds213record.divider(r)[0] + 1) * (ds213record.divider(r)[1] + 1)) / r - 1) < .001
          for r in (10, 1000, 3000, 10000, 30000, 77000)))
    rec = ds213record.Recording(ser, 10000)
    rec.wait(4105, 2); rec.stop()
    check("record: missing samples are counted and kept as gaps", (len(rec.a), rec.lost) == (4105, 4098)
          and rec.a[3:7] == b"\x64\xff\xff\x4b" and rec.digital[6] == 2 and rec.a[-1] == 100, f"{len(rec.a)} {rec.lost}")
    rows = list(rec.csv_rows())
    check("record: CSV in volts", rows[1] == "0.0000000,0,0.5,1,0" and rows[5] == "0.0004000,,,,"
          and rows[7] == "0.0006000,-1,0,0,1", str(rows[1:8]))
    check("record: CSV of a part", list(rec.csv_rows(4, 7)) == rows[:1] + rows[5:8])
    ser.ping()
    check("serial: frames from before a reply are stale", ser.next_frame()["stale"] and ser.next_frame(2, .05) is None)
    ser.close()
    try: ser.ping(); check("serial: closed port raises", False)
    except OSError: check("serial: closed port raises", True)

    png = gui.lcd_png([[0x001F, 0xF800], [0x07E0, 0]])          # bottom row first, BGR565
    import zlib
    check("GUI LCD PNG: rows flipped, red/blue swapped",
          zlib.decompress(png[png.index(b"IDAT") + 4:-16]) 
          == bytes([0, 0, 255, 0, 0, 0, 0,  0, 255, 0, 0, 0, 0, 255]))

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
