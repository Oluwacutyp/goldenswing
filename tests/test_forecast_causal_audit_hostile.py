"""Hostile argv/evidence never crashes or rewrites causal audit."""
import contextlib
import importlib.util
import io
import pathlib
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Stub the goldenswing package: this operator's argv/evidence
# handling is under test, not the causal matrix itself.
_gs = types.ModuleType("goldenswing")
_fc = types.ModuleType("goldenswing.forecast")
_causal = types.ModuleType("goldenswing.forecast.causal")
_remeasure = types.ModuleType("goldenswing.forecast.remeasure")
_causal.causal_audit = lambda frames, sources, rem, gate: {
    "status": "fail",
    "causal_matrix": {"status": "fail", "cells_total": 0,
                      "cells_failed": 0},
    "promotion_authorized": False,
    "live_allowed": False,
}
_remeasure.load_repo_frames = lambda root: ({}, [])
sys.modules.setdefault("goldenswing", _gs)
sys.modules.setdefault("goldenswing.forecast", _fc)
sys.modules["goldenswing.forecast.causal"] = _causal
sys.modules["goldenswing.forecast.remeasure"] = _remeasure

_spec = importlib.util.spec_from_file_location(
    "forecast_causal_audit_hostile",
    ROOT / "scripts" / "forecast_causal_audit.py")
ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ca)

DEEP = "[" * 20000 + "]" * 20000


def _run(argv, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        rc = ca.main(argv, **kw)
    return rc, out.getvalue(), err.getvalue()


class HostileCausalAudit(unittest.TestCase):
    def test_unknown_and_duplicate_flags_refused_not_echoed(self):
        for argv in (["--secret-shaped-token-xyz"],
                     ["--out", "a.json", "--out", "b.json"],
                     ["--require-pass", "--require-pass"],
                     ["--req"],
                     ["--help", "--out", "x"],
                     [123], [b"--out"], "--require-pass"):
            rc, out, err = _run(argv)
            self.assertEqual(rc, 2, argv)
            self.assertNotIn("secret-shaped", err)
            self.assertNotIn("status=", out)

    def test_deeply_nested_artifact_named_cannot_audit(self):
        with tempfile.TemporaryDirectory() as td:
            docs = pathlib.Path(td) / "docs"
            docs.mkdir()
            (docs / "forecast-fresh-remeasure.json").write_text(DEEP)
            (docs / "forecast-gate-verdict.json").write_text("{}")
            rc, out, err = _run([], root=pathlib.Path(td))
            self.assertEqual(rc, 2)
            self.assertIn("cannot audit", err)
            self.assertNotIn("status=", out)

    def test_out_write_failure_named_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            docs = root / "docs"
            docs.mkdir()
            (docs / "forecast-fresh-remeasure.json").write_text("{}")
            (docs / "forecast-gate-verdict.json").write_text("{}")
            outdir = root / "adir"
            outdir.mkdir()
            rc, out, err = _run(["--out", str(outdir)], root=root)
            self.assertEqual(rc, 2)
            self.assertIn("cannot audit", err)


if __name__ == "__main__":
    unittest.main()
