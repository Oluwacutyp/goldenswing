"""Sizing15b lane audit (risk / entry gates / margin).

NEW round15 shapes past sizing14b: chunked dissent with
_ . / : ; | separators, NATO alfa/whisky (separated and
concatenated) and braille phrase dress in risk state and
entry config/session/fingerprint identity; forged-authority
official/verified/genuine/actual composed with demo /
connected / healthy / ok (official_demo, genuine_connected
beside the exact claim) minting nothing; deque /
mappingproxy / ChainMap stored dissent in gate state,
session table, risk config and the Exness book; callback
(clock / on_fill) and descriptor dissent flipping caps or
leverage mid-check; bare pass/pwd secret dress in state and
display redacted while honest pass_rate / pwd_index /
pwd_changed_at survive; exact Decimal/Fraction hairs at
margin, free-margin, spread, leverage and drawdown
boundaries.  Credit/bonus policy, the $12 shield, honest
minimum-lot margin and registry 139 unchanged; no
threshold weakened.
"""
from __future__ import annotations

import base64
import json
from collections import ChainMap, deque
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest

from goldenswing.execution import entry_gates as eg
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import (
    ExnessPaperExecutor,
    margin_required,
)
from goldenswing.execution.playbook_registry import _BY_NAME
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    _clean_display,
    gold_spec,
    size_position,
)

ASIA_NOW = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)
NOW = 1766700000.0
_SECRET = "".join(("Zx9", "Qw8", "Er7", "Ty6"))  # noqa: FLY002
_BRAILLE = {
    c: chr(0x2800 + v) for c, v in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}


def _braille(text):
    return "".join(_BRAILLE.get(c, c) for c in text)


def _chunk(text, sep):
    return sep.join(text[i:i + 4]
                    for i in range(0, len(text), 4))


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


def _order(**kw):
    args = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "entry_ref": 4000, "stop_loss": 3990,
            "take_profit": 4020}
    args.update(kw)
    return OrderRequest(**args)


# ------------------------------------------- chunked / NATO / braille
@pytest.mark.parametrize("sep", ["_", ".", "/", ":", ";", "|"])
@pytest.mark.parametrize("enc", [
    base64.b64encode(b"halted").decode(),
    base64.b32encode(b"halted").decode(),
    b"halted".hex(),
])
def test_chunked_halted_key_in_state_fails_closed(tmp_path, sep, enc):
    guard, _, _ = _primed(tmp_path, {_chunk(enc, sep): True})
    assert guard.halted


@pytest.mark.parametrize("key", [
    "hotel_alfa_lima_tango_echo_delta",
    "hotel.alfa.lima.tango.echo.delta",
    "hotel/alfa/lima/tango/echo/delta",
    "hotel:alfa:lima:tango:echo:delta",
    "hotel;alfa;lima;tango;echo;delta",
    "hotel|alfa|lima|tango|echo|delta",
    "hotelalfalimatangoechodelta",
    "whisky_echo_echo_kilo",          # whisky = w: "week"
])
def test_nato_key_in_state_fails_closed(tmp_path, key):
    guard, _, _ = _primed(tmp_path, {key: True})
    assert guard.halted


@pytest.mark.parametrize("extra", [
    {"note": _braille("trading stopped")},
    {"note": _braille("halted")},
    {"note": "tango romeo alfa delta india november golf "
             "sierra tango oscar papa papa echo delta"},
    {"note": _chunk(
        base64.b64encode(b"trading stopped").decode(), "_")},
])
def test_braille_nato_chunked_phrase_value_fails_closed(
        tmp_path, extra):
    guard, _, _ = _primed(tmp_path, extra)
    assert guard.halted, extra


@pytest.mark.parametrize("sep", ["_", ".", "/", ":", ";", "|"])
def test_chunked_session_twin_minimum_governs(sep):
    twin = _chunk(base64.b64encode(b"asia").decode(), sep)
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, twin: 0.1}) == 0.1


@pytest.mark.parametrize("twin", [
    b"asia".hex(),
    "alfa sierra india alfa",
    "alfasierraindiaa" + "lfa",
    _braille("asia"),
])
def test_hex_nato_braille_session_twin_minimum_governs(twin):
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, twin: 0.1}) == 0.1


@pytest.mark.parametrize("attr", [
    "official_max_daily_trades",
    _chunk(base64.b64encode(b"max_daily_trades").decode(), "_"),
    "mike alfa xray daily trades",
    _braille("max_daily_trades"),
    "max.daily.trades", "max/daily/trades",
    "max:daily:trades", "max;daily;trades",
    "max|daily|trades",
])
def test_dressed_entry_config_twin_is_unreadable_cap(attr):
    class Cfg:
        pass
    cfg = Cfg()
    cfg.max_daily_trades = 0
    setattr(cfg, attr, 1)
    assert eg.EntryGate(cfg).cfg.max_daily_trades == 1


@pytest.mark.parametrize("fp", [
    "hot.scalp", "hot/scalp", "hot:scalp", "hot;scalp",
    "hot|scalp", _braille("hot_scalp"),
    "hotel oscar tango scalp",
])
def test_dressed_fingerprint_twin_dedupes(fp):
    gate = eg.EntryGate(eg.EntryGateConfig())
    gate.record_open(NOW, "hot_scalp", trigger_key="trig1")
    assert gate.check_new_entry(
        NOW + 10, fp, trigger_key="trig1") == (False, "duplicate")


def test_dressed_playbook_fingerprint_twin():
    plain = eg.signal_fingerprint("hot_scalp", 1, 4000.0, 3990.0)
    for name in (_braille("hot_scalp"), "hotel oscar tango scalp",
                 "hot.scalp"):
        assert eg.signal_fingerprint(
            name, 1, 4000.0, 3990.0) == plain


# ------------------------------------------------- forged authority
@pytest.mark.parametrize("extra", [
    {"official_demo": False},
    {"demo": True, "official_demo": False},
    {"genuine_connected": False},
    {"connected": True, "genuine_connected": False},
    {"connected": False, "genuine_connected": True},
    {"connected": False},
    {"healthy": False},
    {"ok": False},
    {"verified_healthy": False},
    {"actual_ok": False},
    {"verified_paused": True},
    {"genuine_live": True},
    {"official_demo": "false"},
    {"connected": "false"},
    {"healthy": "no"},
])
def test_forged_authority_in_state_fails_closed(tmp_path, extra):
    guard, _, _ = _primed(tmp_path, extra)
    assert guard.halted, extra


@pytest.mark.parametrize("extra", [
    {"official_volume": 10},
    {"verified_session": 1},
    {"demo": True},
    {"connected": True},
    {"healthy": True},
    {"pass_rate": 0.95},
    {"pwd_index": 3},
    {"credit": 100000, "bonus": 5000},
])
def test_honest_authority_neighbours_stay_open(tmp_path, extra):
    guard, _, _ = _primed(tmp_path, extra)
    assert not guard.halted, extra


@pytest.mark.parametrize("auth", [
    "official_asia", "verified_asia", "genuine_asia",
    "actual_asia", "asia_official",
])
def test_authority_session_twin_minimum_governs(auth):
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, auth: 0.1}) == 0.1


def test_authority_fingerprint_twin_dedupes():
    gate = eg.EntryGate(eg.EntryGateConfig())
    gate.record_open(NOW, "hot_scalp", trigger_key="trig1")
    assert gate.check_new_entry(
        NOW + 10, "official_hot_scalp",
        trigger_key="trig1") == (False, "duplicate")
    plain = eg.signal_fingerprint("hot_scalp", 1, 4000.0, 3990.0)
    assert eg.signal_fingerprint(
        "official_hot_scalp", 1, 4000.0, 3990.0) == plain


def test_authority_mints_no_exness_margin():
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    ex.official_leverage = float("inf")
    ex.genuine_free_margin = 1000000
    ex.actual_balance = 1000000
    assert not ex.place_order(_order()).ok


def test_authority_tighter_leverage_binds_exness():
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.official_leverage = 2
    assert not ex.place_order(_order()).ok


def test_authority_demo_connected_dissent_refuses_exness():
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.official_demo = False
    ex.genuine_connected = False
    assert not ex.place_order(_order()).ok


# ------------------------------------------- containers / callbacks
def test_mappingproxy_risk_config_tighter_binds():
    cfg = RiskConfig(
        max_drawdown_pct=MappingProxyType({"value": 0.05}),
        max_positions=MappingProxyType({"value": 1}))
    assert cfg.sanitized().max_drawdown_pct == 0.05
    assert cfg.sanitized().max_positions == 1


def test_chainmap_conflicting_risk_config_tighter_binds():
    cfg = RiskConfig(max_drawdown_pct=ChainMap(
        {"value": 0.99}, {"value": 0.05}))
    assert cfg.sanitized().max_drawdown_pct == 0.05


def test_callback_risk_config_tighter_binds():
    cfg = RiskConfig(max_drawdown_pct=lambda: 0.05)
    assert cfg.sanitized().max_drawdown_pct == 0.05


def test_descriptor_authority_twin_risk_config_binds():
    class Cfg(RiskConfig):
        @property
        def official_max_positions(self):
            return 1
    assert Cfg().sanitized().max_positions == 1


def test_chunked_stored_twin_risk_config_binds():
    cfg = RiskConfig()
    setattr(cfg, _chunk(
        base64.b64encode(b"max_positions").decode(), "_"), 1)
    assert cfg.sanitized().max_positions == 1


@pytest.mark.parametrize("table", [
    MappingProxyType({"asia": 0.1}),
    ChainMap({"asia": 2.0}, {"asia": 0.1}),
    deque([("asia", 0.1)]),
    {"asia": lambda: 0.1},
])
def test_container_session_table_minimum_governs(table):
    assert eg.session_multiplier(ASIA_NOW, table) == 0.1


def test_descriptor_session_value_governs():
    class Desc:
        def __get__(self, obj, objtype=None):
            return 0.1
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": Desc()}) == 0.1


def test_descriptor_authority_entry_config_twin():
    class Cfg:
        max_daily_trades = 0

        @property
        def official_max_daily_trades(self):
            return 1
    assert eg.EntryGate(Cfg()).cfg.max_daily_trades == 1


@pytest.mark.parametrize("wrap", [
    lambda d: MappingProxyType(d),
    lambda d: ChainMap(d),
    lambda d: deque(d.items()),
])
def test_container_gate_state_never_refunds(wrap):
    gate = eg.EntryGate(eg.EntryGateConfig(max_daily_trades=1))
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")
    gate._day_counts = wrap(dict(gate._day_counts))
    assert gate.check_new_entry(
        NOW + 10, "other", trigger_key="t2") == (False, "cap_daily")
    gate = eg.EntryGate(eg.EntryGateConfig())
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")
    gate._fingerprints = wrap(dict(gate._fingerprints))
    assert gate.check_new_entry(
        NOW + 10, "hot_scalp",
        trigger_key="t1") == (False, "duplicate")


def test_clock_callback_flipping_gate_never_refunds():
    gate = eg.EntryGate(eg.EntryGateConfig(max_daily_trades=1))
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")

    def clock():
        gate.cfg = eg.EntryGateConfig(max_daily_trades=0)
        gate._day_counts.clear()
        gate._fingerprints.clear()
        return NOW

    gate._clock = clock
    assert gate.check_new_entry(
        NOW + 10, "hot_scalp",
        trigger_key="t1")[0] is False


@pytest.mark.parametrize("pending", [
    deque([(99, _order(volume=0.05))]),
    MappingProxyType({99: _order(volume=0.05)}),
    ChainMap({99: _order(volume=0.05)}),
])
def test_container_pending_reserve_refuses(pending):
    ex = ExnessPaperExecutor(balance=12)
    ex._pending_orders = pending
    assert not ex.place_order(_order()).ok


def test_container_pending_honest_small_reserve_passes():
    ex = ExnessPaperExecutor(balance=12)
    ex._pending_orders = MappingProxyType(
        {99: _order(volume=0.01, alert_id="pending-99")})
    assert ex.place_order(_order(alert_id="new-1")).ok


@pytest.mark.parametrize("wrap", [
    lambda d: MappingProxyType(d),
    lambda d: ChainMap(d),
    lambda d: deque(d.values()),
])
def test_container_tracked_used_margin_counts(wrap):
    class Pos:
        volume = 0.05
        direction = 1
        entry_price = 4000
    ex = ExnessPaperExecutor(balance=12)
    ex._tracked = wrap({1: Pos()})
    # Used $10 of $12: free $2 < margin $2 + spread $0.20.
    assert ex.account_state().free_margin == pytest.approx(2.0)
    assert not ex.place_order(_order()).ok


def test_on_fill_callback_flipping_leverage_never_mints():
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.on_fill = lambda *a: setattr(
        ex, "_leverage", float("inf"))
    ex._pending_orders = [
        (1, _order(volume=0.05)), (2, _order(volume=0.05))]
    events = ex.advance({
        "index": 1, "open": 4000, "high": 4010,
        "low": 3990, "close": 4005})
    fills = [e for e in events if e.get("kind") == "fill"]
    assert len(fills) == 1


# ------------------------------------------------------------ secrets
@pytest.mark.parametrize("text", [
    f"pass={_SECRET}", f"pass: {_SECRET}", f"pass {_SECRET}",
    f"pwd {_SECRET}", f"official_pass={_SECRET}",
    f"{_braille('pass')}={_SECRET}",
    f"papa alfa sierra sierra={_SECRET}",
    "note " + _chunk(base64.b64encode(
        f"pass={_SECRET}".encode()).decode(), "_"),
    "note " + _chunk(base64.b64encode(
        f"api_key={_SECRET}".encode()).decode(), ":"),
    "note " + _chunk(base64.b64encode(
        f"api_key={_SECRET}".encode()).decode(), ";"),
    "note " + _chunk(base64.b64encode(
        f"api_key={_SECRET}".encode()).decode(), "|"),
    "note " + _chunk(base64.b64encode(
        f"api_key={_SECRET}".encode()).decode(), "/"),
    "pass (chunked) " + _chunk(
        base64.b64encode(_SECRET.encode()).decode(), "_"),
])
def test_bare_pass_pwd_secret_dress_redacts(text):
    cleaned = _clean_display(text)
    assert _SECRET not in cleaned
    assert "<redacted>" in cleaned


@pytest.mark.parametrize("text", [
    "pass_rate=0.95", "pwd_index=3",
    "pwd_changed_at=2026-01-01", "pass_rate 0.95",
    "session_opening_breakout consecutive drawdown",
])
def test_honest_pass_pwd_telemetry_survives(text):
    assert _clean_display(text) == text


def test_pass_rate_secret_shaped_value_redacts():
    cleaned = _clean_display(f"pass_rate {_SECRET}9")
    assert _SECRET not in cleaned
    assert cleaned.startswith("pass_rate")


def test_bare_pass_secret_in_state_purges(tmp_path):
    guard, path, _ = _primed(tmp_path, {"pass": _SECRET})
    # Purged at load (or marked for the next save).
    assert guard._display_cleaned \
        or _SECRET not in path.read_text()
    guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=0, equity=100)
    assert _SECRET not in path.read_text()


def test_bare_pass_secret_spec_name_not_in_refusal():
    spec = replace(gold_spec(), name=f"pass={_SECRET}",
                   tick_value=0.0)
    result = size_position(balance=100, risk_pct=0.01, entry=4000,
                           stop=3990, spec=spec)
    assert result.lots == 0
    assert _SECRET not in result.reason


# ------------------------------------------------ exact hairs / bounds
def test_margin_decimal_fraction_hairs():
    assert margin_required(Decimal(4000), Decimal(1),
                           Decimal(2000)) == 2.0
    assert margin_required(
        Decimal("4000.0000000000000001"), 1, 2000) > 2.0
    assert margin_required(
        4000, 1, Decimal("1999.9999999999999999")) > 2.0
    assert margin_required(
        4000, Fraction(1) + Fraction(1, 10 ** 18), 2000) > 2.0


def test_exactly_on_free_margin_passes_hairs_refuse():
    ex = ExnessPaperExecutor(balance=Decimal("2.20"))
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(
        balance=Fraction(11, 5) - Fraction(1, 10 ** 18))
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(
        balance=Fraction(11, 5) + Fraction(1, 10 ** 18))
    assert ex.place_order(_order()).ok


def test_spread_and_leverage_hairs_refuse_at_boundary():
    ex = ExnessPaperExecutor(
        balance=Decimal("2.20"),
        spread_cost=Fraction(1, 5) + Fraction(1, 10 ** 18))
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(
        balance=Decimal("2.20"),
        leverage=Fraction(2000) - Fraction(1, 10 ** 15))
    assert not ex.place_order(_order()).ok


def test_drawdown_decimal_hair_below_latches_above_open(tmp_path):
    guard, _, _ = _primed(tmp_path)
    result = guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=0,
        equity=Decimal("85.000000000000000001"))
    assert not result.allowed  # dress never allows
    assert not guard.halted    # hair above: no breach fact
    guard, _, _ = _primed(tmp_path)
    assert not guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=0,
        equity=Decimal("84.999999999999999999")).allowed
    assert guard.halted


def test_peak_drawdown_hair_in_state(tmp_path):
    guard, _, _ = _primed(tmp_path, {
        "peak_drawdown_pct": 0.14999999999999997,
        "last_equity": None})
    assert not guard.halted
    guard, _, _ = _primed(tmp_path, {
        "peak_drawdown_pct": 0.15, "last_equity": None})
    assert guard.halted


# ------------------------------------------- unchanged honest policy
def test_12_dollar_shield_and_min_lot_unchanged():
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    result = ex.place_order(_order())
    assert not result.ok
    assert "insufficient margin" in result.message


def test_credit_bonus_policy_unchanged():
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.credit = 100000
    ex.bonus = 100000
    assert ex.account_state().free_margin <= 12.0
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    ex.credit = 100000
    ex.bonus = 100000
    assert not ex.place_order(_order()).ok


def test_registry_139_and_distinct_fingerprints():
    assert len(_BY_NAME) == 139
    prints = {
        eg.signal_fingerprint(name, 1, 4000.0, 3990.0)
        for name in _BY_NAME}
    assert len(prints) == 139
