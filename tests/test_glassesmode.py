"""The glasses' output mode on X11 (xrandr text): the Luma Ultra at 1920x1200@120."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pocketxr import glassesmode as GM  # noqa: E402

XRANDR = """Screen 0: minimum 8 x 8, current 4480 x 1440, maximum 32767 x 32767
DP-0 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis) 698mm x 393mm
   2560x1440     60.00*+
   1920x1080     60.00
DP-1 disconnected (normal left inverted right x axis y axis)
DP-2 connected 1920x1080+2560+0 (normal left inverted right x axis y axis) 1920mm x 1080mm
   1920x1080     60.00*+ 120.00    90.00
   1920x1200    120.00    90.00    60.00
DP-3 disconnected (normal left inverted right x axis y axis)
"""


def test_parse_outputs_and_current_mode():
    info = GM.parse(XRANDR)
    assert set(info) == {"DP-0", "DP-2"}
    d = info["DP-2"]
    assert d["pos"] == (2560, 0, 1920, 1080)
    assert d["mode"] == "1920x1080" and d["rate"] == 60.0
    assert d["rates"]["1920x1200"] == [120.0, 90.0, 60.0]
    assert info["DP-0"]["pos"] == (0, 0, 2560, 1440)


def test_ensure_sets_1200_at_120_on_the_glasses_output():
    calls = []
    changed = GM.ensure((2560, 0, 1920, 1080), log=lambda m: None, query=lambda: XRANDR, run=calls.append)
    assert changed and calls == [["xrandr", "--output", "DP-2", "--mode", "1920x1200", "--rate", "120"]]


def test_ensure_does_nothing_when_already_there_or_not_offered():
    at_1200 = XRANDR.replace("1920x1080+2560+0 (normal", "1920x1200+2560+0 (normal").replace(
        "   1920x1080     60.00*+ 120.00    90.00", "   1920x1080     60.00+ 120.00    90.00").replace(
        "   1920x1200    120.00    90.00    60.00", "   1920x1200    120.00*   90.00    60.00")
    calls = []
    changed = GM.ensure((2560, 0, 1920, 1200), log=lambda m: None, query=lambda: at_1200, run=calls.append)
    assert not changed and calls == []
    no_wide = "\n".join(l for l in XRANDR.splitlines() if "1200" not in l and "DP-2" not in l)
    changed = GM.ensure((2560, 0, 1920, 1080), log=lambda m: None, query=lambda: no_wide.replace(
        "DP-3 disconnected", "DP-2 connected 1920x1080+2560+0 (normal)\n   1920x1080 60.00*+\nDP-3 disconnected"),
        run=calls.append)
    assert not changed and calls == []
    # another geometry (the main screen) is not the glasses' output
    changed = GM.ensure((0, 0, 2560, 1440), log=lambda m: None, query=lambda: XRANDR, run=calls.append)
    assert not changed and calls == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
