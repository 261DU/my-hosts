import io
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import app


class AppTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mode = self.root / "cf" / "mode"
        self.domains = self.root / "domains.txt"
        self.enterContext(patch.multiple(
            app, DATA=tmp.name, STATE_FILE=self.root / "state.json",
            DOMAINS_FILE=self.domains, CF_MODE_FILE=str(self.mode),
            CF_RESULT=self.root / "missing.csv", CF_IPV6=False, last_cf_count=0,
            MAX_LATENCY=800, MAX_LATENCY_OVERRIDE={}, SWITCH_RATIO=0.8,
            KEEP_DAYS=3, HEALTH_MAX_AGE=26))
        self.enterContext(redirect_stdout(io.StringIO()))

    def pick(self, new, old):
        prev = dict(ip="192.0.2.1", lat=500, ts=time.time())
        scores = [(new, "192.0.2.2"), (old, prev["ip"])]
        return app.pick("example.org", "IP", scores, prev, "test", 2)["ip"]

    def test_limit_before_stickiness(self):
        self.assertEqual(self.pick(790, 850), "192.0.2.2")
        self.assertEqual(self.pick(700, 800), "192.0.2.1")
        self.assertEqual(self.pick(500, 800), "192.0.2.2")
        app.MAX_LATENCY_OVERRIDE["example.org"] = 750
        self.assertEqual(self.pick(700, 800), "192.0.2.2")

    def test_schedule(self):
        now = datetime(2026, 1, 1, 20)
        with patch.object(app, "RUN_AT", "25:00,-1:00,04:60,abc,19:00"):
            self.assertEqual(app.next_run(now), datetime(2026, 1, 2, 19))
        with patch.object(app, "RUN_AT", "24:00"):
            self.assertEqual(app.next_run(now), datetime(2026, 1, 2, 4))

    @patch("app.best_ip")
    def test_generation_and_health(self, best):
        self.assertFalse(app.check_results())
        self.domains.write_text("example.org")
        best.return_value = dict(ip="192.0.2.1", lat=88, ts=time.time())
        app.run()
        self.assertEqual(self.mode.read_text(), "off")
        self.assertTrue(app.check_results(verbose=True))
        self.assertIn("192.0.2.1 example.org", (self.root / "hosts.txt").read_text())
        self.assertIn("NOERROR;A;192.0.2.1", (self.root / "adguard.txt").read_text())
        os.utime(self.root / "hosts.txt", (1, 1))
        self.assertFalse(app.check_results())
        self.domains.write_text("[cloudflare]\nexample.org")
        best.return_value = None
        with patch("app.best_cf_ip", return_value=None):
            app.run()
        self.assertEqual(self.mode.read_text(), "on")
        self.assertFalse(app.check_results())


if __name__ == "__main__":
    unittest.main()
