"""Optional-dependency guards for the forecast path (joblib / sklearn).

A box without joblib or scikit-learn must still boot the engine:
every forecast loader reports honestly unavailable instead of raising
at import or at load time.  The absence is simulated in a subprocess
(an import hook that raises ImportError for ``joblib`` / ``sklearn``),
so the proof does not depend on uninstalling anything.

Precedence: this is the guard for the 2026-12-11 unguarded-import
fix — ``MT5Forecaster._load_bundle`` / ``bundle_accrual`` /
``TrainedOutlook.artifact`` used to do a bare ``import joblib``
outside any ``try`` (and ``forecast/evaluate.py`` imported sklearn
at module top level), so a missing dependency raised ImportError
out of the forecast path instead of the honest (None, reason) the
``ForecasterScorer`` / ``MultiHorizonScorer.try_load`` loaders
already return.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pandas as pd

TREE = Path(__file__).resolve().parents[1]

_BLOCK_PREAMBLE = textwrap.dedent("""\
    import sys, importlib.abc
    BLOCKED = {blocked!r}
    class _Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in BLOCKED:
                raise ImportError(
                    "No module named %r (blocked for test)" % fullname)
            return None
    sys.meta_path.insert(0, _Blocker())
    for _m in [m for m in list(sys.modules)
               if m.split(".")[0] in BLOCKED]:
        del sys.modules[_m]
    """)


def _run_blocked(code: str, blocked: tuple[str, ...]) -> subprocess.CompletedProcess:
    """Run ``code`` in a fresh interpreter with ``blocked`` unimportable."""
    full = _BLOCK_PREAMBLE.format(blocked=set(blocked)) + code
    env = dict(os.environ)
    env["PYTHONPATH"] = str(TREE)
    return subprocess.run(
        [sys.executable, "-c", full],
        cwd=str(TREE), env=env, capture_output=True, text=True,
        timeout=180, check=False)


def _assert_blocked_ok(result: subprocess.CompletedProcess) -> None:
    assert result.returncode == 0, (
        f"blocked-import probe failed:\nSTDOUT:\n{result.stdout}"
        f"\nSTDERR:\n{result.stderr}")


# ── joblib missing ──────────────────────────────────────────────


def test_mt5_load_bundle_reports_joblib_missing(tmp_path):
    """_load_bundle returns (None, honest reason), never raises."""
    bundle = tmp_path / "forecast_models.joblib"
    bundle.write_bytes(b"not a real bundle")
    code = textwrap.dedent(f"""\
        from goldenswing.forecast.mt5 import MT5Forecaster
        fc = MT5Forecaster(bundle_path={str(bundle)!r})
        loaded, note = fc._load_bundle()
        assert loaded is None, note
        assert "joblib" in note, note
        text, note2 = fc.maybe_alert({{}})
        assert text is None and "joblib" in note2, note2
        status = fc.status_dict()
        assert status["ready"] is False, status
        assert "joblib" in status["reason"], status
        print("OK", note)
        """)
    _assert_blocked_ok(_run_blocked(code, ("joblib",)))


def test_mtf_bundle_accrual_reports_joblib_missing(tmp_path):
    """bundle_accrual returns cause 'unavailable', never raises."""
    bundle = tmp_path / "forecast_models.joblib"
    bundle.write_bytes(b"not a real bundle")
    code = textwrap.dedent(f"""\
        import pandas as pd
        from goldenswing.forecast.mtf import bundle_accrual
        h1 = pd.DataFrame(
            {{"close": [1.0, 2.0]}},
            index=pd.date_range("2026-01-01", periods=2, freq="h"))
        acc = bundle_accrual({str(bundle)!r}, h1)
        assert acc["cause"] == "unavailable", acc
        assert "joblib" in acc["reason"], acc
        assert acc["due"] is True, acc
        # Explicitly-passed bundle / None never touches joblib.
        acc2 = bundle_accrual({str(bundle)!r}, h1, bundle=None)
        assert acc2["cause"] == "no_bundle", acc2
        print("OK", acc["reason"])
        """)
    _assert_blocked_ok(_run_blocked(code, ("joblib",)))


def test_trained_artifact_reports_joblib_missing(tmp_path):
    """TrainedOutlook.artifact() returns (None, honest reason)."""
    artifact = tmp_path / "forecast_trained_v1.joblib"
    artifact.write_bytes(b"not a real artifact")
    code = textwrap.dedent(f"""\
        from goldenswing.forecast.trained import TrainedOutlook
        svc = TrainedOutlook({str(artifact)!r})
        loaded, note = svc.artifact()
        assert loaded is None, note
        assert "joblib" in note, note
        print("OK", note)
        """)
    _assert_blocked_ok(_run_blocked(code, ("joblib",)))


def test_train_paths_report_joblib_missing(tmp_path):
    """train_from_frames / train_trained fail honestly (ValueError),
    never with a bare ImportError escaping the train call."""
    code = textwrap.dedent("""\
        import pandas as pd
        from goldenswing.forecast.mtf import train_from_frames
        from goldenswing.forecast.trained import train_trained
        idx = pd.date_range("2026-01-01", periods=10, freq="h")
        frames = {"H1": pd.DataFrame(
            {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
            index=idx)}
        for fn in (train_from_frames, train_trained):
            try:
                fn(frames, "/tmp/nope.joblib")
            except ValueError as exc:
                assert "joblib" in str(exc), exc
            except ImportError as exc:
                raise AssertionError(
                    "bare ImportError escaped %s: %s" % (fn.__name__, exc))
        print("OK")
        """)
    _assert_blocked_ok(_run_blocked(code, ("joblib",)))


# ── sklearn missing ─────────────────────────────────────────────


def test_evaluate_imports_without_sklearn():
    """forecast.evaluate (and its importer horizons) import cleanly
    with sklearn absent; the sklearn-backed functions raise a clear
    ImportError only when called."""
    code = textwrap.dedent("""\
        import pandas as pd
        from goldenswing.forecast import evaluate
        from goldenswing.forecast import horizons  # imports evaluate
        idx = pd.date_range("2026-01-01", periods=4, freq="h")
        cols = ["gbm_up", "gbm_dn", "logreg_up", "logreg_dn",
                "extratrees_up", "extratrees_dn", "ens_up", "ens_dn"]
        probs = pd.DataFrame(0.5, index=idx, columns=cols)
        labels = pd.DataFrame(
            {"y_up": [0, 1, 0, 1], "y_dn": [1, 0, 1, 0]}, index=idx)
        det = pd.Series([0.1, -0.2, 0.3, -0.4], index=idx)
        try:
            evaluate.auc_table(probs, labels, det)
        except ImportError as exc:
            assert "sklearn" in str(exc), exc
        else:
            raise AssertionError("auc_table silently succeeded w/o sklearn")
        print("OK")
        """)
    _assert_blocked_ok(_run_blocked(code, ("sklearn",)))


# ── both missing: the engine boot path ──────────────────────────


def test_engine_boot_path_imports_without_joblib_or_sklearn():
    """The live engine's import graph stays clean with neither
    optional forecast dependency installed."""
    code = textwrap.dedent("""\
        import goldenswing.forecast.mt5
        import goldenswing.forecast.mtf
        import goldenswing.forecast.trained
        import goldenswing.forecast.api
        import goldenswing.forecast.walkforward
        import goldenswing.forecast.calibration
        import goldenswing.forecast.outlook
        import goldenswing.forecast.evaluate
        import goldenswing.execution.runner
        import goldenswing.execution.mt5_runner
        print("OK")
        """)
    _assert_blocked_ok(_run_blocked(code, ("joblib", "sklearn")))


# ── deps present: behaviour unchanged ───────────────────────────


def test_loaders_still_report_missing_bundle_without_joblib(tmp_path):
    """With deps present, a missing bundle still reports 'no bundle'
    (the guard must not change the no-bundle note)."""
    from goldenswing.forecast.mt5 import MT5Forecaster
    from goldenswing.forecast.mtf import bundle_accrual
    from goldenswing.forecast.trained import TrainedOutlook

    missing = tmp_path / "nope.joblib"
    fc = MT5Forecaster(bundle_path=str(missing))
    loaded, note = fc._load_bundle()
    assert loaded is None and "no forecaster bundle" in note, note
    h1 = pd.DataFrame(
        {"close": [1.0, 2.0]},
        index=pd.date_range("2026-01-01", periods=2, freq="h"))
    acc = bundle_accrual(str(missing), h1)
    assert acc["cause"] == "no_bundle", acc
    svc = TrainedOutlook(tmp_path / "nope-trained.joblib")
    loaded, note = svc.artifact()
    assert loaded is None and "no trained artifact" in note, note


def test_evaluate_still_works_with_sklearn():
    """With sklearn present, evaluate functions behave as before."""
    from goldenswing.forecast import evaluate

    idx = pd.date_range("2026-01-01", periods=4, freq="h")
    cols = ["gbm_up", "gbm_dn", "logreg_up", "logreg_dn",
            "extratrees_up", "extratrees_dn", "ens_up", "ens_dn"]
    probs = pd.DataFrame(0.5, index=idx, columns=cols)
    labels = pd.DataFrame(
        {"y_up": [0, 1, 0, 1], "y_dn": [1, 0, 1, 0]}, index=idx)
    det = pd.Series([0.1, -0.2, 0.3, -0.4], index=idx)
    table = evaluate.auc_table(probs, labels, det)
    assert len(table) == 10  # 2 directions x 5 scorers
    quality = evaluate.alert_quality(probs, labels, "ens_up", "y_up")
    assert len(quality) == len(evaluate.THRESHOLDS)
