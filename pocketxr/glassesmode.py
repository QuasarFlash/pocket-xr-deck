"""The glasses' output mode on X11, picked with xrandr.

A VITURE Luma Ultra after unplugging and plugging back comes back in X's preferred 1920x1080@60 and its lenses
stay black, though the app is drawing there (Xorg sets the mode, the framebuffer has the Space). Setting the
output to 1920x1200@120 shows it again (Mint 22.3, NVIDIA). The glasses' EDID lists 1920x1200 at 120, 90 and 60
Hz; the highest rate is used.
"""
import re
import subprocess

WIDE_MODE = "1920x1200"  # the mode the Luma Ultra shows (Mint/Cinnamon X11, NVIDIA)


def parse(text):
    """{output: {"pos": (x, y, w, h), "mode": current mode or None, "rate": current rate or None,
    "rates": {mode: [rates]}}} for the connected outputs, from `xrandr --query`."""
    out = {}
    cur = None
    for line in text.splitlines():
        m = re.match(r"^(\S+) (connected|disconnected)\b(.*)$", line)
        if m:
            cur = None
            if m.group(2) == "connected":
                g = re.search(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", m.group(3))
                pos = (int(g.group(3)), int(g.group(4)), int(g.group(1)), int(g.group(2))) if g else None
                cur = m.group(1)
                out[cur] = {"pos": pos, "mode": None, "rate": None, "rates": {}}
            continue
        if cur is None:
            continue
        m = re.match(r"^\s+(\d+)x(\d+)\s+([\d.*+ ]+)$", line)
        if not m:
            continue
        mode = "%sx%s" % (m.group(1), m.group(2))
        rates = []
        for tok in m.group(3).split():
            r = re.match(r"^([\d.]+)(\*?)(\+?)$", tok)
            if not r:
                continue
            rate = float(r.group(1))
            rates.append(rate)
            if r.group(2):  # the current one: 60.00*
                out[cur]["mode"], out[cur]["rate"] = mode, rate
        out[cur]["rates"][mode] = rates
    return out


def pick(info, mode=WIDE_MODE):
    """(mode, rate) to put `info` (one output) at, or None when it doesn't offer `mode`."""
    rates = info.get("rates", {}).get(mode)
    if not rates:
        return None
    return mode, max(rates)


def ensure(glasses_rect, log=print, query=None, run=None):
    """Put the output at glasses_rect (x, y, w, h) on 1920x1200 at the highest rate it offers, when it doesn't
    already offer that. Returns True when xrandr was run."""
    query = query or _query
    run = run or _run
    info = parse(query())
    out = None
    for name, i in info.items():
        if i["pos"] == tuple(glasses_rect):
            out = name
            break
    if out is None:
        return False
    want = pick(info[out])
    if want is None:
        return False
    mode, rate = want
    cur = info[out]
    if cur["mode"] == mode and cur["rate"] is not None and abs(cur["rate"] - rate) < 0.01:
        return False
    what = "glasses mode: %s %s@%g -> %s@%g (xrandr)" % (out, cur["mode"], cur["rate"] or 0.0, mode, rate)
    log(what)
    run(["xrandr", "--output", out, "--mode", mode, "--rate", "%g" % rate])
    return True


def _query():
    return subprocess.run(["xrandr", "--query"], capture_output=True, text=True, timeout=5, check=True).stdout


def _run(args):
    subprocess.run(args, capture_output=True, text=True, timeout=8, check=True)
