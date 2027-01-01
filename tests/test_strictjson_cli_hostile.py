"""Duplicate-key / NaN JSON must never read last-wins.

book_risk, correlation_stress, placement_risk and
terminal_evidence loaders accepted duplicate keys (a
snapshot stating environment demo then live was live)
and, except correlation, NaN/Infinity limits.
forecast_causal_audit read a gate verdict stating
status fail then pass as pass (rc0 under --require-pass)
with a NaN remeasure artifact.  forecast_export_verify
classified a duplicate-key file as a prior report and
terminal_snapshot as a manifest/snapshot artifact --
both classifications authorise overwriting the file.
Strict sibling law (fit_bundle): duplicate keys at any
level, including unicode-escaped respellings, and
non-finite constants are malformed, named generically.
"""
import contextlib
import importlib.util
import io
import pathlib
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _mod(name, **attrs):
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    sys.modules[name] = mod
    return mod


_seen = {}


def _causal(frames, sources, rem, gate):
    _seen["rem"] = rem
    _seen["gate"] = gate
    return {"status": gate.get("status", "fail"),
            "causal_matrix": {"status": "x",
                              "cells_total": 0,
                              "cells_failed": 0},
            "promotion_authorized": False,
            "live_allowed": False}


def _install_stubs():
    # Reinstalled per load: neighbour hostile tests
    # replace/remove goldenswing stubs in sys.modules.
    _mod("goldenswing")
    _mod("goldenswing.execution")
    _mod("goldenswing.forecast")
    for _n in ("book_risk", "correlation_stress",
               "placement_risk"):
        _mod(f"goldenswing.execution.{_n}",
             build_manifest=lambda *a, **k: {},
             verify_manifest=lambda *a, **k: {})
    _mod("goldenswing.execution.terminal_evidence",
         SCHEMA="manifest-schema",
         build_manifest=lambda *a, **k: {},
         verify_manifest=lambda *a, **k: {})
    _mod("goldenswing.execution.terminal_snapshot",
         MAX_OFFSET_SECONDS=1,
         produce_manifest=lambda *a, **k: {},
         verify_pair=lambda *a, **k: {})
    _mod("goldenswing.forecast.causal",
         causal_audit=_causal)
    _mod("goldenswing.forecast.remeasure",
         load_repo_frames=lambda root: ({}, []))
    _mod("goldenswing.forecast.export_verify",
         VERIFY_SCHEMA="verify-schema",
         load_manifest=lambda *a, **k: {},
         verify_export_bundle=lambda *a, **k: {})
    _mod("goldenswing.forecast.ingest",
         load_export_identity=lambda *a, **k: None)


def _load(name):
    # Install stubs only for the exec, then restore the
    # prior modules so neighbour tests keep their stubs.
    _saved = {k: v for k, v in sys.modules.items()
              if k == "goldenswing"
              or k.startswith("goldenswing.")}
    _install_stubs()
    try:
        spec = importlib.util.spec_from_file_location(
            f"strictjson_{name}",
            ROOT / "scripts" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        for key in [k for k in sys.modules
                    if k == "goldenswing"
                    or k.startswith("goldenswing.")]:
            del sys.modules[key]
        sys.modules.update(_saved)


DUP = ('{"environment":"demo","environment":"live",'
       '"x":{"a":1,"a":2}}')
DUP_ESCAPED = '{"environment":"demo",' \
              '"\\u0065nvironment":"live"}'
NAN = '{"limit":NaN,"inf":Infinity,"ninf":-Infinity}'
GOOD = '{"environment":"demo","limit":1.5}'


class StrictJson(unittest.TestCase):
    def test_risk_loaders_refuse_dup_and_nan(self):
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            paths = {}
            for label, text in (("dup", DUP),
                                ("esc", DUP_ESCAPED),
                                ("nan", NAN),
                                ("good", GOOD)):
                paths[label] = td / f"{label}.json"
                paths[label].write_text(text)
            for name in ("book_risk", "correlation_stress"):
                mod = _load(name)
                for label in ("dup", "esc", "nan"):
                    with self.assertRaises(
                            ValueError, msg=(name, label)):
                        mod._load(str(paths[label]))
                self.assertEqual(
                    mod._load(str(paths["good"])),
                    {"environment": "demo", "limit": 1.5},
                    name)
            for name in ("placement_risk",
                         "terminal_evidence"):
                mod = _load(name)
                for label in ("dup", "esc", "nan"):
                    data, error = mod._load(
                        str(paths[label]))
                    self.assertIsNone(data, (name, label))
                    self.assertEqual(
                        error,
                        "input_unreadable_or_malformed_json",
                        (name, label))
                data, error = mod._load(str(paths["good"]))
                self.assertIsNone(error, name)
                self.assertEqual(data["environment"],
                                 "demo", name)

    def test_causal_gate_cannot_flip_fail_to_pass(self):
        ca = _load("forecast_causal_audit")
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "root"
            (root / "docs").mkdir(parents=True)
            rem = root / "docs" / \
                "forecast-fresh-remeasure.json"
            gate = root / "docs" / \
                "forecast-gate-verdict.json"
            for rem_text, gate_text in (
                    ('{"score":1}',
                     '{"status":"fail","status":"pass"}'),
                    ('{"score":NaN}', '{"status":"pass"}'),
                    ('{"score":1,"score":2}',
                     '{"status":"pass"}')):
                rem.write_text(rem_text)
                gate.write_text(gate_text)
                _seen.clear()
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(err):
                    rc = ca.main(["--require-pass"],
                                 root=root)
                self.assertEqual(rc, 2, gate_text)
                self.assertEqual(_seen, {}, gate_text)
            rem.write_text('{"score":1}')
            gate.write_text('{"status":"pass"}')
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                rc = ca.main(["--require-pass"], root=root)
            self.assertEqual(rc, 0)

    def test_artifact_kind_cannot_flip_by_dup_key(self):
        ev = _load("forecast_export_verify")
        ts = _load("terminal_snapshot")
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            prior = td / "prior.json"
            prior.write_text(
                '{"artifact":"other",'
                '"artifact":"verify-schema",'
                '"fit_for_remeasure":true,'
                '"verification_hash":"' + "a" * 64 + '"}')
            self.assertFalse(ev._is_prior_report(prior))
            prior.write_text(
                '{"artifact":"verify-schema",'
                '"fit_for_remeasure":true,'
                '"verification_hash":"' + "a" * 64 + '"}')
            self.assertTrue(ev._is_prior_report(prior))
            snap = td / "snap.json"
            snap.write_text(
                '{"schema":"other",'
                '"schema":"manifest-schema"}')
            self.assertIsNone(ts._existing_kind(snap))
            snap.write_text(
                '{"source":"evil",'
                '"source":"live_terminal",'
                '"positions":[],"orders":[]}')
            self.assertIsNone(ts._existing_kind(snap))
            snap.write_text('{"schema":"manifest-schema"}')
            self.assertEqual(ts._existing_kind(snap),
                             "manifest")


if __name__ == "__main__":
    unittest.main()
