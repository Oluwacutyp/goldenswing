"""perf21a — hot-path fast paths are byte-identical.

Sinks profiled on c413905: playbook check_context
snapshotted/restored every MarketState per candidate
(sweep_reversal 34.8s/2k H1), QM re-judged every alive
setup through validity per bar (17.7s/10k M5), reader
snapshots re-judged every structure through
_plain_evidence+_exact_evidence+_near_close (5.0s/4k H1),
candle taxonomy built sliced arrays per bar.  The fast
paths (exact-MarketState id-tuple snapshot, secret-free
memo, clamped-weight cache, unique-name merge, exact
evidence verdict, scalar candle window, sliding eqraid
swings) must never change a verdict: mutations still
detect+restore, respelled/secret dress still refuses,
junk evidence still reads absent.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from goldenswing.execution.validity import (
    Evidence,
    EvidenceWeights,
    ValidityState,
    _secret_free,
    rejudge,
)
from goldenswing.live.candle_taxonomy import patterns_at
from goldenswing.playbooks.base import (
    _states_changed_restore,
    _states_snapshot,
)
from goldenswing.playbooks.hierarchy import _F, eqraid_setups
from goldenswing.reader.state import (
    FairValueGap,
    LiquidityPool,
    MarketState,
    SwingPoint,
    _evidence_list,
)


def _state(**over):
    kw = {"index": 50, "timestamp": None, "close": 3700.0,
          "atr": 2.0, "trend": "up", "bias": 1}
    kw.update(over)
    return MarketState(**kw)


# ---- states snapshot/restore -------------------------------------------

def test_exact_state_unchanged_is_not_changed():
    pool = LiquidityPool(3710.0, "bsl", 2, 40)
    st = _state(pools_above=[pool],
                recent_swing_highs=[
                    SwingPoint(3710.0, 40, 42, "high")])
    snap = _states_snapshot([st])
    assert _states_changed_restore(snap) is False
    assert st.pools_above == [pool]


def test_exact_state_gate_and_list_mutations_restore():
    pool = LiquidityPool(3710.0, "bsl", 2, 40)
    st = _state(pools_above=[pool])
    snap = _states_snapshot([st])
    st.trend = "down"
    st.bias = -1
    st.close = 9999.0
    assert _states_changed_restore(snap) is True
    assert (st.trend, st.bias, st.close) == ("up", 1, 3700.0)

    snap = _states_snapshot([st])
    st.pools_above = [LiquidityPool(3710.0, "bsl", 2, 40)]
    assert _states_changed_restore(snap) is True
    assert st.pools_above == [pool]
    assert st.pools_above[0] is pool

    snap = _states_snapshot([st])
    # Equal-valued twin inside the same list: identity
    # changed, so the snapshot item returns.
    st.pools_above[0] = LiquidityPool(3710.0, "bsl", 2, 40)
    assert _states_changed_restore(snap) is True
    assert st.pools_above[0] is pool

    snap = _states_snapshot([st])
    st.pools_above.append(LiquidityPool(3720.0, "bsl", 1, 41))
    assert _states_changed_restore(snap) is True
    assert st.pools_above == [pool]


def test_exact_state_nan_and_equal_scalar_twins():
    st = _state(range_high=float("nan"),
                range_low=float("nan"))
    snap = _states_snapshot([st])
    st.range_high = float("nan")  # NaN twin reads same
    assert _states_changed_restore(snap) is False
    snap = _states_snapshot([st])
    st.bias = True  # type differs from int 1: changed
    assert _states_changed_restore(snap) is True
    assert st.bias == 1 and type(st.bias) is int


def test_generic_producer_item_mutation_restores_once():
    class Item:
        def __init__(self):
            self.price = 3710.0

    class Producer:
        def __init__(self, item):
            self.pools = [item]
            self.trend = "up"

    item = Item()
    producers = [Producer(item), Producer(item)]
    snap = _states_snapshot(producers)
    item.price = 9999.0
    producers[0].trend = "down"
    assert _states_changed_restore(snap) is True
    assert item.price == 3710.0
    assert producers[0].trend == "up"


def test_junk_typed_state_field_keeps_generic_verdict():
    st = _state()
    st.close = [3700.0]  # list in a scalar slot: container
    snap = _states_snapshot([st])
    st.close.append(1.0)
    assert _states_changed_restore(snap) is True
    assert st.close == [3700.0]


# ---- validity -----------------------------------------------------------

def test_secret_free_memo_exact_and_subclass_free():
    assert _secret_free("retracement structure intact")
    assert _secret_free("12 bars since break (evidence only)")
    assert not _secret_free("api_key=abc")
    assert not _secret_free("token bearer xyz")
    assert not _secret_free("x" * 40)
    # Warm the memo, then respelled dress still refuses.
    for _ in range(3):
        assert _secret_free("structure intact")
    assert not _secret_free("passw0rd secret")

    class EvilStr(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    assert _secret_free(EvilStr("structure intact"))
    assert not _secret_free(EvilStr("api token"))


def _judge(evidence, weights=None, state=None):
    return rejudge(state or ValidityState(prior=0.62),
                   evidence, weights or EvidenceWeights())


def test_rejudge_unique_and_duplicate_names():
    ev = [Evidence("age", 0.0, "3 bars (evidence only)"),
          Evidence("structure", 0.5, "body"),
          Evidence("level_integrity", 0.2, "intact")]
    state = ValidityState(prior=0.62)
    verdict = _judge(ev, state=state)
    assert verdict.alive
    assert [m["name"] for m in verdict.movers] == [
        "structure", "level_integrity", "age"]
    assert verdict.movers[-1]["contribution"] == 0.0
    # Verdict mover mutation cannot rewrite the journal.
    verdict.movers[0]["value"] = -1.0
    assert state.last_movers[0]["value"] == 0.5

    dup = [Evidence("structure", 1.0, "a"),
           Evidence("structure", -1.0, "b", force=-4.0),
           Evidence("age", 0.0, "1 bars (evidence only)")]
    verdict = _judge(dup)
    merged = [m for m in verdict.movers
              if m["name"] == "structure"]
    assert len(merged) == 1
    assert merged[0]["value"] == 0.0  # averaged, one voice
    assert merged[0]["contribution"] == -4.0  # force kept


def test_rejudge_weights_mutation_revalidates():
    weights = EvidenceWeights()
    ev = [Evidence("structure", 1.0, "body")]
    first = _judge(list(ev), weights=weights)
    # Same dict, mutated value object: cache must miss.
    weights.weights["structure"] = 0.05
    second = _judge(list(ev), weights=weights)
    assert second.conviction < first.conviction
    weights.weights["structure"] = float("nan")
    third = _judge(list(ev), weights=weights)
    assert math.isfinite(third.conviction)


def test_rejudge_secret_detail_still_redacted():
    ev = Evidence("structure", -1.0, "api_key=supersecretvalue")
    assert "supersecretvalue" not in ev.detail
    verdict = _judge([ev])
    assert "supersecretvalue" not in verdict.detail
    assert all("supersecretvalue" not in m["detail"]
               for m in verdict.movers)


# ---- reader evidence ----------------------------------------------------

def test_evidence_list_exact_and_junk_parity():
    pools = [LiquidityPool(3710.0, "bsl", 2, 40),
             LiquidityPool(3710.0, "bsl", 2, 40),  # duplicate
             LiquidityPool(37000.0, "bsl", 2, 40),  # foreign
             LiquidityPool(3690.0, "ssl", 1, 41),
             "junk", None]
    out = _evidence_list(list(pools), "pool", 50, 3700.0)
    assert [(p.price, p.side) for p in out] == [
        (3710.0, "bsl"), (3690.0, "ssl")]
    swept = LiquidityPool(3710.0, "bsl", 2, 40)
    swept.swept_at = 45
    assert _evidence_list([swept], "pool", 50, 3700.0) == []
    future = LiquidityPool(3710.0, "bsl", 2, 60)
    assert _evidence_list([future], "pool", 50, 3700.0) == []

    swings = [SwingPoint(3710.0, 40, 42, "high"),
              SwingPoint(3712.0, 40, 42, "high"),  # same bar
              SwingPoint(3690.0, 41, 43, "low")]
    out = _evidence_list(swings, "swing_high", 50, 3700.0)
    assert [s.price for s in out] == [3710.0]

    fvgs = [FairValueGap(3710.0, 3705.0, 1, 45),
            FairValueGap(3710.0, 3705.0, 1, 45)]
    assert len(_evidence_list(fvgs, "fvg", 50, 3700.0)) == 1
    # Mutated exact object (junk field) reconstructs absent.
    bad = FairValueGap(3710.0, 3705.0, 1, 45)
    bad.top = "junk"
    assert _evidence_list([bad], "fvg", 50, 3700.0) == []


def test_market_state_lists_still_copied():
    pool = LiquidityPool(3710.0, "bsl", 2, 40)
    pools = [pool]
    st = _state(pools_above=pools)
    pools.append(LiquidityPool(3720.0, "bsl", 1, 41))
    assert st.pools_above == [pool]


# ---- candle taxonomy / eqraid ------------------------------------------

def _bars(n=300, seed=3):
    rng = np.random.default_rng(seed)
    close = 3700 + np.cumsum(rng.normal(0, 1.5, n))
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + np.abs(
        rng.normal(0.6, 0.4, n))
    low = np.minimum(open_, close) - np.abs(
        rng.normal(0.6, 0.4, n))
    return open_, high, low, close


def test_patterns_at_array_and_list_inputs_agree():
    o, h, lo, c = _bars()
    for i in range(5, 300, 17):
        assert patterns_at(o, h, lo, c, 2.0, i) == \
            patterns_at(list(o), list(h), list(lo), list(c),
                        2.0, i)
    # Corrupt bar inside the window: absent both ways.
    h2 = h.copy()
    h2[100] = np.nan
    assert patterns_at(o, h2, lo, c, 2.0, 102) == []
    assert patterns_at(list(o), list(h2), list(lo), list(c),
                       2.0, 102) == []


def test_eqraid_setups_deterministic():
    o, h, lo, c = _bars(600, seed=9)
    df = pd.DataFrame(
        {"time": pd.date_range("2026-01-01", periods=600,
                               freq="15min", tz="UTC"),
         "open": o, "high": h, "low": lo, "close": c})
    out = eqraid_setups(_F("M15", df))
    assert out == eqraid_setups(_F("M15", df))
    for _t, d, stop, price in out:
        assert d in (1, -1)
        assert (price - stop) * d > 0
