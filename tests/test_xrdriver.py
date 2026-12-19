"""XR Linux Driver's OpenTrack UDP pose (xrdriver.py) and its way into the head fusion: no glasses, no driver."""
import math
import os
import socket
import struct
import sys
import threading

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

    def on_pose(q):
        got.append(q)
        done.set()

    r = xrdriver.PoseReader(on_pose, log=lines.append, host="127.0.0.1", port=port, sock=s)
    r.start()
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.sendto(b"junk", ("127.0.0.1", port))
    tx.sendto(struct.pack("<6dI", 0.01, 0.02, 0.03, 30.0, 0.0, 0.0, 1), ("127.0.0.1", port))
    try:
        assert done.wait(2.0), lines
        assert r.port == port
        assert len(got) == 1 and r.reports == 1 and r.bad == 1, (len(got), r.reports, r.bad)
        yaw, pitch = fwd_angles(got[0])
        assert abs(yaw - 30.0) < 1e-6 and abs(pitch) < 1e-6, (yaw, pitch)
        assert r.connected_to and "XR Linux Driver 127.0.0.1:" in r.connected_to
        assert any("listening on 127.0.0.1:%d" % port in m for m in lines), lines
        assert any("not understood (4 bytes" in m for m in lines), lines
        assert any("pose packets" in m for m in lines), lines
    finally:
        r.stop = True
        r.join(2.0)
        tx.close()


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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
