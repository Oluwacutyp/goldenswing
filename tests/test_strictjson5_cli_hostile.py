"""Lone surrogates ride the strict loaders downstream.

Hostile33/34 closed duplicate keys, NaN/Infinity
constants, 1e999 overflow floats and huge ints, but
a "\\ud800" escape still parsed in every remaining
strict loader: fit-bundle/forecast readiness and the
terminal health chain counted a surrogate-carrying
record as present evidence, gate/context-map/bundle
sidecars read it as a measurement, and journal lines
carried it into validation.  The value then crashes
every UTF-8 consumer (encode/print/write) or is
re-emitted as invalid JSON text no strict parser
reads the same.  compact_journal,
forecast_fresh_pipeline and risk_reset already refuse
lone surrogates; sibling law: every other strict
loader refuses them in keys, values and nested lists,
generic named refusal, no token echo.  A valid
surrogate pair (emoji) and a literal backslash-u
spelling stay accepted.  autostart/run_mt5 identity
row-drop loaders and replay_checkpoint are untouched.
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
EXCLUDED = {"autostart_watchdog", "run_mt5",
            "replay_checkpoint", "compact_journal",
            "forecast_fresh_pipeline", "risk_reset"}
PATCHED = tuple(sorted(
    p.stem for p in (ROOT / "scripts").glob("*.py")
    if p.stem not in EXCLUDED
    and "object_pairs_hook" in p.read_text()))
TEXT_LOADERS = tuple(
    (n, "_strict_loads") for n in (
        "book_risk", "correlation_stress",
        "placement_risk", "terminal_evidence",
        "terminal_snapshot", "forecast_causal_audit",
        "forecast_export_verify", "replay_hot_scalp",
        "publish_journal", "score_hot_scalp_replay"))
CHAIN = tuple(sorted(
    p.stem for p in (ROOT / "scripts").glob(
        "terminal_health*.py")))
PATH_LOADERS = (
    [("fit_bundle_readiness", "_strict_json"),
     ("forecast_readiness", "_strict_json_file")]
    + [(n, "_read_json") for n in (
        "terminal_continuity", "terminal_retention_audit",
        "terminal_snapshot_retention",
        "terminal_index_anchor", "terminal_rebind_proof",
        "terminal_snapshot_archive",
        "terminal_snapshot_runbook") + CHAIN])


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
        name + "_strict5", ROOT / "scripts" / (name + ".py"))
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


BAD = ('{"x":"\\ud800"}', '{"\\udc00":1}',
       '{"x":["ok","\\udfff"]}',
       '["\\ud800"]', '"\\ud800"',
       '{"x":"\\ud800\\u0041"}',
       '{"x":"\\udc00\\ud800"}',
       '{"x":{"y":"\\ud83d"}}')
GOOD = ('{"environment":"demo","emoji":"\\ud83d\\ude00",'
        '"literal":"\\\\ud800","limit":1.5}')


class StrictJsonSurrogateTail(unittest.TestCase):
    def test_text_and_path_loaders_refuse_surrogates(self):
        for name, fn in TEXT_LOADERS:
            mod = load(name)
            for text in BAD:
                with self.assertRaises(
                        Exception,
                        msg=(name, text)) as cm:
                    getattr(mod, fn)(text)
                self.assertIn("surrogate",
                              str(cm.exception).lower(),
                              (name, text))
            good = getattr(mod, fn)(GOOD)
            self.assertEqual(good["emoji"], "\U0001f600",
                             name)
            self.assertEqual(good["literal"], "\\ud800",
                             name)
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "doc.json"
            for name, fn in PATH_LOADERS:
                mod = load(name)
                for text in BAD:
                    p.write_text(text)
                    with self.assertRaises(
                            Exception,
                            msg=(name, text)) as cm:
                        getattr(mod, fn)(p)
                    # terminal doors wrap refusals in a
                    # generic malformed_json naming, no echo
                    self.assertNotIn(
                        "ud800", str(cm.exception).lower(),
                        (name, text))
                p.write_text(GOOD)
                good = getattr(mod, fn)(p)
                self.assertEqual(good["emoji"],
                                 "\U0001f600", name)

    def test_inline_doors_refuse_surrogates(self):
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            engine = load("backtest_full_engine")
            j = td / "journal.jsonl"
            j.write_text(
                '{"type":"open","x":"\\ud800"}\n')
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
                '"x":"\\ud800"}')
            refusal = vert._stamp_bundle(bundle)
            self.assertIsNotNone(refusal)
            self.assertIn("unstamppable", refusal)

    def test_every_patched_loader_guarded(self):
        self.assertGreaterEqual(len(PATCHED), 50)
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
            self.assertGreater(found, 0, name)
            src = (ROOT / "scripts" / (name + ".py")) \
                .read_text()
            self.assertGreaterEqual(
                src.count("_no_lone_surrogates("),
                found + 1, name)


if __name__ == "__main__":
    unittest.main()
