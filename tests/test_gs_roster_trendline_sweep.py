"""Group C lane (trendline_retest + sweep_reversal) — ROSTER slice.

Failing-first tests for:
  (a) ``simulate_signal_v2`` Nina-ladder opt-in (``ExitConfig.nina_ladder``)
      + fill-R re-measurement on the actual fill (1.50R floor, the hot-scalp
      conservative fallback — NOT a Nina number);
  (b) the trendline read promoted to a shared verdict (``trendline_verdict``)
      and proven identical to the private builder on the 61-trade window;
  (c) the soft-regime gate for trendline_retest (conservative fallback);
  (d) sweep_reversal re-validation (score 60 FROZEN) before/after the ladder.

Window tests need the recorded GC=F window: ``data/GCF_H1_2y.csv``
(11,426 bars, 2024-10-11 -> 2026-10-09) plus the silver peer cache.
Both are git-ignored fetch artifacts; when either is absent the window
tests SKIP (the vendored OANDA fallback does not reproduce the recorded
numbers) and the synthetic tests still run.
"""
from __future__ import annotations

import pandas as pd
import pytest
from conftest import extend_flat, make_df

from goldenswing.backtest.ablation import P2_FLAGS
from goldenswing.backtest.data import DEFAULT_CACHE, REPO_ROOT, load_gold_h1
from goldenswing.backtest.harness import (
    ExitConfig,
    book_metrics,
    build_book,
    simulate_signal_v2,
)
from goldenswing.backtest.validation import COMBO_A
from goldenswing.experiments.trendline_claims import build_lines, scan_retests
from goldenswing.features.config import FeatureConfig
from goldenswing.golden.detector import (
    DetectorConfig,
    GoldenSignal,
    GoldenSwingDetector,
)
from goldenswing.reader.state import MarketState

# --------------------------------------------------------------------------
# synthetic fixtures
# --------------------------------------------------------------------------
ATR = 1.0
INV = 90.0          # structural invalidation; buffered stop 89.75
RISK = 10.25        # entry 100.0 - buffered stop 89.75


def _sig(targets, inv: float = INV, index: int = 0) -> GoldenSignal:
    return GoldenSignal(
        index=index, timestamp=pd.Timestamp("2024-01-01", tz="UTC") + pd.Timedelta(hours=index),
        direction=1, score=100.0, kind="test", invalidation=float(inv),
        targets=[float(t) for t in targets], atr=ATR, entry_ref=100.0)


def _df_b():
    """TP1 120 (1.95R, clears the floor) / TP2 130.25 (R-rung) / runner.

    Bar 2 banks TP1, bar 3 banks TP2, bar 4 trails the runner out."""
    rows = [(99., 101., 99., 100.), (100., 106., 99., 105.),
            (100., 121., 100., 120.), (120., 131., 112., 125.),
            (121., 122., 119., 120.), (120., 121., 119., 120.),
            (120., 121., 119., 120.), (120., 121., 119., 120.)]
    return make_df(rows)


def _df_c():
    """Fill collapses R: signal close 100 sees 1.56R to the first pool,
    but the fill (next open 102) sees only 1.14R — and no further pool
    clears 1.50R."""
    rows = [(99., 101., 99., 100.), (102., 117., 101., 110.),
            (110., 111., 109., 110.), (110., 111., 109., 110.),
            (110., 111., 109., 110.), (110., 111., 109., 110.)]
    return make_df(rows)


def _df_e():
    """TP1 banks, TP2 never reached, trail takes the rest."""
    rows = [(99., 101., 99., 100.), (100., 106., 99., 105.),
            (100., 119., 100., 118.), (118., 125., 112., 120.),
            (120., 121., 114., 118.), (118., 119., 117., 118.),
            (118., 119., 117., 118.), (118., 119., 117., 118.)]
    return make_df(rows)


def _df_f():
    """Stop hit before any target: bar 2 crashes through the buffered stop."""
    rows = [(99., 101., 99., 100.), (100., 101., 99., 100.5),
            (100., 101., 89., 90.), (90., 91., 89., 90.),
            (90., 91., 89., 90.), (90., 91., 89., 90.)]
    return make_df(rows)


def _mstate(t, daily_bias=0, vol_regime="normal", close=100.0):
    return MarketState(
        index=t, timestamp=pd.Timestamp("2024-01-01", tz="UTC") + pd.Timedelta(hours=t),
        close=close, atr=ATR, trend="up", bias=1, daily_bias=daily_bias,
        vol_regime=vol_regime,
        recent_swing_lows=[], recent_swing_highs=[],
        pools_below=[], pools_above=[])


# --------------------------------------------------------------------------
# (a) v2 ladder: default path is byte-identical (opt-in, off by default)
# --------------------------------------------------------------------------
def test_v2_default_is_opt_out():
    assert ExitConfig().nina_ladder is False


def test_v2_default_path_unchanged_scenario_b():
    o = simulate_signal_v2(_df_b(), _sig([105., 120., 130.]))
    assert o is not None
    assert o.exit_reason == "trail"
    assert o.r_net == pytest.approx(1.9329, abs=1e-3)
    assert o.exit_index == 4 and o.hold_bars == 4
    assert o.partial_taken is True


def test_v2_default_path_unchanged_scenario_c():
    o = simulate_signal_v2(extend_flat(_df_c()), _sig([116., 120.]))
    assert o is not None
    assert o.exit_reason == "timeout"
    assert o.r_net == pytest.approx(0.8520, abs=1e-3)
    assert o.partial_taken is True


def test_v2_default_path_unchanged_scenario_a():
    # First pool 105 sits at 0.49R — below v2's 1.0R partial floor, so no
    # partial; the trail takes the whole position.
    o = simulate_signal_v2(_df_b(), _sig([105.]))
    assert o is not None
    assert o.exit_reason == "trail"
    assert o.r_net == pytest.approx(1.9805, abs=1e-3)
    assert o.partial_taken is False


def test_v2_default_path_unchanged_no_targets():
    o = simulate_signal_v2(_df_b(), _sig([]))
    assert o is not None
    assert o.exit_reason == "trail"
    assert o.r_net == pytest.approx(1.9805, abs=1e-3)


# --------------------------------------------------------------------------
# (a) v2 ladder: the new behaviour (FAILING before the fix lands)
# --------------------------------------------------------------------------
def test_v2_ladder_banks_tp1_tp2_and_trails_runner():
    o = simulate_signal_v2(_df_b(), _sig([105., 120., 130.]),
                           ExitConfig(nina_ladder=True))
    assert o is not None
    assert o.ladder is True
    assert o.tp1_taken is True and o.tp2_taken is True
    assert o.partial_taken is True
    assert o.exit_reason == "trail"
    assert o.exit_index == 4
    # 0.50 x 20/10.25 + 0.25 x 30.25/10.25 + 0.25 x 20.75/10.25 - 0.45/10.25
    assert o.r_net == pytest.approx(2.1591, abs=1e-3)
    # the ladder books MORE than the old partial+trail on this path:
    # TP2 banks a quarter at 2.95R instead of trailing it out at 2.02R
    assert o.r_net > 1.9329


def test_v2_ladder_refuses_sub_floor_first_pool_with_no_clearing_target():
    # First pool 105 pays 0.49R on the fill; nothing ahead clears 1.50R.
    o = simulate_signal_v2(_df_b(), _sig([105.]),
                           ExitConfig(nina_ladder=True))
    assert o is None


def test_v2_ladder_plans_further_when_first_pool_is_sub_floor():
    # 105 is sub-floor; 120 clears it, so the ladder plans TP1 = 120.
    o = simulate_signal_v2(_df_b(), _sig([105., 120., 130.]),
                           ExitConfig(nina_ladder=True))
    assert o is not None
    assert o.tp1_price == pytest.approx(120.0)
    assert o.tp1_taken is True


def test_v2_ladder_measures_r_on_the_fill_not_the_signal_bar():
    # At the signal close the first pool pays 1.56R (looks fine); on the
    # actual fill (next open 102) it pays 1.14R and the second pool 1.47R
    # — below the floor, so the trade is refused.
    o = simulate_signal_v2(_df_c(), _sig([116., 120.]),
                           ExitConfig(nina_ladder=True))
    assert o is None
    # the old path trades it (it never re-measures R on the fill)
    assert simulate_signal_v2(extend_flat(_df_c()), _sig([116., 120.])) is not None


def test_v2_ladder_no_target_ahead_runs_the_r_rung_ladder():
    # S1 contract (live/shared_mechanisms.assess_r_floor): with no
    # target ahead the floor cannot be measured, and the gate refuses
    # only what it can measure — the trade proceeds on the plain R-rung
    # ladder.  Battery33: the R rungs are floored too, NET of cost —
    # TP1 is the net floor rung 100 + 1.50x10.25 + 0.45 = 115.825
    # (a gross-1.50R rung at 115.375 nets 1.46R), TP2 one 1.0R step
    # beyond at 126.075.
    o = simulate_signal_v2(_df_b(), _sig([]), ExitConfig(nina_ladder=True))
    assert o is not None
    assert o.ladder is True
    assert o.tp1_price == pytest.approx(115.825)
    assert o.tp2_price == pytest.approx(126.075)
    assert (o.tp1_price - 100.0 - 0.45) / RISK == pytest.approx(1.50)
    assert o.tp1_taken is True and o.tp2_taken is True
    assert o.exit_reason == "trail"
    # 0.50x15.825/10.25 + 0.25x26.075/10.25 + 0.25x20.075/10.25
    # - 0.45/10.25 (runner remainder trails out as before)
    assert o.r_net == pytest.approx(1.8537, abs=1e-3)


# TP2 130 (not 140): on this entry-100 / risk-10.25 fixture a
# 140 target puts the ladder's invented runner rung at +50.25,
# beyond geo5's 50%-of-entry distance envelope, so no ladder
# declares at all.  130 is still >= TP1+1.0R and never reached
# on either path, so every booked-R assertion is unchanged.
def test_v2_ladder_forfeits_tp2_when_trail_takes_the_rest_first():
    o = simulate_signal_v2(_df_e(), _sig([118., 130.]),
                           ExitConfig(nina_ladder=True))
    assert o is not None
    assert o.ladder is True
    assert o.tp1_taken is True and o.tp2_taken is False
    assert o.exit_reason == "trail"
    assert o.r_net == pytest.approx(1.5427, abs=1e-3)


def test_v2_ladder_stop_before_tp1_books_minus_one_r():
    o = simulate_signal_v2(_df_f(), _sig([118., 130.]),
                           ExitConfig(nina_ladder=True))
    assert o is not None
    assert o.exit_reason == "stop"
    assert o.tp1_taken is False
    assert o.r_net == pytest.approx(-1.0439, abs=1e-3)


def test_v2_ladder_tp1_never_below_floor_on_synthetic():
    # Every banked TP1 across the ladder scenarios pays >= 1.50R net.
    for df, targets in ((_df_b(), [105., 120., 130.]),
                        (_df_e(), [118., 130.])):
        o = simulate_signal_v2(df, _sig(targets), ExitConfig(nina_ladder=True))
        assert o is not None and o.tp1_taken
        tp1_r = (o.tp1_price - 100.0) / RISK
        assert tp1_r >= 1.50


# --------------------------------------------------------------------------
# (d) sweep_reversal: score 60 is FROZEN
# --------------------------------------------------------------------------
def test_sweep_reversal_score_60_frozen():
    from goldenswing.playbooks.sweep_reversal import (
        ANCHOR_FAMILIES,
        ANCHOR_FLAGS,
        SweepReversalPlaybook,
    )
    assert SweepReversalPlaybook.live_threshold == 60.0
    pb = SweepReversalPlaybook()
    assert pb.detector.cfg.golden_threshold == 60.0
    assert pb.detector.cfg.emit_floor == 35.0
    assert ANCHOR_FAMILIES == COMBO_A | {"aoc"}
    assert ANCHOR_FLAGS == {"require_sweep_confirmation": True,
                            "daily_veto": True}
    assert pb.hunting_ground.bonuses == {
        ("session", "newyork"): 2.0, ("vol_regime", "expanded"): 2.0,
        ("dow", "Fri"): 2.0}
    assert pb.hunting_ground.excluded == set()


# --------------------------------------------------------------------------
# (b/c) trendline: shared verdict + soft-regime gate (unit level)
# --------------------------------------------------------------------------
def test_trendline_verdict_function_exists_and_is_shared():
    from goldenswing.playbooks import trendline_retest
    assert callable(trendline_retest.trendline_verdict)


def test_soft_regime_gate_blocks_flat_daily_bias():
    from goldenswing.playbooks.trendline_retest import soft_regime_gate
    blocked, reason = soft_regime_gate(_mstate(10, daily_bias=0))
    assert blocked is True
    assert "daily_bias" in reason or "flat" in reason


def test_soft_regime_gate_allows_trending_daily_bias():
    from goldenswing.playbooks.trendline_retest import soft_regime_gate
    for db in (1, -1):
        blocked, _ = soft_regime_gate(_mstate(10, daily_bias=db))
        assert blocked is False


def test_trendline_score_still_placeholder_uncalibrated():
    from goldenswing.playbooks.trendline_retest import SLEEVE_BASE_SCORE
    # Recorded as uncalibrated until OOS calibrates it — the lane does
    # NOT invent a calibration.
    assert SLEEVE_BASE_SCORE == 60.0


# --------------------------------------------------------------------------
# window fixture (GC=F recorded window; SKIPs without the caches)
# --------------------------------------------------------------------------
SILVER_CACHE = REPO_ROOT / "data" / "SILVER_H1_2y.csv"
WINDOW_AVAILABLE = DEFAULT_CACHE.exists() and SILVER_CACHE.exists()


@pytest.fixture(scope="module")
def window():
    if not WINDOW_AVAILABLE:
        pytest.skip(
            "recorded GC=F window unavailable (need data/GCF_H1_2y.csv "
            "and data/SILVER_H1_2y.csv in-tree)")
    from goldenswing.backtest.data import load_peers
    from goldenswing.features.engine import read_and_featurize
    from goldenswing.playbooks.base import EngineContext
    df = load_gold_h1()
    assert df.attrs.get("feed") == "gcf_cache"
    assert len(df) == 11426, "recorded window is 11,426 bars"
    peers = load_peers()
    assert peers["silver"] is not None and peers["dollar"] is not None
    states = read_and_featurize(df, peers)
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="GC=F")
    cfg = FeatureConfig()
    det = GoldenSwingDetector(DetectorConfig(**P2_FLAGS))
    line_states = build_lines(df, states, cfg, "shadow")
    private_signals = scan_retests(df, states, line_states, det)
    return {"df": df, "states": states, "ctx": ctx, "years": years,
            "cfg": cfg, "det": det, "line_states": line_states,
            "private_signals": private_signals}


def _half_books(outcomes, n):
    half = n // 2
    h1 = [o for o in outcomes if o.signal.index < half]
    h2 = [o for o in outcomes if o.signal.index >= half]
    return h1, h2


# --------------------------------------------------------------------------
# (b) trendline shared-read equivalence on the 61-trade window
# --------------------------------------------------------------------------
def test_trendline_verdict_matches_private_builder_on_window(window):
    from goldenswing.playbooks.trendline_retest import trendline_verdict
    verdict = trendline_verdict(window["df"], window["states"],
                                window["cfg"], window["det"])
    shared = verdict["retest_signals"]
    private = window["private_signals"]
    assert len(shared) == len(private) == 67
    assert [(s.index, s.direction, s.invalidation) for s in shared] == \
        [(s.index, s.direction, s.invalidation) for s in private]
    assert verdict["n_lines"] > 0
    assert verdict["source"] == "shadow"


def test_trendline_control_reproduces_recorded_window(window):
    # Recorded (TRENDLINE_CLAIMS.md): 67 shadow / 61 traded, PF 1.43,
    # +15.40%, H1 22 trades +1.21% PF 1.11, H2 39 trades +14.03% PF 1.62.
    df = window["df"]
    yrs = window["years"]
    outcomes = [oc for s in window["private_signals"]
                if (oc := simulate_signal_v2(df, s)) is not None]
    book = build_book(outcomes, 0.0)
    m = book_metrics(book, yrs)
    assert m["trades"] == 61
    assert m["pf"] == pytest.approx(1.43, abs=0.01)
    assert m["return_pct"] == pytest.approx(15.40, abs=0.05)
    h1, h2 = _half_books(outcomes, len(df))
    m1 = book_metrics(build_book(h1, 0.0), yrs / 2)
    m2 = book_metrics(build_book(h2, 0.0), yrs / 2)
    assert (m1["trades"], m2["trades"]) == (22, 39)
    assert m1["pf"] == pytest.approx(1.11, abs=0.01)
    assert m2["pf"] == pytest.approx(1.62, abs=0.01)
    assert m1["return_pct"] == pytest.approx(1.21, abs=0.05)
    assert m2["return_pct"] == pytest.approx(14.03, abs=0.05)


# --------------------------------------------------------------------------
# (d) sweep_reversal control baseline on this base (recorded book does NOT
# reproduce exactly: run_config gives 260 trades / PF 1.20 / +31.40% vs
# the recorded 199 / PF 1.25 / +28.92% — cache/feature drift since the
# canary.  The before/after below is same-window, same-config, same-code.)
# --------------------------------------------------------------------------
def _anchor_outcomes(window, exits=None):
    df = window["df"]
    det = GoldenSwingDetector(DetectorConfig(
        emit_floor=35.0, golden_threshold=60.0,
        feature_families=COMBO_A | {"aoc"}, **P2_FLAGS))
    signals = det.scan(window["states"])
    return [o for s in signals
            if (o := simulate_signal_v2(df, s, exits)) is not None]


def test_sweep_control_baseline_on_this_base(window):
    yrs = window["years"]
    outcomes = _anchor_outcomes(window)
    book = build_book(outcomes, 60.0)
    m = book_metrics(book, yrs)
    assert m["trades"] == 260
    assert m["pf"] == pytest.approx(1.20, abs=0.02)
    assert m["return_pct"] == pytest.approx(31.40, abs=0.5)


def test_sweep_ladder_revalidation(window):
    """Ladder (opt-in) vs control on the SAME signal set, SAME window.

    Structural assertions only: the floor only ever refuses (never
    invents a trade), every ladder outcome carries the ladder flag, and
    every banked TP1 pays the 1.50R floor on its fill.  Exact book
    numbers are pinned in the lane record after measurement (see
    prove/trendline-sweep/RECORD.md) — they are NOT asserted here
    before they are measured.
    """
    df = window["df"]
    yrs = window["years"]
    n = len(df)
    control = _anchor_outcomes(window)
    ladder = _anchor_outcomes(window, ExitConfig(nina_ladder=True))
    assert all(o.ladder for o in ladder)
    # the floor only ever refuses — it never invents a trade
    assert len(ladder) <= len(control)
    assert len(ladder) > 0
    cm = book_metrics(build_book(control, 60.0), yrs)
    lm = book_metrics(build_book(ladder, 60.0), yrs)
    # halves exist on both sides (no half emptied by refusals)
    ch1, ch2 = _half_books(control, n)
    lh1, lh2 = _half_books(ladder, n)
    assert len(lh1) > 0 and len(lh2) > 0
    assert len(lh1) <= len(ch1) and len(lh2) <= len(ch2)
    # --- pinned re-validation numbers (measured 2026-12-10, Group C) ---
    # These pins guard the IMPLEMENTATION's behaviour, NOT an adoption
    # decision: on this window the ladder UNDERPERFORMS the control
    # (book PF 1.10 vs 1.20, +13.21% vs +31.40%, H1 NEGATIVE at PF 0.99
    # / -2.07%).  The floor refuses the setup's best bucket (first pool
    # tight / no pool: +12.1R at PF 1.41 under the control) — for a
    # trail-based exit the first pool is not the trade.  See
    # prove/trendline-sweep/RECORD.md.  Do not "fix" these pins by
    # softening the floor to make the numbers look good.
    # (_anchor_outcomes scans at the emit floor 35; the counts below
    # are the >=60 shadow, the set the book is built from.)
    ladder60 = [o for o in ladder if o.signal.score >= 60.0]
    control60 = [o for o in control if o.signal.score >= 60.0]
    assert len(control60) == 480
    assert len(ladder60) == 423
    assert lm["trades"] == 255
    assert lm["pf"] == pytest.approx(1.10, abs=0.02)
    assert lm["return_pct"] == pytest.approx(13.21, abs=0.3)
    lm1 = book_metrics(build_book(lh1, 60.0), yrs / 2)
    lm2 = book_metrics(build_book(lh2, 60.0), yrs / 2)
    assert (lm1["trades"], lm2["trades"]) == (128, 127)
    assert lm1["pf"] == pytest.approx(0.99, abs=0.02)
    assert lm2["pf"] == pytest.approx(1.23, abs=0.02)
    assert lm1["return_pct"] == pytest.approx(-2.07, abs=0.3)
    assert lm2["return_pct"] == pytest.approx(15.60, abs=0.3)
    # every banked STRUCTURAL TP1 in the ladder book pays the floor on
    # its fill (trades with no target ahead run the S1 R-rung ladder,
    # TP1 +1R — the floor cannot be measured there, so they are exempt)
    opens = df["open"].to_numpy(dtype=float)
    for o in ladder:
        if not o.tp1_taken:
            continue
        entry = opens[o.entry_index]
        ahead = [p for p in o.signal.targets
                 if (p - entry) * o.signal.direction > 0]
        if not ahead:
            assert o.tp1_price == pytest.approx(
                entry + o.signal.direction * abs(
                    entry - (o.signal.invalidation - o.signal.direction
                             * 0.25 * o.signal.atr)), abs=1e-6)
            continue
        stop0 = (o.signal.invalidation - o.signal.direction
                 * 0.25 * o.signal.atr)
        risk = abs(entry - stop0)
        assert (o.tp1_price - entry) * o.signal.direction / risk >= 1.50
    # record the comparison for the lane record (printed, not asserted)
    print(f"\nsweep control: {cm['trades']} trades PF {cm['pf']:.2f} "
          f"{cm['return_pct']:+.2f}% | ladder: {lm['trades']} trades "
          f"PF {lm['pf']:.2f} {lm['return_pct']:+.2f}%")


def test_sweep_playbook_candidates_use_the_ladder(window):
    from goldenswing.playbooks.sweep_reversal import SweepReversalPlaybook
    cands = SweepReversalPlaybook().candidates(window["ctx"])
    assert len(cands) > 0
    assert all(c.outcome.ladder for c in cands)
    # candidates() returns every scanned signal (emit floor 35); the
    # 60 threshold is applied downstream by the book, not here
    assert all(c.base_score >= 35.0 for c in cands)
    assert any(c.base_score >= 60.0 for c in cands)
    assert all(c.playbook == "sweep_reversal" for c in cands)


# --------------------------------------------------------------------------
# trendline candidates: shared verdict + ladder + regime gate
# --------------------------------------------------------------------------
def test_trendline_ladder_revalidation_pinned(window):
    """Trendline ladder vs control on the same 67-signal window.

    Pinned re-validation numbers (measured 2026-12-10, Group C).
    Ladder (no gate): 57 trades, PF 1.41, +13.68% vs control 61 / 1.43 /
    +15.40% — roughly neutral-to-slightly-negative, H1 IMPROVES
    (PF 1.24 vs 1.11, +2.38% vs +1.21%) while H2 weakens (PF 1.50 vs
    1.62).  Ladder+gate (the playbook's candidates()): 56 trades, PF
    1.37, +12.30% — the gate fires exactly ONCE on the window and
    removes a winning trade (+1.05R under the control), so it cannot
    be validated as a regime separator on this data; OOS must separate
    regime from window.  Pins guard behaviour, not adoption.
    """
    from goldenswing.playbooks.trendline_retest import (
        TrendlineRetestPlaybook,
        soft_regime_gate,
    )
    df = window["df"]
    yrs = window["years"]
    n = len(df)
    sigs = window["private_signals"]
    lad = [o for s in sigs
           if (o := simulate_signal_v2(df, s, ExitConfig(nina_ladder=True))) is not None]
    assert len(lad) == 63  # 4 floor refusals from 67 signals
    lm = book_metrics(build_book(lad, 0.0), yrs)
    assert lm["trades"] == 57
    assert lm["pf"] == pytest.approx(1.41, abs=0.02)
    assert lm["return_pct"] == pytest.approx(13.68, abs=0.3)
    lh1, lh2 = _half_books(lad, n)
    lm1 = book_metrics(build_book(lh1, 0.0), yrs / 2)
    lm2 = book_metrics(build_book(lh2, 0.0), yrs / 2)
    assert (lm1["trades"], lm2["trades"]) == (19, 38)
    assert lm1["pf"] == pytest.approx(1.24, abs=0.02)
    assert lm2["pf"] == pytest.approx(1.50, abs=0.02)
    # the playbook end-to-end: shared verdict + gate + ladder
    cands = TrendlineRetestPlaybook().candidates(window["ctx"])
    assert len(cands) == 62  # 67 signals - 4 floor refusals - 1 gated
    gm = book_metrics(build_book([c.outcome for c in cands], 0.0), yrs)
    assert gm["trades"] == 56
    assert gm["pf"] == pytest.approx(1.37, abs=0.02)
    assert gm["return_pct"] == pytest.approx(12.30, abs=0.3)
    # the single gated signal sits in H1 and won +1.05R under the control
    gated = [s for s in sigs if soft_regime_gate(window["states"][s.index])[0]]
    assert len(gated) == 1 and gated[0].index < n // 2


def test_trendline_playbook_candidates_use_ladder_and_gate(window):
    from goldenswing.playbooks.trendline_retest import TrendlineRetestPlaybook
    cands = TrendlineRetestPlaybook().candidates(window["ctx"])
    assert all(c.outcome.ladder for c in cands)
    assert all(c.playbook == "trendline_retest" for c in cands)
    # the gate only ever removes — never more candidates than the
    # 67-signal private scan, and every candidate survives the gate
    assert len(cands) <= 67
    assert len(cands) > 0


# --------------------------------------------------------------------------
# (e) floor refusal is order-time, not signal — parity decomposition
# --------------------------------------------------------------------------
def test_floor_refusal_is_order_time_not_signal():
    """The Nina ladder's fill-R floor refuses a trade whose actual fill
    collapses R below 1.50R.  That refusal is ORDER-time, not signal:
    the signal is still emitted by the scanner AND by live_signal, and
    only the exit simulation (``candidates()``) drops it.  This pins
    the exact decomposition on the paper-loop window
    (``load_gold_h1`` last 3000 bars, same frame as
    ``test_paper_loop.py``):

    * live == raw scanner − soft-blocked (signal parity);
    * candidates == live − floor-refused (exit-stage refusal only).

    If this test fails, either the scanner/live paths diverged (a real
    parity break) or the floor stopped refusing (a real floor break) —
    the two failures have different causes and different fixes.
    """
    from goldenswing.features.engine import read_and_featurize
    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.trendline_retest import (
        TrendlineRetestPlaybook,
        soft_regime_gate,
        trendline_verdict,
    )

    df = load_gold_h1().iloc[-3000:].copy()
    states = read_and_featurize(df, None)
    ctx = EngineContext(df=df, states=states, years=0.5,
                        instrument="XAUUSD")
    verdict = trendline_verdict(df, states)
    raw = verdict["retest_signals"]
    assert len(raw) > 5, "test window needs real signal density"

    def _key(sig):
        return (sig.index, sig.direction, round(sig.entry_ref, 6),
                round(sig.invalidation, 6),
                tuple(round(x, 6) for x in (sig.targets or [])),
                round(sig.atr, 6))

    # Signal level: live reproduces the raw scanner minus the
    # signal-level soft gate (applied in both paths).
    pb = TrendlineRetestPlaybook()
    n = len(df)
    live = [sig for t in range(n - 1)
            for sig in pb.live_signal(states, t, df)]
    assert sorted(_key(s) for s in live) == sorted(
        _key(s) for s in raw
        if not soft_regime_gate(states[s.index])[0])

    # Exit level: every live signal the ladder refuses is absent from
    # candidates(), and NOTHING else is absent — the floor is the only
    # difference between the two sets.
    refused = [s for s in live
               if simulate_signal_v2(df, s,
                                     ExitConfig(nina_ladder=True)) is None]
    assert refused, "expected at least one floor-refused signal on " \
        "this window (the bar-2056 retest: fill R 1.32 < 1.50 floor)"
    cands = pb.candidates(ctx)
    cand_keys = {_key(c.outcome.signal) for c in cands}
    live_keys = {_key(s) for s in live}
    assert live_keys - cand_keys == {_key(s) for s in refused}
    assert cand_keys <= live_keys
    # ... and every refused signal is refused FOR THE FLOOR: the
    # default (partial+trail) simulation still returns an outcome.
    for s in refused:
        assert simulate_signal_v2(df, s) is not None
