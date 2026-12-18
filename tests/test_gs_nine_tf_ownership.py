"""Audit P4: independent nine-timeframe state ownership in the LIVE engine.

D1, H4, H2, H1, M30, M15, M5, M3, M1 — each owns its own bars, its own
clock and its own warmup in the live engine's state.  H2 aggregates
from closed H1 and M3 from closed M1 (the slice's exact `_aggregate`
convention, strict alignment, closed bars only, gaps never
forward-filled); M1 is native, promoted from the hot-scalp aux dict
into the stack.  Aggregation runs downward only, never upward: no M1
from H1, no M3 from M5, no M5 from H1.

Reference: audit P4 (harvest audit §4 + §10), the nine-timeframe
slice (`goldenswing/intelligence/data.py: _aggregate` / `load_frames`),
the v0.3 desks lane (which derived H2 at evaluation time because the
live stack had no H2 — P4 promotes that derivation to first-class
stack ownership).
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from goldenswing.live.hierarchy import NINE_TFS, STACK_TFS, TF_MINUTES, TimeframeStack

TREE = Path(__file__).resolve().parents[1]
DATA_DIR = TREE / "data"
M1_DIR = Path("/home/hatch/workspace/gs-vertical-slice-verify/data")
AS_OF = pd.Timestamp("2026-09-09T20:40:00Z")

NINE = ("D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1")


def _frames9():
    from goldenswing.intelligence.data import load_frames

    return load_frames(AS_OF, data_dir=DATA_DIR, m1_dir=M1_DIR)


def _feed_frames():
    """What warm_start_all returns: the six feed TFs + native M1."""
    frames = _frames9()
    return {tf: frames[tf] for tf in
            ("D1", "H4", "H1", "M15", "M30", "M5", "M1")}


def _synth_frame(start, periods, minutes, base=4000.0):
    idx = pd.date_range(start, periods=periods,
                        freq=f"{minutes}min", tz="UTC")
    close = [base + i * 0.5 for i in range(periods)]
    return pd.DataFrame({
        "open": [c - 0.2 for c in close],
        "high": [c + 0.5 for c in close],
        "low": [c - 0.5 for c in close],
        "close": close,
        "volume": [10.0] * periods}, index=idx)


# ------------------------------------------------------------ rosters
def test_tf_minutes_covers_nine():
    assert TF_MINUTES["M3"] == 3.0
    assert TF_MINUTES["H2"] == 120.0
    assert TF_MINUTES["M1"] == 1.0


def test_nine_tfs_roster():
    assert tuple(NINE_TFS) == NINE
    # Slowest -> fastest, and the six-TF leg roster is UNCHANGED:
    # P4 adds owned state, never a hierarchy leg.
    assert tuple(STACK_TFS) == ("D1", "H4", "H1", "M15", "M30", "M5")


def test_situation_tfs_nine():
    from goldenswing.live.situation import SITUATION_TFS

    assert tuple(SITUATION_TFS) == NINE


def test_reader_tfs_nine():
    from goldenswing.live.chart_read import READER_TFS

    assert tuple(READER_TFS) == NINE


# ------------------------------------------------------------ derivation
def test_derive_h2_matches_slice():
    from goldenswing.live.derived_frames import derive_h2

    frames = _frames9()
    derived = derive_h2(frames["H1"], as_of=AS_OF)
    # The slice keeps a bounded tail (H2: 300); the derivation
    # itself is the full aggregation — same bars, same values.
    pd.testing.assert_frame_equal(derived.tail(300), frames["H2"])


def test_derive_m3_matches_slice():
    from goldenswing.live.derived_frames import derive_m3

    frames = _frames9()
    derived = derive_m3(frames["M1"], as_of=AS_OF)
    # The slice keeps a bounded tail (M3: 1200).
    pd.testing.assert_frame_equal(derived.tail(1200), frames["M3"])


def test_derive_h2_matches_desks_evaluation_time_derivation():
    """The promoted ownership equals the desks lane's derivation."""
    from goldenswing.execution.desks import h2_frame_from_h1
    from goldenswing.live.derived_frames import derive_h2

    frames = _frames9()
    pd.testing.assert_frame_equal(
        derive_h2(frames["H1"], as_of=AS_OF),
        h2_frame_from_h1(frames["H1"], as_of=AS_OF))


def test_gap_never_forward_filled():
    """A gap in the lower series yields NO bar in the derived frame."""
    from goldenswing.live.derived_frames import derive_h2, derive_m3

    h1 = _synth_frame("2026-09-09T00:00:00Z", 24, 60)
    # Drop 02:00–07:00 (six H1 bars): the 02:00 and 04:00 H2
    # windows have no lower bars and must produce no H2 bar.
    h1_gap = h1.drop(h1.index[2:8])
    h2 = derive_h2(h1_gap, as_of=pd.Timestamp("2026-09-10T00:00:00Z"))
    assert pd.Timestamp("2026-09-09T02:00:00Z") not in h2.index
    assert pd.Timestamp("2026-09-09T04:00:00Z") not in h2.index
    assert pd.Timestamp("2026-09-09T00:00:00Z") in h2.index
    assert pd.Timestamp("2026-09-09T08:00:00Z") in h2.index
    m1 = _synth_frame("2026-09-09T20:00:00Z", 30, 1)
    m1_gap = m1.drop(m1.index[3:12])  # 20:03–20:11 gone
    m3 = derive_m3(m1_gap, as_of=pd.Timestamp("2026-09-09T20:30:00Z"))
    assert pd.Timestamp("2026-09-09T20:03:00Z") not in m3.index
    assert pd.Timestamp("2026-09-09T20:06:00Z") not in m3.index
    assert pd.Timestamp("2026-09-09T20:00:00Z") in m3.index


def test_no_upward_derivation():
    """The derivation API only derives downward (H2<-H1, M3<-M1)."""
    from goldenswing.live.derived_frames import (
        DERIVATIONS,
        derive_frame,
        derive_owned_new,
    )

    assert set(DERIVATIONS) == {"H2", "M3"}
    assert DERIVATIONS["H2"][0] == "H1"
    assert DERIVATIONS["M3"][0] == "M1"
    h1 = _synth_frame("2026-09-09T00:00:00Z", 24, 60)
    as_of = pd.Timestamp("2026-09-10T00:00:00Z")
    for upward in ("M1", "M5", "H1", "D1"):
        with pytest.raises(ValueError, match="no upward derivation"):
            derive_frame(upward, h1, as_of=as_of)
    # M1 is never a derived output, even with an H1 frame present:
    # the owned-new set from H1 alone is exactly {"H2"}.
    assert set(derive_owned_new(
        {"H1": h1}, {}, as_of=as_of)) == {"H2"}


def test_derive_owned_new_incremental():
    """One new lower close derives exactly the newly closed bars."""
    from goldenswing.live.derived_frames import derive_owned_new

    frames = _frames9()
    feed = _feed_frames()
    # Cursors over the OWNED nine (warm start already derived them).
    cursors = {tf: frames[tf].index[-1] for tf in NINE}
    # Nothing new closed yet.
    assert derive_owned_new(feed, cursors, as_of=AS_OF) == {}
    # One new H1 bar closing 20:00–21:00 (odd hour: no H2 close),
    # then one closing 21:00–22:00 (even hour: one H2 close at 20:00,
    # which counts as closed once as_of reaches 22:00).  The M3
    # cursor is advanced to 20:39 first — the live engine derives
    # promptly on each lower close, so the M3 20:39 bar (closed at
    # 20:42) is already owned by the time as_of reaches 22:00.
    h1_new = _synth_frame("2026-09-09T20:00:00Z", 1, 60, base=4400.0)
    feed2 = dict(feed)
    feed2["H1"] = pd.concat([feed["H1"], h1_new])
    assert derive_owned_new(feed2, cursors, as_of=AS_OF) == {}
    h1_new2 = _synth_frame("2026-09-09T21:00:00Z", 1, 60, base=4401.0)
    feed3 = dict(feed2)
    feed3["H1"] = pd.concat([feed2["H1"], h1_new2])
    cursors_h2 = dict(cursors)
    cursors_h2["M3"] = pd.Timestamp("2026-09-09T20:39:00Z")
    new = derive_owned_new(
        feed3, cursors_h2, as_of=pd.Timestamp("2026-09-09T22:00:00Z"))
    assert list(new) == ["H2"]
    assert len(new["H2"]) == 1
    assert new["H2"].index[-1] == pd.Timestamp("2026-09-09T20:00:00Z")
    # One new M1 bar closing 20:40–20:41 (no M3 close), then two
    # more closing 20:43 (one M3 close at 20:39, closed once as_of
    # reaches 20:42).
    m1_new = _synth_frame("2026-09-09T20:40:00Z", 1, 1, base=4400.0)
    feed4 = dict(feed)
    feed4["M1"] = pd.concat([feed["M1"], m1_new])
    assert derive_owned_new(feed4, cursors, as_of=AS_OF) == {}
    m1_new2 = _synth_frame("2026-09-09T20:41:00Z", 2, 1, base=4401.0)
    feed5 = dict(feed4)
    feed5["M1"] = pd.concat([feed4["M1"], m1_new2])
    new5 = derive_owned_new(
        feed5, cursors, as_of=pd.Timestamp("2026-09-09T20:42:00Z"))
    assert list(new5) == ["M3"]
    assert len(new5["M3"]) == 1
    assert new5["M3"].index[-1] == pd.Timestamp("2026-09-09T20:39:00Z")


# ------------------------------------------------------------ stack ownership
def test_stack_owns_nine():
    """Warm-start derivation: nine frames, nine cursors, independent bars."""
    from goldenswing.live.derived_frames import derive_owned_new

    feed = _feed_frames()
    stack = TimeframeStack.from_frames(feed)
    assert set(stack.frames) == {
        "D1", "H4", "H1", "M15", "M30", "M5", "M1"}
    new = derive_owned_new(
        stack.frames, stack.cursors, as_of=AS_OF)
    assert set(new) == {"H2", "M3"}
    for tf, frame in new.items():
        accepted, _ = stack.append(tf, frame)
        assert accepted == len(frame)
    assert set(stack.frames) == set(NINE)
    for tf in NINE:
        assert stack.cursors[tf] is not None
        assert stack.cursors[tf] == stack.frames[tf].index[-1]
    # The owned H2/M3 frames equal the slice's frames (the slice
    # keeps a bounded tail: H2 300, M3 1200).
    frames = _frames9()
    pd.testing.assert_frame_equal(
        stack.frames["H2"].tail(300), frames["H2"])
    pd.testing.assert_frame_equal(
        stack.frames["M3"].tail(1200), frames["M3"])
    # Independent bars, never a view onto another TF's bars:
    # mutating the owned H2 frame leaves H1 untouched.
    h2_before = stack.frames["H1"]["close"].iloc[-1]
    stack.frames["H2"].iloc[-1, stack.frames["H2"].columns.get_loc("close")] = -999.0
    assert stack.frames["H1"]["close"].iloc[-1] == h2_before


def test_closed_bar_close_h2_m3():
    from goldenswing.feed.mt5 import MT5Feed

    assert MT5Feed.closed_bar_close(
        "H2", "2026-09-09T20:40:00Z") == pd.Timestamp("2026-09-09T20:00:00Z")
    assert MT5Feed.closed_bar_close(
        "H2", "2026-09-09T21:59:00Z") == pd.Timestamp("2026-09-09T20:00:00Z")
    assert MT5Feed.closed_bar_close(
        "M3", "2026-09-09T20:40:00Z") == pd.Timestamp("2026-09-09T20:39:00Z")
    assert MT5Feed.closed_bar_close(
        "M3", "2026-09-09T20:42:00Z") == pd.Timestamp("2026-09-09T20:42:00Z")


# ------------------------------------------------------------ keeper ownership
def _stack9():
    from goldenswing.live.derived_frames import derive_owned_new

    feed = _feed_frames()
    stack = TimeframeStack.from_frames(feed)
    for tf, frame in derive_owned_new(
            stack.frames, stack.cursors, as_of=AS_OF).items():
        stack.append(tf, frame)
    return stack


def test_keeper_builds_nine_states():
    from goldenswing.live.situation import build_situation

    stack = _stack9()
    situation = build_situation(stack, asof=AS_OF)
    assert set(situation["per_tf"]) == set(NINE)
    for tf in NINE:
        state = situation["per_tf"][tf]
        assert state is not None, tf
        assert state["readiness"] == "ready", (tf, state["readiness"])
        assert state["bars"] > 0, tf
        assert state["last_close"] is not None, tf
    assert set(situation["clocks"]) == set(NINE)
    assert situation["clocks"]["M1"] is not None
    assert situation["clocks"]["H2"] is not None
    assert situation["clocks"]["M3"] is not None


def test_keeper_on_tf_close_h2_m3_m1(tmp_path):
    from goldenswing.live.situation import SituationKeeper, build_situation

    stack = _stack9()
    keeper = SituationKeeper(tmp_path, symbol="XAUUSD")
    build_situation(stack, asof=AS_OF)
    keeper.on_tf_close("H1", stack, asof=AS_OF)
    assert set(keeper._states) == set(NINE)
    # A new H2 bar closes: the keeper's H2 state moves with it.
    h2_new = _synth_frame("2026-09-09T20:00:00Z", 1, 120, base=4400.0)
    stack.append("H2", h2_new)
    keeper.on_tf_close("H2", stack, asof=AS_OF)
    assert keeper._states["H2"]["last_close"] == "2026-09-09 20:00:00+00:00"
    # A new M3 bar closes: the keeper's M3 state moves with it.
    m3_new = _synth_frame("2026-09-09T20:39:00Z", 1, 3, base=4400.0)
    stack.append("M3", m3_new)
    keeper.on_tf_close("M3", stack, asof=AS_OF)
    assert keeper._states["M3"]["last_close"] == "2026-09-09 20:39:00+00:00"
    # A new M1 bar closes: the keeper's M1 state moves with it.
    m1_new = _synth_frame("2026-09-09T20:40:00Z", 1, 1, base=4400.0)
    stack.append("M1", m1_new)
    keeper.on_tf_close("M1", stack, asof=AS_OF)
    assert keeper._states["M1"]["last_close"] == "2026-09-09 20:40:00+00:00"


def test_relationships_cover_new_tfs():
    from goldenswing.live.relationships import PAIRS, compute_relationships
    from goldenswing.live.situation import build_situation

    stack = _stack9()
    situation = build_situation(stack, asof=AS_OF)
    rels = compute_relationships(situation["per_tf"], price=4400.0)
    covered = {r["htf"] for r in rels} | {r["ltf"] for r in rels}
    for tf in ("H2", "M3", "M1"):
        assert tf in covered, tf
    assert ("H4", "H2") in PAIRS
    assert ("H2", "H1") in PAIRS
    assert ("M5", "M3") in PAIRS
    assert ("M3", "M1") in PAIRS


# ------------------------------------------------------------ anchor + desks read owned state
def test_anchor_and_desk_read_owned_state():
    from goldenswing.execution.desks import _h2_state, _tf_state
    from goldenswing.execution.market_context import compute_anchor
    from goldenswing.live.situation import build_situation

    stack = _stack9()
    situation = build_situation(stack, asof=AS_OF)
    anchor = compute_anchor(
        bias_d1=situation["per_tf"]["D1"]["bias"],
        bias_h4=situation["per_tf"]["H4"]["bias"],
        regime_conf_d1=situation["per_tf"]["D1"].get("regime_confidence"),
        regime_conf_h4=situation["per_tf"]["H4"].get("regime_confidence"))
    # Honest reads at AS_OF: with the holiday D1 bar present
    # (battery52 slice B), D1 and H4 both read -1 and the anchor
    # agrees on side -1 — it reports the owned states as they are.
    assert situation["per_tf"]["D1"]["bias"] == -1
    assert situation["per_tf"]["H4"]["bias"] == -1
    assert anchor["side"] == -1
    assert anchor["d1_bias"] == -1 and anchor["h4_bias"] == -1
    # The swing desk reads the KEEPER's H2 state — the owned state,
    # never the evaluation-time derivation.
    h2_state, provenance = _h2_state(situation, stack.frames, AS_OF)
    assert provenance == "keeper"
    assert h2_state is situation["per_tf"]["H2"]
    # The scalp desk's M1 state exists now (pre-P4 it was always
    # missing from the situation, so the scalp desk could never plan).
    assert _tf_state(situation, "M1") is not None
    assert _tf_state(situation, "M3") is not None


# ------------------------------------------------ refresh never fetches a derived TF
def test_refresh_never_fetches_derived_frames(tmp_path):
    """_refresh_bars never asks the feed for H2/M3: they close only
    via Phase 2b derivation.  A feed that raises on a derived-TF
    fetch proves the exclusion; the tick still derives new M3 bars
    (the 21:00 tick closes M3 by the clock, so a fetch-loop bug
    would surface here)."""
    from test_p3_trader import _FakeScore, _runner

    from goldenswing.intelligence.data import load_frames
    from goldenswing.live.hierarchy import TF_MINUTES

    at_21 = pd.Timestamp("2026-09-09T21:00:00Z")
    later = load_frames(pd.Timestamp("2026-09-09T22:00:00Z"),
                        data_dir=DATA_DIR, m1_dir=M1_DIR)
    stack = _stack9()
    runner = _runner(tmp_path, news_pause_enabled=False)
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    requested: list = []

    class _RecordingFeed:
        def fetch_new_all(self, since_by_tf=None, *, tfs=None):
            requested.append(
                tuple(tfs) if tfs is not None else None)
            assert tfs is None or not (set(tfs) & {"H2", "M3"}), (
                f"feed asked for derived TFs: {tfs}")
            out = {}
            for tf in (tuple(tfs) if tfs is not None
                       else tuple(since_by_tf or ())):
                frame = later[tf]
                since = (since_by_tf or {}).get(tf)
                if since is not None:
                    frame = frame[frame.index > since]
                frame = frame[frame.index
                              + pd.Timedelta(minutes=TF_MINUTES[tf])
                              <= at_21]
                out[tf] = frame
            return out

    runner.feed = _RecordingFeed()
    runner._stack = stack
    for tf, frame in stack.frames.items():
        runner._last_processed[tf] = (
            frame.index[-1] + pd.Timedelta(minutes=TF_MINUTES[tf]))
    m3_before = len(stack.frames["M3"])
    tick = {"mid": 4399.0, "bid": 4398.9, "ask": 4399.1,
            "spread": 0.2, "time": "2026-09-09 21:00:00+00:00"}
    runner._last_tick = tick
    runner._refresh_bars(tick, {})
    assert requested, "the refresh fetched nothing at all"
    assert not any(r and (set(r) & {"H2", "M3"})
                   for r in requested), f"derived TF fetched: {requested}"
    assert len(runner._stack.frames["M3"]) > m3_before, (
        "M3 did not grow by derivation on the 21:00 tick")
