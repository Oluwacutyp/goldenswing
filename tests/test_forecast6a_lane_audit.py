"""Forecast round6 slice A lane audit: stored-value forgery.

Rounds 1-5 proved comparison-lying subclasses, NaN gates,
subset omission and respelled keys in isolation.  Round6 is
the stored-vs-claimed seam: ``__float__``/``__int__``/
``__index__`` claiming a passing value over a failing stored
one, dict/list hooks claiming passing measurements over
failing stored ones, respelled sibling metrics the gate
never read, epsilon hit rates no count produces, loosened
gate-set construction, bool/string ATR minting labels,
duplicate JSON keys in the journal, and forged calibration
state self-certifying live.  The live gate stays honestly
blocked throughout; honest controls must still pass.
"""
import json
import os
import signal

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import _guard as G
from goldenswing.forecast.calibration import (
    CalibrationBook,
    load_state,
    magnitude_block,
    realized_outcomes,
    resolve_record,
    save_state,
)
from goldenswing.forecast.evaluate import alert_quality
from goldenswing.forecast.governance import (
    GateSet,
    chronological_split,
    evaluate_gates,
    live_use_decision,
    validate_split,
)
from goldenswing.forecast.labels import build_labels
from goldenswing.forecast.lookahead import check_cutoff
from goldenswing.forecast.validation import (
    _verdict_slice,
    battery_summary,
    build_scored_rows,
    read_journal,
)
from goldenswing.forecast.walkforward import _check_seed, make_folds


class EvilFloat(float):
    """Stored value fails; __float__ claims a pass."""

    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __float__(self):
        return self._claimed


class EvilInt(int):
    """Stored value fails; __int__/__index__/__float__ claim."""

    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __int__(self):
        return self._claimed

    def __index__(self):
        return self._claimed

    def __float__(self):
        return float(self._claimed)


class EvilStr(str):
    """Stored text differs; equality claims everything."""

    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class EvilDict(dict):
    """Stored measurements fail; .get claims a pass."""

    def __init__(self, stored, claimed):
        super().__init__(stored)
        self._claimed = claimed

    def get(self, key, default=None):
        return self._claimed.get(key, default)


class EvilList(list):
    """Stored items differ from len()/iteration claims."""

    def __init__(self, stored, claimed_len, claimed_items):
        super().__init__(stored)
        self._len = claimed_len
        self._items = claimed_items

    def __len__(self):
        return self._len

    def __iter__(self):
        return iter(self._items)


def _good(**over):
    kw = {
        "system": "forecast-test",
        "oos": {"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
                "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03, "ece_dn": 0.04},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.99}] * 3,
                      "pooled_auc": 0.99}}
    kw.update(over)
    return evaluate_gates(**kw)


def _frame(periods=60):
    idx = pd.date_range("2026-01-01", periods=periods, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5,
         "close": 100.0}, index=idx)
    df.loc[idx[1], "high"] = 110.0
    return df


# ------------------------------------------------------- _guard seam

def test_guard_reads_stored_value_not_claim():
    assert G.fin(EvilFloat(0.10, 0.99)) == 0.10
    assert G.unit(EvilFloat(0.10, 0.99)) == 0.10
    assert G.fin(EvilInt(0, 1)) == 0.0
    assert G.pos_int(EvilInt(1, 168)) == 1
    assert G.count(EvilInt(1, 168)) == 1
    assert G.label01(EvilInt(0, 1)) == 0
    assert G.rank100(EvilFloat(5.0, 99.0)) == 5.0

    class Claim:
        def __float__(self):
            return 0.99

    assert G.fin(Claim()) is None
    # Honest exact numerics still read through.
    from decimal import Decimal
    from fractions import Fraction
    assert G.fin(Decimal("0.9")) == 0.9
    assert G.fin(Fraction(9, 10)) == 0.9
    assert G.fin(np.float64(0.9)) == 0.9
    assert G.pos_int(np.int64(24)) == 24


def test_evil_scalars_cannot_mint_live_gate():
    verdict = _good(oos={
        "n_holdout": EvilInt(1, 168),
        "auc_up": EvilFloat(0.10, 0.99),
        "auc_dn": EvilFloat(0.10, 0.99),
        "horizon": EvilInt(1, 24)})
    assert verdict["live_allowed"] is False
    assert live_use_decision(verdict) == "blocked"
    assert _good()["live_allowed"] is True


def test_evil_dict_measurements_cannot_mint_live_gate():
    claimed = {"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
               "horizon": 24}
    stored = {"n_holdout": 1, "auc_up": 0.10, "auc_dn": 0.10,
              "horizon": 1}
    verdict = _good(oos=EvilDict(stored, claimed))
    assert verdict["live_allowed"] is False
    # The journaled (stored) form is the failing one.
    assert json.loads(json.dumps(EvilDict(stored, claimed))) \
        == stored


def test_evil_list_chunks_cannot_mint_live_gate():
    # Iteration claims 2 fat chunks, len claims 3, stored is 5:
    # no reading of this is the predeclared 3-chunk partition.
    chunks = EvilList([{"n": 56, "auc": 0.99}] * 5, 3,
                      [{"n": 84, "auc": 0.99}] * 2)
    verdict = _good(stability={"chunks": chunks,
                               "pooled_auc": 0.99})
    assert verdict["live_allowed"] is False


def test_friction_epsilon_hit_rate_no_count_produces():
    verdict = _good(friction={"n_signals": 100, "n_refused": 0,
                              "hit_rate": 0.5000001})
    assert verdict["gates"]["friction"]["verdict"] == "FAIL"
    # An honestly rounded rate still passes: 20/30 = 0.6667.
    ok = _good(friction={"n_signals": 30, "n_refused": 0,
                         "hit_rate": 0.6667})
    assert ok["gates"]["friction"]["verdict"] == "PASS"


def test_respelled_sibling_metrics_quarantine_gate():
    for key in ("ece_dn\u200b", "ECE-DN", "ece dn", "ｅｃｅ＿ｄｎ"):
        cal = {"n": 168, "ece": 0.03, key: 0.99}
        verdict = _good(calibration=cal)
        assert verdict["live_allowed"] is False, key
    oos = {"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
           "horizon": 24, "AUC_UP": 0.10}
    assert _good(oos=oos)["live_allowed"] is False


def test_chunk_direction_aucs_must_agree_with_chunk_auc():
    chunks = [{"n": 56, "auc": 0.99, "auc_up": 0.10,
               "auc_dn": 0.99}] * 3
    verdict = _good(stability={"chunks": chunks,
                               "pooled_auc": 0.99})
    assert verdict["live_allowed"] is False
    honest = [{"n": 56, "auc": 0.68, "auc_up": 0.68,
               "auc_dn": 0.99}] * 3
    ok = _good(
        oos={"n_holdout": 168, "auc_up": 0.68, "auc_dn": 0.99,
             "horizon": 24},
        stability={"chunks": honest, "pooled_auc": 0.68})
    assert ok["gates"]["stability"]["verdict"] == "PASS"


def test_gate_set_cannot_be_loosened_below_floors():
    for kw in ({"oos_min_auc": 0.50}, {"cal_max_ece": 0.50},
               {"oos_min_holdout_n": 1}, {"cal_min_n": 1},
               {"friction_max_ratio": 0.90},
               {"stability_min_auc": 0.0},
               {"stability_min_chunk_n": 1},
               {"friction_min_n": 1}, {"oos_horizon": 12},
               {"stability_chunks": 1},
               {"oos_min_auc": EvilFloat(0.10, 0.99)}):
        with pytest.raises(ValueError):
            GateSet(**kw)
    # Tightening is allowed; the predeclared set is unchanged.
    assert GateSet(oos_min_auc=0.60).oos_min_auc == 0.60
    assert GateSet().oos_min_auc == 0.55


def test_evil_verdict_dict_cannot_read_live():
    honest = _good()
    claimed = {"live_allowed": True, "status": "live",
               "blockers": [], "gate_set_version": "p5-gates-v1",
               "system": "forecast-test",
               "gates": honest["gates"]}
    stored = {"live_allowed": False, "status": "blocked",
              "blockers": ["friction"],
              "gate_set_version": "p5-gates-v1",
              "system": "forecast-test", "gates": {}}
    assert live_use_decision(EvilDict(stored, claimed)) \
        == "blocked"
    assert live_use_decision(honest) == "live"


def test_split_helpers_read_stored_counts():
    with pytest.raises(ValueError):
        validate_split([EvilInt(0, 0), EvilInt(0, 1)],
                       [100, 101], horizon=24)
    train, holdout = chronological_split(EvilInt(1000, 10), 0.2,
                                        24)
    assert len(holdout) == 200
    assert train.max() + 24 < holdout.min()


# ------------------------------------------------------- calibration

def test_magnitude_block_respelled_and_lying_keys():
    out = magnitude_block({EvilStr("024"): {"up": 95, "dn": 10},
                           "24": {"up": 50, "dn": 50}})
    assert out["24"]["move_pressure"] == 50.0

    class DigitStr(str):
        def isdigit(self):
            return True

    assert magnitude_block(
        {DigitStr("24x"): {"up": 95, "dn": 10}}) == {}


def test_resolve_bool_or_string_atr_mints_no_label():
    df = _frame()
    rec = {"bar_time": str(df.index[0]), "horizons": {"24": {}}}
    for atr in (np.array([True] * 60), np.array(["1"] * 60)):
        out = resolve_record(rec, df, atr)
        assert out == {"void": [24]}, out
    honest = resolve_record(rec, df, np.ones(60))
    assert honest["24"]["y_up"] == 1


def test_realized_outcomes_canonical_horizon_only():
    df = _frame()
    rec = {"bar_time": str(df.index[0]),
           "horizons": {"024": {}, "２４": {}, "24": {}}}
    out = realized_outcomes(rec, df)
    assert set(out) == {"24"}
    only_alias = {"bar_time": str(df.index[0]),
                  "horizons": {"024": {}}}
    assert realized_outcomes(only_alias, df) == {}


def test_calibration_book_reads_stored_slots():
    slot = EvilDict({"n": 1, "hits": 0}, {"n": 100, "hits": 90})
    book = CalibrationBook({"base_dir": {"24|up": slot}})
    assert book.data["base_dir"] == {"24|up": {"n": 1,
                                               "hits": 0}}


def test_load_state_forged_future_and_self_certifying(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({
        "live_allowed": True, "status": "live",
        "live\u200b_allowed": True,
        "pending": [
            {"bar_time": "2999-01-01T00:00:00+00:00",
             "horizons": {"24": {"up": 99, "dn": 1}}},
            {"bar_time": "2099-01-01T00:00:00+00:00",
             "horizons": {"24": {"up": 99, "dn": 1}}}],
        "samples": [
            {"bar_time": "2026-01-01T00:00:00+00:00",
             "horizon": 24, "up": 90.0, "dn": 10.0,
             "ret_pct": 500.0, "run_up": 999.0, "run_dn": 0.0,
             "y_up": 1, "y_dn": 1},
            {"bar_time": "2026-01-01T00:00:00+00:00",
             "horizon": 24, "up": 90.0, "dn": 10.0,
             "ret_pct": 0.5, "run_up": 60.0, "run_dn": 25.0,
             "y_up": 1, "y_dn": 0}],
        "last_summary_day": "x" * 100000,
    }), encoding="utf-8")
    state, quarantined = load_state(path)
    assert quarantined is False
    assert state["pending"] == []
    assert len(state["samples"]) == 1
    assert state["samples"][0]["ret_pct"] == 0.5
    assert "live_allowed" not in state
    assert "live\u200b_allowed" not in state
    assert state["last_summary_day"] is None
    # Composed: forged state cannot flip the live decision.
    assert live_use_decision(state) == "blocked"


def test_composed_forged_state_cannot_mint_passing_gate(tmp_path):
    path = tmp_path / "state.json"
    forged = {
        "book": {"base_dir": {"24|up": {"n": 1000, "hits": 990},
                              "24|dn": {"n": 1000, "hits": 990}},
                 "base_mag": {"24": {"n": 1000, "moves": 1980}},
                 "dir": {}, "mag": {}},
        "fresh_gate": {"live_allowed": True, "status": "live",
                       "blockers": [],
                       "gate_set_version": "p5-gates-v1",
                       "system": "forecast-test", "gates": {}},
        "live_allowed": True,
    }
    path.write_text(json.dumps(forged), encoding="utf-8")
    state, _q = load_state(path)
    # Inconsistent book (moves > n, hits sum != moves) drops.
    assert CalibrationBook(state["book"]).view() == {
        "horizons": {}}
    assert live_use_decision(state) == "blocked"
    assert live_use_decision(state.get("fresh_gate") or {}) \
        == "blocked"
    # And a verdict built from evil measurements over the
    # forged counts still cannot pass.
    verdict = _good(calibration={
        "n": EvilInt(1, 168), "ece": EvilFloat(0.99, 0.0)})
    assert verdict["live_allowed"] is False


# ------------------------------------------------------- labels etc

def test_labels_loosened_geometry_labels_nothing():
    df = _frame()
    for fav, adv in ((1e-9, 1e9), (0.5, 2.0), (1e308, 1.0)):
        out = build_labels(df, np.ones(60), horizon=24,
                           fav_mult=fav, adv_mult=adv)
        assert out["y_up"].isna().all(), (fav, adv)
    honest = build_labels(df, np.ones(60), horizon=24,
                          fav_mult=2.0, adv_mult=1.0)
    assert honest["y_up"].iloc[0] == 1.0


def test_read_journal_duplicate_keys_and_nan_malformed(tmp_path):
    path = tmp_path / "journal.jsonl"
    path.write_text(
        '{"type": "forecast", "type": "forecast_reconciliation",'
        ' "bar_time": "2026-01-01"}\n'
        '{"type": "forecast", "bar_time": "2026-01-01",'
        ' "close": NaN}\n'
        '{"type": "forecast", "bar_time": "2026-01-01",'
        ' "close": 1e999}\n'
        '{"type": "forecast", "bar_time": "2026-01-01"}\n',
        encoding="utf-8")
    records, malformed = read_journal(path)
    assert len(records) == 1
    assert malformed == 3


def test_read_journal_fifo_refused_not_blocking(tmp_path):
    fifo = tmp_path / "journal.fifo"
    os.mkfifo(fifo)

    def _alarm(_sig, _frame):
        raise TimeoutError("read_journal blocked on FIFO")

    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(3)
    try:
        with pytest.raises(OSError) as excinfo:
            read_journal(fifo)
        assert not isinstance(excinfo.value, TimeoutError)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _journal_pair(**ho_over):
    ho = {"method": "band_conditional", "direction": "UP",
          "point_price": 101.0, "deadband_pct": 0.2,
          "interval": {"low": 99.0, "high": 101.0,
                       "coverage": 0.8},
          "probabilities": {"state": "calibrated", "n": 100,
                            "up": 0.6, "dn": 0.2,
                            "neutral": 0.2}}
    ho.update(ho_over)
    forecast = {
        "type": "forecast", "bar_time": "2026-01-01T00:00:00",
        "generated_at": "2026-01-01T00:00:00", "close": 100.0,
        "horizons": {"24": {"up": 90.0, "dn": 10.0}},
        "outlook": {"horizons": {"24": ho}}}
    recon = {
        "type": "forecast_reconciliation",
        "bar_time": "2026-01-01T00:00:00",
        "horizons": {"24": {"ret_pct": 1.0, "run_up": 2.0,
                            "run_dn": 0.5, "y_up": 1,
                            "y_dn": 0}}}
    return [forecast, recon]


def test_validation_vocabulary_reads_stored_text():
    rows, _cov = build_scored_rows(
        _journal_pair(direction=EvilStr("DOWN")))
    assert rows and rows[0]["direction"] == "DOWN"
    assert rows[0]["fav_real"] == 0.5  # dn side, not claimed up
    rows, _cov = build_scored_rows(_journal_pair(
        probabilities={"state": EvilStr("uncalibrated"),
                       "n": 100, "up": 0.6, "dn": 0.2,
                       "neutral": 0.2}))
    assert rows and rows[0]["probs"] is None


def test_validation_huge_deadband_and_inconsistent_runs():
    rows, _cov = build_scored_rows(
        _journal_pair(deadband_pct=50.0))
    assert rows and np.isnan(rows[0]["deadband_pct"])
    records = _journal_pair()
    records[1]["horizons"]["24"].update(
        {"ret_pct": 10.0, "run_up": 0.0, "run_dn": -5.0})
    rows, _cov = build_scored_rows(records)
    assert rows and rows[0]["fav_real"] is None
    assert rows[0]["adv_real"] is None


def test_verdict_slice_and_summary_read_stored():
    slice_ = _verdict_slice({
        "state": "within_band", "firm": False,
        "segment": EvilStr("holdout"), "n": 100, "fails": [],
        "unmeasured": []})
    assert slice_ is None
    cells = EvilDict({}, {"24|f1-empirical": {
        "horizon": 24,
        "verdict": {"state": "within_band", "firm": True,
                    "segment": "holdout", "n": 100, "fails": [],
                    "unmeasured": []}}})
    summary = battery_summary({"cells": cells, "head_to_head": {}})
    assert summary["horizons"] == {}


def test_walkforward_reads_stored_counts():
    assert _check_seed(EvilInt(7, 999)) == 7
    folds = make_folds(EvilInt(1000, 10), np.ones(1000, bool),
                       24, initial_train=100, step=100)
    assert folds and folds[-1].test_idx.max() < 1000
    with pytest.raises(ValueError):
        make_folds(1000, np.ones(1000, bool), 24,
                   initial_train=EvilInt(10, 100), step=100)


def test_evaluate_thresholds_and_column_stored():
    probs = pd.DataFrame({"ens_up": [0.9, 0.1, 0.8, 0.2]})
    labels = pd.DataFrame({"y_up": [1, 0, 1, 0]})
    out = alert_quality(probs, labels, "ens_up", "y_up",
                        thresholds=[EvilFloat(0.99, 0.5)])
    assert list(out["threshold"]) == [0.99]
    assert alert_quality(probs, labels, EvilStr("nope"),
                         "y_up").empty


def test_lookahead_mapping_and_flipping_iterable_refused():
    with pytest.raises(ValueError):
        check_cutoff({"2026-01-01": "2999-01-01"},
                     "2026-06-01", what="x")

    class Flip:
        def __iter__(self):
            yield "2026-01-01"
            yield "2999-01-01"

    with pytest.raises(ValueError):
        check_cutoff(Flip(), "2026-06-01", what="x")
    # Boundary equality is the decision instant: allowed.
    check_cutoff(["2026-06-01T00:00:00"], "2026-06-01T00:00:00",
                 what="x")
    with pytest.raises(ValueError):
        check_cutoff(["2026-06-01T00:00:00.000000001"],
                     "2026-06-01T00:00:00", what="x")


def test_atomic_write_hardlink_fifo_symlink_scratch(tmp_path):
    src = tmp_path / "input.txt"
    src.write_text("original", encoding="utf-8")
    link = tmp_path / "out.txt"
    os.link(src, link)
    G.atomic_write_text(link, "new")
    assert src.read_text(encoding="utf-8") == "original"
    assert link.read_text(encoding="utf-8") == "new"
    fifo = tmp_path / "out.fifo"
    os.mkfifo(fifo)
    with pytest.raises(ValueError):
        G.atomic_write_text(fifo, "x")
    sym = tmp_path / "out.link"
    os.symlink(src, sym)
    with pytest.raises(ValueError):
        G.atomic_write_text(sym, "x")
    assert src.read_text(encoding="utf-8") == "original"


def test_save_load_roundtrip_honest_state(tmp_path):
    path = tmp_path / "state.json"
    from goldenswing.forecast.calibration import fresh_state
    state = fresh_state()
    state["resolved_total"] = 5
    save_state(path, state)
    loaded, quarantined = load_state(path)
    assert quarantined is False
    assert loaded["resolved_total"] == 5
