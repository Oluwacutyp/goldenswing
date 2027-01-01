import importlib.util, io, contextlib, os, sys, tempfile, types, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def _stub(name, **attrs):
    mod = sys.modules.get(name)
    if mod is None:
        mod = types.ModuleType(name)
        sys.modules[name] = mod
    for key, value in attrs.items():
        if not hasattr(mod, key):
            setattr(mod, key, value)
    return mod

def load(name):
    saved = {k: sys.modules.get(k) for k in list(sys.modules)
             if k == "goldenswing" or k.startswith("goldenswing.")}
    _stub("goldenswing")
    _stub("goldenswing.execution")
    for organ in ("book_risk", "placement_risk", "correlation_stress"):
        _stub(
            f"goldenswing.execution.{organ}",
            build_manifest=lambda data, now=None, policy=None: {
                "ok": False, "verdict": "blocked"},
            verify_manifest=lambda data, now=None, policy=None: {
                "ok": True, "verdict": "blocked"})
    _stub("goldenswing.execution.book_evaluation", CONNECTED_GROUPS={})
    spec_cls = type("Spec", (), {"name": "r1"})
    _stub("goldenswing.execution.playbook_registry",
          CONNECTED_ORDER_ROUTES={}, PLAYBOOK_REGISTRY=[spec_cls()],
          order_route_for=lambda name: None)
    _stub("goldenswing.execution.route_census",
          build_route_census=lambda *args: {"ok": True})
    spec = importlib.util.spec_from_file_location(
        name + "_cli", ROOT / "scripts" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    finally:
        for key in [k for k in list(sys.modules)
                    if k == "goldenswing" or k.startswith("goldenswing.")]:
            if key in saved:
                sys.modules[key] = saved[key]
            else:
                del sys.modules[key]
    return mod

CLIS = {
    "book_risk": (["--ver"], ["--now", "a", "--now", "b"]),
    "placement_risk": (["--ver"], ["--now", "a", "--now", "b"]),
    "correlation_stress": (["--ver"], ["--now", "a", "--now", "b"]),
    "route_census": (["--require-14"],
                     ["--require-141", "--require-141"]),
}

class Hostile(unittest.TestCase):
    def run_cli(self, name, argv):
        mod = load(name)
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                rc = mod.main(argv)
        except SystemExit as exc:
            rc = exc.code
        return rc, out.getvalue(), err.getvalue()

    def test_help_junk_unknown_abbrev_never_echo(self):
        for name, (abbr, _dup) in CLIS.items():
            for argv in (["--help", "junksecret"], ["--bogussecret"], abbr):
                rc, out, err = self.run_cli(name, argv)
                self.assertEqual(rc, 2, (name, argv))
                self.assertNotIn("secret", out + err)

    def test_duplicate_and_nonstr_refused(self):
        for name, (_abbr, dup) in CLIS.items():
            for argv in (dup, [b"--help"], [123]):
                rc, _out, _err = self.run_cli(name, argv)
                self.assertEqual(rc, 2, (name, argv))

    def test_help_sole_and_bare_still_work(self):
        for name in CLIS:
            rc, _out, _err = self.run_cli(name, ["--help"])
            self.assertEqual(rc, 0, name)
            rc, out, _err = self.run_cli(name, [])
            self.assertEqual(rc, 0, name)
            self.assertTrue(out.strip(), name)

    def test_placement_deeply_nested_named_not_crash(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        try:
            os.write(fd, ("[" * 20000 + "]" * 20000).encode())
            os.close(fd)
            rc, out, _err = self.run_cli("placement_risk", [path])
            self.assertEqual(rc, 0)
            self.assertIn("blocked", out)
        finally:
            os.unlink(path)

if __name__ == "__main__":
    unittest.main()
