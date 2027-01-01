import contextlib, io, sys, types, unittest
from pathlib import Path
for _n in ["goldenswing", "goldenswing.execution",
           "goldenswing.execution.terminal_health",
           "goldenswing.execution.terminal_evidence",
           "goldenswing.execution.terminal_snapshot_archive"]:
    sys.modules.setdefault(_n, types.ModuleType(_n))
_th = sys.modules["goldenswing.execution.terminal_health"]
_th.SCHEMA = getattr(_th, "SCHEMA", "s")
_th.VERIFY_SCHEMA = getattr(_th, "VERIFY_SCHEMA", "v")
_th.score_terminal_health = lambda **k: {"ok": True}
_th.verify_terminal_health = lambda **k: {"ok": True}
sys.modules["goldenswing.execution.terminal_evidence"].identity_key_map = lambda a, b: {}
sys.modules["goldenswing.execution.terminal_snapshot_archive"].MAX_ARCHIVE_BUNDLES = 10
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import terminal_health as m


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = m.main(argv)
    except SystemExit as exc:
        rc = exc.code
    return rc, out.getvalue(), err.getvalue()


class TerminalHealthHostile(unittest.TestCase):
    def test_help_junk_refused_help_sole_ok(self):
        for argv in (["--help", "junk"], ["score", "--help", "junk"],
                     ["score", "--out", "x", "--help"]):
            rc, _, _ = run(argv)
            self.assertEqual(rc, 2, argv)
        for argv in (["--help"], ["score", "--help"]):
            rc, out, _ = run(argv)
            self.assertEqual(rc, 0, argv)
            self.assertIn("usage", out)

    def test_unknown_never_echoed(self):
        rc, _, err = run(["score", "--unknownsecret"])
        self.assertEqual(rc, 2)
        self.assertNotIn("unknownsecret", err)

    def test_duplicate_refused_repeatable_kept(self):
        rc, _, err = run(["score", "--out", "a", "--out", "b"])
        self.assertEqual(rc, 2)
        self.assertIn("bad_input", err)
        rc, _, err = run(["score", "--current-bundle", "a",
                          "--current-bundle", "b"])
        self.assertNotIn("bad_input", err)

    def test_nonstr_argv_named(self):
        for argv in ([b"score"], [42], ["score", None]):
            rc, _, err = run(argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("bad_input", err)


if __name__ == "__main__":
    unittest.main()
