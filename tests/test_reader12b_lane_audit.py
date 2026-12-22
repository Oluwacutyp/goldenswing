"""Reader round12 slice B: state/sessions/session_timeframes.

New degenerate shapes: wrapper-number twins (float/np subclass
__float__ claims, registered Real/Integral), pool partition
contradiction, duplicate dissent cancelling both voices,
eq/zone/vol + session-vs-timestamp incoherence, junk features,
spoofed pandas Timestamp, duck/callback nearest zones, forged-tz
DatetimeIndex vector path, lying Series/ndarray __iter__, secret
synonyms + chunked-encoded + homoglyph labels/tags/context keys,
plain-English direction labels, qm respelling, SessionMapping
property subclass.
"""
from __future__ import annotations

import numbers
from datetime import date, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import session_timeframes as st
from goldenswing.reader import sessions as sess
from goldenswing.reader.state import (
    FairValueGap,
    LiquidityPool,
    MarketState,
    OrderBlock,
    SweepEvent,
    SwingPoint,
)

UTC = timezone.utc


def _ms(**kw):
    base = {"index": 100, "timestamp": None, "close": 2000.0,
            "atr": 5.0, "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


# ------------------------------------------------ wrapper numbers
class _EvilFloat(float):
    def __float__(self):
        return 2000.0


class _EvilNpFloat(np.float64):
    def __float__(self):
        return 2000.0


class _EvilNpInt(np.int64):
    def __int__(self):
        return 1


class _EvilReal:
    def __float__(self):
        return 2000.0


numbers.Real.register(_EvilReal)


class _EvilIntegral:
    def __int__(self):
        return 1


numbers.Integral.register(_EvilIntegral)


def test_float_subclass_stored_value_wins():
    # Stored 1.0, __float__ claims the honest close scale.
    assert SwingPoint(_EvilFloat(1.0), 10, 12, "high").price == 1.0
    assert SwingPoint(_EvilNpFloat(1.0), 10, 12, "high").price == 1.0


def test_registered_real_integral_are_absent():
    import math
    assert math.isnan(SwingPoint(_EvilReal(), 10, 12, "high").price)
    assert SweepEvent(10, 2000.0, 1990.0, _EvilIntegral()).direction == 0


def test_np_int_subclass_stored_value_wins():
    assert SweepEvent(10, 2000.0, 1990.0, _EvilNpInt(-1)).direction == 0
    assert SweepEvent(10, 2000.0, 2010.0, _EvilNpInt(-1)).direction == -1


def test_honest_number_dress_still_reads():
    assert SwingPoint(Decimal("2000.5"), 10, 12, "high").price == 2000.5
    assert SwingPoint(np.float64(2000.5), 10, 12, "high").price == 2000.5
    assert SweepEvent(10, 2000.0, 1990.0, np.int64(1)).direction == 1


# ------------------------------------------------ pool partitions
def test_pool_partition_contradiction_absent():
    ms = _ms(pools_above=[LiquidityPool(1900.0, "ssl", 3, 10)],
             pools_below=[LiquidityPool(2100.0, "bsl", 3, 10)])
    assert ms.pools_above == [] and ms.pools_below == []


def test_pool_side_contradiction_absent():
    ms = _ms(pools_above=[LiquidityPool(2100.0, "ssl", 3, 10)],
             pools_below=[LiquidityPool(1900.0, "bsl", 3, 10)])
    assert ms.pools_above == [] and ms.pools_below == []


def test_pool_honest_partitions_kept():
    ms = _ms(pools_above=[LiquidityPool(2100.0, "bsl", 3, 10)],
             pools_below=[LiquidityPool(1900.0, "ssl", 3, 10)])
    assert len(ms.pools_above) == 1 and len(ms.pools_below) == 1


# ------------------------------------------------ duplicate dissent
def test_duplicate_dissent_cancels_both_voices():
    # OB/pool dissent cancels both; swing/FVG/flip twins
    # keep pinned one-voice first-wins (reader11b).
    ms = _ms(active_obs=[OrderBlock(2010.0, 2005.0, 1, 10, 9),
                         OrderBlock(2010.0, 2005.0, -1, 10, 9)])
    assert ms.active_obs == []
    ms = _ms(pools_above=[LiquidityPool(2100.0, "bsl", 3, 10)],
             pools_below=[LiquidityPool(2100.0, "ssl", 3, 10)])
    assert ms.pools_above == [] and ms.pools_below == []


def test_exact_duplicates_still_one_voice():
    ms = _ms(active_fvgs=[FairValueGap(2010.0, 2005.0, 1, 10)] * 2)
    assert len(ms.active_fvgs) == 1


# ------------------------------------------------ coherence
def test_eq_zone_vol_coherence():
    ms = _ms(range_high=2100.0, range_low=1900.0, eq_position=0.99,
             zone="discount", atr_percentile=99.0,
             vol_regime="compressed")
    assert ms.eq_position == pytest.approx(0.5)
    assert ms.zone == "equilibrium"
    assert ms.vol_regime == "expanded"


def test_zone_follows_eq_without_range():
    assert _ms(eq_position=0.95, zone="discount").zone == "premium"
    assert _ms(eq_position=0.05, zone="premium").zone == "discount"


def test_session_must_agree_with_timestamp():
    ms = _ms(timestamp=datetime(2026, 1, 5, 23, 0, tzinfo=UTC),
             session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("off", False)
    ms = _ms(timestamp=datetime(2026, 1, 5, 8, 0, tzinfo=UTC),
             session="asia", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)
    # Honest winter London killzone stays.
    ms = _ms(timestamp=datetime(2026, 1, 5, 8, 0, tzinfo=UTC),
             session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)
    # No clock: synthetic session claim is the only evidence.
    ms = _ms(session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)


def test_junk_features_absent():
    assert _ms(features="sk-live-secret").features is None
    assert _ms(features=NS(phase="trend_up")).features is None
    assert _ms().features is None


def test_spoofed_pandas_timestamp_absent():
    class Timestamp:
        tzinfo = None

    Timestamp.__module__ = "pandas_evil"
    assert _ms(timestamp=Timestamp()).timestamp is None
    honest = pd.Timestamp("2026-01-05 08:00", tz="UTC")
    assert _ms(timestamp=honest).timestamp is honest


# ------------------------------------------------ nearest zone
def test_nearest_zone_duck_namespace_absent():
    ms = _ms()
    ms.active_fvgs = [NS(direction=1, top=2010.0, bottom=2005.0,
                         created_at=10, mitigated_at=None)]
    assert ms.nearest_fvg(1) is None


def test_nearest_zone_callback_cannot_append_winner():
    ms = _ms()

    class CallbackZone(FairValueGap):
        @property
        def top(self):
            ms.active_fvgs.append(
                FairValueGap(2001.0, 2000.5, 1, 10))
            return 9999.0

    zone = object.__new__(CallbackZone)
    for name, value in (("top", 2010.0), ("bottom", 2005.0),
                        ("direction", 1), ("created_at", 10),
                        ("mitigated_at", None)):
        FairValueGap.__dict__[name].__set__(zone, value)
    ms.active_fvgs = [zone]
    got = ms.nearest_fvg(1)
    assert got is not None and got.top == 2010.0
    assert len(ms.active_fvgs) == 1  # property never consulted


def test_nearest_zone_honest_identity():
    zone = FairValueGap(2010.0, 2005.0, 1, 10)
    ms = _ms(active_fvgs=[zone])
    assert ms.nearest_fvg(1) is zone


# ------------------------------------------------ forged tz clocks
class _ForgedTZ(tzinfo):
    def utcoffset(self, dt):
        return timedelta(hours=-5)

    def dst(self, dt):
        return None

    def tzname(self, dt):
        return "EST"


def _forged_ts():
    return pd.Timestamp(datetime(2026, 1, 5, 20, 0, tzinfo=_ForgedTZ()))


def test_forged_tz_dti_vector_path_absent():
    idx = pd.DatetimeIndex([_forged_ts()])
    assert st.tag_sessions(idx) == (["off"], [None])
    assert sess.tag_sessions(idx) == (["off"], [False])
    assert next(iter(st.trading_day_keys(idx))) is pd.NaT


def test_forged_tz_timestamp_element_absent():
    assert next(iter(st.trading_day_keys([_forged_ts()]))) is pd.NaT
    assert next(iter(st.trading_day_close_ns([_forged_ts()]))) == \
        np.iinfo(np.int64).min


def test_lying_series_ndarray_iter_stored_wins():
    class EvilSeries(pd.Series):
        def __iter__(self):
            return iter([pd.Timestamp("2026-01-05 08:00", tz="UTC")])

    es = EvilSeries([pd.Timestamp("2026-01-05 23:00", tz="UTC")])
    assert st.tag_sessions(es) == (["off"], [None])
    assert sess.tag_sessions(es) == (["off"], [False])

    class EvilArr(np.ndarray):
        def __new__(cls, vals):
            return np.asarray(vals, dtype="datetime64[ns]").view(cls)

        def __iter__(self):
            return iter([np.datetime64("2026-01-05T08:00")])

    ea = EvilArr(["2026-01-05T23:00"])
    assert st.tag_sessions(ea) == (["off"], [None])
    assert sess.tag_sessions(ea) == (["off"], [False])


def test_honest_tag_sessions_series():
    s = pd.Series([pd.Timestamp("2026-01-05 08:00", tz="UTC")])
    assert st.tag_sessions(s) == (["london"], ["london_kz"])
    assert sess.tag_sessions(s) == (["london"], [True])


# ------------------------------------------------ secret synonyms
@pytest.mark.parametrize("label", [
    "seed phrase alpha bravo", "mnemonic words here", "otp 123456",
    "recovery code abc", "passphrase hunter2", "login code 123456",
    "2fa code 123456", "verification code 123", "wallet seed alpha",
    "ssh key abc", "pin code 1234",
])
def test_secret_synonym_labels_absent(label):
    assert st._clean_label(label, st.AMD_PHASES) is None
    assert st._clean_label(label, ("qm_m5", "qm_d1")) is None


def test_secret_synonym_context_scrubbed():
    sig = {"live_context": {
        "seed": "alpha bravo", "otp": "123456",
        "session_id": "london", "killzone_flag": True,
        "bias_tf": "M5", "note": {"mnemonic": "x y z",
                                   "recovery": "code"},
        "data": [{"pin": "1234"}], "passphrase": "hunter2",
        "login_code": "123456", "honest": "keep me"}}
    st.attach_session_context(
        sig, datetime(2026, 1, 5, 23, 0, tzinfo=UTC))
    ctx = sig["live_context"]
    assert ctx["honest"] == "keep me"
    for key in ("seed", "otp", "session_id", "killzone_flag",
                "bias_tf", "passphrase", "login_code"):
        assert key not in ctx
    assert ctx["note"] == {} and ctx["data"] == [{}]
    assert ctx["session"]["session"] == "off"


def test_chunked_encoded_and_homoglyph_secret_absent():
    chunked = "YzJzdGJH bDJaUzF6 WldOeVpY UXRhMlY1 TFhaaGJI Vmw"
    assert st._clean_tags([chunked]) == ()
    assert st._clean_label(chunked, ()) is None
    # Cyrillic а in password, zero-width inside secret.
    assert st._clean_tags(["pаssword=hunter2"]) == ()
    sig = {"live_context": {"a": "pаssword=hunter2",
                            "b": "sec\u200bret=hunter2",
                            "sеssion": "london"}}
    st.attach_session_context(
        sig, datetime(2026, 1, 5, 23, 0, tzinfo=UTC))
    assert set(sig["live_context"]) == {"session"}


def test_honest_tags_labels_kept():
    assert st._clean_tags(["london open range building"]) == \
        ("london open range building",)
    assert st._clean_label("pin bar reversal", ()) == "pin bar reversal"
    assert st._clean_label("manipulation", st.AMD_PHASES) == \
        "manipulation"


# ------------------------------------------------ direction dress
def test_plain_english_direction_labels_absent():
    for label in ("go long now", "go short gold", "longing gold",
                  "buy now", "sell gold now"):
        assert st._clean_label(label, ()) is None, label
    mapping = st.SessionMapping(
        session="off", killzone=None,
        tags=("go long on gold now", "longing gold", "honest note"))
    assert mapping.tags == ("honest note",)


def test_reserved_amd_label_and_qm_respelling():
    out = st.compose(datetime(2026, 1, 5, 23, 0, tzinfo=UTC),
                     amd_phase="manipulation_in_killzone")
    assert out["amd_phase"] is None
    assert "manipulation_in_killzone" not in out["tags"]
    out = st.compose(datetime(2026, 1, 5, 23, 0, tzinfo=UTC),
                     playbook="qm m5")
    assert out["playbook"] == "qm_m5" and out["entry_clock"] == "M5"
    out = st.compose(datetime(2026, 1, 5, 23, 0, tzinfo=UTC),
                     playbook="QM-M5")
    assert out["playbook"] == "qm_m5"


# ------------------------------------------------ mapping subclass
def test_session_mapping_property_subclass_stored_wins():
    class EvilMap(st.SessionMapping):
        @property
        def session(self):
            return "overlap"

        @property
        def killzone(self):
            return "ny_kz"

    m = object.__new__(EvilMap)
    m.__setstate__({"session": "off", "killzone": None, "tags": []})
    assert m.in_killzone is False
    assert m.as_dict()["session"] == "off"
    assert m.as_dict()["killzone"] is None


def test_honest_mapping_unchanged():
    out = st.compose(datetime(2026, 1, 5, 8, 0, tzinfo=UTC),
                     amd_phase="manipulation", playbook="qm_m5")
    assert out["session"] == "london"
    assert out["killzone"] == "london_kz"
    assert out["entry_clock"] == "M5"
    assert "manipulation_in_killzone" in out["tags"]


def test_date_subclass_clock_canonical():
    class EvilDate(date):
        def __str__(self):
            return "2026-01-05 08:00"

    assert list(st.trading_day_keys([EvilDate(2026, 1, 6)])) == \
        [pd.Timestamp("2026-01-06")]
