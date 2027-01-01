"""Hostile argv/evidence never crashes gate/pipeline/train."""
import contextlib
import importlib.util
import io
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _boom(*a, **k):
    raise RecursionError("deep")


def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


_pd = _mod("pandas")
_pd.Timestamp = type("TS", (), {
    "__init__": lambda self, *a, **k: None,
    "now": staticmethod(lambda tz=None: "now")})
_pd.DataFrame = object
_mod("numpy")
_mod("joblib")
_mod("sklearn")
_mod("sklearn.metrics", roc_auc_score=_boom)
for _n in ("goldenswing", "goldenswing.forecast",
           "goldenswing.backtest", "goldenswing.reader"):
    _mod(_n)
_mod("goldenswing.forecast.mtf", _fit_on_rows=_boom,
     build_mtf_frame=_boom, calibrated_probs=_boom)
_mod("goldenswing.forecast.governance", evaluate_gates=_boom)
_mod("goldenswing.forecast.labels",
     build_labels_for_horizon=_boom, HORIZONS=(72,),
     spec_for=_boom)
_mod("goldenswing.forecast.fresh_pipeline",
     evaluate_frames=_boom, fresh_gate_live=False)
_mod("goldenswing.backtest.data", load_gold_h1=_boom,
     load_peers=_boom)
_mod("goldenswing.features", FeatureEngine=object)
_mod("goldenswing.forecast._guard", _numeric_array=_boom,
     atomic_write=_boom,
     check_output_path=lambda *a, **k: None)
_mod("goldenswing.forecast.features", build_feature_frame=_boom)
_mod("goldenswing.forecast.walkforward", make_models=_boom)
_mod("goldenswing.reader.reader", MarketReader=object)


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


GATE = _load("fresh_gate_hostile",
             "scripts/forecast_fresh_gate.py")
PIPE = _load("fresh_pipeline_hostile",
             "scripts/forecast_fresh_pipeline.py")
TRAIN = _load("train_hostile", "scripts/train_forecast.py")
GATE.load_frames = _boom
PIPE.load_frames_with_sources = _boom
MODULES = [GATE, PIPE, TRAIN]


def _run(m, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        rc = m.main(argv)
    return rc, out.getvalue(), err.getvalue()


class HostileGatePipelineTrain(unittest.TestCase):
    def test_help_junk_refused_not_echoed(self):
        for m in MODULES:
            for argv in (["--help", "junk"],
                         ["--help", "--out", "x"],
                         ["-h", "--secret-shaped-token-xyz"]):
                rc, out, err = _run(m, argv)
                self.assertEqual(rc, 2, (m, argv))
                self.assertNotIn("secret-shaped", err)
                self.assertNotIn("usage:", out)

    def test_recursion_named_cannot(self):
        rc, _o, err = _run(GATE, [])
        self.assertEqual(rc, 2)
        self.assertIn("cannot", err)
        rc, _o, err = _run(PIPE, ["--export", str(ROOT)])
        self.assertEqual(rc, 2)
        self.assertIn("cannot", err)
        rc, _o, err = _run(TRAIN, [])
        self.assertEqual(rc, 2)
        self.assertIn("cannot", err)

    def test_help_alone_still_works(self):
        for m in MODULES:
            with self.assertRaises(SystemExit) as ctx:
                _run(m, ["--help"])
            self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
