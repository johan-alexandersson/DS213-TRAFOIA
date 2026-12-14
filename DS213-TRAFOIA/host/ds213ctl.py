#!/usr/bin/env python3
"""ds213ctl - host control channel for the scope firmware (Transport A').

Talks to the DS213 factory scope over its USB mass-storage disk: writes commands
to a reserved sector and reads results from another, so config can be set AND read
back with no new USB interface. Pairs with Program/APP/Control.c.

  Command  sector  host-LBA = blkcount-3   (firmware SectorAmnt-2)
  Response sector  host-LBA = blkcount-4   (firmware SectorAmnt-3)
  (firmware reports SectorAmnt as the LAST LBA -> Linux blkcount = SectorAmnt+1)

Firmware with a USB serial port is used through that instead (ds213serial.py): the same
commands, with no password and no unmounting.

Importable:  from ds213ctl import open_scope;  s=open_scope();  s.set("TIM",6);  s.get("TIM")
CLI:         ds213ctl.py set TIM 6 | get TIM | ping | --list
(Linux: needs rw on the device: install the udev rule, or run via sudo.)

macOS without the serial port: the disk is /dev/rdiskN. Without access to it, Scope() shows the system
password dialog (authopen); it also unmounts the DS213 volume, since macOS refuses
raw writes to a mounted disk. Replugging the scope mounts it again.
"""
import argparse, errno, fcntl, glob, mmap, os, plistlib, re, socket, subprocess, sys, time

IS_MAC = sys.platform == "darwin"

ITEMS = {  # Menu.h umenu_itemu enum -> index
    "CPA":0,"RNA":1,"CPB":2,"RNB":3,"T3S":4,"T4S":5,"XNP":6,"V_T":7,"TRG":8,
    "SYN":9,"TIM":10,"OUT":11,"FRQ":12,"YNP":13,"V_1":14,"V_2":15,"T_0":16,
    "T_1":17,"T_2":18,"CAL":19,"TM2":20,"TM1":21,"VM2":22,"VM1":23,"RUN":24,"BTY":25,
}
# Named choices for every enumerated menu item (index == position in the list).
# Mirrors the firmware string tables in Program/APP/Menu.c -- keep in lockstep.
VALUES = {
    "CPA": ["HIDE","DC","AC","DC10","AC10"],                # Ch A coupling (COUPLER[]; *10=x10 probe)
    "CPB": ["HIDE","DC","AC","DC10","AC10"],                # Ch B coupling
    "RNA": ["10mV","20mV","50mV","0.1V","0.2V","0.5V",      # Ch A V/div (V_RANGE[])
            "1V","2V","5V","10V"],
    "RNB": ["10mV","20mV","50mV","0.1V","0.2V","0.5V",      # Ch B V/div
            "1V","2V","5V","10V"],
    "T3S": ["OFF","CHC","A+B","A-B","C&D","C|D",            # Track 3 source (TRACK_3[])
            "INVA","INVB"],
    "T4S": ["OFF","CHD","REC_A","REC_B","REC_C","REC_D"],   # Track 4 source (TRACK_4[])
    "TRG": ["FALL","RISE","<Vt",">Vt","<TL",">TL",          # Trigger type (TRIGTYP[])
            "<TH",">TH"],
    "SYN": ["AUTO","NORM","SNGL","SLOW"],                   # Sync mode (SYNCTYP[])
    "TIM": ["1S","500mS","200mS","100mS","50mS","20mS","10mS","5mS","2mS","1mS",
            "500uS","200uS","100uS","50uS","20uS","10uS","5uS","2uS","1uS",
            "500nS","200nS","100nS"],                       # Timebase (T_BASE[])
    "OUT": ["SINE","TRIAN","SAW","SQR",                    # Gen wave (OUT_TYP[]; 3=square)
            "PUL25","PUL75","NOISE","SWEEP"],              # project: 25/75% pulse, noise, sweep
    "FRQ": ["10Hz","20Hz","50Hz","100Hz","200Hz","500Hz",  # Gen freq (FRQSTR[])
            "1KHz","2KHz","5KHz","10KHz","20KHz","50KHz",
            "0.1MHz","0.2MHz","0.5MHz","1MHz","2MHz","4MHz","6MHz","8MHz"],
    "TM2": ["TwH","TwL","Cycl","Frqn","Duty","dT"],         # F/T meter #2 (measure_f_t)
    "TM1": ["TwH","TwL","Cycl","Frqn","Duty","dT"],         # F/T meter #1
    "VM2": ["Vmax","Vmin","Vpp","Vrms","Vavg",             # V meter #2 (measure_v)
            "dV","Vtrg","Vbat"],
    "VM1": ["Vmax","Vmin","Vpp","Vrms","Vavg",             # V meter #1
            "dV","Vtrg","Vbat"],
    "RUN": ["HOLD","SMPL"],                                 # Run state (CURR_ST[])
}
# Per-item (min, max, kind) from the Menu[] table in Menu.c. kind: "enum" items map
# their Val to VALUES above; "num" items are raw integers (positions/cursors/cal).
ITEM_META = {
    "CPA":(0,4,"enum"),  "RNA":(0,9,"enum"),  "CPB":(0,4,"enum"),  "RNB":(0,9,"enum"),
    "T3S":(0,7,"enum"),  "T4S":(0,5,"enum"),  "XNP":(0,123,"num"), "V_T":(5,195,"num"),
    "TRG":(0,7,"enum"),  "SYN":(0,3,"enum"),  "TIM":(0,21,"enum"), "OUT":(0,7,"enum"),
    "FRQ":(0,19,"enum"), "YNP":(5,195,"num"), "V_1":(2,198,"num"), "V_2":(2,198,"num"),
    "T_0":(1,132,"num"), "T_1":(2,358,"num"), "T_2":(2,358,"num"), "CAL":(350,480,"num"),
    "TM2":(0,5,"enum"),  "TM1":(0,5,"enum"),  "VM2":(0,7,"enum"),  "VM1":(0,7,"enum"),
    "RUN":(0,1,"enum"),  "BTY":(0,4,"num"),
}
# Channels that scope_measure / Scope.measure can report (MEAS <ch>).
MEAS_CH = {"A": 0, "B": 1, "CHA": 0, "CHB": 1, "0": 0, "1": 1}
CMD_MAGIC = b"DS213CMD"
RSP_MAGIC = b"DS213RSP"
BLKFLSBUF = 0x1261
MAX_DISK_BYTES = 64 * 1024 * 1024
CAP_OFF = 128          # byte offset of the CAP binary payload in the rsp sector
CAP_LEN = 360          # X_SIZE: one full on-screen channel trace
FRM_LEN = 1920         # payload of an FRM response
NODATA  = 255          # Track[] sentinel: 0xFF = no sample at this column
TRACKS  = {"CHA": 0, "CHB": 1, "TRK3": 2, "TRK4": 3}  # CAP trk index -> name


def parse_cap_response(text, data):
    """Pure parser for a CAP response (no device needed -> unit-testable).

    text = ASCII result field (e.g. 'CAP 0 360'); data = the full response sector
    bytes. Returns (trk, samples) where samples is a list of CAP_LEN ints (Y-pixel
    0..200, 255 = no-data). Raises ValueError on a malformed/non-CAP response.
    """
    parts = text.split()
    if len(parts) != 3 or parts[0] != "CAP":
        raise ValueError(f"not a CAP response: {text!r}")
    trk, ln = int(parts[1]), int(parts[2])
    if CAP_OFF + ln > len(data):
        raise ValueError(f"payload {ln}B at off {CAP_OFF} exceeds sector {len(data)}")
    return trk, list(data[CAP_OFF:CAP_OFF + ln])


def parse_meas_response(text, data):
    """Pure parser for a MEAS response (no device needed -> unit-testable).

    text = ASCII result field (e.g. 'MEA 0 96'); data = the full response sector.
    The firmware writes an ASCII "key=valUNIT key=valUNIT ..." blob (NUL-terminated)
    at offset CAP_OFF. Returns (ch, measurements) where measurements is an ordered
    dict {key: 'valUNIT'} -- e.g. {'Vpp': '2.04V', 'Frq': '19.9KHz', 'Duty': '49%'};
    a key with no signal reads '----'. Raises ValueError on a non-MEAS response.
    """
    parts = text.split()
    if len(parts) != 3 or parts[0] != "MEA":
        raise ValueError(f"not a MEAS response: {text!r}")
    ch, ln = int(parts[1]), int(parts[2])
    if CAP_OFF + ln > len(data):
        raise ValueError(f"payload {ln}B at off {CAP_OFF} exceeds sector {len(data)}")
    blob = data[CAP_OFF:CAP_OFF + ln].split(b"\0", 1)[0].decode("ascii", "replace")
    meas, k = {}, None
    for tok in blob.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            meas[k] = v
        elif k:
            meas[k] += tok          # three-digit values are padded: "Vavg=-240 mV"
    return ch, meas


def parse_frame(text, data):
    """Pure parser for an FRM response: everything a GUI needs for one screen.

    Returns {"cap": captures completed so far, "lcd": redraws per second of the scope's
    screen, "tracks", "menu", "src", "yn", "vt", "meas"}. menu and src are keyed by item;
    yn and vt are lists of four; meas is {"A":..., "B":...}, or None if not asked for."""
    parts = text.split()
    if len(parts) != 3 or parts[0] != "FRM":
        raise ValueError(f"not an FRM response: {text!r}")
    p = data[CAP_OFF:CAP_OFF + FRM_LEN]
    if len(p) < FRM_LEN:
        raise ValueError(f"FRM payload is {len(p)} bytes, expected {FRM_LEN}")

    def meas(ch, off):
        return parse_meas_response(f"MEA {ch} 192", bytes(CAP_OFF) + p[off:off + 192])[1]
    return {"cap": int(parts[2]), "lcd": p[1526],
            "tracks": {n: list(p[i * CAP_LEN:(i + 1) * CAP_LEN]) for n, i in TRACKS.items()},
            "menu": {n: p[1440 + 2 * i] | p[1441 + 2 * i] << 8 for n, i in ITEMS.items()},
            "src": {n: p[1492 + i] for n, i in ITEMS.items()},
            "yn": list(p[1518:1522]), "vt": list(p[1522:1526]),
            "meas": {"A": meas(0, 1536), "B": meas(1, 1728)} if parts[1] == "1" else None}


def meas_value(s):
    """Best-effort numeric value of a 'valUNIT' measurement string in SI base units
    (volts / hertz / seconds / percent). Returns None for the '----' void marker."""
    if not s or s.startswith("----"):
        return None
    num, unit, i = "", "", 0
    while i < len(s) and (s[i].isdigit() or s[i] in ".+-"):
        num += s[i]; i += 1
    unit = s[i:]
    try:
        v = float(num)
    except ValueError:
        return None
    mult = {"uV": 1e-6, "mV": 1e-3, "V": 1.0,
            "Hz": 1.0, "KHz": 1e3, "MHz": 1e6,
            "nS": 1e-9, "uS": 1e-6, "mS": 1e-3, "S": 1.0,
            "%": 1.0, "": 1.0}.get(unit.strip(), 1.0)
    return v * mult


def _read(p):
    try:
        with open(p) as f: return f.read().strip()
    except OSError:
        return ""


# --- macOS: disk discovery + raw access (no /sys, O_DIRECT or udev there) -------
_mac_refused = {}       # IORegistry id -> reason; a replug gets a new id, so the GUI's
                        # reconnect loop can't re-prompt or re-unmount on every poll


def parse_ioreg_disks(blob):
    """Pure parser: `ioreg -a -r -c IOBlockStorageDevice -l` XML -> whole-disk dicts."""
    disks = []

    def walk(node, vendor, model):
        ch = node.get("Device Characteristics")
        if ch:
            vendor = str(ch.get("Vendor Name", "")).strip()
            model = str(ch.get("Product Name", "")).strip()
        if node.get("Whole") and "BSD Name" in node:
            disks.append({"dev": "/dev/r" + node["BSD Name"], "vendor": vendor, "model": model,
                          "size": node.get("Size", 0), "bs": node.get("Preferred Block Size", 512),
                          "removable": bool(node.get("Removable")),
                          "rdev": (node.get("BSD Major"), node.get("BSD Minor")),
                          "id": node.get("IORegistryEntryID")})
        for child in node.get("IORegistryEntryChildren", []):
            walk(child, vendor, model)
    for root in (plistlib.loads(blob) if blob.strip() else []):
        walk(root, "", "")
    return disks


def mac_scope_disks(disks):
    """The subset of parse_ioreg_disks() that is a DS213 scope disk."""
    return [d for d in disks if ("MiniWare" in d["vendor"] or "8MB" in d["model"])
            and d["removable"] and 0 < d["size"] <= MAX_DISK_BYTES]


def _mac_disks():
    return parse_ioreg_disks(subprocess.run(
        ["/usr/sbin/ioreg", "-a", "-r", "-c", "IOBlockStorageDevice", "-l"],
        capture_output=True, timeout=10).stdout)


def _mac_disk(dev):
    """Scope-disk entry for /dev/diskN or /dev/rdiskN; refuses anything else."""
    dev = re.sub(r"^/dev/disk", "/dev/rdisk", dev)
    for d in mac_scope_disks(_mac_disks()):
        if d["dev"] == dev:
            return d
    raise SystemExit(f"refusing {dev}: not a connected DS213 scope disk")


def _authopen(dev, flags, timeout=120):
    """Open `dev` via Apple's authopen (system password dialog), which passes the
    open descriptor back over a socket. Returns the fd, or None if not granted."""
    ours, theirs = socket.socketpair()
    with ours:
        with theirs:
            proc = subprocess.Popen(
                ["/usr/libexec/authopen", "-stdoutpipe", "-o", str(flags), dev],
                stdin=subprocess.DEVNULL, stdout=theirs)
        ours.settimeout(timeout)
        try:
            fds = socket.recv_fds(ours, 1024, 1)[1]
        except OSError:                            # includes the timeout
            fds = []
        if not fds:
            proc.terminate()
        proc.wait()
    return fds[0] if fds else None


def _mac_diskutil(verb, dev):
    return subprocess.run(["/usr/sbin/diskutil", verb, dev.replace("rdisk", "disk")],
                          capture_output=True, text=True)


def _mac_open(d):
    """Unmount the scope disk and return a raw read/write fd on it."""
    dev = d["dev"]
    r = _mac_diskutil("unmountDisk", dev)
    if r.returncode:
        raise SystemExit(f"cannot unmount {dev}: {(r.stderr or r.stdout).strip()}")
    try:
        fd = os.open(dev, os.O_RDWR)
    except PermissionError:
        print(f"# macOS will ask for your password to open {dev}", file=sys.stderr)
        fd = _authopen(dev, os.O_RDWR)
        if fd is None:
            raise SystemExit(f"Permission denied: {dev} was not authorized (password dialog cancelled, "
                             f"or unanswered for 2 minutes). Replug the scope or rerun to be asked "
                             f'again, or run: sudo chown "$USER" {dev}')
    rdev = os.fstat(fd).st_rdev
    if (os.major(rdev), os.minor(rdev)) != d["rdev"]:      # disk numbers get reused
        os.close(fd)
        raise SystemExit(f"refusing {dev}: it changed while being opened; try again")
    return fd


def find_scope_disk():
    if IS_MAC:
        hits = [d["dev"] for d in mac_scope_disks(_mac_disks())]
        return hits[0] if len(hits) == 1 else (hits or None)
    hits = []
    for dev in sorted(glob.glob("/sys/block/sd*")):
        name = os.path.basename(dev)
        vendor = _read(f"{dev}/device/vendor"); model = _read(f"{dev}/device/model")
        if "MiniWare" in vendor or "8MB" in model or "8MB" in vendor:
            hits.append(f"/dev/{name}")
    return hits[0] if len(hits) == 1 else (hits or None)


def geometry(dev):
    if IS_MAC:
        d = _mac_disk(dev)
        return d["bs"], d["size"] // d["bs"], d["size"]
    name = os.path.basename(dev)
    bs = int(_read(f"/sys/block/{name}/queue/logical_block_size") or 512)
    total = int(_read(f"/sys/block/{name}/size") or 0) * 512
    return bs, total // bs, total


def find_serial_ports():
    """Serial ports of connected scopes; empty with firmware that has only the disk."""
    pattern = "/dev/cu.usbmodemDS213*" if IS_MAC else "/dev/serial/by-id/*_DS213????????-if*"
    return sorted(glob.glob(pattern))


def is_serial_port(dev):
    return re.match(r"/dev/(cu\.|tty|serial/)", dev) is not None


def open_scope(dev=None):
    """The scope over its serial port or, with older firmware, over the USB disk.
    dev: a serial port or a disk; by default whichever is found, the port first."""
    ports = find_serial_ports() if dev is None else [dev] if is_serial_port(dev) else []
    if not ports:
        return Scope(dev)
    if len(ports) > 1:
        raise SystemExit(f"multiple scopes {ports}; pass dev=")
    from ds213serial import SerialScope
    try:
        return SerialScope(ports[0])
    except OSError as e:
        # In use by another program, or (Linux) the udev rule is not installed yet. The disk
        # still works; on macOS that would pop up a password dialog, so ask for it there.
        if e.errno not in (errno.EBUSY, errno.EACCES):
            raise
        if not IS_MAC and find_scope_disk():
            return Scope()
        raise SystemExit(f"{ports[0]}: {e.strerror}. Close the other program using it (the GUI?)"
                         f", or pass the scope's disk as --dev")


class Scope:
    def __init__(self, dev=None):
        dev = dev or find_scope_disk()
        if not dev:
            raise SystemExit("scope disk not found; plug in & run the scope, or pass dev=/dev/sdX")
        if isinstance(dev, list):
            raise SystemExit(f"multiple candidate disks {dev}; pass dev=")
        if IS_MAC:
            self._init_mac(dev)
            return
        self.dev = dev
        self.bs, amnt, total = geometry(dev)
        name = os.path.basename(dev)
        vendor = _read(f"/sys/block/{name}/device/vendor"); model = _read(f"/sys/block/{name}/device/model")
        if total == 0 or total > MAX_DISK_BYTES:
            raise SystemExit(f"refusing {dev}: size {total} not a small scope disk")
        if "MiniWare" not in vendor and "8MB" not in model:
            raise SystemExit(f"refusing {dev}: vendor/model '{vendor}/{model}' not the scope disk")
        for line in _read("/proc/mounts").splitlines():
            src, mnt = (line.split() + ["", ""])[:2]
            if src.startswith(dev) and mnt == "/":
                raise SystemExit(f"refusing {dev}: mounted at / (system disk)")
        if amnt < 5:
            raise SystemExit(f"{dev}: blockcount {amnt} too small")
        self.amnt = amnt
        self.cmd_off = (amnt - 3) * self.bs
        self.rsp_off = (amnt - 4) * self.bs
        self._poll = 0.004                       # poll the response sector at 4ms
        # Reads: a persistent O_DIRECT fd bypasses the page cache, so every read
        # fetches the live response sector straight off the USB device (~6ms,
        # always fresh) instead of flushing the whole block cache and re-fetching
        # (~80ms in the command loop). Falls back to a fresh fd + BLKFLSBUF where
        # O_DIRECT is unavailable. Writes stay a fresh O_RDWR|O_SYNC fd + fsync:
        # that is what reliably issues the command sector to the device rather
        # than letting the kernel coalesce it away (persistent/cached writes drop
        # ~1/3 of commands). A tracked sequence number skips the old pre-read.
        self._dbuf = mmap.mmap(-1, self.bs)       # page-aligned (O_DIRECT needs it)
        self._rfd = None
        try:
            self._rfd = os.open(self.dev, os.O_RDONLY | getattr(os, "O_DIRECT", 0o40000))
            self._read_rsp_raw()                  # probe: may EINVAL on odd FS
        except OSError:
            if self._rfd is not None:
                os.close(self._rfd); self._rfd = None
        seq, _, _ = self._read_rsp_raw()
        self._last_seq = seq if seq is not None else 0

    def _init_mac(self, dev):
        d = _mac_disk(dev)
        if d["id"] in _mac_refused:
            raise SystemExit(_mac_refused[d["id"]])
        self.dev, self.bs, self.amnt = d["dev"], d["bs"], d["size"] // d["bs"]
        if self.amnt < 5:
            raise SystemExit(f"{self.dev}: blockcount {self.amnt} too small")
        self.cmd_off = (self.amnt - 3) * self.bs
        self.rsp_off = (self.amnt - 4) * self.bs
        self._poll = 0.004
        self._dbuf = mmap.mmap(-1, self.bs)
        try:
            # rdisk I/O is uncached and synchronous: one fd serves reads and writes.
            self._rfd = _mac_open(d)
            # Never write before the firmware has identified itself: a scope without
            # the control channel would store the command in its flash disk. Allow a
            # few seconds, since the disk can enumerate before boot has finished.
            deadline = time.monotonic() + 3
            seq = self._read_rsp_raw()[0]
            while seq is None and time.monotonic() < deadline:
                time.sleep(0.2)
                seq = self._read_rsp_raw()[0]
            if seq is None:
                raise SystemExit(
                    f"{self.dev}: no control channel. Either this firmware is not flashed, or PC "
                    f"link is OFF in the scope's settings menu. After fixing it, replug or rerun.")
        except SystemExit as e:
            self.close()
            _mac_refused[d["id"]] = str(e)
            _mac_diskutil("mountDisk", self.dev)          # leave the volume as we found it
            raise
        self._last_seq = seq

    def where(self):
        return (f"{self.dev} bs={self.bs} blocks={self.amnt} "
                f"cmdLBA={self.amnt-3} rspLBA={self.amnt-4}")

    def close(self):
        fd = getattr(self, "_rfd", None)
        if fd is not None:
            try: os.close(fd)
            except OSError: pass
            self._rfd = None

    def __del__(self):
        self.close()

    def _write_cmd(self, text):
        payload = CMD_MAGIC + text.encode() + b"\0"
        if len(payload) > self.bs:
            raise SystemExit("command too long for one sector")
        sector = payload + b"\0" * (self.bs - len(payload))
        if IS_MAC:
            os.pwrite(self._rfd, sector, self.cmd_off)
            return
        fd = os.open(self.dev, os.O_RDWR | os.O_SYNC)
        try:
            os.lseek(fd, self.cmd_off, os.SEEK_SET); os.write(fd, sector); os.fsync(fd)
        finally:
            os.close(fd)

    def _read_rsp_raw(self):
        """Return (seq, text, full_sector_bytes) or (None, None, b'')."""
        if self._rfd is not None:                 # O_DIRECT fast path (reused fd)
            os.preadv(self._rfd, [self._dbuf], self.rsp_off)
            data = bytes(self._dbuf[:self.bs])
        else:                                     # fallback: flush cache, fresh read
            fd = os.open(self.dev, os.O_RDONLY)
            try:
                try: fcntl.ioctl(fd, BLKFLSBUF)
                except OSError: pass
                os.lseek(fd, self.rsp_off, os.SEEK_SET)
                data = os.read(fd, self.bs)
            finally:
                os.close(fd)
        if data[:8] != RSP_MAGIC:
            return None, None, b""
        seq = int.from_bytes(data[8:12], "little")
        txt = data[12:CAP_OFF].split(b"\0", 1)[0].decode("ascii", "replace")
        return seq, txt, data

    def _read_rsp(self):
        seq, txt, _ = self._read_rsp_raw()
        return seq, txt

    @staticmethod
    def _forward(base, seq):
        """True if `seq` is a fresh advance over `base` (modular, wrap-safe).

        The firmware bumps the response sequence once per processed command. The
        host's block cache can hand back a STALE sector (an older seq) even after
        BLKFLSBUF, so 'not equal' is not enough -- we require a forward step. This
        is what stops a leftover reply (e.g. a prior MEAS) being read as the answer
        to the command we just sent."""
        return 0 < ((seq - base) & 0xFFFFFFFF) < 0x80000000

    @staticmethod
    def _matches(txt, verb, args):
        parts = txt.split()
        if not parts or parts[0] != verb:
            return False
        if args is None:
            return True
        return parts[1:1 + len(args)] == [str(a) for a in args]

    def _exchange(self, text, verb, args=None, timeout=1.5, parse=None, first=0.0):
        """Send `text`, return the matching response. A reply is accepted only when
        BOTH the sequence has advanced AND the response verb (+ echoed args) match
        the command we sent -- so a stale or mismatched sector is never mistaken for
        our answer. `parse(txt, data)` post-processes; default returns the text.
        `first` = seconds to wait before looking for the reply: every look costs a USB read.
        Raises ValueError on an ERR reply, TimeoutError if nothing valid arrives."""
        base = self._last_seq
        self._write_cmd(text)
        time.sleep(first)
        deadline = time.monotonic() + timeout
        resend_at = time.monotonic() + 0.25       # the USB MSD write is occasionally
        while time.monotonic() < deadline:        # coalesced away; re-issue until heard
            seq, txt, data = self._read_rsp_raw()
            if seq is not None and self._forward(base, seq):
                if txt.startswith("ERR"):
                    self._last_seq = seq
                    raise ValueError(f"{text!r} rejected by device: {txt!r}")
                if self._matches(txt, verb, args):
                    self._last_seq = seq
                    return parse(txt, data) if parse else txt
                base = seq                       # advanced but not ours; move on
            if time.monotonic() >= resend_at:
                self._write_cmd(text); resend_at = time.monotonic() + 0.25
            time.sleep(self._poll)
        raise TimeoutError(f"no valid {verb} response to {text!r} "
                           f"(is the matching firmware flashed?)")

    def command(self, text, timeout=1.5):
        """Low-level send; accepts the next forward response (any verb). Prefer the
        typed helpers (get/set/capture/...) which also validate the echoed args."""
        base = self._last_seq
        self._write_cmd(text)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            seq, txt, _ = self._read_rsp_raw()
            if seq is not None and self._forward(base, seq):
                self._last_seq = seq
                return txt
            time.sleep(self._poll)
        raise TimeoutError(f"no response to {text!r} (is the read-back firmware flashed?)")

    def ping(self):
        return self._exchange("PING", "PONG")

    def version(self):
        """The firmware's version number (FW_VERSION in Control.h); 0 if it is too old to say."""
        try:
            return self._exchange("VER", "VER", parse=lambda t, d: int(t.split()[1]))
        except ValueError:
            return 0

    def get(self, item):
        idx = item if isinstance(item, int) else ITEMS[item.upper()]
        return self._exchange(f"GET {idx}", "VAL", args=[idx],
                              parse=lambda t, d: int(t.split()[2]))

    def set(self, item, val):
        idx = item if isinstance(item, int) else ITEMS[item.upper()]
        # firmware echoes "OK <idx> <clamped-val>"; match idx (val may be clamped).
        return self._exchange(f"SET {idx} {int(val)}", "OK", args=[idx])

    def capture(self, trk=0, timeout=2.0):
        """Snapshot a waveform track. trk: 0=CHA 1=CHB 2=TRK3 3=TRK4 (or a name).

        Returns a list of CAP_LEN ints: on-screen Y-pixel positions (0..200,
        255=no-data) for the live trace -- exactly what is drawn on the device.
        """
        if isinstance(trk, str):
            trk = TRACKS[trk.upper()]
        return self._exchange(f"CAP {int(trk)}", "CAP", args=[int(trk)], timeout=timeout,
                              parse=lambda t, d: parse_cap_response(t, d)[1])

    def capture_all(self, timeout=2.0):
        """Snapshot ALL FOUR tracks in ONE round-trip (CAPA) -- ~4x faster than
        four CAP calls, the GUI's live-frame path. Returns an ordered dict
        {'CHA':[...],'CHB':[...],'TRK3':[...],'TRK4':[...]} of CAP_LEN-length
        sample lists. Raises ValueError on firmware without CAPA (it answers
        'ERR cap'); the caller can fall back to per-track capture()."""
        names = ["CHA", "CHB", "TRK3", "TRK4"]

        def parse(txt, data):
            ln = int(txt.split()[2])
            if CAP_OFF + ln > len(data):
                raise ValueError(f"CAPA payload {ln} exceeds sector {len(data)}")
            flat = list(data[CAP_OFF:CAP_OFF + ln])
            return {names[i]: flat[i * CAP_LEN:(i + 1) * CAP_LEN]
                    for i in range(ln // CAP_LEN)}
        return self._exchange("CAPA", "CPA", args=[4], timeout=timeout, parse=parse)

    def frame(self, meas=False, first=0.008):
        """Traces, settings, positions, a capture number and, with meas=True, the
        measurements of both channels in ONE exchange; see parse_frame(). Raises
        ValueError on firmware without FRM."""
        return self._exchange(f"FRM {int(meas)}", "FRM", args=[int(meas)],
                              parse=parse_frame, first=first)

    def screen_probe(self, timeout=2.0):
        """Probe whether the device's LCD GRAM can be read back (SCRN). Returns a
        list of 16 RGB565 pixel words read from mid-screen. If they are all 0x0000
        or all 0xFFFF the LCD RD strobe is not usable on this unit -> a true
        device-screen screenshot is impossible and the host reconstruction
        (snapshot()/screenshot.py) is the path. Raises ValueError without the
        SCRN firmware."""
        def parse(txt, data):
            ln = int(txt.split()[2])
            blob = data[CAP_OFF:CAP_OFF + ln].split(b"\0", 1)[0].decode("ascii", "replace")
            return [int(t, 16) for t in blob.split() if t]
        return self._exchange("SCRN", "SCR", args=[16], timeout=timeout, parse=parse)

    def screen_rows(self, y, w, n=1, x0=0, timeout=2.0):
        """Read <n> LCD rows back from GRAM starting at (x0, y), each <w> pixels
        (SROW). Returns a list of n rows, each a list of w raw RGB565 ints (the
        panel is BGR565 -- convert with screenshot.save_device_png). Needs the
        SROW firmware; raises ValueError otherwise."""
        def parse(txt, data):
            parts = txt.split()
            ww, nn = int(parts[2]), int(parts[3])
            ln = 2 * ww * nn
            raw = data[CAP_OFF:CAP_OFF + ln]
            return [[raw[r * ww * 2 + 2 * i] | (raw[r * ww * 2 + 2 * i + 1] << 8)
                     for i in range(ww)] for r in range(nn)]
        return self._exchange(f"SROW {int(y)} {int(x0)} {int(w)} {int(n)}",
                              "SRW", args=[int(y)], timeout=timeout, parse=parse)

    def device_screen(self, w=400, h=240, x0=0, y0=0, rows_per=4, progress=None):
        """Grab the WHOLE device screen from LCD GRAM -- a TRUE screenshot of what
        the scope is physically showing (graticule, traces, menu text, the lot),
        not a host reconstruction. Returns h rows of w raw RGB565 ints. Slow
        (~h/rows_per round-trips); call screenshot.save_device_png() to write a PNG.
        rows_per is bounded by the firmware (2*w*rows_per <= 3200)."""
        rows_per = max(1, min(rows_per, 3200 // (2 * w)))
        rows = []
        y = y0
        while y < y0 + h:
            n = min(rows_per, y0 + h - y)
            rows.extend(self.screen_rows(y, w, n, x0=x0))
            y += n
            if progress:
                progress(len(rows), h)
        return rows

    def measure(self, ch=0, timeout=2.0):
        """Read a channel's on-screen auto-measurements. ch: 0/'A' or 1/'B'.

        Returns an ordered dict {key: 'valUNIT'} for Vpp/Vmax/Vmin/Vavg/Vrms and
        Frq/Cyc/Duty/TwH/TwL -- exactly what the device computes and displays. A
        key reads '----' when there is no measurable signal. Use meas_value() to
        get a numeric (SI base unit) value.
        """
        if isinstance(ch, str):
            ch = MEAS_CH[ch.upper()]
        return self._exchange(f"MEAS {int(ch)}", "MEA", args=[int(ch)], timeout=timeout,
                              parse=lambda t, d: parse_meas_response(t, d)[1])

    def decode_log(self, timeout=2.0):
        """Fetch the LAST on-device protocol decode (UART/SPI/I2C) as text.

        Run the decoder on the device first (hold K3 ~0.7 s, decode, exit); the
        firmware keeps the decoded byte store, so this pulls it back as a text log
        (header + ASCII line + tagged hex line) for saving to PC storage. There is
        no FatFs on the device, so the log rides the control channel and the host
        writes the file. Needs the DLOG firmware; older builds answer 'ERR cmd'."""
        def parse(t, d):
            ln = int(t.split()[1]) if len(t.split()) > 1 else 0
            if CAP_OFF + ln > len(d):
                raise ValueError(f"payload {ln}B at off {CAP_OFF} exceeds sector {len(d)}")
            return d[CAP_OFF:CAP_OFF + ln].split(b"\0", 1)[0].decode("ascii", "replace")
        return self._exchange("DLOG", "DLOG", timeout=timeout, parse=parse)

    def decode(self, protocol="UART", baud=9600, source="A", timeout=10.0):
        """Run ONE protocol decode HEADLESSLY (no front-panel modal) and return the
        decoded bytes -- the same trigger-aligned + auto-timebase engine as the K3
        decode screen, driven over USB so a host/LLM can 'jump into' the decoder.

        protocol: UART | SPI | I2C.  baud: a standard rate (default 9600) or AUTO
        (UART only; 9600/19200/38400/57600/115200). AUTO only frames reliably up to
        19200 at the fixed UART timebase -- prefer naming the rate. source: A|B|C|D
        (UART line; A=default).
        Returns {'baud', 'bytes'(list), 'hex', 'ascii', 'text'}. Needs DDEC firmware.
        The device must be on the normal scope screen (the on-device decode MODAL
        freezes the control channel)."""
        DEC_PROTO = {"UART": 0, "SPI": 1, "I2C": 2}
        DEC_BAUDS = [0, 9600, 19200, 38400, 57600, 115200]
        DEC_SRC   = {"A": 0, "B": 1, "C": 2, "D": 3}
        p = DEC_PROTO[protocol.upper()] if isinstance(protocol, str) else int(protocol)
        if isinstance(baud, str):
            b = 0 if baud.upper() == "AUTO" else DEC_BAUDS.index(int(baud))
        else:
            b = DEC_BAUDS.index(int(baud)) if int(baud) in DEC_BAUDS else 0
        sr = DEC_SRC.get(str(source).upper(), 0)

        def parse(t, d):
            parts = t.split()
            n = int(parts[1]) if len(parts) > 1 else 0
            rate = int(parts[2]) if len(parts) > 2 else 0
            if CAP_OFF + n > len(d):
                raise ValueError(f"payload {n}B at off {CAP_OFF} exceeds sector {len(d)}")
            data = list(d[CAP_OFF:CAP_OFF + n])
            return {"baud": rate, "bytes": data,
                    "hex": " ".join("%02X" % x for x in data),
                    "ascii": "".join(chr(x) if 0x20 <= x < 0x7F else "." for x in data),
                    "text": "".join(chr(x) for x in data
                                     if 0x20 <= x < 0x7F or x in (0x0a, 0x0d, 0x09))}
        return self._exchange(f"DDEC {p} {b} {sr}", "DDC", timeout=timeout, parse=parse)

    def term_buffer(self, timeout=2.0):
        """Fetch the decode SHELL terminal's accumulated text (the green console). It
        persists after the on-device decode modal exits, so this shows exactly what the
        terminal displayed -- the decoded lines + spacing -- without a pixel screenshot
        (the modal freezes the SROW path). Run the decoder in shell view first."""
        def parse(t, d):
            n = int(t.split()[1]) if len(t.split()) > 1 else 0
            if CAP_OFF + n > len(d):
                raise ValueError(f"payload {n}B at off {CAP_OFF} exceeds sector {len(d)}")
            return bytes(d[CAP_OFF:CAP_OFF + n]).decode("ascii", "replace")
        return self._exchange("TBUF", "TBF", timeout=timeout, parse=parse)

    def autoset(self, timeout=12.0):
        """Run the device's one-button AUTO SET (the firmware Correction()-style routine,
        same as a front-panel Run/K1 long-press): finds the live channel(s), picks the
        FINEST non-clipping V/div, centres each trace so no edge is clipped, auto-picks
        the timebase to frame a few cycles, and arms a mid-trace trigger on the strongest
        channel. BLOCKING on the device (a few seconds); the scope shows 'AUTO...'. Needs
        the AUTO firmware; older builds answer 'ERR cmd'. Returns the raw 'OK AUTO' reply."""
        return self._exchange("AUTO", "OK", args=["AUTO"], timeout=timeout)

    def zero(self, timeout=6.0):
        """Zero everything: all four traces + the V/T cursors back to screen centre (the
        front-panel Menu/K2 long-press). Needs the ZERO firmware. Returns 'OK ZERO'."""
        return self._exchange("ZERO", "OK", args=["ZERO"], timeout=timeout)

    def reboot(self):
        """Warm-reboot the device (RST -> NVIC system reset). Reboots into the APP, not
        DFU (the bootloader gates DFU on the physical Pause-at-power-on, so DFU can't be
        entered from software). Fire-and-forget: the device resets before replying, so
        there is no response -- re-`ping()` after ~3 s to confirm it's back."""
        try:
            self._write_cmd("RST")
        except OSError:
            pass
        return "RST sent (device resets; re-ping to confirm)"

    def position(self, ch, val):
        """Set track <ch> vertical position Yn[ch] (5..195 px). ch: 'A'/'B'/0..3.
        This knob lives in Yn[], not a Menu item, so it is only reachable here --
        use it to move a trace on-screen (e.g. centre a DC-coupled square)."""
        n = MEAS_CH[str(ch).upper()] if str(ch).upper() in MEAS_CH else int(ch)
        return self._exchange(f"YN {int(n)} {int(val)}", "OK", args=["YN", int(n)])

    def trigger_level(self, ch, val):
        """Set track <ch> trigger level Vt[ch] (0..255) AND select <ch> as the
        single active trigger source. ch: 'A'/'B'/0..3. The scope triggers on ONE
        channel at a time (Menu[V_T].Src); this command makes <ch> that channel, so
        the level you set is the one that arms the trigger. Pair with TRG (edge
        type) + SYN mode. Vt[] is a side array (not a Menu item), so write-only."""
        n = MEAS_CH[str(ch).upper()] if str(ch).upper() in MEAS_CH else int(ch)
        return self._exchange(f"VT {int(n)} {int(val)}", "OK", args=["VT", int(n)])

    def calibrate(self, timeout=40.0):
        """Run the device's factory zero-offset auto-calibration (Correction()).

        Recomputes the per-range Diff[] offsets + Slope[] so the trace baseline no
        longer jumps when the V/div range changes. BLOCKING on the device (~15 s) --
        the scope shows 'Correction....' while it runs. Leave the inputs
        open/grounded first (the routine assumes no applied signal). Same routine as
        the front-panel K4+K3 combo. Needs the CAL firmware; older builds answer
        'ERR cmd'. Returns the raw 'OK CAL' reply text."""
        return self._exchange("CAL", "OK", args=["CAL"], timeout=timeout)

    def get_diff(self, ch, rng):
        """Read Diff[ch][range], the per-range zero-offset coefficient (0..1023).
        ch: 0/'A' or 1/'B'. rng: 0..9 (10mV,20mV,50mV,0.1V,0.2V,0.5V,1V,2V,5V,10V).
        Needs the GDIF firmware."""
        c = MEAS_CH[str(ch).upper()] if str(ch).upper() in MEAS_CH else int(ch)
        return self._exchange(f"GDIF {int(c)} {int(rng)}", "DIF", args=[int(c), int(rng)],
                              parse=lambda t, d: int(t.split()[3]))

    def set_diff(self, ch, rng, val):
        """Set Diff[ch][range]=val (0..1023) and re-apply it live -- trims a range's
        baseline offset with more authority than the on-device CAL knob. ch: 0/'A' or
        1/'B'. Persist with a device menu save (K4+K2) / AutoSave. Needs SDIF firmware."""
        c = MEAS_CH[str(ch).upper()] if str(ch).upper() in MEAS_CH else int(ch)
        return self._exchange(f"SDIF {int(c)} {int(rng)} {int(val)}", "OK",
                              args=["DIF", int(c), int(rng)])

    # vertical ranges fine -> coarse (index into VALUES["RNA"]) for autoscale.
    _RANGES = ["0.2V", "0.5V", "1V", "2V", "5V", "10V"]

    def autoscale(self, ch="A", coupling="AC", settle=1.2):
        """Put a channel's trace fully on-screen so its measurements are valid.

        The auto-measurements (Vmin/Vrms/Frq/Cyc/Duty) only read correctly when the
        whole waveform is within the visible band; a clipped trace yields the
        firmware's overflow marker and -- worse -- false edges that wreck the
        frequency/duty reading. This sets the coupling (AC centres the trace) and
        picks the finest V/div at which the measurement itself comes back clean
        (Vmax AND Vmin are real voltages, not the bare overflow value). Returns the
        chosen range name. ch: 'A'/'B' (or 0/1).
        """
        ch0 = (MEAS_CH[str(ch).upper()] == 0)
        cpit, rnit, trk = ("CPA", "RNA", "CHA") if ch0 else ("CPB", "RNB", "CHB")
        self.set(cpit, VALUES[cpit].index(coupling.upper()))
        self.set("RUN", 1)

        def clean(v):                                     # a real voltage, not overflow
            return isinstance(v, str) and v.rstrip().endswith("V")

        chosen = self._RANGES[-1]
        for rng in self._RANGES:
            self.set(rnit, VALUES[rnit].index(rng))
            time.sleep(settle)                            # let AC baseline settle
            self.capture(trk); time.sleep(0.3)            # flush one stale frame
            chosen = rng
            try:
                m = self.measure(ch)
            except (TimeoutError, ValueError):
                continue
            if clean(m.get("Vmax")) and clean(m.get("Vmin")):
                break                                     # on-screen + measurable
        return chosen

    def snapshot(self):
        """Grab everything needed to render a device-faithful screenshot: the
        on-screen traces of the enabled tracks, the per-channel measurements, and
        the key menu state. Returns a plain dict (no rendering deps)."""
        menu = {it: self.get(it) for it in
                ("CPA", "RNA", "CPB", "RNB", "TIM", "OUT", "FRQ", "SYN", "TRG",
                 "T3S", "T4S", "RUN")}
        tracks, names = {}, ["CHA", "CHB"]
        if menu["T3S"] != 0:
            names.append("TRK3")
        if menu["T4S"] != 0:
            names.append("TRK4")
        for nm in names:
            tracks[nm] = self.capture(nm)
        meas = {}
        for ch in ("A", "B"):
            try:
                meas[ch] = self.measure(ch)
            except (TimeoutError, ValueError):
                pass
        return {"tracks": tracks, "meas": meas, "menu": menu,
                "labels": {it: (VALUES[it][menu[it]] if it in VALUES
                                and 0 <= menu[it] < len(VALUES[it]) else menu[it])
                           for it in menu}}


def _resolve_value(item, v):
    names = VALUES.get(item.upper())
    if names and not str(v).lstrip("-").isdigit():
        up = [n.upper() for n in names]
        if v.upper() not in up:
            raise SystemExit(f"unknown value {v!r} for {item} (try --list)")
        return up.index(v.upper())
    return int(v)


def main():
    ap = argparse.ArgumentParser(description="DS213 scope host control (Transport A')")
    ap.add_argument("--dev", help="serial port or disk (default: find it)"); ap.add_argument("--list", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("set");  s.add_argument("item"); s.add_argument("value")
    s = sub.add_parser("seti"); s.add_argument("idx", type=int); s.add_argument("val", type=int)
    s = sub.add_parser("get");  s.add_argument("item")
    s = sub.add_parser("capture", help="snapshot a waveform track -> CSV/stdout")
    s.add_argument("trk", nargs="?", default="CHA",
                   help="0/CHA 1/CHB 2/TRK3 3/TRK4 (default CHA)")
    s.add_argument("-o", "--out", help="write samples to this CSV file")
    sub.add_parser("capall", help="snapshot all 4 tracks in one round-trip (CAPA firmware)")
    sub.add_parser("scrn", help="probe LCD GRAM read-back (SCRN firmware): is a true screenshot possible?")
    s = sub.add_parser("devshot", help="TRUE device-screen screenshot from LCD GRAM (SROW firmware)")
    s.add_argument("-o", "--out", default="ds213_device_screen.png", help="output PNG path")
    s.add_argument("-W", "--width", type=int, default=400, help="screen width (default 400)")
    s.add_argument("-H", "--height", type=int, default=240, help="screen height (default 240)")
    s = sub.add_parser("record", help="record without gaps over the serial port -> CSV in volts")
    s.add_argument("-r", "--rate", type=float, default=10000, help="samples/s (default 10000; over 30000 slows the scope's screen)")
    s.add_argument("-s", "--seconds", type=float, default=5, help="length (default 5)")
    s.add_argument("--channels", default="ALL", choices=["ALL", "AC", "BD"], help="a pair allows higher rates (default ALL)")
    s.add_argument("-o", "--out", default="ds213_record.csv", help="output CSV path")
    s = sub.add_parser("measure", help="read a channel's auto-measurements")
    s.add_argument("ch", nargs="?", default="A", help="A/0 or B/1 (default A)")
    s = sub.add_parser("autoscale", help="put a channel's trace on-screen (for valid measurement)")
    s.add_argument("ch", nargs="?", default="A", help="A/0 or B/1 (default A)")
    s.add_argument("--coupling", default="AC", help="AC (centres trace) or DC")
    s = sub.add_parser("screenshot", help="render a device-faithful PNG of the scope view")
    s.add_argument("-o", "--out", default="ds213_screenshot.png", help="output PNG path")
    s = sub.add_parser("ypos", help="set a track's vertical position Yn[ch] (5..195)")
    s.add_argument("ch"); s.add_argument("val", type=int)
    s = sub.add_parser("trig", help="set a track's trigger level Vt[ch] (0..255)")
    s.add_argument("ch"); s.add_argument("val", type=int)
    sub.add_parser("calibrate", help="run zero-offset auto-calibration (CAL firmware); ~15 s, leave inputs open")
    s = sub.add_parser("getdiff", help="read Diff[ch][range] zero-offset coeff (GDIF firmware)")
    s.add_argument("ch", help="A/0 or B/1"); s.add_argument("range", type=int, help="0..9 (10mV..10V)")
    s = sub.add_parser("setdiff", help="set Diff[ch][range]=val 0..1023 and apply live (SDIF firmware)")
    s.add_argument("ch"); s.add_argument("range", type=int); s.add_argument("val", type=int)
    s = sub.add_parser("decode-log", help="fetch the last on-device protocol decode as text (DLOG firmware)")
    s.add_argument("-o", "--out", help="write the log to this file (default: stdout)")
    s = sub.add_parser("decode", help="run ONE headless protocol decode over USB (DDEC firmware)")
    s.add_argument("--proto", default="UART", help="UART|SPI|I2C (default UART)")
    s.add_argument("--baud", default="9600", help="9600 (default)/19200/38400/57600/115200 or AUTO (UART)")
    s.add_argument("--src", default="A", help="UART source line A|B|C|D (default A)")
    s.add_argument("-n", type=int, default=1, help="repeat N captures (default 1)")
    sub.add_parser("autoset", help="run firmware AUTO SET: auto V/div + time/div + centre + trigger (AUTO firmware)")
    sub.add_parser("zero", help="zero all traces + cursors to screen centre (ZERO firmware)")
    sub.add_parser("reboot", help="warm-reboot the app (RST; reboots into APP, not DFU)")
    sub.add_parser("ping")
    sub.add_parser("version", help="the firmware's version number")
    a = ap.parse_args()

    if a.list:
        print("items:", ", ".join(f"{k}={v}" for k, v in ITEMS.items()))
        for it, names in VALUES.items():
            print(f"  {it}:", ", ".join(f"{i}:{n}" for i, n in enumerate(names)))
        return

    sc = open_scope(a.dev)
    print(f"# {sc.where()}")
    if a.cmd == "ping":
        print(sc.ping())
    elif a.cmd == "version":
        print(sc.version() or "unknown: the firmware has no version command")
    elif a.cmd == "autoset":
        print("# AUTO SET (auto V/div + time/div + centre + trigger, ~few s)...")
        try:
            print(sc.autoset())
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"autoset failed: {e}\n(needs the AUTO firmware flashed)")
    elif a.cmd == "zero":
        try:
            print(sc.zero())
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"zero failed: {e}\n(needs the ZERO firmware flashed)")
    elif a.cmd == "reboot":
        print(sc.reboot())
    elif a.cmd == "calibrate":
        print("# calibrating (zero-offset, ~15 s) -- leave inputs open/grounded...")
        try:
            print(sc.calibrate())
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"calibrate failed: {e}\n(needs the CAL firmware flashed; "
                             f"older firmware answers 'ERR cmd')")
    elif a.cmd == "get":
        print(sc.get(a.item))
    elif a.cmd == "capture":
        trk = a.trk if not str(a.trk).isdigit() else int(a.trk)
        try:
            samples = sc.capture(trk)
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"capture failed: {e}\n(needs the G3b firmware flashed; "
                             f"run build.sh then DFU-flash build/DS213_GCC.hex)")
        valid = [v for v in samples if v != NODATA]
        lo, hi = (min(valid), max(valid)) if valid else (0, 0)
        print(f"# trk={trk} n={len(samples)} valid={len(valid)} min={lo} max={hi} "
              f"{'FLAT' if hi == lo else 'varies'}")
        if a.out:
            with open(a.out, "w") as f:
                f.write("i,y\n")
                for i, v in enumerate(samples):
                    f.write(f"{i},{'' if v == NODATA else v}\n")
            print(f"# wrote {a.out}")
        else:
            print(" ".join(str(v) for v in samples))
    elif a.cmd == "capall":
        try:
            allt = sc.capture_all()
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"capall failed: {e}\n(needs the CAPA firmware flashed; "
                             f"older firmware answers 'ERR cap')")
        for nm, s in allt.items():
            valid = [v for v in s if v != NODATA]
            lo, hi = (min(valid), max(valid)) if valid else (0, 0)
            print(f"{nm:5s} n={len(s)} valid={len(valid)} min={lo} max={hi} "
                  f"{'FLAT' if hi == lo else 'varies'}")
    elif a.cmd == "scrn":
        try:
            px = sc.screen_probe()
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"scrn failed: {e}\n(needs the SCRN firmware flashed)")
        uniq = set(px)
        dead = uniq <= {0x0000} or uniq <= {0xFFFF}
        print("# SCRN GRAM read-back probe (16 px, RGB565):")
        print(" ".join(f"{v:04X}" for v in px))
        print(f"# {'DEAD: LCD RD not usable -> true screenshot NOT possible; '
                'use the host reconstruction (screenshot.py).' if dead else 'LIVE: GRAM read returns varied pixels -> a true device screenshot is feasible; '
                'worth building SCRN row-streaming.'}")
    elif a.cmd == "devshot":
        import screenshot as _shot
        import sys as _sys
        def _prog(done, total):
            _sys.stderr.write(f"\r# reading device screen {done}/{total} rows"); _sys.stderr.flush()
        try:
            rows = sc.device_screen(w=a.width, h=a.height, progress=_prog)
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"\ndevshot failed: {e}\n(needs the SROW firmware flashed)")
        _sys.stderr.write("\n")
        size = _shot.save_device_png(rows, a.out)
        print(f"# wrote {a.out} {size}  (true LCD GRAM screenshot)")
    elif a.cmd == "record":
        from ds213record import Recording
        try:
            rec = Recording(sc, a.rate, a.channels)
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"record failed: {e}")
        try:
            want = round(a.seconds * rec.rate)
            while rec.wait(want, 1) < want and not sc._error:
                pass
        except KeyboardInterrupt:
            print("# stopped early")
        finally:
            rec.stop()
        with open(a.out, "w") as f:
            f.writelines(row + "\n" for row in rec.csv_rows())
        print(f"# wrote {a.out}: {len(rec.a)} samples at {rec.rate:.1f}/s, {rec.lost} lost")
    elif a.cmd == "measure":
        try:
            meas = sc.measure(a.ch)
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"measure failed: {e}\n(needs the MEAS firmware flashed; "
                             f"run build.sh then DFU-flash build/DS213_GCC.hex)")
        print(f"# channel {a.ch}")
        for k, v in meas.items():
            print(f"{k:5s} {v}")
    elif a.cmd == "autoscale":
        rng = sc.autoscale(a.ch, coupling=a.coupling)
        print(f"# CH {a.ch}: coupling {a.coupling.upper()}, range -> {rng}")
    elif a.cmd == "getdiff":
        try:
            print(sc.get_diff(a.ch, a.range))
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"getdiff failed: {e}\n(needs the GDIF firmware flashed)")
    elif a.cmd == "setdiff":
        try:
            print(sc.set_diff(a.ch, a.range, a.val))
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"setdiff failed: {e}\n(needs the SDIF firmware flashed)")
    elif a.cmd == "decode-log":
        try:
            log = sc.decode_log()
        except (TimeoutError, ValueError) as e:
            raise SystemExit(f"decode-log failed: {e}\n(needs the DLOG firmware flashed; "
                             f"run the on-device decoder first, hold K3 ~0.7 s)")
        if a.out:
            with open(a.out, "w") as f:
                f.write(log if log.endswith("\n") else log + "\n")
            print(f"# wrote {a.out} ({len(log)} chars)")
        else:
            print(log)
    elif a.cmd == "decode":
        try:
            for _ in range(max(1, a.n)):
                r = sc.decode(a.proto, a.baud, a.src)
                print(f"baud={r['baud']:<6} n={len(r['bytes']):<3} {r['hex']:<32} | {r['ascii']}")
        except (TimeoutError, ValueError, KeyError) as e:
            raise SystemExit(f"decode failed: {e}\n(needs the DDEC firmware flashed; "
                             f"keep the device on the normal scope screen, not the decode modal)")
    elif a.cmd == "ypos":
        print(sc.position(a.ch, a.val))
    elif a.cmd == "trig":
        print(sc.trigger_level(a.ch, a.val))
    elif a.cmd == "screenshot":
        import screenshot as _shot
        snap = sc.snapshot()
        size = _shot.render(snap, a.out)
        print(f"# wrote {a.out} {size}  tracks={list(snap['tracks'])}  "
              f"meas={list(snap['meas'])}")
    elif a.cmd == "seti":
        print(sc.command(f"SET {a.idx} {a.val}"))
    elif a.cmd == "set":
        it = a.item.upper()
        if it not in ITEMS: raise SystemExit(f"unknown item {it!r} (try --list)")
        print(sc.set(it, _resolve_value(it, a.value)))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
