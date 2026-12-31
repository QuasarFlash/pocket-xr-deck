"""The calibration's countdown and sounds in Gaming Mode (Pierre Zammit, 31 Dec 2026): 8 seconds to lay the glasses down,
measuring again while they still move, and a sound for how it went."""
import math
import os
import random
import sys
import tempfile
import threading
import unittest
import wave
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from pocketxr import calsounds, fusion, gaming, hidimu, i18n  # noqa: E402

HZ = 250
DEG = math.pi / 180


class Glasses:
    vendor, product = 0x3318, 0x0442


class Countdown(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.now = 1000.0
        self.sounds = []
        self.random = random.Random(1)
        for p in (mock.patch.object(gaming.time, "monotonic", lambda: self.now),
                  mock.patch.object(gaming.calsounds, "play",
                                    lambda kind, log: self.sounds.append((round(self.now - 1000.0, 1), kind))),
                  mock.patch.object(gaming.fusion, "BIAS_FILE", os.path.join(d.name, "gyro-bias.json")),
                  mock.patch.object(i18n, "tr", lambda s, **k: s.format(**k) if k else s)):
            p.start()
            self.addCleanup(p.stop)
        g = self.g = gaming.Gaming.__new__(gaming.Gaming)
        self.lines = []
        g.log = self.lines.append
        g.lock = threading.RLock()
        g.settings = dict(gaming.DEFAULTS)
        g.glasses = Glasses()
        g.head = fusion.HeadFusion("one", family="air")
        g.reader = object()
        g.cal_text = "old"

    def run_for(self, seconds, sway=0.02, reports=True, stop=False):
        """[seconds] of motion reports, each axis spread [sway] deg/s round a zero of 0.4, with the loop's steps."""
        for _ in range(int(seconds * HZ)):
            self.now += 1.0 / HZ
            if reports:
                gyro = [(0.4 + self.random.gauss(0, sway)) * DEG for _ in range(3)]
                self.g.head.report(int(self.now * 1e9), gyro, (0.0, 9.8, 0.0))
            self.g._step_calibration(self.now)
            if stop and self.g.cal_run is None:
                return

    def text(self):
        return self.g._calibration_step_text(self.now)

    def test_counts_down_then_measures_and_saves(self):
        self.g._start_calibration()
        self.assertEqual(self.g.cal_text, "")
        said = []
        while self.g.cal_run and not self.g.cal_run["measuring"]:
            if self.text() not in said:
                said.append(self.text())
            self.run_for(0.1, sway=20.0)  # carried to the table: none of this may be measured
        self.assertEqual(said, ["Lay the glasses down now, somewhere they can't move. Measuring in %d." % n
                                for n in range(8, 0, -1)])
        self.assertAlmostEqual(self.now - 1000.0, 8.0, delta=0.15)
        self.assertEqual(self.text(), "Measuring. Leave them still.")
        self.run_for(20, stop=True)
        self.assertAlmostEqual(self.now - 1000.0, 12.0, delta=0.3)
        self.assertIsNone(self.g.cal_run)
        self.assertEqual(self.text(), "")
        self.assertEqual(self.g.cal_text, "Calibrated. Saved for these glasses.")
        self.assertEqual([k for _, k in self.sounds], ["ticks", "ok"])
        self.assertAlmostEqual(self.sounds[0][0], 4.0, delta=0.1)  # the file's first tick is a second in: 3 to go
        for b in fusion.load_bias("3318:0442", gaming.fusion.BIAS_FILE):
            self.assertAlmostEqual(abs(b) / DEG, 0.4, delta=0.01)

    def test_measures_again_when_they_moved_first(self):
        self.g._start_calibration()
        self.run_for(10, sway=20.0)
        self.run_for(20, stop=True)
        self.assertEqual([k for _, k in self.sounds], ["ticks", "ok"])
        self.assertAlmostEqual(self.now - 1000.0, 16.0, delta=0.3)
        self.assertEqual(self.g.cal_text, "Calibrated. Saved for these glasses.")

    def test_gives_up_when_they_keep_moving(self):
        before = list(self.g.head.bias)
        self.g._start_calibration()
        self.run_for(60, sway=20.0, stop=True)
        self.assertEqual([k for _, k in self.sounds], ["ticks", "failed"])
        self.assertLessEqual(self.now - 1000.0, 38.1)
        self.assertIsNone(self.g.head.cal)
        self.assertEqual(self.g.head.bias, before)
        self.assertEqual(self.g.cal_text, "The glasses moved. Lay them on something still and try again.")

    def test_no_reports_ends_too(self):
        self.g._start_calibration()
        self.run_for(60, reports=False, stop=True)
        self.assertEqual([k for _, k in self.sounds], ["ticks", "failed"])
        self.assertIn("No movement reached", self.g.cal_text)

    def test_unplugged_meanwhile(self):
        self.g._start_calibration()
        self.run_for(2)
        self.g.head = None
        self.g._step_calibration(self.now)
        self.assertIsNone(self.g.cal_run)
        self.assertEqual([k for _, k in self.sounds], ["failed"])

    def test_a_second_press_does_not_start_it_over(self):
        self.g._start_calibration()
        run = self.g.cal_run
        self.run_for(3)
        self.g._start_calibration()
        self.assertIs(self.g.cal_run, run)

    def test_the_view_off_still_reads_the_motion_until_it_ends(self):
        r = self.g.reader = hidimu.AirReader(lambda *a: None, 0x0442, nodes=lambda: [])
        self.g.settings["mode"] = "off"
        self.g._update_paused()
        self.assertTrue(r.paused)
        self.g._start_calibration()
        self.assertFalse(r.paused)
        self.run_for(20, stop=True)
        self.assertTrue(r.paused)

    def test_the_panel_shows_the_countdown(self):
        with open(os.path.join(HERE, "..", "decky", "src", "index.tsx"), encoding="utf-8") as f:
            self.assertIn("st.calibration_step", f.read())


class Sounds(unittest.TestCase):
    def test_ticks_are_a_second_apart(self):
        s = calsounds.samples("ticks")
        starts = [i for i in range(1, len(s)) if s[i] and not any(s[max(0, i - 4800):i])]
        self.assertEqual([round(i / calsounds.RATE, 2) for i in starts], [1.0, 2.0, 3.0])

    def test_files_are_good_and_never_clip(self):
        with tempfile.TemporaryDirectory() as d:
            for kind in ("ticks", "ok", "failed"):
                self.assertLess(max(map(abs, calsounds.samples(kind))), 0.5)
                path = os.path.join(d, kind + ".wav")
                calsounds.write(kind, path)
                with wave.open(path) as w:
                    self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 48000))
                    self.assertGreater(w.getnframes(), 0)

    def test_the_next_player_is_tried_and_the_file_goes(self):
        ran, lines = [], []

        def run(cmd, **k):
            self.assertTrue(os.path.getsize(cmd[-1]) > 1000)
            ran.append(cmd)
            return mock.Mock(returncode=0 if cmd[0] == "pw-play" else 1, stderr=b"no server")
        with mock.patch.object(calsounds.shutil, "which", lambda c: "/usr/bin/" + c), \
                mock.patch.object(calsounds.subprocess, "run", run):
            self.assertTrue(calsounds._play("ok", lines.append))
        self.assertEqual([c[0] for c in ran], ["paplay", "pw-play"])
        self.assertFalse(os.path.exists(ran[0][-1]))
        with mock.patch.object(calsounds.shutil, "which", lambda c: None):
            self.assertFalse(calsounds._play("ok", lines.append))
        self.assertIn("not played (no paplay", lines[-1])


if __name__ == "__main__":
    unittest.main()
