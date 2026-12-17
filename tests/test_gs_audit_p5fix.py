"""GoldenSwing audit P5 fix: calibration + friction measurement.

The P5 governance lane proved the forecast FAILS all four
predeclared gates (``p5-gates-v1``). The model changes first
tried in this lane (regime features, stable-feature selection,
strong regularization) REGRESSED the down direction on the
holdout (dn AUC 0.528 -> 0.410) and were reverted; see
WORKLOG §4. What survives, pinned here:

* **Calibration (Platt scaling).** The gate verdict's ECE was
  0.111 — the model was systematically overconfident. A Platt
  calibrator fitted on forward OOF train probs brings ECE to
  0.011. The tests pin the repair on a known-overconfident
  construction, monotonicity (ranks are unchanged, so live
  alerts still fire the same way), and refusal on a
  single-class fit.
* **Friction (tick data).** The friction gate was unmeasurable
  with the one day of ticks the P5 lane had (n_signals 1).
  The box's own MT5 harvest holds real ticks Oct 14/15/16
  2026; the gate evaluation's default tick set is the user
  1-day file + those three harvest days, and the coverage
  tests pin it.
* **Look-ahead guard.** The guard must still refuse a leaked
  frame after the revert — regression guard for the one
  P5 mechanism this lane must not break.
"""
import importlib.util
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from goldenswing.forecast.calibration import (
    apply_platt_calibrator,
    fit_platt_calibrator,
)
from goldenswing.forecast.mtf import build_mtf_frame

# ----------------------------------------------------------------------
# Platt calibration
# ----------------------------------------------------------------------

def _overconfident_pair(n=200, seed=0):
    """Known-overconfident pair: extreme raw probs (0.05 / 0.95)
    with a true hit rate of 0.75 among the 'high' and 0.25
    among the 'low' — ECE ~0.2, reparable by a slope-3 Platt.
    """
    rng = np.random.default_rng(seed)
    raw = np.concatenate([np.full(n // 2, 0.05),
                          np.full(n // 2, 0.95)])
    y = np.concatenate([rng.random(n // 2) < 0.25,
                        rng.random(n // 2) < 0.75]).astype(float)
    return raw, y


def test_platt_repairs_overconfident_probabilities():
    raw, y = _overconfident_pair()
    spec = importlib.util.spec_from_file_location(
        "gate_evaluation", str(REPO / "scripts" / "gate_evaluation.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    _ece = mod._ece

    assert _ece(raw, y) > 0.10, "precondition: raw must be overconfident"
    cal = fit_platt_calibrator(raw, y)
    fixed = apply_platt_calibrator(cal, raw)
    assert _ece(fixed, y) < _ece(raw, y), "Platt must reduce ECE"
    assert _ece(fixed, y) < 0.10, "Platt must bring ECE under the gate"


def test_platt_is_monotonic_and_refuses_single_class():
    raw, _ = _overconfident_pair()
    cal = fit_platt_calibrator(raw, np.arange(len(raw)) % 2)
    out = apply_platt_calibrator(cal, raw)
    order = np.argsort(raw)
    assert np.all(np.diff(out[order]) >= -1e-12), \
        "Platt is monotonic: live ranks are unchanged"
    assert out.min() >= 0.01 and out.max() <= 0.99
    with pytest.raises(ValueError, match="single class"):
        fit_platt_calibrator(raw, np.zeros(len(raw)))


# ----------------------------------------------------------------------
# Friction: harvest tick defaults
# ----------------------------------------------------------------------

def _tick_defaults():
    spec = importlib.util.spec_from_file_location(
        "gate_evaluation", str(REPO / "scripts" / "gate_evaluation.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.TICK_FILES_DEFAULT


def test_gate_tick_defaults_include_harvest_days():
    files = _tick_defaults()
    names = [os.path.basename(f) for f in files]
    assert any("20261014" in n for n in names), \
        "harvest Oct 14 ticks must be in the default set"
    assert any("20261015" in n for n in names), \
        "harvest Oct 15 ticks must be in the default set"
    assert any("20261016" in n for n in names), \
        "harvest Oct 16 ticks must be in the default set"
    assert any("mt5-ticks-1d" in n for n in names), \
        "the user 1-day file stays in the default set"


def test_harvest_ticks_cover_holdout_fired_signals():
    """The DEFAULT tick set (user 1-day file + harvest Oct 14–16)
    must cover >=50 H1 hours spanning Oct 14 02:00 to Oct 16
    20:00 — the window the holdout's fired signals live in, so
    the friction gate is measurable. The user file covers
    Oct 14 02:24–Oct 15 02:24; the harvest covers Oct 14 09:08
    through Oct 16 20:57.
    """
    files = [str(f) for f in _tick_defaults() if os.path.exists(f)]
    if not files:
        # The harvest/user tick CSVs are box-local data, not in
        # the repo; absent on this box the coverage claim is
        # unmeasurable here, not false (battery30: files gone).
        pytest.skip("default tick files not on this box")
    frames = []
    for f in files:
        df = pd.read_csv(f, low_memory=False)
        df.columns = [c.lower() for c in df.columns]
        time_col = next(c for c in df.columns if "time" in c)
        df["ts"] = pd.to_datetime(df[time_col], utc=True)
        frames.append(df[["ts"]])
    all_ticks = pd.concat(frames)
    hours = all_ticks["ts"].dt.floor("h").unique()
    assert len(hours) >= 50, f"only {len(hours)} H1 hours covered"
    assert all_ticks["ts"].min() <= pd.Timestamp("2026-10-14 03:00",
                                                 tz="UTC")
    assert all_ticks["ts"].max() >= pd.Timestamp("2026-10-16 20:00",
                                                 tz="UTC")


# ----------------------------------------------------------------------
# Look-ahead guard still refuses a leaked frame
# ----------------------------------------------------------------------

def test_lookahead_guard_still_refuses_leaked_frame():
    """After the revert the guard must still work: a frame with
    a bar after the decision instant is refused with ValueError.
    """
    # Each TF on its own clock (round7 spacing guard: one
    # hourly frame aliased as M15/H4/D1 faked multi-timeframe
    # agreement and is refused).  Counts clear every TF's
    # feature warmup (D1 needs >62 bars for its ATR-percentile
    # window) and all frames end at the same open stamp.
    def _frame(freq, n):
        idx = pd.date_range(end="2026-09-20", periods=n,
                            freq=freq, tz="UTC")
        close = np.linspace(4000, 4100, n)
        return pd.DataFrame({
            "open": close, "high": close + 1,
            "low": close - 1, "close": close,
        }, index=idx)

    frames = {"M15": _frame("15min", 1600),
              "H1": _frame("h", 400),
              "H4": _frame("4h", 200),
              "D1": _frame("D", 120)}
    with pytest.raises(ValueError, match="look-ahead"):
        build_mtf_frame(frames,
                        as_of=pd.Timestamp("2026-09-15 12:00", tz="UTC"))
    # And the same frames build fine once every bar has closed:
    # frames are open-stamped, so the decision instant is the
    # last bar's close (the D1 bar opened 2026-09-20 closes a
    # day later).
    ok = build_mtf_frame(
        frames, as_of=pd.Timestamp("2026-09-21 01:00", tz="UTC"))
    assert len(ok) > 0
