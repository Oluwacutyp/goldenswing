"""H4 context + M15 structure + score explanation for the
levels_h4_sup_buy desk route (owner order 2026-12-11, P0 items
3-4 of the wrong-sided regression case).

Part A: the playbook attaches a structured H4/M15 context to the
signal; the runner records it as the assessment's structure read
+ HTF context + supporting evidence.  Every claim names its
source bar; unmeasurable is recorded as unmeasured.
Part B: the runner explains why the candidate qualified with its
score — the Asymmetry breakdown, the desk's risk reasoning, the
geometry floor — in plain words, with the honest headline that
the score does NOT gate on this route (no score floor).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.mt5_runner import (
    _desk_h4_structure_block,
    _desk_h4_supporting,
    _score_explanation,
    _score_flag_read,
)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.levels_h4 import LevelsH4SupBuyPlaybook

# ------------------------------------------------------- synthetic frames


def _synthetic_frames(*, broken: bool = False, broken_bar: int = 30):
    """H4 (60 bars) + M15 (960 bars) with a confirmed swing-low
    support at 3660 (H4 bar 20, first seen bar 23), an H4 test at
    bar 40 (low 3660.3, close above), and M15 touches at bar 648
    (inside H4 bar 40's window — before bar 40 closes) and bar
    660 (after bar 40 closes).  ``broken``: H4 bar ``broken_bar``
    closes below the level, breaking it."""
    idx_h4 = pd.date_range("2026-12-01", periods=60, freq="4h",
                           tz="UTC")
    closes = np.array([3720 - 3 * i for i in range(17)] + [
        3668, 3666, 3664, 3665, 3670, 3675, 3680,
    ] + [3680 + 2 * i for i in range(16)] + [
        3670, 3685, 3700, 3710, 3720, 3730, 3740, 3750, 3760, 3770,
    ] + [3770 + i for i in range(10)], dtype=float)
    lows = closes - 4.0
    highs = closes + 4.0
    lows[17], lows[18], lows[19] = 3665, 3663, 3661
    lows[20] = 3660
    lows[21], lows[22], lows[23] = 3662, 3664, 3666
    closes[20] = 3665
    lows[40] = 3660.3
    closes[40] = 3670
    highs[40] = 3675
    if broken:
        lows[broken_bar] = 3650.0
        closes[broken_bar] = 3655.0
        highs[broken_bar] = 3658.0
    h4 = pd.DataFrame({"open": closes, "high": highs, "low": lows,
                       "close": closes}, index=idx_h4)
    idx_m15 = pd.date_range("2026-12-01", periods=960, freq="15min",
                            tz="UTC")
    m15_close = np.zeros(960)
    for i in range(60):
        prev = closes[i - 1] if i else closes[0]
        m15_close[i * 16:(i + 1) * 16] = np.linspace(prev, closes[i],
                                                    16)
    m15_low = m15_close - 1.0
    m15_high = m15_close + 1.0
    # First touch: M15 bar 648 sweeps below the level, closes above.
    m15_low[648] = 3659.5
    m15_close[648] = 3662.0
    m15_high[648] = 3663.0
    # Second touch: M15 bar 660, after H4 bar 40 has closed.
    m15_low[660] = 3659.8
    m15_close[660] = 3663.0
    m15_high[660] = 3664.0
    m15 = pd.DataFrame({"open": m15_close, "high": m15_high,
                        "low": m15_low, "close": m15_close},
                       index=idx_m15)
    return h4, m15


def _candidates(h4, m15):
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    ctx = EngineContext(df=m15, states=[], years=1.0)
    return pb.candidates(ctx)


def _context_of(cand):
    return getattr(cand.outcome.signal, "live_context", {}).get(
        "h4_level") or {}


def _confirming_touch(m: int):
    """A fabricated bullish QM touch confirming the H4 level 3660
    (the route fix requires QM confirmation; the smooth synthetic
    frames carry no real QM pattern — the engine integration is
    proven in tests/test_route_fix_levels_h4.py, which builds a
    real pattern.  Here the touch isolates the context attachment:
    QM level = the H4 level, head 3655, neckline 3670, ATR 2.0,
    so the signal enters at 3660, stops at 3654.50, targets 3670
    (1.82R from the level)."""
    from goldenswing.playbooks.qm_m5 import _Touch
    return _Touch(direction=+1, touch_index=m, qm_level=3660.0,
                  head=3655.0, neckline=3670.0, break_index=m - 8,
                  p0_index=m - 30, p1_index=m - 20, p2_index=m - 10,
                  atr=2.0)


def _signal_at(h4, m15, m: int):
    """The playbook's signal at M15 bar m, with the fabricated
    confirming touch (None when a gate refuses it)."""
    from goldenswing.live import levels as _lv
    from goldenswing.live.trend_momentum import last_formation_bar
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    prep = _lv.PreparedLevels(h4)
    atr_m15 = _lv.atr(m15, 14)
    h4_atr = _lv.atr(h4)
    f_idx = last_formation_bar(m15, m, h4, formation_tf="H4",
                               trigger_tf="M15")
    return pb._detect_at(prep, m15, m, f_idx, atr_m15, h4_atr,
                         [_confirming_touch(m)])


def _level_ctx(h4, m15, m: int):
    """The level context at M15 bar m, computed directly (for the
    broken-level record, which the validity gate now refuses as a
    signal)."""
    from goldenswing.live import levels as _lv
    from goldenswing.live.trend_momentum import last_formation_bar
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    prep = _lv.PreparedLevels(h4)
    atr_m15 = _lv.atr(m15, 14)
    h4_atr = _lv.atr(h4)
    f_idx = last_formation_bar(m15, m, h4, formation_tf="H4",
                               trigger_tf="M15")
    low = float(m15["low"].iloc[m])
    level = prep.nearest_support(low, f_idx)
    return pb._level_context(prep, level, m15, m, f_idx, atr_m15,
                             h4_atr)


# ------------------------------------------------------- Part A: playbook


def test_level_context_attaches_on_touch():
    h4, m15 = _synthetic_frames()
    sig = _signal_at(h4, m15, 648)
    assert sig is not None, "no signal on the synthetic frames"
    ctx = sig.live_context["h4_level"]
    assert ctx, "signal carries no h4_level context"
    assert ctx["level_price"] == 3660.0
    assert ctx["swing_low_bar_idx"] == 20
    assert "2026-12-04 08:00:00" in ctx["swing_low_bar_ts"]
    assert ctx["first_seen_idx"] == 23
    assert "2026-12-04 20:00:00" in ctx["first_seen_ts"]
    assert ctx["construction"] == ("confirmed swing low — lowest "
                                   "low, 3 bars each side")
    assert ctx["valid"] is True
    assert "no H4 close below" in ctx["validity"]
    assert ctx["touch_bar_idx"] == 648
    assert "2026-12-07 18:00:00" in ctx["touch_bar_ts"]
    assert ctx["swept_below"] is True
    assert ctx["sweep_depth"] == pytest.approx(0.5)
    assert ctx["sweep_depth_atr"] > 0
    assert ctx["approach"].startswith(
        "price descended into the level from above")
    assert "closed above the level at 3662.00" in ctx["relationship"]
    # The fixed construction: entry at the level (3660), stop
    # beyond the QM head, target the neckline — no fixed 1.5R/2.0R.
    assert "entry 3660.00" in ctx["trade"]
    assert "TP 3670.00" in ctx["trade"]
    assert "the neckline" in ctx["trade"]
    assert "1.5R" not in ctx["trade"] and "2.0R" not in ctx["trade"]


def test_level_context_counts_h4_tests_causally():
    """The first touch (M15 bar 648, H4 bar 40 not yet closed)
    counts 0 H4 tests; the second touch (M15 bar 660, after bar
    40 closed) counts the bar-40 test — the record never counts
    a test from a bar that had not closed at the touch."""
    h4, m15 = _synthetic_frames()
    first = _signal_at(h4, m15, 648).live_context["h4_level"]
    second = _signal_at(h4, m15, 660).live_context["h4_level"]
    assert first["tests"] == 0
    assert first["last_test_idx"] is None
    assert first["freshness"] == "fresh — never tested since formation"
    assert second["tests"] == 1
    assert second["last_test_idx"] == 40
    assert "2026-12-07 16:00:00" in second["last_test_ts"]
    assert second["bars_since_last_test"] == 0
    assert "last tested 0 H4 bar(s) ago" in second["freshness"]


def test_level_context_marks_broken_level():
    # The break is at H4 bar 39 — the asking bar for the M15
    # touch at 648 — so the level is broken there and the validity
    # gate refuses the signal.
    h4, m15 = _synthetic_frames(broken=True, broken_bar=39)
    assert _signal_at(h4, m15, 648) is None
    ctx = _level_ctx(h4, m15, 648)
    assert ctx["valid"] is False
    assert "broken" in ctx["validity"]
    assert "2026-12-07 12:00:00" in ctx["validity"]  # H4 bar 39


def test_level_context_marks_reclaimed_level():
    # The old broken frame (break at H4 bar 30) reclaims at bar
    # 31 and holds above it — under the reclaim state machine the
    # level is valid again by the asking bar, and the signal fires.
    h4, m15 = _synthetic_frames(broken=True)
    sig = _signal_at(h4, m15, 648)
    assert sig is not None, "reclaimed level should fire"
    ctx = sig.live_context["h4_level"]
    assert ctx["valid"] is True
    assert ctx["level_state"] == "reclaimed"
    assert "reclaimed" in ctx["validity"]
    assert "2026-12-06 00:00:00" in ctx["validity"]  # H4 bar 30


def test_no_context_without_formation():
    pb = LevelsH4SupBuyPlaybook()
    _h4, m15 = _synthetic_frames()
    ctx = EngineContext(df=m15, states=[], years=1.0)
    assert pb.candidates(ctx) == []


# ------------------------------------------------------- Part A: runner builders


def _real_breakdown():
    """A REAL AsymmetryScore breakdown on a synthetic frame —
    the shape _score_explanation reads (components as top-level
    keys), never a hand-shaped dict."""
    from goldenswing.live.asymmetry import ScoreContext, score_asymmetry

    _h4, m15 = _synthetic_frames()
    frame = m15.iloc[:700]
    ctx = ScoreContext(direction=1, frame=frame,
                       atr=float(frame["close"].diff().abs().mean()),
                       price=float(frame["close"].iloc[-1]))
    return score_asymmetry(ctx).breakdown()


def test_real_breakdown_shape_is_top_level_components():
    bd = _real_breakdown()
    assert set(bd) >= {"total", "direction", "flipped", "structure",
                       "efficiency", "pullback", "location",
                       "session", "macro"}
    assert "components" not in bd
    assert isinstance(bd["structure"]["points"], float)
    assert bd["structure"]["max"] == 30.0


def test_structure_block_is_flat_and_sourced():
    h4, m15 = _synthetic_frames()
    ctx = _signal_at(h4, m15, 648).live_context["h4_level"]
    block = _desk_h4_structure_block(ctx)
    assert block["h4_support_price"] == 3660.0
    assert "2026-12-04 08:00:00" in block["h4_swing_low_bar"]
    assert "H4 bar 20" in block["h4_swing_low_bar"]
    assert "2026-12-04 20:00:00" in block["h4_level_first_seen"]
    assert block["h4_level_tests"] == 0
    assert block["h4_last_test"] == "never tested since formation"
    assert "fresh" in block["h4_level_freshness"]
    assert "no H4 close below" in block["h4_level_valid"]
    assert "2026-12-07 18:00:00" in block["m15_touch_bar"]
    assert "M15 bar 648" in block["m15_touch_bar"]
    assert "swept below the level to 3659.50" in block["m15_sweep"]
    assert "rejection" in block["m15_sweep"]
    assert block["m15_prior_touches"].startswith(
        "none of the last 20 M15 bars")
    assert "descended" in block["m15_approach"]
    assert "confirms the H4 support" in block["relationship"]
    assert "entry 3660.00" in block["trade"]


def test_structure_block_degrades_on_malformed_context():
    for bad in ({}, {"level_price": "not-a-number"},
                {"level_price": None, "tests": "x"}):
        block = _desk_h4_structure_block(bad)
        assert block["h4_support_price"] == 0.0
        assert block["h4_level_construction"] == "unmeasured"
        assert block["m15_touch_bar"].startswith("unmeasured")


def test_supporting_names_source_bars():
    h4, m15 = _synthetic_frames()
    ctx = _signal_at(h4, m15, 648).live_context["h4_level"]
    items = _desk_h4_supporting(ctx)
    assert len(items) == 2
    assert "H4 support 3660.00 held" in items[0]
    assert "2026-12-04 08:00:00" in items[0]
    assert "M15 bar 2026-12-07 18:00:00" in items[1]
    assert "closed above at 3662.00" in items[1]
    assert "sweeping below to 3659.50" in items[1]


# ------------------------------------------------------- Part B: explanation


def test_score_explanation_headline_is_honest():
    bd = _real_breakdown()
    expl = _score_explanation(
        breakdown=bd, desk_risk_class="MEDIUM",
        desk_reason="MEDIUM risk: outside_killzone",
        desk_decision="PROPOSE", geometry=None, atr=0.0,
        playbook="levels_h4_sup_buy")
    assert expl["total"] == bd["total"]
    assert expl["max"] == 100.0
    assert expl["floor"] == 0.0
    assert "no score floor" in expl["floor_note"]
    assert "did not cross a threshold" in expl["headline"]
    assert "there is none on this route" in expl["headline"]
    assert "MEDIUM risk" in expl["headline"]
    assert len(expl["components"]) == 6
    names = [c["name"] for c in expl["components"]]
    assert names == ["structure", "efficiency", "pullback",
                     "location", "session", "macro"]
    for comp in expl["components"]:
        assert comp["read"]  # plain-words read of what it measured
        assert comp["points"] == bd[comp["name"]]["points"]
        assert comp["max"] == bd[comp["name"]]["max"]
    # Contributed + missing partition the six components.
    assert len(expl["contributed"]) + len(expl["missing"]) == 6
    assert all("0.00/" in m for m in expl["missing"])
    assert expl["desk"] == {"risk_class": "MEDIUM",
                            "reason": "MEDIUM risk: outside_killzone",
                            "decision": "PROPOSE"}
    assert expl["geometry"]["passed"] is None
    assert "did not run" in expl["geometry"]["detail"]
    assert "no score floor" in expl["qualification"]


def test_score_explanation_desk_refusal_branch():
    bd = _real_breakdown()
    expl = _score_explanation(
        breakdown=bd, desk_risk_class="HIGH",
        desk_reason="HIGH risk: htf_disagrees",
        desk_decision="REFUSE", geometry=None, atr=0.0,
        playbook="levels_h4_sup_buy")
    assert "did not propose it" in expl["headline"]
    assert "REFUSE" in expl["headline"]
    assert "htf_disagrees" in expl["headline"]


def test_score_explanation_geometry_branches():
    from goldenswing.execution.geometry_floor import assess_geometry

    bd = _real_breakdown()
    ok = assess_geometry(entry=3662.0, invalidation=3658.8,
                         targets=[3666.8], direction=1, atr=4.76)
    assert ok.refused is False
    expl = _score_explanation(
        breakdown=bd, desk_risk_class="LOW", desk_reason="",
        desk_decision="PROPOSE", geometry=ok, atr=4.76,
        playbook="levels_h4_sup_buy")
    assert expl["geometry"]["passed"] is True
    assert "geometry passed its floor" in expl["headline"]
    bad = assess_geometry(entry=3662.0, invalidation=3661.9,
                          targets=[3662.5], direction=1, atr=4.76)
    assert bad.refused is True
    expl = _score_explanation(
        breakdown=bd, desk_risk_class="LOW", desk_reason="",
        desk_decision="PROPOSE", geometry=bad, atr=4.76,
        playbook="levels_h4_sup_buy")
    assert expl["geometry"]["passed"] is False
    assert "geometry floor refused it" in expl["headline"]


def test_score_flag_read_unknown_flag():
    assert _score_flag_read("structure_flip") == (
        "the defended pivot flipped — a break-shaped close ran "
        "through it")
    assert _score_flag_read("some_future_flag") == (
        "flag: some_future_flag")


# ------------------------------------------------------- end to end (real export)


def _load_frame(name):
    base = "/home/hatch/workspace/gs-mt5-export-20261210/"
    return pd.read_csv(base + name,
                       parse_dates=["time"]).set_index("time")


def test_levels_route_record_carries_h4_m15_and_score_explanation(
        tmp_path):
    """Full route on the real Dec-10 export: the funnel record's
    assessment shows the H4 level + the M15 approach (no longer
    'not produced') and explains the score — every claim
    traceable to the frames."""
    from test_p3_trader import _runner

    from goldenswing.playbooks.levels_h4 import LevelsH4SupBuyPlaybook

    m15 = _load_frame("mt5-M15-20251201-20261210.csv")
    h4 = _load_frame("mt5-H4-20251201-20261210.csv")
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    cands = pb.candidates(ctx)
    assert cands, "no levels_h4_sup_buy candidate on the export"
    first = cands[0]
    frame = m15.iloc[:first.signal_index + 1]
    runner = _runner(tmp_path)
    from types import SimpleNamespace
    h1 = _load_frame("mt5-H1-20251201-20261210.csv")
    runner._stack = SimpleNamespace(frames={"H1": h1})
    last_close = frame.index[-1] + pd.Timedelta(minutes=15)
    mid = float(frame["close"].iloc[-1])
    runner._last_tick = {
        "mid": mid, "bid": mid - 0.025, "ask": mid + 0.025,
        "spread": 0.05,
        "time": last_close + pd.Timedelta(minutes=2)}
    out = runner._run_levels_h4(frame, h4, {})
    assert isinstance(out, list) and len(out) == 1
    recs = [r for r in runner.journal.records()
            if r.get("type") == "evaluation"
            and r.get("playbook") == "levels_h4_sup_buy"
            and r.get("outcome") == "candidate_emitted"]
    assert recs, "no levels_h4_sup_buy candidate funnel record"
    rec = recs[-1]
    assessment = rec.get("assessment") or {}
    # --- Part A: structure read + HTF context are produced ---
    structure = assessment.get("structure_read") or {}
    assert structure.get("status") != "absent", (
        "structure read still absent on the levels route")
    inner = structure.get("structure") or {}
    assert inner.get("h4_support_price", 0.0) > 0
    assert "H4 bar" in str(inner.get("h4_swing_low_bar"))
    assert "M15 bar" in str(inner.get("m15_touch_bar"))
    assert "trade" in inner
    htf = assessment.get("htf_context") or {}
    assert htf.get("status") != "absent", (
        "HTF context still absent on the levels route")
    assert htf.get("bias_d1") in ("long (+1)", "short (-1)",
                                  "flat (no measured bias)")
    assert htf.get("bias_h4") in ("long (+1)", "short (-1)",
                                  "flat (no measured bias)")
    assert assessment.get("supporting_evidence"), (
        "no supporting evidence")
    assert any("H4 support" in str(item.get("item"))
               for item in assessment.get("evidence_items") or [])
    # --- Part B: the score is explained ---
    expl = assessment.get("score_explanation") or {}
    assert expl, "no score_explanation on the record"
    assert "did not cross a threshold" in expl["headline"]
    assert "there is none on this route" in expl["headline"]
    assert expl["floor"] == 0.0
    assert len(expl["components"]) == 6
    assert (rec.get("candidate") or {}).get(
        "score_breakdown", {}).get("total") == expl["total"]
    # The desk's risk reasoning rides the record on a proposal
    # too — the order path used to copy the reason string only
    # on refusals, leaving every proposal's reason blank.
    assert expl["desk"]["decision"] == "PROPOSE"
    assert expl["desk"]["reason"], (
        "desk proposed with no reason string on the record")
    # first export candidate's target sits inside noise, so the
    # floor refused it even though the desk proposed it.
    if expl["geometry"]["passed"] is False:
        assert "geometry floor refused it" in expl["headline"]
    elif expl["geometry"]["passed"] is True:
        assert "geometry passed its floor" in expl["headline"]
    else:
        assert "did not run" in expl["headline"]
    # --- the rendered text no longer says "not produced" ---
    text = rec.get("assessment_text") or ""
    assert "Market structure: not produced" not in text
    assert "HTF context: not produced" not in text
    assert "H4 support" in text


def test_qm_route_record_still_has_no_structure_read(tmp_path):
    """Gating: a signal without the H4 level context (qm_m15)
    still records 'not produced' for structure/HTF — the new
    evidence rides only on the signal that carries it."""
    from test_p3_trader import _FakeScore, _runner

    from goldenswing.playbooks.qm_m15 import QMM15Playbook

    m15 = _load_frame("mt5-M15-20251201-20261210.csv")
    pb = QMM15Playbook()
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    cands = pb.candidates(ctx)
    assert cands, "no qm_m15 candidate on the export"
    first = cands[0]
    frame = m15.iloc[:first.signal_index + 1]
    runner = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    from types import SimpleNamespace
    h1 = _load_frame("mt5-H1-20251201-20261210.csv")
    runner._stack = SimpleNamespace(frames={"H1": h1})
    last_close = frame.index[-1] + pd.Timedelta(minutes=15)
    mid = float(frame["close"].iloc[-1])
    runner._last_tick = {
        "mid": mid, "bid": mid - 0.025, "ask": mid + 0.025,
        "spread": 0.05,
        "time": last_close + pd.Timedelta(minutes=2)}
    out = runner._run_qm_m15(frame, {})
    assert isinstance(out, list) and len(out) == 1
    recs = [r for r in runner.journal.records()
            if r.get("type") == "evaluation"
            and r.get("playbook") == "qm_m15"
            and r.get("outcome") == "candidate_emitted"]
    assert recs, "no qm_m15 candidate funnel record"
    assessment = recs[-1].get("assessment") or {}
    assert (assessment.get("structure_read") or {}).get(
        "status") == "absent"
    assert (assessment.get("htf_context") or {}).get(
        "status") == "absent"
    # The score explanation is a shared desk-route property —
    # it rides every desk candidate, levels or not.
    assert (assessment.get("score_explanation") or {}).get(
        "headline")
