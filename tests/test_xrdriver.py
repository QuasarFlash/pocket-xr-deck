"""XR Linux Driver's OpenTrack UDP pose (xrdriver.py) and its way into the head fusion: no glasses, no driver."""
import math
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pocketxr import fusion, space as S, xrdriver  # noqa: E402


def fwd_angles(q):
    return S.angles(fusion.qrot(q, (0.0, 0.0, -1.0)))


def driver_euler(q_nwu):
    """XR Linux Driver's quaternion_to_euler_zyx() (its src/imu.c), to check our inverse against."""
    w, x, y, z = q_nwu
    sinp = 2.0 * (w * y - z * x)
    if abs(sinp) >= 1.0:
        pitch = math.degrees(math.copysign(math.pi / 2, sinp))
        yaw = math.degrees(math.atan2(2 * (w * z + x * y), 2 * (w * x - y * z)))
        roll = 0.0
    else:
        pitch = math.degrees(math.asin(sinp))
        yaw = math.degrees(math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))
        roll = math.degrees(math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y)))
    return yaw, pitch, roll


def test_parse_packets():
    vals = (0.12, -0.34, 0.56, -109.94, 12.34, 6.9)
    e = xrdriver.parse(struct.pack("<6d", *vals))  # 48 bytes: six doubles only
    assert e is not None and e[:6] == vals and e[6] is None, e
    e = xrdriver.parse(struct.pack("<6dI", *vals, 4242))  # 52 bytes, as seen on XR Linux Driver 2.12.2
    assert e is not None and e[:6] == vals and e[6] == 4242, e
    assert xrdriver.parse(b"\x00" * 47) is None
    assert xrdriver.parse(struct.pack("<6d", 0.0, 0.0, 0.0, float("nan"), 0.0, 0.0)) is None
    assert xrdriver.parse(struct.pack("<6d", 0.0, 0.0, 0.0, float("inf"), 0.0, 0.0)) is None
    assert xrdriver.port_of(None) == 4242 and xrdriver.port_of(4242) == 4242 and xrdriver.port_of("5000") == 5000
    assert xrdriver.port_of(0) == 4242 and xrdriver.port_of(70000) == 4242 and xrdriver.port_of("x") == 4242


def test_orientation_axes():
    q = xrdriver.quaternion(0.0, 0.0, 0.0)
    assert all(abs(a - b) < 1e-9 for a, b in zip(q, (1.0, 0.0, 0.0, 0.0))), q
    # The driver's yaw positive turns left (NWU): Pocket XR's yaw positive turns left.
    yaw, pitch = fwd_angles(xrdriver.quaternion(30.0, 0.0, 0.0))
    assert abs(yaw - 30.0) < 1e-6 and abs(pitch) < 1e-6, (yaw, pitch)
    # The driver's pitch positive looks down (outputs.c: "positive yaw/pitch values move left/down"), Pocket XR's
    # pitch positive looks up: a driver pitch of +20 is a Pocket XR pitch of -20.
    yaw, pitch = fwd_angles(xrdriver.quaternion(0.0, 20.0, 0.0))
    assert abs(yaw) < 1e-6 and abs(pitch + 20.0) < 1e-6, (yaw, pitch)
    # The driver's roll positive (about north) leans the head's up to its right: +x in Pocket XR's head axes.
    up = fusion.qrot(xrdriver.quaternion(0.0, 0.0, 10.0), (0.0, 1.0, 0.0))
    assert abs(math.degrees(math.asin(max(-1.0, min(1.0, up[0])))) - 10.0) < 1e-6, up


def test_quaternion_inverts_the_driver_euler():
    # q = qz(yaw) qy(pitch) qx(roll) in NWU, read back by the driver's own euler extraction, is the same pose.
    for want in ((35.0, -12.0, 7.0), (-109.94, 12.34, 6.9), (170.0, 45.0, -30.0)):
        qp = xrdriver.quaternion(*want)
        q_nwu = fusion.qmul(fusion.qmul(xrdriver._M, qp), xrdriver._MI)
        got = driver_euler(q_nwu)
        assert all(abs((a - b + 180.0) % 360.0 - 180.0) < 1e-6 for a, b in zip(got, want)), (want, got)


def test_pose_reader_over_udp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    got, lines, done = [], [], threading.Event()

    def on_pose(q, pos):
        got.append((q, pos))
        done.set()

    r = xrdriver.PoseReader(on_pose, log=lines.append, host="127.0.0.1", port=port, sock=s)
    r.start()
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.sendto(b"junk", ("127.0.0.1", port))
    tx.sendto(struct.pack("<6dI", 0.01, -0.02, 0.03, 30.0, 0.0, 0.0, 1), ("127.0.0.1", port))
    try:
        assert done.wait(2.0), lines
        assert r.port == port
        assert len(got) == 1 and r.reports == 1 and r.bad == 1, (len(got), r.reports, r.bad)
        q, pos = got[0]
        yaw, pitch = fwd_angles(q)
        assert abs(yaw - 30.0) < 1e-6 and abs(pitch) < 1e-6, (yaw, pitch)
        # Position in metres: the driver's display distance units (2.54 m on VITURE) times x, y, z.
        assert all(abs(a - b) < 1e-9 for a, b in zip(pos, (0.01 * 2.54, -0.02 * 2.54, 0.03 * 2.54))), pos
        assert r.connected_to and "XR Linux Driver 127.0.0.1:" in r.connected_to
        assert any("listening on 127.0.0.1:%d" % port in m for m in lines), lines
        assert any("not understood (4 bytes" in m for m in lines), lines
        assert any("pose packets" in m for m in lines), lines
    finally:
        r.stop = True
        r.join(2.0)
        tx.close()
    assert xrdriver.position_scale("viture") == 2.54 and xrdriver.position_scale("aura") == 4.064
    assert xrdriver.position_scale("other") == 2.54


def test_headfusion_pose_and_recentre():
    h = fusion.HeadFusion("aura")
    h.recentre(follow_tilt=True)  # what the app does for the driver's pose: level and straight ahead at the start
    q0 = xrdriver.quaternion(-110.0, 12.0, 6.0)
    h.pose(q0)
    yaw, pitch = fwd_angles(h.view())
    assert abs(yaw) < 1e-6 and abs(pitch) < 1e-6, (yaw, pitch)  # the driver's north and tilt, recentred away
    assert h.count == 1 and h.last_gyro == (0.0, 0.0, 0.0)
    # A level head turned 25 degrees to the left in the driver's frame: the view turns 25 degrees left too.
    h2 = fusion.HeadFusion("aura")
    h2.recentre(follow_tilt=True)
    h2.pose(xrdriver.quaternion(-110.0, 0.0, 0.0))
    h2.pose(xrdriver.quaternion(-110.0 + 25.0, 0.0, 0.0))
    yaw, pitch = fwd_angles(h2.view())
    assert abs(yaw - 25.0) < 1e-6 and abs(pitch) < 1e-6, (yaw, pitch)
    # Recentre: the new heading becomes straight ahead.
    h2.recentre(yaw_deg=0.0, follow_tilt=True)
    h2.pose(xrdriver.quaternion(-110.0 + 25.0, 0.0, 0.0))
    yaw, pitch = fwd_angles(h2.view())
    assert abs(yaw) < 1e-6 and abs(pitch) < 1e-6, (yaw, pitch)
    assert h2.count == 3


def test_headfusion_position_and_recentre():
    h = fusion.HeadFusion("aura")
    h.recentre(follow_tilt=True)
    q0 = xrdriver.quaternion(-110.0, 0.0, 0.0)
    h.pose(q0, (0.5, 0.0, 1.0))
    assert h.position() == (0.0, 0.0, 0.0)  # the first pose (the recentre) is the Space's middle
    # Stepping 0.2 m to the head's right: the driver's position is in its fixed axes, the head is turned -110
    # degrees in them; in the view's axes (the head faces forward there) that is 0.2 m to the right.
    right = fusion.qrot(q0, (1.0, 0.0, 0.0))
    moved = (0.5 + 0.2 * right[0], 0.2 * right[1], 1.0 + 0.2 * right[2])
    h.pose(q0, moved)
    p = h.position()
    assert abs(p[0] - 0.2) < 1e-6 and abs(p[1]) < 1e-6 and abs(p[2]) < 1e-6, p
    # Recentre: the head's place becomes the Space's middle again.
    h.recentre(yaw_deg=0.0, follow_tilt=True)
    h.pose(q0, moved)
    assert h.position() == (0.0, 0.0, 0.0)
    # The gyro fusion has no position: always (0, 0, 0).
    g = fusion.HeadFusion("aura")
    for i in range(1, 3000):
        g.report(i * 1_000_000, (0.0, 0.0, 0.0), (0.0, 9.8, 0.0))
    assert g.position() == (0.0, 0.0, 0.0)


def test_surface_uv_from_a_moved_head():
    p = S.Pose(yaw=0.0, pitch=0.0, distance=2.0, wdeg=30.0, hdeg=20.0)
    u, v, d = S.surface_uv(p, (0.0, 0.0, -1.0))
    assert abs(u - 0.5) < 1e-9 and abs(v - 0.5) < 1e-9 and abs(d - 2.0) < 1e-9
    # The head moved 0.5 m right of the middle, looking straight ahead: the same ray meets the window 0.5 m right
    # of its middle (parallax), at the same depth.
    u2, v2, d2 = S.surface_uv(p, (0.0, 0.0, -1.0), (0.5, 0.0, 0.0))
    assert u2 > 0.5 and abs(v2 - 0.5) < 1e-9 and abs(d2 - 2.0) < 1e-9, (u2, v2, d2)
    w = S.deg_to_m(p.wdeg, p.distance)
    assert abs((u2 - 0.5) * w - 0.5) < 1e-9, (u2, w)
    # From there, a ray through the window's middle meets it at (0.5, 0.5), at the true distance along the ray.
    n = math.hypot(0.5, 2.0)
    uc, vc, dc = S.surface_uv(p, (-0.5 / n, 0.0, -2.0 / n), (0.5, 0.0, 0.0))
    assert abs(uc - 0.5) < 1e-6 and abs(vc - 0.5) < 1e-6 and abs(dc - n) < 1e-6, (uc, vc, dc)
    # An origin in the middle is the old behaviour; a curved window still meets the ray off its middle.
    assert S.surface_uv(p, (0.0, 0.0, -1.0), (0.0, 0.0, 0.0)) == S.surface_uv(p, (0.0, 0.0, -1.0))
    c = S.Pose(yaw=0.0, pitch=0.0, distance=2.0, wdeg=30.0, hdeg=20.0, curve=S.CURVE_MAX)
    u3, v3, d3 = S.surface_uv(c, (0.0, 0.0, -1.0), (0.5, 0.0, 0.0))
    assert u3 > 0.5 and d3 > 0, (u3, v3, d3)


def test_recentre_takes_the_roll_from_a_pose_source():
    # xrdriver's pose (glasses' orientation in NWU from VIO) worn slightly tilted: a recentre with follow_roll
    # (what app.py passes for the driver source) leaves the horizon straight.
    h = fusion.HeadFusion("aura")
    h.recentre(follow_tilt=True, follow_roll=True)
    h.pose(xrdriver.quaternion(-110.0, 12.0, 8.0))
    fwd = fusion.qrot(h.view(), (0.0, 0.0, -1.0))
    up = fusion.qrot(h.view(), (0.0, 1.0, 0.0))
    yaw, pitch = S.angles(fwd)
    assert abs(yaw) < 1e-6 and abs(pitch) < 1e-6, (yaw, pitch)
    assert abs(up[0]) < 1e-6 and up[1] > 0, up  # level horizon
    # Without follow_roll (the gyro fusion's recentre) the glasses' roll stays in the view, as before.
    h2 = fusion.HeadFusion("aura")
    h2.recentre(follow_tilt=True)
    h2.pose(xrdriver.quaternion(-110.0, 0.0, 8.0))
    up2 = fusion.qrot(h2.view(), (0.0, 1.0, 0.0))
    assert abs(up2[0]) > 0.05, up2


def test_head_position_switch():
    h = fusion.HeadFusion("aura")
    h.recentre(follow_tilt=True, follow_roll=True)
    q = xrdriver.quaternion(0.0, 0.0, 0.0)
    h.pose(q, (0.0, 0.0, 0.0))
    h.pose(q, (0.3, 0.0, 0.0))
    assert abs(h.position()[0] - 0.3) < 1e-9
    h.follow_position = False  # the panel's "Head position (6DoF)" switch off: 3DoF only
    assert h.position() == (0.0, 0.0, 0.0)
    h.follow_position = True
    assert abs(h.position()[0] - 0.3) < 1e-9
    h.recentre_position()  # turned on again: where the head is now is the middle, no jump
    assert h.position() == (0.0, 0.0, 0.0)
    assert xrdriver.PoseReader.provides_position


def test_viture_luma_ultra_uses_xrdriver():
    from pocketxr import app, glasses as gmod, hidimu
    real = hidimu.hidraw_nodes
    try:
        hidimu.hidraw_nodes = lambda vendor, product=None: []  # a Luma Ultra: vendor specific interface, no hidraw
        g = gmod.Glasses("VITURE Luma Ultra XR GLASSES", "viture", 0x35CA, 0x1104)
        assert g.family == "viture" and not app.App._own_viture_imu(g)

        class S:
            _own_viture_imu = staticmethod(app.App._own_viture_imu)

        assert app.App._xrdriver_applicable(S(), g)
        hidimu.hidraw_nodes = lambda vendor, product=None: [(0, "/dev/hidraw0", 0x1104)]  # HID nodes present
        assert app.App._own_viture_imu(g) and not app.App._xrdriver_applicable(S(), g)
        assert not app.App._xrdriver_applicable(S(), gmod.Glasses("XREAL Air", "air", 0x3318, 0x0424))
    finally:
        hidimu.hidraw_nodes = real
    assert "xrdriver_tracking" in app.DEFAULTS and "xrdriver_port" in app.DEFAULTS
    assert app.DEFAULTS["xrdriver_tracking"] is None  # on by default where it applies
    assert app.DEFAULTS["sixdof"] is True  # head position drawn while on; the panel's switch turns it off


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_replug_reader_frees_the_udp_port_for_the_next_one():
    """Glasses unplugged and plugged back: the app stops the old reader and starts a new one on the same port.
    Setting stop alone left the old thread in recv holding the socket, so the new reader failed with
    EADDRINUSE and the head tracking came back with no pose (seen 17:05:23: 'UDP socket 127.0.0.1:4242 failed
    ([Errno 98] Address already in use)'). close() frees it at once."""
    s1 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s1.bind(("127.0.0.1", 0))
    port = s1.getsockname()[1]
    got1, lines = [], []
    r1 = xrdriver.PoseReader(lambda q, pos: got1.append(pos), log=lines.append, host="127.0.0.1", port=port, sock=s1)
    r1.start()
    time.sleep(0.15)
    r1.close()
    got2, done2 = [], threading.Event()
    r2 = xrdriver.PoseReader(lambda q, pos: (got2.append(pos), done2.set()), log=lines.append,
                             host="127.0.0.1", port=port)
    r2.start()
    try:
        assert r2.is_alive()
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        payload = struct.pack("<6dI", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 2)
        for _ in range(10):
            tx.sendto(payload, ("127.0.0.1", port))
            if done2.wait(0.1):
                break
        tx.close()
        assert got2, lines
        assert not any("failed" in m for m in lines), lines
    finally:
        r2.close()
        r2.join(2.0)
        r1.join(2.0)
