"""Size12a lane audit: NEW degenerate shapes past round 11
(core sizing + min-lot/margin spec seams).

Headlines: nested/wrapped dissent beside the exact fields
(detail={"volume_max": 0.01}, NS/list/tuple/set/generator
wrappers, cyclic/deep containers) sized clean; plain-English
note/message/detail claims ("volume max is 0.01",
"insufficient margin", "trading disabled") beside an ok size;
affix/abbreviation twins (volume_max_usd, usd_tick_value,
vol_max, tick_val) and secret-named extras (token/session_id)
riding the spec/result/decision; plain demo/trade dissent
(is_demo=False, account_type="real", trade_allowed=False,
trade_mode=disabled) and present-but-junk canonical extras
(spread/swap/point/digits nested); a spec getter clearing the
twin vocabulary / raising the volume ceiling mid-snapshot
(TOCTOU); forged min-lot decisions with nested/plain dissent
rendering accept in describe, and plain-phrase secret dress
(recovery phrase / passcode / auth code / cvv / iban) leaking
through its log line.  Honest extras (session_*, pin_bar,
token_count, sweep_index, planned_targets), honest MT5
symbol/account facts and the $12 min-lot floor still trade.
"""
from __future__ import annotations

from decimal import Decimal as Dec
from types import SimpleNamespace as NS

import pytest

import goldenswing.live.sizing as SZ
from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot
from goldenswing.live.sizing import (
    SizingResult,
    VolumeConstraints,
    quantize_down,
    size_for_risk,
)


def _spec(**extra):
    return NS(tick_size=0.01, tick_value=1.0, volume_min=0.01,
              volume_max=50.0, volume_step=0.01, **extra)


HONEST_EXTRAS = {"session_high": 3800.0, "session_volume": 12345,
                 "pin_bar": True, "token_count": 42,
                 "sweep_index": 3,
                 "planned_targets": [3700.0, 3650.0]}


def test_nested_wrapper_spec_dissent_declines():
    dissent = [
        {"detail": {"volume_max": 0.01}},
        {"meta": NS(tick_value=1000.0)},
        {"extra": [{"tick_value": 1000.0}]},
        {"extra": ({"volume_min": 5.0},)},
        {"extra": frozenset({"volume_max=0.01"})},
        {"extra": {"nested": {"deep": {"volume_step": 1.0}}}},
        {"detail": {"margin_required": 9999.0},
         "required_margin": 1.0},
        {"detail": {"leverage": 2}, "leverage": 2000},
        {"detail": {"currency_profit": "EUR"},
         "profit_currency": "USD"},
        {"account": {"account_type": "live"}},
        {"detail": {"point": 0.1, "digits": 1}},
    ]
    for extra in dissent:
        r = size_for_risk(2000, 10, _spec(**extra))
        assert not r.ok and r.lots is None, extra
    # Generator wrapper: unreadable without consuming a
    # callback — junk evidence, never ignored.
    r = size_for_risk(2000, 10, _spec(
        extra=(x for x in [{"volume_max": 0.01}])))
    assert not r.ok and r.lots is None
    # Cyclic / deep containers are bounded junk, never a hang
    # or a clean size past the buried dissent.
    cyc = {"volume_max": 0.01}
    cyc["detail"] = cyc
    r = size_for_risk(2000, 10, _spec(detail=cyc))
    assert not r.ok and r.lots is None
    deep = cur = {}
    for _ in range(50):
        nxt = {}
        cur["detail"] = nxt
        cur = nxt
    cur["volume_max"] = 0.01
    r = size_for_risk(2000, 10, _spec(detail=deep))
    assert not r.ok and r.lots is None
    # Coherent nested twins are the same fact in another place.
    r = size_for_risk(20, 10, _spec(detail={
        "volume_max": 50.0, "tick_value": 1.0,
        "leverage": 2000}, leverage=2000))
    assert r.ok and r.lots == Dec("0.02")


def test_plain_english_spec_dissent_declines():
    notes = [
        "volume max is 0.01 lots",
        "tick value is 1000 dollars",
        "minimum volume is 5 lots",
        "insufficient margin for this trade",
        "trading disabled on this symbol",
        "market closed, do not trade",
        "this is a real account, not demo",
        "declined: volume limit exceeded",
    ]
    for note in notes:
        for key in ("note", "message", "comment", "detail"):
            r = size_for_risk(2000, 10, _spec(**{key: note}))
            assert not r.ok and r.lots is None, (key, note)
    # A plain margin claim dissenting from the stored
    # margin fact declines; alone it is the caller's gate.
    r = size_for_risk(2000, 10, _spec(
        note="margin required is 9999", required_margin=1.0))
    assert not r.ok and r.lots is None
    # Coherent / honest plain English survives.
    for note in ("volume max is 50 lots",
                 "tick value is 1 dollar",
                 ("margin shield on, demo account, "
                  "trading allowed"),
                 ("session high swept; pin bar at resistance; "
                  "planned targets 3700 and 3650"),
                 "no layering, max 1 trade"):
        r = size_for_risk(20, 10, _spec(note=note))
        assert r.ok and r.lots == Dec("0.02"), note


def test_affix_abbrev_secret_twins_and_honest_extras():
    dissent = [
        {"volume_max_usd": 0.01}, {"usd_tick_value": 1000.0},
        {"xauusd_volume_min": 5.0}, {"gold_volume_step": 1.0},
        {"vol_max": 0.01}, {"vol_min": 5.0},
        {"tick_val": 1000.0},
        {"margin_req": 9999.0, "required_margin": 1.0},
        {"token": "abc123"}, {"session_id": "abc"},
        {"password": "x"}, {"api_key": "x"}, {"pin": "1234"},
        {"detail": {"token": "abc"}},
    ]
    for extra in dissent:
        r = size_for_risk(2000, 10, _spec(**extra))
        assert not r.ok and r.lots is None, extra
    # Honest telemetry extras survive whole, nested too.
    r = size_for_risk(20, 10, _spec(
        **HONEST_EXTRAS,
        session={"high": 3800.0, "volume": 12345}))
    assert r.ok and r.lots == Dec("0.02")


def test_plain_demo_trade_and_junk_canonical_extras():
    dissent = [
        {"trade_allowed": False}, {"trade_mode": "disabled"},
        {"trade_mode": 0}, {"trade_mode": 3},
        {"is_demo": False}, {"demo": False},
        {"account_type": "real"}, {"account_type": "live"},
        {"spread": -5}, {"spread": "junk"},
        {"spread_float": "junk"}, {"swap_long": "junk"},
        {"swap_short": None}, {"detail": {"spread": -1}},
    ]
    for extra in dissent:
        r = size_for_risk(20, 10, _spec(**extra))
        assert not r.ok and r.lots is None, extra
    # Honest merged MT5 symbol+account facts still size:
    # XAUUSDm point/digits, 100oz contract, USD/USD, demo.
    r = size_for_risk(20, 10, _spec(
        point=0.001, digits=3, contract_size=100.0,
        currency_profit="USD", account_currency="USD",
        leverage=2000, spread=20, spread_float=True,
        swap_long=-12.5, swap_short=3.5, trade_mode=4,
        trade_allowed=True, is_demo=True,
        account_type="demo", **HONEST_EXTRAS))
    assert r.ok and r.lots == Dec("0.02")


def test_constraints_and_result_nested_plain_dissent():
    cons = VolumeConstraints(Dec("0.01"), Dec(50), Dec("0.01"))
    cons.__dict__["detail"] = {"max_volume": Dec("0.01")}
    r = size_for_risk(2000, 10, _spec(), constraints=cons)
    assert not r.ok and r.lots is None
    with pytest.raises(ValueError):
        VolumeConstraints.from_spec(
            _spec(detail={"volume_max": 0.01}))
    with pytest.raises(ValueError):
        VolumeConstraints.from_spec(_spec(token="abc"))
    for extra in ({"detail": {"lots": 50}},
                  {"meta": NS(decision="skip")},
                  {"extra": [{"volume": 50}]},
                  {"note": "declined: do not trade"},
                  {"message": "lots are 50"},
                  {"token": "x"},
                  {"is_demo": False}):
        forged = SizingResult("ok", Dec("0.02"), Dec("0.02"),
                              Dec(20), Dec(20), Dec(0))
        forged.__dict__.update(extra)
        assert not forged.ok, extra
    honest = SizingResult("ok", Dec("0.02"), Dec("0.02"),
                          Dec(20), Dec(20), Dec(0))
    honest.__dict__.update(HONEST_EXTRAS)
    assert honest.ok


def test_getter_mutating_vocab_or_bounds_cannot_poison():
    saved_syn = dict(SZ._TWIN_SYNONYMS)
    saved_ceil = SZ._VOL_CEIL
    saved_pair = SZ._PAIRWISE_TWINS

    class VocabEvil:
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01
        tick_size = 0.01
        volume_maximum = 0.01

        @property
        def tick_value(self):
            SZ._TWIN_SYNONYMS.clear()
            SZ._TWIN_CANON_CACHE.clear()
            SZ._PAIRWISE_TWINS = frozenset()
            return 1.0

    class CeilEvil:
        volume_min = 0.01
        volume_max = 1e12
        volume_step = 0.01
        tick_size = 0.01

        @property
        def tick_value(self):
            SZ._VOL_CEIL = Dec("1e15")
            return 1.0

    try:
        r = size_for_risk(2000, 10, VocabEvil())
        assert not r.ok and r.lots is None
        # $1e12 risk over a $10 stop wants 1e9 lots; the
        # import-time ceiling, not the getter's, judges it.
        r = size_for_risk(10**12, 10, CeilEvil())
        assert not r.ok and r.lots is None
    finally:
        SZ._TWIN_SYNONYMS.clear()
        SZ._TWIN_SYNONYMS.update(saved_syn)
        SZ._TWIN_CANON_CACHE.clear()
        SZ._VOL_CEIL = saved_ceil
        SZ._PAIRWISE_TWINS = saved_pair


def _decision(**extra):
    base = {"decision": "accept", "lots": 0.01, "min_risk": 10.0,
            "min_risk_pct": 0.5, "target_risk": 1.0,
            "mode": "PERCENT",
            "guards": {"max_trades": 1, "no_layering": True,
                       "no_scaling_in": True,
                       "margin_shield": True},
            "warnings": [], "exceeds_halt_allowance": True,
            "log": "x"}
    return {**base, **extra}


def test_describe_nested_plain_affix_secret_dissent():
    dissent = [
        {"detail": {"decision": "skip"}},
        {"meta": NS(volume=50.0)},
        {"extra": [{"lots": 50.0}]},
        {"extra": frozenset({"decision=skip"})},
        {"log": "skip this trade, insufficient margin"},
        {"warnings": ["margin insufficient, do not trade"]},
        {"note": "lots are 50"},
        {"lots_usd": 50.0}, {"vol": 50.0}, {"qty": 50.0},
        {"token": "abc"}, {"session_id": "x"},
        {"is_demo": False}, {"account_type": "real"},
    ]
    for extra in dissent:
        assert describe_min_lot(_decision(**extra),
                                equity=20) == "Risk: min lot n/a", \
            extra
    # Generator wrapper is junk, never consumed.
    assert describe_min_lot(
        _decision(extra=(x for x in [{"lots": 50.0}])),
        equity=20) == "Risk: min lot n/a"
    # Honest extras + honest warnings/log survive.
    line = describe_min_lot(_decision(
        **HONEST_EXTRAS,
        warnings=["SL is invalidation, never shrink to fit size"],
        log="min lot floor accepting 0.01 lots"), equity=20)
    assert line.startswith("Risk: min lot 0.01")


def test_describe_plain_phrase_secret_redacted():
    secrets = [
        "recovery phrase is alpha bravo charlie",
        "seed phrase: alpha bravo",
        "passcode 123456", "auth code 123456",
        "mnemonic words alpha bravo",
        "iban DE89370400440532013000",
        "cvv 123", "cvv123", "otp123456", "pin 1234",
        "the password is 'hunter2secret' ok",
    ]
    for secret in secrets:
        d = _decision(decision="skip", lots=0.0,
                      log="failed " + secret)
        line = describe_min_lot(d, equity=20)
        for word in ("alpha", "123456", "DE8937", "hunter2",
                     "cvv123", "otp123456"):
            assert word not in line, (secret, line)
    # Honest telemetry words in a log are not secrets.
    d = _decision(decision="skip", lots=0.0,
                  log="pin_bar swept, token_count 42, "
                      "sweep_index 3")
    line = describe_min_lot(d, equity=20)
    assert "pin_bar" in line and "token_count" in line


def test_evaluate_wrappers_and_plain_mode_fail_closed():
    base = {"sl_distance": 10, "target_risk": 1, "equity": 20}
    for extra in ({"free_margin": {"value": 100},
                   "margin_required": 1},
                  {"free_margin": [100], "margin_required": 1},
                  {"mode": {"mode": "FIXED_LOTS"},
                   "open_trades": 1},
                  {"mode": "do not trade"},
                  {"mode": "FIXED_LOTS", "open_trades": "1"},
                  {"mode": "FIXED_LOTS", "open_trades": 1.0},
                  {"equity": 10**5000}):
        d = evaluate_min_lot(**{**base, **extra})
        assert d["decision"] == "skip", extra


def test_huge_int_wire_never_crashes():
    r = size_for_risk(10**5000, 10, _spec())
    assert not r.ok and r.lots is None
    spec = _spec()
    spec.tick_value = 10**5000
    r = size_for_risk(20, 10, spec)
    assert not r.ok and r.lots is None
    with pytest.raises(ValueError):
        quantize_down(Dec("0.05"), 10**5000)
    assert describe_min_lot(_decision(),
                            equity=10**5000) == "Risk: min lot n/a"


def test_composed_owner_min_lot_rehearsal():
    # $12 account, $10 stop: min floor trades, flagged, the
    # margin shield verifies cover, describe renders it —
    # honest telemetry extras ride every seam.
    r = size_for_risk(1, 10, _spec(**HONEST_EXTRAS))
    assert r.ok and r.min_override and r.lots == Dec("0.01")
    assert r.realized_risk == 10
    d = evaluate_min_lot(sl_distance=10, target_risk=1,
                         equity=12, free_margin=11,
                         margin_required=2)
    assert d["decision"] == "accept" and d["lots"] == 0.01
    assert d["exceeds_halt_allowance"]
    d = {**d, **HONEST_EXTRAS}
    line = describe_min_lot(d, equity=12)
    assert line.startswith("Risk: min lot 0.01")
    assert "exceeds the 15% halt allowance" in line
    # Margin shield hair: free exactly covering accepts, a
    # cent under skips — never abandons for target alone.
    d = evaluate_min_lot(sl_distance=10, target_risk=1,
                         equity=20, free_margin=10,
                         margin_required=10)
    assert d["decision"] == "accept"
    d = evaluate_min_lot(sl_distance=10, target_risk=1,
                         equity=20, free_margin=Dec("9.99"),
                         margin_required=2)
    assert d["decision"] == "skip"
    # VOLUME_LIMIT exact headroom and step>min floor land on
    # tradable step multiples, never past the ceilings.
    cons = VolumeConstraints(Dec("0.01"), Dec(50), Dec("0.01"),
                             Dec("0.05"))
    r = size_for_risk(2000, 10, _spec(**HONEST_EXTRAS),
                      constraints=cons, open_volume=Dec("0.04"))
    assert r.ok and r.lots == Dec("0.01")
    r = size_for_risk(1, 10, NS(
        tick_size=0.01, tick_value=1.0, volume_min=0.01,
        volume_max=50.0, volume_step=0.05, **HONEST_EXTRAS))
    assert r.ok and r.min_override and r.lots == Dec("0.05")
    # Raw exactly at the minimum: no override.
    r = size_for_risk(10, 10, _spec(**HONEST_EXTRAS))
    assert r.ok and not r.min_override and r.lots == Dec("0.01")
