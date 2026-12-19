"""Pocket XR's own screen off: brightness 0 on the output at the Deck screen's rect (the glasses stay on)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pocketxr import screenoff  # noqa: E402

XRANDR = """Screen 0: minimum 8 x 8, current 4480 x 1440, maximum 32767 x 32767
DP-0 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis) 597mm x 336mm
   2560x1440     59.95*+
DP-2 connected 1920x1200+2560+0 (normal left inverted right x axis y axis) 0mm x 0mm
   1920x1200    120.00*+
DP-1 disconnected (normal left inverted right x axis y axis)
"""


def test_outputs_only_connected_with_geometry():
    out = screenoff.outputs(XRANDR)
    assert out == {"DP-0": (0, 0, 2560, 1440), "DP-2": (2560, 0, 1920, 1200)}


def test_set_off_turns_the_main_output_black_and_back():
    calls, logs = [], []
    q = lambda: XRANDR
    run = lambda a: calls.append(a)
    assert screenoff.set_off((0, 0, 2560, 1440), True, log=logs.append, query=q, run=run) == "DP-0"
    assert calls[-1] == ["xrandr", "--output", "DP-0", "--brightness", "0"]
    assert screenoff.set_off((0, 0, 2560, 1440), False, log=logs.append, query=q, run=run) == "DP-0"
    assert calls[-1] == ["xrandr", "--output", "DP-0", "--brightness", "1"]
    # the glasses output is not touched
    assert all("DP-2" not in c for c in calls)
    assert logs


def test_unknown_rect_does_nothing():
    calls = []
    assert screenoff.set_off((9000, 0, 10, 10), True, log=lambda m: None, query=lambda: XRANDR,
                             run=lambda a: calls.append(a)) is None
    assert calls == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
