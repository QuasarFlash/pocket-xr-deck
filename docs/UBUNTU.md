# Pocket XR on Ubuntu (and other Linux than SteamOS)

What this covers: the Linux app away from the Steam Deck, mainly on Ubuntu 24.04 LTS and 26.04 LTS. What was
observed and how is written down here; anything not observed is called untested.

## How it reads the screen

`pocketxr/session.py` picks one of two ways when the app starts, and logs which (`desktop: gnome on wayland, not
SteamOS; screen through mutter`):

| Session | Way | What works |
| --- | --- | --- |
| X11: SteamOS's Plasma (X11), Kubuntu's Plasma (X11), Ubuntu 24.04's "Ubuntu on Xorg", others | `xcapture.py` (X11), as on the Deck | Deck screen and App windows |
| GNOME on Wayland: Ubuntu's default, and its only GNOME session from 25.10 (GNOME 49 removed X11) | `mutter.py` and the native helper `pxr-mutter` | The main screen only |
| Any other Wayland desktop (Plasma on Wayland, others) | none: it says so and stops, as before | Nothing yet |

`POCKETXR_BACKEND=x11` or `mutter` forces one. `POCKETXR_MAIN_MONITOR=<connector>` picks the main screen on GNOME
(for testing).

### GNOME on Wayland: Mutter's own interfaces

On Wayland an app cannot read the screen or move the pointer itself. GNOME's compositor, Mutter, offers both on the
user's session bus with no dialog: `org.gnome.Mutter.ScreenCast` (a monitor's picture as a PipeWire stream, the
pointer as metadata) and `org.gnome.Mutter.RemoteDesktop` (pointer and keys, linked to that stream).
`org.gnome.Mutter.DisplayConfig` lists the monitors. These are what GNOME's own screen sharing uses.

`native/mutter/pxr_mutter.c` (built by `native/mutter/build.sh`, needs only GLib and PipeWire) speaks them and puts
the newest frame in a shared memory file; `pocketxr/mutter.py` reads it. Its stdin and stdout are described at the
top of the C file.

- The main screen: the built-in panel (eDP, LVDS, DSI), else the primary monitor. The glasses: a monitor whose maker
  or name says XREAL, VITURE and the like, else the other monitor.
- The view opens on the glasses' monitor as a native Wayland window (`SDL_VIDEODRIVER=wayland,x11`).
- When the pointer comes onto the view, it is put back on the main screen through the remote desktop session.
- GNOME shows its orange screen sharing icon in the top bar while Pocket XR runs. That is the screen cast.
- **App windows** (each app in its own place) need a list of windows Wayland gives no app. Choosing it shows the main
  screen. A small GNOME Shell extension could give that list later; not built.

### X11 with GNOME's window manager (Ubuntu on Xorg)

The Deck's X11 code works with Mutter as with KWin, with one change: GNOME's own apps (GTK 4) draw their own title
bar and a shadow round it, inside their X window. The shadow's size is in `_GTK_FRAME_EXTENTS`; the picture now
leaves it out, and an app moved onto the glasses is sized so that its visible part fills its screen.

## Installing

`install.sh` on anything but SteamOS also:

- Checks for Python's Tk, SDL2, cairo, librsvg and OpenGL. Ubuntu leaves `python3-tk` out. With `apt-get` it offers
  to install what is missing (`sudo apt-get install`), else names it. Saying no installs the rest anyway; the app then
  starts without the panel (no Tk) or says which library is missing (no SDL2), rather than a traceback.
- Offers a udev rule, `/etc/udev/rules.d/70-pocket-xr.rules`, so the person at the computer can read XREAL (3318),
  VITURE (35ca) and Nintendo (057e, Joy-Cons) USB HID devices (`TAG+="uaccess"`). The Air family and VITURE head
  tracking need it; the Aura's head tracking comes over its USB network and does not. `uninstall.sh` leaves the rule
  and says how to remove it.
- On GNOME, adds keyboard shortcuts for what the Deck's back buttons do, beside any custom shortcuts already there:
  Super+Alt+R recentre (L4 tap), Super+Alt+V Window in space or Steady 6DoF (L4 hold), Super+Alt+L launcher (L5 tap),
  Super+Alt+C Control Center (R5 tap). They run `pocket-xr --button <name> <tap|hold>`, which reaches the running app
  through a socket in `$XDG_RUNTIME_DIR` (`pocketxr/remote.py`). Other desktops can bind the same command by hand.
  `uninstall.sh` takes them out again, leaving the others.
- Skips the SteamOS-only parts: the Gaming Mode service (unless `gamescope` is there), the Decky panel, and the
  Deck-on-your-phone host (unless `kwin_wayland` is there).

## What was observed (21 Nov 2026)

All without glasses, on Mike's Windows PC in two throwaway WSL 2 distros (`pxr-u2404`: Ubuntu 24.04.1, GNOME Shell
46.0, Mutter 46.2, PipeWire 1.0.5, Python 3.12.3; `pxr-u2604`: Ubuntu 26.04, GNOME Shell 50.1, PipeWire 1.6.2, Python
3.14.4). No GPU there: GNOME ran on its software renderer.

GNOME on Wayland: `gnome-shell --headless --wayland --virtual-monitor 1280x800 --virtual-monitor 1920x1080` in its
own D-Bus session with PipeWire and WirePlumber. The second monitor stood in for the glasses, which Pocket XR then
treats as unknown glasses (no head tracking, the picture shown flat).

- 24.04 and 26.04: `pxr-mutter` listed both monitors, recorded the main one with no dialog, and frames arrived
  (BGRx, 1920x1080 and 1280x800). The same binary, built on 24.04, ran on 26.04.
- Pointer moves sent through the remote desktop session landed where sent, read back from the stream's pointer data
  (600,400; 610,410; 1200,100). Mutter only sends the pointer data when the client's size range for it reaches
  Mutter's (it asks room for a 384x384 pointer); a smaller range left it out.
- 24.04 and 26.04: the app started (`screen through mutter`, `SDL video driver wayland`), opened its view full screen
  on the stand-in glasses, and the view showed the live main screen, a terminal's clock ticking and the control panel
  (Tk through Xwayland) in it. Screenshots of the stand-in glasses' monitor were taken through a second `pxr-mutter`.
- 24.04: with the pointer moved onto the stand-in glasses, the app logged it and put it back on the main screen (the
  main stream's pointer then read 960,540). In later runs on both releases the test's pointer move did not reach the
  view, so this is not shown to work reliably; untested with a real mouse.
- Install from a release-shaped folder: on 24.04 everything present; on 26.04 with `python3-tk` and `libsdl2-2.0-0`
  missing, it named them (no terminal, so it did not ask). The four shortcuts were added once (a second install kept
  them, no duplicates); `pocket-xr --button L5 tap` and `L4 tap` reached the running app (launcher, recentre);
  `uninstall.sh` left the shortcut list empty again. Before SDL2 was installed the app stopped with a traceback; it
  now names the library instead (that message itself untested).
- All of `tests/` pass on both (Python 3.12 and 3.14).

GNOME on X11 (24.04's Ubuntu on Xorg): `gnome-shell --x11` in Xvfb, one 3200x1080 screen, the left 1280x800 standing
in for the main screen and the rest for the glasses' output; `XCapture` driven directly, without SDL.

- Mutter lists the EWMH calls Pocket XR uses (`_NET_MOVERESIZE_WINDOW`, `_NET_RESTACK_WINDOW`,
  `_NET_ACTIVE_WINDOW`, `_NET_CLOSE_WINDOW`, `_NET_CLIENT_LIST_STACKING`).
- Deck screen: grabbed. App windows: xterm and GNOME's Text Editor listed, moved onto the stand-in glasses at
  1920x1080 (less GNOME's top bar, which a separate glasses monitor would not have), grabbed, and put back exactly
  where they were (Text Editor 822x642 at -11,241 before and after).
- Text Editor's picture first had a black shadow margin (61, 61, 55, 67); left out since.
- While GNOME's Overview was showing, a GTK 4 window moved to a new size had not redrawn; after leaving the Overview
  it had.

## Head tracking on VITURE glasses with no HID interface: XR Linux Driver

A VITURE Luma Ultra (35ca:1104) exposes one vendor specific interface (class 0), not HID, so it has no hidraw node
and Pocket XR's own VITURE reader has nothing to open (`app.py:_own_viture_imu`). With
wheaney/XRLinuxDriver installed and running, its OpenTrack UDP output gives the head's pose instead, read by
`pocketxr/xrdriver.py`:

- The driver must send its OpenTrack pose to Pocket XR: `output_mode=external_only` and `external_mode=opentrack`,
  or `xr_driver_cli --opentrack-app --opentrack-app-ip 127.0.0.1 --opentrack-app-port 4242`. Pocket XR binds
  127.0.0.1:4242 (the port is `xrdriver_port` in settings.json) and sends nothing.
- A packet is six little endian doubles: x, y, z, yaw, pitch, roll (degrees, in the driver's NWU axes from
  `quaternion_to_euler_zyx()`). XR Linux Driver 2.11.9 sends 52 bytes, a u32 frame counter after them; 2.12.x sends
  the 48 bytes alone. Both are read. x, y, z are the head's place in the driver's own units; `xrdriver.py` turns them
  into metres (`position_scale`: 2.54 m on VITURE glasses, 4.064 m on XREAL's, from XRLinuxDriver's
  `lens_distance_ratio` and `LENS_TO_PIVOT_CM`).
- Orientation and place both reach the Space: the view turns with yaw, pitch and roll, and moves with the position
  (6DoF, as the Luma Ultra's Carina VIO gives it), so windows stay put in the room as you lean or step; hit testing
  and the cursor ray start at the head's place too (`space.surface_uv`'s `origin`, `app._draw_space`'s modelview
  shift). The driver sends one packet per motion sample; the stream starts once its calibration is done. The first
  packet is recentred as straight ahead, level and level with the horizon (`follow_roll=True`: the driver's pose
  carries the glasses' roll; the gyro fusion's roll already comes from gravity), and a recentre makes the head's
  place the middle again (`HeadFusion.recentre`). The panel's **XR Linux Driver head tracking** switch turns the
  source off and on (`xrdriver_tracking` in settings.json; on at first when it applies); **Head position (6DoF)**
  (`sixdof`, on at first) turns the place off for 3DoF only, and on again with the head's present place as the
  middle. The View segment ("Window in space" / "Steady 6DoF") is only shown where the glasses can hold Steady
  themselves (`steady_ok`: Aura, One + Eye); elsewhere it used to show Steady greyed out, now the card is hidden
  and Window in space is the only one. The health log line for this source reads `pose N/s, place x, y, z m` where
  the gyro fusion's reads `imu N/s, gyro zero ..., rests`: there are no IMU zeros or rest blocks to report here.
- **The pointer on an X11 desktop with the Deck screen alone:** `capture.space_pointer` used to be on only with
  app windows on the glasses' output, so in "Deck screen" the reticle stayed in the middle of the gaze and a click
  on the Space's cards did nothing (the view is click-through except its chrome spot, which the capture only uses
  while the space pointer is on). On an X11 desktop (not SteamOS) it is now on for the Deck screen too: moving
  the pointer onto the glasses' display warps it to the view's chrome spot and sums its moves into the reticle;
  a click there reaches Pocket XR, so the launcher, Control Center and window buttons work. Over the Deck's screen
  the pointer is the desktop's own, as before. SteamOS is unchanged (`app.py`, `xcapture.py`).
- **A white Control Center or launcher after a replug:** the card's painted spec stayed in `card_specs` across the
  view being closed and opened again (its key had not changed), holding the GL texture name of the old context, so
  the first card opened after replug was drawn white while its items still answered clicks. `forget_textures()`
  now clears `card_specs` and the closing cards too (`tests/test_view_textures.py`).
- **XR Linux Driver's pose after a replug:** unplugging and plugging the glasses back stopped the old PoseReader
  with `stop = True` while its thread was asleep in `recv` on UDP 127.0.0.1:4242; the new PoseReader started
  right away and failed with `UDP socket 127.0.0.1:4242 failed ([Errno 98] Address already in use)`, so posture
  stayed at 0 packets/s. `PoseReader.close()` closes the socket at once (app.py `_drop_reader`) and a new reader
  retries the bind for up to 2 s (`BIND_WAIT_S`). `tests/test_xrdriver.py`: the next reader on the same port
  receives packets.
- **The glasses' output mode after a replug:** a Luma Ultra unplugged and plugged again comes back in X's
  preferred 1920x1080@60 (NVIDIA `nvidia-auto-select`, Xorg log) and its lenses stay black although the app is
  drawing on that output (the framebuffer has the Space; health 144 fps; xdriver pose back 13 s later). Setting
  the output to 1920x1200@120 with `xrandr` shows it again. Now `glassesmode.py` runs `xrandr --query`, finds the
  output at the glasses' geometry and, on a VITURE Luma Ultra (`luma` in the name or 35ca:1104) on the X11
  backend, sets it to 1920x1200 at the highest rate offered (120) when it isn't already there; `app.py` does
  this when it opens the view (start and after a replug) and restarts SDL's video subsystem to read the new
  display bounds, since SDL caches them until then (checked live: displays() stayed at 1080 after xrandr until
  SDL video restarted). `tests/test_glassesmode.py`; tried live with the glasses by the user.
- **Back to the desktop pointer from the Space:** with the pointer on the glasses' display in "Deck screen", the
  space pointer holds the real pointer warped to the view's chrome spot. Leaving needed pushing the reticle 8°
  past its 28° left limit (about 900 px of mouse at speed 5), any right move reset the count, and with "Cursor
  follows head" off (`_room_cursor`, the user's setting) pushing past the left edge only brought the cursor back
  in and never left at all. Now a push of 1.5° (about 38 px) past the left edge leaves, in both cursor modes; the
  push decays as the pointer comes back instead of resetting, and the capture logs `pointer: on the glasses'
  display (space pointer)` / `pointer: back on the Deck's screen` each time it switches
  (`tests/test_space_pointer.py`). On SteamOS (a Deck) the push stays 8°, as the trackpad overshoots the edge
  easily (`LEAVE_PUSH_DEG_STEAMOS`); the decay and both cursor modes apply there too.
- **The Launcher and Control Center from the glasses:** before, they could only be opened from the panel, the
  Deck's back buttons (L5 / R5) or keys mapped in `settings.json`; nothing in the Space opened them. Now every
  window's control row (capsules above it: Move, Reset, Close) has two more buttons on its free left end, before
  Back on app windows: the app grid opens the Launcher and the sliders the Control Center (`space.buttons`,
  `spaceview._controls` and `_click`, icons in `ui.icon`). They stay clickable with the screens locked (`space.zone`
  only blocks Move and Reset). Checked with the capsule drawn plain and hovered and with `tests/test_space.py`,
  not yet with the glasses.

Observed on a Linux Mint 22.3 desktop (Cinnamon, X11) with a VITURE Luma Ultra and XR Linux Driver 2.11.9: 1000
packets a second, 52 bytes each, and the Space drawn with the pose (health log: `pose 1000/s, place +0.00, +0.00,
+0.00 m, 6dof`). Not yet tried on SteamOS's Gaming Mode (gamescope) or with a Deck.

## Untested

- Everything with real glasses on Ubuntu: head tracking, the XREAL Aura's USB network under Ubuntu's NetworkManager,
  the udev rule, the glasses' monitor names, sharpness, Steady 6DoF.
- A real GNOME session on hardware (GPU, a real mouse and touchpad), fractional scaling, and the Wayland view's
  frame rate. Each frame is copied through shared memory, as `XGetImage` copies on X11.
- Kubuntu (Plasma X11 or Wayland), other distributions, GNOME's Xorg session with a real second monitor.
- PC VR on Ubuntu: `libpxr_pcvr.so` links SteamOS's `libavcodec.so.61`; 26.04 has FFmpeg 7.1 (the same soname),
  24.04 has 6.1 (`.60`), so it cannot load there.
- Show a PC and the Deck-on-your-phone host on GNOME.

## Testing it again

The headless GNOME session used above, as a sketch (as a normal user in a throwaway WSL distro with `gnome-shell`,
`xwayland`, `pipewire`, `wireplumber`, `dbus-user-session`; WSLg's read-only `/tmp/.X11-unix` must be swapped for a
writable one first, as root):

```bash
export XDG_RUNTIME_DIR=/tmp/xdg-$(id -u) XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=ubuntu:GNOME
dbus-run-session -- bash -c 'pipewire & wireplumber & gnome-shell --headless --wayland \
  --virtual-monitor 1280x800 --virtual-monitor 1920x1080 & sleep 5; export WAYLAND_DISPLAY=wayland-0 DISPLAY=:0 \
  XAUTHORITY=$(ls $XDG_RUNTIME_DIR/.mutter-Xwaylandauth.*); python3 -m pocketxr'
```

`pxr-mutter` on its own: `record Meta-1` then `move 600 400` on its stdin; the frame and pointer are in
`/dev/shm/pxr-mutter-<pid>`. GNOME starts in the Overview; `key 65307 1` and `key 65307 0` (Escape) leave it.
