"""Survey finding 1.7: size by risk — the owner's doctrine only.

Five invented multipliers were stacked on the risk rule at order
placement (mt5_runner._place_live_order): traffic tier, verdict
size_mult (range 0.5x / opposing-tier min), news (0.5x / 0.4x),
posture (session scalars 0.85 / 0.6 / 0.7, rollover 0.0x), and
alignment (Golden Swing 1.5x / D1-W1 conflict 0.5x).  Compounded,
a range-regime trade in Asia during high-vol news with a D1/W1
conflict sized at 0.5 x 0.85 x 0.5 x 0.5 = ~0.11x — one-tenth the
risk — before the trade was even placed.

The owner's sizing doctrine is: size = risk rule x equity x stop
distance x contract specs x costs, with the confidence multiplier
held at x1.0 until a defensible confidence measure exists.  The
owner's session multipliers (entry_gates) stay — they are his.
Session, regime and news are reasons to take or skip a trade,
never silent deratings on a trade already judged worth taking.

Math pinned here (fake feed equity 10000, k = 0.01, C = 1.0):
risk $100 over the buffered stop (entry 96, invalidation 100,
ATR 2.0, buffer 0.25x ATR -> stop 100.5, distance 4.5) sizes
0.22 lots at the doctrine size.  On unfixed code the survey case
sizes 0.02 lots (0.10625x), a RED traffic tier 0.11, a Golden
Swing 0.33, and a rollover posture sizes nothing at all (risk $0
-> sizing decline -> no order).
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest
from test_funnel_m5 import _qm_runner
from test_macrotrend import _falling, _rising
from test_news_calendar import _cal, _ff_event, _utc
from test_p3_trader import _flat_h1
from test_range_regime import _stack as _range_stack

from goldenswing.live.hierarchy import live_setup
from goldenswing.live.macrotrend import MacroTrendResult, compute_macrotrend
from goldenswing.live.news import NewsExecution
from goldenswing.live.posture import Posture, SessionPosture, session_posture
from goldenswing.live.range import BoundaryTracker, RangeDef

# ------------------------------------------------------------ harness

def _order_runner(tmp_path, *, news=None, posture=None, alignment=None,
                  tick_time="2026-10-14 09:00:00", **cfg_kw):
    """Direct _place_live_order harness (test_phase2_fixes shape).

    Wednesday 09:00 UTC is a London session (owner session mult
    1.0x), so the session leg is neutral and the invented stack
    is isolated.  The thesis keeper is off: it is not sizing.
    """
    kw = {"news_pause_enabled": False,
          "judgment_thesis_active_enabled": False}
    if news is not None:
        kw["news_calendar"] = news
        kw["news_pause_enabled"] = True
    kw.update(cfg_kw)
    runner = _qm_runner(tmp_path, **kw)
    runner._stack = SimpleNamespace(frames={"H1": _flat_h1(30, 95.0)})
    runner._last_tick = {"mid": 95.0, "bid": 94.9, "ask": 95.1,
                         "spread": 0.2,
                         "time": pd.Timestamp(tick_time, tz="UTC")}
    if posture is not None:
        runner._posture = posture
    if alignment is not None:
        runner._alignment = alignment
    return runner


def _sig():
    # Target 88.0, not 90.0: the S1 shared R floor (b90a23e,
    # owner order 2026-12-07) refuses a first target paying
    # < 1.50R NET on the fill — 90.0 paid exactly 1.50R gross
    # (1.41R net of the 0.2 spread) and every order here was
    # refused at gate_r_floor before sizing could be read.
    # 88.0 pays 2.0R gross; the sizing math (stop distance
    # 4.5, doctrine 0.22 lots) is unchanged.
    return SimpleNamespace(
        direction=-1, index=0, score=60.0, entry_ref=96.0,
        invalidation=100.0, targets=[88.0], atr=2.0, factors=[],
        kind="qm")


def _place(runner, verdict=None, zone_d=None):
    stats: dict = {}
    runner._place_live_order(SimpleNamespace(name="qm_m5"), _sig(),
                             stats, verdict=verdict, zone_d=zone_d)
    return stats


def _high_vol_news():
    """A calendar stuck in HIGH_VOL_NEWS, never paused, no
    post-print reaction state — the news leg at 0.5x."""
    return SimpleNamespace(
        execution_state=lambda now=None: SimpleNamespace(
            paused=False, size_mult=0.5, regime="HIGH_VOL_NEWS"),
        reaction_state=lambda now=None: None)


_GREEN_ZONE = {"score": 90.0, "displacement_atr": 2.5, "tf": "W1"}
_RED_ZONE = {"score": 0.0}


def _conflict_alignment():
    return SimpleNamespace(size_multiplier=0.5, golden_swing=False,
                           conflict=True, alignment_label="conflict")


def _golden_alignment():
    return SimpleNamespace(size_multiplier=1.5, golden_swing=True,
                           conflict=False, alignment_label="Golden_Swing")


# ------------------------------------------------------- the order path

def test_survey_case_sizes_at_doctrine_not_one_tenth(tmp_path):
    """The survey's exact case: range verdict 0.5x, Asia posture
    0.85x, high-vol news 0.5x, D1/W1 conflict 0.5x, GREEN traffic
    tier, London session.  Unfixed: 0.25 x 0.10625 -> 0.02 lots.
    Fixed: the doctrine size, 0.22 lots."""
    runner = _order_runner(
        tmp_path, news=_high_vol_news(),
        posture=SimpleNamespace(size_scalar=0.85, ladder=None),
        alignment=_conflict_alignment())
    _place(runner, verdict={"size_mult": 0.5, "regime": "range"},
           zone_d=dict(_GREEN_ZONE))
    assert len(runner.executor.orders) == 1
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.22)
    detail = next(iter(runner._sizing_detail.values()))
    assert detail["stop_distance"] == pytest.approx(4.5)
    assert detail["scalars"]["session_mult"] == pytest.approx(1.0)
    assert detail["scalars"]["traffic_mult"] == pytest.approx(1.0)
    assert detail["scalars"]["size_mult"] == pytest.approx(1.0)
    assert detail["scalars"]["news_mult"] == pytest.approx(1.0)
    assert detail["scalars"]["posture_mult"] == pytest.approx(1.0)
    assert detail["scalars"]["alignment_mult"] == pytest.approx(1.0)


def test_traffic_red_tier_no_longer_halves_size(tmp_path):
    """A RED zone grade halved the risk on unfixed code (0.11
    lots).  The grade still caps layers — it never touches size."""
    runner = _order_runner(tmp_path)
    _place(runner, zone_d=dict(_RED_ZONE))
    assert len(runner.executor.orders) == 1
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.22)


def test_golden_swing_bonus_no_longer_inflates_size(tmp_path):
    """The alignment leg was an invented INCREASE too: a Golden
    Swing sized 1.5x on unfixed code (0.33 lots).  Alignment is a
    read, never a size lever."""
    runner = _order_runner(tmp_path, alignment=_golden_alignment())
    _place(runner, zone_d=dict(_GREEN_ZONE))
    assert len(runner.executor.orders) == 1
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.22)


def test_rollover_posture_zero_no_longer_kills_the_order(tmp_path):
    """The rollover posture read size_scalar 0.0 with a note
    saying 'tradeable' — on unfixed code risk_money came out $0
    and the sizing decline killed every order in the hour.  The
    posture scalar no longer reaches sizing at all, so the order
    places at the doctrine size.  (The posture.py rollover note
    itself is finding 4.1's lane.)"""
    runner = _order_runner(tmp_path,
                           posture=SimpleNamespace(size_scalar=0.0,
                                                   ladder=None))
    _place(runner, zone_d=dict(_GREEN_ZONE))
    assert len(runner.executor.orders) == 1
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.22)


def test_owner_session_multiplier_still_applies(tmp_path):
    """Guard: the owner's session leg survives the removal.  An
    overlap-session tick (11:00 UTC, owner mult 1.2x) with every
    invented leg neutral sizes 0.22 x 1.2 = 0.26 lots on BOTH
    versions — this test pins what must NOT change."""
    runner = _order_runner(tmp_path, tick_time="2026-10-14 11:00:00")
    _place(runner, zone_d=dict(_GREEN_ZONE))
    assert len(runner.executor.orders) == 1
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.26)
    detail = next(iter(runner._sizing_detail.values()))
    assert detail["scalars"]["session_mult"] == pytest.approx(1.2)


# ------------------------------------------------------- the sources

def test_traffic_returns_tier_and_ceiling_only(tmp_path):
    """_traffic is a tier + layer-ceiling read now: the size mult
    is gone from its return, so no sizing site can apply it."""
    runner = _order_runner(tmp_path)
    tier, ceiling = runner._traffic(dict(_RED_ZONE))
    assert (tier, ceiling) == ("RED", 1)
    tier, ceiling = runner._traffic(None)
    assert (tier, ceiling) == ("YELLOW", 99)


def test_news_execution_state_carries_no_size_mult():
    """The news pause gate stays (in-window orders still refuse);
    the size derating is gone with the cooldown blend that fed
    it — execution_state returns pause + regime only."""
    assert "size_mult" not in NewsExecution.__dataclass_fields__
    now = _utc(2026, 10, 15, 13, 30)
    cal = _cal([_ff_event("CPI", _utc(2026, 10, 15, 13, 30))], now)
    st = cal.execution_state(_utc(2026, 10, 15, 13, 15))
    assert st.paused is True and st.regime == "EXTREME_NEWS"
    st = cal.execution_state(_utc(2026, 10, 15, 15, 0))
    assert st.paused is False and st.regime == "NORMAL"


def test_macrotrend_carries_no_size_multiplier():
    """Alignment is a read (ladder, flag, conflict), never a size
    lever: the field is gone, but a Golden Swing still flags and
    still reads 1.5x on the ladder, and a conflict still flags."""
    assert "size_multiplier" not in MacroTrendResult.__dataclass_fields__
    r = compute_macrotrend({"D1": _rising(), "W1": _rising(),
                            "MN1": _rising()})
    assert r.golden_swing is True
    assert r.alignment_level == 1.5
    assert r.alignment_label == "Golden_Swing"
    r = compute_macrotrend({"D1": _rising(), "W1": _falling(),
                            "MN1": _rising()})
    assert r.conflict is True
    assert r.golden_swing is False


def test_posture_carries_no_size_scalar():
    """Posture is a read (name, shelving, caps), never a size
    lever: the scalar is gone from both posture shapes, but the
    session read itself is unchanged — Asia is still Asia."""
    assert "size_scalar" not in SessionPosture.__dataclass_fields__
    assert "size_scalar" not in Posture.__dataclass_fields__
    asia = session_posture(pd.Timestamp("2026-10-14 03:00:00",
                                        tz="UTC"))
    assert asia.name == "asia"


def test_range_setup_carries_no_size_mult():
    """A range setup arms on structure, not at half size: the
    live-setup dict carries no size_mult, and the boundary
    tracker carries no size_mult either (range 0.5x / breakout
    0.5x-until-retest both gone)."""
    setup = live_setup(_range_stack())
    assert setup is not None and setup["regime"] == "range"
    assert "size_mult" not in setup
    tracker = BoundaryTracker(RangeDef(
        high=4200.0, low=4100.0, mid=4150.0, width=100.0, atr=10.0,
        touches_high=2, touches_low=2, compressed=False,
        high_index=0, low_index=0))
    assert not hasattr(tracker, "size_mult")
    assert "size_mult" not in tracker.snapshot()
