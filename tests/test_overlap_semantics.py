"""Overlap semantics are one rule, named with its scope.

Checklist/candles-QM spaced by max_hold_bars, validity by
exit bar, candles bias/pullback by fixed 48-bar hold, all
labelled "non-overlap": kept n was not cross-comparable.
Now exit_bar_v1 everywhere (next touch strictly after the
previous kept exit), scope named per output.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


overlap = _load("overlap_semantics")
checklist = _load("qm_checklist_replay")
validity = _load("qm_validity_replay")
candles = _load("candles_replay")

TS = pd.Timestamp("2026-01-01")
# Touch 5 exits early at 7; touch 8 is after that exit but
# inside any max-hold/fixed-hold spacing from touch 5, and
# touch 20 is exactly the previous exit (boundary: dropped).
TRADES = [(0, 4), (5, 7), (8, 20), (20, 25), (21, 22)]


def test_greedy_exit_bar_boundary_and_ties():
    kept = overlap.greedy_exit_bar(
        [(t, e, t) for t, e in TRADES])
    assert kept == [0, 5, 8, 21]
    # Same touch: first wins, rest overlap it.
    assert overlap.greedy_exit_bar(
        [(3, 3, "a"), (3, 9, "b"), (4, 5, "c")]) == ["a", "c"]
    assert overlap.greedy_exit_bar([]) == []
    # Same-touch tie-break is input-order independent.
    a = overlap.greedy_exit_bar(
        [(3, 20, "long"), (3, 4, "short"), (5, 6, "next")])
    b = overlap.greedy_exit_bar(
        [(5, 6, "next"), (3, 4, "short"), (3, 20, "long")])
    assert a == b == ["short", "next"]


def test_greedy_refuses_junk_instead_of_proxy_spacing():
    for bad in ([(0, None, 1)], [(0, -1, 1)], [(True, 2, 1)],
                [(5, 4, 1)], [("0", 4, 1)], [(0, 4)],
                [(0.0, 4, 1)]):
        with pytest.raises(ValueError):
            overlap.greedy_exit_bar(bad)
    with pytest.raises(ValueError):
        overlap.overlap_fields("whatever", "exit_bar_v1")


def test_same_trades_kept_identically_across_scripts():
    rows = [(t, 1.0, TS, e) for t, e in TRADES]
    candle_kept = [r[0] for r in candles.nonoverlap(rows)]
    validity_out = validity.stats(
        [{"touch": t, "exit": e, "r": 1.0, "reason": "target",
          "hold": e - t} for t, e in TRADES], 100)
    assert candle_kept == [0, 5, 8, 21]
    assert validity_out["kept_nonoverlap"] == len(candle_kept)
    assert validity_out["overlap_dropped"] == (
        len(TRADES) - len(candle_kept))
    # Checklist population greedy is the same shared rule.
    assert overlap.greedy_exit_bar(
        [(t, e, t) for t, e in TRADES]) == candle_kept


def test_outputs_name_rule_scope_and_group():
    rows = [(t, 1.0, TS, e) for t, e in TRADES]
    sub = candles.subset_stats(
        rows, candles.nonoverlap(rows), 4, "baseline_qm_kept")
    assert sub["overlap_rule"] == overlap.EXIT_BAR_RULE
    assert sub["overlap_scope"] == "per_subset_bucket"
    assert sub["overlap_comparable_group"] == (
        "exit_bar_v1:per_subset_bucket")
    assert sub["overlap_tie_break"].startswith("same_touch")
    out = validity.stats([], 100)
    assert out["overlap_rule"] == overlap.EXIT_BAR_RULE
    assert out["overlap_scope"] == (
        "population_once_subsets_inherit")
    for basis in (checklist.POPULATION_BASIS,
                  validity.POPULATION_BASIS):
        assert "exit_bar_v1" in basis
        assert "max-hold" not in basis.split("exit_bar_v1")[0] \
            or "stale" in basis
    src = (ROOT / "scripts" / "candles_replay.py").read_text()
    assert "exit_bar_v1" in src
    assert "non-overlap by \"\n               \"max_hold_bars" \
        not in src


def test_candles_row_without_exit_refuses():
    with pytest.raises(ValueError):
        candles.nonoverlap([(0, 1.0, TS)])
    with pytest.raises(ValueError):
        candles.subset_stats(
            [(0, 1.0, TS)], [(0, 1.0, TS)], 1, "x")
    with pytest.raises(ValueError):
        candles.subset_stats(
            [(5, 1.0, TS, 4)], [], 1, "x")


def test_simulate_with_exit_reports_actual_exit():
    n = 80
    o = np.full(n, 4000.0)
    h = np.full(n, 4001.0)
    low = np.full(n, 3999.0)
    c = np.full(n, 4000.0)
    # Target 1.5 ATR above entry hit on bar 3.
    h[3] = 4016.0
    r, exit_bar = candles.simulate_with_exit(
        o, h, low, c, 0, 1, 10.0)
    assert exit_bar == 3
    assert r == pytest.approx(1.5 - 0.024)
    assert candles.simulate(o, h, low, c, 0, 1, 10.0) == r
    # No stop/target: timeout exit at t+HOLD, named as such
    # by the bar itself, not assumed by spacing.
    h[3] = 4001.0
    r2, exit2 = candles.simulate_with_exit(
        o, h, low, c, 0, 1, 10.0)
    assert exit2 == candles.HOLD


def test_pattern_buckets_carry_exit_through():
    aligned, _ag, _ind, acct = candles.pattern_buckets([
        (5, 1.0, TS, 1, [("engulfing", 1)], True, 7),
        (8, 1.0, TS, 1, [("engulfing", 1)], True, 9),
        (9, 1.0, TS, 1, [("engulfing", 1)], True, 3),
    ])
    # Junk exit (before touch) is invalid, never bucketed.
    assert acct["invalid_assignments"] == 1
    rows = aligned["engulfing"]
    assert rows == [(5, 1.0, TS, 7), (8, 1.0, TS, 9)]
    # Touch 8 after exit 7 kept: max-hold spacing dropped it.
    assert len(candles.nonoverlap(rows)) == 2


def test_subset_stats_refuses_non_greedy_kept():
    raw = [(0, 1.0, TS, 20), (5, 1.0, TS, 7),
           (8, 1.0, TS, 9)]
    with pytest.raises(ValueError):
        candles.subset_stats(raw, raw, 3, "baseline_qm_kept")
    out = candles.subset_stats(
        raw, candles.nonoverlap(raw), 1, "baseline_qm_kept")
    assert out["n"] == 1 and out["overlap_dropped"] == 2


def test_legacy_bucket_and_unspaced_stats_named():
    _a, _ag, _i, acct = candles.pattern_buckets([
        (5, 1.0, TS, 1, [("engulfing", 1)], True)])
    assert acct["invalid_touch_rows"] == 1
    assert acct["assignments"] == 0
    out = candles.stats([(0, 1.0, TS)])
    assert out["spacing_basis"] == (
        "unspaced_rows_no_overlap_rule_applied")
