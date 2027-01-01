"""1e999 mints inf in the remaining strict loaders.

Hostile33 closed the _strict_loads family.  The other
object_pairs_hook loaders still refused duplicate keys
and NaN/Infinity constants while default parse_float
minted inf from 1e999 (and -inf from -1e999), and
default parse_int passed 400-digit ints that crash
float() downstream / 5000-digit ints that raise the
digit-limit error: fit-bundle and forecast readiness
counted an inf-carrying manifest/causal record as
present, terminal _read_json handed inf evidence to
every health/continuity/retention verdict, gate and
context-map basis sidecars and stamped bundles read
inf as a measurement, and a backtest journal line
carried inf into journal validation.  Sibling law:
bounded float (finite only) + bounded int (30 digits),
generic named refusal, no token echo.  autostart's
inf-sentinel row drop and run_mt5's plain fallback
are deliberate and untouched.
"""
import ast
import importlib.util
import pathlib
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
STUB_ROOTS = ("goldenswing", "numpy", "pandas", "sklearn")
CORE = ("backtest_full_engine", "chart_artifact",
        "fit_bundle_readiness", "forecast_fresh_pipeline",
        "forecast_readiness", "gate_evaluation",
        "measure_context_maps", "vertical_slice",
        "terminal_continuity", "terminal_retention_audit",
        "terminal_snapshot_retention",
        "terminal_index_anchor", "terminal_rebind_proof",
        "terminal_snapshot_archive")
CHAIN = tuple(sorted(
    p.stem for p in (ROOT / "scripts").glob(
        "terminal_health*.py")))
PATCHED = CORE + CHAIN
PATH_LOADERS = (
    [("fit_bundle_readiness", "_strict_json"),
     ("forecast_readiness", "_strict_json_file")]
    + [(n, "_read_json") for n in (
        "terminal_continuity", "terminal_retention_audit",
        "terminal_snapshot_retention",
        "terminal_index_anchor", "terminal_rebind_proof",
        "terminal_snapshot_archive") + CHAIN])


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
        name + "_strict4", ROOT / "scripts" / (name + ".py"))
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
       '{"limit":-' + "9" * 40 + "}",
       '{"a":NaN}', '{"a":Infinity}',
       '{"a":1,"a":2}')
GOOD = ('{"environment":"demo","limit":1.5,'
        '"big":1e308,"count":12345678901234567890,'
        '"neg":-42}')


class StrictJsonOverflowTail(unittest.TestCase):
    def test_path_loaders_refuse_overflow(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "doc.json"
            for name, fn in PATH_LOADERS:
                mod = load(name)
                for text in BAD:
                    p.write_text(text)
                    with self.assertRaises(
                            Exception,
                            msg=(name, text[:30])) as cm:
                        getattr(mod, fn)(p)
                    self.assertNotIn(
                        "9999", str(cm.exception),
                        (name, text[:30]))
                p.write_text(GOOD)
                good = getattr(mod, fn)(p)
                self.assertEqual(good["limit"], 1.5, name)
                self.assertEqual(good["big"], 1e308, name)
                self.assertEqual(
                    good["count"], 12345678901234567890,
                    name)

    def test_inline_doors_refuse_overflow(self):
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            fresh = load("forecast_fresh_pipeline")
            p = td / "prov.json"
            p.write_text('{"x":1e999}')
            self.assertEqual(
                fresh._check_provenance_file(p), 2)
            engine = load("backtest_full_engine")
            j = td / "journal.jsonl"
            j.write_text('{"type":"open","x":1e999}\n')
            with self.assertRaises(ValueError) as cm:
                engine.analyze(j, None, {}, {}, None, [])
            self.assertIn("unsound journal line",
                          str(cm.exception))
            vert = load("vertical_slice")
            bundle = td / "bundle"
            bundle.mkdir()
            (bundle / "bundle.json").write_text("{}")
            (bundle / "run_record.json").write_text(
                '{"simulated_outcome":{"r_net":1.0},'
                '"x":1e999}')
            refusal = vert._stamp_bundle(bundle)
            self.assertIsNotNone(refusal)
            self.assertIn("unstamppable", refusal)

    def test_every_patched_loader_bounded(self):
        for name in PATCHED:
            tree = ast.parse(
                (ROOT / "scripts" / (name + ".py"))
                .read_text())
            found = 0
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                kws = {k.arg for k in node.keywords}
                if "object_pairs_hook" not in kws:
                    continue
                found += 1
                self.assertTrue(
                    {"parse_float", "parse_int",
                     "parse_constant"} <= kws,
                    (name, node.lineno, sorted(kws)))
            self.assertGreater(found, 0, name)


if __name__ == "__main__":
    unittest.main()
