import importlib.util, io, contextlib, sys, types, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def load():
    for n in ("goldenswing", "goldenswing.execution",
              "goldenswing.execution.terminal_evidence"):
        if n not in sys.modules:
            sys.modules[n] = types.ModuleType(n)
    te = sys.modules["goldenswing.execution.terminal_evidence"]
    if not hasattr(te, "build_manifest"):
        te.build_manifest = lambda snap, identity_key=None: {
            "ok": False, "proof_level": "blocked"}
        te.verify_manifest = lambda d: {"ok": True, "proof_level": "blocked"}
    spec = importlib.util.spec_from_file_location(
        "terminal_evidence_cli", ROOT / "scripts" / "terminal_evidence.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

class Hostile(unittest.TestCase):
    def run_cli(self, argv):
        mod = load(); out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = mod.main(argv)
        except SystemExit as e:
            rc = e.code
        return rc, out.getvalue(), err.getvalue()
    def test_help_junk_and_unknown_never_echo(self):
        for argv in (["--help", "junksecret"], ["--bogussecret"], ["--snap", "x"]):
            rc, out, err = self.run_cli(argv)
            self.assertEqual(rc, 2, argv)
            self.assertNotIn("secret", out + err)
    def test_duplicate_and_nonstr_refused(self):
        for argv in (["--out", "a.json", "--out", "b.json"],
                     ["--require-live-terminal", "--require-live-terminal"],
                     [b"--help"], [123]):
            rc, out, err = self.run_cli(argv)
            self.assertEqual(rc, 2, argv)
    def test_help_sole_and_bare_still_work(self):
        rc, out, err = self.run_cli(["--help"]); self.assertEqual(rc, 0)
        rc, out, err = self.run_cli([]); self.assertEqual(rc, 0)
        self.assertIn("blocked", out)
if __name__ == "__main__":
    unittest.main()
