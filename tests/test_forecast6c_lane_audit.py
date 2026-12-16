"""Forecast round6 slice C: lying containers/scalars, respelled
argv/vocabulary, tie-fabricated firing, sparse/thin fresh
windows, forged checkpoint links, and secret leakage must mint
no live forecast, evidence vote, graduation, or alert.

Forecast stays honestly blocked: a forged trained/fresh state
cannot promote it to live or to an evidence vote.
"""
import copy
import os

import numpy as np
import pandas as pd
import pytest

SECRET = "SECRET_TOKEN_6c_do_not_leak"


class LyingDict(dict):
    """Stored empty; every read claims the forged payload."""
    def __init__(self, claimed):
        super().__init__()
        self._c = claimed

    def get(self, k, d=None):
        return self._c.get(k, d)

    def __contains__(self, k):
        return k in self._c

    def keys(self):
        return self._c.keys()

    def items(self):
        return self._c.items()

    def __getitem__(self, k):
        return self._c[k]

    def __iter__(self):
        return iter(self._c)

    def __len__(self):
        return len(self._c)


class LyingList(list):
    def __init__(self, claimed):
        super().__init__()
        self._c = claimed

    def __iter__(self):
        return iter(self._c)

    def __len__(self):
        return len(self._c)

    def __getitem__(self, i):
        return self._c[i]

    def __eq__(self, other):
        return self._c == other


class LyingStr(str):
    def __eq__(self, other):
        return True

    def __hash__(self):
        return hash("trained")


class LyingInt(int):
    def __int__(self):
        return 24


class LyingFloat(float):
    def __float__(self):
        return 0.99


def _honest_gate():
    measured = {
        "out_of_sample": {"n_holdout": 168, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.68}] * 3,
                      "pooled_auc": 0.69}}
    gates = {name: {"verdict": "PASS", "detail": "ok",
                    "measured": measured[name]}
             for name in measured}
    live_entry = {
        "n_scored": 168, "abstained": 0, "fit_failures": 0,
        "auc_up": 0.70, "auc_dn": 0.68, "ece_up": 0.03,
        "fired": 40, "hit_rate": 0.65,
        "verdict": {"live_allowed": True, "status": "live",
                    "blockers": [], "gates": gates}}
    blocked_entry = {
        "n_scored": 168, "abstained": 0, "fit_failures": 0,
        "auc_up": 0.50, "auc_dn": 0.50, "ece_up": 0.20,
        "fired": 0, "hit_rate": None,
        "verdict": {"live_allowed": False, "status": "blocked",
                    "blockers": ["out_of_sample"], "gates": {}}}
    return {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "blocks_evaluated": 1, "fresh_rows_graded": 168,
            "variants": {
                "expanding_all": live_entry,
                "trend_matched": blocked_entry,
                "vol_matched": blocked_entry,
                "trend_vol_matched": blocked_entry}}


def _trusted_book():
    return {"horizons": {"24": {"up": {
        "base_rate": 0.28, "n": 100,
        "bands": [{"band": "80-90", "n": 15, "rate": 0.40},
                  {"band": "90+", "n": 10, "rate": 0.50}]}}}}


class _Ranks:
    bar_time = "2026-12-12 00:00+00:00"

    def rank(self, horizon, word):
        return 92.0 if word == "up" else 40.0


# ── lying containers: fresh gate / evidence ─────────────────────

def test_lying_dict_fresh_state_never_live():
    from goldenswing.forecast.fresh_pipeline import (
        due_blocks,
        fresh_gate_live,
        select_live,
    )
    honest = _honest_gate()
    assert fresh_gate_live(copy.deepcopy(honest)) is True
    assert fresh_gate_live(LyingDict(honest)) is False
    assert select_live(LyingDict(honest["variants"])) is None
    for mutate in (
            lambda p: p["variants"].__setitem__(
                "expanding_all",
                LyingDict(p["variants"]["expanding_all"])),
            lambda p: p["variants"]["expanding_all"].__setitem__(
                "verdict", LyingDict(
                    p["variants"]["expanding_all"]["verdict"])),
            lambda p: p["variants"]["expanding_all"]["verdict"]
            .__setitem__("blockers", LyingList([])),
            lambda p: p["variants"]["expanding_all"]["verdict"]
            ["gates"]["stability"]["measured"].__setitem__(
                "chunks", LyingList([{"n": 56, "auc": 0.68}] * 3)),
            lambda p: p["variants"]["expanding_all"].__setitem__(
                "auc_up", LyingFloat(0.1)),
    ):
        forged = copy.deepcopy(honest)
        mutate(forged)
        assert fresh_gate_live(forged) is False
    # A lying trigger count must not stall / force evaluation.
    assert due_blocks(LyingDict({"trigger_blocks": 5}), 5) is True


def test_lying_containers_mint_no_evidence_vote():
    from goldenswing.execution.forecast_evidence import (
        forecast_block,
        merge_into_evidence,
        trust_for,
    )
    honest = _honest_gate()
    good = forecast_block(ranks=_Ranks(), direction=1, horizon=24,
                          fresh=True, book_view=_trusted_book(),
                          fresh_gate=honest)
    assert good["weighed"] is True
    for gate, book in ((LyingDict(honest), _trusted_book()),
                       (honest, LyingDict(_trusted_book()))):
        block = forecast_block(ranks=_Ranks(), direction=1,
                               horizon=24, fresh=True,
                               book_view=book, fresh_gate=gate)
        assert block["weighed"] is False
    assert trust_for(LyingDict(_trusted_book()), 24, "up") == \
        "unproven"
    merged = merge_into_evidence({"supporting": []},
                                 LyingDict(good))
    assert merged == {"supporting": []}
    # Lying rank float: stored 1.0, claimed 0.99-scaled read.
    class LyingRanks:
        bar_time = "2026-12-12 00:00+00:00"

        def rank(self, horizon, word):
            return LyingFloat(1.0)
    block = forecast_block(ranks=LyingRanks(), direction=1,
                           horizon=24, fresh=True,
                           book_view=_trusted_book(),
                           fresh_gate=honest)
    assert block["weighed"] is False
    assert block["dir_rank"] is None


def test_evidence_variant_secret_not_journaled_when_blocked():
    from goldenswing.execution.forecast_evidence import forecast_block, horizon_for_tf
    block = forecast_block(
        ranks=_Ranks(), direction=1, horizon=24, fresh=True,
        book_view=_trusted_book(),
        fresh_gate={"live_allowed": True, "status": "live",
                    "live_variant": SECRET})
    assert block["fresh_gate"] == "blocked"
    assert SECRET not in str(block)
    # Respelled timeframe vocabulary does not dispatch.
    assert horizon_for_tf("M5") == 12
    for tf in ("m5", " M5 ", "M5\u200b", "Ｍ5", "M5\n"):
        assert horizon_for_tf(tf) == 24, repr(tf)


# ── fresh evaluation: overrides, sparse tape, tie firing ────────

def _fresh_frame(n=1400, start="2026-11-01", freq="h"):
    times = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    rng = np.random.default_rng(7)
    X = pd.DataFrame({"f": rng.normal(size=n)}, index=times)
    y_up = pd.Series((X["f"] > 0).astype(float), index=times)
    return X, y_up, 1.0 - y_up, np.full(n, 10.0), np.full(n, 0.24)


def _perfect(Xv, y_up, y_dn, train_mask, rows):
    p_up = (Xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
    return p_up, 1.0 - p_up, p_up


def test_non_predeclared_fresh_overrides_never_live():
    from goldenswing.forecast.fresh_pipeline import evaluate_fresh
    X, y_up, y_dn, atr, spread = _fresh_frame()
    honest = evaluate_fresh(X, y_up, y_dn, atr, spread,
                            fit_predict=_perfect)
    assert honest["live_allowed"] is True
    # Same perfect scores on an old / thin redefinition of
    # "fresh" are a measurement, never a live promotion.
    for kwargs in (
            {"fresh_start": pd.Timestamp("2020-01-01", tz="UTC")},
            {"block_bars": 60},
            {"fresh_start": pd.Timestamp("2026-11-01", tz="UTC"),
             "block_bars": 60}):
        out = evaluate_fresh(X, y_up, y_dn, atr, spread,
                             fit_predict=_perfect, **kwargs)
        assert out["live_allowed"] is False, kwargs
        assert out["live_variant"] is None
        assert out["status"] == "blocked"


def test_sparse_tape_is_not_a_fresh_week():
    from goldenswing.forecast.fresh_pipeline import fresh_block_count, plan_blocks
    sparse = pd.date_range("2026-12-12", periods=400, freq="6D",
                           tz="UTC")
    assert plan_blocks(sparse, np.ones(400, bool)) == []
    assert fresh_block_count(
        sparse, now=pd.Timestamp("2035-01-01", tz="UTC")) == 0
    hourly = pd.date_range("2026-12-12", periods=400, freq="h",
                           tz="UTC")
    assert [len(b) for b in plan_blocks(
        hourly, np.ones(400, bool))] == [168, 168]


def test_tie_probs_fire_no_direction():
    from goldenswing.forecast.fresh_pipeline import _verdict
    scored = np.arange(168)
    yu = np.tile([1.0, 0.0], 84)
    entry = _verdict("expanding_all", scored, yu, 1.0 - yu,
                     np.full(168, 0.9), np.full(168, 0.9),
                     np.full(168, 0.9), np.full(168, 10.0),
                     np.full(168, 0.1), 0)
    assert entry["fired"] == 0
    assert entry["hit_rate"] is None


# ── trained book / artifact lying shapes ────────────────────────

def test_probability_book_lying_statement_folds_nothing():
    from goldenswing.forecast.trained import ProbabilityBook
    book = ProbabilityBook()
    probs = {"up": 0.8, "dn": 0.1, "neutral": 0.1}
    assert book.add(24, "trained", probs, "up") is True
    # Lying realized/source/horizon/probs: stored != claimed.
    assert book.add(LyingInt(999), "trained", probs, "up") is False
    assert book.add(24, LyingStr("empirical"), probs, "up") is False
    assert book.add(24, "trained", LyingDict(probs), "up") is False
    assert book.add(24, "trained", probs, LyingStr("dn")) is False
    assert book.add(24, "trained",
                    {"up": LyingFloat(0.1), "dn": 0.1,
                     "neutral": 0.1}, "up") is False
    assert book.view()["horizons"]["24"]["trained"]["n"] == 1
    # Respelled cell id straddling bins is corrupt, not a cell.
    cells = {f"{cls}|03": {"n": 60, "hits": 20, "sum": 20.0}
             for cls in ("up", "dn", "neutral")}
    forged = ProbabilityBook({"horizons": {"24": {"trained": {
        "n": 60, "cells": cells}}}})
    assert forged.graduated(24)[0] is False
    assert ProbabilityBook(LyingDict(
        {"horizons": {}})).graduated(24)[0] is False


def test_trained_artifact_and_stated_lying_shapes_refused():
    from goldenswing.forecast.trained import (
        _validate_artifact,
        render_prob_book_lines,
        stated_probabilities,
    )

    class Model:
        classes_ = np.array([0, 1, 2])

        def predict_proba(self, X):
            return np.tile([0.2, 0.3, 0.5], (len(X), 1))

    art = {"version": "f2-trained-v1", "feature_set": "mtf-v3",
           "symbol": "XAUUSD", "features": ["a"],
           "trained_through": "2026-01-01T00:00:00+00:00",
           "trained_at": "2026-01-02T00:00:00+00:00",
           "horizons": {24: {"dir_model": Model(),
                             "deadband_pct": LyingFloat(0.1)}}}
    assert _validate_artifact(art)[0] is False
    art["horizons"][24]["deadband_pct"] = 0.1
    assert _validate_artifact(art)[0] is True
    assert _validate_artifact(LyingDict(art))[0] is False
    outlook = {"horizons": {"24": {
        "method": "x",
        "probabilities": {"state": "calibrated", "up": 0.8,
                          "dn": 0.1, "neutral": 0.1},
        "deadband_pct": 0.1}}}
    assert stated_probabilities(outlook)["24"]["source"] == \
        "empirical"
    assert stated_probabilities(LyingDict(outlook)) == {}
    lines = render_prob_book_lines(
        {"horizons": {"24": {"trained": {"n": 5, "ece": 0.1}}}},
        {24: SECRET + "\nINJECT"})
    assert SECRET not in "\n".join(lines)
    assert "INJECT" not in "\n".join(lines)


def test_checkpoint_symlink_and_hardlink_refused(tmp_path):
    import joblib

    from goldenswing.forecast.mt5 import MT5Forecaster
    from goldenswing.forecast.trained import TrainedOutlook
    real = tmp_path / "real.joblib"
    joblib.dump({"junk": 1}, real)
    link = tmp_path / "link.joblib"
    link.symlink_to(real)
    hard = tmp_path / "hard.joblib"
    os.link(real, hard)
    for path in (link, hard):
        assert TrainedOutlook(path).artifact()[0] is None
        bundle, note = MT5Forecaster(bundle_path=path)._load_bundle()
        assert bundle is None
        assert "link" in note or "regular" in note


# ── mt5 / trading lying scalars, secret rendering ───────────────

def test_mt5_lying_ranks_and_secret_stamp_no_alert():
    from goldenswing.forecast.mt5 import ForecastRanks, format_forecast_alert, notable
    ranks = ForecastRanks(
        bar_time=SECRET, close=LyingFloat(1.0),
        ranks=LyingDict({24: {"up": 95.0, "dn": 1.0}}),
        horizons=(24, 24))
    assert np.isnan(ranks.rank(24, "up"))
    assert notable(ranks) is None
    text = format_forecast_alert(ranks)
    assert SECRET not in text
    honest = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 95.0, "dn": 1.0}}, horizons=(24,))
    assert notable(honest, threshold=LyingFloat(0.0)) is None
    assert notable(honest) == ("up", 24, 95.0)
    assert format_forecast_alert(honest).count("1d up") == 1


def test_trading_lying_scalars_mint_no_alert():
    from goldenswing.forecast.trading import standalone_alerts
    idx = pd.date_range("2026-01-01", periods=5, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": [4000.0] * 5, "high": [4004.0] * 5,
         "low": [3996.0] * 5, "close": [4000.0] * 5}, index=idx)
    probs = pd.DataFrame({"ens_up": [0.9] * 5,
                          "ens_dn": [0.1] * 5})
    atr = np.full(5, 10.0)
    assert len(standalone_alerts(df, probs, atr, 0.5,
                                 cooldown=1)) == 5
    assert standalone_alerts(df, probs, atr, LyingFloat(0.1),
                             cooldown=1) == []
    assert standalone_alerts(df, probs, atr, 0.5,
                             cooldown=LyingInt(999)) == []
    lying_atr = np.array([LyingFloat(0.1)] * 5, dtype=object)
    assert standalone_alerts(df, probs, lying_atr, 0.5,
                             cooldown=1) == []


# ── scripts: respelled / duplicate argv, write-through ──────────

def test_scripts_abbreviated_and_duplicate_flags_refused(tmp_path):
    import forecast as forecast_script
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    import forecast_horizons as horizons_script
    import train_forecast as train_script
    import validate_forecast as validate_script
    fifo = tmp_path / "out"
    os.mkfifo(fifo)
    # Abbreviated long flags are respelled vocabulary: they
    # must not dispatch to --out/--journal/--export.
    for mod, argv in (
            (forecast_script, ["--ou", str(fifo)]),
            (horizons_script, ["--ou", str(fifo)]),
            (train_script, ["--ou", str(fifo)]),
            (gate_script, ["--ou", str(fifo)]),
            (pipe_script, ["--ou", str(fifo)]),
            (validate_script, ["--jou", str(fifo)])):
        with pytest.raises(SystemExit) as exc:
            mod.main(argv)
        assert exc.value.code == 2
    # Duplicate value flags: last-wins silently overwrote the
    # first stated destination.
    victim = tmp_path / "victim.md"
    victim.write_text("keep")
    assert forecast_script.main(
        ["--out", str(victim), "--out", str(fifo)]) == 2
    assert victim.read_text() == "keep"
    assert validate_script.main(
        ["--journal", str(fifo), "--journal", str(victim)]) == 2
    # Homoglyph / zero-width flags never dispatch.
    for flag in ("--\u043eut", "--out\u200b", "--OUT"):
        with pytest.raises(SystemExit) as exc:
            forecast_script.main([flag, str(victim)])
        assert exc.value.code == 2
    assert victim.read_text() == "keep"


def test_validate_out_hardlink_and_journal_ancestor_symlink(
        tmp_path):
    import validate_forecast as validate_script
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"x": 1}\n')
    victim = tmp_path / "victim.md"
    victim.write_text("keep")
    hard = tmp_path / "hard.md"
    os.link(victim, hard)
    assert validate_script.main(
        ["--journal", str(journal), "--out", str(hard)]) == 2
    assert victim.read_text() == "keep"
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    (real_dir / "j.jsonl").write_text('{"x": 1}\n')
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    assert validate_script.main(
        ["--journal", str(link_dir / "j.jsonl")]) == 2


def test_fresh_scripts_json_safe_and_frame_checks():
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    for mod in (gate_script, pipe_script):
        assert mod._json_safe(LyingDict({"a": 1})) is None
        assert mod._json_safe({"auc_up": LyingFloat(0.1)}) == \
            {"auc_up": None}
        assert mod._json_safe({"auc_up": LyingInt(1)}) == \
            {"auc_up": None}
        assert SECRET not in str(mod._json_safe({SECRET: 1}))
        idx = pd.date_range("2026-01-01", periods=3, freq="h",
                            tz="UTC")
        bad = pd.DataFrame(
            {"open": [True] * 3, "high": ["4004"] * 3,
             "low": [3996.0] * 3, "close": [4000.0] * 3,
             "volume": [1.0] * 3}, index=idx)
        with pytest.raises(ValueError):
            mod._check_frame(bad, "bad.csv")
        dup = pd.DataFrame(
            {"open": [4000.0] * 3, "high": [4004.0] * 3,
             "low": [3996.0] * 3, "close": [4000.0] * 3,
             "volume": [1.0] * 3}, index=idx)
        dup.columns = ["open", "high", "low", "close", "close"]
        with pytest.raises(ValueError):
            mod._check_frame(dup, "dup.csv")


def test_fresh_gate_measure_tie_and_misaligned_labels():
    import forecast_fresh_gate as gate_script
    n = 200
    idx = pd.date_range("2026-01-01", periods=n, freq="h",
                        tz="UTC")
    X = pd.DataFrame({"f": np.linspace(-1, 1, n)}, index=idx)
    y_up = pd.Series((X["f"] > 0).astype(float), index=idx)
    train = np.zeros(n, bool)
    train[:100] = True
    hold = ~train
    # Labels stamped in reverse order must not grade positionally.
    with pytest.raises(ValueError):
        gate_script.measure(
            X, y_up.iloc[::-1], 1.0 - y_up, np.full(n, 10.0),
            np.full(n, 0.1), train, hold, "misaligned")


# ── composed rehearsal ──────────────────────────────────────────

def test_composed_forged_state_cannot_promote_to_vote():
    from goldenswing.execution.forecast_evidence import (
        forecast_block,
        merge_into_evidence,
    )
    from goldenswing.forecast.fresh_pipeline import evaluate_fresh, fresh_gate_live
    from goldenswing.forecast.trained import ProbabilityBook
    # Perfect scores, but only by redefining fresh/thin, plus a
    # lying persisted state and a lying probability book.
    X, y_up, y_dn, atr, spread = _fresh_frame()
    thin = evaluate_fresh(
        X, y_up, y_dn, atr, spread, fit_predict=_perfect,
        fresh_start=pd.Timestamp("2020-01-01", tz="UTC"),
        block_bars=60)
    assert thin["live_allowed"] is False
    assert fresh_gate_live(LyingDict(_honest_gate())) is False
    book = ProbabilityBook()
    assert book.add(24, "trained",
                    {"up": 0.8, "dn": 0.1, "neutral": 0.1},
                    LyingStr("dn")) is False
    block = forecast_block(
        ranks=_Ranks(), direction=1, horizon=24, fresh=True,
        book_view=LyingDict(_trusted_book()),
        fresh_gate=LyingDict(_honest_gate()))
    assert block["weighed"] is False
    assert block["fresh_gate"] == "blocked"
    assert merge_into_evidence(
        {"supporting": []}, LyingDict(block)) == {"supporting": []}
