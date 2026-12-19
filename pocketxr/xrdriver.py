"""Head tracking from XR Linux Driver (wheaney/XRLinuxDriver) over its OpenTrack UDP output.

The driver reads the glasses through their maker's SDK (so it works on the VITURE Luma Ultra, whose one USB
interface is vendor specific and which Pocket XR's own VITURE reader cannot open) and, with
`output_mode=external_only` and `external_mode=opentrack`, sends one datagram per motion sample, up to 1000 a
second: six little endian doubles (x, y, z in the driver's units, yaw, pitch, roll in degrees). XR Linux Driver
2.11.9 sends 52 bytes, a u32 frame counter after the six doubles; 2.12.x sends the 48 bytes alone. Both are read.

The angles are the driver's NWU ones (x north, y west, z up), from quaternion_to_euler_zyx() in its src/imu.c:
pitch positive looks down, yaw positive turns left. This module turns them into the orientation HeadFusion
uses: world from head, head axes x right, y up, z back (OpenGL's).

Measured on a VITURE Luma Ultra (35ca:1104) with XR Linux Driver 2.12.2: 1000 packets a second, 52 bytes each.
Nothing is sent to the driver.
"""
import errno
import math
import socket
import struct
import threading
import time

from .fusion import qmul, qnorm

DEFAULT_PORT = 4242
PACKET_BYTES = 48  # six doubles; the u32 frame counter after them (52 bytes) is read when present

# The driver's position units: XRLinuxDriver gives position in display distances, 100 / full_distance_cm where
# full_distance_cm = LENS_TO_PIVOT_CM / lens_distance_ratio (its include/devices.h: LENS_TO_PIVOT_CM = 5 * 2.54,
# viture.c lens_distance_ratio 0.05, xreal.c 0.03125): 1.0 is 2.54 m on VITURE glasses, 4.064 m on XREAL's.
POSITION_SCALE = {"viture": 2.54, "aura": 4.064, "one": 4.064, "air": 4.064}


def position_scale(family):
    """Metres per driver unit for these glasses' family (app.py passes the glasses' family)."""
    return POSITION_SCALE.get(family, 2.54)

# The driver's NWU frame from Pocket XR's head frame (x right, y up, z back): x right is -Y (west), y up is +Z,
# z back is -X (north). As a quaternion: the columns in NWU of Pocket XR's head axes, and its conjugate.
_M = (0.5, 0.5, -0.5, -0.5)
_MI = (0.5, -0.5, 0.5, 0.5)


def port_of(value):
    """A UDP port from the settings: DEFAULT_PORT unless value is an integer from 1 to 65535."""
    try:
        p = int(value)
    except (TypeError, ValueError):
        return DEFAULT_PORT
    return p if 1 <= p <= 65535 else DEFAULT_PORT


def parse(data):
    """(x, y, z, yaw, pitch, roll, frame) from one OpenTrack UDP packet, or None.

    frame is the u32 counter the driver sends after the six doubles (None for a 48 byte packet)."""
    if len(data) < PACKET_BYTES:
        return None
    vals = struct.unpack_from("<6d", data, 0)
    if not all(math.isfinite(v) for v in vals):
        return None
    frame = struct.unpack_from("<I", data, 48)[0] if len(data) >= 52 else None
    return vals + (frame,)


def quaternion(yaw_deg, pitch_deg, roll_deg):
    """Head orientation (world from head, head axes x right, y up, z back) for the driver's NWU euler angles.

    The inverse of XR Linux Driver's quaternion_to_euler_zyx(): q = qz(yaw) qy(pitch) qx(roll) in NWU, then
    turned into Pocket XR's head axes."""
    yaw, pitch, roll = (math.radians(a) / 2.0 for a in (yaw_deg, pitch_deg, roll_deg))
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cr, sr = math.cos(roll), math.sin(roll)
    qz = (cy, 0.0, 0.0, sy)
    qy = (cp, 0.0, sp, 0.0)
    qx = (cr, sr, 0.0, 0.0)
    q = qmul(qmul(qz, qy), qx)
    return qnorm(qmul(qmul(_MI, q), _M))


class PoseReader(threading.Thread):
    """Reads XR Linux Driver's OpenTrack UDP pose and hands each packet's orientation (and place, in metres) to
    HeadFusion.pose. The driver's OpenTrack x, y, z are in its display distance units: position_scale turns them
    into metres (2.54 on VITURE glasses)."""

    GAP_S = 3.0  # this long without a packet and it is no longer connected
    BIND_WAIT_S = 2.0  # how long a new reader waits for a reader being stopped to let go of the UDP port
    provides_position = True  # its packets carry the head's place (6DoF): app.py's 6DoF switch applies

    def __init__(self, on_pose, log, port=DEFAULT_PORT, host="127.0.0.1", sock=None, position_scale=2.54):
        super().__init__(daemon=True)
        self.on_pose = on_pose
        self.log = log
        self.host = host
        self.port = port
        self.sock = sock
        self._sock = sock
        self.position_scale = position_scale
        self.stop = False
        self.connected_to = None
        self.reports = 0
        self.bad = 0
        self.last = None

    def close(self):
        """Stop the reader at once: the shutdown flag and the socket closed, so the port is free for a reader
        started after a replug (a new reader binds the same port; with the old thread asleep in recv the bind
        failed with EADDRINUSE and the head tracking came back without a pose)."""
        self.stop = True
        s, self._sock = self._sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass

    def run(self):
        s = self.sock
        try:
            if s is None:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                deadline = time.monotonic() + self.BIND_WAIT_S
                while True:
                    try:
                        s.bind((self.host, self.port))
                        break
                    except OSError as e:
                        if e.errno == errno.EADDRINUSE and not self.stop and time.monotonic() < deadline:
                            time.sleep(0.05)  # the reader before this one is still letting go of the port
                            continue
                        raise
            self._sock = s
            s.settimeout(0.5)
            self.port = s.getsockname()[1]
            self.log(f"xrdriver: listening on {self.host}:{self.port} for XR Linux Driver's OpenTrack pose "
                     f"(xr_driver_cli --opentrack-app)")
            while not self.stop:
                try:
                    data = s.recv(256)
                except socket.timeout:
                    if self.connected_to and self.last and time.monotonic() - self.last > self.GAP_S:
                        self.connected_to = None
                        self.log(f"xrdriver: no pose packets for {self.GAP_S:g} s")
                    continue
                except OSError:
                    if self.stop:
                        break
                    raise
                e = parse(data)
                if e is None:
                    self.bad += 1
                    if self.bad <= 3 or self.bad % 1000 == 0:
                        self.log(f"xrdriver: packet not understood ({len(data)} bytes: {data[:24].hex(' ')}...)")
                    continue
                self.reports += 1
                self.last = time.monotonic()
                if self.connected_to is None:
                    self.connected_to = f"XR Linux Driver {self.host}:{self.port}"
                    self.log(f"xrdriver: pose packets on {self.host}:{self.port}")
                _x, _y, _z, yaw, pitch, roll, _frame = e
                # OpenTrack x, y, z are EUS: x right, y up, z back, the head axes Pocket XR uses (in display
                # distance units: metres once multiplied by position_scale).
                pos = (e[0] * self.position_scale, e[1] * self.position_scale, e[2] * self.position_scale)
                self.on_pose(quaternion(yaw, pitch, roll), pos)
        except OSError as e:
            if not self.stop:
                self.log(f"xrdriver: UDP socket {self.host}:{self.port} failed ({e})")
        finally:
            self._sock = None
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
