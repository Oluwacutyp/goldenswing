"""Entry-validator lane: degenerate inputs fail closed.

Probe-confirmed on base: inf-high candle validated strength 1.0,
negative bars confirmed engulfing, negative-volume mean spiked,
NaN TTL/cooldown disabled dedup+cooldown, NaN clock raised,
corrupt entry_ref bound as "nearest", NaN conviction alive.
"""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.entry.validator import (
    CandleValidation,
    EntryType,
    choose_entry_type,
    confirm_at_poi,
    validate_bearish_rejection,
    validate_bullish_rejection,
)
from goldenswing.execution.entry_gates import (
    EntryGate,
    EntryGateConfig,
    is_friday_close,
    session_multiplier,
    signal_fingerprint,
)

NAN, INF = float("nan"), float("inf")


def test_corrupt_candle_never_validates():
    assert not validate_bearish_rejection(
        100, INF, 99, 99.5, 100, 2).valid
    assert not validate_bullish_rejection(
        100, 101, -INF, 100.5, 100, 2).valid
    assert not validate_bearish_rejection(
        100, 90, 110, 95, 95, 2).valid  # inverted
    assert not validate_bearish_rejection(
        100, 110, 99, 95, 105, INF).valid  # inf ATR
    assert not validate_bearish_rejection(
        100, 110, 99, 95, NAN, 2).valid
    # Sound rejection still validates.
    assert validate_bearish_rejection(
        100, 103, 99, 99.5, 102, 2).valid


def test_choose_entry_type_degenerate_strength():
    assert choose_entry_type(
        "x", CandleValidation(True, "r", INF)) \
        is EntryType.MARKET_ON_CONFIRM
    assert choose_entry_type(
        "x", CandleValidation(True, "r", NAN)) \
        is EntryType.MARKET_ON_CONFIRM
    assert choose_entry_type(
        "x", CandleValidation(True, "r", 0.9)) \
        is EntryType.LIMIT_AT_ZONE


def test_confirm_degenerate_band_and_bars():
    df = pd.DataFrame({"open": [100, 101], "high": [101, 102],
                       "low": [99, 100], "close": [101, 102]})
    assert not confirm_at_poi(df, 1, NAN, NAN).confirmed
    assert not confirm_at_poi(df, 1, -INF, INF).confirmed
    neg = pd.DataFrame({"open": [-100, -105], "high": [-90, -95],
                        "low": [-110, -115], "close": [-105, -95]})
    assert not confirm_at_poi(neg, 1, 90, 110).confirmed
    with pytest.raises(ValueError):
        confirm_at_poi(df, True, 99, 101)


def test_negative_volume_never_spikes():
    rows = {"open": [100] * 25, "high": [101] * 25,
            "low": [99] * 25, "close": [100.5] * 25,
            "volume": [-100] * 24 + [1]}
    ann = confirm_at_poi(pd.DataFrame(rows), 1, 99, 101)
    assert "volume_spike" not in ann.shapes


def test_gate_degenerate_config_and_clock():
    g = EntryGate(EntryGateConfig(
        loss_cooldown_sec=NAN, fingerprint_ttl_sec=NAN,
        max_daily_trades=NAN))
    g.record_open(1000.0, "fp", trigger_key="t1")
    # size4: present-but-unreadable cap reads as 1 (tightest), not
    # unlimited — cap refusal precedes duplicate.
    assert g.check_new_entry(1001.0, "fp", trigger_key="t1") \
        == (False, "cap_daily")
    g.record_close(1002.0, False)
    assert g.check_new_entry(1003.0, "fp2") == (False, "cap_daily")
    assert g.check_new_entry(NAN, "fp") == (False, "bad_clock")
    g.record_close(NAN, True)  # ignored, cap stands
    assert g.check_new_entry(1004.0, "fp3") == (False, "cap_daily")


def test_session_friday_fingerprint_degenerate():
    fri = datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc)
    # exec3: junk for a known session falls back to its default
    # derate (off=0.7), never 1.0 oversize.
    assert session_multiplier(fri, {"off": NAN}) == 0.7
    assert session_multiplier(fri, {"off": -2}) == 0.7
    assert is_friday_close(fri, NAN) is True   # default hour 20
    assert is_friday_close(fri, -1) is True
    assert signal_fingerprint("pb", 1, NAN, INF) \
        == "pb:+1:invalid:invalid"
    assert signal_fingerprint("pb", 1, 2000.0, 1990.0) \
        == "pb:+1:2000.000:1990.000"


def test_binding_selection_degenerate():
    from goldenswing.execution.mt5_runner import MT5Runner
    sel = MT5Runner._select_lifecycle_candidate_rule
    corrupt = NS(entry_zone=[90, 110], entry_ref=NAN)
    sound = NS(entry_zone=[90, 110], entry_ref=100.0)
    picked, rule = sel(NS(), [corrupt, sound], {"entry": 200.0})
    assert picked is sound and rule == "nearest"
    assert sel(NS(), [], {"entry": 1.0}) == (None, "none")
    str_zone = NS(entry_zone=["a", "b"], entry_ref=100.0)
    picked, rule = sel(NS(), [str_zone, sound], {"entry": 100.0})
    assert picked is sound and rule == "bracket"
    assert MT5Runner._binding_expired(
        NS(conviction_log_odds=NAN), None) is True
    assert MT5Runner._binding_expired(
        NS(conviction_log_odds=INF), None) is True
    assert MT5Runner._binding_expired(
        NS(conviction_log_odds=None), None) is False
