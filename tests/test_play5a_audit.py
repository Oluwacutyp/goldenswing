"""Playbooks round5 slice A audit: registry/roster/base.

Degenerate shapes proven red on base 3d8aba8:
- forged instrument suffixes canonicalized to gold (tripwire bypass)
- sound_spread junk default returned verbatim (NaN/-5/text spread)
- candidates()/live_signal() wrappers passed junk elements, forged
  playbook names, future indices, wrong-side geometry, duplicates
- check_context crashed on junk candidate; alias candidate passed
- evaluate() accepted invalidation == entry (zero risk)
- evaluate_all_playbooks double-fired duplicates and passed junk
  verdicts through
- common: confirmed_swings truncated str/float params, string/bool
  price arrays parsed; simulate_exit accepted invalidation beyond
  stop and overflowed R; summarize overflowed to inf PF
- registered earners: _norm accepted unsorted/duplicate/epoch-int
  time (asof lookahead / stale), check_live_signal ignored a signal
  pointing the other way / another playbook's kind (alias)
- registry: PlaybookSpec accepted junk class attrs (regime/session
  scope, NaN live_threshold, text flags) = dead-live by declaration;
  management_policy_for_horizon silently mapped junk to intraday
"""
from types import SimpleNamespace as NS
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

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
    sound_spread,
)
from goldenswing.playbooks.common import (
    confirmed_swings,
    simulate_exit,
    summarize,
)
from goldenswing.playbooks.registered_earners import (
    BreakerSeqPlaybook,
    _norm,
)


def _frame(n=10):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.0] * n}, index=idx)


def _ctx(n=10):
    return EngineContext(df=_frame(n), states=[], years=1.0)


def _cand(name="junk_pb", index=2, direction=1, entry=100.0,
          stop=99.0, target=101.5, r=1.0, exit_index=5):
    sig = GoldenSignal(index=index, timestamp=None,
                       direction=direction, score=60.0, kind=name,
                       entry_ref=entry, invalidation=stop,
                       targets=[target], atr=1.0)
    return Candidate(
        playbook=name,
        outcome=Outcome(signal=sig, entry_index=index,
                        exit_index=exit_index, exit_reason="target",
                        r_net=r, hold_bars=exit_index - index),
        base_score=60.0, thesis="t", context={})


class _JunkPB(Playbook):
    name = "junk_pb"
    live = True
    regime_scope = "both"
    payload: ClassVar[list] = []

    def candidates(self, ctx):
        return list(self.payload)

    def live_signal(self, states, t, df=None):
        return list(self.payload)


# ---------------------------------------------------------- base
@pytest.mark.parametrize("raw,want", [
    ("XAUUSD", "XAUUSD"), ("XAUUSDm", "XAUUSD"),
    ("XAUUSD.r", "XAUUSD"), ("XAUUSD.pro", "XAUUSD"),
    ("XAUUSD_i", "XAUUSD"),
    ("XAUUSDXYZ", "XAUUSDXYZ"), ("XAUUSD_evil", "XAUUSD_EVIL"),
    ("XAUUSDD", "XAUUSD"), ("XAUUSDm2", "XAUUSDM2"),
    ("XAUUSD.", "XAUUSD."),
])
def test_canonical_instrument_forged_suffix(raw, want):
    assert canonical_instrument(raw) == want


def test_sound_spread_junk_default():
    assert sound_spread(float("nan"), default=float("nan")) == 0.24
    assert sound_spread(-1, default=-5) == 0.24
    assert sound_spread("x", default="y") == 0.24
    assert sound_spread(float("inf"), default=0.5) == 0.5


def test_candidates_wrapper_filters_junk_forged_future_dup():
    good = _cand()
    pb = _JunkPB()
    pb.payload = [
        "evil", None, 42, good, _cand(),               # dup of good
        _cand(name="qm_m5"),                            # forged name
        _cand(index=99),                                # future
        _cand(index=-1),                                # negative
        _cand(direction=2),                             # junk side
        _cand(stop=101.0),                              # wrong-side stop
        _cand(target=99.0),                             # target behind
        _cand(entry=float("nan")),                      # NaN geometry
        _cand(r=float("inf")),                          # inf R
        _cand(exit_index=1),                            # exit < entry
    ]
    out = pb.candidates(_ctx())
    assert out == [good]
    assert getattr(pb, "last_error", "")


def test_live_signal_wrapper_filters_junk_future_wrong_side():
    good = _cand().outcome.signal
    pb = _JunkPB()
    future = _cand(index=9).outcome.signal
    wrong = _cand(index=3, stop=101.0).outcome.signal
    junk_dir = NS(index=3, direction="1", kind="junk_pb")
    pb.payload = ["evil", None, good, future, wrong, junk_dir]
    out = pb.live_signal([], 5, df=_frame())
    assert out == [good]


def test_check_context_total_and_alias_refused():
    pb = _JunkPB()
    ok, why = pb.check_context(NS(outcome=None, context={}), _ctx())
    assert not ok and why
    ok, why = pb.check_context(_cand(name="qm_m5"), _ctx())
    assert not ok and why
    ok, _ = pb.check_context(_cand(), _ctx())
    assert ok


def test_evaluate_zero_risk_invalid():
    class Tact(Playbook):
        name = "tact_pb"
        live = True
        found: ClassVar[dict] = {}

        def candidates(self, ctx):
            return []

        def _tactical_pattern(self, bars, direction, tc):
            return dict(self.found)

    pb = Tact()
    base = {"score": 10.0, "costs": 0.0, "entry": 100.0,
            "stop": 99.0, "target": 101.5}
    pb.found = {**base, "invalidation": 100.0}   # == entry
    assert pb.evaluate(None, {"direction": 1}).status == "invalid"
    # invalidation beyond the stop stays valid: the tactical
    # stop can sit inside the thesis invalidation (established
    # GOOD shape in test_playbooks2_lane_audit).
    pb.found = {**base, "invalidation": 98.0}
    assert pb.evaluate(None, {"direction": 1}).status == "valid"
    pb.found = {**base, "invalidation": 99.5}    # sane
    assert pb.evaluate(None, {"direction": 1}).status == "valid"


def test_evaluate_all_dedupes_and_junk_verdict_invalid():
    class Dup(Playbook):
        name = "dup_pb"
        live = True

        def candidates(self, ctx):
            return []

        def evaluate(self, bars, ctx):
            return "not-a-verdict"

    pb = Dup()
    verdicts = evaluate_all_playbooks([pb, pb], None,
                                      {"direction": 1})
    assert len(verdicts) == 1
    assert isinstance(verdicts[0], PlaybookVerdict)
    assert verdicts[0].status == "invalid"


# ---------------------------------------------------------- common
def test_confirmed_swings_exact_params_and_arrays():
    h = np.array([1., 3, 2, 4, 3, 5, 4])
    lo = h - 1
    assert confirmed_swings(h, lo, 5, n=1)[0]
    assert confirmed_swings(h, lo, "5", n=1) == ([], [])
    assert confirmed_swings(h, lo, 5.9, n=1) == ([], [])
    assert confirmed_swings(h, lo, 5, n=1.9) == ([], [])
    assert confirmed_swings(["1", "3", "2"], lo[:3], 2, n=1) == \
        ([], [])
    assert confirmed_swings(np.array([True, True, True]),
                            lo[:3], 2, n=1) == ([], [])


def test_simulate_exit_overflow_and_string_arrays():
    n = 6
    o = np.full(n, 100.0)
    h = np.full(n, 102.0)
    lo = np.full(n, 99.6)
    c = np.full(n, 100.0)
    # absurd spread overflows R to -inf: dropped, never booked
    assert simulate_exit(1, 100.0, 99.0, 99.5, 101.5,
                         o, h, lo, c, 0, spread=1e308) is None
    # string price arrays never parse into bars
    assert simulate_exit(1, 100.0, 99.0, 99.5, 101.5,
                         ["100"] * n, h, lo, c, 0) is None
    sane = simulate_exit(1, 100.0, 99.0, 99.5, 101.5,
                         o, h, lo, c, 0)
    assert sane is not None and sane[2] == "target"


def test_summarize_overflow_absent():
    out = summarize([1e308, 1e308, -1e308, 1.0, -0.5])
    assert out["trades"] == 2
    assert np.isfinite(out["total_r"]) and np.isfinite(out["pf"])


# ------------------------------------------------- registered earners
def test_norm_time_must_be_strictly_increasing_real_time():
    df = _frame(4)
    df["time"] = pd.to_datetime(
        ["2026-01-03", "2026-01-01", "2026-01-02", "2026-01-04"])
    assert _norm(df) is None                      # unsorted: lookahead
    df = _frame(4)
    df["time"] = pd.to_datetime(
        ["2026-01-01", "2026-01-01", "2026-01-02", "2026-01-03"])
    assert _norm(df) is None                      # duplicate bar
    df = _frame(4)
    df["time"] = [1700000000, 1700003600, 1700007200, 1700010800]
    assert _norm(df) is None                      # epoch ints != ns
    assert _norm(_frame(4)) is not None           # sane frame kept


def test_earner_check_live_signal_alias_refused():
    pb = BreakerSeqPlaybook()
    context = {"entry": 100.0, "stop": 99.0, "target": 101.5,
               "direction": 1,
               "breaker_seq": {"trigger": "breaker",
                               "conviction": 5.0}}
    ctx = _ctx()
    opposite = NS(direction=-1, kind="breaker_seq",
                  entry_ref=100.0, invalidation=99.0,
                  targets=[101.5], live_context=None)
    ok, why = pb.check_live_signal(opposite, ctx, context)
    assert not ok and why
    other_kind = NS(direction=1, kind="qm_m5", entry_ref=100.0,
                    invalidation=99.0, targets=[101.5],
                    live_context=None)
    ok, why = pb.check_live_signal(other_kind, ctx, context)
    assert not ok and why
    moved = NS(direction=1, kind="breaker_seq", entry_ref=50.0,
               invalidation=99.0, targets=[101.5],
               live_context=None)
    ok, why = pb.check_live_signal(moved, ctx, context)
    assert not ok and why
    sane = NS(direction=1, kind="breaker_seq", entry_ref=100.0,
              invalidation=99.0, targets=[101.5],
              live_context=None)
    ok, _ = pb.check_live_signal(sane, ctx, context)
    assert ok


# ---------------------------------------------------------- registry
def _bad_attr_pb(**attrs):
    return type("BadAttrPB", (Playbook,), {
        "name": "bad_attr_pb", "live": True,
        "candidates": lambda self, ctx: [], **attrs})


@pytest.mark.parametrize("attrs", [
    {"regime_scope": "bogus"},
    {"session_scope": "bogus"},
    {"live_threshold": float("nan")},
    {"live_threshold": -1.0},
    {"live_threshold": "60"},
    {"requires_sweep_confirmation": "false"},
    {"requires_narrative_chain": 1},
    {"description": None},
    {"context_description": ""},
    {"hunting_ground": None},
])
def test_spec_refuses_junk_class_attrs(attrs):
    with pytest.raises(ValueError):
        R.PlaybookSpec("bad_attr_pb", _bad_attr_pb(**attrs),
                       "H1", R.ROUTE_H1_ROSTER)


def test_management_horizon_junk_refused_not_intraday():
    with pytest.raises(ValueError):
        R.management_policy_for_horizon("bogus")
    with pytest.raises(ValueError):
        R.management_policy_for_horizon(None)
    assert R.management_policy_for_horizon("scalp")[0] == \
        "standard_scalp_v1"


def test_registry_composed_rehearsal():
    """Registry -> roster partitions -> candidate geometry sane."""
    assert len(R.PLAYBOOK_REGISTRY) == 139
    parts = (R.ROSTER_SPECS, R.NATIVE_SPECS, R.VOL_SPECS,
             R.TREND_SPECS, R.AUCTION_SPECS, R.REVERSION_SPECS,
             R.SESSION_SPECS)
    names = [s.name for part in parts for s in part]
    assert sorted(names) == sorted(R.PLAYBOOK_NAMES)
    assert len(set(names)) == 139
    for spec in R.PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        assert pb.name == spec.name and pb.live is True
        assert R.spec_for(spec.name) is spec
        assert R.order_route_for(spec.name)
        assert R.trigger_tf_of(spec.name) in R.KNOWN_TFS
        # No frames threaded / empty context: absent, never a
        # fabricated candidate, never a crash (dead-live check is
        # the last_error evidence, not silence).
        out = pb.candidates(_ctx(400))
        assert isinstance(out, list)
        for cand in out:
            assert cand.playbook == spec.name
            assert cand.direction in (1, -1)
            assert 0 <= cand.signal_index < 400
