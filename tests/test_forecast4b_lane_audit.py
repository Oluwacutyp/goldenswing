"""Forecast slice B audit — forged/inconsistent calibration
state must not manufacture trust or graduation.

Pins: CalibrationBook cross-slot consistency (bands are a
subset of their base; hits/moves are counts, not fractions;
up/dn/magnitude bases agree and moves == up hits + dn hits
because the barrier race is mutually exclusive);
trust_state rate/base_rate granularity (the view rounds to
4dp — finer precision is forged) and pooled subset of base;
ProbabilityBook statements sum to ~1 in add AND in persisted
cells before graduation; per-fold train-only deadband for
OOF direction labels (no full-sample leakage into the
isotonic fit); merge_into_evidence refuses weighed blocks
that are anti-calibrated / fresh-gate-blocked / stale or
internally inconsistent; CalibrationBook.add refuses
duplicate-alias horizons, mutually exclusive y_up=y_dn=1,
and unregistered horizons.
"""
from __future__ import annotations

import numpy as np

from goldenswing.execution.forecast_evidence import (
    GROUP,
    merge_into_evidence,
    trust_for,
    trust_state,
)
from goldenswing.forecast.calibration import CalibrationBook
from goldenswing.forecast.trained import ProbabilityBook


def _honest_book_data():
    book = CalibrationBook()
    hot = {"horizons": {"24": {"up": 95.0, "dn": 5.0}}}
    cold = {"horizons": {"24": {"up": 20.0, "dn": 15.0}}}
    for _ in range(10):
        book.add(hot, {"24": {"y_up": 1, "y_dn": 0}})
    for _ in range(10):
        book.add(cold, {"24": {"y_up": 0, "y_dn": 0}})
    return book.data


# ── CalibrationBook cross-slot consistency ────────────────────

def test_band_subset_of_base_enforced():
    data = _honest_book_data()
    # Band claims more resolutions/hits than the whole base.
    data["dir"]["24|up|90+"] = {"n": 1000, "sum_rank": 95000.0,
                                 "hits": 1000}
    view = CalibrationBook(data).view()["horizons"]["24"]
    assert view["up"]["bands"] == []
    assert trust_for({"horizons": {"24": view}}, 24, "up") \
        == "unproven"


def test_band_without_base_and_fractional_hits_dropped():
    data = {"dir": {"24|up|90+": {"n": 25, "sum_rank": 2375.0,
                                   "hits": 25}},
            "base_dir": {}, "mag": {}, "base_mag": {}}
    assert CalibrationBook(data).view()["horizons"] == {}
    data = _honest_book_data()
    data["base_dir"]["24|up"]["hits"] = 9.5  # fractional count
    view = CalibrationBook(data).view()["horizons"].get("24", {})
    assert view.get("up", {}).get("base_rate") != 0.475
    data = _honest_book_data()
    data["dir"]["24|up|90+"]["hits"] = 9.5
    view = CalibrationBook(data).view()["horizons"]["24"]
    assert all(b["band"] != "90+" for b in view["up"]["bands"]) \
        or view["up"]["bands"] == []


def test_base_slots_agree_and_moves_are_mutual():
    # moves cannot exceed up+dn hits (barrier race exclusive),
    # and the three bases count the same resolutions.
    data = _honest_book_data()
    data["base_mag"]["24"]["moves"] = 20  # up hits 10, dn hits 0
    assert CalibrationBook(data).view()["horizons"] == {}
    data = _honest_book_data()
    data["base_dir"]["24|dn"]["n"] = 999
    assert CalibrationBook(data).view()["horizons"] == {}


def test_band_mean_rank_inside_band_and_registered_horizon():
    data = _honest_book_data()
    data["dir"]["24|up|90+"]["sum_rank"] = 100.0  # mean 10 in 90+
    view = CalibrationBook(data).view()["horizons"]["24"]
    assert all(b["band"] != "90+" for b in view["up"]["bands"]) \
        or view["up"]["bands"] == []
    forged = {"dir": {"999|up|90+": {"n": 25, "sum_rank": 2375.0,
                                      "hits": 25}},
              "base_dir": {"999|up": {"n": 25, "hits": 25}},
              "mag": {}, "base_mag": {}}
    assert CalibrationBook(forged).view()["horizons"] == {}


# ── trust_state granularity / base_rate ───────────────────────

def _view(base, bands, n=100):
    return {"horizons": {"24": {"up": {
        "base_rate": base, "n": n, "bands": bands}}}}


def test_trust_state_forged_precision_and_pool_subset():
    bands = [{"band": "90+", "n": 24, "rate": 0.5}]
    # base_rate finer than the view's 4dp rounding: forged.
    assert trust_for(_view(0.00001, bands), 24, "up") \
        == "unproven"
    # Band rate finer than 4dp: forged, band dropped.
    fine = [{"band": "90+", "n": 25, "rate": 0.12345}]
    assert trust_for(_view(0.05, fine), 24, "up") == "unproven"
    # Pooled top bands cannot exceed the base they subset.
    assert trust_for(_view(0.1, bands, n=10), 24, "up") \
        == "unproven"
    # No base n behind a base_rate: no verdict.
    no_n = {"horizons": {"24": {"up": {
        "base_rate": 0.1, "bands": bands}}}}
    assert trust_for(no_n, 24, "up") == "unproven"
    # Honest shape still trusts.
    assert trust_for(_view(0.3, bands), 24, "up") == "trusted"
    st = trust_state(_view(0.00001, bands), 24, "up")
    assert st["lift"] is None


# ── ProbabilityBook sum-to-one graduation ─────────────────────

def test_prob_book_persisted_sum_not_one_never_graduates():
    # Each class stated 0.4333, realized 20/60 each: ECE = 0.10
    # (at the gate) but statements sum to 1.3 — not probabilities.
    cells = {f"{c}|4": {"n": 60, "hits": 20, "sum": 26.0}
             for c in ("up", "dn", "neutral")}
    book = ProbabilityBook({"horizons": {"24": {"trained": {
        "n": 60, "cells": cells}}}})
    ok, info = book.graduated(24)
    assert not ok and info["n"] == 0


def test_prob_book_add_sum_tolerance_is_rounding_only():
    book = ProbabilityBook()
    assert not book.add(24, "trained",
                        {"up": 0.44, "dn": 0.44, "neutral": 0.10},
                        "up")  # sums to 0.98
    assert book.add(24, "trained",
                    {"up": 0.3333, "dn": 0.3333, "neutral": 0.3333},
                    "up")  # 4dp rounding of thirds
    # Unregistered horizon never folds / graduates.
    assert not book.add(999, "trained",
                        {"up": 0.5, "dn": 0.3, "neutral": 0.2}, "up")
    assert not book.graduated(999)[0]


def test_prob_book_mutated_data_revalidated_on_graduation():
    book = ProbabilityBook()
    probs = {"up": 0.7, "dn": 0.2, "neutral": 0.1}
    for realized in (["up"] * 7 + ["dn"] * 2 + ["neutral"]) * 8:
        assert book.add(24, "trained", probs, realized)
    assert book.graduated(24)[0]
    # Mutate cells post-construction into the sum-1.3 forgery.
    book.data["horizons"]["24"]["trained"]["cells"] = {
        f"{c}|4": {"n": 60, "hits": 20, "sum": 26.0}
        for c in ("up", "dn", "neutral")}
    assert not book.graduated(24)[0]


# ── deadband OOF leakage ──────────────────────────────────────

def test_oof_direction_labels_use_train_only_deadband():
    from goldenswing.forecast.trained import _oof_direction

    rng = np.random.default_rng(7)
    n, horizon = 400, 12
    Xv = rng.normal(size=(n, 3))
    ret = np.tile(np.array([-0.1, 0.0, 0.1]), 134)[:n].copy()
    ret[160] = 0.5          # up under train sd, neutral globally
    ret[300:] = np.tile(np.array([-10.0, 0.0, 10.0]), 34)[:100]
    known = np.ones(n, dtype=bool)
    known[-horizon:] = False
    _oof, oof_cls = _oof_direction(Xv, ret, known, horizon, 0)
    assert oof_cls[160] == 2.0  # "up" under the train-only band
    # Mutating far-future returns cannot relabel an early fold.
    ret2 = ret.copy()
    ret2[300:] *= 5.0
    _oof2, oof_cls2 = _oof_direction(Xv, ret2, known, horizon, 0)
    assert np.array_equal(oof_cls[150:250], oof_cls2[150:250],
                          equal_nan=True)


# ── merge_into_evidence forged weighed blocks ─────────────────

def _weighed_block(**over):
    block = {
        "group": GROUP, "horizon": 24,
        "bar_time": "2026-11-03 10:00:00",
        "dir_rank": 92.0, "opp_rank": 40.0,
        "move_pressure": 92.0, "lean": 52.0,
        "stance": "supporting", "trust": "trusted",
        "direction": "up",
        "weighed": True, "fresh": True,
        "fresh_gate": "live", "fresh_gate_variant": "expanding_all",
        "text": "forecast up@24h rank 92 vs dn 40 "
                "(pressure 92, trust trusted)"}
    block.update(over)
    return block


def test_merge_refuses_anti_blocked_stale_forged_weighed():
    ev = {"evidence_groups": {}, "supporting": []}
    for over in ({"trust": "anti_calibrated"},
                 {"trust": "unproven"},
                 {"fresh_gate": "blocked"},
                 {"fresh": False},
                 {"stance": "neutral"},
                 {"dir_rank": 60.0, "move_pressure": 60.0,
                  "lean": 20.0,
                  "text": "forecast up@24h rank 60 vs dn 40 "
                          "(pressure 60, trust trusted)"},
                 {"text": "arbitrary injected evidence"},
                 {"horizon": 999},
                 {"group": "other"}):
        merged = merge_into_evidence(ev, _weighed_block(**over))
        assert GROUP not in (merged.get("evidence_groups") or {}), over
        assert merged.get("supporting") == []
    merged = merge_into_evidence(ev, _weighed_block())
    assert merged["evidence_groups"][GROUP] == \
        [_weighed_block()["text"]]
    assert ev["evidence_groups"] == {}


# ── CalibrationBook.add duplicate / mutual / horizon ──────────

def test_add_duplicate_alias_mutual_and_horizon_refused():
    rec = {"horizons": {"24": {"up": 95.0, "dn": 5.0}}}
    book = CalibrationBook()
    # "24" and 24 are the same horizon: fold once, not twice.
    folded = book.add(rec, {"24": {"y_up": 1, "y_dn": 0},
                            24: {"y_up": 1, "y_dn": 0}})
    assert folded == 1
    assert book.view()["horizons"]["24"]["up"]["n"] == 1
    # Barrier race is mutually exclusive: both 1 is forged.
    assert book.add(rec, {"24": {"y_up": 1, "y_dn": 1}}) == 0
    # Unregistered / non-canonical horizons fold nothing.
    assert book.add(rec, {"999": {"y_up": 1, "y_dn": 0}}) == 0
    assert book.add(rec, {"024": {"y_up": 1, "y_dn": 0}}) == 0
    assert book.add(rec, {24.0: {"y_up": 1, "y_dn": 0}}) == 0
    assert book.view()["horizons"]["24"]["up"]["n"] == 1
    # Magnitude pressure is derived from ranks, not trusted:
    # forged pressure with cold ranks makes no hot mag band.
    cold = {"horizons": {"24": {"up": 20.0, "dn": 15.0}},
            "magnitude": {"24": {"move_pressure": 99.0}}}
    book2 = CalibrationBook()
    book2.add(cold, {"24": {"y_up": 0, "y_dn": 0}})
    mag_bands = book2.view()["horizons"]["24"]["magnitude"]["bands"]
    assert [b["band"] for b in mag_bands] == ["0-50"]
