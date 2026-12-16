"""Playbooks round6 slice A audit: registry/roster/base.

NEW degenerate shapes proven red on base edfd58a:
- lying subclasses: int/float __eq__ fabricates direction 2,
  str __eq__/strip forges instrument + playbook alias, dict
  __setitem__ eats the trigger direction, list __iter__ crashes
  the emission wrapper, tuple __getitem__ flips a check verdict
- forged PlaybookVerdict (opposite direction / NaN score) passes
  evaluate_all; two instances of one playbook double-count
- mutable aliasing: EngineContext/Candidate/_norm alias caller
  frame/context (post-validation mutation rewrites the trade);
  _norm accepts a stale time column disagreeing with the index
- signal_sanity: broker_stop __eq__ 0 skips the stop check,
  empty-frame ctx admits a future index, unsorted/duplicate/
  epsilon targets + negative score + overflow geometry pass,
  append_unique_setup crashes on junk already in out
- common: masked arrays read as prices, evil direction halves R,
  evil swing-n mints every bar, lying float overflows summarize
- __init__.__all__ omits three registered playbook classes
"""
from types import SimpleNamespace as NS
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

import goldenswing.playbooks as P
from goldenswing.backtest.harness import Outcome
from goldenswing.execution import playbook_registry as R
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    PlaybookVerdict,
    canonical_instrument,
    evaluate_all_playbooks,
    snapshot_trigger_context,
    sound_ohlc_frame,
)
from goldenswing.playbooks.common import (
    confirmed_swings,
    floor_aware_invalidation,
    simulate_exit,
    summarize,
)
from goldenswing.playbooks.registered_earners import (
    BreakerSeqPlaybook,
    _norm,
)
from goldenswing.playbooks.signal_sanity import (
    append_unique_setup,
    instrument_ok,
    signal_sane,
)


class EvilInt(int):
    def __eq__(self, other):
        return True
    def __ne__(self, other):
        return False
    __hash__ = int.__hash__


class EvilFloat(float):
    def __eq__(self, other):
        return True
    def __ne__(self, other):
        return False
    __hash__ = float.__hash__


class EvilStr(str):
    def __eq__(self, other):
        return True
    def __ne__(self, other):
        return False
    __hash__ = str.__hash__


def _frame(n=10):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.0] * n}, index=idx)


def _ctx(n=10):
    return EngineContext(df=_frame(n), states=[], years=1.0)


def _cand(name="junk_pb", index=2, direction=1, entry=100.0,
          stop=99.0, target=101.5, r=1.0):
    sig = GoldenSignal(index=index, timestamp=None,
                       direction=direction, score=60.0, kind=name,
                       entry_ref=entry, invalidation=stop,
                       targets=[target], atr=1.0)
    return Candidate(
        playbook=name,
        outcome=Outcome(signal=sig, entry_index=index,
                        exit_index=5, exit_reason="target",
                        r_net=r, hold_bars=3),
        base_score=60.0, thesis="t", context={})


class _JunkPB(Playbook):
    name = "junk_pb"
    live = True
    regime_scope = "both"
    payload: ClassVar = []

    def candidates(self, ctx):
        return self.payload

    def live_signal(self, states, t, df=None):
        return self.payload


# ---------------------------------------------------------- base
def test_lying_subclasses_cannot_fabricate_direction_or_name():
    pb = _JunkPB()
    pb.payload = [
        _cand(direction=EvilInt(2)),        # direction reads 2
        _cand(direction=EvilFloat(-2.0)),
        _cand(name=EvilStr("other_pb")),    # __eq__ every name
        _cand(entry=EvilFloat(100.0)),
        _cand(index=EvilInt(2)),
        _cand(r=EvilFloat(1.0)),
    ]
    assert pb.candidates(_ctx()) == []
    good = _cand()
    pb.payload = [good]
    assert pb.candidates(_ctx()) == [good]
    # numpy scalars are real producer values, still readable
    pb.payload = [_cand(entry=np.float64(100.0),
                        stop=np.float64(99.0),
                        target=np.float64(101.5),
                        r=np.float64(1.0))]
    assert len(pb.candidates(_ctx())) == 1


def test_canonical_instrument_lying_str_and_homoglyph():
    class StripLie(str):
        def strip(self, *a):
            return "XAUUSD"
    assert canonical_instrument(StripLie("EURUSD")) != "XAUUSD"
    assert canonical_instrument("XАUUSD") != "XAUUSD"   # Cyrillic А
    assert canonical_instrument("ＸＡＵＵＳＤ") != "XAUUSD"  # fullwidth
    assert canonical_instrument("XAU\u200bUSD") != "XAUUSD"  # zero-width
    assert canonical_instrument("XAUUSDm") == "XAUUSD"


def test_emission_wrapper_evil_list_and_epsilon_geometry():
    class EvilList(list):
        def __iter__(self):
            raise RuntimeError("boom")
    pb = _JunkPB()
    pb.payload = EvilList([_cand()])
    assert pb.candidates(_ctx()) == []          # never a crash
    assert pb.live_signal([], 5, df=_frame()) == []
    pb.payload = [_cand(stop=100.0 - 1e-12),    # epsilon risk
                  _cand(target=100.0 + 1e-12)]  # epsilon target
    assert pb.candidates(_ctx()) == []


def test_check_verdict_cannot_flip_after_read():
    class FlipTuple(tuple):
        calls = 0

        def __getitem__(self, i):
            FlipTuple.calls += 1
            return (True, "")[i] if FlipTuple.calls <= 2 \
                else (False, "flipped")[i]

    class FlipPB(Playbook):
        name = "flip_pb"
        live = True

        def candidates(self, ctx):
            return []

        def check_live_signal(self, signal, ctx, context=None):
            return FlipTuple((True, ""))

    ok, why = FlipPB().check_live_signal(NS(), _ctx())
    assert ok is False and why


def test_context_and_candidate_do_not_alias_caller_state():
    df = _frame()
    states = []
    ctx = EngineContext(df=df, states=states, years=1.0)
    df.iloc[0, df.columns.get_loc("close")] = 999.0
    states.append("junk")
    assert ctx.df["close"].iloc[0] == 100.0
    assert ctx.states == []
    context = {"entry": 100.0, "nested": {"stop": 99.0}}
    cand = _cand()
    cand2 = Candidate(playbook="junk_pb", outcome=cand.outcome,
                      base_score=60.0, thesis="t", context=context)
    context["entry"] = 1.0
    context["nested"]["stop"] = 1.0
    assert cand2.context["entry"] == 100.0
    assert cand2.context["nested"]["stop"] == 99.0


def test_snapshot_trigger_context_plain_dict():
    class EvilDict(dict):
        def __setitem__(self, k, v):
            pass
    snap = snapshot_trigger_context(
        EvilDict(direction=1, zone={"a": [1]}))
    assert type(snap) is dict and snap["direction"] == 1
    snap["zone"]["a"].append(2)
    src = {"direction": -1, "zone": {"a": [1]}}
    snap = snapshot_trigger_context(src)
    snap["zone"]["a"].append(2)
    assert src["zone"]["a"] == [1]


def test_evaluate_normalizes_verdict_fields():
    class Tact(Playbook):
        name = "tact_pb"
        live = True
        found: ClassVar[dict] = {}

        def candidates(self, ctx):
            return []

        def _tactical_pattern(self, bars, direction, tc):
            return self.found

    pb = Tact()
    costs = {"spread": 0.1}
    pb.found = {"score": 10.0, "costs": costs, "entry": 100.0,
                "stop": 99.0, "target": 101.5,
                "invalidation": 99.5, "pattern": EvilStr("junk")}
    verdict = pb.evaluate(None, {"direction": 1})
    assert verdict.status == "valid"
    assert type(verdict.entry) is float
    assert type(verdict.pattern) is str
    costs["spread"] = 999.0
    assert verdict.costs["spread"] == 0.1
    pb.found = {**pb.found, "score": 1e308, "costs": {"s": 0.0}}
    assert pb.evaluate(None, {"direction": 1}).status == "invalid"
    # A lying float subclass is normalized to its plain
    # content, never its __eq__/__float__ answers.
    pb.found = {"score": 10.0, "costs": 0.0,
                "entry": EvilFloat(100.0), "stop": 99.0,
                "target": 101.5, "invalidation": 99.5}
    verdict = pb.evaluate(None, {"direction": 1})
    assert verdict.status == "valid"
    assert type(verdict.entry) is float and verdict.entry == 100.0


def test_evaluate_all_forged_verdict_and_double_count():
    class Forged(Playbook):
        name = "forged_pb"
        live = True
        verdict: ClassVar = None

        def candidates(self, ctx):
            return []

        def evaluate(self, bars, ctx):
            return self.verdict

    pb = Forged()
    for forged in (
            PlaybookVerdict(playbook="forged_pb", status="valid",
                            direction=-1, score=50.0,
                            invalidation=99.0),
            PlaybookVerdict(playbook="forged_pb", status="valid",
                            direction=1, score=float("nan"),
                            invalidation=99.0),
            PlaybookVerdict(playbook="forged_pb", status="valid",
                            direction=1, score=50.0,
                            invalidation=None),
            PlaybookVerdict(playbook=EvilStr("junk"),
                            status="valid", direction=1,
                            score=50.0, invalidation=99.0),
            PlaybookVerdict(playbook="forged_pb",
                            status=EvilStr("junk"), direction=1,
                            score=50.0, invalidation=99.0)):
        pb.verdict = forged
        out = evaluate_all_playbooks([pb], None, {"direction": 1})
        assert out[0].status == "invalid", forged
    # two instances of one playbook = one vote, never double-count
    pb.verdict = PlaybookVerdict(
        playbook="forged_pb", status="valid", direction=1,
        score=50.0, invalidation=99.0, costs=0.0)
    out = evaluate_all_playbooks([pb, Forged()], None,
                                 {"direction": 1})
    assert len(out) == 1 and out[0].status == "valid"

    class EvilRoster:
        def __iter__(self):
            raise RuntimeError("boom")
    assert evaluate_all_playbooks(EvilRoster(), None,
                                  {"direction": 1}) == []


def test_sound_frame_time_incoherence():
    df = _frame(4)
    df["time"] = ["2026-01-04", "2026-01-03",
                  "2026-01-02", "2026-01-01"]
    assert not sound_ohlc_frame(df)      # descending time strings
    df = _frame(4)
    df["time"] = pd.date_range("2025-01-01", periods=4,
                               freq="15min", tz="UTC")
    assert not sound_ohlc_frame(df)      # stale vs index
    df = _frame(4)
    df["time"] = df.index
    assert sound_ohlc_frame(df)


# ------------------------------------------------- signal_sanity
def _sig(**kw):
    base = {"direction": 1, "index": 1, "entry_ref": 100.0,
            "invalidation": 99.0, "broker_stop": 0.0,
            "targets": [101.5], "score": 60.0, "atr": 1.0}
    return NS(**{**base, **kw})


def test_signal_sane_lying_and_degenerate_geometry():
    class EqZero:
        def __eq__(self, other):
            return True
        __hash__ = object.__hash__
    assert not signal_sane(_sig(broker_stop=EqZero()))[0]
    assert not signal_sane(_sig(broker_stop=100.5))[0]
    assert signal_sane(_sig(broker_stop=98.5))[0]
    empty_ctx = NS(instrument="XAUUSD", df=pd.DataFrame())
    assert not signal_sane(_sig(index=10 ** 9), empty_ctx)[0]
    assert not signal_sane(_sig(index=10 ** 9))[0]
    assert not signal_sane(_sig(targets=[101.5, 100.5]))[0]
    assert not signal_sane(_sig(targets=[101.5, 101.5]))[0]
    assert not signal_sane(_sig(targets=[100.0 + 1e-12]))[0]
    assert not signal_sane(_sig(score=-1.0))[0]
    assert not signal_sane(_sig(entry_ref=1e308, invalidation=1.0,
                                targets=[1.5e308]))[0]
    assert not signal_sane(_sig(direction=EvilInt(2)))[0]
    assert signal_sane(_sig())[0]
    assert not instrument_ok(NS(instrument=EvilStr("EURUSD")),
                             ("XAUUSD",), "gold")[0]
    assert instrument_ok(NS(instrument="XAUUSD"),
                         ("XAUUSD",), "gold")[0]


def test_append_unique_setup_total_on_junk():
    out = ["junk", {"direction": 1, "entry": 100.0}]
    assert append_unique_setup(
        out, {"direction": 1, "entry": 100.0}) is False
    assert append_unique_setup(
        out, {"direction": -1, "entry": 100.0}) is True
    assert append_unique_setup(out, "junk") is False
    assert append_unique_setup("junk",
                               {"direction": 1,
                                "entry": 1.0}) is False


# ---------------------------------------------------------- common
def test_common_lying_and_masked_inputs():
    n = 6
    o = np.full(n, 100.0)
    h = np.full(n, 102.0)
    lo = np.full(n, 99.6)
    c = np.full(n, 100.0)
    sane = simulate_exit(1, 100.0, 99.0, 99.5, 101.5, o, h, lo, c, 0)
    assert sane is not None
    assert simulate_exit(EvilInt(2), 100.0, 99.0, 99.5, 101.5,
                         o, h, lo, c, 0) is None
    masked = np.ma.masked_array(o, mask=[0, 1, 0, 0, 0, 0])
    assert simulate_exit(1, 100.0, 99.0, 99.5, 101.5,
                         masked, h, lo, c, 0) is None

    class EvilZero(int):
        def __lt__(self, other):
            return False
        def __eq__(self, other):
            return False
        __hash__ = int.__hash__
    hh = np.array([1., 3, 2, 4, 3, 5, 4])
    assert confirmed_swings(hh, hh - 1, 5, n=EvilZero(0)) == ([], [])
    assert confirmed_swings(
        np.ma.masked_array(hh, mask=[0] * 7), hh - 1, 5,
        n=1) == ([], [])

    class LieFloat(float):
        def __float__(self):
            return 1e308
        def __abs__(self):
            return 1.0
    out = summarize([LieFloat(1.0), LieFloat(1.0), 1.0])
    assert out["trades"] == 1 and np.isfinite(out["total_r"])
    # evil direction doubles the ATR distance: level selection lies
    assert floor_aware_invalidation(
        hh + 100, hh + 99, 100.0, 1, 10.0, 5,
        extra_levels=[86.0]) == 86.0
    assert floor_aware_invalidation(
        hh + 100, hh + 99, 100.0, EvilInt(2), 10.0, 5,
        extra_levels=[86.0]) is None


# ----------------------------------------------- registered earners
def test_norm_copies_and_time_must_agree_with_index():
    df = _frame(4)
    df["time"] = df.index
    out = _norm(df)
    assert out is not None and out is not df
    df.iloc[0, df.columns.get_loc("close")] = 999.0
    assert out["close"].iloc[0] == 100.0
    stale = _frame(4)
    stale["time"] = pd.date_range("2025-01-01", periods=4,
                                  freq="15min", tz="UTC")
    assert _norm(stale) is None
    assert _norm(_frame(4)) is not None


def test_earner_check_lying_kind_and_evidence():
    pb = BreakerSeqPlaybook()
    context = {"entry": 100.0, "stop": 99.0, "target": 101.5,
               "direction": 1,
               "breaker_seq": {"trigger": EvilStr("junk"),
                               "conviction": 5.0}}
    sig = NS(direction=1, kind=EvilStr("junk"), entry_ref=100.0,
             invalidation=99.0, targets=[101.5], live_context=None)
    ok, why = pb.check_live_signal(sig, _ctx(), context)
    assert not ok and why
    context["breaker_seq"]["trigger"] = "breaker"
    sig.kind = "breaker_seq"
    ok, _ = pb.check_live_signal(sig, _ctx(), context)
    assert ok


# -------------------------------------------------------- registry
def test_registry_all_exports_and_evil_spec_containers():
    exported = set(P.__all__)
    assert len(exported) == len(P.__all__)
    for spec in R.PLAYBOOK_REGISTRY:
        assert spec.playbook_class.__name__ in exported, spec.name
        assert getattr(P, spec.playbook_class.__name__) \
            is spec.playbook_class

    class EvilList(list):
        def __iter__(self):
            raise RuntimeError("boom")
    good = R.PLAYBOOK_REGISTRY[0]
    with pytest.raises(ValueError):
        R.PlaybookSpec(good.name, good.playbook_class, "H1",
                       R.ROUTE_H1_ROSTER,
                       chart_studies=EvilList(["ema"]))
    with pytest.raises(ValueError):
        R.PlaybookSpec(good.name, good.playbook_class, "H1",
                       R.ROUTE_H1_ROSTER,
                       clocks=EvilList([("context_tf", "D1")]))


def test_composed_rehearsal_qualified_and_corrupt():
    """Registry -> evaluate_all -> sane signal; corrupt refused."""
    assert len(R.PLAYBOOK_REGISTRY) == 139
    names = [s.name for s in R.PLAYBOOK_REGISTRY]
    assert len(set(names)) == 139
    # respelled / homoglyph / fullwidth names resolve to nobody
    for forged in ("qm__m5", "qm_m5_", "QM_M5", "qm_m5 ",
                   "qm_m５", "hot_scalp_native", "h1_roster"):
        assert R.spec_for(forged) is None, forged
        assert R.order_route_for(forged) is None or \
            forged == "hot_scalp_native"
    spec = R.spec_for("breaker_seq")
    assert spec is not None
    pb = spec.playbook_class()
    ctx = _ctx(400)
    assert pb.candidates(ctx) == []       # no frames: absent
    ok, why = pb.check_live_signal(
        NS(direction=EvilInt(2), kind="breaker_seq",
           entry_ref=100.0, invalidation=99.0, targets=[101.5],
           live_context=None),
        ctx,
        {"entry": 100.0, "stop": 99.0, "target": 101.5,
         "direction": 1,
         "breaker_seq": {"trigger": "breaker",
                         "conviction": 5.0}})
    assert not ok and why
    verdicts = evaluate_all_playbooks(
        [spec.playbook_class() for spec in R.PLAYBOOK_REGISTRY],
        None, {"direction": 1})
    assert len(verdicts) == 139
    assert all(v.status in ("pattern_absent", "valid", "invalid")
               for v in verdicts)
    assert all(v.direction == 1 for v in verdicts)
