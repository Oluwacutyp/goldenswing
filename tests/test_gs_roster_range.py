"""Roster Wave-3 Group F: range family (audit §12-15).

Failing-first lane record for the range exit + the §12-15 fixes.

Pre-registered adoption rule (same as Wave 1): a new exit is adopted
iff (a) the OOS half (H2) improves on BOTH total R and PF vs the
control on the same window, AND (b) the full window does not regress
on total R.  The production default must equal the arm this rule
selects; the A/B tests below derive the expected default from the
rule at runtime and assert it.

Window: the recorded validation window, OANDA XAUUSD H1
2024-10-01 -> 2026-10-11, 11987 bars (``data/`` in-tree).  Halves
split by signal bar at mid, exactly as Wave 1.  The repo has NO
native H4 file, so H4 is the resample of the same H1 — the same
construction the existing range tests use (``test_range_regime.py``);
the live runner threads native H4.  Stated here so the numbers are
read with that caveat, not as native-H4 validation.

The 1.50R floor is the conservative fallback from hot scalp
(``live.shared_mechanisms.R_FLOOR``), NOT a Paul/Nina number.
"""
from __future__ import annotations

import copy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import extend_flat

from goldenswing.backtest.harness import simulate_signal_v2
from goldenswing.live.range import RangeDef
from goldenswing.live.shared_mechanisms import R_FLOOR
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import summarize
from goldenswing.playbooks.range_regime import (
    RangeCompressionBreakoutPlaybook,
    RangeMeanReversionPlaybook,
    RangeQMPlaybook,
    RangeSweepReclaimPlaybook,
    _breakout_absorption,
    _to_signal,
    attainable_r_to_target,
    compression_score,
    simulate_range_exit,
)

DATA = Path(__file__).resolve().parents[1] / "data" \
    / "OANDA_XAU_USD_H1_20241001_20261012.csv"

ATR = 10.0


def _rng(*, high=4200.0, low=4100.0, compressed=False):
    return RangeDef(high=high, low=low, mid=(high + low) / 2.0,
                    width=high - low, atr=ATR, touches_high=2,
                    touches_low=2, compressed=compressed,
                    high_index=0, low_index=0)


def _arr(rows):
    """OHLC numpy arrays from [(o, h, l, c), ...]."""
    a = np.array(rows, dtype=float)
    return a[:, 0], a[:, 1], a[:, 2], a[:, 3]


def _flat(n, px=4150.0):
    return [(px, px + 1.0, px - 1.0, px) for _ in range(n)]


# ------------------------------------------------------------ unit: range exit
def _range_signal(*, direction=-1, entry_ref=4180.0, inv=4210.0,
                  targets=(4150.0,), index=10):
    # _declining_df starts 2026-01-01 hourly UTC: the stamp must BE
    # bar `index`'s stamp (harness clock contract).
    return _to_signal(index=index,
                      timestamp=pd.Timestamp("2026-01-01", tz="UTC")
                      + pd.Timedelta(hours=index),
                      direction=direction, score=70.0, kind="range_sweep_reclaim",
                      factors=["range_sweep_reclaim"], entry_ref=entry_ref,
                      invalidation=inv, targets=list(targets), atr=ATR,
                      context={"range": _rng().to_dict()})


def _declining_df():
    """After bar 10: open 4178, falls through mid 4150, then edge 4100."""
    rows = [(4150.0, 4151.0, 4149.0, 4150.0)] * 11
    rows += [(4178.0, 4179.0, 4170.0, 4170.0),   # 11 entry bar
             (4170.0, 4171.0, 4150.0, 4152.0),   # 12 TP1 (mid) touched
             (4152.0, 4153.0, 4120.0, 4122.0),   # 13
             (4122.0, 4123.0, 4100.0, 4105.0),   # 14 TP2 (opp edge) touched
             (4105.0, 4106.0, 4100.0, 4102.0)]  # 15
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="h", tz="UTC")
    return pd.DataFrame({"open": [r[0] for r in rows],
                         "high": [r[1] for r in rows],
                         "low": [r[2] for r in rows],
                         "close": [r[3] for r in rows],
                         "volume": [100.0] * len(rows)}, index=idx)


def test_range_exit_banks_mid_then_opposite_edge_and_closes():
    sig = _range_signal()
    df = _declining_df()
    oc = simulate_range_exit(df, sig, tp2_price=4100.0)
    assert oc is not None
    assert oc.tp1_taken and oc.tp2_taken
    assert oc.exit_reason == "target"
    assert oc.tp1_price == pytest.approx(4150.0)
    assert oc.tp2_price == pytest.approx(4100.0)
    # 50% at mid (0.81R) + 50% at opposite edge (2.26R), minus cost.
    # Risk for the short is the distance from entry up to the
    # buffered stop: (4210 + 2.5) - 4178 = 34.5.
    risk = (4210.0 + 0.25 * ATR) - 4178.0
    expect = (0.5 * (4178.0 - 4150.0) / risk
              + 0.5 * (4178.0 - 4100.0) / risk - 0.45 / risk)
    assert oc.r_net == pytest.approx(expect, abs=1e-9)


def test_range_exit_differs_from_v2_partial_trail_on_same_bars():
    """The old behaviour (v2) does NOT close at the opposite edge: the
    mid is below its 1.0R partial floor, so no partial banks and the
    rest trails past the mid.  The range exit is the fix."""
    sig = _range_signal()
    df = _declining_df()
    oc_v2 = simulate_signal_v2(extend_flat(df), sig)
    oc_range = simulate_range_exit(df, sig, tp2_price=4100.0)
    assert oc_v2 is not None and oc_range is not None
    assert oc_v2.exit_reason != "target"  # v2 never banks TP2 as a close
    assert oc_range.exit_reason == "target"
    assert oc_range.r_net != pytest.approx(oc_v2.r_net, abs=1e-9)


# ------------------------------------------------------------ unit: attainable R
def test_attainable_r_floor_is_1p50():
    assert R_FLOOR == pytest.approx(1.50)


def test_attainable_r_refuses_sub_floor_and_passes_above():
    # Short: entry 4180, stop 4212.5, mid 4150 -> R = 30/32.5 = 0.92.
    assert attainable_r_to_target(entry_fill=4180.0, stop=4212.5,
                                  direction=-1, target=4150.0) \
        == pytest.approx(0.92, abs=0.01)
    assert attainable_r_to_target(entry_fill=4180.0, stop=4212.5,
                                  direction=-1, target=4150.0) < R_FLOOR
    # Long: entry 4110, stop 4090, target 4150 -> R = 2.0.
    assert attainable_r_to_target(entry_fill=4110.0, stop=4090.0,
                                  direction=+1, target=4150.0) \
        == pytest.approx(2.0)


# ------------------------------------------------------------ unit: mutual exclusion
def _double_fire_rows():
    """Bar 10 fires BOTH sweep_reclaim (short) and QM (short) pre-fix:
    head at 6 (4215), pullback low 4160 at 7 (neckline), retest high
    4208 at 9 which is ALSO the sweep bar (wick beyond 4200, close
    back inside), trigger close 4155 at 10 through the neckline
    (still above the 4150 mid target)."""
    rows = _flat(6)
    rows += [(4210.0, 4215.0, 4205.0, 4212.0),   # 6 head beyond edge
             (4175.0, 4180.0, 4160.0, 4170.0),   # 7 pullback (neckline 4160)
             (4195.0, 4200.0, 4180.0, 4196.0),   # 8 retest candidate
             (4199.0, 4208.0, 4190.0, 4195.0),   # 9 retest high + sweep bar
             (4158.0, 4159.0, 4152.0, 4155.0)]   # 10 trigger / confirm
    return rows


def test_qm_stands_down_when_sweep_fires_same_bar():
    """Audit §13d: the docstring claims the four patterns are mutually
    exclusive 'by construction', but on the recorded window 7 bars
    double-fire QM + sweep (bars 1000, 2983, 6846, 7333, 9308, 9314,
    11682).  The claim is FALSE; the fix is QM stands down."""
    o, h, l, c = _arr(_double_fire_rows())
    rng = _rng()
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    sweep = RangeSweepReclaimPlaybook()._detect_at(o, h, l, c, 10, rng, ts)
    qm = RangeQMPlaybook()._detect_at(o, h, l, c, 10, rng, ts)
    assert sweep is not None  # the confirmed sweep still fires
    assert qm is None  # QM stands down on the same bar


def test_qm_still_fires_without_a_sweep_on_the_same_bar():
    """The stand-down is narrow: a QM with no sweep bar beside it
    still fires (retest bar 8 at 4208, bar 9 a plain inside bar)."""
    rows = _flat(6)
    rows += [(4210.0, 4215.0, 4205.0, 4212.0),   # 6 head
             (4175.0, 4180.0, 4160.0, 4170.0),   # 7 pullback
             (4195.0, 4208.0, 4180.0, 4196.0),   # 8 retest high 4208
             (4199.0, 4200.5, 4190.0, 4195.0),   # 9 inside, NOT a sweep
             (4158.0, 4159.0, 4152.0, 4155.0)]   # 10 trigger
    o, h, l, c = _arr(rows)
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    qm = RangeQMPlaybook()._detect_at(o, h, l, c, 10, _rng(), ts)
    assert qm is not None
    assert qm.live_context["retest_depth_atr"] == pytest.approx(0.8)


def _sweep_and_meanrev_rows():
    """Bar 10 is BOTH a sweep confirm (bar 9 swept, close inside) and
    a mean-reversion rejection (wick inside the band, 3x body)."""
    rows = _flat(9)
    rows += [(4199.0, 4210.0, 4190.0, 4198.0),   # 9 sweep bar
             (4195.0, 4199.5, 4190.0, 4193.5)]   # 10 rejection, wick 4.5/body 1.5
    return rows


def test_meanrev_stands_down_when_sweep_fires_same_bar():
    o, h, l, c = _arr(_sweep_and_meanrev_rows())
    rng = _rng()
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    sweep = RangeSweepReclaimPlaybook()._detect_at(o, h, l, c, 10, rng, ts)
    mr = RangeMeanReversionPlaybook()._detect_at(o, h, l, c, 10, rng, ts)
    assert sweep is not None
    assert mr is None  # weakest signal stands down to the confirmed sweep


# ------------------------------------------------------------ unit: mean-rev wick
def test_wick_3x_rejects_a_2p5x_wick_that_2x_accepts():
    rows = _flat(10)
    # Short rejection at bar 10: wick 5.0, body 2.0 -> ratio 2.5
    # (wick = h - max(o, c) = 4199 - 4194; body = |4192 - 4194|).
    rows.append((4194.0, 4199.0, 4190.0, 4192.0))
    o, h, l, c = _arr(rows)
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    pb2 = RangeMeanReversionPlaybook()
    assert pb2.wick_min_ratio == pytest.approx(2.0)
    assert pb2._detect_at(o, h, l, c, 10, _rng(), ts) is not None
    pb3 = RangeMeanReversionPlaybook()
    pb3.wick_min_ratio = 3.0
    assert pb3._detect_at(o, h, l, c, 10, _rng(), ts) is None


# ------------------------------------------------------------ unit: breakout stop
def _breakout_rows(*, direction=+1):
    rows = _flat(11, px=4150.0)
    if direction > 0:
        # Bar 11 closes above the edge with displacement; bar 12 too.
        rows.append((4205.0, 4212.0, 4195.0, 4210.0))   # 11 breakout bar
        rows.append((4210.0, 4215.0, 4205.0, 4213.0))   # 12
    else:
        rows.append((4095.0, 4105.0, 4088.0, 4090.0))   # 11 breakout bar
        rows.append((4090.0, 4095.0, 4085.0, 4087.0))   # 12
    return rows


def test_breakout_stop_is_structural_not_inside_the_edge():
    """Audit §15b: the old stop sat 0.25 ATR INSIDE the edge (4197.5
    long) — where hunts go.  The stop is now beyond the breakout
    bar's opposite extreme: low 4195 - 2.5 = 4192.5."""
    o, h, l, c = _arr(_breakout_rows(direction=+1))
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    sig = RangeCompressionBreakoutPlaybook()._detect_at(
        o, h, l, c, 11, _rng(compressed=True), ts)
    assert sig is not None
    assert sig.invalidation == pytest.approx(4195.0 - 0.25 * ATR)
    assert sig.invalidation < 4200.0 - 0.25 * ATR  # not the old inside-edge stop
    o, h, l, c = _arr(_breakout_rows(direction=-1))
    sig = RangeCompressionBreakoutPlaybook()._detect_at(
        o, h, l, c, 11, _rng(compressed=True), ts)
    assert sig is not None
    assert sig.invalidation == pytest.approx(4105.0 + 0.25 * ATR)


# ------------------------------------------------------------ unit: absorption + score
def test_breakout_absorption_read():
    o, h, l, c = _arr(_breakout_rows(direction=+1))
    v = np.array([100.0] * 11 + [300.0])
    read = _breakout_absorption(o, h, l, c, v, 11, 4200.0, +1, ATR)
    assert read["read"] == "absorbed"
    assert read["volume_ratio"] == pytest.approx(3.0)
    assert read["score"] == 2
    assert _breakout_absorption(o, h, l, c, None, 11, 4200.0, +1, ATR)["read"] \
        == "unavailable"


def test_compression_score_is_computed_not_hardcoded_64():
    strong = compression_score(width_atr=6.0, displacement_atr=1.0,
                               confirm_body_atr=1.0)
    weak = compression_score(width_atr=2.0, displacement_atr=0.3,
                             confirm_body_atr=0.2)
    assert strong > weak
    assert strong != pytest.approx(64.0) or weak != pytest.approx(64.0)
    o, h, l, c = _arr(_breakout_rows(direction=+1))
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    sig = RangeCompressionBreakoutPlaybook()._detect_at(
        o, h, l, c, 11, _rng(compressed=True), ts)
    assert sig is not None
    assert sig.score == pytest.approx(
        compression_score(width_atr=10.0, displacement_atr=1.0,
                          confirm_body_atr=0.5))
    assert "absorption" in sig.live_context


def test_sweep_on_compressed_range_is_flagged_not_blocked():
    """Audit §12c as scored evidence first: the sweep still fires,
    but carries the breakout-contradiction factor (the block variant
    was measured and rejected — see the A/B test below)."""
    o, h, l, c = _arr(_double_fire_rows())
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    sig = RangeSweepReclaimPlaybook()._detect_at(
        o, h, l, c, 10, _rng(compressed=True), ts)
    assert sig is not None
    assert "compressed_range_breakout_contradiction" in sig.factors
    assert sig.live_context["range"]["compressed"] is True


# ------------------------------------------------------------ A/B on the recorded window
def _load_oanda():
    df = pd.read_csv(DATA, parse_dates=["ts"])
    df = df.set_index("ts").sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[["open", "high", "low", "close", "volume"]]


def _h4(df):
    return df.resample("4h").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last",
         "volume": "sum"}).dropna()


def _ctx(df):
    return EngineContext(df=df, states=[], years=2.0, instrument="XAUUSD")


def _arm(cands, mid):
    rs = [c.outcome.r_net for c in cands]
    idx = [c.signal_index for c in cands]
    return {"full": summarize(rs),
            "h1": summarize([r for r, i in zip(rs, idx) if i < mid]),
            "h2": summarize([r for r, i in zip(rs, idx) if i >= mid])}


def _adopt(control, treatment):
    return (treatment["h2"]["total_r"] > control["h2"]["total_r"]
            and treatment["h2"]["pf"] > control["h2"]["pf"]
            and treatment["full"]["total_r"] >= control["full"]["total_r"])


def _print_ab(name, control, treatment, adopted, tag="range exit"):
    def row(t, s):
        return (f"{t:>4} n={s['trades']:>3} R={s['total_r']:+7.1f} "
                f"PF={s['pf']:5.2f} avg={s['avg_r']:+.2f}")
    print(f"\n== {name}: v2 control vs {tag} ==")
    print("CONTROL " + row("full", control["full"]) + " | "
          + row("H1", control["h1"]) + " | " + row("H2", control["h2"]))
    print("TREAT   " + row("full", treatment["full"]) + " | "
          + row("H1", treatment["h1"]) + " | " + row("H2", treatment["h2"]))
    print(f"ADOPT {tag}: {'YES' if adopted else 'NO'} "
          f"(rule: H2 R and PF improve, full R not worse)")


def _cands(cls, df, h4f, exit_mode=None):
    pb = cls()
    pb.set_h4_frame(h4f)
    if exit_mode is None:
        return pb.candidates(_ctx(df))
    return pb.candidates(_ctx(df), exit_mode=exit_mode)


def _refused(cands, df):
    """Drop candidates whose fill-R to the primary target is < 1.50R.
    Exact for standalone-simulated candidates: refusing a signal is
    dropping its outcome."""
    out = []
    opens = df["open"].to_numpy(dtype=float)
    for cand in cands:
        sig = cand.outcome.signal
        j = sig.index
        if j + 1 >= len(df):
            continue
        fill = float(opens[j + 1])
        stop0 = sig.invalidation - sig.direction * 0.25 * sig.atr
        if attainable_r_to_target(entry_fill=fill, stop=stop0,
                                  direction=sig.direction,
                                  target=sig.targets[0]) >= R_FLOOR:
            out.append(cand)
    return out


def test_ab_sweep_range_exit_adopted():
    df = _load_oanda()
    h4f = _h4(df)
    mid = len(df) // 2
    control = _arm(_cands(RangeSweepReclaimPlaybook, df, h4f, "control"), mid)
    treatment = _arm(_cands(RangeSweepReclaimPlaybook, df, h4f, "range"), mid)
    adopted = _adopt(control, treatment)
    _print_ab("range_sweep_reclaim", control, treatment, adopted)
    assert adopted, "range exit must improve H2 R+PF and full R to adopt"
    assert treatment["h1"]["pf"] >= 1.10 and treatment["h2"]["pf"] >= 1.10
    # Production default == the adopted arm.
    default = _arm(_cands(RangeSweepReclaimPlaybook, df, h4f), mid)
    assert default["full"]["total_r"] == pytest.approx(
        treatment["full"]["total_r"], abs=1e-9)
    assert RangeSweepReclaimPlaybook.live is True


def test_ab_sweep_refusal_and_compression_block_rejected():
    """The 1.50R refusal and the compressed-range block are measured
    variants, not adopted: refusal drops the full-window R, the block
    drops H2 R vs the adopted range-only arm."""
    df = _load_oanda()
    h4f = _h4(df)
    mid = len(df) // 2
    rng = _cands(RangeSweepReclaimPlaybook, df, h4f, "range")
    rng_arm = _arm(rng, mid)
    refuse_arm = _arm(_refused(rng, df), mid)
    blocked = [c for c in rng if not c.context["range"]["compressed"]]
    block_arm = _arm(blocked, mid)
    print(f"\nrange-only: full R={rng_arm['full']['total_r']:+.1f} "
          f"H2 R={rng_arm['h2']['total_r']:+.1f} PF={rng_arm['h2']['pf']:.2f}")
    print(f"+refusal : full R={refuse_arm['full']['total_r']:+.1f} "
          f"H2 R={refuse_arm['h2']['total_r']:+.1f} PF={refuse_arm['h2']['pf']:.2f}")
    print(f"+block    : full R={block_arm['full']['total_r']:+.1f} "
          f"H2 R={block_arm['h2']['total_r']:+.1f} PF={block_arm['h2']['pf']:.2f}")
    assert refuse_arm["full"]["total_r"] < rng_arm["full"]["total_r"]
    assert block_arm["h2"]["total_r"] < rng_arm["h2"]["total_r"]
    # ...so the default arm is the range-only arm, not either variant.
    default = _arm(_cands(RangeSweepReclaimPlaybook, df, h4f), mid)
    assert default["full"]["total_r"] == pytest.approx(
        rng_arm["full"]["total_r"], abs=1e-9)


def test_ab_qm_range_exit_rejected_and_not_restored():
    df = _load_oanda()
    h4f = _h4(df)
    mid = len(df) // 2
    control = _arm(_cands(RangeQMPlaybook, df, h4f, "control"), mid)
    treatment = _arm(_cands(RangeQMPlaybook, df, h4f, "range"), mid)
    adopted = _adopt(control, treatment)
    _print_ab("range_qm", control, treatment, adopted)
    assert not adopted, "range exit must NOT be adopted for QM (H2 worse)"
    default = _arm(_cands(RangeQMPlaybook, df, h4f), mid)
    assert default["full"]["total_r"] == pytest.approx(
        control["full"]["total_r"], abs=1e-9)
    # intel4b geometry seam refuses target-already-passed QM
    # triggers; the live (v2 control) arm now clears PF 1.10
    # on both halves (H2 1.14), and the playbook stays LIVE
    # (no-shadow owner order 2026-12-10).
    assert control["h1"]["pf"] >= 1.10
    assert control["h2"]["pf"] >= 1.10
    assert RangeQMPlaybook.live is True


def test_ab_meanrev_range_exit_and_wick3x_rejected_and_not_restored():
    df = _load_oanda()
    h4f = _h4(df)
    mid = len(df) // 2
    control = _arm(_cands(RangeMeanReversionPlaybook, df, h4f, "control"), mid)
    treatment = _arm(_cands(RangeMeanReversionPlaybook, df, h4f, "range"), mid)
    adopted = _adopt(control, treatment)
    _print_ab("range_mean_reversion", control, treatment, adopted)
    assert not adopted
    default = _arm(_cands(RangeMeanReversionPlaybook, df, h4f), mid)
    assert default["full"]["total_r"] == pytest.approx(
        control["full"]["total_r"], abs=1e-9)
    # Wick 3x vs 2x, same window, control exit: strictly worse.
    pb3 = RangeMeanReversionPlaybook()
    pb3.wick_min_ratio = 3.0
    pb3.set_h4_frame(h4f)
    wick3 = _arm(pb3.candidates(_ctx(df), exit_mode="control"), mid)
    print(f"\nwick 3x control: full R={wick3['full']['total_r']:+.1f} "
          f"PF={wick3['full']['pf']:.2f} H1 PF={wick3['h1']['pf']:.2f} "
          f"H2 PF={wick3['h2']['pf']:.2f}")
    assert wick3["full"]["total_r"] < control["full"]["total_r"]
    assert wick3["full"]["pf"] < control["full"]["pf"]
    # Cannot clear PF 1.10 on both halves on its live arm — the
    # exit fix is the open work, and the playbook stays LIVE
    # (no-shadow owner order 2026-12-10).
    assert control["h1"]["pf"] < 1.10
    assert RangeMeanReversionPlaybook.live is True


def test_ab_breakout_ladder_rejected_stop_and_refusal_adopted():
    """Breakout: the ladder fails the adoption rule vs the v2 control
    (H2 R worse), but the structural stop + fill-R refusal package
    passes it on the numbers — and the playbook is STILL LIVE
    (no-shadow owner order 2026-12-10): the live arm is v2 + new stop +
    refusal on n=7 total trades with H2 n=3, so PF 3.48 on 3 trades
    is not a measurement of an edge, and the H2-R margin over the
    v2 control is 0.1R.  The longer-window re-test is the open work.  The arm numbers below are real and stay
    pinned; the adoption decision is what changes — a PF number
    needs trades behind it (Wave-2 rule: >=30 per half)."""
    df = _load_oanda()
    h4f = _h4(df)
    mid = len(df) // 2
    opens = df["open"].to_numpy(dtype=float)
    # v2 control with the OLD inside-edge stop, reproduced by resetting
    # the invalidation on the scanned signals (pre-change behaviour).
    pb = RangeCompressionBreakoutPlaybook()
    pb.set_h4_frame(h4f)
    sigs = list(pb._scan(df, 0, len(df) - 1))
    ctrl_oc = []
    for j, sig, rng in sigs:
        old = copy.copy(sig)
        old.invalidation = (rng.high - 0.25 * sig.atr
                            if sig.direction > 0
                            else rng.low + 0.25 * sig.atr)
        oc = simulate_signal_v2(df, old)
        if oc is not None:
            ctrl_oc.append(oc)
    control = {"full": summarize([o.r_net for o in ctrl_oc]),
               "h1": summarize([o.r_net for o in ctrl_oc
                                if o.signal.index < mid]),
               "h2": summarize([o.r_net for o in ctrl_oc
                                if o.signal.index >= mid])}
    ladder_oc = []
    for j, sig, rng in sigs:
        d = sig.direction
        entry = float(opens[j + 1])
        stop0 = sig.invalidation - d * 0.25 * sig.atr
        risk = (entry - stop0) * d
        if risk <= 0:
            continue
        tp1 = entry + d * R_FLOOR * risk
        oc = simulate_range_exit(df, sig, tp2_price=sig.targets[0],
                                 tp1_price=tp1, runner=True)
        if oc is not None:
            ladder_oc.append(oc)
    ladder = {"full": summarize([o.r_net for o in ladder_oc]),
              "h1": summarize([o.r_net for o in ladder_oc
                               if o.signal.index < mid]),
              "h2": summarize([o.r_net for o in ladder_oc
                               if o.signal.index >= mid])}
    _print_ab("range_compression_breakout", control, ladder,
              _adopt(control, ladder), tag="breakout ladder")
    assert not _adopt(control, ladder), "ladder must NOT adopt (H2 R worse)"
    # Live arm: default candidates (v2 + new structural stop + refusal).
    live = _arm(_cands(RangeCompressionBreakoutPlaybook, df, h4f), mid)
    print(f"\nLIVE (v2+new stop+refusal): full R={live['full']['total_r']:+.1f} "
          f"PF={live['full']['pf']:.2f} H1 PF={live['h1']['pf']:.2f} "
          f"H2 PF={live['h2']['pf']:.2f} n={live['full']['trades']}")
    assert live["h2"]["total_r"] > control["h2"]["total_r"]
    assert live["h2"]["pf"] > control["h2"]["pf"]
    assert live["full"]["total_r"] >= control["full"]["total_r"]
    assert live["h1"]["pf"] >= 1.10 and live["h2"]["pf"] >= 1.10
    # ... but the arm is n=7 with H2 n=3: the PF numbers are real
    # yet carry no evidence weight — the longer-window re-test is
    # the open work, and the playbook stays LIVE (no-shadow owner
    # order 2026-12-10).  The stop, refusal, absorption read and
    # computed score stay in the code.
    assert live["full"]["trades"] == 7
    assert live["h2"]["trades"] == 3
    assert RangeCompressionBreakoutPlaybook.live is True
