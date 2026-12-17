"""Playbooks round7 slice B: hierarchy/sequence/owner/paul/qm/levels/fib.

Failing-first on base 4acd791: instance-shadowed hierarchy identity
traded a different measured shape under the registered name; the
M1-BOS entry mapped across a multi-day M5 gap to a stale close;
check_live_signal judged the context dict and never the signal;
Paul collectors accepted any labelled TF in the M15 slot; sequence
ctx arrays were forgeable (bool bias, string keylevel, longer-than-
frame arrays, wrong-TF frame) and two triggers minted duplicate
entries / entered after an intrabar stop cross or a consumed
target; owner BOS/FVG minted on corrupt bars; owner_shape read two
disagreeing clocks; QM daily bias read a wrong-TF frame and a
mutated bias; checklist evidence forged from respelled inputs; fib
helpers fabricated targets/excursions from junk; QM state restore
accepted future/duplicate/invalid triples and immortal conviction;
levels_qm H4 context accepted wrong-TF/stale frames; levels_h4
batch scan consumed live dedupe state and restored qm_prev could
confirm from the future; QM candidates accepted corrupt/wrong-TF
frames and mutated params identity.

Composed rehearsal: an honest hierarchy candidate mints; its
instance-shadowed twin mints nothing.
"""
import numpy as np
import pandas as pd

from goldenswing.playbooks import fib_extension as FIB
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import levels_h4 as LH
from goldenswing.playbooks import levels_qm as LQ
from goldenswing.playbooks import owner_method as OM
from goldenswing.playbooks import owner_shape as OS
from goldenswing.playbooks import paul_setups as PS
from goldenswing.playbooks import qm_checklist as QC
from goldenswing.playbooks import qm_m5 as QM
from goldenswing.playbooks import qm_m15_daily as QD
from goldenswing.playbooks import sequence_composition as SC
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.market_maker import Context
from goldenswing.playbooks.owner_method import Trigger


def _frame(n, freq, start="2026-01-01", base=4000.0, step=0.05):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + step * np.arange(n) + 2.0 * np.sin(np.arange(n) / 3.0)
    return pd.DataFrame({"time": idx, "open": c, "high": c + 0.1,
                         "low": c - 0.1, "close": c})


def _flat(n, freq, start="2026-01-01", base=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.full(n, base)
    return pd.DataFrame({"time": idx, "open": c, "high": c + 0.1,
                         "low": c - 0.1, "close": c})


def _ctx(df):
    return EngineContext(
        df=df.set_index(pd.DatetimeIndex(df["time"])),
        states=[], years=0.1, instrument="XAUUSD")


# ------------------------------------------------------- hierarchy
def _hier_pb(m5=None):
    """Macd hierarchy pb with a real M1 BOS after a setup; rising
    HTF frames pass the EMA bias honestly."""
    closes = [100.0] * 380 + [100.2, 100.4, 100.6, 100.8, 101.0,
                              100.6, 100.4, 100.4, 100.6, 100.9,
                              101.2, 101.8, 102.4, 103.0, 104.0,
                              105.0, 106.0, 106.2]
    m1 = pd.DataFrame({
        "time": pd.date_range("2026-03-02", periods=len(closes),
                              freq="1min", tz="UTC"),
        "open": closes, "high": np.array(closes) + 0.05,
        "low": np.array(closes) - 0.05, "close": closes})
    if m5 is None:
        m5 = _flat(400, "5min", "2026-03-01", base=101.5)
    pb = H.MacdHierM1Playbook()
    pb.set_frames(
        m5_df=m5, h1_df=_frame(400, "1h", "2026-02-20", base=90.0),
        h4_df=_frame(300, "4h", "2026-01-15", base=80.0),
        d1_df=_frame(300, "1D", "2025-06-01", base=50.0),
        m15_df=_flat(500, "15min", "2026-02-20", base=100.0),
        m1_df=m1)
    setup_t = m1["time"].iloc[382] + pd.Timedelta(minutes=1)
    pb._setups = lambda fr: [(setup_t, 1, 98.4, 100.6)]
    return pb, m5


def test_hierarchy_honest_candidate_mints_shadowed_twin_does_not():
    pb, m5 = _hier_pb()
    cands = pb.candidates(_ctx(m5))
    assert len(cands) == 1
    # Same instance, identity shadowed to a different (valid)
    # measured shape: it must not trade under macd_hier_m1.
    pb.trigger_kind = "m5_bos"
    assert pb.candidates(_ctx(m5)) == []
    pb2, m5b = _hier_pb()
    pb2.bias_kind = "ha"
    assert pb2.candidates(_ctx(m5b)) == []
    pb3, m5c = _hier_pb()
    pb3.shape = "fib"
    assert pb3.candidates(_ctx(m5c)) == []
    pb4, m5d = _hier_pb()
    pb4._scan_tail = {"M1": 0, "M15": -5, "H1": True}
    assert pb4.candidates(_ctx(m5d)) == []


def test_hierarchy_m1_bos_entry_across_m5_gap_refused():
    # M5 scan resumes two days after the BOS: the first M5 close
    # at/after the BOS is a stale price, not the measured entry.
    m5 = pd.concat([
        _flat(360, "5min", "2026-03-01", base=101.5),
        _flat(60, "5min", "2026-03-04", base=103.0)],
        ignore_index=True)
    pb, _ = _hier_pb(m5=m5)
    assert pb.candidates(_ctx(m5)) == []


def test_hierarchy_check_live_judges_signal_not_only_context():
    pb = H.MacdHierM1Playbook()
    facts = {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
             "direction": 1, "targets": [4015.0],
             pb.name: {"trigger": pb.shape, "bias": pb.bias_kind,
                       "ltf_trigger": pb.trigger_kind,
                       "measured": pb.measured}}

    class Sig:
        kind = "someone_else"
        direction = -1
        entry_ref = 5000.0
        invalidation = 5010.0
        targets = [4975.0]  # noqa: RUF012
        live_context = facts
    ok, _ = pb.check_live_signal(Sig(), None, facts)
    assert ok is False
    # Evidence keys absent entirely is not evidence.
    bare = dict(facts)
    bare[pb.name] = {}
    ok, _ = pb.check_live_signal(None, None, bare)
    assert ok is False


# ------------------------------------------------------------ paul
def test_paul_collectors_require_m15_slot_tf():
    h4 = H._prep_frame("H4", _frame(400, "4h", base=4000.0))
    assert PS.rbs_setups(h4) == []
    assert PS.left_shoulder_setups(h4) == []
    fr = {"M15": h4, "H4": h4, "D1": h4}
    assert PS.fresh_level_setups(fr) == []


def test_paul_identity_shadow_mints_nothing():
    pb = PS.RbsHaHierPlaybook()
    pb.paul_shape = "left_shoulder"
    pb.set_frames(m5_df=_flat(400, "5min", "2026-03-01"),
                  h1_df=_frame(400, "1h", "2026-02-20"),
                  h4_df=_frame(300, "4h", "2026-01-15"),
                  d1_df=_frame(300, "1D", "2025-06-01"),
                  m15_df=_frame(500, "15min", "2026-02-20"),
                  m1_df=_frame(3000, "1min", "2026-03-01"))
    assert pb.candidates(_ctx(_flat(400, "5min", "2026-03-01"))) == []


# -------------------------------------------------------- sequence
def _seq_frame(n=400, freq="15min"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq, tz="UTC")
    c = 4000.0 + np.arange(n) * 0.1
    return pd.DataFrame({"open": c, "high": c + 1.0, "low": c - 1.0,
                         "close": c}, index=idx)


def _seq_ctx(n=400, **kw):
    ctx = Context(bias=np.ones(n, dtype=int),
                  keylevel=np.ones(n, dtype=bool),
                  struct={}, bos_by_bar={350: [1]},
                  bias_htf=np.ones(n, dtype=int))
    for k, v in kw.items():
        setattr(ctx, k, v)
    return ctx


def _seq_trig(stop=3990.0, target=4100.0):
    return Trigger("ob_retest", 348, 1, 4034.8, stop, target)


def test_sequence_forged_ctx_mints_nothing():
    m15 = _seq_frame()
    trig = _seq_trig()
    # bool bias / string keylevel are respellings, not votes
    ctx = _seq_ctx(bias_htf=np.ones(400, dtype=bool),
                   bias=np.ones(400, dtype=bool))
    assert SC.sequence_triggers(m15, ctx, [trig])[0] == []
    ctx = _seq_ctx(keylevel=np.array(["false"] * 400))
    assert SC.sequence_triggers(m15, ctx, [trig])[0] == []
    # arrays longer than the frame are a different frame's state
    ctx = _seq_ctx(bias_htf=np.ones(500, dtype=int),
                   bias=np.ones(500, dtype=int),
                   keylevel=np.ones(500, dtype=bool))
    assert SC.sequence_triggers(m15, ctx, [trig])[0] == []
    # bos bucket junk must not crash or vote
    ctx = _seq_ctx(bos_by_bar={350: 1})
    assert SC.sequence_triggers(m15, ctx, [trig])[0] == []
    ctx = _seq_ctx(bos_by_bar={350.0: [True]})
    assert SC.sequence_triggers(m15, ctx, [trig])[0] == []
    # wrong-TF frame in the M15 slot
    m5 = _seq_frame(freq="5min")
    assert SC.sequence_triggers(m5, _seq_ctx(), [trig])[0] == []


def test_sequence_duplicate_and_consumed_entries_refused():
    m15 = _seq_frame()
    # two triggers, same entry bar/direction, different stops:
    # one opportunity, one vote
    out, _ = SC.sequence_triggers(
        m15, _seq_ctx(), [_seq_trig(3990.0), _seq_trig(3980.0)])
    assert len(out) <= 1
    # intrabar stop cross between trigger and entry kills
    bad = m15.copy()
    bad.iloc[349, bad.columns.get_loc("low")] = 3980.0
    out, _ = SC.sequence_triggers(bad, _seq_ctx(), [_seq_trig()])
    assert out == []
    # target already touched before entry: move consumed
    bad2 = m15.copy()
    bad2.iloc[349, bad2.columns.get_loc("high")] = 4200.0
    out, _ = SC.sequence_triggers(bad2, _seq_ctx(), [_seq_trig()])
    assert out == []


def test_conviction_threshold_must_be_positive():
    m15 = _seq_frame()
    out, _, _ = SC.conviction_sequence_triggers(
        m15, _seq_ctx(), [_seq_trig()], threshold=-100.0)
    assert out == []


# ----------------------------------------------------- owner method
def test_owner_bos_and_fvg_ignore_corrupt_bars():
    df = _frame(60, "5min", base=100.0, step=0.0)
    df.loc[40, "close"] = np.inf
    df.loc[40, "high"] = np.inf
    assert all(i != 40 for i, _d in OM.bos_events(df))
    df2 = _frame(60, "5min", base=100.0, step=0.0)
    df2.loc[30, ["open", "high", "low", "close"]] = np.inf
    df2.loc[31, "low"] = 200.0
    df2.loc[31, "high"] = 201.0
    df2.loc[31, "open"] = 200.5
    df2.loc[31, "close"] = 200.5
    assert all(i != 31 for i, *_ in OM.fvg_zones(df2))
    assert OM.bos_events(None) == []
    assert OM.fvg_zones(None) == []


def test_owner_simulate_truncated_horizon_not_timeout():
    df = _flat(50, "15min", base=100.0)
    trig = Trigger("fib", 40, 1, 100.0, 99.0, 110.0)
    sim = OM.simulate(df, trig, timeout=96)
    assert sim is None or sim["why"] != "timeout"


# ------------------------------------------------------ owner shape
def test_owner_shape_dual_clock_disagreement_refused():
    pb = OS.OwnerShapePlaybook()
    m15 = _frame(400, "15min", "2026-02-20")
    m15 = m15.set_index(pd.DatetimeIndex(m15["time"]))
    # time column shifted a day against the index: two clocks
    m15["time"] = m15.index + pd.Timedelta(days=1)
    pb.set_frames(_frame(3000, "5min", "2026-02-20"),
                  _frame(400, "1h", "2026-02-20"),
                  _frame(300, "4h", "2026-01-15"))
    ctx = EngineContext(df=m15, states=[], years=0.1,
                        instrument="XAUUSD")
    assert pb.candidates(ctx) == []


def test_owner_ema_identity_mode_override_refused():
    pb = OS.OwnerEmaDirPlaybook(direction_mode="sma_all_align")
    pb.set_frames(_frame(3000, "5min", "2026-02-20"),
                  _frame(400, "1h", "2026-02-20"),
                  _frame(300, "4h", "2026-01-15"))
    assert pb.candidates(_ctx(_frame(400, "15min", "2026-02-20"))) == []


def test_owner_shape_check_live_judges_signal():
    pb = OS.OwnerShapePlaybook()
    facts = {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
             "direction": 1,
             "owner_shape": {
                 "trigger": "breaker",
                 "direction_mode": pb.direction_mode,
                 "confirmation_mode": pb.confirmation_tf,
                 "direction_alignment": {
                     tf: {"direction": 1}
                     for tf in ("H4", "H1", "M15")},
                 "confirmation": {"pattern": "pin", "tf": "M15",
                                  "bar_index": 10},
                 "structure_shift": {"direction": 1,
                                     "bars_ago_m15": 1,
                                     "m5_index": 40}}}

    class Sig:
        kind = "owner_ema_dir"
        direction = -1
        entry_ref = 5000.0
        invalidation = 5010.0
        targets = [4975.0]  # noqa: RUF012
        live_context = facts
    ok, _ = pb.check_live_signal(Sig(), None, facts)
    assert ok is False


# ------------------------------------------------------------- qm
def test_qm_daily_bias_wrong_tf_and_mutated_bias():
    m15 = _frame(300, "15min", base=100.0, step=1.0)
    m15 = m15.set_index(pd.DatetimeIndex(m15["time"]))
    assert QD.d1_bias_from_frame(m15) == 0
    d1 = _frame(300, "1D", "2025-01-01", base=100.0, step=1.0)
    d1 = d1.set_index(pd.DatetimeIndex(d1["time"]))
    assert QD.d1_bias_from_frame(d1) == 1
    pb = QD.QMM15DailyPlaybook()
    pb.d1_bias = True
    assert pb.candidates(_ctx(_frame(400, "15min"))) == []
    pb.d1_bias = 2
    assert pb.candidates(_ctx(_frame(400, "15min"))) == []


def test_qm_checklist_forged_evidence_abstains():
    touch = QM._Touch(direction=1, touch_index=5, qm_level=100.0,
                      head=90.0, neckline=120.0, break_index=10,
                      p0_index=0, p1_index=2, p2_index=-4, atr=2.0,
                      tags="xxsweep_headxx")
    o = np.full(20, 100.0); h = o + 1; lo = o - 1; c = o.copy()
    ev = QC.checklist_evidence(touch, o, h, lo, c, htf_bias=True,
                               h4_level="false")
    assert "fast_return" not in ev["evidence"]  # wait is negative
    assert "sweep_head" not in ev["evidence"]
    assert "htf_agree" not in ev["evidence"]
    assert "h4_level" not in ev["evidence"]


def test_qm_state_restore_forgery_refused():
    pb = QM.QMM5Playbook()
    triple = {"direction": 1,
              "p0": {"index": 10, "price": 100.0, "side": -1},
              "p1": {"index": 20, "price": 110.0, "side": 1},
              "p2": {"index": 30, "price": 99.0, "side": -1},
              "sweep_head": False,
              "validity_log_odds": 1e9, "validity_bars": 5}
    # head (100) above QM level (99) for a long: invalid geometry,
    # future pivots vs processed, duplicates, immortal conviction
    pb.import_state({"processed": 25, "pivots": [],
                     "pending": [triple, dict(triple)],
                     "broken": [{"triple": triple, "break_index": 40,
                                 "displacement": False,
                                 "validity_log_odds": 1e9,
                                 "validity_bars": 5}]})
    assert pb._engine.pending == []
    assert pb._engine.broken == []


def test_qm_candidates_corrupt_frame_and_mutated_params():
    pb = QM.QMM5Playbook()
    bad = _frame(400, "5min")
    bad.loc[100, "close"] = np.inf
    bad.loc[100, "high"] = np.inf
    assert pb.candidates(_ctx(bad)) == []
    pb2 = QM.QMM5Playbook()
    from dataclasses import replace
    pb2.params = replace(pb2.params, min_target_r=0.0, kind="qm_d1")
    assert pb2.candidates(_ctx(_frame(400, "5min"))) == []


def test_qm_simulate_forged_touch_refused():
    o = np.full(50, 100.0); h = o + 5; lo = o - 5; c = o.copy()
    touch = QM._Touch(direction=2, touch_index=-1, qm_level=100.0,
                      head=90.0, neckline=120.0, break_index=1,
                      p0_index=0, p1_index=1, p2_index=2, atr=2.0,
                      min_target_r=float("nan"))
    assert QM._simulate(touch, o, h, lo, c) is None
    h2 = h.copy(); h2[10] = np.inf
    touch2 = QM._Touch(direction=1, touch_index=5, qm_level=100.0,
                       head=90.0, neckline=120.0, break_index=4,
                       p0_index=0, p1_index=1, p2_index=2, atr=2.0)
    assert QM._simulate(touch2, o, h2, lo, c) is None


# ----------------------------------------------------------- levels
def test_levels_qm_h4_context_wrong_tf_and_stale():
    m15 = _frame(400, "15min", "2026-02-20")
    m15 = m15.set_index(pd.DatetimeIndex(m15["time"]))
    cutoff = m15.index[-1] + pd.Timedelta(minutes=15)
    assert LQ.h4_level_context(m15, cutoff, 4000.0) is None
    h4 = _frame(200, "4h", "2025-01-01")
    h4 = h4.set_index(pd.DatetimeIndex(h4["time"]))
    stale_cutoff = h4.index[-1] + pd.Timedelta(days=60)
    assert LQ.h4_level_context(h4, stale_cutoff, 4000.0) is None
    assert LQ.h4_level_context(h4, "not-a-time", 4000.0) is None
    assert LQ.h4_level_context(h4, cutoff, "4000") is None


def test_levels_h4_batch_does_not_consume_live_dedupe():
    pb = LH.LevelsH4SupBuyPlaybook()
    pb._signalled.add((4000.0, 3))
    before = set(pb._signalled)
    m15 = _frame(400, "15min", "2026-02-20")
    h4 = _frame(300, "4h", "2026-01-15")
    pb.set_formation(h4.set_index(pd.DatetimeIndex(h4["time"])), "H4")
    pb.candidates(_ctx(m15))
    assert pb._signalled == before


def test_levels_h4_restored_qm_prev_from_future_refused():
    pb = LH.LevelsH4SupBuyPlaybook()
    touch = {"direction": 1, "touch_index": 999, "qm_level": 4000.0,
             "head": 3990.0, "neckline": 4020.0, "break_index": 990,
             "p0_index": 900, "p1_index": 950, "p2_index": 980,
             "atr": 2.0, "tags": [], "stop_buffer_atr": 0.25,
             "max_hold_bars": 16, "min_target_r": 1.0}
    pb.import_state({"processed": 100, "signalled": [[4000.0, 9999]],
                     "pivots": [], "pending": [], "broken": [],
                     "qm_prev": [touch]})
    assert pb._qm_prev == []
    h4 = _frame(300, "4h", "2026-01-15")
    pb.set_formation(h4.set_index(pd.DatetimeIndex(h4["time"])), "H4")
    assert pb._signalled == set()  # future formation bar pruned


def test_levels_h4_formation_tf_respelled_refused():
    pb = LH.LevelsH4SupBuyPlaybook()
    h4 = _frame(300, "4h", "2026-01-15")
    pb.set_formation(h4.set_index(pd.DatetimeIndex(h4["time"])), "h4")
    m15 = _frame(400, "15min", "2026-02-20")
    assert pb.candidates(_ctx(m15)) == []


# -------------------------------------------------------------- fib
def test_fib_helpers_junk_fabricates_nothing():
    bad = Trigger("fib", 10, 2, 100.0, 99.0, 110.0,
                  zone=(float("nan"), 0.0))
    assert not np.isfinite(FIB.impulse_leg(bad)) or \
        FIB.impulse_leg(bad) == 0.0
    assert FIB.extension_target(bad, float("inf")) != \
        FIB.extension_target(bad, float("inf")) or \
        FIB.extension_target(bad, float("inf")) == 0.0
    good = Trigger("fib", 100, 1, 100.0, 99.0, 110.0,
                   zone=(103.82, 107.64))
    # future / forged swings never become the structural target
    assert FIB.structural_target(
        good, [(99, 120.0, True), (90, float("inf"), 1),
               ("90", 115.0, 1), (90.5, 115.0, 1)]) is None
    h = np.full(50, 105.0); lo = np.full(50, 95.0)
    mae, mfe = FIB.excursions(h, lo, good, -1)
    assert (mae, mfe) == (0.0, 0.0)
    rows = [{"r": float("nan"), "tgt_r": 1.0, "mae_r": 0.0,
             "mfe_r": 0.0, "session": "asia", "why": "target"}]
    assert FIB.variant_stats(rows).get("n", 0) == 0
