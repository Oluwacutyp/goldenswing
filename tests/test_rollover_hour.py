"""Survey finding 4.1: the rollover hour is a tradeable hour, not a
hidden no-trade window.

Lane 1.7 already removed the mechanism the survey describes: the
rollover session posture's size_scalar 0.0, which zeroed risk_money
and declined every order in the hour through size_for_risk's
decline_nonpositive (see test_sizing_doctrine.py, which pins the
removal).  What survived is the NOTE.  At 17:00-18:00 ET with no
spread measurement taken (spread_ratio is None — the runner's
_spread_ratio starts None and is only set once a live tick spread
exists), session_posture still claims "spread normal, tradeable":
words asserting a measurement the code never made.  The clock alone
is never the proof of dead (the module docstring: only a spread
>= 2x the session norm is the proof); an unmeasured spread is not
a normal spread.

These tests pin the hour's live behavior end to end: normal spread
trades at the doctrine size (times the owner's session multiplier),
blown spread is the honest dead_window, and no note claims a spread
measurement that was never taken.
"""
from __future__ import annotations

import pandas as pd
import pytest
from test_sizing_doctrine import _GREEN_ZONE, _order_runner, _place

from goldenswing.live.posture import compose_posture, loss_ladder, session_posture


def _rollover_ts():
    # Wednesday 2026-10-14, 17:30 ET (EDT, UTC-4) = 21:30 UTC.
    return pd.Timestamp("2026-10-14 21:30:00", tz="UTC")


def test_rollover_note_does_not_claim_spread_normal_when_unmeasured():
    """The 4.1 fix: with spread_ratio None no spread was measured,
    so the note must not claim 'spread normal'.  The hour is still
    tradeable — the clock alone is never the proof of dead — only
    the unproven claim goes."""
    sess = session_posture(_rollover_ts(), spread_ratio=None)
    assert sess.name == "rollover"
    assert sess.dead is False
    assert "spread normal" not in sess.note
    assert "tradeable" in sess.note


def test_rollover_note_measured_normal_is_unchanged():
    """Control: with a real normal-spread measurement the note is
    exactly as before — measured, tradeable, not dead."""
    sess = session_posture(_rollover_ts(), spread_ratio=1.0)
    assert sess.name == "rollover"
    assert sess.dead is False
    assert sess.note == ("rollover 17:00-18:00 ET"
                         " — spread normal, tradeable")


def test_rollover_blown_spread_is_dead_window():
    """Control: a measured blown spread (>= 2x) is the honest
    dead_window — named, entries blocked, resting interest live.
    (Composition itself is also pinned in test_p3_trader.)"""
    from types import SimpleNamespace

    sess = session_posture(_rollover_ts(), spread_ratio=2.5)
    assert sess.name == "rollover"
    assert sess.dead is True
    assert "spread blown (dead)" in sess.note
    post = compose_posture(
        bedrock=SimpleNamespace(structure="", volatility="",
                                direction=0),
        day=None, session=sess, ladder=loss_ladder(0))
    assert post.name == "dead_window"
    assert post.block_entries is True
    assert post.resting_interest_live is True


def test_rollover_hour_places_at_doctrine_size(tmp_path):
    """Control (the survey's core claim, now false): a candidate in
    the rollover hour with a normal spread PLACES at the doctrine
    size — the hour trades.  The only scalar on the risk is the
    owner's session multiplier: 17:30 ET reads session 'off'
    (NY_CLOSE), 0.7x, so $100 of risk becomes $70 and 0.22 lots
    become 0.15."""
    runner = _order_runner(tmp_path, tick_time="2026-10-14 21:30:00")
    _place(runner, zone_d=dict(_GREEN_ZONE))
    assert len(runner.executor.orders) == 1
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.15)
    detail = next(iter(runner._sizing_detail.values()))
    assert detail["authorized_risk"] == pytest.approx(70.0)
    assert detail["scalars"]["session_mult"] == pytest.approx(0.7)
    assert detail["scalars"]["posture_mult"] == pytest.approx(1.0)


def test_no_session_note_claims_spread_when_unmeasured():
    """Shape sweep: no session branch may claim a spread reading
    when spread_ratio is None — the rollover note was the only one
    that did."""
    times = ["2026-10-14 03:00:00",   # asia
             "2026-10-14 09:00:00",   # london
             "2026-10-14 13:00:00",   # overlap / NY open
             "2026-10-14 15:00:00",   # newyork
             "2026-10-14 16:30:00",   # NY lunch
             "2026-10-14 21:30:00",   # rollover
             "2026-10-14 23:30:00"]   # off hours
    for tick_time in times:
        sess = session_posture(pd.Timestamp(tick_time, tz="UTC"),
                               spread_ratio=None)
        assert "spread normal" not in sess.note, sess
