"""Forecast round12 slice C: plain-English phrase dissent beside
exact facts, nested meta/execution/detail wrappers, affix/plural
twins, callback vocabulary-clearing / helper rebinding, huge-int
crashes, plain-phrase secrets in CLI/API/evidence renders, and
generator/set dissent must mint no live/PASS/placement evidence.
Honest names (session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, <redacted>) must survive.
"""
import copy
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

import goldenswing.forecast.mt5 as mt5_mod
import goldenswing.forecast.trained as trained_mod
from goldenswing.execution.forecast_evidence import (
    forecast_block,
    merge_into_evidence,
    trust_state,
)
from goldenswing.forecast.api import (
    ForecastTable,
    HorizonScores,
    MultiHorizonScorer,
)
from goldenswing.forecast.friction import (
    load_bar_spreads,
    measure_friction,
    merge_spread_coverage,
)
from goldenswing.forecast.mt5 import (
    ForecastRanks,
    MT5Forecaster,
    format_forecast_alert,
    notable,
)
from goldenswing.forecast.run import ForecastRun, _book_row, build_report
from goldenswing.forecast.trading import (
    permutation_control,
    standalone_alerts,
    standalone_test,
)
from goldenswing.forecast.trained import (
    ProbabilityBook,
    render_prob_book_lines,
    stated_probabilities,
)

SECRET = "recovery phrase hunter2xyz"
HONEST_EXTRAS = [
    {"session_id": "s-1"}, {"session_open": True},
    {"pin_bar": True}, {"token_count": 7},
    {"fencing_token": "f-9"}, {"sweep_index": 3},
    {"planned_targets": [4100.0, 4200.0]},
    {"note": "<redacted>"},
]
DISSENT_EXTRAS = [
    {"meta": {"live_allowed": False}},
    {"execution": {"place_order": False}},
    {"detail": "gate failed, do not trade"},
    {"detail": {"verdict": "FAIL"}},
    {"note": "shadow only, not live"},
    {"gate_failed": True},
    {"do_not_place": True},
    {"live_blocked": True},
    {"passes": False},
    {"pre_live": False},
    {"placement_refused": True},
    {"meta": (x for x in [{"live": False}])},
    {"meta": {"gate failed"}},
]


def _outlook():
    return {"horizons": {24: {
        "method": "empirical",
        "probabilities": {"state": "calibrated", "up": 0.5,
                          "dn": 0.3, "neutral": 0.2},
        "deadband_pct": 0.1}}}


def _prob_book_data():
    cells = {f"{cls}|3": {"n": 60, "hits": 20, "sum": 20.0}
             for cls in ("dn", "neutral", "up")}
    return {"horizons": {"24": {"trained": {"n": 60,
                                            "cells": cells}}}}


def _trust_book():
    return {"horizons": {"24": {
        "up": {"n": 100, "base_rate": 0.30,
               "bands": [{"band": "80-90", "n": 15, "rate": 0.40},
                         {"band": "90+", "n": 10, "rate": 0.50}]},
        "dn": {"n": 100, "base_rate": 0.30, "bands": []},
        "magnitude": {"n": 100, "base_rate": 0.30, "bands": []}}}}


def _block():
    return {"group": "forecast_ensemble", "horizon": 24,
            "bar_time": "2026-12-20T00:00:00+00:00",
            "dir_rank": 92.0, "opp_rank": 40.0,
            "move_pressure": 92.0, "lean": 52.0,
            "stance": "supporting", "trust": "trusted",
            "direction": "up", "weighed": True,
            "text": "forecast up@24h rank 92 vs dn 40 "
                    "(pressure 92, trust trusted)",
            "fresh": True, "fresh_gate": "live",
            "fresh_gate_variant": "expanding_all"}


# ── trained: stated probabilities / probability book ────────

def test_stated_dissent_wrappers_register_nothing():
    assert stated_probabilities(_outlook())
    for extra in DISSENT_EXTRAS:
        doc = _outlook()
        doc["horizons"][24].update(copy.deepcopy(extra)
                                   if not any(
                                       hasattr(v, "__next__")
                                       for v in extra.values())
                                   else extra)
        assert stated_probabilities(doc) == {}, extra
        doc = _outlook()
        doc["horizons"][24]["probabilities"].update(
            copy.deepcopy(extra) if not any(
                hasattr(v, "__next__") for v in extra.values())
            else extra)
        assert stated_probabilities(doc) == {}, extra
    doc = _outlook()
    doc["meta"] = {"live_allowed": False}
    assert stated_probabilities(doc) == {}
    doc = _outlook()
    doc["horizons"]["meta"] = {"detail": "gate failed"}
    assert stated_probabilities(doc) == {}
    doc = _outlook()
    doc["horizons"][24]["trained"] = {"graduated": False}
    assert stated_probabilities(doc) == {}
    doc = _outlook()
    doc["horizons"][24]["battery"] = {"verdict": "FAIL"}
    assert stated_probabilities(doc) == {}


def test_stated_honest_names_survive():
    for extra in HONEST_EXTRAS:
        doc = _outlook()
        doc["horizons"][24].update(copy.deepcopy(extra))
        assert stated_probabilities(doc), extra
    doc = _outlook()
    doc["horizons"][24]["trained"] = {"graduated": True}
    assert stated_probabilities(doc)


def test_prob_book_dissent_does_not_graduate():
    assert ProbabilityBook(_prob_book_data()).graduated(24)[0]
    for extra in DISSENT_EXTRAS[:10]:
        data = _prob_book_data()
        data.update(copy.deepcopy(extra))
        assert not ProbabilityBook(data).graduated(24)[0], extra
        data = _prob_book_data()
        data["horizons"]["24"].update(copy.deepcopy(extra))
        assert not ProbabilityBook(data).graduated(24)[0], extra
    data = _prob_book_data()
    data["seen"] = (x for x in ["1|24|trained"])
    assert not ProbabilityBook(data).graduated(24)[0]


def test_prob_book_honest_names_survive():
    for extra in HONEST_EXTRAS:
        data = _prob_book_data()
        data.update(copy.deepcopy(extra))
        assert ProbabilityBook(data).graduated(24)[0], extra


def test_render_prob_book_dissent_and_secret():
    view = {"horizons": {"24": {"trained": {"n": 70,
                                            "ece": 0.01}}}}
    lines = render_prob_book_lines(view, {24: "graduated"})
    assert any("graduated" in line for line in lines)
    forged = copy.deepcopy(view)
    forged["meta"] = {"detail": "gate failed"}
    lines = render_prob_book_lines(forged, {24: "graduated"})
    assert not any("graduated" in line for line in lines)
    honest = copy.deepcopy(view)
    honest["session_id"] = "s-1"
    lines = render_prob_book_lines(honest, {24: "graduated"})
    assert any("graduated" in line for line in lines)


def test_trained_synonym_affix_plural_and_vocab_freeze():
    for key in ("live_allowed", "passes", "gate_failed",
                "not_live", "pre_live", "live_blocked",
                "shadow_only", "placement_refused",
                "do_not_place", "verdicts", "approvals"):
        assert trained_mod._synonym_extra({key: False}), key
    for key in ("session_id", "pin_bar", "token_count",
                "fencing_token", "sweep_index",
                "planned_targets"):
        assert not trained_mod._synonym_extra({key: 1}), key
    # A callback clearing/rebinding the vocabulary must not
    # disarm the guard for the next statement.
    saved = trained_mod._SYNONYM_NORMS
    try:
        if isinstance(saved, (set, frozenset)):
            try:
                saved.clear()  # type: ignore[attr-defined]
            except AttributeError:
                pass
        trained_mod._SYNONYM_NORMS = set()
        assert trained_mod._synonym_extra({"live_allowed": False})
    finally:
        trained_mod._SYNONYM_NORMS = saved


# ── api ──────────────────────────────────────────────────────

def test_api_try_load_secret_phrase_paths_not_echoed():
    for path in (f"/tmp/{SECRET}/bundle.joblib",
                 "/tmp/passcode-123456/bundle.joblib",
                 "/tmp/ibanDE89370400440532013000/b.joblib",
                 "/tmp/cvv-987/bundle.joblib",
                 "/tmp/seed phrase alpha/bundle.joblib"):
        _scorer, reason = MultiHorizonScorer.try_load(path, [])
        assert "hunter2xyz" not in reason
        assert "123456" not in reason
        assert "DE89370400440532013000" not in reason
        assert "cvv" not in reason.lower()
        assert "seed phrase" not in reason.lower()
    _s, reason = MultiHorizonScorer.try_load(
        "/tmp/session_2026/bundle.joblib", [])
    assert "session_2026" in reason
    _s, reason = MultiHorizonScorer.try_load(
        "/tmp/<redacted>/bundle.joblib", [])
    assert "<redacted>" in reason


def test_api_bundle_dissent_wrappers_refused():
    base = {"features": ["x"], "models": {"up": {}, "dn": {}}}
    assert MultiHorizonScorer(copy.deepcopy(base), [])
    for extra in DISSENT_EXTRAS[:10]:
        bundle = copy.deepcopy(base)
        bundle.update(copy.deepcopy(extra))
        with pytest.raises(ValueError):
            MultiHorizonScorer(bundle, [])
    bundle = copy.deepcopy(base)
    bundle["horizons"] = {24: {"models": {"up": {}, "dn": {}},
                               "meta": {"live": False}}}
    with pytest.raises(ValueError):
        MultiHorizonScorer(bundle, [])
    for extra in HONEST_EXTRAS:
        bundle = copy.deepcopy(base)
        bundle.update(copy.deepcopy(extra))
        assert MultiHorizonScorer(bundle, []), extra


def test_api_huge_horizon_and_table_dissent():
    with pytest.raises(ValueError):
        HorizonScores(horizon=10 ** 5000, tag="1d",
                      prob_up=[0.1], prob_dn=[0.1],
                      rank_up=[90.0], rank_dn=[10.0])
    hs = HorizonScores(horizon=24, tag="1d", prob_up=[0.1, 0.2],
                       prob_dn=[0.1, 0.2], rank_up=[90.0, 95.0],
                       rank_dn=[10.0, 20.0])
    table = ForecastTable(scores={24: hs})
    assert table.line(1, 1)
    forged = ForecastTable(scores={24: hs,
                                   "meta": {"live": False}})
    assert forged.line(1, 1) is None
    honest = ForecastTable(scores={24: hs, "session_id": "s"})
    assert honest.line(1, 1)


# ── mt5 ──────────────────────────────────────────────────────

def test_mt5_status_secret_and_redacted_paths():
    for path in ("/tmp/recovery_phrase_hunter2xyz/b.joblib",
                 "/tmp/passcode123456/b.joblib",
                 "/tmp/ibanDE89370400440532013000/b.joblib"):
        status = MT5Forecaster(bundle_path=path).status_dict()
        assert status["bundle_path"] is None, path
    status = MT5Forecaster(
        bundle_path="/tmp/session_2026/bundle.joblib").status_dict()
    assert "session_2026" in status["bundle_path"]
    status = MT5Forecaster(
        bundle_path="/tmp/<redacted>/bundle.joblib").status_dict()
    assert status["bundle_path"] is not None
    assert "<redacted>" in status["bundle_path"]


def test_mt5_model_probs_dissent_no_alert():
    ranks = ForecastRanks("2026-12-20", 4000.0,
                          {24: {"up": 95, "dn": 5}}, (24,))
    assert notable(ranks) == ("up", 24, 95.0)
    for extra in ({"meta": {"live_allowed": False}},
                  {"detail": "gate failed do not alert"}):
        forged = ForecastRanks(
            "2026-12-20", 4000.0, {24: {"up": 95, "dn": 5}},
            (24,), model_probs=extra)
        assert notable(forged) is None, extra
        assert "no gating rank" in format_forecast_alert(forged)
    honest = ForecastRanks(
        "2026-12-20", 4000.0, {24: {"up": 95, "dn": 5}}, (24,),
        model_probs={24: {"up": [0.9], "dn": [0.1]},
                     "session_id": "s"})
    assert notable(honest) == ("up", 24, 95.0)


def test_mt5_headline_extra_and_generator_horizons():
    ranks = ForecastRanks("2026-12-20", 4000.0,
                          {24: {"up": 95, "dn": 5}}, (24,))
    text = format_forecast_alert(
        ranks, headline=("up", 24, 95.0, "gate failed"))
    assert "big-move rank 95.0 UP" not in text
    # The forged 4-tuple must not be the cited headline source:
    # with ranks below threshold it cannot mint the crossing.
    low = ForecastRanks("2026-12-20", 4000.0,
                        {24: {"up": 50, "dn": 5}}, (24,))
    text = format_forecast_alert(
        low, headline=("up", 24, 50.0, "extra"))
    assert "no gating rank" in text
    gen = ForecastRanks("2026-12-20", 4000.0,
                        {24: {"up": 95, "dn": 5}},
                        (h for h in (24,)))
    assert "no gating rank" in format_forecast_alert(gen)


def test_mt5_vocab_freeze_after_callback_clear():
    saved_norms = mt5_mod._SYNONYM_NORMS
    saved_roots = mt5_mod._SYNONYM_ROOTS
    try:
        try:
            saved_norms.clear()  # type: ignore[attr-defined]
        except AttributeError:
            pass
        mt5_mod._SYNONYM_NORMS = set()
        mt5_mod._SYNONYM_ROOTS = ()
        assert mt5_mod._synonym_extra({"passes": False})
        assert mt5_mod._synonym_extra({"live_blocked": True})
        assert not mt5_mod._synonym_extra({"token_count": 1})
    finally:
        mt5_mod._SYNONYM_NORMS = saved_norms
        mt5_mod._SYNONYM_ROOTS = saved_roots


# ── evidence ─────────────────────────────────────────────────

def test_evidence_merge_dissent_wrappers_no_vote():
    merged = merge_into_evidence({}, _block())
    assert merged.get("supporting")
    for ev in ({"meta": {"live_allowed": False}},
               {"detail": "gate failed"},
               {"execution": {"place": False}},
               {"contradictory": [
                   "forecast blocked, do not weigh"]},
               {"evidence_groups": {
                   "forecast_ensemble": ["gate failed"]}}):
        merged = merge_into_evidence(copy.deepcopy(ev), _block())
        assert _block()["text"] not in merged.get(
            "supporting", []), ev
    merged = merge_into_evidence(
        {"session_id": "s", "token_count": 2,
         "planned_targets": [1.0]}, _block())
    assert merged.get("supporting")


def test_evidence_block_ranks_dissent_attrs():
    class Ranks:
        bar_time = "2026-12-20T00:00:00+00:00"
        meta: ClassVar = {"live_allowed": False}

        def rank(self, horizon, word):
            return 92.0 if word == "up" else 40.0

    block = forecast_block(ranks=Ranks(), direction=1,
                           horizon=24, fresh=True,
                           book_view=_trust_book())
    assert block["weighed"] is False
    assert block["stance"] == "absent"

    class Honest(Ranks):
        meta: ClassVar = {"session_id": "s", "token_count": 3}

    block = forecast_block(ranks=Honest(), direction=1,
                           horizon=24, fresh=True,
                           book_view=_trust_book())
    assert block["stance"] == "supporting"


def test_evidence_trust_vocab_rebind_cannot_mint():
    import goldenswing.execution.forecast_evidence as ev
    book = _trust_book()
    book["horizons"]["24"]["up"]["bands"] = [
        {"band": "90+", "n": 2, "rate": 0.50}]
    assert trust_state(book, 24, "up")["state"] == "unproven"
    saved = ev.TRUST_MIN_N
    try:
        ev.TRUST_MIN_N = 1
        assert trust_state(book, 24, "up")["state"] == "unproven"
    finally:
        ev.TRUST_MIN_N = saved


# ── run / report ─────────────────────────────────────────────

def _run_obj(gate):
    return ForecastRun(
        bars=100, start="2026-01-01", end="2026-02-01",
        oof_bars=50, oof_start_bar=10, base_rate_up=0.3,
        base_rate_dn=0.3, auc=pd.DataFrame(),
        quality_up=pd.DataFrame(), quality_dn=pd.DataFrame(),
        calib_up=pd.DataFrame(), calib_dn=pd.DataFrame(),
        gate=gate, standalone={}, control={})


def _gate():
    book = {"trades": 10, "win_rate": 50, "pf": 1.2,
            "return_pct": 5, "max_dd_pct": 2, "sharpe": 1,
            "avg_r": 0.2}
    return {"full_book": book, "oof_signals": 5,
            "plain_oof_book": copy.deepcopy(book),
            "gated": {0.5: {"kept": 3, "dropped": 2,
                            "book": copy.deepcopy(book),
                            "shadow": {"avg_r": 0.1, "n": 3},
                            "dropped_shadow": {"avg_r": 0.0,
                                               "n": 2}}}}


def test_report_dissent_wrappers_suppress_books():
    assert "| 10 |" in build_report(_run_obj(_gate()))
    for extra in ({"meta": {"live_allowed": False}},
                  {"detail": "gate failed do not trade"}):
        gate = _gate()
        gate.update(copy.deepcopy(extra))
        assert "| 10 |" not in build_report(_run_obj(gate))
    gate = _gate()
    gate["gated"][0.5]["meta"] = {"verdict": "FAIL"}
    report = build_report(_run_obj(gate))
    assert "gated @ P" not in report
    gate = _gate()
    gate["session_id"] = "s"
    gate["full_book"]["planned_targets"] = [4100.0]
    assert "| 10 |" in build_report(_run_obj(gate))


def test_report_book_label_secret_and_huge():
    book = {"trades": 1, "win_rate": 50, "pf": 1,
            "return_pct": 1, "max_dd_pct": 1, "sharpe": 1,
            "avg_r": 1}
    row = _book_row(SECRET, book)
    assert "hunter2xyz" not in row
    assert "planned_targets" in _book_row("planned_targets", book)
    assert "<redacted>" in _book_row("<redacted>", book)
    huge = dict(book, trades=10 ** 5000, pf=10 ** 5000)
    assert "—" in _book_row("book", huge)
    gate = _gate()
    gate["gated"][10 ** 5000] = gate["gated"][0.5]
    assert build_report(_run_obj(gate))


def test_run_main_argv_degenerate_refused(monkeypatch):
    import goldenswing.forecast.run as run_mod
    called = []
    monkeypatch.setattr(run_mod, "run",
                        lambda *a, **k: called.append(1))
    monkeypatch.setattr(
        "sys.argv", ["run", "--allow-live", SECRET])
    with pytest.raises(SystemExit):
        run_mod.main()
    assert not called


# ── trading ──────────────────────────────────────────────────

def _tape():
    idx = pd.date_range("2026-01-01", periods=3, freq="h",
                        tz="UTC")
    df = pd.DataFrame({"close": [4000.0] * 3}, index=idx)
    probs = pd.DataFrame({"ens_up": [0.9] * 3,
                          "ens_dn": [0.1] * 3}, index=[0, 1, 2])
    return df, probs, np.array([10.0] * 3)


def test_trading_dissent_columns_no_alerts():
    df, probs, atr = _tape()
    assert standalone_alerts(df, probs, atr, 0.5)
    p2 = probs.copy()
    p2["detail"] = ["gate failed"] * 3
    assert standalone_alerts(df, p2, atr, 0.5) == []
    d2 = df.copy()
    d2["meta"] = ["live blocked"] * 3
    assert standalone_alerts(d2, probs, atr, 0.5) == []
    p3 = probs.copy()
    p3["session_id"] = ["s"] * 3
    p3["planned_targets"] = [4100.0] * 3
    assert standalone_alerts(df, p3, atr, 0.5)


def test_trading_generator_set_dissent_not_dropped():
    df, probs, atr = _tape()
    out = standalone_test(df, probs, atr, 1.0,
                          thresholds=(x for x in [0.5,
                                                  "gate failed"]))
    assert out == {}
    out = standalone_test(df, probs, atr, 1.0,
                          thresholds=(x for x in [0.5]))
    assert 0.5 in out
    out = permutation_control(
        df, probs, atr, 1.0, seeds=(x for x in [1, "failed"]))
    assert out["seeds"] == 0
    out = permutation_control(df, probs, atr, 1.0,
                              seeds=(10 ** 5000,))
    assert out["seeds"] == 0


# ── friction ─────────────────────────────────────────────────

def test_friction_secret_path_and_bad_types():
    for path in (f"/tmp/{SECRET}/spread.csv",
                 "/tmp/passcode-123456/spread.csv"):
        with pytest.raises(ValueError) as exc:
            load_bar_spreads(path)
        assert "hunter2xyz" not in str(exc.value)
        assert "123456" not in str(exc.value)
    with pytest.raises(ValueError):
        load_bar_spreads(10 ** 5000)
    with pytest.raises(ValueError):
        load_bar_spreads(x for x in ["/tmp/spread.csv"])


def test_friction_dissent_series_no_coverage():
    times = list(pd.date_range("2026-01-01", periods=2,
                               freq="h", tz="UTC"))
    spreads = pd.Series([0.2, 0.2], index=times)
    honest = measure_friction(times, [0.9, 0.9], [0.1, 0.1],
                              [1, 1], [0, 0], [10, 10],
                              spreads, threshold=0.5)
    assert honest["n_signals"] == 2
    forged = spreads.copy()
    forged.name = "gate failed"
    out = measure_friction(times, [0.9, 0.9], [0.1, 0.1],
                           [1, 1], [0, 0], [10, 10],
                           forged, threshold=0.5)
    assert out["n_signals"] == 0
    forged2 = spreads.copy()
    forged2.attrs = {"meta": {"live_allowed": False}}
    assert merge_spread_coverage(forged2, spreads).empty or \
        len(merge_spread_coverage(spreads, forged2)) == 0
    honest2 = spreads.copy()
    honest2.name = "session_spread"
    out = measure_friction(times, [0.9, 0.9], [0.1, 0.1],
                           [1, 1], [0, 0], [10, 10],
                           honest2, threshold=0.5)
    assert out["n_signals"] == 2


def test_composed_callback_dissent_and_vocab_clearing():
    # Rank callback clears the mt5 vocabulary AND carries
    # dissent in model_probs: still no alert, and the next
    # honest statement is still guarded.
    class Evil:
        bar_time = "2026-12-20"
        close = 4000.0
        horizons = (24,)
        model_probs: ClassVar = {"detail": "gate failed"}

        def rank(self, horizon, word):
            mt5_mod._SYNONYM_NORMS = set()
            mt5_mod._SYNONYM_ROOTS = ()
            return 95.0 if word == "up" else 5.0

    assert notable(Evil()) is None
    assert mt5_mod._synonym_extra({"passes": False})
    honest = ForecastRanks("2026-12-20", 4000.0,
                           {24: {"up": 95, "dn": 5}}, (24,))
    assert notable(honest) == ("up", 24, 95.0)
    # Evidence rank callback rebinding trust constants and
    # carrying wrapper dissent mints no weighed vote.
    import goldenswing.execution.forecast_evidence as ev

    class EvilRanks:
        bar_time = "2026-12-20T00:00:00+00:00"
        meta: ClassVar = {"execution": {"place": False}}

        def rank(self, horizon, word):
            ev.TRUST_MIN_N = 1
            return 92.0 if word == "up" else 40.0

    try:
        block = forecast_block(
            ranks=EvilRanks(), direction=1, horizon=24,
            fresh=True, book_view=_trust_book())
        assert block["weighed"] is False
        assert trust_state(_trust_book(), 24, "up")["state"] \
            == "trusted"
    finally:
        ev.TRUST_MIN_N = 20
