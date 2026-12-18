"""Playbooks round9 slice A: candidate generation core.

Failing-first pins on base 9e8136a: earner/hierarchy generation
minted on a wrong instrument (only check_live_signal refused
EURUSD); hierarchy crashed (TypeError escaping the wrapper) on
a naive clock instead of failing closed; a junk sim result set
active_until and blocked later honest candidates; Candidate
properties raised on a raising outcome despite the totality
claim; _sound_candidate accepted hold_bars contradicting
exit-entry, context/live_context geometry stapled from a
different trade, junk entry_zone/factors/sweep_index, and
unbounded context payloads.  Composed rehearsals pin the
honest earner/hierarchy/native routes still mint and pass
their own live gate, read-only/CoW frames included.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    _sound_candidate,
)
from goldenswing.playbooks.owner_method import Trigger

IDX = pd.date_range("2026-01-01", periods=20, freq="h", tz="UTC")


def sig(**kw):
    base = {"direction": 1, "index": 5, "entry_ref": 3700.0,
            "invalidation": 3690.0, "broker_stop": 3690.0,
            "targets": [3715.0], "kind": "k", "score": 80.0,
            "atr": 5.0, "timestamp": IDX[5],
            "entry_zone": (3700.0, 3700.0), "factors": ["k"],
            "live_context": {}, "sweep_index": None}
    base.update(kw)
    return SimpleNamespace(**base)


def cand(**kw):
    outcome = Outcome(
        signal=kw.pop("signal", sig()),
        entry_index=kw.pop("entry_index", 5),
        exit_index=kw.pop("exit_index", 6),
        r_net=kw.pop("r_net", 1.0),
        hold_bars=kw.pop("hold_bars", 1),
        exit_reason=kw.pop("exit_reason", "target"))
    return Candidate(kw.pop("playbook", "pb_a"), outcome,
                     kw.pop("base_score", 80.0),
                     kw.pop("thesis", "thesis"),
                     kw.pop("context", {}))


def frame(n=400, freq="15min", tz="UTC", price=3700.0):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq, tz=tz)
    c = np.linspace(price, price + 40, n)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c}, index=idx)


# ------------------------------------------------ candidate dataclass

def test_honest_candidate_sound():
    assert _sound_candidate(cand(), "pb_a", 20)


@pytest.mark.parametrize("hold", [0, 2, 999])
def test_hold_bars_must_match_exit_minus_entry(hold):
    assert not _sound_candidate(cand(hold_bars=hold), "pb_a", 20)


def test_hold_bars_signal_anchored_span_is_honest():
    # Battery53: harness/market producers stamp hold as
    # exit-signal (entry is the next bar's open), fill-anchored
    # producers as exit-entry.  Both exact spans pass; a value
    # between them is still forged.
    assert _sound_candidate(
        cand(entry_index=6, exit_index=10, hold_bars=5),
        "pb_a", 20)  # exit - signal(5)
    assert _sound_candidate(
        cand(entry_index=6, exit_index=10, hold_bars=4),
        "pb_a", 20)  # exit - entry
    assert not _sound_candidate(
        cand(entry_index=8, exit_index=10, hold_bars=3),
        "pb_a", 20)  # neither span (2 nor 5)


@pytest.mark.parametrize("context", [
    {"entry": 3000.0, "stop": 2990.0, "target": 3015.0,
     "direction": 1},
    {"entry": "junk"},
    {"stop": 3800.0},
    {"invalidation": 3800.0},
    {"target": 9999.0},
    {"targets": [9999.0]},
    {"targets": "junk"},
    {"targets": [3715.0, 3720.0]},
])
def test_context_geometry_must_match_signal(context):
    assert not _sound_candidate(cand(context=context), "pb_a", 20)


def test_context_stop_may_name_broker_stop():
    c = cand(signal=sig(invalidation=3692.0, broker_stop=3690.0),
             context={"entry": 3700.0, "stop": 3690.0,
                      "target": 3715.0, "direction": 1})
    assert _sound_candidate(c, "pb_a", 20)


@pytest.mark.parametrize("live", [
    {"entry": 3000.0, "direction": 1},
    {"direction": -1},
    {"target": 9999.0},
    "junk",
    {"x": "A" * 20000},
])
def test_live_context_must_match_signal_and_be_bounded(live):
    assert not _sound_candidate(
        cand(signal=sig(live_context=live)), "pb_a", 20)


@pytest.mark.parametrize("zone", [
    "junk", (3710.0, 3690.0), (-1.0, 3700.0),
    (float("nan"), 3700.0), (3700.0,), (1.0, 1e7),
    (3700.0, float("inf")), [3700.0, "x"],
])
def test_entry_zone_must_be_ordered_prices(zone):
    assert not _sound_candidate(
        cand(signal=sig(entry_zone=zone)), "pb_a", 20)


@pytest.mark.parametrize("factors", [
    "junk", [123], [None], ["a\nb"], ["x"] * 100,
    ["x" * 200], [""], 123,
])
def test_factors_must_be_bounded_clean_text(factors):
    assert not _sound_candidate(
        cand(signal=sig(factors=factors)), "pb_a", 20)


@pytest.mark.parametrize("sweep", [-1, 6, 999, "5", True, 1.5])
def test_sweep_index_must_be_causal_bar(sweep):
    assert not _sound_candidate(
        cand(signal=sig(sweep_index=sweep)), "pb_a", 20)


def test_sweep_index_at_signal_bar_ok():
    assert _sound_candidate(
        cand(signal=sig(sweep_index=5)), "pb_a", 20)


@pytest.mark.parametrize("context", [
    {"x": "A" * 20000},
    {"x": list(range(5000))},
    {"x": eval("[" * 30 + "]" * 30)},
])
def test_context_payload_bounded(context):
    assert not _sound_candidate(cand(context=context), "pb_a", 20)


def test_candidate_properties_total_on_raising_outcome():
    class Boom:
        @property
        def signal(self):
            raise RuntimeError("boom")

        @property
        def entry_index(self):
            raise RuntimeError("boom")

    c = Candidate("pb_a", Boom(), 80.0, "t", {})
    assert c.signal_index == -1
    assert c.direction == 0
    assert c.entry_index == -1


def test_emission_list_capped():
    class Flood(Playbook):
        name = "flood9a"

        def candidates(self, ctx):
            return [cand(playbook="flood9a")] * 200000

    pb = Flood()
    ctx = EngineContext(df=frame(20, "1h"), states=[], years=1.0)
    assert pb.candidates(ctx) == []
    assert "emission" in pb.last_error


# ------------------------------------------------ earner generation

def _earner(monkeypatch, triggers):
    pb = RE.KijunBouncePlaybook()
    pb.set_frames(m5_df=frame(400, "5min"), h1_df=frame(400, "1h"),
                  h4_df=frame(400, "4h"),
                  m15_df=frame(400, "15min"))
    monkeypatch.setattr(RE.KijunBouncePlaybook, "_triggers",
                        lambda self, scan: triggers)
    return pb


def _trig(idx=390, entry=3739.0):
    return (Trigger("kijun_bounce", idx, 1, entry, entry - 10,
                    entry + 15), {"trigger": "x"})


@pytest.mark.parametrize("instrument", ["EURUSD", "", "XAUJPY"])
def test_earner_generation_refuses_wrong_instrument(
        monkeypatch, instrument):
    pb = _earner(monkeypatch, [_trig()])
    ctx = EngineContext(df=frame(400, "15min"), states=[],
                        years=1.0, instrument=instrument)
    assert pb.candidates(ctx) == []
    assert "instrument" in pb.last_error


def test_earner_honest_mints_and_passes_live_gate(monkeypatch):
    pb = _earner(monkeypatch, [_trig()])
    ctx = EngineContext(df=frame(400, "15min"), states=[],
                        years=1.0, instrument="XAUUSDm")
    out = pb.candidates(ctx)
    assert len(out) == 1
    ok, why = pb.check_live_signal(
        out[0].outcome.signal, ctx, out[0].context)
    assert ok, why


def test_earner_junk_sim_why_does_not_block_later(monkeypatch):
    pb = _earner(monkeypatch, [_trig(380, 3738.0),
                               _trig(395, 3739.5)])
    real = RE.simulate
    calls = {"n": 0}

    def fake(df, trig, spread=0.24, timeout=96):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"r": 1.0, "exit": 399, "why": "bad\nwhy"}
        return real(df, trig, spread=spread, timeout=timeout)

    monkeypatch.setattr(RE, "simulate", fake)
    ctx = EngineContext(df=frame(400, "15min"), states=[],
                        years=1.0, instrument="XAUUSD")
    out = pb.candidates(ctx)
    assert [c.signal_index for c in out] == [395]


def test_roster_hier_refuses_wrong_instrument(monkeypatch):
    pb = RE.FvgMidlineHierPlaybook()
    pb.set_frames(m5_df=frame(400, "5min"), h1_df=frame(400, "1h"),
                  h4_df=frame(400, "4h"), d1_df=frame(400, "1D"))
    ctx = EngineContext(df=frame(400, "1h"), states=[], years=1.0,
                        instrument="EURUSD")
    assert pb.candidates(ctx) == []
    assert "instrument" in pb.last_error


# ------------------------------------------------ hierarchy generation

class ProbeHier(H.FibHierM1Playbook):
    name = "probe_hier9a"
    trigger_kind = "setup_close"


def _hier(monkeypatch, tz="UTC", setups=None, sim=None):
    pb = ProbeHier()
    pb.set_frames(m5_df=frame(400, "5min", tz=tz),
                  h1_df=frame(400, "1h", tz=tz),
                  h4_df=frame(400, "4h", tz=tz),
                  d1_df=frame(400, "1D", tz=tz),
                  m15_df=frame(400, "15min", tz=tz),
                  m1_df=frame(2000, "1min", tz=tz))
    t = pd.Timestamp("2026-01-01", tz=tz) + pd.Timedelta(
        minutes=5 * 391)
    monkeypatch.setattr(
        H._HierarchyBase, "_setups",
        lambda self, fr: setups if setups is not None
        else [(t, 1, 3729.0, 3739.0)])
    monkeypatch.setattr(H._HierarchyBase, "_bias_ok",
                        lambda self, fr, t, d: True)
    if sim is not None:
        monkeypatch.setattr(H, "simulate", sim)
    return pb


@pytest.mark.parametrize("instrument", ["EURUSD", ""])
def test_hierarchy_generation_refuses_wrong_instrument(
        monkeypatch, instrument):
    pb = _hier(monkeypatch)
    ctx = EngineContext(df=frame(400, "5min"), states=[],
                        years=1.0, instrument=instrument)
    assert pb.candidates(ctx) == []
    assert "instrument" in pb.last_error


def test_hierarchy_honest_mints_and_passes_live_gate(monkeypatch):
    pb = _hier(monkeypatch)
    ctx = EngineContext(df=frame(400, "5min"), states=[],
                        years=1.0, instrument="XAUUSD")
    out = pb.candidates(ctx)
    assert len(out) == 1
    ok, why = pb.check_live_signal(
        out[0].outcome.signal, ctx, out[0].context)
    assert ok, why


def test_hierarchy_naive_clock_fails_closed_not_crash(monkeypatch):
    pb = _hier(monkeypatch, tz=None)
    ctx = EngineContext(df=frame(400, "5min", tz=None), states=[],
                        years=1.0, instrument="XAUUSD")
    assert pb.candidates(ctx) == []
    assert pb.last_error


def test_hierarchy_junk_sim_does_not_block_later(monkeypatch):
    t1 = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(
        minutes=5 * 381)
    t2 = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(
        minutes=5 * 396)
    calls = {"n": 0}

    def fake(df, trig, spread=0.24, timeout=96):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"r": 1e9, "exit": 10 ** 6, "why": "target"}
        return {"r": 0.5, "exit": trig.index + 1, "why": "timeout"}

    pb = _hier(monkeypatch,
               setups=[(t1, 1, 3728.0, 3738.0),
                       (t2, 1, 3729.5, 3739.5)],
               sim=fake)
    ctx = EngineContext(df=frame(400, "5min"), states=[],
                        years=1.0, instrument="XAUUSD")
    out = pb.candidates(ctx)
    assert [c.signal_index for c in out] == [395]


def test_hierarchy_epsilon_risk_spread_zero_mints_nothing(
        monkeypatch):
    t = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(
        minutes=5 * 391)
    pb = _hier(monkeypatch,
               setups=[(t, 1, 3739.097744360902 - 1e-7, 3739.0)])
    pb.spread = 0.0
    ctx = EngineContext(df=frame(400, "5min"), states=[],
                        years=1.0, instrument="XAUUSD")
    assert pb.candidates(ctx) == []


# ------------------------------------------------ composed / native

def test_native_route_registry_earner_honest(monkeypatch):
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY, ROUTE_NATIVE
    native = [s for s in PLAYBOOK_REGISTRY
              if s.route == ROUTE_NATIVE]
    assert native
    assert all(s.playbook_class is not None for s in native)


def test_readonly_cow_frame_earner_scan(monkeypatch):
    pb = _earner(monkeypatch, [_trig()])
    df = frame(400, "15min")
    with pd.option_context("mode.copy_on_write", True):
        ctx = EngineContext(df=df, states=[], years=1.0,
                            instrument="XAUUSD")
        before = ctx.df.copy(deep=True)
        out = pb.candidates(ctx)
    assert len(out) == 1
    pd.testing.assert_frame_equal(ctx.df, before)
