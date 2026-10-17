#!/usr/bin/env python3
"""screenshot - render a device-faithful PNG from a Scope.snapshot().

The DS213 has no readable framebuffer over the control channel, so this rebuilds
the scope view from what IS readable: the on-screen pixel traces (CAP, one per
enabled track, exactly the Y positions the device draws) plus the live menu state
and auto-measurements (MEAS). The result is a grid + colored waveforms + a readout
strip -- a validation screenshot that shows what the scope is displaying.

Pure renderer (PIL only); the data comes from ds213ctl.Scope.snapshot(). Use via
`ds213ctl.py screenshot -o shot.png` or the mcp_factory `scope_screenshot` tool.
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

X_SIZE = 360           # CAP trace length (samples / on-screen X pixels)
Y_SIZE = 200           # CAP Y-pixel range; device origin is bottom (0=bottom ..
                       # 200=top), so renderers plot (Y_SIZE - y) to match the screen
NODATA = 255

# per-manual channel colors (II. Interface Introduction): A blue, B yellow,
# C purple, D green. Tuned for visibility on the black graticule.
TRACK_STYLE = {
    "CHA":  ((80, 160, 255), "CH A"),
    "CHB":  ((255, 220, 60), "CH B"),
    "TRK3": ((220, 110, 230), "CH C"),
    "TRK4": ((90, 220, 120), "CH D"),
}
MEAS_ORDER = ["Vpp", "Vmax", "Vmin", "Vavg", "Vrms", "Frq", "Cyc", "Duty"]


def _font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render(snapshot, path, scale=2):
    """Render snapshot dict -> PNG at `path`. Returns (width, height)."""
    img = render_image(snapshot, scale)
    img.save(path)
    return img.size


def render_bytes(snapshot, scale=2):
    """Render snapshot dict -> PNG bytes (for serving over HTTP, no temp file)."""
    from io import BytesIO
    buf = BytesIO()
    render_image(snapshot, scale).save(buf, format="PNG")
    return buf.getvalue()


def device_image(rows):
    """Build a PIL Image from raw LCD GRAM rows (ds213ctl.device_screen) -- a TRUE
    screenshot of what the scope is physically showing. `rows` is h lists of w
    RGB565 ints read straight off the panel. Two panel quirks are undone here:
    - BGR565 channel order (Draw.h: RED=0x001F, BLUE=0xF800) -> swap R/B.
    - GRAM reads come out bottom-to-top (panel origin bottom-left) -> flip Y so the
      viewer sees it upright (DS213 shows the menu bar at top, measurements bottom).
    """
    h = len(rows)
    w = len(rows[0]) if h else 0
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y, row in enumerate(rows):
        for x, v in enumerate(row):
            r = (v & 0x1F) << 3                  # low 5 bits = red (BGR565)
            g = ((v >> 5) & 0x3F) << 2
            b = ((v >> 11) & 0x1F) << 3
            px[x, h - 1 - y] = (r | r >> 5, g | g >> 6, b | b >> 5)   # expand to 8-bit
    return img


def save_device_png(rows, path):
    """Write a TRUE device screenshot (device_image) to `path`. Returns (w, h)."""
    img = device_image(rows)
    img.save(path)
    return img.size


def device_png_bytes(rows):
    """TRUE device screenshot as PNG bytes (for serving over HTTP)."""
    from io import BytesIO
    buf = BytesIO()
    device_image(rows).save(buf, format="PNG")
    return buf.getvalue()


def render_image(snapshot, scale=2):
    """Build and return the PIL Image for a snapshot (shared by render/render_bytes)."""
    tracks = snapshot.get("tracks", {})
    meas = snapshot.get("meas", {})
    lab = snapshot.get("labels", snapshot.get("menu", {}))

    pad = 8 * scale
    gw, gh = X_SIZE * scale, Y_SIZE * scale          # graticule pixel size
    head_h = 18 * scale
    foot_h = 60 * scale
    W = gw + 2 * pad
    H = head_h + gh + foot_h + 2 * pad
    gx0, gy0 = pad, pad + head_h

    img = Image.new("RGB", (W, H), (8, 10, 14))
    d = ImageDraw.Draw(img)
    f_small = _font(9 * scale)
    f_tiny = _font(8 * scale)

    # ---- header: timebase / ranges / generator ----------------------------
    hdr = (f"TIM {lab.get('TIM','?')}/div   "
           f"A:{lab.get('CPA','?')} {lab.get('RNA','?')}   "
           f"B:{lab.get('CPB','?')} {lab.get('RNB','?')}   "
           f"GEN {lab.get('OUT','?')} {lab.get('FRQ','?')}   "
           f"SYN {lab.get('SYN','?')}   {lab.get('RUN','?')}")
    d.text((pad, pad), hdr, fill=(200, 210, 220), font=f_small)

    # ---- graticule --------------------------------------------------------
    d.rectangle([gx0, gy0, gx0 + gw, gy0 + gh], outline=(60, 70, 80))
    for i in range(1, 12):                            # vertical divisions
        x = gx0 + gw * i // 12
        d.line([x, gy0, x, gy0 + gh], fill=(28, 34, 40))
    for i in range(1, 8):                             # horizontal divisions
        y = gy0 + gh * i // 8
        d.line([gx0, y, gx0 + gw, y], fill=(28, 34, 40))
    d.line([gx0, gy0 + gh // 2, gx0 + gw, gy0 + gh // 2], fill=(45, 55, 64))

    # ---- traces -----------------------------------------------------------
    for name, samples in tracks.items():
        color, _ = TRACK_STYLE.get(name, ((200, 200, 200), name))
        seg = []
        for x, y in enumerate(samples):
            if y == NODATA or y > Y_SIZE:
                if len(seg) > 1:
                    d.line(seg, fill=color, width=scale)
                seg = []
                continue
            seg.append((gx0 + x * scale, gy0 + (Y_SIZE - y) * scale))
        if len(seg) > 1:
            d.line(seg, fill=color, width=scale)

    # ---- footer: per-channel measurements, full-width stacked rows --------
    fy = gy0 + gh + 4 * scale
    row_h = 11 * scale
    for ch in ("A", "B"):
        m = meas.get(ch)
        color = TRACK_STYLE["CHA" if ch == "A" else "CHB"][0]
        if not m:
            d.text((pad, fy), f"CH {ch}: (no signal / measurement)",
                   fill=color, font=f_tiny)
            fy += row_h
            continue
        cells = [f"{k}={m.get(k, '----')}" for k in MEAS_ORDER if k in m]
        d.text((pad, fy), f"CH {ch}  " + "   ".join(cells[:4]), fill=color, font=f_tiny)
        d.text((pad, fy + row_h), "      " + "   ".join(cells[4:]),
               fill=color, font=f_tiny)
        fy += 2 * row_h

    return img


if __name__ == "__main__":          # quick self-render from a synthetic snapshot
    import math
    demo = {
        "tracks": {"CHA": [int(100 + 80 * math.sin(x / 12)) for x in range(X_SIZE)],
                   "CHB": [60 if (x // 18) % 2 else 150 for x in range(X_SIZE)]},
        "meas": {"A": {"Vpp": "1.60V", "Vmax": "1.80V", "Vmin": "0.20V",
                       "Vavg": "1.00V", "Vrms": "1.13V", "Frq": "13.3KHz",
                       "Cyc": "75.0uS", "Duty": "50%"}},
        "labels": {"TIM": "20uS", "CPA": "AC", "RNA": "2V", "CPB": "AC",
                   "RNB": "2V", "OUT": "SQR", "FRQ": "20KHz", "SYN": "AUTO",
                   "RUN": "SMPL"},
    }
    print("wrote demo:", render(demo, "screenshot_demo.png"))
