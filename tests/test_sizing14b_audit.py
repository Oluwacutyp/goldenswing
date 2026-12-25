"""Sizing14b lane audit (risk / entry gates / margin).

NEW shapes past sizing13: enclosed-alphanumeric twins
(negative-circled / negative-squared / regional / parenthesized)
in risk state, entry-gate config/session/fingerprint identity;
base85 (full alphabet) / UTF-7 / punycode dissent and secret
tokens; container/generator TOCTOU flipping kill-switch, state
file, leverage and free margin mid-check; Fraction/Decimal hairs
at margin, free-margin and drawdown boundaries with exactly-on
honest shapes passing; credit/bonus free>equity policy unchanged
(forged credit mints no margin); the $12 fixed-lot shield and
honest minimum-lot margin unchanged.
"""
from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import entry_gates as eg
from goldenswing.execution.executor import AccountState, OrderRequest
from goldenswing.execution.exness_paper import ExnessPaperExecutor, margin_required
from goldenswing.execution.risk import (
    RiskGuards,
    _clean_display,
    gold_spec,
    size_position,
)

ASIA_NOW = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)


def _primed(tmp_path, extra=None):
    path = tmp_path / "state.json"
    kill = tmp_path / "kill"
    guard = RiskGuards(path, kill_switch_path=kill)
    assert guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=0, equity=100).allowed
    if extra:
        state = json.loads(path.read_text())
        state.update(extra)
        path.write_text(json.dumps(state))
        guard = RiskGuards(path, kill_switch_path=kill)
    return guard, path, kill


def _check(guard, **kw):
    args = {"balance": 100, "open_risk_money": 0,
            "new_risk_money": 1, "open_count": 0,
            "equity": 100}
    args.update(kw)
    return guard.check_new_trade(**args)


# ---------------------------------------------------------- enclosed
@pytest.mark.parametrize("key", [
    "🅗🅐🅛🅣🅔🅓",          # negative circled
    "🅷🅰🅻🆃🅴🅳",          # negative squared
    "🇭🇦🇱🇹🇪🇩",          # regional indicators
    "⒣⒜⒧⒯⒠⒟",          # parenthesized small
    "🄷🄰🄻🅃🄴🄳",          # squared + negative squared mix
])
def test_enclosed_halted_twin_in_state_fails_closed(tmp_path, key):
    guard, _, _ = _primed(tmp_path, {key: True})
    assert guard.halted


@pytest.mark.parametrize("twin", [
    "🅐🅢🅘🅐", "🅰🆂🅸🅰", "🇦🇸🇮🇦", "⒜⒮⒤⒜",
])
def test_enclosed_session_twin_minimum_governs(twin):
    # A tighter enclosed twin beside the exact session key is
    # one session in two spellings: the minimum governs.
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, twin: 0.1}) == 0.1


def test_enclosed_config_twin_is_unreadable_cap():
    class Cfg:
        pass
    cfg = Cfg()
    cfg.max_daily_trades = 0
    setattr(cfg, "🅜🅐🅧_daily_trades", 1)
    assert eg.EntryGate(cfg).cfg.max_daily_trades == 1


@pytest.mark.parametrize("fp", ["🅗🅞🅣_scalp", "🇭🇴🇹_scalp",
                                "⒣⒪⒯_scalp"])
def test_enclosed_fingerprint_twin_dedupes(fp):
    gate = eg.EntryGate(eg.EntryGateConfig())
    now = 1766700000.0
    gate.record_open(now, "hot_scalp", trigger_key="trig1")
    assert gate.check_new_entry(
        now + 10, fp, trigger_key="trig1") == (False, "duplicate")


def test_enclosed_playbook_fingerprint_twin():
    plain = eg.signal_fingerprint("hot_scalp", 1, 4000.0, 3990.0)
    twin = eg.signal_fingerprint("🅗🅞🅣_scalp", 1, 4000.0, 3990.0)
    assert twin == plain


# ---------------------------------------------- base85/UTF-7/punycode
@pytest.mark.parametrize("extra", [
    {"+AGgAYQBsAHQAZQBk-": True},                    # UTF-7 halted
    {"xn--hlted-rqa": True},                         # punycode hàlted
    {"note": "+AHQAcgBhAGQAaQBuAGcAIABzAHQAbwBwAHAAZQBk-"},
    {"mode": "+AGwAaQB2AGU-"},                       # UTF-7 live
    {"mode": "xn--lve-nma"},                         # punycode lìve
    {base64.b85encode(b"consecutive_losses").decode(): 6},
    {base64.a85encode(b"consecutive_losses").decode(): 6},
])
def test_encoded_dissent_in_state_fails_closed(tmp_path, extra):
    guard, _, _ = _primed(tmp_path, extra)
    assert guard.halted, extra


@pytest.mark.parametrize("extra", [
    {"paused": "+AGYAYQBsAHMAZQ-"},   # UTF-7 false: honest off
    {"demo": "+AHQAcgB1AGU-"},        # UTF-7 true: honest demo
    {"note": "hello"},
    {"credit": 100000, "bonus": 5000},  # credit mints nothing here
])
def test_encoded_honest_claims_stay_open(tmp_path, extra):
    guard, _, _ = _primed(tmp_path, extra)
    assert not guard.halted, extra


@pytest.mark.parametrize("twin", [
    base64.b85encode(b"asia").decode(),
    base64.a85encode(b"asia").decode(),
    "+AGEAcwBpAGE-",                  # UTF-7 asia
    "xn--asia-",                      # punycode-shaped asia
])
def test_encoded_session_twin_minimum_governs(twin):
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, twin: 0.1}) == 0.1


def test_encoded_config_twin_is_unreadable_cap():
    class Cfg:
        pass
    cfg = Cfg()
    setattr(cfg, "+AG0AYQB4AF8AZABhAGkAbAB5AF8AdAByAGEAZABlAHM-", 1)
    assert eg.EntryGate(cfg).cfg.max_daily_trades == 1


# ---------------------------------------------------------- secrets
@pytest.mark.parametrize("token", [
    base64.b64encode(b"api_key=secret123").decode(),
    base64.b32encode(b"api_key=secret123").decode(),
    base64.b85encode(b"api_key=supersecretvalue").decode(),
    base64.a85encode(b"api_key=supersecretvalue").decode(),
    "+AGEAcABpAF8AawBlAHkAPQBzAHUAcABlAHIAcwBlAGMAcgBlAHQ-",
    "api_k+AOk-y=supersecretvalue",
])
def test_encoded_secret_token_redacts(token):
    cleaned = _clean_display("note " + token)
    assert token not in cleaned
    assert "<redacted>" in cleaned


def test_encoded_secret_spec_name_not_in_refusal():
    token = base64.b85encode(b"api_key=supersecretvalue").decode()
    spec = replace(gold_spec(), name=token, tick_value=0.0)
    result = size_position(balance=100, risk_pct=0.01, entry=4000,
                           stop=3990, spec=spec)
    assert result.lots == 0
    assert token not in result.reason


def test_honest_long_words_survive_cleaning():
    text = "session_opening_breakout consecutive drawdown fencing_token"
    assert _clean_display(text) == text


# ---------------------------------------------------------- TOCTOU
def test_generator_count_creating_kill_switch_refuses(tmp_path):
    guard, _, kill = _primed(tmp_path)

    def gen():
        kill.write_text("stop")
        yield 0

    assert not _check(guard, open_count=gen()).allowed


def test_generator_count_rewriting_halted_state_refuses(tmp_path):
    guard, path, _ = _primed(tmp_path)

    def gen():
        state = json.loads(path.read_text())
        state["halted"] = True
        state["halt_reason"] = "external halt"
        state["halt_causes"] = ["consecutive_losses"]
        state["consecutive_losses"] = 6
        path.write_text(json.dumps(state))
        yield 0

    assert not _check(guard, open_count=gen()).allowed
    assert guard.halted
    assert json.loads(path.read_text())["halted"] is True


def test_generator_equity_rewriting_state_never_allows(tmp_path):
    guard, _, kill = _primed(tmp_path)

    def gen():
        kill.write_text("stop")
        yield Fraction(100)

    # Dressed/generator equity never allows (pinned asymmetry),
    # and the kill switch it planted governs the next check.
    assert not _check(guard, equity=gen()).allowed
    assert not _check(guard).allowed


def test_container_count_honest_still_allows(tmp_path):
    guard, _, _ = _primed(tmp_path)
    assert _check(guard, open_count=[0]).allowed
    assert _check(guard, open_count=(0,)).allowed


def _order(**kw):
    args = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "entry_ref": 4000, "stop_loss": 3990,
            "take_profit": 4020}
    args.update(kw)
    return OrderRequest(**args)


def test_tracked_descriptor_flipping_leverage_refuses():
    ex = ExnessPaperExecutor(balance=12)

    class Pos:
        volume = 0.05
        direction = 1

        @property
        def entry_price(self):
            ex._leverage = float("inf")
            return 4000

    ex._tracked = {1: Pos()}
    # Used margin honest: 0.05 lots at 4000/2000 = $10, free $2,
    # new margin $2 + spread $0.20 does not fit.
    assert not ex.place_order(_order()).ok


def test_tracked_descriptor_flipping_leverage_poisons_free():
    ex = ExnessPaperExecutor(balance=12)

    class Pos:
        volume = 0.05
        direction = 1

        @property
        def entry_price(self):
            ex._leverage = float("inf")
            return 4000

    ex._tracked = {1: Pos()}
    assert ex.account_state().free_margin <= 0


def test_pending_generator_reserve_still_refuses():
    ex = ExnessPaperExecutor(balance=12)
    ex._pending_orders = (x for x in [(99, _order(volume=0.05))])
    assert not ex.place_order(_order()).ok


# ------------------------------------------- Fraction hairs / bounds
def test_margin_fraction_hairs_and_exactly_on():
    assert margin_required(Fraction(4000), 1, 2000) == 2.0
    assert margin_required(
        Fraction(4000) + Fraction(1, 10 ** 15), 1, 2000) > 2.0
    assert margin_required(
        4000, 1, Fraction(2000) - Fraction(1, 10 ** 12)) > 2.0
    assert margin_required(4000, 1, Decimal("1e400")) == \
        pytest.approx(4000 / 100000)


def test_exactly_on_margin_plus_spread_passes_hair_below_refuses():
    ex = ExnessPaperExecutor(balance=2.20)
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=2.19)
    assert not ex.place_order(_order()).ok


def test_fraction_volume_and_entry_min_lot_passes():
    ex = ExnessPaperExecutor(balance=12)
    assert ex.place_order(
        _order(volume=Fraction(1, 100),
               entry_ref=Fraction(4000))).ok


def test_12_dollar_fixed_lot_shield_unchanged():
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    result = ex.place_order(_order())
    assert not result.ok
    assert "insufficient margin" in result.message


def test_dressed_equity_hair_above_drawdown_no_latch(tmp_path):
    guard, _, _ = _primed(tmp_path)
    result = _check(
        guard, equity=Fraction(85) + Fraction(1, 10 ** 18))
    assert not result.allowed  # dress never allows
    assert not guard.halted    # but no breach fact, no latch


def test_dressed_equity_hair_below_drawdown_latches(tmp_path):
    guard, _, _ = _primed(tmp_path)
    assert not _check(
        guard, equity=Fraction(85) - Fraction(1, 10 ** 18)).allowed
    assert guard.halted


def test_dressed_equity_exactly_on_drawdown_latches(tmp_path):
    guard, _, _ = _primed(tmp_path)
    assert not _check(guard, equity=Fraction(85)).allowed
    assert guard.halted


def test_plain_equity_hair_above_drawdown_passes(tmp_path):
    import math
    guard, _, _ = _primed(tmp_path)
    assert _check(guard, equity=math.nextafter(85.0, 100.0)).allowed
    assert not guard.halted


def test_exposure_exactly_on_cap_passes(tmp_path):
    guard, _, _ = _primed(tmp_path)
    assert _check(guard, open_risk_money=3.0,
                  new_risk_money=0.0).allowed
    assert not _check(guard, open_risk_money=3.01,
                      new_risk_money=0.0).allowed


def test_last_equity_string_hair_above_drawdown_stays_open(tmp_path):
    guard, _, _ = _primed(
        tmp_path, {"last_equity": "85.000000000000000001"})
    assert not guard.halted


def test_last_equity_string_hair_below_drawdown_fails_closed(tmp_path):
    guard, _, _ = _primed(
        tmp_path, {"last_equity": "84.999999999999999999"})
    assert guard.halted


# ------------------------------------------------- credit / free>eq
def test_free_above_equity_mints_no_margin():
    state = AccountState(balance=12, equity=12, free_margin=20)
    assert state.free_margin == 0.0
    state = AccountState(balance=12, equity=12, free_margin=12)
    assert state.free_margin == 12.0
    # Fraction hair past the cent tolerance is still corrupt.
    state = AccountState(
        balance=12, equity=12,
        free_margin=Fraction(1201, 100) + Fraction(1, 10 ** 18))
    assert state.free_margin == 0.0


def test_forged_credit_attr_mints_no_exness_margin():
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    ex.credit = 100000
    ex.bonus = 100000
    assert ex.account_state().free_margin <= ex.account_state().equity
    assert not ex.place_order(_order()).ok
