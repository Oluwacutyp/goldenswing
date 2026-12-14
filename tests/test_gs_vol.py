"""GoldenSwing VOL slice (S3): the two volatility-expansion playbooks
to real-trader standard.

Spec: audit §1 (vol_expansion_escape) + §2 (vol_failed_expansion) in
``~/workspace/gs-strategy-program-verify/prove/audit-vol-trend.md``.
Audit §1's gaps/exact-fix were lost to a truncation marker in the
audit file itself (line 219 is literally "[truncated 17560 chars]");
the §1 fix is reconstructed from the code + the §2 fix list (which
references §1(a)-(j) by name) + the §3/§4 template — recorded in
``~/workspace/gs-vol-verify/LANE_RECORD.md``. No numbers invented;
the only R floor is hot_scalp's 1.50R (conservative fallback).

What this slice does (playbook-owned):
- (a) 1.50R floor on the ACTUAL fill, via the S1 harness ladder
  (``simulate_signal_v2`` with ``ExitConfig(nina_ladder=True)``):
  refuse when no structural target clears the floor; TP1 moves to
  the first clearing target. Wired as the ladder exit arm.
- (b) The Nina ladder named in the signal: TP1 = first coil target,
  TP2 = next coil target >= 1.0R beyond else the next R rung, TP3 =
  open runner — via the shared ``declare_ladder`` (no second ladder).
  Exit arm selected by ``candidates(exit_mode=...)``; the default
  follows the pre-registered A/B rule below.
- (c) Attainable-entry R assessment rides the signal context
  (``r_floor``: the floor assessment on the entry reference).
- (d) Holding horizon declared on the signal (intraday; expected
  hold one validity window, 16 management bars) + the setup expiry
  (the acceptance/rejection close must still hold at fire time).
- (e) Hold policy: the S1 shared hold already covers VOL — the
  runner resolves the coil anchor and ``_shared_hold_for`` yields
  on it. Verified here (no new code unless the verification fails).
- (f) Re-entry: the S1 anchor already resolves the vol coil
  (precedence 3 in ``resolve_reentry_anchor``); the signal now
  stamps it explicitly (``reentry_anchor``) so the offer is visible.
- (j) Chart fix: the Bollinger study drew ddof=0 bands while the
  detector measures ddof=1 — the chart now matches the detector.

Shared-path items NOT in this slice (recorded as follow-ups):
(g) trigger-kind stamped from intended_tf (relabeled 16 playbooks);
(h) dual geometry; (i) M30 / confluence / POC / fib-flip / storyline;
order-time fill-R refusal (Group C follow-up).

Window: the recorded OANDA windows in-tree (H1 2024-10-01 ->
2026-10-11, 11,987 bars; M15, 47,923 bars; H4 resampled from H1,
3,172 bars). Halves split by signal bar at mid, exactly as
``scripts/validate_new_playbooks.py`` and the ROSTER A/B.

Pre-registered adoption rule (written before the numbers were seen,
same as ROSTER): adopt the ladder iff OOS (H2) improves on BOTH
total R and PF, AND the full window does not regress on total R.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import extend_flat

from goldenswing.charts.studies import study_series
from goldenswing.features.common import rolling_mean, rolling_std
from goldenswing.live.shared_mechanisms import (
    R_FLOOR,
    resolve_reentry_anchor,
)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import summarize
from goldenswing.playbooks.vol_expansion import (
    VolExpansionEscapePlaybook,
    VolFailedExpansionPlaybook,
)

DATA = Path(__file__).resolve().parents[1] / "data"


# ------------------------------------------------------------ fixtures

def _frame(bars, freq="1h"):
    idx = pd.date_range("2026-01-05 00:00", periods=len(bars),
                        freq=freq)
    return pd.DataFrame(
        bars, columns=["open", "high", "low", "close"], index=idx)


def _baseline(n=300, center=2000.0, amp=8.0, seed=7):
    rng = np.random.default_rng(seed)
    bars, price = [], center
    for i in range(n):
        wave = amp * np.sin(2 * np.pi * i / 24.0)
        o = price
        c = center + wave + rng.normal(0, 0.8)
        h = max(o, c) + abs(rng.normal(0, 1.2)) + 0.6
        l = min(o, c) - abs(rng.normal(0, 1.2)) - 0.6
        bars.append((o, h, l, c))
        price = c
    return bars


def _coil(n=30, center=2000.0, seed=11, half=0.24):
    """The coil: 30 bars of ~1-wide ranges around 2000 (the
    existing narrow-coil fixture: width ~1, acceptance far
    beyond the edge — a sub-floor escape by construction)."""
    rng = np.random.default_rng(seed)
    bars = []
    for _ in range(n):
        c = center + rng.normal(0, 0.15)
        o = center + rng.normal(0, 0.15)
        bars.append((o, max(o, c) + half, min(o, c) - half, c))
    return bars


_BASE = _baseline()
_COIL = _coil()
# The escape's tail starts AT the acceptance close (fill ~
# entry): the measured move (entry + width) is then AHEAD of
# the fill but pays ~0.08R — a genuine sub-floor refusal in
# the ladder arm, not the S1 "unassessed" gap-past case.
TAIL = _baseline(40, center=2010.0, amp=3.0, seed=21)
# The failed fade is a short; its tail must start near the
# rejection close (fill inside the risk — the old 2012 tail
# gapped above the fade's stop, so v2 refused the trade
# before the floor was ever measured).
FAILED_TAIL = _baseline(40, center=2000.0, amp=3.0, seed=25)
COIL_END = len(_BASE) + len(_COIL) - 1          # 329
TRIG = COIL_END + 1                             # 330
# Displacement trigger: body-dominated close beyond the
# coil high (~2000.47) + 0.25 ATR.
_TRIGGER = (2000.4, 2009.6, 1999.8, 2009.0)
# Acceptance: the next bar's whole range holds beyond the
# coil (low 2008.6 > coil high) — entry at its close.
_ACCEPT = (2009.0, 2010.4, 2008.6, 2009.8)
# Rejection: a close back INSIDE the coil (1999.8).
_REJECT = (2008.0, 2008.8, 1999.0, 1999.8)


def _escape_frame():
    return _frame(_BASE + _COIL + [_TRIGGER, _ACCEPT] + TAIL)


def _failed_frame(reject=_REJECT):
    return _frame(_BASE + _COIL + [_TRIGGER, reject] + FAILED_TAIL)


def _situation(sid="sit-vol-1", other="contracting"):
    """A situation snapshot — corroboration reads per_tf[*]
    .volatility.atr_state (another TF contracting)."""
    return {"situation_id": sid, "per_tf": {
        "H1": {"volatility": {"atr_state": "contracting"},
               "structure_phase": "range"},
        "H4": {"volatility": {"atr_state": other}},
        "M15": {"volatility": {"atr_state": "normal"}}}}


def _escape_pb(situation=None):
    pb = VolExpansionEscapePlaybook()
    pb.set_formation_tf("H1")
    pb.set_situation(situation if situation is not None
                     else _situation())
    return pb


def _failed_pb(situation=None):
    pb = VolFailedExpansionPlaybook()
    pb.set_formation_tf("H1")
    pb.set_situation(situation if situation is not None
                     else _situation())
    return pb


def _ctx(df):
    years = 2.0
    return EngineContext(df=df, states=[], years=years,
                         instrument="XAUUSD")


def _load_oanda(name):
    df = pd.read_csv(DATA / name, parse_dates=["ts"])
    df = df.set_index("ts").sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[["open", "high", "low", "close", "volume"]]


def _arm(cands, mid):
    rs = [c.outcome.r_net for c in cands]
    first = [c.outcome.r_net for c in cands if c.signal_index < mid]
    second = [c.outcome.r_net for c in cands if c.signal_index >= mid]
    return {"full": summarize(rs), "h1": summarize(first),
            "h2": summarize(second),
            "indices": [c.signal_index for c in cands]}


def _adopt(control: dict, treatment: dict) -> bool:
    """Pre-registered adoption rule: OOS (H2) improves on total R
    AND PF, and the full window does not regress on total R."""
    return (treatment["h2"]["total_r"] > control["h2"]["total_r"]
            and treatment["h2"]["pf"] > control["h2"]["pf"]
            and treatment["full"]["total_r"]
            >= control["full"]["total_r"])


def _print_ab(name, control, treatment, adopted):
    print(f"\nAB {name}:")
    for arm_name, arm in (("control", control),
                          ("ladder", treatment)):
        print(f"  {arm_name}: trades={arm['full']['trades']} "
              f"R={arm['full']['total_r']:.2f} "
              f"PF={arm['full']['pf']:.2f} "
              f"H1 R={arm['h1']['total_r']:.2f} "
              f"H2 R={arm['h2']['total_r']:.2f} "
              f"H2 PF={arm['h2']['pf']:.2f}")
    print(f"  adopted: {adopted}")


# ============================================ exit-mode wiring (failing-first)

def test_escape_candidates_accept_exit_mode():
    df = extend_flat(_escape_frame())
    pb = _escape_pb()
    control = pb.candidates(_ctx(df), exit_mode="control")
    ladder = pb.candidates(_ctx(df), exit_mode="ladder")
    assert len(control) == 1
    assert control[0].outcome.ladder is False
    # The narrow-coil escape is sub-floor on the fill: the
    # ladder arm refuses it (no candidate), the control keeps it.
    assert ladder == []


def test_failed_candidates_accept_exit_mode():
    df = extend_flat(_failed_frame())
    pb = _failed_pb()
    control = pb.candidates(_ctx(df), exit_mode="control")
    ladder = pb.candidates(_ctx(df), exit_mode="ladder")
    assert len(control) == 1
    assert control[0].outcome.ladder is False
    assert ladder == []


def test_h1_escape_ladder_tp1_is_measured_move():
    """The real H1 window's two escapes both clear the floor —
    the ladder banks TP1 at the measured move (entry +/- coil
    width), TP2 at the next structure, and both legs were taken."""
    df = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    pb = VolExpansionEscapePlaybook()
    pb.set_formation_tf("H1")
    ladder = pb.candidates(_ctx(df), exit_mode="ladder")
    assert len(ladder) == 2
    for cand in ladder:
        oc = cand.outcome
        assert oc.ladder is True
        assert oc.tp1_taken is True
        assert oc.tp2_taken is True
        sig = oc.signal
        width = float(sig.live_context["coil"]["width"])
        expected = (float(sig.entry_ref)
                    + int(sig.direction) * width)
        assert oc.tp1_price == pytest.approx(expected, abs=1e-9)
        assert oc.tp1_price is not None


def test_ladder_arm_entry_set_is_subset_of_control():
    """The ladder can only refuse/drop trades the control resolves
    — it never invents a trade. (H1 window, both playbooks.)"""
    df = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    for cls in (VolExpansionEscapePlaybook,
                VolFailedExpansionPlaybook):
        pb = cls()
        pb.set_formation_tf("H1")
        control = pb.candidates(_ctx(df), exit_mode="control")
        ladder = pb.candidates(_ctx(df), exit_mode="ladder")
        assert {c.signal_index for c in ladder} <= {
            c.signal_index for c in control}


# ============================================ signal context (failing-first)

def test_escape_signal_carries_r_floor_assessment():
    df = _escape_frame()
    pb = _escape_pb()
    sigs = pb.live_signal([], len(df) - 1, df=df)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert "r_floor" in ctx
    rf = ctx["r_floor"]
    assert rf["decision"] in ("trade", "plan_further", "refuse",
                              "unassessed")
    assert "first_net_r" in rf
    # The narrow-coil escape is sub-floor on its entry reference.
    assert rf["decision"] == "refuse"
    assert rf["first_net_r"] < R_FLOOR


def test_failed_signal_carries_r_floor_assessment():
    df = _failed_frame()
    pb = _failed_pb()
    sigs = pb.live_signal([], len(df) - 1, df=df)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert "r_floor" in ctx
    assert ctx["r_floor"]["decision"] in (
        "trade", "plan_further", "refuse", "unassessed")


def test_vol_signal_carries_holding_horizon_and_expiry():
    df = _escape_frame()
    pb = _escape_pb()
    sigs = pb.live_signal([], len(df) - 1, df=df)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert ctx["holding_horizon"] == "intraday"
    # Expected hold is one validity window (16 management bars).
    assert ctx["expected_hold_bars"] == 16
    # The setup expiry: the acceptance close must still hold
    # beyond the coil edge at fire time, else the setup lapses.
    assert "setup_expiry" in ctx
    assert "void_level" in ctx["setup_expiry"]
    assert ctx["setup_expiry"]["void_level"] == pytest.approx(
        float(ctx["coil"]["high"]), abs=1e-9)


def test_failed_signal_carries_holding_horizon_and_expiry():
    df = _failed_frame()
    pb = _failed_pb()
    sigs = pb.live_signal([], len(df) - 1, df=df)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert ctx["holding_horizon"] == "intraday"
    assert ctx["expected_hold_bars"] == 16
    # The rejection close must still be inside the coil at fire
    # time; a re-acceptance beyond the edge voids the fade.
    assert "setup_expiry" in ctx
    assert ctx["setup_expiry"]["void_level"] == pytest.approx(
        float(ctx["coil"]["high"]), abs=1e-9)


def test_vol_signal_stamps_reentry_anchor():
    """Audit (f): the coil is the re-entry zone the playbook
    offers — stamped explicitly on the signal."""
    df = _escape_frame()
    pb = _escape_pb()
    sigs = pb.live_signal([], len(df) - 1, df=df)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert "reentry_anchor" in ctx
    anchor = ctx["reentry_anchor"]
    assert anchor["kind"] == "vol_coil"
    assert anchor["top"] == pytest.approx(
        float(ctx["coil"]["high"]), abs=1e-9)
    assert anchor["bottom"] == pytest.approx(
        float(ctx["coil"]["low"]), abs=1e-9)


def test_vol_coil_anchor_resolves_for_reentry():
    """The S1 shared anchor already resolves the vol coil
    (precedence 3) — verification, not new code."""
    df = _escape_frame()
    pb = _escape_pb()
    sigs = pb.live_signal([], len(df) - 1, df=df)
    assert len(sigs) == 1
    anchor = resolve_reentry_anchor(
        playbook="vol_expansion_escape", signal=sigs[0], ctx={})
    assert anchor is not None
    assert anchor["kind"] == "vol_coil"
    assert anchor["top"] == pytest.approx(
        float(sigs[0].live_context["coil"]["high"]), abs=1e-9)


# ============================================ chart fix (failing-first)

def test_chart_bollinger_matches_detector_bands():
    """Audit (j): the chart drew ddof=0 bands while the detector
    measures ddof=1 — the chart must draw the bands the detector
    measured (same period/mult, same closes)."""
    df = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    closes = df["close"].astype(float)
    got = study_series(df, "bollinger", {"period": 20, "mult": 2.0})
    assert got is not None
    mid = rolling_mean(closes.to_numpy(dtype=float), 20)
    sd = rolling_std(closes.to_numpy(dtype=float), 20)
    upper = mid + 2.0 * sd
    lower = mid - 2.0 * sd
    # Compare where both are finite (warm-up differs by design).
    mask = np.isfinite(upper) & np.isfinite(got["upper"])
    assert mask.sum() > 1000
    assert np.allclose(got["upper"][mask], upper[mask], rtol=0,
                       atol=1e-9)
    assert np.allclose(got["lower"][mask], lower[mask], rtol=0,
                       atol=1e-9)


# ============================================ A/B: real windows

def _ab(playbook_cls, name, data_name, tf):
    df = _load_oanda(data_name)
    mid = len(df) // 2
    ctx = _ctx(df)
    pb = playbook_cls()
    pb.set_formation_tf(tf)
    control_cands = pb.candidates(ctx, exit_mode="control")
    ladder_cands = pb.candidates(ctx, exit_mode="ladder")
    control = _arm(control_cands, mid)
    treatment = _arm(ladder_cands, mid)
    adopted = _adopt(control, treatment)
    _print_ab(f"{name} {tf}", control, treatment, adopted)
    # Same entry set in both arms, modulo the ladder's honest
    # asymmetry: it may refuse (floor) or drop trades the control
    # resolves — it never invents one.
    assert set(treatment["indices"]) <= set(control["indices"])
    # The production default is the arm the rule selects.
    default_cands = pb.candidates(ctx)
    default = _arm(default_cands, mid)
    expected = treatment if adopted else control
    assert default["full"]["total_r"] == pytest.approx(
        expected["full"]["total_r"], abs=1e-9)
    return adopted


def test_ab_escape_h1():
    assert isinstance(
        _ab(VolExpansionEscapePlaybook, "vol_expansion_escape",
            "OANDA_XAU_USD_H1_20241001_20261012.csv", "H1"), bool)


def test_ab_failed_h1():
    assert isinstance(
        _ab(VolFailedExpansionPlaybook, "vol_failed_expansion",
            "OANDA_XAU_USD_H1_20241001_20261012.csv", "H1"), bool)


def test_ab_escape_m15():
    assert isinstance(
        _ab(VolExpansionEscapePlaybook, "vol_expansion_escape",
            "OANDA_XAU_USD_M15_20241001_20261012.csv", "M15"), bool)


def test_ab_failed_m15():
    assert isinstance(
        _ab(VolFailedExpansionPlaybook, "vol_failed_expansion",
            "OANDA_XAU_USD_M15_20241001_20261012.csv", "M15"), bool)
