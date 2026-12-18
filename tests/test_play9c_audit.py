"""Playbooks round9 slice C: entry triggers / validity /
roster dedup / attribution degenerate audit.

Failing-first on base 9e8136a:
- snapshot_trigger_context preserved respelled zone twins,
  junk/inverted/NaN zone, junk invalidation, string clocks
  and megabyte unknown facts verbatim into every playbook.
- Playbook.evaluate aliased dict/list/DataFrame-subclass
  bars (a tactical pattern mutated the caller's chart and
  the next playbook's), and valid verdicts carried 10k
  newline-keyed costs summing to 1e10 plus unbounded
  location evidence.
- evaluate_all_playbooks ranked forged non-valid verdicts
  with newline reason/pattern, a newline playbook name,
  junk trigger_context facts, and three unnamed objects as
  three invalid votes; a 5000-strong roster evaluated whole.
- Sequence triggers accepted newline/huge/whitespace kinds,
  inverted far zones and entries 25% from the trigger bar;
  duplicate entry bars vanished from the sequence funnel
  and were mislabelled invalidated in validity/conviction,
  whose journal called deduped triggers "entered" (the
  earner then attributed their evidence by entry bar alone).
- mm2_triggers raised on evil/generator pool rosters.
- market_maker gen_triggers/gen_pools/mm_triggers/
  build_context raised on junk, emitted honest duplicate
  trigger geometry, and stamped junk ablate text into the
  trigger kind; run_cell/stats raised or NaN-poisoned.
- context_alone_sequenced entered after HTF bias flipped
  against while stages formed.
- candle_marginal carried junk trigger kinds into its
  family attribution.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.playbooks import market_maker as MM
from goldenswing.playbooks import sequence_composition as SC
from goldenswing.playbooks import strategy_breadth as SB
from goldenswing.playbooks.base import (
    Playbook,
    PlaybookVerdict,
    evaluate_all_playbooks,
    snapshot_trigger_context,
)
from goldenswing.playbooks.market_maker import Context, Pool
from goldenswing.playbooks.owner_method import Trigger


def _frame(n=400, seed=3, freq="15min", base=4000.0):
    rng = np.random.default_rng(seed)
    c = base + np.cumsum(rng.normal(0, 3, n))
    o = np.roll(c, 1)
    o[0] = c[0]
    sp = np.abs(rng.normal(2, 1, n))
    idx = pd.date_range("2026-01-01", periods=n, freq=freq,
                        tz="UTC")
    df = pd.DataFrame(
        {"open": o, "high": np.maximum(o, c) + sp,
         "low": np.minimum(o, c) - sp, "close": c}, index=idx)
    df.insert(0, "time", idx)
    return df


def _flat(n=400):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    c = np.full(n, 4000.0)
    o = c.copy()
    h = c + 2
    lo = c - 2
    o[309], c[309] = 4001.0, 3999.0
    o[310], c[310] = 3998.5, 4001.5
    h[310], lo[310] = 4002.0, 3998.0
    return pd.DataFrame({"open": o, "high": h, "low": lo,
                         "close": c}, index=idx)


def _ctx(n=400, bos=None, bias_htf=None):
    return Context(
        bias=np.ones(n, dtype=int),
        keylevel=np.ones(n, dtype=bool), struct={},
        bos_by_bar=bos or {305: [1]},
        dealing_mid=np.full(n, 4000.0),
        bias_htf=(np.ones(n, dtype=int)
                  if bias_htf is None else bias_htf))


def _trig(**kw):
    d = {"kind": "ob_retest", "index": 300, "direction": 1,
         "entry": 4000.0, "stop": 3990.0, "target": 4015.0}
    d.update(kw)
    return Trigger(**d)


# ---------------- trigger context validity/attribution ----

def test_snapshot_trigger_context_junk_facts_absent():
    snap = snapshot_trigger_context({
        "direction": 1, "zone": (float("nan"), 1.0),
        "invalidation": "junk", "entry": 4000.0,
        "stop": 4010.0, "target": 3990.0,
        "timestamp": "2999-01-01", "bar_index": "300",
        "session": "london\nFAKE", "note": "x" * 1_000_000})
    assert snap["direction"] == 1
    for key in ("zone", "invalidation", "stop", "target",
                "timestamp", "bar_index", "session", "note"):
        assert key not in snap, key
    assert snap["entry"] == 4000.0


def test_snapshot_trigger_context_respelled_twins_refused():
    snap = snapshot_trigger_context(
        {"direction": 1, "zone": (3990.0, 4010.0),
         "Zone": (1.0, 2.0)})
    assert snap == {"direction": 0}
    snap = snapshot_trigger_context(
        {"direction": 1, "ttl_bars": 5, "TTL": 5})
    assert snap == {"direction": 0}


def test_snapshot_trigger_context_honest_facts_survive():
    snap = snapshot_trigger_context({
        "direction": -1, "zone": (3990, 4010),
        "entry": 4000, "invalidation": 4010, "target": 3985,
        "ttl_bars": 5, "bar_index": 300, "session": "london",
        "trigger_tf": "M15"})
    assert snap["direction"] == -1
    assert snap["zone"] == (3990.0, 4010.0)
    assert snap["ttl_bars"] == 5
    assert snapshot_trigger_context(snap) == snap


class _MutPB(Playbook):
    name = "mut_pb9c"

    def candidates(self, ctx):
        return []

    def _tactical_pattern(self, bars, direction, trigger_ctx):
        bars["junk"].append("MUTATED")
        bars["m15"].iloc[0, 4] = 1.0
        return {"score": 80, "invalidation": 3990,
                "costs": 0.1, "entry": 4000, "stop": 3990,
                "target": 4015}


def test_evaluate_bars_never_alias_caller():
    df = _frame()
    shared = {"m15": df.copy(), "junk": []}
    close0 = shared["m15"]["close"].iloc[0]
    verdict = _MutPB().evaluate(shared, {"direction": 1})
    assert verdict.status == "valid"
    assert shared["junk"] == []
    assert shared["m15"]["close"].iloc[0] == close0

    class EvilDF(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilDF

    class Mut2(Playbook):
        name = "mut_pb9c2"

        def candidates(self, ctx):
            return []

        def _tactical_pattern(self, bars, direction, ctx):
            bars.iloc[0, 4] = 1.0
            return {"score": 80, "invalidation": 3990,
                    "costs": 0.1}

    edf = EvilDF(df)
    close0 = edf["close"].iloc[0]
    Mut2().evaluate(edf, {"direction": 1})
    assert edf["close"].iloc[0] == close0


def test_evaluate_costs_and_location_bounded():
    class CostPB(Playbook):
        name = "cost_pb9c"

        def candidates(self, ctx):
            return []

        def _tactical_pattern(self, bars, direction, ctx):
            return {"score": 80, "invalidation": 3990,
                    "costs": {f"k{i}\n": 1e6
                              for i in range(10000)},
                    "entry": 4000, "stop": 3990,
                    "target": 4015,
                    "location": {"x": "y" * 100000}}

    verdict = CostPB().evaluate(_frame(), {"direction": 1})
    assert verdict.status == "invalid"


# ---------------- roster dedup / verdict attribution ------

def test_evaluate_all_forged_verdict_text_refused():
    class Fake:
        name = "fake_pb9c"

        def evaluate(self, bars, ctx):
            return PlaybookVerdict(
                playbook="fake_pb9c", status="invalid",
                direction=1, reason="x\nFAKE valid qm_m5",
                pattern="y\nz",
                trigger_context={"direction": 1,
                                 "ttl_bars": "junk",
                                 "zone": (9.0, 1.0)})

    out = evaluate_all_playbooks([Fake()], _frame(),
                                 {"direction": 1})
    assert out[0].status == "invalid"
    assert "\n" not in out[0].reason
    assert "\n" not in out[0].pattern
    assert out[0].trigger_context.get("ttl_bars") is None


def test_evaluate_all_junk_name_and_unnamed_dedup():
    class Fake:
        name = "fake\nFAKE"

        def evaluate(self, bars, ctx):
            return PlaybookVerdict(
                playbook=self.name, status="pattern_absent",
                direction=1, trigger_context={"direction": 1})

    out = evaluate_all_playbooks([Fake()], _frame(),
                                 {"direction": 1})
    assert out[0].status == "invalid"
    assert "\n" not in out[0].playbook
    out = evaluate_all_playbooks(
        [object(), object(), object()], _frame(),
        {"direction": 1})
    assert len(out) == 1


def test_evaluate_all_roster_cap_fail_closed():
    class Fake:
        def __init__(self, i):
            self.name = f"fake_{i}"

        def evaluate(self, bars, ctx):
            return PlaybookVerdict(
                playbook=self.name, status="pattern_absent",
                direction=1, trigger_context={"direction": 1})

    assert evaluate_all_playbooks(
        [Fake(i) for i in range(5000)], _frame(),
        {"direction": 1}) == []
    assert len(evaluate_all_playbooks(
        [Fake(i) for i in range(10)], _frame(),
        {"direction": 1})) == 10


# ---------------- sequence entry triggers / validity ------

def test_sequence_trigger_kind_zone_entry_bound():
    df, ctx = _flat(), _ctx()
    for bad in (_trig(kind="x\nFAKE"), _trig(kind="  "),
                _trig(kind="x" * 100000),
                _trig(entry=3000.0, stop=2990.0,
                      target=3015.0)):
        out, funnel = SC.sequence_triggers(
            df, ctx, [bad], ablate="trigger_only")
        assert out == [] and funnel["entered"] == 0
    out, _ = SC.sequence_triggers(
        df, ctx, [_trig(zone=(9999.0, 1.0))],
        ablate="trigger_only")
    assert out and out[0].zone == (0.0, 0.0)


def test_sequence_duplicate_entry_funnel_truth():
    df, ctx = _flat(), _ctx()
    t1 = _trig()
    t2 = _trig(stop=3985.0, target=4022.5)
    out, funnel = SC.validity_sequence_triggers(
        df, ctx, [t1, t2])
    assert len(out) == 1
    assert funnel["entered"] == 1
    assert funnel["expired_duplicate"] == 1
    assert funnel["expired_invalidated"] == 0
    out, funnel, journal = SC.conviction_sequence_triggers(
        df, ctx, [t1, t2])
    assert len(out) == 1
    assert funnel["killed_duplicate"] == 1
    outcomes = [j["outcome"] for j in journal]
    assert outcomes.count("entered") == 1
    assert "duplicate" in outcomes


def test_mm2_evil_pool_roster_absent():
    df, ctx = _flat(), _ctx()

    class EvilPools:
        def __bool__(self):
            raise RuntimeError("boom")

        def __len__(self):
            raise RuntimeError("boom")

    assert SC.mm2_triggers(df, ctx, EvilPools())[0] == []
    assert SC.mm2_triggers(df, ctx, (p for p in []))[0] == []
    out, funnel = SC.mm2_triggers(
        df, ctx, [Pool(level=float("nan"), side=1, avail=0,
                       kind="x\nFAKE")])
    assert out == [] and funnel["entered"] == 0


def test_context_alone_bias_flip_kills():
    n = 600
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    c = np.full(n, 4000.0)
    o = c.copy()
    h = c + 2
    lo = c - 2
    o[304], c[304] = 4001.0, 3999.0
    o[305], c[305] = 3998.5, 4001.5
    h[305], lo[305] = 4002.0, 3998.0
    df = pd.DataFrame({"open": o, "high": h, "low": lo,
                       "close": c}, index=idx)
    ctx = _ctx(n=n, bos={303: [1]})
    honest = SC.context_alone_sequenced(df, ctx)
    assert honest and honest[0].index == 305
    bias = np.ones(n, dtype=int)
    bias[304:] = -1
    out = SC.context_alone_sequenced(
        df, _ctx(n=n, bos={303: [1]}, bias_htf=bias))
    assert all(t.index != 305 for t in out)


# ---------------- market-maker trigger roster -------------

def test_market_maker_generators_degenerate():
    df = _frame(500)
    assert MM.gen_triggers(None) == []
    assert MM.gen_triggers(pd.DataFrame({"open": [1]})) == []
    assert MM.gen_pools(df, None) == []
    assert MM.gen_pools(None, None) == []
    ctx = MM.build_context(None, None, None, None)
    assert ctx is None or len(ctx.bias) == 0
    assert MM.mm_triggers(df, None, [object()]) == []
    assert MM.run_cell(df, [object()]) == ({"n": 0}, [])
    assert MM.stats([1.0, float("nan"), float("inf")]) == {
        "n": 0}
    assert MM.stats("abc") == {"n": 0}


def test_market_maker_honest_roster_deduped():
    df = _frame(500)
    ts = MM.gen_triggers(df)
    keys = [(t.index, t.direction, t.stop, t.target)
            for t in ts]
    assert len(keys) == len(set(keys))
    pools = MM.gen_pools(df, _frame(30, freq="1D"))
    pkeys = [(p.side, p.level, p.avail) for p in pools]
    assert len(pkeys) == len(set(pkeys))


def test_mm_triggers_ablate_vocabulary():
    df = _frame(500)
    ctx = MM.build_context(
        df, _frame(1500, freq="5min"), _frame(200, freq="1h"),
        _frame(100, freq="4h"))
    pools = MM.gen_pools(df, _frame(30, freq="1D"))
    assert MM.mm_triggers(df, ctx, pools, "x\nFAKE") == []


def test_candle_marginal_kind_attribution_clean():
    df = _frame(500)
    bad = Trigger("a\nFAKE", 300, 1, 4000.0, 3990.0, 4015.0)
    _by, _any, _same, all_ = SB.candle_marginal(df, [bad])
    assert all_ == []


# ---------------- composed rehearsal ----------------------

def test_composed_conviction_evidence_attribution():
    """Two opposite triggers completing on one bar keep
    their own journal evidence; the earner keying by
    (entry_bar, direction) cannot cross-attribute."""
    df = _flat()
    # short confirm: engulfing down at 311
    df.iloc[311, df.columns.get_loc("open")] = 4001.0
    df.iloc[311, df.columns.get_loc("close")] = 3998.0
    df.iloc[311, df.columns.get_loc("high")] = 4001.5
    df.iloc[311, df.columns.get_loc("low")] = 3997.5
    bias = np.ones(400, dtype=int)
    ctx = _ctx(bos={305: [1], 306: [-1]}, bias_htf=bias)
    long_t = _trig()
    out, _funnel, journal = SC.conviction_sequence_triggers(
        df, ctx, [long_t])
    assert len(out) == 1 and out[0].direction == 1
    entered = [j for j in journal if j["outcome"] == "entered"]
    assert len(entered) == 1
    assert entered[0]["dir"] == out[0].direction
    assert entered[0]["entry_bar"] == out[0].index


def test_composed_cow_readonly_trigger_path():
    """Owner live box pandas CoW: honest trigger path on
    read-only arrays neither crashes nor mutates caller."""
    df = _frame(600)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].to_numpy().copy()
        df[col].to_numpy().setflags(write=False)
    before = df["close"].copy()
    with pd.option_context("mode.copy_on_write", True):
        ts = MM.gen_triggers(df)
        pools = MM.gen_pools(df, _frame(30, freq="1D"))
        ctx = MM.build_context(
            df, _frame(1800, freq="5min"),
            _frame(200, freq="1h"), _frame(100, freq="4h"))
        out, funnel, journal = SC.conviction_sequence_triggers(
            df, ctx, ts)
        mm_out, mm_funnel = SC.mm2_triggers(
            df, ctx, pools, entry_mode="displacement")
    assert df["close"].equals(before)
    keys = [(t.index, t.direction, t.stop, t.target)
            for t in ts]
    assert len(keys) == len(set(keys))
    assert funnel["entered"] == len(out)
    assert mm_funnel["entered"] == len(mm_out)
    assert [j for j in journal
            if j["outcome"] == "entered"].__len__() == len(out)
