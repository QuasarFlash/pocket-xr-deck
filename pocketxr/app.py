"""Pocket XR for the Steam Deck: the app.

Finds the glasses, opens a fullscreen view on them, and shows the Deck's screen or its app windows
in space: held by the app's head tracking (3DoF), or by the glasses themselves (Steady mode in 6DoF).
Copes with the glasses being unplugged and plugged back in, and puts them back as they were on quit.
"""
import ctypes
import fcntl
import json
import math
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

from . import fusion, glasses as gmod, glassesmode, hidimu, imu, keys, readability, remote, session, xrdriver
from .deckpad import DeckButtons
from .gl import (GL_BGRA, GL_BLEND, GL_CLAMP_TO_EDGE, GL_COLOR_BUFFER_BIT, GL_LINEAR, GL_LINE_LOOP, GL_MODELVIEW,
                 GL_ONE_MINUS_SRC_ALPHA, GL_PROJECTION, GL_QUADS, GL_RGBA, GL_SRC_ALPHA, GL_TEXTURE_2D,
                 GL_TEXTURE_MAG_FILTER, GL_TEXTURE_MIN_FILTER, GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T,
                 GL_TRIANGLE_FAN, GL_UNPACK_ALIGNMENT, GL_UNSIGNED_BYTE, KMOD_CTRL, SDL_GL_DOUBLEBUFFER,
                 SDL_INIT_VIDEO, SDL_KEYDOWN, SDL_QUIT, SDL_WINDOW_ALWAYS_ON_TOP, SDL_WINDOW_BORDERLESS,
                 SDL_WINDOW_FULLSCREEN_DESKTOP, SDL_WINDOW_OPENGL, SDL_WINDOW_SKIP_TASKBAR, displays, gl, sdl,
                 split_displays)
from . import pcvr as pcvrmod
from . import screenoff
from .pcscreens import PcScreens
from .host import screens as host_screens
from . import settingsctl
from . import windowdepth
from .i18n import tr
from .recorder import Recorder
from .settingsctl import SettingsControl
from .space import STEADY_GAP_DEFAULT_PX, STEADY_GAP_STEP_PX, Pose, flat_layout, steady_gap_px
from .spaceview import SpaceView

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "pocket-xr-deck")
STATE = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "pocket-xr-deck")
ACCENT = (0x5A / 255, 0x93 / 255, 1.0)
GL_LINEAR_MIPMAP_LINEAR = 0x2703
GL_TEXTURE_MAX_ANISOTROPY = 0x84FE  # EXT_texture_filter_anisotropic, core in GL 4.6 (Mesa on the Deck)

DEFAULTS = {"view": "3dof", "source": "deck", "deck_too": False, "distance": 2.0, "scale": 1.0, "canvas_scale": 0.8, "look": True,
            "snap": False, "locked": False, "cursor_speed": 5, "curve_default": 0.0, "cursor_follows_head": True, "sbs_3d": True,
            "viture_tracking": None, "steady_gap_px": STEADY_GAP_DEFAULT_PX,
            # XR Linux Driver's pose over its OpenTrack UDP output (xrdriver.py): for VITURE glasses whose own
            # reader has nothing to open (the Luma Ultra). None: on by default when it applies.
            "xrdriver_tracking": None, "xrdriver_port": xrdriver.DEFAULT_PORT,
            # The head's place from the source (xrdriver.py's 6DoF position): drawn while on; the panel's
            # "Head position (6DoF)" switch turns it off (3DoF only).
            "sixdof": True,
            "readability": False, "readability_saved": None,
            # Depth between windows (windowdepth.py): on the Deck's screen in 3D, each window a little behind the one
            # in front of it. Off at first.
            "window_depth": False, "window_depth_amount": windowdepth.DEFAULT_AMOUNT,
            "text_scale": 100,  # Text size (readability.py): the PC screens a phone streams from this computer
            host_screens.SETTING: host_screens.DEFAULT,  # how many PC screens a phone can open here (pocketxr/host)
            "keys": {}}  # keys.py: {"recentre": "KEY_STOPCD", ...} over its defaults

# 3DoF: a window 1600 px wide is this wide at 1.0, in metres (the Deck's screen 1.28 m, an app's 1920 px screen 1.92 m:
# about 50 degrees at 2 m, a little narrower than the glasses' own view).
WINDOW_M_PER_1600 = 1.6
GAP_DEG = 3.0
GONE_GRACE_S = 12.0
DEV = os.environ.get("POCKETXR_DEV") == "1"
LOOK_DWELL_S = 0.6
FOV_V_DEG = 38.0  # the Aura's picture, vertical, per eye (about 70 degrees diagonal)
EYE_M = 0.032  # each eye this far to its side of the middle of the head, metres (64 mm between them)


# Show a PC is for glasses plugged into this machine (English only for now, as the PC screens' other lines).
NO_GLASSES_FOR_PC = "No glasses are plugged into this Deck. Glasses on a phone open PC screens from the phone."


class Log:
    def __init__(self):
        os.makedirs(STATE, exist_ok=True)
        path = os.path.join(STATE, "pocket-xr.log")
        if os.path.exists(path):
            os.replace(path, path + ".1")
        self.f = open(path, "a", buffering=1)

    def __call__(self, msg):
        line = time.strftime("%H:%M:%S ") + msg
        print(line, flush=True)
        self.f.write(line + "\n")


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(os.path.join(CONFIG, "settings.json")) as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    s["steady_gap_px"] = steady_gap_px(s["steady_gap_px"])  # a hand-edited settings.json: kept in 0 to 120
    s["window_depth_amount"] = windowdepth.amount(s["window_depth_amount"])  # and this one in 0.1 to 1
    return s


def save_settings(s):
    os.makedirs(CONFIG, exist_ok=True)
    tmp = os.path.join(CONFIG, "settings.json.tmp")
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, os.path.join(CONFIG, "settings.json"))


def single_instance():
    os.makedirs(STATE, exist_ok=True)
    fd = os.open(os.path.join(STATE, "running.lock"), os.O_CREAT | os.O_RDWR)
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return fd


def notify(text):
    try:
        subprocess.Popen(["notify-send", "-a", "Pocket XR", "-i", "pocket-xr", "Pocket XR", text])
    except OSError:
        pass


def steamos():
    """SteamOS, where steamosctl picks Desktop Mode's session."""
    return session.steamos()


def steamos_wayland_text():
    # It used to give the steamosctl command for X11. A tester's Deck (November 2026), after that switch, had a
    # trackpad that moved but did not click, then hung at shutdown and at boot and came back at the first-run setup.
    # So it no longer suggests the switch.
    return tr("Pocket XR's Desktop Mode needs Plasma on X11, and this SteamOS starts Desktop Mode on Wayland. "
              "Use Pocket XR in Gaming Mode: it starts by itself there.")


class App:
    def __init__(self):
        self.log = Log()
        self.settings = load_settings()
        self.space_path = os.path.join(CONFIG, "space.json")
        self.pcvr = None
        self.space = SpaceView(self)
        self.events = queue.Queue()
        self.glasses = None
        self.window = None
        self.ctx = None
        self.textures = {}
        self._depth = None  # Depth between windows: the Deck screen's windows as last cut, and their levels
        self.head = None
        self.reader = None
        self.control = None
        self.control_state = {}
        self.message = ""
        self.quitting = False
        self.done = False
        self.fps = 0.0
        self.win_size = (0, 0)
        self.win_display = None
        self.look_target = None
        self.look_since = 0.0
        self.edge_since = None
        self.screen_off = False  # the computer's own screen gamma put to 0 (screenoff.py); the glasses stay on
        self.last_layout = []
        self.missing_since = None  # when the glasses stopped showing on USB
        self.known_seen = 0.0  # when known glasses were last seen, so a re-plug is not taken for unknown glasses

    # ---------- start ----------
    def run(self):
        lock = single_instance()
        if lock is None:
            notify(tr("Pocket XR is already running."))
            return 0
        self.log(f"Pocket XR for Steam Deck starting, settings {self.settings}")
        self.backend = session.backend()
        if self.backend is None:
            # X11 apps can't move app windows, the pointer or the view on a Wayland desktop (a tester on CachyOS's
            # Wayland desktop lost control of the Deck and had to hard restart), and only GNOME's Wayland desktop has
            # the screen cast and input Pocket XR uses there (mutter.py). Say so and stop instead. SteamOS 3.9 starts
            # Desktop Mode on Wayland by default (a Deck on 3.9.5, 20 Nov 2026: steamosctl get-default-desktop-session
            # gave plasma.desktop; plasmax11.desktop is the other choice), and Desktop Mode is entered from Gaming
            # Mode, so there the way to X11 is steamosctl.
            text = steamos_wayland_text() if steamos() else tr(
                "Pocket XR's Desktop Mode needs a Plasma (X11) session. Wayland isn't supported yet. "
                "Log out and pick Plasma (X11), or use Gaming Mode.")
            self.log("Wayland desktop session (XDG_SESSION_TYPE=%s, WAYLAND_DISPLAY=%s): not starting" %
                     (os.environ.get("XDG_SESSION_TYPE"), os.environ.get("WAYLAND_DISPLAY")))
            notify(text)
            print(text, file=sys.stderr)
            return 1
        self.log(f"desktop: {session.desktop() or 'other'} on {session.session_type() or 'unknown'}, "
                 f"{'SteamOS' if steamos() else 'not SteamOS'}; screen through {self.backend}")
        sdl.SDL_SetHint(b"SDL_VIDEO_MINIMIZE_ON_FOCUS_LOSS", b"0")
        # Only a real close quits: a closing terminal or SSH session must not take the view down.
        sdl.SDL_SetHint(b"SDL_NO_SIGNAL_HANDLERS", b"1")
        if self.backend == "mutter":
            # A Wayland window of its own on the glasses' monitor (not through Xwayland, which would scale it on a
            # scaled desktop), unless SDL_VIDEODRIVER says otherwise.
            os.environ.setdefault("SDL_VIDEODRIVER", "wayland,x11")
            from .mutter import MutterCapture
            self.capture = MutterCapture(log=self.log)
            self.capture.source = self.settings["source"]
            self.capture.deck_too = bool(self.settings.get("deck_too"))
            self.capture.start()
            self.capture.ready.wait(10)
            if self.capture.failed:
                self.log("capture through Mutter failed: " + self.capture.failed)
        else:
            # Xlib from several threads (SDL here, the capture thread): must come before any other Xlib call.
            from .xcapture import x11
            x11.XInitThreads()
        if sdl.SDL_Init(SDL_INIT_VIDEO) != 0:
            self.log("SDL_Init failed: " + sdl.SDL_GetError().decode())
            return 1
        self.log(f"view: SDL video driver {sdl.SDL_GetCurrentVideoDriver().decode()}")
        if self.backend != "mutter":
            from .xcapture import XCapture
            _, deck = self._split()
            deck_rect = (deck[2], deck[3], deck[4], deck[5]) if deck else (0, 0, 1280, 800)
            self.capture = XCapture(deck_rect, log=self.log)
            self.capture.source = self.settings["source"]
            self.capture.deck_too = bool(self.settings.get("deck_too"))
            self.capture.install_handler()
            self.capture.start()
        self.recorder = Recorder(self.log, on_saved=lambda path: self.events.put(("panel", "record_saved", path)))
        # PC screens (pcscreens.py): its thread speaks through the event queue
        self.pcscreens = PcScreens(self.log, say=lambda text: self.events.put(("panel", "pc_screen_say", text)),
                                   opened=lambda slot: self.events.put(("panel", "pc_screen_opened", slot)))
        self.deckpad = DeckButtons(lambda n, k: self.events.put(("button", n, k)), log=self.log)
        self.deckpad.start()
        # The same actions from keyboard keys (keys.py), so a Steam Controller or any pad can do them through Steam Input
        self.keys = keys.KeyActions(lambda a: self.events.put(("button",) + keys.ACTIONS[a]), self.settings.get("keys"),
                                    log=self.log)
        self.keys.start()
        # The same buttons from keyboard shortcuts (pocket-xr --button L4 tap), for computers without back buttons.
        self.remote = remote.Listener(lambda n, k: self.events.put(("button", n, k)), log=self.log)
        if self.remote.open():
            self.remote.start()
        self.panel = self._start_panel()
        self.capture.panel_pid = self.panel.pid if self.panel else None
        # Asked to stop (log out, shut down, systemctl): put the glasses back first, as with Quit.
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, lambda n, f: self.request_quit(f"signal {n}"))
        try:
            self._loop()
            # Windows back on the Deck's screen before the view goes (the capture thread does it).
            end = time.monotonic() + 3.0
            while not self.capture.restored and time.monotonic() < end:
                time.sleep(0.05)
        finally:
            if getattr(self, "screen_off", False):
                # never leave the computer's screen black after the app goes
                try:
                    screenoff.set_off(self.capture.deck_rect, False, log=self.log)
                except Exception as e:  # noqa: BLE001
                    self.log(f"screen: could not turn the screen back on ({e})")
            self._close_window()
            if hasattr(self.capture, "close"):
                self.capture.close()
            self.remote.close()
            self._drop_reader()
            if self.control:
                self.control.close()
            if self.panel and self.panel.poll() is None:
                try:
                    self.panel.stdin.close()
                except OSError:
                    pass
            self.recorder.wait()
            sdl.SDL_Quit()
            self.log("bye")
        return 0

    def _split(self):
        """(the glasses' display, the main screen's) as SDL numbers them: on GNOME on Wayland as Mutter names the
        monitors (SDL's names there may not say which are glasses), elsewhere from SDL's own names."""
        found = displays()
        if self.backend == "mutter":
            g, main = self.capture.split(found)
            if g is not None or main is not None:
                return g, main
        return split_displays(found)

    def _start_panel(self):
        import importlib.util
        if importlib.util.find_spec("tkinter") is None:
            # Ubuntu leaves Python's Tk out (python3-tk); install.sh offers it. Without it there is no panel, but the
            # view and the glasses still work.
            self.log("panel: Python's Tk (tkinter) is not installed; no control panel (Ubuntu: sudo apt install python3-tk)")
            notify("Pocket XR's control panel needs Python's Tk: sudo apt install python3-tk")
            return None
        now = time.monotonic()
        starts = [t for t in getattr(self, "_panel_starts", []) if now - t < 30] + [now]
        self._panel_starts = starts
        if len(starts) > 3:
            # A panel that closes as soon as it opens (no display it can reach, a broken Tk): stop trying.
            if len(starts) == 4:
                self.log("panel: closed again straight after starting, 3 times in 30 s; not starting it again")
            return None
        try:
            p = subprocess.Popen([sys.executable, "-m", "pocketxr.panel", os.path.join(HERE, "..", "assets", "pocket-xr.png")],
                                 cwd=os.path.join(HERE, ".."), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        except OSError as e:
            self.log(f"panel: could not start ({e})")
            return None

        def read():
            for line in p.stdout:
                try:
                    m = json.loads(line)
                    self.events.put(("panel", m.get("cmd"), m.get("value")))
                except ValueError:
                    pass
            self.events.put(("panel", "closed", None))
        threading.Thread(target=read, daemon=True).start()
        return p

    # ---------- the loop ----------
    def _loop(self):
        last_check = 0.0
        last_status = 0.0
        frames, t_fps = 0, time.monotonic()
        last_health = time.monotonic()
        while not self.done:
            now = time.monotonic()
            self._handle_events()
            if now - last_check > 1.0:
                last_check = now
                self._check_glasses()
            if self.window:
                try:
                    self._draw(now)
                except Exception:  # noqa: BLE001
                    # A drawing mistake must cost a frame, not the app (and the glasses' settings with it).
                    import traceback
                    tb = traceback.format_exc()
                    if tb != getattr(self, "_last_tb", None):
                        self._last_tb = tb
                        self.log("draw failed, carrying on: " + tb)
                frames += 1
            else:
                self._pump()
                time.sleep(0.05)
            if now - t_fps >= 2.0:
                self.fps = frames / (now - t_fps)
                frames, t_fps = 0, now
            if now - last_health >= 30.0:
                last_health = now
                self._health()
            if now - last_status > 0.5:
                last_status = now
                self._send_status()
                if DEV:
                    self._dev_commands()

    def _dev_commands(self):
        """POCKETXR_DEV=1 only: panel commands from a file, one JSON per line, for testing without the Deck's hands."""
        path = os.path.join(STATE, "dev-cmd")
        try:
            with open(path) as f:
                lines = f.read().splitlines()
            os.remove(path)
        except OSError:
            return
        for line in lines:
            try:
                m = json.loads(line)
                if m.get("cmd") == "button":  # {"cmd": "button", "value": ["L5", "down"]}
                    self._button(*m["value"])
                else:
                    self._panel_cmd(m.get("cmd"), m.get("value"))
            except (ValueError, AttributeError):
                pass

    def _health(self):
        h = self.head
        pose_src = isinstance(self.reader, xrdriver.PoseReader)
        imu_n = h.count if h else 0
        rate = max(0, imu_n - getattr(self, "_last_imu", 0)) / 30.0
        self._last_imu = imu_n
        if pose_src:
            # XR Linux Driver's pose: no gyro or accelerometer here, so no gyro zero or rest blocks either;
            # its own rate, and the head's place when the 6DoF position is in use.
            mode = "6dof" if h and h.follow_position and getattr(self.reader, "provides_position", False) else "3dof"
            head_txt = f"pose {rate:.0f}/s"
            if mode == "6dof" and h:
                p = h.position()
                head_txt += f", place {p[0]:+.2f}, {p[1]:+.2f}, {p[2]:+.2f} m"
        else:
            bias = ", ".join(f"{math.degrees(b):.2f}" for b in h.bias) if h else "-"
            mode = self._view()
            head_txt = f"imu {rate:.0f}/s, gyro zero {bias} deg/s ({h.rest_blocks if h else 0} rests)"
        panels = self.capture.snapshot()
        if self.pcvr is not None:
            st = (ctypes.c_uint64 * 4)()  # decoded, errors, on the GPU, held back (garbled)
            if self.pcvr.started:
                self.pcvr.lib.pxr_stats(st)
            self.log(f"pcvr: {self.pcvr.state}, {st[0]} decoded, {st[1]} errors, {st[3]} garbled held back, {self.pcvr.frames} shown")
        self.log(f"health: {self.fps:.0f} fps, {head_txt}, "
                 f"{mode}, {self.settings['source']} ({len(panels)} panels), x errors {self.capture.errors} {self.capture.error_kinds}")

    def _pump(self):
        ev = (ctypes.c_ubyte * 64)()
        while sdl.SDL_PollEvent(ctypes.byref(ev)):
            etype = int.from_bytes(bytes(ev[0:4]), "little")
            if DEV and os.environ.get("POCKETXR_LOG_EVENTS") == "1":
                self.log(f"sdl event 0x{etype:x} {bytes(ev[8:16]).hex()}")
            if etype == SDL_QUIT:
                self.request_quit("window closed")
            elif etype == SDL_KEYDOWN:
                sym = int.from_bytes(bytes(ev[20:24]), "little")
                mod = int.from_bytes(bytes(ev[24:26]), "little")
                if sym == ord("q") and mod & KMOD_CTRL:
                    self.request_quit("Ctrl+Q")
            elif etype == 0x400 and hasattr(self.capture, "view_pointer"):  # pointer moved onto the view
                self.capture.view_pointer()
            elif etype in (0x401, 0x402) and not self.capture.space_pointer:
                self.log(f"view: a click came while the space pointer is off")
            elif etype in (0x401, 0x402) and self.capture.space_pointer:  # mouse button down / up
                self.space.mouse(ev[16], etype == 0x401, time.monotonic())
            elif etype == 0x403 and self.capture.space_pointer:  # wheel
                dy = int.from_bytes(bytes(ev[20:24]), "little", signed=True)
                if dy:
                    self.space.wheel(dy)

    # ---------- glasses come and go ----------
    def _viture_on(self):
        v = self.settings.get("viture_tracking")
        return self.glasses.viture_tracking_default() if v is None else bool(v)

    def _xrdriver_on(self):
        v = self.settings.get("xrdriver_tracking")
        return True if v is None else bool(v)

    @staticmethod
    def _own_viture_imu(g):
        """True when Pocket XR's own VITURE reader has HID interfaces to open: hidraw nodes for these glasses.
        A VITURE Luma Ultra (35ca:1104) has none: its one interface is vendor specific (class 0), not HID."""
        return bool(g and g.family == "viture" and hidimu.hidraw_nodes(gmod.VITURE, g.product))

    def _xrdriver_applicable(self, g):
        """VITURE glasses whose own reader has nothing to open: their head tracking can come from XR Linux
        Driver's OpenTrack UDP output (xrdriver.py)."""
        return bool(g and g.family == "viture" and not self._own_viture_imu(g))

    def _drop_reader(self):
        """Stop the head tracking reader that is running (closing its socket at once: a PoseReader started
        again after a replug binds the same UDP port and the old one sleeping in recv held it)."""
        r, self.reader = self.reader, None
        if r is not None:
            close = getattr(r, "close", None)
            if callable(close):
                close()
            else:
                r.stop = True

    def _start_tracking(self):
        g = self.glasses
        if g is None:
            return
        self._drop_reader()
        key = f"{g.vendor:04x}:{g.product:04x}"
        self.head = fusion.HeadFusion(g.axes, bias=fusion.load_bias(key), family=g.family)
        self.head.follow_position = bool(self.settings.get("sixdof", True))
        if self.head.bias_ready:
            self.log(f"gyro calibration loaded for these glasses ({key})")
        kind = g.imu
        xrd = False
        if kind == "network":
            self.reader = imu.ImuReader(self.head.report, log=self.log)
        elif kind == "air":
            self.reader = hidimu.AirReader(self.head.report, g.product, log=self.log)
        elif kind == "viture":
            if self._own_viture_imu(g):
                if self._viture_on():
                    self.reader = hidimu.VitureReader(self.head.report, g.product, log=self.log)
            elif self._xrdriver_on():
                # No HID interface to read (a VITURE Luma Ultra): XR Linux Driver's pose over its OpenTrack
                # UDP output, when the driver sends it (xr_driver_cli --opentrack-app).
                self.reader = xrdriver.PoseReader(self.head.pose, log=self.log,
                                                  port=xrdriver.port_of(self.settings.get("xrdriver_port")),
                                                  position_scale=xrdriver.position_scale(g.family))
                # The driver's pose has its own idea of north and the glasses' tilt (worn or lying down): the
                # first packet is recentred as straight ahead, level and with the horizon straight, as the
                # gyro fusion starts out (its roll comes from gravity, so a recentre takes roll only for a pose
                # source: worn slightly tilted, the picture started tilted by as much).
                self.head.recentre(follow_tilt=True, follow_roll=True)
                xrd = True
        if self.reader:
            self.reader.start()
        if xrd:
            self.message = ""
        elif self._xrdriver_applicable(g) and not self._xrdriver_on():
            self.message = tr("XR Linux Driver head tracking is off. Turn it on in the panel to use it.")
        else:
            self.message = g.why_no_tracking(self._viture_on() if g.family == "viture" else None) or ""
        other = gmod.xr_gaming_running()
        if other and xrd:
            self.log("XR Linux Driver's pose is this head tracking source (" +
                     ", ".join(f"{n}, pid {p}" for p, n in other) + ")")
        elif other:
            self.log("XR Gaming's driver is running (" + ", ".join(f"{n}, pid {p}" for p, n in other) +
                     "); it talks to the same glasses")
            self.message = gmod.xr_gaming_text()

    def _tracking(self):
        return self.reader is not None

    def _check_glasses(self):
        g = gmod.detect()
        now = time.monotonic()
        if g is not None and g.family != "other":
            self.known_seen = now
            self.missing_since = None
        elif self.glasses is not None and self.glasses.family != "other":
            # The Aura drops off USB for a few seconds when its glasses service restarts or a mode re-plugs it.
            # Keep everything for GONE_GRACE_S, so the link and the view come straight back.
            if self.missing_since is None:
                self.missing_since = now
                self.log(f"glasses not on USB; waiting up to {GONE_GRACE_S:.0f} s for them to come back")
            if now - self.missing_since < GONE_GRACE_S:
                g = self.glasses
        if g is None and now - self.known_seen < GONE_GRACE_S + 5:
            pass  # known glasses only just left: not "other glasses"
        elif g is None:
            # Glasses Pocket XR does not know: a second display is enough to show the windows flat.
            if self.glasses is not None and self.glasses.family == "other" and self.window is not None:
                g = self.glasses
            elif self.window is None:
                gd, _ = self._split()
                if gd is not None:
                    g = gmod.other_glasses()
                    if "xreal" in gd[1].lower() or "ultra" in gd[1].lower():
                        # The Aura's picture without its USB side: its glasses service has stopped (seen on the
                        # phone too); a replug brings it back.
                        g = gmod.Glasses(tr("XREAL glasses, no USB link"), "other", 0, 0)
                        self.usb_down_hint = True
        if g != self.glasses:
            if self.glasses is not None:
                self.log(f"glasses gone: {self.glasses.name}")
                if getattr(self, "screen_off", False):
                    # the glasses went: never leave the computer's own screen black with nothing else to see
                    try:
                        screenoff.set_off(self.capture.deck_rect, False, log=self.log)
                    except Exception as e:  # noqa: BLE001
                        self.log(f"screen: could not turn the screen back on ({e})")
                    self.screen_off = False
                self._close_window()
                if self.reader:
                    self._drop_reader()
                if self.control:
                    self.control.close()
                    self.control = None
                self.control_state = {}
            self.glasses = g
            if g is not None:
                self.log(f"glasses: {g.name} ({g.family}, {g.vendor:04x}:{g.product:04x}{', XREAL Eye' if g.eye else ''})")
                self._start_tracking()
                if getattr(self, "usb_down_hint", False) and g.family == "other":
                    self.usb_down_hint = False
                    self.message = tr("Your XREAL glasses show a picture but their USB link is down, so there is no "
                                      "head tracking. Unplug them and plug them back in.")
                    notify(self.message)
                if g.control_link:
                    self.control = SettingsControl(g, self.log, self._on_control_state, self._on_message)
                    self.control.want_3d = lambda: bool(self.settings.get("sbs_3d", True))
                    self.control.start()
                    self.control.want(self._view())
            else:
                self.message = tr("Plug your glasses into the Deck's USB-C port.")
        if self.glasses is None:
            return
        # The glasses' display: open the view on it, or open it again when its size changes (Ultrawide, 3D).
        if self.window is None:
            sdl.SDL_QuitSubSystem(SDL_INIT_VIDEO)
            sdl.SDL_InitSubSystem(SDL_INIT_VIDEO)
            self.capture.install_handler()
            if self._wide_glasses_mode():
                # SDL caches the display bounds until its video subsystem starts again (checked: xrandr changing
                # the mode while SDL runs leaves displays() at the old size), so read them fresh before the view.
                sdl.SDL_QuitSubSystem(SDL_INIT_VIDEO)
                sdl.SDL_InitSubSystem(SDL_INIT_VIDEO)
                self.capture.install_handler()
            self._open_window()
            self.capture.install_handler()
        else:
            gd, deck = self._split()
            if gd is None or (gd[4], gd[5]) != self.win_size:
                self.log(f"glasses' display changed to {gd[4] if gd else 0}x{gd[5] if gd else 0}; opening the view again")
                self._close_window()
            elif deck:
                self.capture.deck_rect = (deck[2], deck[3], deck[4], deck[5])
                self.capture.glasses_rect = (gd[2], gd[3], gd[4], gd[5])

    def _wide_glasses_mode(self):
        """On an X11 desktop a VITURE Luma Ultra (re)plugged comes back in X's preferred 1920x1080@60 and its
        lenses stay black, while 1920x1200@120 shows (Mint 22.3, NVIDIA); put its output there when xrandr offers
        the mode (glassesmode.py). Returns True when the mode was changed."""
        g = self.glasses
        # The Luma Ultra (35ca:1104) only: other Luma models were not seen doing this, so their mode is left alone.
        if self.backend != "x11" or g is None or getattr(g, "family", None) != "viture" or \
                getattr(g, "product", None) != 0x1104:
            return False
        gd, _ = self._split()
        if gd is None:
            return False
        try:
            changed = glassesmode.ensure((gd[2], gd[3], gd[4], gd[5]), log=self.log)
        except Exception as e:  # no xrandr, no XRandR, a mode it refuses
            self.log(f"glasses mode: xrandr not applied ({e})")
            return False
        if changed:
            time.sleep(0.3)  # the display takes a moment to come up in the new mode
        return changed

    def _open_window(self):
        gd, deck = self._split()
        if gd is None:
            return
        di, name, x, y, w, h = gd
        if deck:
            self.capture.deck_rect = (deck[2], deck[3], deck[4], deck[5])
        self.capture.glasses_rect = (x, y, w, h)
        sdl.SDL_GL_SetAttribute(SDL_GL_DOUBLEBUFFER, 1)
        pos = 0x2FFF0000 | di
        win = sdl.SDL_CreateWindow(b"Pocket XR Deck", pos, pos, w, h,
                                   SDL_WINDOW_OPENGL | SDL_WINDOW_BORDERLESS | SDL_WINDOW_FULLSCREEN_DESKTOP |
                                   SDL_WINDOW_ALWAYS_ON_TOP | SDL_WINDOW_SKIP_TASKBAR)
        if not win:
            self.log("view: window failed: " + sdl.SDL_GetError().decode())
            return
        ctx = sdl.SDL_GL_CreateContext(win)
        if not ctx:
            self.log("view: GL failed: " + sdl.SDL_GetError().decode())
            sdl.SDL_DestroyWindow(win)
            return
        sdl.SDL_GL_SetSwapInterval(1)
        sdl.SDL_ShowCursor(0)
        gl.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
        self.window, self.ctx = win, ctx
        self.win_size = (w, h)
        self.textures = {}
        self.log(f"view: open on '{name}' {w}x{h}")

    def _close_window(self):
        self.space.forget_textures()
        self.recorder.forget_gl()
        if self.pcvr is not None:
            self.pcvr.forget_gl()
        if self.window:
            for tex, *_ in self.textures.values():
                t = ctypes.c_uint(tex)
                gl.glDeleteTextures(1, ctypes.byref(t))
            self.textures = {}
            sdl.SDL_GL_DeleteContext(self.ctx)
            sdl.SDL_DestroyWindow(self.window)
            self.window = self.ctx = None
            self.win_size = (0, 0)
            self.log("view: closed")

    # ---------- what the user asks ----------
    def _view(self):
        v = self.settings["view"]
        if v == "steady" and not (self.glasses and self.glasses.steady_6dof):
            return "3dof"
        return v

    def _handle_events(self):
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                return
            kind, a, b = ev
            if kind == "button":
                self._button(a, b)
            elif kind == "panel":
                self._panel_cmd(a, b)

    def _button(self, name, how):
        if self.pcvr is not None:
            # In PC VR the Deck's buttons belong to the game, except holding L5 or R5 for two seconds to leave,
            # with a ring filling on the card (as Pocket XR on Android).
            if name in ("L5", "R5") and how == "down":
                self.pcvr.leave_down_at = time.monotonic()
                self.log(f"button {name} down: hold to leave PC VR")
            elif name in ("L5", "R5") and how == "up":
                self.pcvr.leave_down_at = None
            return
        if how in ("down", "up"):
            return
        self.log(f"button {name} {how}")
        if name == "L4" and how == "tap":
            self.recentre()
        elif name == "L4" and how == "hold":
            self.set_view("3dof" if self._view() == "steady" else "steady")
        elif name == "R4" and how == "tap":
            self.next_app()
        elif name == "R4" and how == "hold":
            self.set_source("apps" if self.settings["source"] == "deck" else "deck")
        elif name == "L5" and how == "tap":
            self.space.toggle_launcher()
        elif name == "R5" and how == "tap":
            self.space.toggle_cc(time.monotonic())
        elif name == "L5" and how == "hold":
            self.set_setting("locked", not self.settings.get("locked", False))
            self.message = tr("Screens are locked.") if self.settings["locked"] else tr("Screens are unlocked.")
        elif name == "R5" and how == "hold":
            self.space.start_adjust_all()

    def _panel_cmd(self, cmd, value):
        if cmd == "view":
            self.set_view(value)
        elif cmd == "source":
            self.set_source(value)
        elif cmd == "recentre":
            self.recentre()
        elif cmd == "size":
            if self._flat():
                self.resize(int(value))
            else:
                self.space.scale_all_or_focused(int(value))
        elif cmd == "steady_gap":
            self.set_gap(int(value))
        elif cmd == "text_size":
            self.set_text_size(int(value))
        elif cmd == "host_screens":
            self.set_host_screens(int(value))
        elif cmd == "distance":
            key = self.space.focus if self.space.focus in self.space.poses else next(iter(self.space.poses), None)
            if key is not None and not self.settings.get("locked", False):
                self.space.depth(key, 2 * int(value))
                self.space.save_places()
        elif cmd == "pcvr":
            self.stop_pcvr() if self.pcvr is not None else self.start_pcvr()
        elif cmd == "pc_screen":
            self.open_pc_screen()
        elif cmd == "pc_screen_say":  # from the PC screens' thread, through the event queue
            self.log(f"pc screens: says: {value}")
            self.space.toast(value)
            self.message = value
            self._send_status()
        elif cmd == "pc_screen_opened":
            if self.settings["source"] != "apps":
                self.set_source("apps")  # a PC screen is an app window: shown as one in the Space
            self._send_status()
        elif cmd == "launcher":
            self.space.toggle_launcher()
        elif cmd == "cc":
            self.space.toggle_cc(time.monotonic())
        elif cmd == "record":
            self.toggle_record()
        elif cmd == "share_layouts":
            self.space.share_layouts()
        elif cmd == "import_layouts":
            self.space.import_layouts()
        elif cmd == "record_saved":  # from the recorder's thread, through the event queue
            self._record_saved(value)
        elif cmd in ("snap", "locked", "cursor_follows_head", "sbs_3d", "window_depth"):
            self.set_setting(cmd, bool(value))
            if cmd == "window_depth":
                self.log(f"depth between windows: {'on' if value else 'off'}")
        elif cmd == "window_depth_amount":
            self.settings["window_depth_amount"] = windowdepth.amount(
                self.settings["window_depth_amount"] + windowdepth.AMOUNT_STEP * int(value))
            save_settings(self.settings)
        elif cmd == "deck_too":
            self.set_deck_too(value)
        elif cmd == "readability":
            self.set_readability(value)
        elif cmd == "look":
            self.settings["look"] = bool(value)
            save_settings(self.settings)
        elif cmd == "viture":
            self.settings["viture_tracking"] = bool(value)
            save_settings(self.settings)
            if self.glasses and self.glasses.family == "viture":
                self._start_tracking()
        elif cmd == "xrdriver":
            self.settings["xrdriver_tracking"] = bool(value)
            save_settings(self.settings)
            if self.glasses and self._xrdriver_applicable(self.glasses):
                self._start_tracking()
        elif cmd == "sixdof":
            self.settings["sixdof"] = bool(value)
            save_settings(self.settings)
            if self.head:
                self.head.follow_position = bool(value)
                if value:
                    self.head.recentre_position()  # no jump: where the head is now is the Space's middle
            self.log(f"head position (6DoF): {'on' if value else 'off'}")
        elif cmd == "screen_off":
            self.set_screen_off(bool(value))
        elif cmd == "quit":
            self.request_quit("panel")
        elif cmd == "closed":
            # The panel was closed some other way: start a new one, the app keeps going.
            if not self.quitting:
                self.panel = self._start_panel()
                self.capture.panel_pid = self.panel.pid if self.panel else None

    def set_view(self, view):
        if view == "steady" and not (self.glasses and self.glasses.steady_6dof):
            self.message = (self.glasses.why_no_6dof() if self.glasses else tr("Plug your glasses in first."))
            return
        self.settings["view"] = view
        save_settings(self.settings)
        self.message = ""
        if self.control:
            self.control.want(view)
        if self.head:
            self.head.recentre(follow_tilt=True)

    def start_pcvr(self):
        """PC VR: SteamVR from the PC, as Pocket XR's PC VR tile on Android. It opens as a portal into the loading
        room; holding L5 or R5 (or the panel's Leave PC VR) closes the portal back to the Space."""
        if self.pcvr is not None:
            return
        if not pcvrmod.available():
            self.space.toast(tr("PC VR's parts are missing from this install"))
            return
        if self._view() == "steady":
            self.set_view("3dof")  # a game needs both eyes, not the glasses' flat canvas
        self.space.launcher = None
        self.space.cc = None
        self.pcvr = pcvrmod.PcVr(self)
        self.log("pcvr: starting")

    def open_pc_screen(self):
        """Show a PC: each press opens the next screen of another computer in the glasses plugged into this machine,
        up to three (pcscreens.py). Glasses on a phone open PC screens from the phone; this machine's own host serves
        them (pocketxr/host)."""
        if self.glasses is None:
            self.message = NO_GLASSES_FOR_PC
            self.space.toast(NO_GLASSES_FOR_PC)
            self._send_status()
            return
        if self.pcvr is not None:
            self.space.toast("Leave PC VR first.")
            return
        self.space.launcher = None
        self.pcscreens.press()

    def stop_pcvr(self):
        """Closes the portal; once it has closed, PC VR stops (_finish_pcvr)."""
        if self.pcvr is None or self.pcvr.closing_at is not None:
            return
        if self._flat() or not self.window:
            self._finish_pcvr()
            return
        self.pcvr.closing_at = time.monotonic()
        self.pcvr.leave_down_at = None
        self.log("pcvr: leaving")

    def _finish_pcvr(self):
        if self.pcvr is None:
            return
        # ALVR's shutdown waits for its threads: off the drawing thread, so the view never stalls.
        pc, self.pcvr = self.pcvr, None
        threading.Thread(target=pc.close, daemon=True).start()
        self.log("pcvr: stopped")

    def set_setting(self, key, value):
        self.settings[key] = value
        save_settings(self.settings)
        if key == "sbs_3d" and self.control:
            if value:  # the user asked: the glasses are asked again, however often they were before
                self.control.sbs_tries = 0
                self.control.sbs_first_at = None
            self.control.want(self._view())
        if key == "locked" and value:
            # Anything being moved or resized is dropped where it is.
            self.space.drag = None
            self.space.resize = None
            self.space.adjust_all = None

    def set_deck_too(self, on):
        """Deck screen with the app windows: with Show: App windows, the Deck's own screen is one more window beside
        them (xcapture.py). The app windows live on the glasses' own output, so without it the Deck's screen itself,
        with this control panel on it, is not in the glasses."""
        on = bool(on)
        self.settings["deck_too"] = on
        save_settings(self.settings)
        self.capture.deck_too = on
        self.log(f"deck screen with the app windows: {'on' if on else 'off'} (Show: {self.settings['source']})")

    def set_readability(self, on):
        """Readability (readability.py): the Deck screen alone, 30 degrees wide, about one pixel to one glasses pixel.
        Off puts back what on changed."""
        on = bool(on)
        if on == bool(self.settings.get("readability")):
            return
        poses = self.space.poses
        if on:
            g = self.capture.glasses_rect
            changes, pose, before, after = readability.desktop_on(self.settings, poses.get("deck"), g[3] if g else None)
            self.settings.update(changes)
            if pose is not None:
                poses["deck"] = pose
                self.space.tweens.pop("deck", None)
            self.set_source("deck")
            self.recentre()
            self.log(f"readability on: before {before}; after {after}")
        else:
            before = {"source": self.settings.get("source"), "canvas_scale": self.settings.get("canvas_scale"),
                      "deck_pose": poses["deck"].to_json() if "deck" in poses else None}
            changes, pose = readability.desktop_off(self.settings)
            self.settings.update(changes)
            if pose is None:
                poses.pop("deck", None)  # it had none before: it is made afresh, at the usual size
            elif pose is not False and "deck" in poses:
                poses["deck"] = Pose.from_json(pose)
            self.space.tweens.pop("deck", None)
            self.set_source(self.settings["source"])
            after = {"source": self.settings.get("source"), "canvas_scale": self.settings.get("canvas_scale"),
                     "deck_pose": poses["deck"].to_json() if "deck" in poses else "made afresh"}
            self.log(f"readability off: before {before}; after {after}")
        save_settings(self.settings)
        self._send_status()

    def set_source(self, source):
        self.settings["source"] = source
        self.capture.source = source
        save_settings(self.settings)
        # Switching Deck screen <-> App windows drops anything half done in the Space and the pointer's warp into
        # a window of the other source (a drag or resize left on, a stale warp target: the app windows' keys change).
        sp = getattr(self, "space", None)
        if sp is not None:
            sp.drag = None
            sp.resize = None
            sp.adjust_all = None
            sp.hover = None
            sp.last_raised = None
        cap = self.capture
        for name in ("warp_target", "warp_key"):
            if hasattr(cap, name):
                setattr(cap, name, None)

    def set_screen_off(self, on):
        """Turn this computer's own screen black (gamma 0, screenoff.py) while the glasses keep the Space;
        off puts the brightness back to 1. On X11 there is no per-output DPMS: xset dpms force off would blank
        the glasses too, and RandR --off would take away the desktop the Space shows."""
        deck = getattr(self.capture, "deck_rect", None)
        if self.backend != "x11" or deck is None:
            self.message = tr("The computer screen can be turned off on X11 only")
            return
        try:
            out = screenoff.set_off(deck, on, log=self.log)
        except Exception as e:  # noqa: BLE001
            self.log(f"screen: xrandr failed ({e})")
            self.message = tr("Could not change the screen")
            return
        if out is None:
            self.message = tr("Could not find the computer's screen")
            return
        self.screen_off = bool(on)
        self.message = ""

    def recentre(self):
        """As Pocket XR on Android: the head's heading is straight ahead, the view turned so the windows' middle is in
        front of you (not the room's zero), and the cursor back in the middle."""
        flat = self._flat()
        yaw = 0.0 if flat else self.space.content_yaw()
        if self.head:
            # A pose source (xrdriver.py) carries the glasses' roll: a recentre takes it too, so the horizon
            # comes out straight; the gyro fusion's roll is already gravity's.
            self.head.recentre(yaw, follow_tilt=True, follow_roll=isinstance(self.reader, xrdriver.PoseReader))
        if not flat:
            self.space.centre_pointer()
        if flat and self.control:
            self.control.recentre()
        self.log(f"recentre: your heading is straight ahead, the view turned {yaw:.1f} deg to the windows' middle")

    def resize(self, step):
        if self._flat():
            self.settings["canvas_scale"] = min(1.0, max(0.3, self.settings["canvas_scale"] + 0.05 * step))
        else:
            self.settings["scale"] = min(2.5, max(0.4, self.settings["scale"] * (1.1 if step > 0 else 1 / 1.1)))
        save_settings(self.settings)

    def set_text_size(self, step):
        """Text size, as Pocket XR for Mac's: Standard, 125% or 150%, one step at a time. For the PC screens a phone
        streams from this computer (readability.host_scale), from the next one made; Readability takes its place."""
        scales = readability.TEXT_SCALES
        old = readability.text_scale_of(self.settings.get("text_scale", 100))
        new = scales[max(0, min(len(scales) - 1, scales.index(old) + step))]
        if new == old:
            return
        self.settings["text_scale"] = new
        save_settings(self.settings)
        w, h = readability.screen_size(new)
        self.log(f"text size: {old}% -> {new}%, PC screens laid out at {w}x{h} (at 1920x1080) from the next one"
                 + (", once Readability is off" if self.settings.get("readability") else ""))

    def set_host_screens(self, step):
        """PC screens for a phone: how many of this computer's screens a phone can open (pocketxr/host/screens.py),
        1 to 6, three at first. The host service reads it within 10 seconds; a screen a phone streams from stays
        until that stream ends."""
        old = host_screens.count_of(self.settings.get(host_screens.SETTING, host_screens.DEFAULT))
        new = max(1, min(host_screens.MAX, old + step))
        if new == old:
            return
        self.settings[host_screens.SETTING] = new
        save_settings(self.settings)
        self.log(f"PC screens for a phone: {old} -> {new}, on ports "
                 + ", ".join(str(p) for p in host_screens.ports(new)))

    def set_gap(self, step):
        """Screen gap: the space between screens in Steady mode, 10 canvas pixels a step, 0 to 120."""
        self.settings["steady_gap_px"] = steady_gap_px(self.settings["steady_gap_px"] + STEADY_GAP_STEP_PX * step)
        save_settings(self.settings)

    def next_app(self):
        panels = sorted(self.capture.snapshot(), key=lambda p: p.first_seen)
        apps = [p for p in panels if p.key != "deck"]
        if not apps:
            return
        i = next((k for k, p in enumerate(apps) if p.active), -1)
        self.capture.activate(apps[(i + 1) % len(apps)].key)

    def toggle_record(self):
        """Start or stop recording what the glasses show (recorder.py)."""
        on = self.recorder.toggle()
        self.space.toast(tr("Recording. The red dot is on the glasses only.") if on
                         else tr("Recording stopped. Saving..."))
        self._send_status()

    def _record_saved(self, path):
        self.space.toast(tr("Saved to Videos, Pocket XR: {file}", file=os.path.basename(path)))
        self._send_status()

    def request_quit(self, why):
        if self.quitting:
            return
        self.quitting = True
        self.log(f"quit: {why}")
        self.recorder.wanted = False
        self.message = tr("Putting your glasses back...")
        self._send_status()
        self.space.save_places()
        if self.pcvr is not None:
            self.pcvr.close()
        self.pcscreens.close_all()
        self.capture.restore_all()
        if self.control and self.control.link and not self.control.link.closed:
            self.control.restore(lambda: setattr(self, "done", True))
            t = threading.Timer(20.0, lambda: setattr(self, "done", True))
            t.daemon = True
            t.start()
        else:
            self.done = True

    def _on_control_state(self, st):
        self.control_state = st

    def _on_message(self, text):
        self.message = text
        if text in [tr(m) for m in settingsctl.NOTIFY]:  # asks for something in the glasses' menu
            notify(text)

    # ---------- status for the panel ----------
    def _send_status(self):
        if not self.panel or self.panel.poll() is not None:
            return
        g = self.glasses
        hint = ""
        if self.capture.virtual and self.window:
            hint = tr("Move the pointer off the right of the Deck's screen to use the Space.")
        if g is None:
            status = tr("No glasses found.")
        else:
            parts = [g.name]
            if self.reader:
                parts.append(tr("head tracking on") if self.reader.connected_to else tr("head tracking starting"))
            if self.window:
                parts.append(f"{self.win_size[0]}x{self.win_size[1]}, {self.fps:.0f} fps")
            else:
                parts.append(tr("waiting for its display"))
            cs = self.control_state
            if cs.get("link"):
                bits = []
                if cs.get("ultrawide") == 1:
                    bits.append("Ultrawide")
                elif cs.get("stereo") == 1:
                    bits.append("3D")
                if cs.get("anchor") == 1:
                    bits.append(tr("Spatial Anchor on"))
                if cs.get("busy"):
                    bits.append(tr("changing settings..."))
                if bits:
                    parts.append(", ".join(bits))
            status = " · ".join(parts)
        st = {
            "status": status,
            "message": self.message or hint,
            "view": self._view(),
            "source": self.settings["source"],
            "look": self.settings["look"],
            "snap": self.settings.get("snap", False),
            "locked": self.settings.get("locked", False),
            "cursor_follows_head": self.settings.get("cursor_follows_head", True),
            "sbs_3d": self.settings.get("sbs_3d", True),
            "readability": bool(self.settings.get("readability")),
            "deck_too": bool(self.settings.get("deck_too")),
            "sbs_ok": bool(g and g.control_link),
            "pcvr": self.pcvr is not None,
            "pc_screens": self.pcscreens.open_count(),
            "recording": self.recorder.wanted,
            "steady_ok": bool(g and g.steady_6dof),
            "flat": self._flat(),
            "steady_gap_px": self.settings["steady_gap_px"],
            "window_depth": bool(self.settings.get("window_depth")),
            "window_depth_amount": self.settings["window_depth_amount"],
            "text_scale": readability.text_scale_of(self.settings.get("text_scale", 100)),
            "host_screens": host_screens.count_of(self.settings.get(host_screens.SETTING, host_screens.DEFAULT)),
            "viture": self._own_viture_imu(g),
            "viture_on": bool(self._own_viture_imu(g) and self._viture_on()),
            "viture_label": tr("VITURE head tracking") if g and g.beast else tr("Experimental VITURE head tracking"),
            "xrdriver": self._xrdriver_applicable(g),
            "xrdriver_on": bool(self._xrdriver_applicable(g) and self._xrdriver_on()),
            "sixdof": bool(self.reader is not None and getattr(self.reader, "provides_position", False)),
            "sixdof_on": bool(self.reader is not None and getattr(self.reader, "provides_position", False)
                              and self.head is not None and self.head.follow_position),
        }
        try:
            self.panel.stdin.write(json.dumps(st) + "\n")
            self.panel.stdin.flush()
        except (OSError, ValueError):
            pass

    # ---------- drawing ----------
    def _flat(self):
        """Drawn flat with no head tracking from the app: Steady mode (the glasses hold it), or no tracking known."""
        if self.glasses is None:
            return False
        if self._view() == "steady" or not self._tracking():
            return True
        # Glasses left in Ultrawide by their own menu: a wide canvas, not two eyes.
        return self.control_state.get("ultrawide") == 1

    def _texture(self, p):
        f = p.frame
        if f is None:
            return None
        t = self.textures.get(p.key)
        if t is None or t[1] != f.w or t[2] != f.h:
            if t is not None:
                old = ctypes.c_uint(t[0])
                gl.glDeleteTextures(1, ctypes.byref(old))
            tex = ctypes.c_uint(0)
            gl.glGenTextures(1, ctypes.byref(tex))
            gl.glBindTexture(GL_TEXTURE_2D, tex)
            # Mipmapped, as Pocket XR on Android draws panels, with anisotropic filtering: a window is shown smaller than
            # its picture, and plain linear sampling skips pixels of text unevenly. In 2D both eyes see the same
            # skips; in 3D each eye sees the window from its own place, gets different skips, and text looked fuzzy
            # (Mike, 12 Nov 2026: "harder to read text" in full SBS).
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
            gl.glTexParameterf(GL_TEXTURE_2D, GL_TEXTURE_MAX_ANISOTROPY, ctypes.c_float(8.0))
            gl.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, f.w, f.h, 0, GL_BGRA, GL_UNSIGNED_BYTE, f.data)
            gl.glGenerateMipmap(GL_TEXTURE_2D)
            t = (tex.value, f.w, f.h, f.serial)
            self.textures[p.key] = t
        elif t[3] != f.serial:
            gl.glBindTexture(GL_TEXTURE_2D, t[0])
            gl.glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, f.w, f.h, GL_BGRA, GL_UNSIGNED_BYTE, f.data)
            gl.glGenerateMipmap(GL_TEXTURE_2D)
            t = (t[0], t[1], t[2], f.serial)
            self.textures[p.key] = t
        return t[0]

    def _layout_arc(self, panels):
        """3DoF: panels side by side on a circle around the head, the group centred in front."""
        d = self.settings["distance"]
        s = self.settings["scale"]
        items = []
        for p in panels:
            f = p.frame
            if f is None:
                continue
            wm = WINDOW_M_PER_1600 * s * f.w / 1600.0
            hm = wm * f.h / f.w
            ang = math.degrees(2 * math.atan(wm / 2 / d))
            items.append([p, wm, hm, ang, 0.0])
        total = sum(i[3] for i in items) + GAP_DEG * max(0, len(items) - 1)
        a = total / 2
        for it in items:
            it[4] = a - it[3] / 2  # yaw of its centre, degrees, left positive
            a -= it[3] + GAP_DEG
        return items

    def _draw(self, now):
        self._pump()
        if not self.window:
            return
        w = ctypes.c_int()
        h = ctypes.c_int()
        sdl.SDL_GL_GetDrawableSize(self.window, ctypes.byref(w), ctypes.byref(h))
        w, h = w.value, h.value
        flat = self._flat()
        panels = sorted(self.capture.snapshot(), key=lambda p: p.first_seen)
        for p in panels:
            self._texture(p)

        gl.glClearColor(0.0, 0.0, 0.0, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT)
        if flat:
            self._draw_flat(panels, w, h)
        else:
            self._draw_space(panels, w, h, now)
        self.recorder.frame(w, h, not flat and w >= 3 * h)  # the finished picture, before the red dot and the swap
        sdl.SDL_GL_SwapWindow(self.window)
        if self.pcvr is not None:
            self.pcvr.submitted()

    def _draw_flat(self, panels, w, h):
        """Steady mode: panels side by side across the glasses' canvas, drawn flat; the glasses hold the canvas."""
        self.space.window_depth = self._window_depth((), False, 0.0)  # one picture: no depth, and the windows not read
        gl.glViewport(0, 0, w, h)
        gl.glMatrixMode(GL_PROJECTION)
        gl.glLoadIdentity()
        gl.glMatrixMode(GL_MODELVIEW)
        gl.glLoadIdentity()
        shown = [p for p in panels if p.frame is not None]
        if not shown:
            return
        k, rects = flat_layout([(p.frame.w, p.frame.h) for p in shown], w, h, self.settings["canvas_scale"],
                               self.settings["steady_gap_px"])  # k: canvas pixels per window pixel
        for p, (x, pw, ph) in zip(shown, rects):
            self._quad(p, x, ph / 2, pw, ph, 0.0, 2 * k / w, 2 * k / h)

    def _draw_space(self, panels, w, h, now):
        sbs = w >= 3 * h
        eyes = [(-EYE_M, 0, w // 2), (EYE_M, w // 2, w // 2)] if sbs else [(0.0, 0, w)]
        view = self.head.view() if self.head else (1.0, 0.0, 0.0, 0.0)
        m = (ctypes.c_float * 16)(*fusion.matrix(fusion.qconj(view)))
        # 6DoF (xrdriver.py, the Luma Ultra's place): the Space is drawn from where the head is now, not only
        # turned: its place in the view's axes, shifted out of the modelview as the eyes' offset is.
        pos = self.head.position() if self.head and hasattr(self.head, "position") else (0.0, 0.0, 0.0)
        p_view = fusion.qrot(fusion.qconj(view), pos) if pos != (0.0, 0.0, 0.0) else (0.0, 0.0, 0.0)
        pc = self.pcvr
        if pc is not None and pc.closed():
            self._finish_pcvr()
            pc = None
        # The space pointer: the head's cursor is moved with the pointer, and clicks on the Space's own things
        # (title bars, buttons, cards) reach the app. With app windows on the glasses' output the pointer lives
        # there; on an X11 desktop (not SteamOS) in "Deck screen" too: moving the pointer onto the glasses'
        # display points at the Space, and over the Deck's screen it is the desktop's own pointer as before.
        live = pc is None and (self.capture.virtual or (self.backend == "x11" and not steamos()))
        self.capture.space_pointer = live
        if pc is not None:
            pc.frame(view, self.head.last_gyro if self.head else (0.0, 0.0, 0.0))
            if pc.tick(view) == "leave":
                self.stop_pcvr()
        g = self.capture.glasses_rect
        self.space.window_depth = self._window_depth(panels, sbs and pc is None, now)
        self.space.frame(now, view, panels, (g[2], g[3]) if g else None, live and self.capture.pointer_on_glasses)
        self._edge_recentre(now)
        tex = lambda p: (self.textures.get(p.key) or (None,))[0]  # noqa: E731
        for eye_x, vx, vw in eyes:
            gl.glViewport(vx, 0, vw, h)
            gl.glMatrixMode(GL_PROJECTION)
            gl.glLoadIdentity()
            near = 0.05
            top = near * math.tan(math.radians(FOV_V_DEG) / 2)
            gl.glFrustum(-top * vw / h, top * vw / h, -top, top, near, 100.0)
            gl.glMatrixMode(GL_MODELVIEW)
            gl.glLoadIdentity()
            gl.glTranslatef(-eye_x, 0.0, 0.0)
            if pc is None and p_view != (0.0, 0.0, 0.0):
                # Before the view rotation: in the view's axes, as the eye's offset is (T(-eye) T(-p_view) R^T
                # maps a world point x to R^T (x - p) - eye, the eyes at p + R * eye).
                gl.glTranslatef(-p_view[0], -p_view[1], -p_view[2])
            gl.glMultMatrixf(m)
            if pc is None or not pc.covers():
                self.space.draw(panels, now, tex)
            if pc is not None:
                tv = top / near
                th = tv * vw / h
                pc.draw_eye(0 if (not sbs or vx == 0) else 1, view, (-th, th, tv, -tv), (vx, 0, vw, h))
        self._edge_fade(w, h, sbs)

    def _window_depth(self, panels, two_eyes, now):
        """Depth between windows for this frame (spaceview's window_depth): the Deck screen's windows and the level each
        is drawn at now. None while it is off, with one picture for both eyes (2D: there is nothing to see it by),
        with no Deck screen shown, or where the windows cannot be read (not X11); then they are not looked at either."""
        deck = next((p for p in panels if p.key == "deck" and p.frame is not None and p.w > 0), None)
        on = bool(two_eyes and deck is not None and self.settings.get("window_depth") and hasattr(self.capture, "desk_windows"))
        if hasattr(self.capture, "want_windows"):
            self.capture.want_windows = on
        if not on:
            self._depth = None
            return None
        serial, windows = self.capture.desk_windows
        cut_for = (serial, deck.root_x, deck.root_y, deck.w, deck.h)
        if self._depth is None:
            self._depth = {"for": None, "layers": [], "levels": windowdepth.Levels(), "at": now}
        d = self._depth
        if d["for"] != cut_for:
            # A new list each time the windows change: the Space cuts the picture again when it sees one.
            d["for"] = cut_for
            d["layers"] = windowdepth.layers(windows, deck.root_x, deck.root_y, deck.w, deck.h)
        # No more than a quarter of a second at once: after a pause the windows do not jump.
        levels, desktop = d["levels"].step(d["layers"], min(max(now - d["at"], 0.0), 0.25))
        d["at"] = now
        return (d["layers"], levels, desktop, self.settings["window_depth_amount"], EYE_M)

    def _edge_fade(self, w, h, sbs):
        """EdgeFade "Soft", Pocket XR's default: a smooth fade to black at each eye's edges (96 px outer, 48 inner,
        48 top and bottom; with one picture both sides are outer)."""
        gl.glViewport(0, 0, w, h)
        gl.glMatrixMode(GL_PROJECTION)
        gl.glLoadIdentity()
        gl.glMatrixMode(GL_MODELVIEW)
        gl.glLoadIdentity()
        gl.glEnable(GL_BLEND)
        gl.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        eyes = [(0, w // 2, 96, 48), (w // 2, w // 2, 48, 96)] if sbs else [(0, w, 96, 96)]
        for x0, ew, left_px, right_px in eyes:
            for (ax, bx, ay, by, fade_at) in (
                    (x0, x0 + left_px, 0, h, "left"), (x0 + ew - right_px, x0 + ew, 0, h, "right"),
                    (x0, x0 + ew, 0, 48, "bottom"), (x0, x0 + ew, h - 48, h, "top")):
                X0, X1 = 2 * ax / w - 1, 2 * bx / w - 1
                Y0, Y1 = 2 * ay / h - 1, 2 * by / h - 1
                a = {"left": (1, 0, 0, 1), "right": (0, 1, 1, 0), "bottom": (1, 1, 0, 0), "top": (0, 0, 1, 1)}[fade_at]
                gl.glBegin(GL_QUADS)
                for (vx, vy), al in zip(((X0, Y0), (X1, Y0), (X1, Y1), (X0, Y1)), a):
                    gl.glColor4f(0.0, 0.0, 0.0, al)
                    gl.glVertex3f(vx, vy, 0.0)
                gl.glEnd()
        gl.glDisable(GL_BLEND)

    def _quad(self, p, left, top, pw, ph, z, sx, sy):
        """One panel with its top left at (left, top), size pw x ph; sx, sy: units per window pixel (for the pointer)."""
        if p.active and p.key != "deck":
            b = 6 * sx
            gl.glColor3f(*ACCENT)
            gl.glBegin(GL_QUADS)
            gl.glVertex3f(left - b, top + b * sy / sx, z - 0.001)
            gl.glVertex3f(left + pw + b, top + b * sy / sx, z - 0.001)
            gl.glVertex3f(left + pw + b, top - ph - b * sy / sx, z - 0.001)
            gl.glVertex3f(left - b, top - ph - b * sy / sx, z - 0.001)
            gl.glEnd()
        tex = self.textures.get(p.key)
        if tex is None:
            return
        gl.glEnable(GL_TEXTURE_2D)
        gl.glBindTexture(GL_TEXTURE_2D, tex[0])
        gl.glColor3f(1.0, 1.0, 1.0)
        gl.glBegin(GL_QUADS)
        gl.glTexCoord2f(0, 1); gl.glVertex3f(left, top - ph, z)  # noqa: E702
        gl.glTexCoord2f(1, 1); gl.glVertex3f(left + pw, top - ph, z)  # noqa: E702
        gl.glTexCoord2f(1, 0); gl.glVertex3f(left + pw, top, z)  # noqa: E702
        gl.glTexCoord2f(0, 0); gl.glVertex3f(left, top, z)  # noqa: E702
        gl.glEnd()
        gl.glDisable(GL_TEXTURE_2D)
        if p.pointer is not None:
            px, py = p.pointer
            pts = [(left + (px + x * 1.6) * sx, top - (py + y * 1.6) * sy) for x, y in ((0, 0), (0, 17), (4.5, 13), (12, 12))]
            gl.glColor3f(1.0, 1.0, 1.0)
            gl.glBegin(GL_TRIANGLE_FAN)
            for x, y in pts:
                gl.glVertex3f(x, y, z + 0.002)
            gl.glEnd()
            gl.glColor3f(0.0, 0.0, 0.0)
            gl.glBegin(GL_LINE_LOOP)
            for x, y in pts:
                gl.glVertex3f(x, y, z + 0.003)
            gl.glEnd()

    def _look(self, items, view, now):
        """Look at an app window for a moment and it comes to the front on the Deck's screen."""
        if not self.settings["look"] or self.settings["source"] != "apps" or len(items) < 2:
            self.look_target = None
            return
        fwd = fusion.qrot(view, (0.0, 0.0, -1.0))
        yaw = math.degrees(math.atan2(-fwd[0], -fwd[2]))
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, fwd[1]))))
        d = self.settings["distance"]
        hit = None
        for p, wm, hm, ang, cy in items:
            half_v = math.degrees(math.atan(hm / 2 / d))
            if abs(yaw - cy) <= ang / 2 and abs(pitch) <= half_v:
                hit = p
        if hit is None or hit.active:
            self.look_target = None
            return
        if hit.key != self.look_target:
            self.look_target, self.look_since = hit.key, now
        elif now - self.look_since >= LOOK_DWELL_S:
            self.capture.activate(hit.key)
            self.look_target = None

    def _edge_recentre(self, now):
        """Pointer pushed against the right edge of the Deck's screen for a second: recentre (no keyboard needed)."""
        if getattr(self.capture, "pointer_at_right_edge", False):
            if self.edge_since is None:
                self.edge_since = now
            elif now - self.edge_since > 1.0:
                self.recentre()
                self.log("recentred (pointer held at the right edge)")
                self.edge_since = now + 1e9
        else:
            self.edge_since = None


def main():
    cmd = remote.parse(sys.argv[1:])
    if cmd is not None:
        _, name, how = cmd
        if not remote.send({"button": name, "how": how}):
            print("Pocket XR is not running.", file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    os.environ.setdefault("DISPLAY", ":0")
    sys.exit(App().run())


if __name__ == "__main__":
    main()
