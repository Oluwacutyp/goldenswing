"""Round7 slice A audit: NEW degenerate/dead-live/fail-closed shapes
beyond round6 (lying subclasses, aliasing, epsilon geometry, masked
arrays, duplicate voting, live_band).

New shapes hunted here:
- respelled/duplicate fact keys (EvilStr twins collapsing in plain
  copy, case/whitespace/homoglyph respellings of known keys);
- TOCTOU flipping properties (direction/entry answering differently
  per read across the composed sane->band gate);
- forged restore/state (import_state restamping name/live);
- NaN/inf/denormal/huge-int overflow crashes and scale incoherence
  (ATR larger than price, broker stop at 1.0, target at 1e7, risk
  larger than the entry price itself);
- wrong-symbol/scale, stale/future bars (future exit_index booking
  lookahead R, live_signal t beyond the frame, timestamp != bar);
- registry/roster identity collisions and routes-derived
  completeness (every one of the 139 reachable live, exactly one
  partition, order route, manageable, exported);
- candidate geometry coherence (unsorted ladder beyond rung 1,
  context direction contradicting the signal, base_score off the
  0-100 contract, post-emission alias mutation rewriting a kept
  candidate).
"""
from __future__ import annotations

from fractions import Fraction
from types import SimpleNamespace as NS
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

import goldenswing.playbooks as P
from goldenswing.backtest.harness import Outcome
from goldenswing.execution import playbook_registry as reg
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    canonical_instrument,
    evaluate_all_playbooks,
    snapshot_trigger_context,
    sound_ohlc_frame,
)
from goldenswing.playbooks.common import (
    _float_array,
    avg_body,
    confirmed_swings,
    floor_aware_invalidation,
    promotion_verdict,
    simulate_exit,
)
from goldenswing.playbooks.live_band import live_band_ok
from goldenswing.playbooks.registered_earners import BreakerSeqPlaybook
from goldenswing.playbooks.signal_sanity import (
    append_unique_setup,
    context_of,
    direction_of,
    facts_match_signal,
    fin,
    geometry_facts_ok,
    signal_sane,
)


def _frame(n=10, close=3700.0):
    return pd.DataFrame(
        {"open": [close] * n, "high": [close + 1] * n,
         "low": [close - 1] * n, "close": [close] * n},
        index=pd.date_range("2026-01-01", periods=n, freq="h"))


DF = _frame()
CTX = EngineContext(df=DF, states=[], years=1.0, instrument="XAUUSD")


def _sig(**kw):
    d = {"direction": 1, "index": 5, "entry_ref": 3700.0,
             "invalidation": 3690.0, "broker_stop": 3689.0,
             "targets": [3715.0, 3730.0], "score": 60.0,
             "atr": 5.0,
             "kind": "sweep_reversal", "timestamp": DF.index[5]}
    d.update(kw)
    return NS(**d)


class EvilStr(str):
    # A distinct hash lets the twin coexist with the exact key
    # in one dict; plain-copy normalization then collides them.
    __hash__ = object.__hash__


# ---------------------------------------------------------- overflow
def test_huge_int_and_fraction_do_not_crash_gates():
    assert fin(10 ** 400) is None
    assert fin(Fraction(10 ** 400)) is None
    assert direction_of(10 ** 400) == 0
    assert signal_sane(_sig(score=10 ** 400), CTX)[0] is False
    assert floor_aware_invalidation(
        [3701.0] * 20, [3699.0] * 20, 3700.0, 1,
        Fraction(10 ** 400), 10) is None


# ------------------------------------------------- scale coherence
@pytest.mark.parametrize("kw", [
    {"broker_stop": 1.0},                # stop at price 1.0
    {"broker_stop": 3000.0},             # broker risk >> ATR band
    {"targets": [1e7]},                  # target off-scale
    {"targets": {3715.0: 1, 3730.0: 2}},  # dict iterates keys
    {"atr": 1e6},                        # ATR larger than price
    {"atr": 5e-324},                     # denormal ATR
    {"invalidation": 3710.0},            # wrong side (band alone)
    {"kind": EvilStr("sweep_reversal")},
    {"kind": "  "},
    {"kind": "sweep_reversal\nforged"},
    {"index": 999},                      # future bar
    {"index": np.int64(999)},            # numpy index skipped checks
    {"index": 5.0},
    {"timestamp": DF.index[9] + pd.Timedelta(days=30)},
])
def test_live_band_refuses_scale_and_identity_forgeries(kw):
    assert live_band_ok(_sig(**kw), CTX)[0] is False


def test_live_band_honest_and_no_frame_refuses():
    assert live_band_ok(_sig(), CTX) == (True, "")
    assert live_band_ok(_sig(), None)[0] is False
    assert live_band_ok(_sig(), NS(df=None))[0] is False


@pytest.mark.parametrize("kw", [
    {"atr": 1e308}, {"atr": 9000.0}, {"kind": ""},
    {"kind": "x\nforged"}, {"targets": [3715.0] * 40},
    {"direction": -1, "invalidation": 1e7, "broker_stop": 1e7,
     "targets": [3600.0]},
    {"timestamp": "junk"},
    {"timestamp": DF.index[9] + pd.Timedelta(days=30)},
])
def test_signal_sane_refuses_scale_and_identity_forgeries(kw):
    assert signal_sane(_sig(**kw), CTX)[0] is False


def test_signal_sane_honest():
    assert signal_sane(_sig(), CTX) == (True, "")


# ------------------------------------------------------- TOCTOU flip
class _FlipDirection:
    def __init__(self):
        self.n = 0
    @property
    def direction(self):
        self.n += 1
        return 1 if self.n % 2 else -1
    index = 5
    entry_ref = 3700.0
    invalidation = 3690.0
    broker_stop = 3689.0
    targets: ClassVar = [3715.0]
    score = 60.0
    atr = 5.0
    kind = "sweep_reversal"
    timestamp = DF.index[5]


def test_flipping_direction_mints_nothing_composed():
    flip = _FlipDirection()
    ok, _ = signal_sane(flip, CTX)
    ok2, _ = live_band_ok(flip, CTX)
    assert ok is False and ok2 is False


# ------------------------------------------- respelled/duplicate keys
def test_duplicate_and_respelled_fact_keys_refuse():
    sig = _sig()
    assert facts_match_signal(
        sig, {EvilStr("direction"): -1, "direction": 1})[0] is False
    assert facts_match_signal(sig, {"Direction": -1})[0] is False
    assert facts_match_signal(sig, {"direction ": -1})[0] is False
    assert facts_match_signal(
        sig, {"directi\u043en": -1})[0] is False  # Cyrillic o
    assert geometry_facts_ok(
        {"entry": 3700.0, "Stop": 3800.0}, 1)[0] is False
    assert geometry_facts_ok(
        {"entry": 3700.0, "stop": 3690.0,
         EvilStr("stop"): 3800.0}, 1)[0] is False
    assert facts_match_signal(sig, {"direction": 1}) == (True, "")


def test_context_of_evil_dict_is_absent_not_crash():
    class EvilDict(dict):
        def items(self):
            raise RuntimeError("boom")
    assert context_of(NS(live_context=None), EvilDict(a=1)) == {}
    assert context_of(NS(live_context={"direction": 1}),
                      {EvilStr("direction"): -1,
                       "direction": 1}) == {}


def test_append_unique_setup_duplicate_keys_and_evil_existing():
    out = []
    assert append_unique_setup(
        out, {"direction": 1, "entry": 3700.0}) is True
    assert append_unique_setup(
        out, {EvilStr("direction"): -1, "direction": 1,
              "entry": 3701.0}) is False
    class EvilDict(dict):
        def get(self, *a):
            raise RuntimeError("boom")
    assert append_unique_setup(
        [EvilDict()], {"direction": 1, "entry": 3702.0}) is False


def test_snapshot_trigger_duplicate_respelled_keys():
    snap = snapshot_trigger_context(
        {EvilStr("direction"): -1, "direction": 1})
    assert snap["direction"] == 0
    snap = snapshot_trigger_context(
        {"direction": 1, "Direction": -1})
    assert snap["direction"] == 0
    snap = snapshot_trigger_context(
        {"direction": 1, "ttl": 5, "ttl_bars": 999})
    assert "ttl_bars" not in snap or snap["ttl_bars"] == 5


# ------------------------------------------------ candidate coherence
class _Fake(Playbook):
    name = "fake_pb"
    live = True
    description = "d"
    context_description = "c"
    payload = None

    def candidates(self, ctx):
        return [self.payload]


def _cand(**kw):
    sig = _sig(kind="fake_pb")
    out = Outcome(signal=sig, entry_index=5, exit_index=6,
                  exit_reason="target", r_net=1.0, hold_bars=1)
    cand = Candidate("fake_pb", out, 60.0, "thesis",
                     {"direction": 1})
    for k, v in kw.items():
        if k in ("entry_index", "exit_index", "r_net",
                 "exit_reason", "hold_bars"):
            setattr(out, k, v)
        elif k.startswith("sig_"):
            setattr(sig, k[4:], v)
        else:
            setattr(cand, k, v)
    return cand


@pytest.mark.parametrize("kw", [
    {"exit_index": 999999},          # future exit books lookahead
    {"entry_index": 999999, "exit_index": 999999},
    {"r_net": 1e308},
    {"base_score": 1e308},
    {"base_score": -5.0},
    {"sig_targets": [3715.0, 3600.0]},   # rung 2 behind entry
    {"sig_targets": [3715.0, 3715.0]},   # duplicate rung
    {"sig_broker_stop": 3800.0},         # broker stop wrong side
    {"sig_score": 1e9},
    {"sig_atr": 1e308},
    {"context": {"direction": -1}},      # facts contradict signal
    {"thesis": "ok\nforged journal line"},
    {"exit_reason": "target\nforged"},
    {"sig_timestamp": DF.index[9] + pd.Timedelta(days=30)},
])
def test_candidate_forgeries_dropped_at_emission(kw):
    fake = _Fake()
    fake.payload = _cand(**kw)
    assert fake.candidates(CTX) == []


def test_honest_candidate_kept_and_snapshotted():
    fake = _Fake()
    cand = _cand()
    fake.payload = cand
    out = fake.candidates(CTX)
    assert len(out) == 1
    # Post-emission alias mutation must not rewrite the kept trade.
    cand.outcome.signal.direction = -1
    cand.outcome.signal.entry_ref = 1.0
    cand.outcome.r_net = 999.0
    cand.playbook = "qm_m5"
    assert out[0].direction == 1
    assert out[0].outcome.signal.entry_ref == 3700.0
    assert out[0].outcome.r_net == 1.0
    assert out[0].playbook == "fake_pb"


def test_live_signal_future_t_and_snapshot():
    class LiveFake(Playbook):
        name = "live_fake"
        live = True
        description = "d"
        context_description = "c"
        sig = None

        def candidates(self, ctx):
            return []

        def live_signal(self, states, t, df=None):
            return [self.sig]
    pb = LiveFake()
    pb.sig = _sig(kind="live_fake", index=999,
                  timestamp=DF.index[9] + pd.Timedelta(days=30))
    assert pb.live_signal([], 999, DF) == []
    pb.sig = _sig(kind="live_fake")
    out = pb.live_signal([], 5, DF)
    assert len(out) == 1
    pb.sig.direction = -1
    assert out[0].direction == 1


# ------------------------------------------------------ forged restore
def test_import_state_cannot_restamp_identity():
    class Stateful(Playbook):
        name = "stateful"
        live = True
        description = "d"
        context_description = "c"

        def candidates(self, ctx):
            return []

        def import_state(self, state):
            self.name = state.get("name", self.name)
            self.live = state.get("live", True)
            self.regime_scope = state.get("regime_scope", "trend")
            self._processed = state.get("_processed", -1)
    st = Stateful()
    st.import_state({"name": "qm_m5", "live": False,
                     "regime_scope": "range", "_processed": 7})
    assert st.name == "stateful"
    assert st.live is True
    assert st.regime_scope == "trend"
    assert st._processed == 7


def test_export_state_duplicate_keys_absent():
    class Exporter(Playbook):
        name = "exporter"
        live = True
        description = "d"
        context_description = "c"

        def candidates(self, ctx):
            return []

        def export_state(self):
            return {EvilStr("pending"): [], "pending": [{"x": 1}]}
    assert Exporter().export_state() == {}


# ------------------------------------------------------------ evaluate
class _Voter(Playbook):
    live = True
    description = "d"
    context_description = "c"
    found: ClassVar = {"score": 50.0, "invalidation": 3690.0,
             "costs": {"spread": 0.24}, "entry": 3700.0,
             "stop": 3690.0, "target": 3715.0}

    def candidates(self, ctx):
        return []

    def _tactical_pattern(self, bars, direction, trigger_ctx):
        return dict(self.found)


def test_evaluate_epsilon_and_huge_costs_invalid():
    v = _Voter()
    v.name = "voter"
    v.found = {**_Voter.found, "target": 3700.0 + 1e-12}
    assert v.evaluate(None, {"direction": 1}).status == "invalid"
    v.found = {**_Voter.found, "costs": {"spread": 1e308}}
    assert v.evaluate(None, {"direction": 1}).status == "invalid"
    v.found = dict(_Voter.found)
    assert v.evaluate(None, {"direction": 1}).status == "valid"


def test_evaluate_all_respelled_names_one_vote():
    voters = []
    for name in ("qm_m5", "qm_m5 ", "QM_M5", "qm_m5\n"):
        v = _Voter()
        v.name = name
        voters.append(v)
    verdicts = evaluate_all_playbooks(
        voters, None, {"direction": 1})
    valid = [v for v in verdicts if v.status == "valid"]
    assert len(valid) == 1


# --------------------------------------------------------------- common
def test_common_evil_float_array_and_epsilon_sim():
    class EvilFloat(float):
        def __float__(self):
            return 9999.0
    assert _float_array([EvilFloat(1.0), 2.0]) is None
    assert simulate_exit(
        1, 3700.0, 3700.0 - 1e-9, 3700.0 - 5e-10,
        3700.0 + 1.5e-9, [3700.0] * 5, [3701.0] * 5,
        [3699.0] * 5, [3700.0] * 5, 0) is None


def test_promotion_verdict_coherence():
    assert promotion_verdict(
        {"trades": 10 ** 30, "total_r": 1e308,
         "pf": float("inf")})[0] is False
    assert promotion_verdict(
        {"trades": 30, "total_r": 1.0, "pf": 2.0, "wins": 0,
         "losses": 30, "win_rate": 0.0})[0] is False
    assert promotion_verdict(
        {"trades": 30, "total_r": 3.0, "pf": 1.5, "wins": 18,
         "losses": 12, "win_rate": 0.6, "avg_r": 0.1})[0] is True


def test_confirmed_swings_impossible_bar_and_caps():
    h = [3700.0] * 20
    low = [3699.0] * 20
    h[10], low[10] = 3710.0, 3720.0  # high < low at the centre
    highs, _ = confirmed_swings(h, low, 16, n=3)
    assert all(i != 10 for i, _ in highs)
    assert confirmed_swings(h, low, 16, n=10 ** 9) == ([], [])


def test_avg_body_and_frame_scale():
    assert avg_body([3700.0] * 5, [3699.0] * 5, 5) == 1.0
    denormal = pd.DataFrame(
        {"open": [5e-324], "high": [5e-324], "low": [5e-324],
         "close": [5e-324]})
    assert sound_ohlc_frame(denormal) is False
    dup_time = _frame()
    dup_time["time"] = dup_time.index
    dup_time = pd.concat([dup_time, dup_time[["time"]]], axis=1)
    assert sound_ohlc_frame(dup_time) is False
    assert canonical_instrument("XAUUSD\n") == ""
    assert canonical_instrument("XAUUSDm") == "XAUUSD"


# --------------------------------------------------------------- earner
def _earner_facts(**kw):
    facts = {"entry": 3700.0, "stop": 3690.0, "target": 3715.0,
             "direction": 1,
             "breaker_seq": {"trigger": "breaker",
                             "conviction": 5.0}}
    facts.update(kw)
    return facts


def test_earner_gate_epsilon_duplicate_wrong_symbol():
    pb = BreakerSeqPlaybook()
    sig = _sig(kind="breaker_seq")
    assert pb.check_live_signal(sig, CTX, _earner_facts())[0] is True
    eps = _earner_facts(stop=3699.9999999,
                        target=3700.0 + 1.5e-7)
    assert pb.check_live_signal(sig, CTX, eps)[0] is False
    dup = _earner_facts()
    dup[EvilStr("direction")] = -1
    assert pb.check_live_signal(sig, CTX, dup)[0] is False
    respelled = _earner_facts()
    respelled["Direction"] = -1
    assert pb.check_live_signal(sig, CTX, respelled)[0] is False
    wrong = EngineContext(df=DF, states=[], years=1.0,
                          instrument="EURUSD")
    assert pb.check_live_signal(sig, wrong,
                                _earner_facts())[0] is False
    huge = _earner_facts(entry=1e308, stop=1e307, target=1.1e308)
    assert pb.check_live_signal(sig, CTX, huge)[0] is False


# ------------------------------------------------------------- registry
def test_registry_routes_completeness_139():
    specs = reg.PLAYBOOK_REGISTRY
    assert len(specs) == 139
    assert len(set(reg.PLAYBOOK_NAMES)) == 139
    parts = (reg.ROSTER_SPECS, reg.NATIVE_SPECS, reg.VOL_SPECS,
             reg.TREND_SPECS, reg.AUCTION_SPECS,
             reg.REVERSION_SPECS, reg.SESSION_SPECS)
    flat = [s.name for part in parts for s in part]
    assert sorted(flat) == sorted(reg.PLAYBOOK_NAMES)
    assert len(flat) == len(set(flat))  # disjoint partitions
    for spec in specs:
        assert spec.route in reg.ROUTES
        assert reg.order_route_for(spec.name) is not None
        assert spec.name in reg.MANAGEABLE_NAMES
        assert spec.playbook_class.live is True
        assert spec.playbook_class.name == spec.name
        assert spec.trigger_kind.endswith("_trigger_fire")
        assert spec.playbook_class in {
            getattr(P, n) for n in P.__all__
            if isinstance(getattr(P, n, None), type)}
    assert len(P.__all__) == len(set(P.__all__))
    orphans = {getattr(P, n).name for n in P.__all__
               if isinstance(getattr(P, n, None), type)
               and issubclass(getattr(P, n), Playbook)
               and getattr(P, n) is not Playbook
               and getattr(P, n) not in
               {s.playbook_class for s in specs}}
    # Documented unregistered losing engine only (registered_
    # earners docstring); any other orphan is dead-live.
    assert orphans == {"macd_momentum"}


def test_registry_spec_unicode_control_description_refused():
    spec = reg.spec_for("sweep_reversal")

    class Forged(type(spec.playbook_class)):
        name = "forged_pb"
        description = "honest\u200bforged"
    with pytest.raises(ValueError):
        reg.PlaybookSpec("forged_pb", Forged, "H1",
                         reg.ROUTE_H1_ROSTER)


# ------------------------------------------------- composed rehearsal
def test_composed_registry_roster_live_band_honest_vs_forged():
    spec = reg.spec_for("sweep_reversal")
    assert spec in reg.ROSTER_SPECS
    pb = spec.playbook_class()
    honest = _sig()
    assert signal_sane(honest, CTX) == (True, "")
    assert live_band_ok(honest, CTX) == (True, "")
    forged = _FlipDirection()
    forged.broker_stop = 1.0
    assert signal_sane(forged, CTX)[0] is False
    assert live_band_ok(forged, CTX)[0] is False
    assert pb.name == "sweep_reversal"
