"""After the view is opened again (replug) the cards are painted anew, not drawn with the freed GL textures."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pocketxr import spaceview as SV  # noqa: E402


def test_forget_textures_drops_the_cards_specs_too():
    sv = SV.SpaceView.__new__(SV.SpaceView)
    sv.tex = {("card", "cc"): (7, 100, 200)}
    sv.card_specs = {"cc": (("cc",), object(), (7, 100, 200))}
    sv.closing = [("launcher", None, None, 0.0)]
    sv.forget_textures()
    assert sv.tex == {} and sv.card_specs == {} and sv.closing == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
