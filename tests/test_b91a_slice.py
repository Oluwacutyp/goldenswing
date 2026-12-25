"""Battery91 slice A: round14 emission gates vs honest evidence.

Playbooks round14 (8645718) dead-lived honest emission two
ways, and the auction / reversion / mean-reversion /
narrative / turtle families all went empty:

- ``_facts_dissent_ok`` judged EVERY nested canon key as a
  trade declaration.  Honest evidence is recorded precisely
  because it can disagree: the reversion divergence read
  (direction 0 / against the fade), the auction
  contradicting-momentum read (probe direction beside a
  fade), and the narrative zone's ``side="support"``.
  The settled
  semantics are the twin scan's (battery78): top level and
  trade-describing wrappers judged whole, a nested dict
  with >= 2 canon facts judged whole, a lone nested canon
  fact is evidence.  Respelled keys and encoded geometry
  text still refuse anywhere.
- The hair-geometry floor was invented at entry*5e-5
  (0.10-0.21 on gold), above every producer's own 1e-5
  floor: an auction acceptance target 0.067 ahead of entry
  and a turtle FVG invalidation 0.205 from entry 4210 both
  vanished at emission.  The floor is entry*1e-5; hair
  geometry (0.01 at 4000) still refuses, and sub-floor
  economics still refuse at the R-floor/friction gates.
"""
import pandas as pd

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import base as B
from goldenswing.playbooks import common as C

IDX = pd.date_range("2026-01-05", periods=60, freq="h", tz="UTC")


def _sig(**kw):
    sig = GoldenSignal(
        index=59, timestamp=IDX[59], direction=-1, score=64.0,
        kind="k", factors=["honest"],
        entry_zone=(2003.5, 2003.5), entry_ref=2003.5,
        invalidation=2010.0, targets=[2000.0], atr=3.0)
    for k, v in kw.items():
        setattr(sig, k, v)
    return sig


def _sound(context, sig=None):
    out = Outcome(signal=sig or _sig(), entry_index=59,
                  exit_index=59, r_net=0.5, hold_bars=0,
                  exit_reason="target")
    cand = B.Candidate("b91a", out, 64.0, "thesis", context)
    return B._sound_candidate(cand, "b91a", 60)


def test_honest_evidence_contexts_emit():
    # Reversion divergence: inactive (0) or against the fade.
    assert _sound({"divergence": {
        "verdict": "none", "family": None, "direction": 0,
        "source": "frame"}}) is True
    assert _sound({"divergence": {
        "verdict": "against", "family": "rsi",
        "direction": 1, "source": "situation"}}) is True
    # Auction contradicting momentum: probe direction (+1)
    # beside a short fade.
    assert _sound({"contradicting": {"momentum": {
        "state": "sustained", "net_atr": 1.2,
        "efficiency": 0.8, "direction": 1}}}) is True
    # Narrative zone: side is support/resistance, with the
    # zone's own score beside it.
    assert _sound({"zone": {
        "level": 1995.0, "tf": "H4", "side": "support",
        "score": 80.0}}) is True
    # r_floor's assessed first target (auction acceptance:
    # 0.067 ahead of entry, decision refuse) rides beside
    # the signal it assessed.
    assert _sound({"r_floor": {
        "decision": "refuse", "first_target": 2003.5667,
        "first_net_r": 0.02, "planned_target": None,
        "planned_net_r": 0.0, "reason": "r_floor: refuse"}},
        sig=_sig(direction=1, invalidation=2000.53,
                 targets=[2003.5667, 2004.7125])) is True
    # Rotation label targets and absent score stand.
    assert _sound({"rotation": {"first_target": "poc",
                                "second_target":
                                    "opposite_edge"}}) is True
    assert _sound({"score": None, "atr": 0.0}) is True


def test_forged_dissent_still_refuses():
    # Top-level twins beside exact geometry.
    assert _sound({"direction": 1}) is False
    assert _sound({"dir": 1}) is False
    assert _sound({"score": 999.0}) is False
    assert _sound({"index": 9999}) is False
    # Wrapper containers are trade descriptions, however lone.
    assert _sound({"meta": {"direction": 1}}) is False
    assert _sound({"payload": {"direction": 1}}) is False
    assert _sound({"meta": {"payload": {
        "direction": 1}}}) is False
    # A nested dict with >= 2 canon facts is a second trade.
    assert _sound({"leg": {"direction": 1,
                           "entry": 40.0}}) is False
    assert _sound({"leg": {"direction": -1,
                           "entry": 40.0}}) is False
    # Respelled canon keys and encoded geometry text refuse
    # anywhere, evidence-shaped or not.
    assert _sound({"evidence": {"\u0435ntry": 40.0}}) is False
    assert _sound({"note": '{"direction": 1}'}) is False
    assert _sound({"note": "direction=1 entry=40"}) is False
    # The agreeing nested trade description stands.
    assert _sound({"leg": {"direction": -1,
                           "entry": 2003.5}}) is True


def test_hair_floor_is_the_producer_floor():
    # Honest geometry inside the old 5e-5 floor emits: an
    # auction first target 0.067 ahead of entry 2003.5, a
    # turtle invalidation 0.205 from entry 4210.
    assert B._sound_signal(
        _sig(direction=1, entry_ref=2003.5,
             entry_zone=(2003.5, 2003.5),
             invalidation=2000.53,
             targets=[2003.5667, 2004.7125]), 59) is True
    assert B._sound_signal(
        _sig(direction=-1, entry_ref=4209.935,
             entry_zone=(4209.935, 4209.935),
             invalidation=4210.14,
             targets=[4187.77], atr=12.35), 59) is True
    # Hair geometry still refuses (0.01 at 4000).
    assert B._sound_signal(
        _sig(direction=1, entry_ref=4000.0,
             entry_zone=(4000.0, 4000.0),
             invalidation=3999.99, targets=[4010.0],
             atr=5.0), 59) is False
    assert B._sound_signal(
        _sig(direction=1, entry_ref=4000.0,
             entry_zone=(4000.0, 4000.0),
             invalidation=3995.0, targets=[4000.01],
             atr=5.0), 59) is False
    # simulate_exit books the honest turtle geometry and
    # still books no R for hair geometry.
    import numpy as np
    n = 60
    o = np.full(n, 4209.935)
    h, low, c = o + 2, o - 30, o.copy()
    out = C.simulate_exit(-1, 4209.935, 4224.71, 4210.14,
                          4187.77, o, h, low, c, 10)
    assert out is not None and out[2] == "target"
    o = np.full(n, 4000.0)
    h, low, c = o + 2, o - 2, o.copy()
    h[11], low[11], c[11] = 4000.02, 3999.0, 4000.01
    assert C.simulate_exit(1, 4000.0, 3995.0, 3995.0,
                           4000.01, o, h, low, c, 10) is None
