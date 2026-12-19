"""The Control Center in the glasses offers what the desktop panel does: Show (Deck screen/App windows), the
switches the panel has, the head tracking ones where they apply, and the text size / PC screens steppers."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pocketxr import ui  # noqa: E402

STATE = {"layouts": [], "presets": [], "recording": False, "speed": 5, "curve": 0, "focus": False,
         "source": "apps", "view": "3dof", "steady_ok": False, "deck_too": False, "readability": False,
         "window_depth": False, "xrdriver": True, "xrdriver_on": True, "sixdof": True, "sixdof_on": True,
         "text_scale": 100, "host_screens": 3, "sbs_3d": True, "snap": False, "locked": False,
         "cursor_follows_head": False, "screen_off": False}


def items_by_action(spec, action):
    return [it[5] for it in spec.items if it[4] == action]


def test_show_switches_source_and_view_only_where_steady_is_supported():
    spec = ui.cc_card(STATE)
    assert ("source", "deck") in items_by_action(spec, "panel")
    assert ("source", "apps") in items_by_action(spec, "panel")
    assert ("view", "3dof") not in items_by_action(spec, "panel")  # no Steady on these glasses: no View row
    spec = ui.cc_card(dict(STATE, steady_ok=True))
    assert ("view", "3dof") in items_by_action(spec, "panel")


def test_panel_switches_are_in_the_control_center():
    spec = ui.cc_card(STATE)
    toggles = set(items_by_action(spec, "toggle"))
    assert {"sbs_3d", "snap", "locked", "cursor_follows_head"} <= toggles
    panel = set(items_by_action(spec, "panel"))
    # the switches the panel has and the Control Center lacked; the value sent is the opposite of the current one
    assert ("window_depth", True) in panel and ("deck_too", True) in panel and ("readability", True) in panel
    assert ("screen_off", True) in panel  # off in STATE -> send on
    assert ("xrdriver", False) in panel and ("sixdof", False) in panel  # both on in STATE -> send off


def test_head_tracking_switches_only_where_they_apply():
    base = dict(STATE, xrdriver=False, sixdof=False)
    panel = set(items_by_action(ui.cc_card(base), "panel"))
    assert not any(cmd in ("xrdriver", "sixdof") for cmd, _ in panel)
    # sources with no 6DoF position (or no xrdriver) hide their switch, as in the panel
    assert ("text_size", -1) in panel and ("text_size", 1) in panel
    assert ("host_screens", -1) in panel and ("host_screens", 1) in panel

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
