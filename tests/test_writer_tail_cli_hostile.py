"""Unguarded --out writers must never truncate through links.

forecast_causal_audit, terminal_evidence and ci_full_suite_shard
were the last write_text tails with no symlink/hardlink/alias
guard: --out through a symlink or hardlink overwrote the victim,
--out aliasing an input artifact destroyed the evidence just
audited/read, and a symlinked parent redirected the write.
"""
import contextlib
import importlib.util
import io
import os
import pathlib
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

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
_ex = types.ModuleType("goldenswing.execution")
_te = types.ModuleType("goldenswing.execution.terminal_evidence")
_te.build_manifest = lambda snap, identity_key=None: {
    "ok": False, "proof_level": "blocked"}
_te.verify_manifest = lambda d: {"ok": True,
                                 "proof_level": "blocked"}
for _n, _m in (("goldenswing", _gs),
               ("goldenswing.forecast", _fc),
               ("goldenswing.forecast.causal", _causal),
               ("goldenswing.forecast.remeasure", _remeasure),
               ("goldenswing.execution", _ex),
               ("goldenswing.execution.terminal_evidence", _te)):
    sys.modules.setdefault(_n, _m)
sys.modules["goldenswing.forecast.causal"] = _causal
sys.modules["goldenswing.forecast.remeasure"] = _remeasure
sys.modules["goldenswing.execution.terminal_evidence"] = _te


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"writer_tail_{name}", ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ca = _load("forecast_causal_audit")
tev = _load("terminal_evidence")
shard = _load("ci_full_suite_shard")


def _run(fn):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        try:
            rc = fn()
        except SystemExit as exc:
            rc = exc.code
    return rc, out.getvalue(), err.getvalue()


class WriterTail(unittest.TestCase):
    def test_causal_out_never_truncates_through_links(self):
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            root = td / "root"
            (root / "docs").mkdir(parents=True)
            (root / "docs" / "forecast-fresh-remeasure.json") \
                .write_text("{}")
            gate = root / "docs" / "forecast-gate-verdict.json"
            gate.write_text('{"verdict":"ORIGINAL"}')
            victim = td / "victim.txt"
            for kind in ("symlink", "hardlink"):
                victim.write_text("VICTIM")
                out = td / f"{kind}.json"
                if kind == "symlink":
                    out.symlink_to(victim)
                else:
                    os.link(victim, out)
                rc, _, _ = _run(lambda: ca.main(
                    ["--out", str(out)], root=root))
                self.assertEqual(rc, 2, kind)
                self.assertEqual(victim.read_text(), "VICTIM", kind)
            rc, _, _ = _run(lambda: ca.main(
                ["--out", str(gate)], root=root))
            self.assertEqual(rc, 2)
            self.assertEqual(gate.read_text(),
                             '{"verdict":"ORIGINAL"}')
            real = td / "real"
            real.mkdir()
            plink = td / "plink"
            plink.symlink_to(real, target_is_directory=True)
            rc, _, _ = _run(lambda: ca.main(
                ["--out", str(plink / "x.json")], root=root))
            self.assertEqual(rc, 2)
            self.assertFalse((real / "x.json").exists())
            ok = td / "ok.json"
            rc, _, _ = _run(lambda: ca.main(
                ["--out", str(ok)], root=root))
            self.assertEqual(rc, 0)
            self.assertIn('"status": "fail"', ok.read_text())

    def test_terminal_evidence_out_never_truncates(self):
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            victim = td / "victim.txt"
            for kind in ("symlink", "hardlink"):
                victim.write_text("VICTIM")
                out = td / f"{kind}.json"
                if kind == "symlink":
                    out.symlink_to(victim)
                else:
                    os.link(victim, out)
                rc, stdout, _ = _run(lambda: tev.main(
                    ["--out", str(out)]))
                self.assertEqual(rc, 3, kind)
                self.assertIn("output_unwritable", stdout, kind)
                self.assertEqual(victim.read_text(), "VICTIM", kind)
            snap = td / "snap.json"
            snap.write_text('{"a":1}')
            rc, _, _ = _run(lambda: tev.main(
                ["--snapshot", str(snap), "--out", str(snap)]))
            self.assertEqual(rc, 3)
            self.assertEqual(snap.read_text(), '{"a":1}')
            fifo = td / "fifo.json"
            os.mkfifo(fifo)
            rc, _, _ = _run(lambda: tev.main(
                ["--out", str(fifo)]))
            self.assertEqual(rc, 3)
            ok = td / "ok.json"
            rc, _, _ = _run(lambda: tev.main(["--out", str(ok)]))
            self.assertEqual(rc, 0)
            self.assertIn("blocked", ok.read_text())

    def test_shard_manifest_and_junit_never_truncate(self):
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            root = td / "root"
            (root / "tests").mkdir(parents=True)
            (root / "tests" / "test_a.py").write_text(
                "def test_a(): pass\n")
            victim = td / "victim.txt"
            base = ["--root", str(root), "--shards", "1",
                    "--shard", "0"]
            for kind in ("symlink", "hardlink"):
                victim.write_text("VICTIM")
                out = td / f"{kind}.json"
                if kind == "symlink":
                    out.symlink_to(victim)
                else:
                    os.link(victim, out)
                rc, _, err = _run(lambda: shard.main(
                    base + ["--manifest", str(out)]))
                self.assertEqual(rc, 2, kind)
                self.assertIn("manifest_unwritable", err, kind)
                self.assertEqual(victim.read_text(), "VICTIM", kind)
            victim.write_text("VICTIM")
            jlink = td / "junit.xml"
            jlink.symlink_to(victim)
            rc, _, err = _run(lambda: shard.main(
                base + ["--run", "--junit", str(jlink)]))
            self.assertEqual(rc, 2)
            self.assertIn("junit_unwritable", err)
            self.assertEqual(victim.read_text(), "VICTIM")
            ok = td / "ok.json"
            rc, _, _ = _run(lambda: shard.main(
                base + ["--manifest", str(ok)]))
            self.assertEqual(rc, 0)
            self.assertIn("assignment_sha256", ok.read_text())


if __name__ == "__main__":
    unittest.main()
