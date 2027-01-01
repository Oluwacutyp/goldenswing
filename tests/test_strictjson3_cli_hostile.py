"""1e999 mints inf without spelling Infinity.

The hostile31/32 _strict_loads family refused duplicate
keys and NaN/Infinity constants, but parse_float was the
default: {"limit":1e999} parsed to inf (a risk limit that
can never breach, a remeasure score that is not a
measurement) and -1e999 to -inf.  Huge ints passed too:
a 400-digit integer crashes float() downstream and a
5000-digit one raised the interpreter digit-limit
ValueError echoing its length.  Sibling law already in
compact_journal / score_hot_scalp_replay: bounded float
(finite only) and bounded int, generic named refusal.
"""
import ast
import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
STUB_ROOTS = ("goldenswing", "numpy", "pandas")
SCRIPTS = ("book_risk", "correlation_stress",
           "placement_risk", "terminal_evidence",
           "forecast_causal_audit", "terminal_snapshot",
           "forecast_export_verify", "replay_hot_scalp",
           "replay_checkpoint", "publish_journal")


def load(name):
    saved = {k: v for k, v in sys.modules.items()
             if k.split(".")[0] in STUB_ROOTS}
    tree = ast.parse(
        (ROOT / "scripts" / (name + ".py")).read_text())
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.ImportFrom) and node.module:
            mods = [(node.module,
                     [a.name for a in node.names])]
        elif isinstance(node, ast.Import):
            mods = [(a.name, []) for a in node.names]
        for mod, names in mods:
            if mod.split(".")[0] not in STUB_ROOTS:
                continue
            parts = mod.split(".")
            for i in range(1, len(parts) + 1):
                n = ".".join(parts[:i])
                if n not in sys.modules:
                    m = types.ModuleType(n)
                    m.__path__ = []
                    sys.modules[n] = m
            for a in names:
                if not hasattr(sys.modules[mod], a):
                    setattr(sys.modules[mod], a,
                            () if a.isupper() else
                            type(a, (), {}) if a[:1].isupper()
                            else lambda *x, **k: {})
    spec = importlib.util.spec_from_file_location(
        name + "_strict3", ROOT / "scripts" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    finally:
        for k in [k for k in sys.modules
                  if k.split(".")[0] in STUB_ROOTS]:
            if k in saved:
                sys.modules[k] = saved[k]
            else:
                del sys.modules[k]
    return mod


BAD = ('{"limit":1e999}', '{"limit":-1e999}',
       '{"x":{"limit":1e999}}',
       '{"limit":1' + "0" * 400 + "}",
       '{"limit":' + "9" * 5000 + "}",
       '{"limit":-' + "9" * 40 + "}")
GOOD = ('{"environment":"demo","limit":1.5,'
        '"big":1e308,"count":12345678901234567890,'
        '"neg":-42}')


class StrictJsonOverflow(unittest.TestCase):
    def test_overflow_float_and_huge_int_refused(self):
        for name in SCRIPTS:
            mod = load(name)
            for text in BAD:
                with self.assertRaises(
                        ValueError, msg=(name, text[:30])) as cm:
                    mod._strict_loads(text)
                self.assertNotIn("9999", str(cm.exception),
                                 (name, text[:30]))
            good = mod._strict_loads(GOOD)
            self.assertEqual(good["limit"], 1.5, name)
            self.assertEqual(good["big"], 1e308, name)
            self.assertEqual(good["count"],
                             12345678901234567890, name)

    def test_dup_and_constant_still_refused(self):
        for name in SCRIPTS:
            mod = load(name)
            for text in ('{"a":1,"a":2}', '{"a":NaN}',
                         '{"a":Infinity}'):
                with self.assertRaises(
                        ValueError, msg=(name, text)):
                    mod._strict_loads(text)


if __name__ == "__main__":
    unittest.main()
