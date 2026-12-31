"""The sounds of a hold-still calibration in Gaming Mode: a soft tick on each of the last three seconds before it
measures, two rising notes when it worked and one low note when it didn't.

Asked for by a tester (Pierre Zammit, 31 Dec 2026), who has only the glasses on: once they lie on the table nothing on
screen can be read. The notes and times are the ones Pocket XR for Windows uses, so both sound alike.

Each sound is one WAV file, written when it plays, handed to whichever of PLAYERS the system has. It goes to the
system's normal output. Each starts with silence (LEAD_S) because an output that was asleep can lose the first moment;
the three ticks are one file, a second apart, so their timing doesn't hang on starting a program three times."""
import array
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import wave

RATE = 48000
LEAD_S = 0.3
TICKS_LEAD_S = 1.0  # play "ticks" this long before the first tick is due
TICKS = 3
FADE_S = 0.008  # each note fades in and out this long, so it doesn't click
PLAYERS = (["paplay", "--latency-msec=100"], ["pw-play"], ["aplay", "-q"])  # paplay comes with the parec that PC screens already use


def _note(hz, seconds, level):
    n = int(RATE * seconds)
    fade = int(RATE * FADE_S)
    return [level * min(1.0, i / fade, (n - 1 - i) / fade) * math.sin(2 * math.pi * hz * i / RATE) for i in range(n)]


def _silence(seconds):
    return [0.0] * int(round(RATE * seconds))


def samples(kind):
    """The sound [kind] ("ticks", "ok" or "failed") as samples from -1 to 1, mono at RATE."""
    if kind == "ticks":
        tick = _note(880, 0.06, 0.25)
        out = _silence(TICKS_LEAD_S)
        for _ in range(TICKS):
            out += tick + _silence(1.0 - len(tick) / RATE)
        return out
    if kind == "ok":
        return _silence(LEAD_S) + _note(660, 0.15, 0.35) + _note(990, 0.15, 0.35) + _silence(0.1)
    return _silence(LEAD_S) + _note(220, 0.4, 0.45) + _silence(0.1)


def write(kind, path):
    data = array.array("h", (int(32767 * s) for s in samples(kind)))
    if sys.byteorder == "big":
        data.byteswap()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data.tobytes())


def _play(kind, log):
    fd, path = tempfile.mkstemp(prefix="pocket-xr-", suffix=".wav")
    os.close(fd)
    why = "no " + ", ".join(p[0] for p in PLAYERS)
    try:
        write(kind, path)
        for cmd in PLAYERS:
            if not shutil.which(cmd[0]):
                continue
            try:
                r = subprocess.run(cmd + [path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, timeout=10)
            except (OSError, subprocess.SubprocessError) as e:
                why = f"{cmd[0]}: {e}"
                continue
            if r.returncode == 0:
                log(f"gaming: calibration sound \"{kind}\" played ({cmd[0]})")
                return True
            why = f"{cmd[0]}: {r.stderr.decode('utf-8', 'replace').strip()[:200]}"
    except OSError as e:
        why = str(e)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    log(f"gaming: calibration sound \"{kind}\" not played ({why})")
    return False


def play(kind, log):
    """Plays [kind] without waiting for it."""
    threading.Thread(target=_play, args=(kind, log), name="calibration-sound", daemon=True).start()
