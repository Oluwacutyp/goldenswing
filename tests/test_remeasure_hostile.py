"""Hostile argv/evidence for remeasure scripts (hostile5).

remeasure_fresh_level / remeasure_m1bos echoed unknown
variant/name and junk --trigger tokens verbatim to stderr,
crashed on non-str argv, and crashed with no verdict when
the export dir was missing/corrupt.  Mirrors fresh
ingest/remeasure/gate: generic usage/cannot, return 2,
nothing echoed.  Promotes nothing; live stays false.
"""
import contextlib
import importlib.util
import io
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET = "SECRETTOKEN123"


def _stub_heavy():
    if "pandas" not in sys.modules:
        pd = types.ModuleType("pandas")
        pd.DatetimeIndex = object
        sys.modules["pandas"] = pd
    for name in ("goldenswing", "goldenswing.playbooks",
                 "goldenswing.playbooks.base",
                 "goldenswing.playbooks.paul_setups",
                 "goldenswing.execution",
                 "goldenswing.execution.playbook_registry"):
        sys.modules.setdefault(name, types.ModuleType(name))
    base = sys.modules["goldenswing.playbooks.base"]
    if not hasattr(base, "EngineContext"):
        base.EngineContext = object
    paul = sys.modules["goldenswing.playbooks.paul_setups"]
    if not hasattr(paul, "FreshLevelH4Playbook"):
        paul.FreshLevelH4Playbook = type("PB", (), {})
    reg = sys.modules[
        "goldenswing.execution.playbook_registry"]
    if not hasattr(reg, "PLAYBOOK_REGISTRY"):
        reg.PLAYBOOK_REGISTRY = []


def _load(name, rel):
    _stub_heavy()
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _run(fn):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        rc = fn()
    return rc, out.getvalue(), err.getvalue()


class HostileRemeasure(unittest.TestCase):
    def test_fresh_level_hostile_argv_no_echo_no_crash(self):
        mod = _load("remeasure_fresh_level_h5",
                    "scripts/remeasure_fresh_level.py")
        for argv in (["/x", SECRET], [b"/x"], ["/x", 123],
                     ["/x", ["a"]], ["/x", "current", "current"]):
            rc, _out, err = _run(lambda a=argv: mod.main(a))
            assert rc == 2, argv
            assert SECRET not in err
        rc, _o, _e = _run(lambda: mod.main(["--help"]))
        assert rc == 0
        # Missing export: named cannot, never a traceback verdict.
        rc, _out, err = _run(
            lambda: mod.main(["/nonexistent-xyz", "current"]))
        assert rc == 2 and "cannot" in err
        assert "/nonexistent-xyz" not in err


    def test_m1bos_hostile_argv_no_echo_no_crash(self):
        mod = _load("remeasure_m1bos_h5",
                    "scripts/remeasure_m1bos.py")
        for argv in (["prog", "/x", SECRET],
                     ["prog", "/x", "--trigger=" + SECRET + "!"],
                     ["prog", b"/x"], ["prog", "/x", 123],
                     ["prog", "/x", ["a"]]):
            rc, _out, err = _run(lambda a=argv: mod.main(a))
            assert rc == 2, argv
            assert SECRET not in err
        rc, _o, _e = _run(lambda: mod.main(["prog", "--help"]))
        assert rc == 0
        rc, _out, err = _run(
            lambda: mod.main(["prog", "/nonexistent-xyz"]))
        assert rc == 2 and "cannot" in err
        assert "/nonexistent-xyz" not in err


if __name__ == "__main__":
    unittest.main()
