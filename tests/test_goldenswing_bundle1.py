"""Bundle-or-park: forged readiness never earns live."""
import importlib.util, json, os, pathlib, tempfile, time, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "forecast_readiness", ROOT / "scripts/forecast_readiness.py")
fr = importlib.util.module_from_spec(spec); spec.loader.exec_module(fr)
GOOD_MEASURED = {"p5_auc": 0.6, "ece": 0.05, "friction": 0.6, "stability": 3}

def pieces(d, manifest='{"bundle":"x"}', blocks='[{"id":1}]',
           causal='{"status":"PASS","causal":true}'):
    p = pathlib.Path(d); (p / "bundle").mkdir(exist_ok=True)
    (p / "bundle/manifest.json").write_text(manifest)
    (p / "blocks.json").write_text(blocks)
    (p / "causal.json").write_text(causal)
    return str(p/"bundle"), str(p/"blocks.json"), str(p/"causal.json")

class BundleOrPark(unittest.TestCase):
    def test_undecided_blocked(self):
        r = fr.readiness()
        self.assertEqual((r["verdict"], r["state"]), ("BLOCKED", "UNDECIDED_BLOCKED"))
        self.assertFalse(r["live_allowed"]); self.assertFalse(r["promotion_authorized"])
    def test_forged_not_pass_never_ready(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d); (p/"bundle").mkdir()
            (p/"bundle/junk").write_text("x"); (p/"blocks").write_text("x")
            (p/"causal").write_text("NOT PASS - failed")
            r = fr.readiness(str(p/"bundle"), str(p/"blocks"), str(p/"causal"),
                             decision="bundle", measured=GOOD_MEASURED)
            self.assertEqual(r["state"], "BUNDLE_OWED"); self.assertFalse(r["live_allowed"])
            self.assertEqual(len(r["missing"]), 3)
    def test_all_strict_ready_for_gate_still_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            b, bl, c = pieces(d)
            r = fr.readiness(b, bl, c, decision="bundle", measured=GOOD_MEASURED)
            self.assertEqual((r["verdict"], r["state"], r["missing"]),
                             ("BLOCKED", "READY_FOR_GATE", []))
            self.assertFalse(r["live_allowed"])
    def test_thresholds_null_and_friction_boundary_fail(self):
        with tempfile.TemporaryDirectory() as d:
            b, bl, c = pieces(d)
            for m in ({"p5_auc": None, "ece": 0.05, "friction": 0.6, "stability": 3},
                      {"p5_auc": 0.6, "ece": 0.05, "friction": 0.50, "stability": 3},
                      {"p5_auc": True, "ece": 0.05, "friction": 0.6, "stability": 3}):
                r = fr.readiness(b, bl, c, decision="bundle", measured=m)
                self.assertFalse(r["checks"]["thresholds_measured_pass"], m)
    def test_future_and_stale_blocks_refused(self):
        with tempfile.TemporaryDirectory() as d:
            b, bl, c = pieces(d); now = time.time()
            os.utime(bl, (now + 86400, now + 86400))
            self.assertFalse(fr.readiness(b, bl, c, now=now)["checks"]["fresh_blocks_recent"])
            os.utime(bl, (now - 8*86400, now - 8*86400))
            self.assertFalse(fr.readiness(b, bl, c, now=now)["checks"]["fresh_blocks_recent"])
    def test_park_needs_reason_and_future_review(self):
        now = 1767225600  # 2026-01-01 UTC
        ok = fr.readiness(now=now, decision="park", park_reason="no MT5 host",
                          review_date="2026-02-01")
        self.assertEqual(ok["state"], "PARKED"); self.assertFalse(ok["live_allowed"])
        for kw in (dict(park_reason="", review_date="2026-02-01"),
                   dict(park_reason="x", review_date="2025-01-01"),
                   dict(park_reason="x", review_date="junk")):
            r = fr.readiness(now=now, decision="park", **kw)
            self.assertNotEqual(r["state"], "PARKED", kw)
    def test_duplicate_key_and_empty_blocks_refused(self):
        with tempfile.TemporaryDirectory() as d:
            b, bl, c = pieces(d, causal='{"status":"PASS","status":"PASS","causal":true}')
            self.assertFalse(fr.readiness(b, bl, c)["checks"]["causal_pass_recorded"])
            b, bl, c = pieces(d, blocks='{"blocks":[]}')
            self.assertFalse(fr.readiness(b, bl, c)["checks"]["fresh_blocks_present"])
    def test_unknown_decision_named(self):
        r = fr.readiness(decision="ship-it")
        self.assertTrue(any("unknown decision" in m for m in r["missing"]))
        self.assertFalse(r["live_allowed"])

if __name__ == "__main__":
    unittest.main()
