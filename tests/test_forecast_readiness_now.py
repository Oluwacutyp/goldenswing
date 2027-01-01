"""Hostile now= must earn a named BLOCKED verdict, never crash
or park at the epoch. Library-only residual from hostile2."""
import json, math, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import forecast_readiness as fr

BAD_NOW = [math.inf, -math.inf, math.nan, "x", "1767225600",
           True, False, 1e30, -1e30, 10 ** 30, 10 ** 400,
           [], {}, object()]

class NowHostile(unittest.TestCase):
    def blocks(self, d):
        p = os.path.join(d, "blocks.json")
        with open(p, "w") as fh:
            json.dump({"blocks": [{"id": 1}]}, fh)
        return p

    def test_bad_now_named_blocked_never_crash(self):
        with tempfile.TemporaryDirectory() as d:
            bl = self.blocks(d)
            for now in BAD_NOW:
                r = fr.readiness(blocks=bl, now=now)
                self.assertEqual(r["verdict"], "BLOCKED", now)
                self.assertFalse(r["live_allowed"], now)
                self.assertFalse(r["checks"]["now_valid"], now)
                self.assertFalse(r["checks"]["fresh_blocks_recent"], now)
                self.assertTrue(any("now" in m for m in r["missing"]), now)
                self.assertNotEqual(r["state"], "READY_FOR_GATE", now)

    def test_bad_now_never_parks(self):
        for now in BAD_NOW:
            r = fr.readiness(now=now, decision="park",
                             park_reason="no MT5 host",
                             review_date="2999-01-01")
            self.assertNotEqual(r["state"], "PARKED", now)
            self.assertFalse(r["live_allowed"], now)

    def test_good_now_unchanged(self):
        r = fr.readiness(now=1767225600, decision="park",
                         park_reason="no MT5 host",
                         review_date="2026-02-01")
        self.assertEqual(r["state"], "PARKED")
        self.assertTrue(r["checks"]["now_valid"])
        self.assertFalse(r["live_allowed"])
        r = fr.readiness()  # now=None -> wall clock
        self.assertTrue(r["checks"]["now_valid"])
        self.assertEqual(r["verdict"], "BLOCKED")

if __name__ == "__main__":
    unittest.main()
