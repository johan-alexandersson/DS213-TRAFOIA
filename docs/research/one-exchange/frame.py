"""PROTOTYPE - throwaway. The FRM exchange: one reply with everything a GUI round needs."""
import os, sys, time; sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../DS213-TRAFOIA/host"))
import ds213ctl
from ds213ctl import ITEMS, CAP_OFF, CAP_LEN, parse_meas_response
NAMES = [k for k, _ in sorted(ITEMS.items(), key=lambda kv: kv[1])]
reads = [0]                                                # response reads so far, for the statistics


def decode(txt, data):
    p = data[CAP_OFF:]; f = {"cap": int(txt.split()[2])}
    f["tracks"] = {n: list(p[i * CAP_LEN:(i + 1) * CAP_LEN]) for i, n in enumerate(("CHA", "CHB", "TRK3", "TRK4"))}
    f["menu"] = {n: p[1440 + 2 * i] | p[1441 + 2 * i] << 8 for i, n in enumerate(NAMES)}
    f["src"] = {n: p[1492 + i] for i, n in enumerate(NAMES)}
    f["yn"], f["vt"], f["lcd"] = list(p[1518:1522]), list(p[1522:1526]), p[1526]
    f["meas"] = None
    if txt.split()[1] == "1":
        f["meas"] = {c: parse_meas_response(f"MEA {i} 192", b"\0" * CAP_OFF + p[o:o + 192])[1]
                     for i, (c, o) in enumerate((("A", 1536), ("B", 1728)))}
    return f


def frame(s, meas=False, first=0.0, poll=0.004):
    """first = seconds to wait after the command before looking for the reply."""
    cmd = f"FRM {int(meas)}"; base = s._last_seq; s._write_cmd(cmd); t = time.monotonic(); again = t + .25
    if first: time.sleep(first)
    while time.monotonic() < t + 1.5:
        seq, txt, data = s._read_rsp_raw(); reads[0] += 1
        if seq is not None and s._forward(base, seq):
            if txt.startswith("ERR"): raise ValueError("the one-exchange firmware is not running")
            if s._matches(txt, "FRM", [int(meas)]): s._last_seq = seq; return decode(txt, data)
            base = seq
        if time.monotonic() > again: s._write_cmd(cmd); again = time.monotonic() + .25
        if poll: time.sleep(poll)
    raise TimeoutError("no FRM reply")
