"""Hostile evidence/argv never crashes or silently rewrites readiness."""
import contextlib
import importlib.util
import io
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "forecast_readiness_hostile",
    ROOT / "scripts" / "forecast_readiness.py")
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)

DEEP = "[" * 20000 + "]" * 20000


class HostileReadiness(unittest.TestCase):
    def test_deeply_nested_evidence_named_missing_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            nested = p / "nested.json"
            nested.write_text(DEEP)
            bundle = p / "bundle"
            bundle.mkdir()
            (bundle / "manifest.json").write_text(
                '{"a":' * 20000 + "1" + "}" * 20000)
            for kw, check in (
                    ({"blocks": str(nested)},
                     "fresh_blocks_present"),
                    ({"causal_pass": str(nested)},
                     "causal_pass_recorded"),
                    ({"measured": str(nested)},
                     "thresholds_measured_pass"),
                    ({"bundle": str(bundle)},
                     "mt5_bundle_manifest")):
                r = fr.readiness(**kw)
                self.assertEqual(r["verdict"], "BLOCKED")
                self.assertFalse(r["live_allowed"])
                self.assertFalse(r["checks"][check])

    def test_duplicate_flag_refused_not_last_wins(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = fr.main(["--decision", "park",
                          "--park-reason", "x",
                          "--review-date", "2999-01-01",
                          "--decision", "bundle"])
        self.assertEqual(rc, 2)
        self.assertIn("duplicate flag --decision", err.getvalue())
        self.assertNotIn("PARKED", out.getvalue())

    def test_unknown_flag_not_echoed(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = fr.main(["--secret-shaped-token-xyz"])
        self.assertEqual(rc, 2)
        self.assertNotIn("secret-shaped", err.getvalue())

    def test_check_still_blocked_exit_1(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fr.main(["--check"]), 1)


if __name__ == "__main__":
    unittest.main()
