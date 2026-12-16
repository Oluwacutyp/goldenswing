"""GoldenSwing SESSION slice (S6): the four session playbooks to
real-trader standard.

Spec: audit §§1–4 (session_opening_breakout,
session_opening_failure, session_drive_reversal,
session_asia_sweep) in
``~/workspace/gs-strategy-program-verify/prove/audit-session-native.md``
+ AUDIT.md "SESSION + NATIVE (6)".  Shared ground: formation H1,
trigger M15, closes-only evaluation via ``_run_session_range_family``;
``live = True``, ``live_threshold = 60.0``; entry sessions London /
overlap / New York; scores are fixed bases + body bonus (breakout
64.0, failure 63.0, drive 63.0, asia 62.0, each +4.0 if
body-dominated).

What this slice does (playbook-owned):
- (a) Minimum-R gate on TP1 (audit §1(a)/§2(a)/§3(a)/§4(a)):
  the first structural target must pay >= 1.0R on the entry
  reference against the playbook's own stop, else the signal
  abstains — the compressed pattern is skipped, not re-targeted
  (the qm_m5 doctrine).  1.0R is the conservative fallback
  borrowed from qm_m5's MIN_TARGET_R (qm_m5.py:90), explicitly
  NOT Paul's/Nina's number: no record settles a session-family
  R floor.
- (b) The Nina ladder named on the signal (audit §1(b)/§2(b)/
  §3(b)/§4(c)): TP1/TP2 at the playbook's own structural targets
  + an open runner, fractions 50/25/25 (the desk's standing
  split), via the shared ``declare_ladder``.  Exit arm selected
  by ``candidates(exit_mode=...)``; the default follows the
  pre-registered A/B rule below.
- (c) Attainable-entry R assessment rides the signal context
  (``r_floor``: the floor assessment on the entry reference —
  the harness re-measures it on the actual fill at order time,
  and the S1 order-path gate refuses / re-plans sub-floor fills).
- (d) Re-entry: the signal stamps its anchor explicitly (the
  session range — the IB high/low the family already carries),
  and the shared-path fallback threading (mt5_runner) lets the
  hookup resolve the session-range reference from a position
  context that carries the signal's live_context even when no
  anchor was parked at placement.
- (e) asia_sweep second-close rule (audit §4(b)): the raid needs
  a SECOND formation close inside the Asia range — a close
  beyond the swept edge is acceptance territory and the read
  dies.  The breakout's own acceptance doctrine (2 closes +
  follow-through) is the repo's nearest precedent.
- (f) Drive TP2 KEEP (audit §3(d), measured): the tick-volume
  prior-value edge pays on the fresh export — reached 3/6 at a
  mean 2.27R (EV 1.137) vs the plain 2R rung's 1/6 (EV 0.333),
  independent reach, 64-bar horizon, unbuffered stop — so TP2
  stays the prior-value edge, labelled tick-volume (never
  dressed as traded volume).
- (g) Batch/live drift aligned (audit shared gap 5): the
  research path now simulates on the playbook's own stop (no
  second 0.25 ATR buffer) over 64 M15 bars — the live validity
  window (16 H1 bars, the trend profile's two progress windows)
  in trigger bars.

Window: the fresh MT5 export (2025-12-01 -> 2026-12-11, 24,456
M15 bars, $0.24/trade spread).  Halves split by signal bar at
mid, exactly as the VOL/ROSTER/TREND/AUCTION A/B.

Pre-registered adoption rule (written before the numbers were
seen, same as VOL/ROSTER/TREND/AUCTION): adopt the ladder iff
OOS (H2) improves on BOTH total R and PF, AND the full window
does not regress on total R.

Baseline (measured on the fresh export BEFORE this slice —
prove/probe_session_baseline.py + probe_session_baseline2.py,
$0.24 cost):
  breakout: A (today) n=9 avgR -0.109 PF 0.80; A2 (aligned) n=9
    avgR +0.176 PF 1.31.  TP1-R pass(>=1.0R) 3/9, median 0.44R.
  failure: A n=8 avgR -0.053 PF 0.92; A2 n=8 avgR -0.456 PF 0.40.
    TP1-R pass 1/8, median 0.44R.
  drive: A n=7 avgR -0.502 PF 0.30; A2 n=7 avgR -0.134 PF 0.77.
    TP1-R pass 5/7, median 1.39R.
  asia: A n=44 avgR +0.005 PF 1.01; A2 n=44 avgR -0.030 PF 0.95.
    TP1-R pass 19/44, median 0.94R; second-close confirms
    37/44, dies 7/44.

Conservative-fallback numbers in this slice (the audit's own
marking — provisional, NOT Paul/Nina, never presented as
theirs): the 1.0R TP1 gate (qm_m5's floor), the 50/25/25
fractions (the desk's standing split), the 1.0R ladder step
(hot_scalp's min_ladder_step_r).  The 1.50R order-path floor
is S1's (the hot-scalp standard).  No playbook is demoted in
this slice (owner order 2026-12-11: the demotion rule is gone;
a failing playbook is fixed, not turned off).
"""
from __future__ import annotations

import pandas as pd
import pytest
from conftest import extend_flat

from goldenswing.live.shared_mechanisms import resolve_reentry_anchor
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import summarize
from goldenswing.playbooks.session_range import (
    SESSION_HORIZON_M15_BARS,
    SESSION_MIN_TARGET_R,
    SessionAsiaSweepPlaybook,
    SessionDriveReversalPlaybook,
    SessionOpeningBreakoutPlaybook,
    SessionOpeningFailurePlaybook,
)

EXPORT = "/home/hatch/workspace/gs-mt5-export-20261211/"
COST = 0.24  # $/trade spread, the export's median (240 pts x $0.001)

# ------------------------------------------------------------ fixtures
#
# Deterministic H1 bars on ONE NY trading day: the frame starts
# Sunday 2026-01-04 23:00 UTC, so bar 0 is the trading day's
# first bar (its Initial Balance) and the day key is 2026-01-05.
# Session layout of the 24 bars (winter, session_of): 0 off ·
# 1–7 asia · 8–12 london · 13–16 overlap · 17–21 newyork ·
# 22–23 off.  M15 frames are interpolated from the H1 closes
# (4 bars per H1 bar, so the first M15 bar after formation bar k
# is index (k+1)*4).  Builders are local copies of the
# test_session_range.py shapes: the _sub1r_* builders are the
# PRE-FIX shapes the 1.0R gate refuses (frozen here as the
# refusal proof); the _pass_* builders are the re-based shapes
# that clear the gate (the same re-base the old file carries).

DAY_START = "2026-01-04 23:00"


def _bar(o, h, l, c, v=100.0):
    return (o, h, l, c, v)


def _frame(bars, start=DAY_START):
    idx = pd.date_range(start, periods=len(bars), freq="1h")
    return pd.DataFrame(
        bars, columns=["open", "high", "low", "close", "volume"],
        index=idx)


def _interp(h1, steps=4):
    closes, prev = [], float(h1["close"].iloc[0])
    for c in h1["close"]:
        for k in range(steps):
            closes.append(prev + (float(c) - prev)
                          * (k + 1) / steps)
        prev = float(c)
    bars, p = [], closes[0]
    for i, c in enumerate(closes):
        bars.append((p, max(p, c) + 0.3 + 0.04 * (i % 2),
                     min(p, c) - 0.3 - 0.05 * (i % 3), c, 25.0))
        p = c
    idx = pd.date_range(h1.index[0], periods=len(bars),
                        freq="15min")
    return pd.DataFrame(
        bars, columns=["open", "high", "low", "close", "volume"],
        index=idx)


def _asia_quiet():
    out, prev = [], 2001.0
    for c in [2000.5, 1999.5, 2000.0, 2001.0, 1999.0, 2000.0,
              2000.5]:
        out.append(_bar(prev, max(prev, c) + 0.5,
                        min(prev, c) - 0.4, c))
        prev = c
    return out


_IB_A = _bar(2000, 2002, 1998, 2001)   # IB [1998, 2002], mid 2000


def _sub1r_breakout_h1():
    """Pre-fix breakout shape: TP1 pays 0.99R on the entry
    reference — the gate refuses it."""
    return _frame([_IB_A] + _asia_quiet() + [
        _bar(2000.5, 2003.4, 2000.2, 2003.0),
        _bar(2003.0, 2003.8, 2002.9, 2003.6),
        _bar(2003.6, 2004.6, 2003.2, 2004.2),
        _bar(2004.2, 2005.0, 2003.8, 2004.6),
    ] + [_bar(2004.6, 2005.2, 2004.0, 2004.8)] * 12)


def _pass_breakout_h1():
    """Re-based breakout: the accepting close sits 0.2 lower,
    so TP1 (the measured extension) pays 1.13R."""
    return _frame([_IB_A] + _asia_quiet() + [
        _bar(2000.5, 2003.4, 2000.2, 2003.0),
        _bar(2003.0, 2003.8, 2002.9, 2003.4),
        _bar(2003.4, 2004.6, 2003.2, 2004.2),
        _bar(2004.2, 2005.0, 2003.8, 2004.6),
    ] + [_bar(2004.6, 2005.2, 2004.0, 2004.8)] * 12)


def _sub1r_failure_h1():
    """Pre-fix failure shape: TP1 (the IB mid) pays 0.27R —
    the narrow IB cannot pay 1R to its own mid."""
    return _frame([_IB_A] + _asia_quiet() + [
        _bar(2000.5, 2003.4, 2000.2, 2003.0),
        _bar(2002.5, 2003.2, 2000.5, 2001.0),
        _bar(2001.0, 2001.6, 1999.8, 2000.4),
    ] + [_bar(2000.4, 2001.2, 1999.6, 2000.2)] * 13)


def _pass_failure_h1():
    """Re-based failure: a wide IB [1996, 2004] with a tight
    probe extreme, so the mid pays 1.18R from the entry."""
    ib = _bar(2000, 2004, 1996, 2000)
    return _frame([ib] + _asia_quiet() + [
        _bar(2003.5, 2004.6, 2003.2, 2004.3),
        _bar(2004.0, 2004.5, 2002.5, 2003.0),
        _bar(2003.0, 2003.6, 2002.0, 2002.4),
    ] + [_bar(2002.4, 2003.2, 2001.6, 2002.2)] * 13)


def _sub1r_sweep_h1():
    """Pre-fix sweep shape: TP1 (the Asia mid) pays 0.44R."""
    asia, prev = [], 2000.0
    for c in [2001, 2002.5, 2001.5, 1999, 1998, 1999.5, 2000.5]:
        asia.append(_bar(prev, max(prev, c) + 0.5,
                         min(prev, c) - 0.5, c))
        prev = c
    return _frame([_bar(2000, 2004, 1996, 2000)] + asia + [
        _bar(2002.0, 2004.5, 2001.5, 2002.0),
        _bar(2002.0, 2002.6, 2000.8, 2001.2),
    ] + [_bar(2001.2, 2001.8, 2000.2, 2000.8)] * 14)


def _pass_sweep_h1():
    """Re-based sweep: a tight raid extreme (2003.3, just
    beyond the Asia high 2003.0) and a confirming close
    (2002.9) still inside the range — TP1 pays 1.27R from
    the second-close entry."""
    asia, prev = [], 2000.0
    for c in [2001, 2002.5, 2001.5, 1999, 1998, 1999.5, 2000.5]:
        asia.append(_bar(prev, max(prev, c) + 0.5,
                         min(prev, c) - 0.5, c))
        prev = c
    return _frame([_bar(2000, 2004, 1996, 2000)] + asia + [
        _bar(2002.0, 2003.3, 2001.5, 2002.0),
        _bar(2002.0, 2002.95, 2001.8, 2002.9),
    ] + [_bar(2001.2, 2001.8, 2000.2, 2000.8)] * 14)


def _dies_sweep_h1():
    """The confirming close (2003.2) lands beyond the swept
    Asia edge (2003.0) but inside the raid extreme (2003.3):
    the day machine leaves the sweep SWEPT — only the
    second-close rule kills the read."""
    asia, prev = [], 2000.0
    for c in [2001, 2002.5, 2001.5, 1999, 1998, 1999.5, 2000.5]:
        asia.append(_bar(prev, max(prev, c) + 0.5,
                         min(prev, c) - 0.5, c))
        prev = c
    return _frame([_bar(2000, 2004, 1996, 2000)] + asia + [
        _bar(2002.0, 2003.3, 2001.5, 2002.0),
        _bar(2002.0, 2003.25, 2001.8, 2003.2),
    ] + [_bar(2001.2, 2001.8, 2000.2, 2000.8)] * 14)


def _sub1r_drive_frames():
    """Pre-fix drive shape: TP1 (the IB mid) pays 0.20R."""
    prior, prev = [], 1990.0
    for c in [1990, 1991, 1989.5, 1990.5, 1989, 1991.5, 1990,
              1989.8, 1990.8, 1991.2, 1989.6, 1990.4, 1990,
              1991, 1989.4, 1990.6, 1990.2, 1989.7, 1991.1,
              1990.3, 1989.9, 1990.7, 1990.1, 1990.0]:
        prior.append(_bar(prev, max(prev, c) + 0.4,
                          min(prev, c) - 0.4, c))
        prev = c
    f_prior = _frame(prior, start="2026-01-02 23:00")
    asia, prev = [], 2000.0
    for c in [2000.4, 2000.8, 2000.2, 2000.6, 2000.1, 2000.5,
              2000.3]:
        asia.append(_bar(prev, max(prev, c) + 0.2,
                         min(prev, c) - 0.2, c))
        prev = c
    day = _frame([_bar(2000, 2001, 1998.5, 2000)] + asia + [
        _bar(2000.3, 2002.5, 2000.0, 2000.4),
        _bar(2000.4, 2000.9, 1999.6, 1999.9),
    ] + [_bar(1999.9, 2000.5, 1999.2, 1999.7)] * 14)
    return pd.concat([f_prior, day]), pd.concat(
        [_interp(f_prior), _interp(day)])


def _pass_drive_frames():
    """Re-based drive: a wide IB [1995, 2001] and a tight
    overnight sweep (extreme 2001.3, just beyond the Asia
    high 2001.0) — TP1 pays 2.62R, TP2 (the prior value
    edge) sits 9.72R out."""
    prior, prev = [], 1990.0
    for c in [1990, 1991, 1989.5, 1990.5, 1989, 1991.5, 1990,
              1989.8, 1990.8, 1991.2, 1989.6, 1990.4, 1990,
              1991, 1989.4, 1990.6, 1990.2, 1989.7, 1991.1,
              1990.3, 1989.9, 1990.7, 1990.1, 1990.0]:
        prior.append(_bar(prev, max(prev, c) + 0.4,
                          min(prev, c) - 0.4, c))
        prev = c
    f_prior = _frame(prior, start="2026-01-02 23:00")
    asia, prev = [], 2000.0
    for c in [2000.4, 2000.8, 2000.2, 2000.6, 2000.1, 2000.5,
              2000.3]:
        asia.append(_bar(prev, max(prev, c) + 0.2,
                         min(prev, c) - 0.2, c))
        prev = c
    day = _frame([_bar(2000, 2001, 1995, 2000)] + asia + [
        _bar(2000.3, 2001.3, 2000.0, 2000.7),
        _bar(2000.7, 2001.0, 1999.8, 2000.6),
    ] + [_bar(1999.9, 2000.5, 1999.2, 1999.7)] * 14)
    return pd.concat([f_prior, day]), pd.concat(
        [_interp(f_prior), _interp(day)])


def _pb(cls, h1):
    pb = cls()
    pb.set_formation(h1, "H1")
    pb.set_formation_tf("M15")
    return pb


def _ctx(df):
    years = (df.index[-1] - df.index[0]).total_seconds() \
        / 86400 / 365.25
    return EngineContext(df=df, states=[], years=years,
                         instrument="XAUUSD")


def _sigs(cls, h1):
    m15 = _interp(h1)
    return _pb(cls, h1).live_signal([], len(m15) - 1, m15)


# ============================================ 1. the 1.0R TP1 gate

def test_breakout_sub1r_refused():
    """Audit §1(a): the measured extension pays 0.99R from the
    entry — the breakout abstains instead of trading a
    sub-1R first target."""
    assert _sigs(SessionOpeningBreakoutPlaybook,
                 _sub1r_breakout_h1()) == []


def test_failure_sub1r_refused():
    """Audit §2(a) — the gate this playbook needs most
    urgently: the IB mid pays 0.27R on a narrow IB."""
    assert _sigs(SessionOpeningFailurePlaybook,
                 _sub1r_failure_h1()) == []


def test_drive_sub1r_refused():
    """Audit §3(a): the IB mid pays 0.20R from the entry."""
    h1, m15 = _sub1r_drive_frames()
    assert _pb(SessionDriveReversalPlaybook, h1).live_signal(
        [], len(m15) - 1, m15) == []


def test_asia_sweep_sub1r_refused():
    """Audit §4(a): the Asia mid pays 0.44R on a quiet night."""
    assert _sigs(SessionAsiaSweepPlaybook,
                 _sub1r_sweep_h1()) == []


def test_gate_floor_is_qm_m5_borrow_not_paul_nina():
    """The 1.0R gate is the conservative fallback borrowed
    from qm_m5's floor — explicitly NOT Paul's/Nina's
    number, said so in code."""
    assert SESSION_MIN_TARGET_R == 1.0


def test_breakout_pass_fires_and_gate_assessment_rides():
    sigs = _sigs(SessionOpeningBreakoutPlaybook,
                 _pass_breakout_h1())
    assert len(sigs) == 1
    sig = sigs[0]
    assert sig.index == 40
    assert sig.targets == [pytest.approx(2006.0)]
    rf = sig.live_context["r_floor"]
    assert rf["decision"] == "trade"
    assert rf["first_net_r"] == pytest.approx(1.131, abs=0.01)
    assert rf["floor"] == pytest.approx(SESSION_MIN_TARGET_R)
    assert "qm_m5" in rf["note"]
    assert "NOT Paul" in rf["note"]


def test_failure_pass_fires_staged_rotation():
    sigs = _sigs(SessionOpeningFailurePlaybook,
                 _pass_failure_h1())
    assert len(sigs) == 1
    sig = sigs[0]
    assert sig.index == 40
    assert sig.targets == [pytest.approx(2000.0),
                           pytest.approx(1996.0)]
    rf = sig.live_context["r_floor"]
    assert rf["decision"] == "trade"
    assert rf["first_net_r"] == pytest.approx(1.175, abs=0.01)


def test_drive_pass_fires_fade_to_mid_then_value_edge():
    h1, m15 = _pass_drive_frames()
    sigs = _pb(SessionDriveReversalPlaybook, h1).live_signal(
        [], len(m15) - 1, m15)
    assert len(sigs) == 1
    sig = sigs[0]
    assert sig.direction == -1
    assert sig.targets[0] == pytest.approx(1998.0)
    rf = sig.live_context["r_floor"]
    assert rf["decision"] == "trade"
    assert rf["first_net_r"] == pytest.approx(2.615, abs=0.01)


# ============================================ 2. the ladder, named

def _ladder_of(cls, h1):
    sigs = _sigs(cls, h1)
    assert len(sigs) == 1
    return sigs[0], sigs[0].live_context["ladder"]


def test_breakout_ladder_is_measured_then_r_rung():
    """Battery33 floor verdict: the measured extension pays
    1.13R — it clears the family's 1.0R gate (the signal
    fires, r_floor "trade" at the family floor) but not the
    ladder's 1.50R floor, and it is the only target, so the
    declared ladder is empty.  Same split the ladder-arm
    test below pins (test_ladder_arm_refuses_sub_150r_breakout):
    control keeps it, the ladder refuses it."""
    sig, ladder = _ladder_of(SessionOpeningBreakoutPlaybook,
                             _pass_breakout_h1())
    assert sig.targets == [pytest.approx(2006.0)]
    assert sig.live_context["r_floor"]["decision"] == "trade"
    assert sig.live_context["r_floor"]["first_net_r"] == \
        pytest.approx(1.131, abs=0.01)
    assert ladder["tp1"] is None
    assert ladder["tp2"] is None
    assert ladder["runner"] is None
    assert ladder["legs"] == []
    assert ladder["fractions"] == [0.5, 0.25, 0.25]


def test_failure_ladder_is_mid_then_opposite_edge():
    # Battery33: the IB mid pays 1.18R (family 1.0R gate
    # passes) but not the ladder's 1.50R floor; the opposite
    # edge pays 2.82R, so TP1 plans further to the edge and
    # TP2/runner are the +1.0R R rungs beyond it.
    sig, ladder = _ladder_of(SessionOpeningFailurePlaybook,
                             _pass_failure_h1())
    assert sig.targets == [pytest.approx(2000.0),
                           pytest.approx(1996.0)]
    assert ladder["tp1"] == pytest.approx(1996.0)
    assert ladder["tp2"] == pytest.approx(1993.575)
    assert ladder["runner"] == pytest.approx(1991.15)
    assert ladder["legs"][0]["source"] == "structural_target"
    assert ladder["legs"][0]["r_multiple"] >= 1.50
    assert ladder["legs"][1]["source"] == "r_rung"
    assert ladder["legs"][2]["source"] == "r_rung"
    assert ladder["fractions"] == [0.5, 0.25, 0.25]


def test_drive_ladder_keeps_prior_value_edge_as_tp2():
    """Audit §3(d), measured KEEP: the tick-volume prior-value
    edge pays on the fresh export (EV 1.137 vs the 2R rung's
    0.333), so TP2 stays the value edge — labelled tick-volume,
    never dressed as traded volume."""
    h1, m15 = _pass_drive_frames()
    sigs = _pb(SessionDriveReversalPlaybook, h1).live_signal(
        [], len(m15) - 1, m15)
    assert len(sigs) == 1
    sig = sigs[0]
    ladder = sig.live_context["ladder"]
    assert ladder["tp1"] == pytest.approx(1998.0)
    assert ladder["tp2"] == pytest.approx(
        sig.live_context["day"]["prior_value"]["vah"])
    assert ladder["legs"][1]["source"] == "structural_target"
    assert sig.live_context["day"]["prior_value"][
        "volume_basis"] == "tick_volume"


def test_asia_ladder_is_mid_then_opposite_edge():
    # Battery33: the Asia mid pays 1.26R (family gate passes,
    # ladder floor does not); the opposite edge pays 2.90R
    # and is TP1, TP2/runner the +1.0R R rungs beyond it.
    sig, ladder = _ladder_of(SessionAsiaSweepPlaybook,
                             _pass_sweep_h1())
    assert sig.targets == [pytest.approx(2000.25),
                           pytest.approx(1997.5)]
    assert ladder["tp1"] == pytest.approx(1997.5)
    assert ladder["tp2"] == pytest.approx(1995.8167, abs=1e-3)
    assert ladder["runner"] == pytest.approx(1994.1333, abs=1e-3)
    assert ladder["legs"][0]["source"] == "structural_target"
    assert ladder["legs"][0]["r_multiple"] >= 1.50
    assert ladder["legs"][1]["source"] == "r_rung"
    assert ladder["fractions"] == [0.5, 0.25, 0.25]


# ============================================ 3. re-entry anchor

def test_session_signal_stamps_reentry_anchor():
    """Audit shared gap 2: the IB high/low is the re-entry
    zone the playbook offers — stamped explicitly on the
    signal (the VOL pattern), so the offer is visible."""
    for cls, h1 in (
            (SessionOpeningBreakoutPlaybook, _pass_breakout_h1()),
            (SessionOpeningFailurePlaybook, _pass_failure_h1())):
        sigs = _sigs(cls, h1)
        assert len(sigs) == 1
        anchor = sigs[0].live_context["reentry_anchor"]
        assert anchor["kind"] == "session_range"
        assert anchor["tf"] == "H1"
        day_range = sigs[0].live_context["day"]["range"]
        assert anchor["top"] == pytest.approx(day_range["high"])
        assert anchor["bottom"] == pytest.approx(
            day_range["low"])


def test_session_range_anchor_resolves_on_a_real_signal():
    """The S1 shared anchor resolves the session range off a
    REAL session signal (not a synthetic namespace): the IB
    the signal already carries."""
    sigs = _sigs(SessionOpeningBreakoutPlaybook,
                 _pass_breakout_h1())
    assert len(sigs) == 1
    anchor = resolve_reentry_anchor(
        playbook="session_opening_breakout", signal=sigs[0],
        ctx={})
    assert anchor is not None
    assert anchor["kind"] == "session_range"
    assert anchor["top"] == pytest.approx(2002.0)
    assert anchor["bottom"] == pytest.approx(1998.0)
    assert anchor["tf"] == "H1"


def test_hookup_resolves_session_range_from_live_context(tmp_path):
    """Shared-path change: a position context that carries the
    signal's live_context — but NO parked anchor — still
    resolves the session-range reference at the hookup, so
    re-entry unlocks for the slice instead of falling back
    to the invalidation zone (a band the hunt wick has by
    definition already left)."""
    from test_paul_reader import (
        _stack_all_frames,
        _test_runner,
        zigzag_frame,
    )

    from goldenswing.execution.executor import OrderRequest
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = zigzag_frame()
    h1.iloc[-1, h1.columns.get_loc("low")] = 4235.0
    h1.iloc[-1, h1.columns.get_loc("close")] = 4258.0
    h1.iloc[-2, h1.columns.get_loc("low")] = 4240.0
    h1.iloc[-2, h1.columns.get_loc("close")] = 4262.0
    runner._stack.frames["H1"] = h1
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-session_opening_breakout-1",
                       bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    runner._position_ctx[101] = {
        "playbook": "session_opening_breakout", "zone_d": None,
        "invalidation": 4245.0, "clock_tf": "H1",
        "entry_total": 70.0,
        # The signal's live_context, carried onto the position
        # context at fill — no parked reentry_anchor.
        "live_context": {
            "family": "session_range",
            "formation_tf": "H1",
            "day": {"range": {"high": 4270.0, "low": 4250.0,
                              "mid": 4260.0}}},
    }
    stats: dict = {"reconciled_closed": 0}
    runner._record_close(101, 4246.0, "stop", stats)
    book = runner._reentry_book
    assert book is not None and len(book.slots) == 1
    slot = book.slots[0]
    assert slot.anchor_kind == "session_range"
    assert slot.zone_top == pytest.approx(4270.0)
    assert slot.zone_bottom == pytest.approx(4250.0)


# ============================================ 4. asia second close

def test_asia_sweep_second_close_moves_entry():
    """Audit §4(b): the raid needs a second formation close
    inside the Asia range — the entry moves from the first
    trigger after the sweep bar (36) to the first trigger
    after the confirming close (40)."""
    sigs = _sigs(SessionAsiaSweepPlaybook, _pass_sweep_h1())
    assert len(sigs) == 1
    assert sigs[0].index == 40
    assert sigs[0].direction == -1
    assert sigs[0].targets == [pytest.approx(2000.25),
                               pytest.approx(1997.5)]


def test_asia_sweep_second_close_beyond_edge_dies():
    """The confirming close lands beyond the swept Asia edge
    (2003.2 > 2003.0) but inside the raid extreme (2003.3):
    the day machine leaves the sweep SWEPT — only the
    second-close rule kills the read, at every bar."""
    assert _sigs(SessionAsiaSweepPlaybook,
                 _dies_sweep_h1()) == []


# ============================================ 5. drift alignment

def test_candidates_use_aligned_exits(monkeypatch):
    """Audit shared gap 5: the research path simulates on the
    playbook's own stop (no second 0.25 ATR buffer) over 64
    M15 bars — the live validity window (16 H1 bars) in
    trigger bars.  The wiring is pinned, not just the
    numbers."""
    import goldenswing.playbooks.session_range as mod
    seen = {}
    real = mod.simulate_signal_v2

    def _spy(df, sig, exits=None):
        seen["exits"] = exits
        return real(df, sig, exits=exits)

    monkeypatch.setattr(mod, "simulate_signal_v2", _spy)
    h1 = _pass_breakout_h1()
    pb = _pb(SessionOpeningBreakoutPlaybook, h1)
    cands = pb.candidates(_ctx(extend_flat(_interp(h1))))
    assert len(cands) == 1
    assert seen["exits"] is not None
    assert seen["exits"].horizon == 64
    assert seen["exits"].horizon == SESSION_HORIZON_M15_BARS
    assert seen["exits"].stop_buffer_atr == 0.0


def test_aligned_horizon_times_out_at_64_not_72():
    """Behavioural pin for the same alignment: on a flat
    extension that touches neither the target nor the stop,
    the position times out at 64 M15 bars — the live validity
    — not the harness's 72."""
    h1 = _pass_breakout_h1()
    m15 = _interp(h1)
    flat = pd.DataFrame(
        [(2004.8, 2005.1, 2004.5, 2004.8, 25.0)] * 80,
        columns=["open", "high", "low", "close", "volume"],
        index=pd.date_range(m15.index[-1] + pd.Timedelta(
            minutes=15), periods=80, freq="15min"))
    ext = pd.concat([m15, flat])
    pb = _pb(SessionOpeningBreakoutPlaybook, h1)
    cands = pb.candidates(_ctx(ext), exit_mode="control")
    assert len(cands) == 1
    oc = cands[0].outcome
    assert oc.exit_reason == "timeout"
    assert oc.hold_bars == 64


def test_ladder_arm_refuses_sub_150r_breakout():
    """The S1 order-path floor's research twin: the breakout's
    TP1 pays 1.13R — it clears the family's 1.0R gate but not
    the ladder's 1.50R floor, so the ladder arm refuses it
    (no candidate) while control keeps it."""
    h1 = _pass_breakout_h1()
    m15 = extend_flat(_interp(h1))
    pb = _pb(SessionOpeningBreakoutPlaybook, h1)
    control = pb.candidates(_ctx(m15), exit_mode="control")
    ladder = pb.candidates(_ctx(m15), exit_mode="ladder")
    assert len(control) == 1
    assert control[0].outcome.ladder is False
    assert ladder == []


def test_ladder_arm_runs_on_drive():
    """The drive's TP1 pays 2.62R — it clears the ladder's
    1.50R floor, so the ladder arm resolves it."""
    h1, m15 = _pass_drive_frames()
    m15 = extend_flat(m15)
    pb = _pb(SessionDriveReversalPlaybook, h1)
    control = pb.candidates(_ctx(m15), exit_mode="control")
    ladder = pb.candidates(_ctx(m15), exit_mode="ladder")
    assert len(control) == 1
    assert len(ladder) == 1
    assert ladder[0].outcome.ladder is True
    assert ladder[0].outcome.tp1_price == pytest.approx(
        1998.0, abs=1e-9)


def test_ladder_arm_entry_set_is_subset_of_control():
    """The ladder can only refuse/drop trades the control
    resolves — it never invents a trade."""
    h1, m15 = _pass_drive_frames()
    pb = _pb(SessionDriveReversalPlaybook, h1)
    control = pb.candidates(_ctx(m15), exit_mode="control")
    ladder = pb.candidates(_ctx(m15), exit_mode="ladder")
    assert {c.signal_index for c in ladder} <= {
        c.signal_index for c in control}


# ============================================ 6. A/B on the fresh export

def _load_export(name):
    df = pd.read_csv(EXPORT + name, parse_dates=["time"],
                     index_col="time")
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[["open", "high", "low", "close", "volume"]]


def _arm(cands, mid):
    rs = [c.outcome.r_net for c in cands]
    first = [c.outcome.r_net for c in cands if c.signal_index < mid]
    second = [c.outcome.r_net for c in cands
              if c.signal_index >= mid]
    return {"full": summarize(rs), "h1": summarize(first),
            "h2": summarize(second),
            "indices": [c.signal_index for c in cands]}


def _adopt(control: dict, treatment: dict) -> bool:
    """Pre-registered adoption rule: OOS (H2) improves on
    total R AND PF, and the full window does not regress on
    total R."""
    return (treatment["h2"]["total_r"] > control["h2"]["total_r"]
            and treatment["h2"]["pf"] > control["h2"]["pf"]
            and treatment["full"]["total_r"]
            >= control["full"]["total_r"])


def _ab(playbook_cls, name, m15, h1):
    mid = len(m15) // 2
    ctx = _ctx(m15)
    pb = playbook_cls()
    pb.set_formation(h1, "H1")
    pb.set_formation_tf("M15")
    control_cands = pb.candidates(ctx, exit_mode="control",
                                  cost=COST)
    ladder_cands = pb.candidates(ctx, exit_mode="ladder",
                                 cost=COST)
    control = _arm(control_cands, mid)
    treatment = _arm(ladder_cands, mid)
    adopted = _adopt(control, treatment)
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
    assert set(treatment["indices"]) <= set(control["indices"])
    default_cands = pb.candidates(ctx, cost=COST)
    default = _arm(default_cands, mid)
    expected = treatment if adopted else control
    assert default["full"]["total_r"] == pytest.approx(
        expected["full"]["total_r"], abs=1e-9)
    return adopted


def _export_frames():
    import os
    m15_path = EXPORT + "mt5-M15-20251201-20261211.csv"
    h1_path = EXPORT + "mt5-H1-20251201-20261211.csv"
    if not (os.path.exists(m15_path) and os.path.exists(h1_path)):
        pytest.skip("fresh MT5 export not present")
    return _load_export("mt5-M15-20251201-20261211.csv"), \
        _load_export("mt5-H1-20251201-20261211.csv")


def test_ab_breakout_export():
    m15, h1 = _export_frames()
    assert isinstance(
        _ab(SessionOpeningBreakoutPlaybook,
            "session_opening_breakout", m15, h1), bool)


def test_ab_failure_export():
    m15, h1 = _export_frames()
    assert isinstance(
        _ab(SessionOpeningFailurePlaybook,
            "session_opening_failure", m15, h1), bool)


def test_ab_drive_export():
    m15, h1 = _export_frames()
    assert isinstance(
        _ab(SessionDriveReversalPlaybook,
            "session_drive_reversal", m15, h1), bool)


def test_ab_asia_export():
    m15, h1 = _export_frames()
    assert isinstance(
        _ab(SessionAsiaSweepPlaybook,
            "session_asia_sweep", m15, h1), bool)
