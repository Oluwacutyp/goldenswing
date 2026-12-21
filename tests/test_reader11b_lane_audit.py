"""Reader round11 slice B: session/state fail-closed audit.

New holes vs rounds 1-10: foreign-scale evidence beside an
honest close in a direct MarketState (reader snapshot already
bands it), epsilon/contradictory/cross-list duplicate voices,
impossible pool strength, unbounded ATR ratios,
credential phrases with word separators, nested/cyclic/
aliased live_context secrets, direction-claim tags, and
ISO clock offsets that overflow into a fabricated clock.
"""
import json
import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from goldenswing.reader import session_timeframes as st
from goldenswing.reader.session_timeframes import (
    SessionMapping,
    attach_session_context,
    mapping_for,
    session_of,
    trading_day_keys,
)
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SweepEvent,
    SwingPoint,
)

OFF_TS = datetime(2026, 1, 5, 23, 0, tzinfo=timezone.utc)
KZ_TS = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)


def _ms(**kw):
    base = {"index": 10, "timestamp": None, "close": 2000.0,
            "atr": 5.0, "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


# ---- foreign-scale evidence beside an honest close --------------
def test_foreign_scale_evidence_absent_in_state():
    ms = _ms(
        recent_swing_highs=[SwingPoint(37000.0, 8, 10, "high"),
                            SwingPoint(2100.0, 8, 10, "high")],
        pools_above=[LiquidityPool(37000.0, "bsl", 2, 5),
                     LiquidityPool(2100.0, "bsl", 2, 5)],
        pools_below=[LiquidityPool(37.0, "ssl", 2, 5)],
        active_fvgs=[FairValueGap(37010.0, 37000.0, 1, 5),
                     FairValueGap(2010.0, 2000.0, 1, 5)],
        active_obs=[OrderBlock(37.0, 36.0, 1, 5, 4)],
        active_flips=[FlipLevel(37000.0, 5, 1, 4)],
        last_structure_event=StructureEvent(5, "BOS", 1, 37000.0),
        last_sweep=SweepEvent(5, 37000.0, 36990.0, 1),
        range_high=37000.0, range_low=36000.0,
        session_high=37.0, session_low=36.0,
        daily_swing_high=37000.0, daily_swing_low=36000.0)
    assert [s.price for s in ms.recent_swing_highs] == [2100.0]
    assert [p.price for p in ms.pools_above] == [2100.0]
    assert ms.pools_below == []
    assert len(ms.active_fvgs) == 1
    assert ms.active_obs == [] and ms.active_flips == []
    assert ms.last_structure_event is None
    assert ms.last_sweep is None
    assert math.isnan(ms.range_high) and math.isnan(ms.session_high)
    assert ms.daily_swing_high is None
    assert ms.nearest_fvg(1).top == 2010.0
    # Honest in-band shapes unchanged (5x band is the reader's).
    ok = _ms(pools_above=[LiquidityPool(5000.0, "bsl", 2, 5)],
             range_high=2100.0, range_low=1900.0)
    assert len(ok.pools_above) == 1 and ok.range_high == 2100.0


def test_nearest_zone_foreign_scale_absent():
    ms = _ms()
    ms.active_fvgs.append(FairValueGap(37010.0, 37000.0, 1, 5))
    assert ms.nearest_fvg(1) is None


# ---- duplicate voices -------------------------------------------
def test_epsilon_and_contradictory_duplicate_voices_one():
    pool = LiquidityPool(2100.0, "bsl", 2, 5)
    ms = _ms(
        pools_above=[pool,
                     LiquidityPool(2100.0000001, "bsl", 2, 5)],
        pools_below=[pool],
        recent_swing_highs=[SwingPoint(2100.0, 8, 10, "high"),
                            SwingPoint(2200.0, 8, 10, "high")],
        active_fvgs=[FairValueGap(2010.0, 2000.0, 1, 5),
                     FairValueGap(2010.0000001, 2000.0, 1, 5),
                     FairValueGap(2010.0, 2000.0, -1, 5)],
        active_flips=[FlipLevel(1990.0, 5, 1, 4),
                      FlipLevel(1990.0000001, 5, 1, 4),
                      FlipLevel(1990.0, 5, -1, 4)])
    assert len(ms.pools_above) == 1 and ms.pools_below == []
    assert len(ms.recent_swing_highs) == 1
    assert len(ms.active_fvgs) == 1
    assert len(ms.active_flips) == 1
    # Distinct pool ties (same price/side, other created) stay:
    # perf19 pins them in the snapshot partition.
    ties = _ms(index=100, pools_above=[
        LiquidityPool(2100.0, "bsl", s, 10 + s) for s in (1, 2, 3)])
    assert len(ties.pools_above) == 3


def test_impossible_pool_strength_absent():
    ms = _ms(pools_above=[LiquidityPool(2100.0, "bsl", 10 ** 9, 5),
                          LiquidityPool(2200.0, "bsl", 12, 5),
                          LiquidityPool(2300.0, "bsl", 3, 5)])
    assert [p.price for p in ms.pools_above] == [2300.0]


def test_unbounded_ratios_and_atr_absent():
    ms = _ms(momentum=1e308, body_ratio=-1e308,
             bull_disp_3=1e308, bear_disp_3=1e308, atr=1e12)
    assert ms.momentum == 0.0 and ms.body_ratio == 0.0
    assert ms.bull_disp_3 == 0.0 and ms.bear_disp_3 == 0.0
    assert math.isnan(ms.atr)
    ok = _ms(momentum=3.2, body_ratio=1.5, bull_disp_3=1.3, atr=5.0)
    assert ok.momentum == 3.2 and ok.bull_disp_3 == 1.3
    assert ok.atr == 5.0


# ---- credential phrases / provider shapes -----------------------
def test_credential_phrase_labels_and_tags_dropped():
    for lab in ("token-12345678", "bearer-abc12345",
                "auth-token-1234", "credential-1234",
                "api key abc123", "private key abc",
                "access token abc", "refresh token abc",
                "hf_abcdefghij", "whsec_abcdefghij",
                "glpat-abcdefghij", "AIzaSyabcdefghij",
                "eyJhbGciOiJIUzI1NiJ9"):
        m = mapping_for(OFF_TS, playbook=lab)
        assert m.playbook is None, lab
        assert lab not in repr(m)
    m = SessionMapping(
        session="off", killzone=None,
        tags=("token-12345678", "api key: abc123",
              "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig",
              "honest_tag"))
    assert m.tags == ("honest_tag",)
    assert mapping_for(OFF_TS, playbook="qm_m5").playbook == "qm_m5"


def test_direction_claim_tags_and_labels_dropped():
    m = SessionMapping(
        session="off", killzone=None,
        tags=("long", "go long", "buy now", "sell", "short bias",
              "take profit", "honest_tag"))
    assert m.tags == ("honest_tag",)
    assert mapping_for(OFF_TS, playbook="long").playbook is None
    assert mapping_for(OFF_TS, amd_phase="buy").amd_phase is None


# ---- attach: nested / cyclic / aliased context ------------------
def test_attach_nested_secret_and_shadow_scrubbed():
    sig = {"live_context": {
        "token_id": "abc12345",
        "auth_token": "abc12345",
        "bearer": "abc12345",
        "credential_id": "abc12345",
        "note": {"token": "sk-live-123456", "direction": "long",
                 "keep": 1},
        "items": ["sk-live-123456", {"api_key": "x", "keep": 2}],
        "blob": b"sk-live-123456",
        "honest": "keep",
        "touch_index": 31,
    }}
    out = attach_session_context(sig, OFF_TS)
    ctx = out["live_context"]
    assert ctx["honest"] == "keep" and ctx["touch_index"] == 31
    assert ctx["note"] == {"keep": 1}
    assert ctx["items"] == [{"keep": 2}]
    for key in ("token_id", "auth_token", "bearer",
                "credential_id", "blob"):
        assert key not in ctx
    assert "sk-live" not in repr(ctx)
    json.dumps(ctx)


def test_attach_cycle_and_aliasing_absent():
    cyc = {"keep": 1}
    cyc["self"] = cyc
    cyc["token"] = "sk-live-1"
    nested = {"x": 1}
    sig = {"live_context": {"note": cyc, "plain": nested,
                            "Note": "dup-voice"}}
    out = attach_session_context(sig, OFF_TS)
    ctx = out["live_context"]
    assert ctx["note"] == {"keep": 1}
    assert "Note" not in ctx  # case duplicate is one voice
    nested["x"] = 999
    nested["token"] = "sk-live-2"
    assert ctx["plain"] == {"x": 1}
    json.dumps(ctx)


# ---- ISO clock offset overflow ----------------------------------
def test_clock_offset_overflow_absent():
    for txt in ("2026-01-05 13:00+00:60",
                "2026-01-05 08:00+14:60",
                "2026-01-05 08:00+23:59",
                "2026-01-05 08:00+15:00"):
        keys = trading_day_keys([txt])
        assert len(keys) == 1 and pd.isna(keys[0]), txt
    keys = trading_day_keys(["2026-01-05 08:00+14:00",
                             "2026-01-05 08:00-05:00"])
    assert not pd.isna(keys[0]) and not pd.isna(keys[1])


# ---- composed degenerate rehearsal + CoW ------------------------
def test_composed_degenerate_no_fabricated_context():
    ms = _ms(timestamp=OFF_TS, session="london", killzone=True,
             pools_above=[LiquidityPool(37000.0, "bsl", 999, 5)],
             active_fvgs=[FairValueGap(37010.0, 37000.0, 1, 5)],
             momentum=1e308)
    sig = {"live_context": {"note": {"api_key": "sk-live-123456"}}}
    out = attach_session_context(sig, OFF_TS,
                                 playbook="token-12345678",
                                 amd_phase="buy")
    ctx = out["live_context"]
    assert ms.pools_above == [] and ms.active_fvgs == []
    assert ms.nearest_fvg(1) is None and ms.momentum == 0.0
    assert ctx["session"]["killzone"] is None
    assert ctx["session"]["playbook"] is None
    assert "sk-live" not in repr(ctx)
    json.dumps(ctx)


def test_cow_readonly_index_tag_and_keys():
    idx = pd.date_range("2026-01-05", periods=48, freq="h",
                        tz="UTC")
    before = idx.asi8.copy()
    names, kzs = st.tag_sessions(idx)
    keys = trading_day_keys(idx)
    assert names[8] == "london" and kzs[8] == "london_kz"
    assert len(keys) == 48
    assert np.array_equal(idx.asi8, before)
    # Segment path parity with the scalar authority at DST.
    idx = pd.date_range("2026-03-06", periods=200, freq="h",
                        tz="UTC")
    names, kzs = st.tag_sessions(idx)
    scalar = [session_of(ts) for ts in idx]
    assert names == [s for s, _ in scalar]
    assert kzs == [k for _, k in scalar]
    delta = timedelta(hours=1)
    assert idx[1] - idx[0] == delta
