"""Turn this computer's own screen black while the glasses stay on.

X11 has no per-output power-off for a monitor (DPMS `xset dpms force off` blanks every output, the glasses
included, and RandR's --off would remove the desktop the Space shows). What works on every driver without
touching the picture the app captures is the output's gamma (`xrandr --output <main> --brightness 0`): the monitor
renders black and the glasses keep the Space; --brightness 1 puts it back. The output is found by its geometry
(the main screen's rect) in `xrandr --query`.
"""
import re
import subprocess


def outputs(text):
    """{output: (x, y, w, h)} for the connected outputs, from `xrandr --query`."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^(\S+) (connected|disconnected)\b(.*)$", line)
        if m and m.group(2) == "connected":
            g = re.search(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", m.group(3))
            if g:
                out[m.group(1)] = (int(g.group(3)), int(g.group(4)), int(g.group(1)), int(g.group(2)))
    return out


def set_off(deck_rect, off, log=print, query=None, run=None):
    """Put the output at deck_rect (x, y, w, h) on brightness 0 (off) or 1. Returns its name, or None."""
    query = query or _query
    run = run or _run
    name = next((n for n, pos in outputs(query()).items() if pos == tuple(deck_rect)), None)
    if name is None:
        return None
    run(["xrandr", "--output", name, "--brightness", "0" if off else "1"])
    log(f"screen: {name} {'off' if off else 'on'} (brightness {0 if off else 1}; the glasses stay on)")
    return name


def _query():
    return subprocess.run(["xrandr", "--query"], capture_output=True, text=True, timeout=5, check=True).stdout


def _run(args):
    subprocess.run(args, capture_output=True, text=True, timeout=8, check=True)
