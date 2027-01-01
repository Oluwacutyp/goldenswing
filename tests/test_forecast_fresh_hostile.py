"""Hostile argv/evidence never crashes fresh ingest/remeasure."""
import contextlib
import importlib.util
import io
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Stub pandas + goldenswing: argv/evidence handling under
# test, not the measurement itself.
_pd = types.ModuleType("pandas")
_pd.Timestamp = type("TS", (), {
    "now": staticmethod(lambda tz=None: "now")})
sys.modules.setdefault("pandas", _pd)
for _name in ("goldenswing", "goldenswing.forecast"):
    sys.modules.setdefault(_name, types.ModuleType(_name))


def _boom(*a, **k):
    raise RecursionError("deep")


def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


_mod("goldenswing.forecast.remeasure", REPO_SOURCES={},
     load_repo_frames=_boom, remeasure=_boom)
_mod("goldenswing.forecast.ingest", audit_frames=_boom,
     load_export_identity=_boom)
_mod("goldenswing.forecast.mtf", MTF_TFS=("M5",))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


MODULES = [
    _load("fresh_remeasure_hostile",
          "scripts/forecast_fresh_remeasure.py"),
    _load("fresh_ingest_hostile",
          "scripts/forecast_fresh_ingest.py"),
]


def _run(m, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        rc = m.main(argv)
    return rc, out.getvalue(), err.getvalue()


class HostileFresh(unittest.TestCase):
    def test_hostile_argv_refused_not_echoed(self):
        for m in MODULES:
            for argv in (["--secret-shaped-token-xyz"],
                         ["--out", "a.json",
                          "--out", "b.json"],
                         ["--help", "--out", "x"],
                         [123], [b"--out"], "--out"):
                rc, out, err = _run(m, argv)
                self.assertEqual(rc, 2, (m, argv))
                self.assertNotIn("secret-shaped", err)
                self.assertNotIn("status=", out)
                self.assertNotIn("ready=", out)

    def test_recursion_named_cannot(self):
        for m in MODULES:
            rc, out, err = _run(m, [])
            self.assertEqual(rc, 2)
            self.assertIn("cannot", err)

    def test_help_alone_still_works(self):
        for m in MODULES:
            with self.assertRaises(SystemExit) as ctx:
                _run(m, ["--help"])
            self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
