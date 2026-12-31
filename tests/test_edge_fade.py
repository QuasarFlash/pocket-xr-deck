"""Edge fade, called Feathered edges until 0.7.32 (Pierre Zammit, 25 Dec 2026): the Quick Access slider, what the effect
gets, and off by default."""
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from pocketxr import gaming  # noqa: E402


class FakeReshade:
    def __init__(self):
        self.sent = []

    def set_floats(self, key, values):
        self.sent.append((key, tuple(values)))

    def last(self, key):
        return [v for k, v in self.sent if k == key][-1]


class FeatherTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = mock.patch.object(gaming, "CONFIG", os.path.join(d.name, "gaming.json"))
        p.start()
        self.addCleanup(p.stop)
        g = self.g = gaming.Gaming.__new__(gaming.Gaming)
        g.log = lambda *a: None
        g.lock = threading.RLock()
        g.settings = dict(gaming.DEFAULTS)
        g.reshade = FakeReshade()
        g.space_on = True

    def test_percent_is_kept_in_range(self):
        for v, want in ((0, 0), (43, 45), (100, 100), (-5, 0), (400, 100), ("x", 0), (None, 0),
                        (float("nan"), 0), (float("inf"), 0)):
            self.assertEqual(gaming.feather_percent(v), want)

    def test_full_is_the_old_ten_percent_and_every_step_fades_more(self):
        self.assertAlmostEqual(gaming.feather_width(100), 0.15 * 0.10)
        widths = [gaming.feather_width(p) for p in range(0, 101, 5)]
        self.assertEqual(widths[0], 0.0)
        self.assertGreater(widths[1], gaming.EDGE)
        self.assertEqual(widths, sorted(set(widths)))

    def test_off_by_default_and_the_thin_edge_stays(self):
        self.g._send_mode()
        self.assertEqual(self.g.reshade.last("pxr_feather"), (0.0, 0.0, 0.0, 0.0))
        self.assertEqual(self.g.reshade.last("pxr_mode"), (1.0, gaming.EDGE, 0.0, 0.0))

    def test_the_slider_is_saved_and_reaches_the_effect(self):
        self.request({"op": "set_feather", "percent": 50})
        self.assertAlmostEqual(self.g.reshade.last("pxr_feather")[0], (gaming.EDGE + gaming.FEATHER_MAX) / 2)
        self.assertEqual(gaming.load_settings()["feather"], 50)
        self.request({"op": "set_feather", "percent": 0})
        self.assertEqual(self.g.reshade.last("pxr_feather")[0], 0.0)

    def test_it_is_saved_with_no_gamescope(self):
        self.g.reshade = None
        self.request({"op": "set_feather", "percent": 20})
        self.assertEqual(gaming.load_settings()["feather"], 20)

    def request(self, req):
        self.g.panel_version = None
        with mock.patch.object(gaming.Gaming, "status", lambda s: {}):
            self.g._request(req)


if __name__ == "__main__":
    unittest.main()
