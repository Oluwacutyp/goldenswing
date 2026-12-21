"""Forecast card fix (lane-forecast1): the seven defects D1–D7
the owner pasted on 2026-11-29 — a card whose header contradicted
every horizon, whose own contradiction detector stayed silent, that
printed P dn 100% on n=46, implied an incoherent path with two
80% intervals entirely below spot, omitted the output standard's
disagreement / scenario / invalidation / provenance, let the ranks
line contradict the directions, and whose command path re-read a
multi-hundred-MB bundle and rebuilt the MTF frame twice per bar.

Rendering rules (D1/D2/D4/D5/D6) are pinned on hand-built horizon
dicts — render_card/contradiction_lines/horizon_line take plain
dicts, so the rules are testable without the estimation machinery.
Estimation (D3) and the latency fixes (D7) go through the real
builders.  See SURVEY.md in gs-forecast-fix-verify for the
before/after cards.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.calibration import resolve_record
from goldenswing.forecast.mt5 import MT5Forecaster
from goldenswing.forecast.mtf import (
    bundle_accrual,
    last_mtf_row,
    needs_training,
    score_last_row,
)
from goldenswing.forecast.outlook import (
    build_outlook,
    contradiction_line,
    contradiction_lines,
    horizon_line,
    ranks_disagreement_line,
    render_card,
)
from goldenswing.reader.indicators import atr as atr_series

CLOSE = 3672.4


def _ho(direction="DOWN", point=3650.5, low=3589.9, high=3712.4,
        move_usd=-21.9, move_pct=-0.60, fav=52.0, adv=27.0,
        probs=None, disagreement=0.05, scenario=None,
        invalidation=None):
    ho = {
        "direction": direction, "point_price": point,
        "interval": {"low": low, "high": high, "coverage": 0.8},
        "expected_move_usd": move_usd,
        "expected_move_pct": move_pct,
        "fav_excursion_usd": fav, "adv_excursion_usd": adv,
        "probabilities": probs if probs is not None else {
            "state": "calibrated", "n": 177, "up": 0.26, "dn": 0.60,
            "neutral": 0.14, "large_up": 0.25, "large_dn": 0.41},
        "disagreement": disagreement,
        "scenario": scenario, "invalidation": invalidation,
        "method": "band_conditional", "n": 177,
        "deadband_pct": 0.2, "unavailable_reason": None}
    return ho


def _outlook(horizons, **kw):
    block = {"method": "f1-empirical-v1",
             "created": "2026-11-30 01:00:00+00:00",
             "data_cutoff": "2026-11-30 01:00:00+00:00",
             "model_version": "forecast-bundle-v2",
             "feature_set": "mtf-v2",
             "expiry": {h: "2026-12-01 01:00:00+00:00"
                        for h in horizons},
             "horizons": horizons}
    block.update(kw)
    return block


def _ranks():
    return {"12": {"up": 78.0, "dn": 31.0},
            "24": {"up": 81.0, "dn": 27.0},
            "72": {"up": 79.0, "dn": 28.0},
            "168": {"up": 81.0, "dn": 36.0},
            "360": {"up": 60.0, "dn": 55.0}}


def _pasted_horizons():
    """The owner's card, as horizon dicts: every horizon DOWN or
    NEUTRAL, the 3d/7d intervals entirely below spot."""
    return {
        "12": _ho(),
        "24": _ho(direction="NEUTRAL", point=3667.9, low=3596.9,
                  high=3741.2, move_usd=-4.6, move_pct=-0.12,
                  fav=44.0, adv=52.0,
                  probs={"state": "uncalibrated",
                         "reason": "band sample 12 < 20"}),
        "72": _ho(point=3573.0, low=3435.9, high=3671.3,
                  move_usd=-99.5, move_pct=-2.71, fav=180.0,
                  adv=41.0,
                  probs={"state": "calibrated", "n": 134,
                         "up": 0.08, "dn": 0.84, "neutral": 0.07,
                         "large_up": 0.22, "large_dn": 0.52}),
        "168": _ho(point=3429.6, low=3359.3, high=3544.1,
                   move_usd=-242.9, move_pct=-6.61, fav=402.0,
                   adv=23.0,
                   probs={"state": "calibrated", "n": 46,
                          "up": 0.0, "dn": 1.0, "neutral": 0.0,
                          "large_up": 0.0, "large_dn": 0.52}),
        "360": _ho(point=3582.3, low=3393.6, high=3764.8,
                   move_usd=-90.1, move_pct=-2.45, fav=229.0,
                   adv=144.0,
                   probs={"state": "uncalibrated",
                          "reason": "band sample 12 < 20"}),
    }


# ── D1: the headline leads only when it agrees ────────────────


def test_headline_agreeing_with_its_horizon_still_leads():
    outlook = _outlook({
        "12": _ho(),
        "24": _ho(direction="UP", point=3704.4, low=3640.0,
                  high=3770.0, move_usd=32.0, move_pct=0.87,
                  fav=60.0, adv=25.0)})
    card = render_card(
        close=CLOSE, bar_time="2026-11-30 01:00:00+00:00",
        outlook=outlook, ranks=_ranks(), headline=("up", 24, 81.0))
    assert "new crossing: big-move rank 81 UP @1d" in card
    assert "headline demoted" not in card


def test_headline_contradicting_its_horizon_is_demoted():
    outlook = _outlook(_pasted_horizons())
    card = render_card(
        close=CLOSE, bar_time="2026-11-30 01:00:00+00:00",
        outlook=outlook, ranks=_ranks(), headline=("up", 24, 81.0))
    lines = card.splitlines()
    assert "new crossing" not in lines[1]
    assert "XAUUSD 3,672.4 @ 2026-11-30 01:00:00+00:00" in lines[1]
    assert any("headline demoted" in ln for ln in lines)
    assert any("1d reads NEUTRAL" in ln for ln in lines)


def test_headline_neutral_own_horizon_all_others_opposed_is_demoted():
    horizons = {
        "12": _ho(),
        "24": _ho(direction="NEUTRAL", point=3667.9, low=3596.9,
                  high=3741.2, move_usd=-4.6, move_pct=-0.12,
                  fav=44.0, adv=52.0),
        "72": _ho(point=3573.0, low=3435.9, high=3671.3,
                  move_usd=-99.5, move_pct=-2.71, fav=180.0,
                  adv=41.0)}
    card = render_card(
        close=CLOSE, bar_time="2026-11-30 01:00:00+00:00",
        outlook=_outlook(horizons), ranks=_ranks(),
        headline=("up", 24, 81.0))
    assert "new crossing" not in card.splitlines()[1]
    assert "12h, 3d read DOWN" in card


# ── D2: the contradiction detector fires on this outlook ─────


def test_contradiction_lines_name_headline_and_ranks():
    horizons = _pasted_horizons()
    lines = contradiction_lines(
        horizons, headline=("up", 24, 81.0), ranks=_ranks())
    assert len(lines) == 2
    assert lines[0].startswith("⚠ headline demoted")
    assert "big-move rank 81 UP @1d" in lines[0]
    assert lines[1].startswith("⚠ ranks disagree with the outlook")
    assert "12h, 3d, 7d, 15d" in lines[1]


def test_contradiction_line_returns_the_first_only():
    horizons = _pasted_horizons()
    first = contradiction_line(
        horizons, headline=("up", 24, 81.0), ranks=_ranks())
    assert first is not None and first.startswith("⚠ headline demoted")


def test_split_rule_unchanged_with_horizons_only():
    horizons = {
        "12": _ho(),
        "24": _ho(direction="UP", point=3704.4, low=3640.0,
                  high=3770.0, move_usd=32.0, move_pct=0.87,
                  fav=60.0, adv=25.0)}
    assert contradiction_line(horizons) is not None
    assert "horizons split" in contradiction_line(horizons)
    assert "1d UP vs 12h DOWN" in contradiction_line(horizons)


def test_ranks_agreeing_with_outlook_stay_silent():
    horizons = {
        "12": _ho(),
        "24": _ho(direction="UP", point=3704.4, low=3640.0,
                  high=3770.0, move_usd=32.0, move_pct=0.87,
                  fav=60.0, adv=25.0)}
    ranks = {"12": {"up": 20.0, "dn": 80.0},
             "24": {"up": 85.0, "dn": 10.0}}
    assert ranks_disagreement_line(horizons, ranks) is None


def test_neutral_outlook_is_not_a_ranks_contradiction():
    horizons = {
        "24": _ho(direction="NEUTRAL", point=3667.9, low=3596.9,
                  high=3741.2, move_usd=-4.6, move_pct=-0.12,
                  fav=44.0, adv=52.0)}
    ranks = {"24": {"up": 81.0, "dn": 27.0}}
    assert ranks_disagreement_line(horizons, ranks) is None


# ── D3: no more 100% from a thin band ─────────────────────────


def _one_way_samples(n=46, horizon=168):
    samples = []
    for i in range(n):
        samples.append({
            "bar_time": "2026-11-01 00:00:00", "horizon": horizon,
            "up": 81.0, "dn": 36.0,
            "ret_pct": -6.61 + (i % 5 - 2) * 0.5,
            "run_up": 23.0, "run_dn": 402.0,
            "y_up": 0, "y_dn": 1 if i % 2 == 0 else 0})
    return samples


def test_one_way_band_never_prints_certainty():
    outlook = build_outlook(
        ranks={"168": {"up": 81.0, "dn": 36.0}}, close=CLOSE,
        atr=25.0, samples=_one_way_samples(), h1=None)
    ho = outlook["horizons"]["168"]
    assert ho["direction"] == "DOWN"
    probs = ho["probabilities"]
    assert probs["state"] == "calibrated"
    assert probs["n"] == 46
    # shrunk: up (0 + 10*(.5*0 + 1/6))/56, dn (46 + 10*(.5*1 +
    # 1/6))/56 — 94%, never 100%; up 3%, never 0%.
    assert probs["dn"] == pytest.approx(0.9405, abs=1e-3)
    assert probs["up"] == pytest.approx(0.0298, abs=1e-3)
    assert probs["neutral"] == pytest.approx(0.0298, abs=1e-3)
    assert "shrunk" in probs["basis"]
    assert "pseudo-counts" in probs["basis"]


def test_one_way_band_card_line_has_no_100_percent():
    outlook = build_outlook(
        ranks={"168": {"up": 81.0, "dn": 36.0}}, close=CLOSE,
        atr=25.0, samples=_one_way_samples(), h1=None)
    card = render_card(
        close=CLOSE, bar_time="2026-11-30 01:00:00+00:00",
        outlook=outlook, ranks={"168": {"up": 81.0, "dn": 36.0}})
    line = next(ln for ln in card.splitlines()
                if ln.startswith("7d "))
    assert "dn 94%" in line
    assert "100%" not in line
    assert "P up 0%" not in line


# ── D4: incoherent path, flagged ─────────────────────────────


def test_interval_entirely_below_spot_is_flagged():
    line = horizon_line("3d", _ho(point=3573.0, low=3435.9,
                                  high=3671.3, move_usd=-99.5,
                                  move_pct=-2.71, fav=180.0,
                                  adv=41.0), close=CLOSE)
    assert "⚠ whole interval below spot" in line


def test_interval_entirely_above_spot_is_flagged():
    line = horizon_line("12h", _ho(
        direction="UP", point=3704.4, low=3680.0, high=3770.0,
        move_usd=32.0, move_pct=0.87, fav=60.0, adv=25.0),
        close=CLOSE)
    assert "⚠ whole interval above spot" in line


def test_interval_straddling_spot_is_not_flagged():
    line = horizon_line("12h", _ho(), close=CLOSE)
    assert "whole interval" not in line


def test_card_states_horizons_are_independent():
    card = render_card(
        close=CLOSE, bar_time="2026-11-30 01:00:00+00:00",
        outlook=_outlook(_pasted_horizons()), ranks=_ranks(),
        headline=("up", 24, 81.0))
    assert "independent distributions, not one path" in card


# ── D5: the missing pieces are printed ───────────────────────


def test_horizon_line_carries_disagreement_scenario_invalidation():
    ho = _ho(scenario=(
        "12h barrier race: favourable 3,634.9 (1.5x ATR) reached "
        "before adverse 3,691.1 (0.75x ATR) within 12 H1 bars"),
        invalidation=3691.1)
    line = horizon_line("12h", ho, close=CLOSE)
    assert "disagreement 0.05" in line
    assert "barrier race" in line
    assert "invalidates at 3,691.1" in line


def test_disagreement_absent_is_named_not_invented():
    ho = _ho(disagreement=None)
    line = horizon_line("7d", ho, close=CLOSE)
    assert "disagreement n/a — aggregate ranks only" in line


def test_card_footer_carries_the_record_provenance():
    card = render_card(
        close=CLOSE, bar_time="2026-11-30 01:00:00+00:00",
        outlook=_outlook(_pasted_horizons()), ranks=_ranks())
    record = next(ln for ln in card.splitlines()
                  if ln.startswith("record:"))
    assert "created 2026-11-30 01:00:00+00:00" in record
    assert "cutoff 2026-11-30 01:00:00+00:00" in record
    assert "expires" in record
    assert "forecast-bundle-v2 (mtf-v2)" in record


# ── D7: the slow path ─────────────────────────────────────────


def _walk_frame(n, freq, start=3672.0, vol=0.003, seed=7):
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0, vol, size=n)
    close = start * np.exp(np.cumsum(rets))
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    # Coherent bars: the range contains open and close.  The old
    # range-around-close-only shape put the open outside
    # [low, high] on most bars — geometrically impossible bars
    # the reader ATR (round11) masks whole, so ATR stayed 0
    # past bar 200 and every resolved horizon read void.
    high = np.maximum(open_, close) * (
        1 + np.abs(rng.normal(0, vol * 0.5, size=n)))
    low = np.minimum(open_, close) * (
        1 - np.abs(rng.normal(0, vol * 0.5, size=n)))
    idx = pd.date_range("2025-01-01", periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close},
        index=idx)


def _frames():
    # Sized so every TF's warmup fills: the ATR-percentile rank
    # needs 50 bars per TF, so D1 needs 63 closed days before a
    # row is usable (open-stamped frames, mtf-v3: the 63rd D1
    # bar counts only once it closes) and H1 must span past it.
    return {
        "H1": _walk_frame(1700, "h"),
        "M5": _walk_frame(20400, "5min", vol=0.001),
        "M15": _walk_frame(6800, "15min", vol=0.0015),
        "H4": _walk_frame(425, "4h", vol=0.006),
        "D1": _walk_frame(70, "D", vol=0.012),
    }


def _synthetic_bundle(features):
    """Tiny logistic ensemble shaped like the real bundle — and
    shaped to PASS _validate_bundle (version, symbol, top-level
    models, stamps), so the forecaster's cached-load path can
    exercise it end to end.  trained_through sits before the
    synthetic H1 frame, so 799 bars have accrued (> the 500
    retrain threshold)."""
    from sklearn.linear_model import LogisticRegression

    from goldenswing.forecast.mtf import BUNDLE_VERSION, FEATURE_SET

    rng = np.random.default_rng(7)
    horizons = {}
    for h in (12, 24, 72, 168, 360):
        models = {}
        for d in ("up", "dn"):
            m = {}
            for name in ("a", "b"):
                X = rng.normal(size=(200, len(features)))
                y = (X[:, 0] > 0).astype(int)
                m[name] = LogisticRegression(max_iter=200).fit(X, y)
            models[d] = m
        horizons[h] = {"models": models}
    ref_q = {h: {d: np.linspace(0.0, 1.0, 101).tolist()
                 for d in ("up", "dn")}
             for h in (12, 24, 72, 168, 360)}
    return {"features": features, "horizons": horizons,
            "ref_quantiles": ref_q, "version": BUNDLE_VERSION,
            "symbol": "XAUUSD", "feature_set": FEATURE_SET,
            "models": horizons[12]["models"],
            "trained_at": "2025-01-01 00:00:00",
            "trained_through": "2025-01-01 00:00:00"}


def test_score_last_row_reuses_a_cached_row():
    frames = _frames()
    from goldenswing.forecast.mtf import build_mtf_frame
    bundle = _synthetic_bundle(list(build_mtf_frame(frames).columns))
    cold, note = score_last_row(frames, bundle)
    assert cold is not None, note
    row = last_mtf_row(frames)
    assert len(row) == 1
    warm, _note = score_last_row(frames, bundle, X_row=row)
    assert warm is not None
    assert warm.ranks == cold.ranks
    assert warm.bar_time == cold.bar_time


def test_last_row_cache_rebuilds_when_frames_change():
    frames = _frames()
    row1 = last_mtf_row(frames)
    row2 = last_mtf_row(frames)
    assert row1 is row2  # same frames: the cached row itself
    frames2 = dict(frames)
    h1 = frames["H1"]
    extra = pd.DataFrame(
        {"open": [h1["close"].iloc[-1]],
         "high": [h1["close"].iloc[-1] + 1.0],
         "low": [h1["close"].iloc[-1] - 1.0],
         "close": [h1["close"].iloc[-1] + 0.5]},
        index=[h1.index[-1] + pd.Timedelta(hours=1)])
    frames2["H1"] = pd.concat([h1, extra])
    row3 = last_mtf_row(frames2)
    assert row3 is not row1
    # the rebuilt row belongs to the appended H1 bar: row time
    # is its CLOSE (open stamp + 1h, mtf-v3)
    assert row3.index[0] == h1.index[-1] + pd.Timedelta(hours=2)


def test_bundle_accrual_reuses_a_passed_bundle(tmp_path):
    frames = _frames()
    from goldenswing.forecast.mtf import build_mtf_frame
    bundle = _synthetic_bundle(list(build_mtf_frame(frames).columns))
    # a path that does not exist: with the bundle passed, the
    # accrual must NOT touch the path (no joblib.load at all).
    missing = tmp_path / "no-such-bundle.joblib"
    acc = bundle_accrual(missing, frames["H1"], bundle=bundle)
    assert acc["trained_through"] == "2025-01-01 00:00:00"
    assert acc["new_bars"] is not None
    # explicitly None means no bundle, same as a missing file.
    acc_none = bundle_accrual(missing, frames["H1"], bundle=None)
    assert acc_none["cause"] == "no_bundle"
    # needs_training through the same reuse path.
    need, _reason = needs_training(
        missing, frames["H1"], bundle=bundle)
    assert need is True  # 800 bars accrued > threshold


def test_score_and_record_note_carries_scoring_time(tmp_path):
    frames = _frames()
    from goldenswing.forecast.mtf import build_mtf_frame
    bundle = _synthetic_bundle(list(build_mtf_frame(frames).columns))
    fc = MT5Forecaster(bundle_path=str(tmp_path / "b.joblib"))
    fc._bundle = bundle
    fc._bundle_mtime = 0.0
    import joblib
    joblib.dump(bundle, tmp_path / "b.joblib")
    # the file mtime now differs from the pinned 0.0, so the
    # forecaster reloads once, then the cached bundle is used.
    _text, note, record = fc.score_and_record(frames)
    assert record is not None, note
    assert "(scored in " in note and note.endswith("s)")


def test_resolve_record_skip_does_not_rebuild(tmp_path):
    h1 = _walk_frame(500, "h")
    atr_values = atr_series(h1).to_numpy(dtype=float)
    pos = len(h1) - 1 - 400
    record = {
        "bar_time": str(h1.index[pos]),
        "horizons": {str(h): {"up": 80.0, "dn": 30.0}
                     for h in (12, 24, 72, 168, 360)}}
    full = resolve_record(record, h1, atr_values)
    assert full is not None and "24" in full and "72" in full
    skipped = resolve_record(
        record, h1, atr_values, skip=("24", "72"))
    assert skipped is not None
    assert "24" not in skipped and "72" not in skipped
    assert "12" in skipped and "168" in skipped
    # the pinned shape is untouched for the horizons it returns
    assert set(skipped["12"].keys()) == {"y_up", "y_dn"}
