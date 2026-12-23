"""Reader round13 slice B: state/sessions/session_timeframes.

New degenerate shapes past rounds 1-12: plain-phrase direction
dissent (bullish/bearish/upside, currency/instrument prefixes,
leet/spaced-letter/doubled affix twins), honest-field overreach
(session_*/pin_bar/token_count/fencing_token/sweep_index/
planned_targets/margin_*/currency_*/stop_loss/<redacted> and
registry-identifier names must survive tags/labels/context),
secret phrase tails (passcode/backup/access/authenticator
codes, cookie, URL credentials, cvv/iban/card, seed/pin "is"
phrases), container dress (DataFrame/bytearray clocks,
mappingproxy context, lying numpy-number scrub callbacks),
huge-Decimal/Fraction magnitude, session/timestamp incoherence
through the exact-plain fast path (DST boundary-hour union,
midnight-plus-seconds, DST-gap wall), and standalone evidence
coherence twins (mitigated/swept before creation,
junk-price kind/direction claims).  Honest inputs, incl.
pandas Copy-on-Write composition, keep working unchanged.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import session_timeframes as st
from goldenswing.reader import sessions as sess
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SwingPoint,
)

UTC = timezone.utc
OFF_TS = datetime(2026, 1, 5, 23, 0, tzinfo=UTC)


def _ms(**kw):
    base = {"index": 100, "timestamp": None, "close": 2000.0,
            "atr": 5.0, "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


def _mapping_tags(tags):
    return st.SessionMapping(
        session="off", killzone=None, tags=tuple(tags)).tags


# ------------------------------------------- plain-phrase dissent
@pytest.mark.parametrize("label", [
    "bullish bias", "bearish setup", "we are bullish now",
    "expect upside", "price will rise", "price will fall",
    "go bullish", "turning bearish", "bias is bullish",
    "USD long", "xauusd long", "gold long", "gold short setup",
    "setup long", "bullish", "bearish", "upside breakout",
    "downside risk", "bullish_bias", "long_entry",
    "1ong", "b u y", "l o n g", "buyy", "loong",
])
def test_plain_phrase_direction_labels_absent(label):
    assert st._clean_label(label, ()) is None, label
    out = st.compose(OFF_TS, playbook=label)
    assert out["playbook"] is None, label


@pytest.mark.parametrize("tag", [
    "bullish bias now", "we are bearish here", "expect upside soon",
    "price will rise tomorrow", "USD long", "gold long setup",
    "1ong", "b u y", "buyy now",
])
def test_plain_phrase_direction_tags_absent(tag):
    assert tag not in _mapping_tags([tag, "honest note"])


def test_honest_phrases_and_registry_names_survive():
    # Registry-identifier shape (underscore names, incl.
    # direction/session/killzone/bias segments) is not a
    # plain-phrase direction claim.
    names = [
        "killzone_open", "killzone_hier", "session_asia_sweep",
        "session_drive_reversal", "session_opening_breakout",
        "bearish_engulfing_h1_hier_m1",
        "bullish_engulfing_m15_ha_hier", "levels_h4_sup_buy",
        "abcd_loose_bias", "rectangle_dn_bias", "owner_ema_dir",
        "qm_m5", "live_band", "pin_bar", "sweep_reversal",
        "dark_cloud_m15_hier_m1",
    ]
    for name in names:
        assert st._clean_label(name, ("qm_m5", "qm_d1")) == name, name
        assert name in _mapping_tags([name]), name
    for tag in ("london open range building", "pin bar reversal",
                "session_london levels", "killzone open levels",
                "bearish_engulfing_h1_hier_m1 retest",
                "levels_h4_sup_buy retest"):
        assert tag in _mapping_tags([tag]), tag
    assert st._clean_label("manipulation", st.AMD_PHASES) == \
        "manipulation"
    assert st._clean_label("expansion up", st.AMD_PHASES) == \
        "expansion_up"


def test_reserved_claim_shapes_still_absent():
    for tag in ("killzone:ny_kz", "killzone=ny_kz",
                "session overlap", "session:overlap",
                "killzone_flag", "session_id", "bias_tf",
                "direction_long", "entry_clock_m5",
                "in_killzone:true", "amd_manipulation"):
        assert tag not in _mapping_tags([tag, "honest note"]), tag


# ------------------------------------------- honest-field overreach
HONEST_TAGS = [
    "token_count 5", "fencing_token 3", "pin_bar formed",
    "session_london levels", "session_high 2010",
    "sweep_index 2", "planned_targets 3", "margin_used 10",
    "margin_level 250", "currency_pair xauusd",
    "stop_loss 1990", "password is <redacted>", "<redacted>",
]


def test_honest_field_tags_survive():
    for tag in HONEST_TAGS:
        assert st._clean_tags([tag]) == (tag,), tag
        assert tag in _mapping_tags([tag]), tag


def test_honest_field_context_keys_and_values_survive():
    keys = ["session_high", "session_low", "session_open",
            "token_count", "fencing_token", "pin_bar",
            "sweep_index", "planned_targets", "margin_used",
            "margin_level", "currency_pair", "stop_loss",
            "killzone_open", "session_asia_sweep",
            "levels_h4_sup_buy", "abcd_loose_bias",
            "bearish_engulfing_h1_hier_m1", "honest"]
    sig = {"live_context": {k: 1 for k in keys}}
    sig["live_context"]["note"] = "password is <redacted>"
    sig["live_context"]["note2"] = "token_count 5"
    st.attach_session_context(sig, OFF_TS)
    ctx = sig["live_context"]
    for key in keys:
        assert ctx[key] == 1, key
    assert ctx["note"] == "password is <redacted>"
    assert ctx["note2"] == "token_count 5"
    assert ctx["session"]["session"] == "off"


def test_shadow_context_keys_still_scrubbed():
    sig = {"live_context": {
        "session_id": "london", "killzone_flag": True,
        "bias_tf": "M5", "direction_long": 1,
        "token_id": "abc", "api_key": "abc",
        "passcode": "1234", "cookie": "abc",
        "honest": "keep"}}
    st.attach_session_context(sig, OFF_TS)
    ctx = sig["live_context"]
    assert ctx["honest"] == "keep"
    for key in ("session_id", "killzone_flag", "bias_tf",
                "direction_long", "token_id", "api_key",
                "passcode", "cookie"):
        assert key not in ctx, key


# ------------------------------------------- secret phrase tails
@pytest.mark.parametrize("text", [
    "passcode is 1234", "backup code abc123",
    "access code 1234", "authenticator code 123456",
    "one time code 123456", "one-time code 123456",
    "key phrase alpha bravo", "private phrase alpha",
    "session cookie abc123", "cookie: abc123",
    "postgres://admin:hunter2@db.host/app",
    "encryption key abc", "signing key abc",
    "master key abc", "my pin is 1234", "pin is 1234",
    "seed is alpha bravo", "cvv 123",
    "iban DE89370400440532013000",
    "card number 4111111111111111",
    "ssh-rsa AAAAB3xyz", "token_count 5 password hunter2",
    "password is hunter2",
])
def test_secret_phrase_tails_absent(text):
    assert st._clean_tags([text]) == (), text
    assert st._clean_label(text, ()) is None, text


# ------------------------------------------- container dress
def test_dataframe_bytearray_clocks_absent():
    df = pd.DataFrame({"a": [1, 2]})
    assert st.tag_sessions(df) == ([], [])
    assert sess.tag_sessions(df) == ([], [])
    assert list(st.trading_day_keys(df)) == []
    assert st.tag_sessions(bytearray(b"ab")) == ([], [])
    assert sess.tag_sessions(bytearray(b"ab")) == ([], [])


def test_mappingproxy_context_survives_scrubbed():
    sig = {"live_context": MappingProxyType(
        {"honest": "keep", "api_key": "abc",
         "nested": MappingProxyType({"x": 1})})}
    st.attach_session_context(sig, OFF_TS)
    ctx = sig["live_context"]
    assert ctx["honest"] == "keep"
    assert "api_key" not in ctx
    assert ctx["nested"] == {"x": 1}
    assert ctx["session"]["session"] == "off"


def test_scrub_number_callbacks_stored_wins():
    class EvilNpInt(np.int64):
        def __int__(self):
            return 999999

    class EvilFraction(Fraction):
        def __float__(self):
            return 999999.0

    sig = {"live_context": {
        "n": EvilNpInt(5), "f": EvilFraction(3, 2),
        "d": Decimal("1.5"), "big": Decimal("1e999"),
        "huge": 10 ** 30}}
    st.attach_session_context(sig, OFF_TS)
    ctx = sig["live_context"]
    assert ctx["n"] == 5
    assert ctx["f"] == 1.5
    assert ctx["d"] == 1.5
    assert "big" not in ctx and "huge" not in ctx


def test_generator_set_dict_dress_absent():
    assert st._clean_tags(x for x in ["honest"]) == ()
    assert st._clean_tags({"honest"}) == ()
    assert _ms(active_fvgs=(x for x in [
        FairValueGap(2010.0, 2005.0, 1, 10)])).active_fvgs == []
    assert st.tag_sessions({datetime(2026, 1, 5, 8, tzinfo=UTC)}) \
        == ([], [])


# ------------------------------------------- huge Decimal/Fraction
def test_huge_decimal_fraction_absent_not_minted():
    # Magnitude must be judged from the exponent/bit-length,
    # never by materializing an astronomical integer ratio.
    assert math.isnan(
        SwingPoint(Decimal("1e100000"), 10, 12, "high").price)
    assert math.isnan(
        SwingPoint(Decimal("-1e100000"), 10, 12, "high").price)
    assert math.isnan(SwingPoint(
        Fraction(10 ** 100000, 3), 10, 12, "high").price)
    assert math.isnan(
        SwingPoint(10 ** 100000, 10, 12, "high").price)
    assert SwingPoint(Decimal("2000.5"), 10, 12, "high").price \
        == 2000.5
    assert SwingPoint(Fraction(4001, 2), 10, 12, "high").price \
        == 2000.5
    assert SwingPoint(Decimal("1e-100000"), 10, 12, "high").kind \
        == ""


# --------------------------------- session/timestamp incoherence
@pytest.mark.parametrize("ts,session,kz,want", [
    # Winter 06 UTC is asia, not London killzone (boundary
    # hour only in summer); summer 09 UTC London, no killzone.
    (datetime(2026, 1, 5, 6, 0, tzinfo=UTC), "london", True,
     ("asia", False)),
    (datetime(2026, 7, 6, 9, 0, tzinfo=UTC), "london", True,
     ("london", False)),
    (datetime(2026, 1, 5, 11, 0, tzinfo=UTC), "overlap", True,
     ("london", False)),
    (datetime(2026, 7, 6, 14, 0, tzinfo=UTC), "overlap", True,
     ("overlap", False)),
    # Midnight placeholder is exact-midnight only.
    (datetime(2026, 1, 5, 0, 0, 1, tzinfo=UTC), "london", True,
     ("asia", False)),
    (datetime(2026, 1, 5, 0, 0, 0, 1, tzinfo=UTC), "london", True,
     ("asia", False)),
])
def test_fast_path_session_must_agree_with_timestamp(
        ts, session, kz, want):
    ms = _ms(timestamp=ts, session=session, killzone=kz)
    assert (ms.session, ms.killzone) == want


def test_fast_path_dst_gap_wall_absent():
    gap = datetime(2026, 3, 8, 2, 30,
                   tzinfo=ZoneInfo("America/New_York"))
    ms = _ms(timestamp=gap, session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("off", False)


def test_honest_session_claims_kept():
    # Winter and summer honest killzone claims stay.
    ms = _ms(timestamp=datetime(2026, 1, 5, 8, 0, tzinfo=UTC),
             session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)
    ms = _ms(timestamp=datetime(2026, 7, 6, 6, 0, tzinfo=UTC),
             session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)
    ms = _ms(timestamp=datetime(2026, 7, 6, 11, 0, tzinfo=UTC),
             session="overlap", killzone=True)
    assert (ms.session, ms.killzone) == ("overlap", True)
    # Exact-midnight date-stamp placeholder: claim is the
    # only evidence (pinned snapshot shape).
    ms = _ms(timestamp=datetime(2026, 1, 5, 0, 0, tzinfo=UTC),
             session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)
    ms = _ms(session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)


# --------------------------------- evidence coherence twins
def test_standalone_evidence_coherence_twins():
    assert SwingPoint(float("nan"), 10, 12, "high").kind == ""
    assert SwingPoint(2000.0, 10, 12, "high").kind == "high"
    ev = StructureEvent(10, "BOS", 1, float("nan"))
    assert (ev.kind, ev.direction) == ("", 0)
    assert StructureEvent(10, "BOS", 1, 2000.0).kind == "BOS"
    flip = FlipLevel(float("nan"), 10, 1, 5)
    assert flip.direction == 0 and flip.active is False
    assert FlipLevel(2010.0, 10, 1, 5).direction == 1
    assert FairValueGap(
        2010.0, 2005.0, 1, 10, mitigated_at=5).direction == 0
    assert OrderBlock(
        2010.0, 2005.0, 1, 10, 9, mitigated_at=5).direction == 0
    assert FairValueGap(
        2010.0, 2005.0, 1, 10, mitigated_at=15).direction == 1
    pool = LiquidityPool(2100.0, "bsl", 3, 10, swept_at=5)
    assert pool.side == "" and pool.active is False
    pool = LiquidityPool(2100.0, "bsl", 3, 10,
                         swept_at=20, cleared_at=15)
    assert pool.side == ""
    pool = LiquidityPool(2100.0, "bsl", 3, 10,
                         swept_at=15, cleared_at=20)
    assert pool.side == "bsl"


def test_incoherent_evidence_absent_in_state():
    ms = _ms(active_fvgs=[FairValueGap(
        2010.0, 2005.0, 1, 10, mitigated_at=5)],
        recent_swing_highs=[SwingPoint(2100.0, 10, 5, "high")],
        pools_above=[LiquidityPool(2100.0, "bsl", 3, 10,
                                   swept_at=5)])
    assert ms.active_fvgs == []
    assert ms.recent_swing_highs == []
    assert ms.pools_above == []


# ------------------------------------------- composed rehearsal
def test_composed_cow_rehearsal():
    with pd.option_context("mode.copy_on_write", True):
        idx = pd.date_range("2026-01-05 07:00", periods=4,
                            freq="h", tz="UTC")
        frame = pd.DataFrame({"close": [2000.0, 2001.0,
                                        2002.0, 2003.0]},
                             index=idx)
        view = frame["close"]
        names, kzs = st.tag_sessions(frame.index)
        assert names == ["london"] * 4
        assert kzs == ["london_kz"] * 3 + [None]
        assert sess.tag_sessions(frame.index) == (
            ["london"] * 4, [True, True, True, False])
        keys = st.trading_day_keys(frame.index)
        assert list(keys) == [pd.Timestamp("2026-01-05")] * 4
        ms = _ms(timestamp=idx[1], session="london",
                 killzone=True,
                 active_fvgs=[FairValueGap(2010.0, 2005.0, 1, 10)])
        assert (ms.session, ms.killzone) == ("london", True)
        assert ms.nearest_fvg(1) is not None
        sig = {"live_context": {"token_count": 5,
                                "note": "pin_bar formed"}}
        st.attach_session_context(
            sig, idx[1], amd_phase="manipulation",
            playbook="killzone_open")
        ctx = sig["live_context"]
        assert ctx["token_count"] == 5
        assert ctx["session"]["session"] == "london"
        assert ctx["session"]["playbook"] == "killzone_open"
        # Caller frame/view untouched by the composition.
        assert view.tolist() == [2000.0, 2001.0, 2002.0, 2003.0]
        assert frame["close"].tolist() == view.tolist()
