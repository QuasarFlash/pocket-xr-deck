"""The space pointer leaves for the Deck's screen when pushed a little past the left edge of the view."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pocketxr import spaceview as SV  # noqa: E402


class Cap:
    def __init__(self, space_pointer=True):
        self.dx = 0.0
        self.left = 0
        self.space_pointer = space_pointer

    def take_motion(self):
        d, self.dx = (self.dx, 0.0), 0.0
        return d

    def leave_space(self):
        self.left += 1


class App:
    def __init__(self, space_path, follows=True, space_pointer=True):
        self.log = lambda *a: None
        self.space_path = space_path
        self.settings = {"cursor_speed": 5, "cursor_follows_head": follows}
        self.capture = Cap(space_pointer)
        self.head = None
        self.glasses = None


def make(follows=True, space_pointer=True):
    app = App(os.path.join(tempfile.mkdtemp(prefix="pxr-"), "space.json"), follows, space_pointer)
    return app, SV.SpaceView(app)


def frame(sv, app, t, dx):
    app.capture.dx = dx
    sv.frame(t, (1.0, 0.0, 0.0, 0.0), [], (1920, 1080), True)


def test_left_push_leaves_the_space_pointer():
    app, sv = make()
    t = 100.0
    i = -1
    for i in range(40):
        frame(sv, app, t, -30.0)  # 30 px a frame to the left: 1.2 deg at speed 5
        t += 1 / 144
        if app.capture.left:
            break
    assert app.capture.left == 1 and 0 <= i <= 29, (i, sv.cursor, sv.push_left)


def test_reaching_the_edge_alone_does_not_leave():
    app, sv = make()
    t = 100.0
    for _ in range(22):  # 22 x 1.2 = 26.4 deg: just short of the 28 deg limit, no push past it
        frame(sv, app, t, -30.0)
        t += 1 / 144
    assert sv.cursor[0] < SV.CURSOR_LIMIT[0] - 0.5 and app.capture.left == 0 and sv.push_left == 0.0


def test_a_small_right_nudge_takes_back_part_of_the_push():
    app, sv = make()
    t = 100.0
    for _ in range(23):  # 23 x 1.2 = 27.6 deg: just short of the 28 deg limit
        frame(sv, app, t, -30.0)
        t += 1 / 144
    frame(sv, app, t, -20.0)  # 0.8 deg more: passes the limit by 0.4, below LEAVE_PUSH_DEG (1.5)
    t += 1 / 144
    built = sv.push_left
    assert 0.0 < built < SV.LEAVE_PUSH_DEG and app.capture.left == 0, (built, sv.cursor)
    frame(sv, app, t, 5.0)  # 0.2 deg back to the right: takes back 0.2 deg, does not reset it to zero
    t += 1 / 144
    assert 0.0 < sv.push_left < built, (sv.push_left, built)
    for _ in range(10):
        frame(sv, app, t, -30.0)
        t += 1 / 144
        if app.capture.left:
            break
    assert app.capture.left == 1


def test_room_cursor_left_push_leaves_when_the_space_pointer_holds_the_mouse():
    """'Cursor follows head' off ('Cursor sigue la cabeza' apagado, seen in the user's settings): the cursor is
    fixed in the room and pushing it past the left edge used to only bring it back in, so the desktop pointer
    never came back. With the space pointer on, the same push now leaves for the Deck's screen."""
    app, sv = make(follows=False)
    t = 100.0
    i = -1
    for i in range(40):
        frame(sv, app, t, -30.0)
        t += 1 / 144
        if app.capture.left:
            break
    assert app.capture.left == 1 and 0 <= i <= 29, (i, sv.cursor_world, sv.push_left)


def test_room_cursor_without_space_pointer_is_brought_back_not_left():
    app, sv = make(follows=False, space_pointer=False)
    t = 100.0
    for _ in range(60):
        frame(sv, app, t, -30.0)
        t += 1 / 144
    assert app.capture.left == 0
    assert abs(sv.cursor_world[0]) <= SV.CURSOR_LIMIT[0] + 2.0, sv.cursor_world



def test_steamos_keeps_the_longer_push():
    from pocketxr import session
    real = session.steamos
    try:
        session.steamos = lambda: True
        _app, sv = make()
        assert sv._leave_push_deg() == SV.LEAVE_PUSH_DEG_STEAMOS
        session.steamos = lambda: False
        _app, sv = make()
        assert sv._leave_push_deg() == SV.LEAVE_PUSH_DEG
    finally:
        session.steamos = real


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
