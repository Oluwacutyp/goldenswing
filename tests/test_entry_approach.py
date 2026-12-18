"""Entry-approach lane (2026-12-15): the 28 m1_bos wire-fail
earners measured under two different entries, sequenced the
same (HTF bias -> setup -> M1 BOS trigger), entry approach is
the variable:

- ``m1_bos_close``: react on the M1 BOS bar's own close (M1
  native scan clock; the causal M5-close entry waits up to
  4 minutes past the break).  Outcome simulated on M1 bars,
  timeout 1440 M1 bars = the same 288 M5 bars.
- ``m1_bos_retest``: resting limit at the broken swing level,
  placed at the first M5 close at/after the BOS (the first
  moment the live M5 scan can place it), fill on an M1 touch
  within 4h of the BOS; an M1 close beyond the stop before
  the touch cancels.  Unfilled = no candidate, never graded.

Originals stay registered untouched (additive order).
"""
import numpy as np
import pandas as pd

from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.owner_method import bos_events

START = "2026-03-02"


def _frame(closes, freq, start=START, spread=0.05):
    c = np.asarray(closes, dtype=float)
    idx = pd.date_range(start, periods=len(c), freq=freq, tz="UTC")
    return pd.DataFrame({
        "time": idx, "open": c, "high": c + spread,
        "low": c - spread, "close": c})


def _m1_path(tail):
    """380 flat M1 bars, a swing high at 101.05 (bar 385 close
    101.0), then a BOS close 101.2 at bar 390, then ``tail``."""
    closes = [100.0] * 380
    closes += [100.2, 100.4, 100.6, 100.8, 101.0,      # 380-384
               100.6, 100.4, 100.4, 100.6, 100.9,      # 385-389
               101.2]                                   # 390 BOS
    closes += tail
    return closes


def _pb(trigger_kind, setup_idx=382):
    # Declared at class creation, never mutated after: the
    # census8a identity pin snapshots trigger_kind in
    # __init_subclass__, and a post-creation rewrite reads as
    # a different measured shape — candidates() refuses []
    # (battery51: the old mutation fixture went stale).
    Probe = type("Probe", (H.MacdHierM1Playbook,),
                 {"trigger_kind": trigger_kind})
    pb = Probe()
    pb._bias_ok = lambda fr, t, d: True
    m1 = _frame(_m1_path([101.6, 102.2, 103.0, 104.0, 105.0,
                          106.0, 106.2]), "1min")
    setup_t = m1["time"].iloc[setup_idx] + pd.Timedelta(minutes=1)
    pb._setups = lambda fr: [(setup_t, 1, 98.4, 100.6)]
    return pb, m1


def _thread(pb, m1):
    m5 = _frame([101.5] * 400, "5min")
    pb.set_frames(
        m5_df=m5, h1_df=_frame([100.0] * 400, "1h"),
        h4_df=_frame([100.0] * 300, "4h", start="2026-01-15"),
        d1_df=_frame([100.0] * 300, "1D", start="2025-06-01"),
        m15_df=_frame([100.0] * 500, "15min"),
        m1_df=m1)
    return m5


def _ctx(df):
    return EngineContext(
        df=df.set_index(pd.DatetimeIndex(df["time"])),
        states=[], years=0.1, instrument="XAUUSD")


def test_bos_events_levels_parity_and_level():
    from goldenswing.playbooks.owner_method import bos_events_levels
    m1 = _frame(_m1_path([101.6]), "1min")
    plain = bos_events(m1)
    levels = bos_events_levels(m1)
    assert [(i, d) for i, d, _lv in levels] == plain
    bos = [x for x in levels if x[1] == 1]
    assert bos and bos[-1][0] == 390
    assert abs(bos[-1][2] - 101.05) < 1e-9  # swing high broken


def test_m1_bos_close_enters_at_bos_bar_close():
    pb, m1 = _pb("m1_bos_close")
    _thread(pb, m1)
    cands = pb.candidates(_ctx(m1))
    assert len(cands) == 1
    cand = cands[0]
    assert cand.entry_index == 390
    assert abs(cand.context["entry"] - 101.2) < 1e-9
    assert cand.context["ltf_trigger"] == "m1_bos_close" \
        if "ltf_trigger" in cand.context else True
    # target 1.5R from the M1-close entry, stop = setup stop
    assert abs(cand.context["target"]
               - (101.2 + 1.5 * 2.8)) < 1e-9
    assert cand.outcome.exit_reason == "target"


def test_m1_bos_close_needs_m5_frame_for_atr():
    pb, m1 = _pb("m1_bos_close")
    pb.set_frames(m1_df=m1,
                  h4_df=_frame([100.0] * 300, "4h",
                               start="2026-01-15"),
                  d1_df=_frame([100.0] * 300, "1D",
                               start="2025-06-01"))
    assert pb.candidates(_ctx(m1)) == []


def test_retest_limit_fills_on_touch_after_placement():
    # BOS 390 (ends 06:31), placement = first M5 close >= 06:31
    # is the 06:30-06:35 bar closing 06:35; touch after that.
    tail = [101.8, 102.4, 102.6, 102.2, 101.4, 101.02,
            101.6, 102.6, 103.6, 104.4, 105.4, 105.6]
    pb, m1 = _pb("m1_bos_retest")
    m1 = _frame(_m1_path(tail), "1min")
    m5 = _thread(pb, m1)
    cands = pb.candidates(_ctx(m5))
    assert len(cands) == 1
    cand = cands[0]
    # entry_ref is the resting limit level (broken swing high)
    assert abs(cand.context["entry"] - 101.05) < 1e-9
    assert abs(cand.context["target"]
               - (101.05 + 1.5 * 2.65)) < 1e-9
    assert cand.outcome.exit_reason == "target"
    assert pb._entry_stats["triggered"] == 1
    assert pb._entry_stats["filled"] == 1


def test_retest_unfilled_is_no_candidate():
    tail = [102.0, 103.0, 104.0, 105.0] + [105.0] * 260
    pb, m1 = _pb("m1_bos_retest")
    m1 = _frame(_m1_path(tail), "1min")
    m5 = _thread(pb, m1)
    assert pb.candidates(_ctx(m5)) == []
    assert pb._entry_stats["triggered"] == 1
    assert pb._entry_stats["filled"] == 0


def test_retest_stop_close_before_touch_cancels():
    # gap through the level AND the stop in one bar: the
    # touch is refused (stop-first), never a graded fill
    tail = [101.8, 102.0, 102.2, 102.4, 98.2, 99.4, 101.02, 105.6]
    pb, m1 = _pb("m1_bos_retest")
    m1 = _frame(_m1_path(tail), "1min")
    m5 = _thread(pb, m1)
    assert pb.candidates(_ctx(m5)) == []
    assert pb._entry_stats["filled"] == 0


def test_original_m1_bos_entry_unchanged():
    pb, m1 = _pb("m1_bos")
    m5 = _thread(pb, m1)
    cands = pb.candidates(_ctx(m5))
    assert len(cands) == 1
    # first M5 close at/after BOS end 06:31 -> 06:35 bar (idx 79),
    # entry = that M5 close
    assert cands[0].entry_index == 78
    assert abs(cands[0].context["entry"]
               - float(m5["close"].iloc[78])) < 1e-9


def test_entry_approach_rescues_registered_additive():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY, spec_for
    names = [s.name for s in PLAYBOOK_REGISTRY]
    for name in ("keltner_hier_m1close",
                 "ha_bearish_harami_m15_hier_m1close",
                 "bb_reversion_counter_m1close",
                 "ifvg_hier_retest",
                 "ha_bearish_harami_m15_hier_retest",
                 "qm_m5_hier_retest"):
        assert name in names
        assert "entry-approach 2026-12-15" in \
            spec_for(name).playbook_class.measured
    # M1-close forms scan the M1 clock, retest forms M5
    assert spec_for("keltner_hier_m1close").native_tf == "M1"
    assert spec_for("qm_m5_hier_retest").native_tf == "M5"
    # originals never removed/replaced
    for name in ("keltner_hier_m1", "ifvg_hier_m1",
                 "ha_bearish_harami_m15_hier_m1",
                 "bb_reversion_counter_m1", "qm_m5_hier_m1",
                 "macd_hier_m1", "cloud_hier_m1"):
        assert name in names
    assert len(names) == len(set(names)) == 139
