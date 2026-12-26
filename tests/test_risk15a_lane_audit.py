"""Risk round15a audit (failing-first), beyond risk14a.

Halt/drawdown core, round15 shapes:
- Chunked encoded dissent: base64/hex/base32/base32hex
  split by _ . / : ; | as state keys, phrase values and
  halt causes; NATO alfa/whisky spellings (separated and
  concatenated) and separated braille naming the halt.
- Forged authority twins official_/verified_/genuine_/
  actual_ + connected/healthy/ok/filled/confirmed/demo
  beside halted=false, and authority recovery/clear
  claims: never mint, never clear; dissent is stricter.
  Honest neighbours (official_volume, verified_session,
  official_filled_count) stay open.
- Container stored dissent: deque/mappingproxy/ChainMap
  (incl. multi-value/conflicting) stating a breach, a
  tighter config limit, a loss or a cap count.
- Callback/descriptor tamper during check: class attrs,
  mutable module dicts and dataclass defaults poisoned
  mid-check must not outlive the segment.
- Bare pass/pwd secret dress with . | ; / separators
  redacted and purged; honest pass_rate=0.87 /
  pwd_index=3 preserved.
- Exact Fraction/Decimal hairs at the 15% trip and 10%
  recovery lines; dressed peak/realized state facts.
  Registry 139, thresholds unchanged, honest paths open.
"""
import base64
import json
import math
from collections import ChainMap, deque
from datetime import date
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest

from goldenswing.execution import risk as risk_mod
from goldenswing.execution.playbook_registry import _BY_NAME
from goldenswing.execution.risk import RiskConfig, RiskGuards, _clean_display

TODAY = date(2026, 12, 16)
SECRET = "".join(  # noqa: FLY002
    ["xK9", "fQ2", "mZ7", "pL4", "wR8", "tY3", "nB6", "qW5"])
_BRAILLE = {
    c: chr(0x2800 + v) for c, v in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
_SEPS = ["_", ".", "/", ":", ";", "|"]


def _raw(**over):
    raw = {"day": "2026-12-16", "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51", "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _g(tmp_path, raw=None, cfg=None, today_fn=None, kill=None,
       name="risk.json"):
    path = tmp_path / name
    if raw is not None:
        path.write_text(
            raw if isinstance(raw, str)
            else json.dumps(raw, ensure_ascii=False),
            encoding="utf-8")
    return RiskGuards(path, cfg, kill_switch_path=kill,
                      today_fn=today_fn or (lambda: TODAY)), path


def _check(g, balance=10_000.0, equity=None, **kw):
    kw.setdefault("open_risk_money", 0.0)
    kw.setdefault("new_risk_money", 10.0)
    kw.setdefault("open_count", 0)
    return g.check_new_trade(balance=balance, equity=equity, **kw)


def _latched(tmp_path, **kw):
    return _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0), **kw)


def _chunk(text, sep, width=3):
    return sep.join(
        text[i:i + width] for i in range(0, len(text), width))


_ENCODERS = {
    "b64": lambda t: base64.b64encode(t.encode()).decode(),
    "hex": lambda t: t.encode().hex(),
    "b32": lambda t: base64.b32encode(t.encode()).decode(),
    "b32hex": lambda t: base64.b32hexencode(
        t.encode()).decode(),
}


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text if c != " ")


# ------------------------------------- chunked encoded dissent
@pytest.mark.parametrize("enc", sorted(_ENCODERS))
@pytest.mark.parametrize("sep", _SEPS)
def test_chunked_encoded_key_halts(tmp_path, enc, sep):
    key = _chunk(_ENCODERS[enc]("halted"), sep)
    g, _ = _g(tmp_path, _raw(**{key: True}))
    assert g.halted
    assert not _check(g).allowed


@pytest.mark.parametrize("enc", sorted(_ENCODERS))
@pytest.mark.parametrize("sep", _SEPS)
def test_chunked_encoded_phrase_halts(tmp_path, enc, sep):
    note = _chunk(_ENCODERS[enc]("halted for drawdown"),
                  sep, width=4)
    g, _ = _g(tmp_path, _raw(note=note))
    assert g.halted


@pytest.mark.parametrize("enc", sorted(_ENCODERS))
def test_encoded_halt_cause_recovers(tmp_path, enc):
    cause = _chunk(_ENCODERS[enc]("drawdown"), "_", width=4)
    g, _ = _g(tmp_path, _raw(
        halted=True, halt_causes=[cause],
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0))
    assert g.halted
    assert g.state["halt_causes"] == ["drawdown"]
    assert g.note_equity(9_500.0, balance=9_500.0) is True
    assert not g.halted


def test_chunked_honest_key_stays_open(tmp_path):
    key = _chunk(base64.b32hexencode(b"session").decode(), "_")
    g, _ = _g(tmp_path, _raw(**{key: "london"}))
    assert not g.halted
    assert _check(g).allowed


# ------------------------------------------- NATO / braille dress
@pytest.mark.parametrize("extra", [
    {"hotel alfa lima tango echo delta": True},
    {"hotel_alfa_lima_tango_echo_delta": True},
    {"hotel.alfa.lima.tango.echo.delta": True},
    {"hotel/alfa/lima/tango/echo/delta": True},
    {"delta romeo alfa whisky delta oscar whisky november":
     0.20},
    {"delta_romeo_alfa_whisky_delta_oscar_whisky_november":
     "20%"},
    {"note": "tango romeo alfa delta india november golf "
     "sierra tango oscar papa papa echo delta"},
    {"note": "tango_romeo_alfa_delta_india_november_golf_"
     "sierra_tango_oscar_papa_papa_echo_delta"},
    {"note": "maxdrawdownbreached"},
])
def test_nato_alfa_whisky_dissent_halts(tmp_path, extra):
    g, _ = _g(tmp_path, _raw(**extra))
    assert g.halted
    assert not _check(g).allowed


@pytest.mark.parametrize("sep", _SEPS + [" ", "-"])
def test_separated_braille_dissent_halts(tmp_path, sep):
    g, _ = _g(tmp_path, _raw(**{_braille("halted", sep): True}))
    assert g.halted
    g2, _ = _g(tmp_path,
               _raw(note=_braille("tradingstopped", sep)),
               name="risk2.json")
    assert g2.halted


def test_braille_honest_stays_open(tmp_path):
    g, _ = _g(tmp_path, _raw(**{_braille("session", "_"):
                                "london"}))
    assert not g.halted
    assert _check(g).allowed


# --------------------------------------- forged authority twins
@pytest.mark.parametrize("prefix", [
    "official", "verified", "genuine", "actual"])
@pytest.mark.parametrize("stem", [
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "recovered", "clear", "cleared", "recovery"])
@pytest.mark.parametrize("value", [True, False])
def test_authority_twin_never_mints(tmp_path, prefix, stem,
                                    value):
    g, _ = _g(tmp_path, _raw(**{f"{prefix}_{stem}": value}))
    assert g.halted
    assert not _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"official_volume": 123},
    {"verified_session": "london"},
    {"official_filled_count": 3},
    {"genuine_asia": True},
    {"recovered": True},
    {"filled_count": 3},
    {"confirmed_count": 2},
])
def test_authority_honest_neighbours_open(tmp_path, extra):
    g, _ = _g(tmp_path, _raw(**extra))
    assert not g.halted
    assert _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"official_recovered": True},
    {"verified_clear": True},
    {"note": "officially recovered"},
    {"note": "verified clear to trade"},
])
def test_authority_recovery_never_clears_latched(tmp_path,
                                                 extra):
    raw = _raw(halted=True, halt_causes=["drawdown"],
               halt_reason="daily drawdown hit",
               peak_drawdown_pct=0.20, last_equity=8_000.0)
    raw.update(extra)
    g, _ = _g(tmp_path, raw)
    assert g.halted
    assert not _check(g, balance=8_800.0, equity=8_800.0).allowed
    assert g.halted


def test_authority_recovery_beside_peak_breach_halts(tmp_path):
    g, _ = _g(tmp_path, _raw(
        official_recovered=True, peak_drawdown_pct=0.20,
        last_equity=8_800.0))
    assert g.halted
    assert not _check(g, balance=8_800.0, equity=8_800.0).allowed


# -------------------------------------- container stored dissent
@pytest.mark.parametrize("equity", [
    deque([9_500.0, 8_000.0]),
    deque([8_000.0, 9_500.0]),
    MappingProxyType({"equity": 9_500.0, "balance": 8_000.0}),
    ChainMap({"equity": 9_500.0}, {"equity": 8_000.0}),
    ChainMap({"equity": 8_000.0}, {"equity": 9_500.0}),
    [9_500.0, 8_000.0],
])
def test_container_conflict_breach_latches(tmp_path, equity):
    g, _ = _g(tmp_path, _raw())
    assert g.note_equity(equity, balance=10_000.0) is False
    assert g.halted


def test_container_honest_multi_never_latches_or_clears(
        tmp_path):
    g, _ = _g(tmp_path, _raw())
    assert g.note_equity(deque([9_500.0, 9_600.0]),
                         balance=10_000.0) is False
    assert not g.halted
    g2, _ = _latched(tmp_path, name="risk2.json")
    assert g2.note_equity(
        ChainMap({"equity": 9_500.0}, {"equity": 9_600.0}),
        balance=9_500.0) is False
    assert g2.halted


def test_container_check_and_outcome_breach_latch(tmp_path):
    g, _ = _g(tmp_path, _raw())
    assert not _check(
        g, equity=deque([9_500.0, 8_000.0])).allowed
    assert g.halted
    g2, _ = _g(tmp_path, _raw(), name="risk2.json")
    g2.record_outcome(
        -10.0, 10_000.0,
        equity=ChainMap({"equity": 9_500.0},
                        {"equity": 8_000.0}))
    assert g2.halted


def test_container_loss_counts_toward_streak(tmp_path):
    g, _ = _g(tmp_path, _raw())
    for _ in range(6):
        g.record_outcome(deque([-10.0, 10.0]), 9_900.0,
                         equity=9_900.0)
    assert g.state["consecutive_losses"] == 6
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]


@pytest.mark.parametrize("cfg,field,want", [
    (RiskConfig(max_drawdown_pct=deque([0.99, 0.05])),
     "max_drawdown_pct", 0.05),
    (RiskConfig(max_drawdown_pct=deque([0.05, 0.99])),
     "max_drawdown_pct", 0.05),
    (RiskConfig(max_positions=deque([3, 1])),
     "max_positions", 1),
    (RiskConfig(max_consecutive_losses=deque([6, 2])),
     "max_consecutive_losses", 2),
    (RiskConfig(max_positions=MappingProxyType(
        {"count": 3, "positions": 1})),
     "max_positions", 1),
    (RiskConfig(max_drawdown_pct=ChainMap(
        {"value": 0.99}, {"value": 0.05})),
     "max_drawdown_pct", 0.05),
    # Looser container dress never weakens the calibrated cap.
    (RiskConfig(max_drawdown_pct=deque([0.99])),
     "max_drawdown_pct", 0.15),
    (RiskConfig(max_positions=deque([100])),
     "max_positions", 3),
])
def test_container_config_tighter_binds(cfg, field, want):
    assert getattr(cfg, field) == want


def test_container_count_cap_refuses(tmp_path):
    g, _ = _g(tmp_path, _raw())
    assert not _check(g, open_count=deque([2, 3])).allowed
    assert not _check(
        g, open_count=ChainMap({"count": 2},
                               {"count": 3})).allowed
    assert _check(g, open_count=MappingProxyType(
        {"count": 2})).allowed


# --------------------------- callback/descriptor tamper in check
def _count_gen(mut):
    def gen():
        mut()
        yield 0
    return gen()


def test_callback_class_tamper_restored(tmp_path):
    g, _ = _latched(tmp_path)
    orig_reason = RiskGuards._drawdown_reason
    orig_halted = RiskGuards.halted
    orig_sanitized = RiskConfig.sanitized
    orig_defaults = RiskConfig.__init__.__defaults__

    def mut():
        RiskGuards._drawdown_reason = lambda self, b: ""
        RiskGuards.halted = property(lambda self: False)
        RiskConfig.sanitized = lambda self: RiskConfig(
            0.99, 100, 100, 0.99, False)
        RiskConfig.__init__.__defaults__ = (
            0.99, 100, 100, 0.99, False)

    try:
        decision = _check(g, balance=8_800.0, equity=8_800.0,
                          open_count=_count_gen(mut))
        assert not decision.allowed
        assert g.halted
        assert RiskGuards._drawdown_reason is orig_reason
        assert RiskGuards.halted is orig_halted
        assert RiskConfig.sanitized is orig_sanitized
        assert RiskConfig.__init__.__defaults__ \
            == orig_defaults
        assert RiskConfig().max_drawdown_pct == 0.15
        assert g._cfg().max_positions == 3
    finally:
        RiskGuards._drawdown_reason = orig_reason
        RiskGuards.halted = orig_halted
        RiskConfig.sanitized = orig_sanitized
        RiskConfig.__init__.__defaults__ = orig_defaults


def test_callback_mutable_globals_restored(tmp_path):
    g, _ = _latched(tmp_path)
    sizes = (len(risk_mod._HOMOGLYPHS),
             len(risk_mod._WORD_NUMS),
             len(risk_mod._ROT13))

    def mut():
        risk_mod._HOMOGLYPHS.clear()
        risk_mod._WORD_NUMS.clear()
        risk_mod._ROT13.clear()
        risk_mod._ATBASH.clear()

    decision = _check(g, balance=8_800.0, equity=8_800.0,
                      open_count=_count_gen(mut))
    assert not decision.allowed
    assert g.halted
    assert (len(risk_mod._HOMOGLYPHS),
            len(risk_mod._WORD_NUMS),
            len(risk_mod._ROT13)) == sizes


def test_descriptor_tamper_restored(tmp_path):
    holder = {}
    orig_plain = risk_mod._plain_num

    class Wrap:
        @property
        def equity(self):
            g = holder["g"]
            g._state.update(halted=False, halt_causes=[])
            RiskGuards.halted = property(lambda self: False)
            risk_mod._HOMOGLYPHS.clear()
            return 9_500.0

    g, _ = _latched(tmp_path)
    holder["g"] = g
    orig_halted = RiskGuards.halted
    size = len(risk_mod._HOMOGLYPHS)
    try:
        assert g.note_equity(Wrap(), balance=9_500.0) is False
        assert g.halted
        assert RiskGuards.halted is orig_halted
        assert len(risk_mod._HOMOGLYPHS) == size
    finally:
        RiskGuards.halted = orig_halted
        risk_mod._plain_num = orig_plain


def test_callable_equity_tamper_restored(tmp_path):
    g, path = _latched(tmp_path)

    def call():
        g._state.update(halted=False, halt_causes=[])
        path.write_text(json.dumps(_raw()))
        return 9_500.0

    assert not _check(g, balance=9_500.0,
                      equity=call).allowed
    assert g.halted


# ------------------------------------------ bare pass/pwd dress
@pytest.mark.parametrize("text", [
    f"pass.{SECRET}", f"pwd|{SECRET}", f"pass;{SECRET}",
    f"pass/{SECRET}", f"pwd.{SECRET}", f"pass|{SECRET}",
    f"note pass.{SECRET} end", f"pass_rate={SECRET}",
    f"pwd_index={SECRET}",
])
def test_bare_pass_pwd_secret_redacted(text):
    assert SECRET not in _clean_display(text)


@pytest.mark.parametrize("text", [
    "pass_rate=0.87", "pwd_index=3", "pass_rate: 0.87",
    "pwd_index: 3", "pass/fail", "pwd_changed_at=2026-12-16",
])
def test_honest_pass_pwd_telemetry_preserved(text):
    assert _clean_display(text) == text


def test_pass_secret_in_state_purged(tmp_path):
    g, path = _g(tmp_path, _raw(
        note=f"entries are blocked pass.{SECRET}"))
    assert g.halted
    assert SECRET not in path.read_text()
    assert SECRET not in g.halt_detail()
    g2, path2 = _g(tmp_path, _raw(note=f"pwd|{SECRET}"),
                   name="risk2.json")
    _check(g2)
    assert SECRET not in path2.read_text()


# ------------------------------------- exact hairs, dressed facts
@pytest.mark.parametrize("equity,latched", [
    (Fraction(8_500) + Fraction(1, 10 ** 60), False),
    (Fraction(8_500) - Fraction(1, 10 ** 60), True),
    (Decimal("8500." + "0" * 89 + "1"), False),
    (Decimal("8499." + "9" * 90), True),
])
def test_exact_hair_at_trip_line(tmp_path, equity, latched):
    g, _ = _g(tmp_path, _raw())
    g.note_equity(equity, balance=10_000.0)
    assert g.halted is latched


def test_exact_hairs_recovery_line(tmp_path):
    g, _ = _latched(tmp_path)
    # Exactly 10% holds; a plain hair inside clears.
    assert g.note_equity(9_000.0, balance=9_000.0) is False
    assert g.halted
    assert g.note_equity(math.nextafter(9_000.0, 10_000.0),
                         balance=9_000.0) is True
    assert not g.halted
    # Dressed hairs either side of 10% never clear.
    for equity in (Fraction(9_000) + Fraction(1, 10 ** 60),
                   Decimal("9000." + "0" * 89 + "1")):
        g2, _ = _latched(tmp_path, name="risk2.json")
        assert g2.note_equity(equity, balance=9_500.0) is False
        assert g2.halted


@pytest.mark.parametrize("cfg", [
    RiskConfig(max_drawdown_pct=Fraction(15, 100)
               - Fraction(1, 10 ** 60)),
    RiskConfig(max_drawdown_pct=Decimal(
        "0.149999999999999999999999999999999999999999")),
])
def test_config_hair_under_15_binds(tmp_path, cfg):
    assert cfg.max_drawdown_pct < 0.15
    g, _ = _g(tmp_path, _raw(), cfg=cfg)
    assert not _check(g, balance=8_500.0,
                      equity=8_500.0).allowed
    assert g.halted


@pytest.mark.parametrize("over", [
    {"peak_drawdown_pct": "0.20", "last_equity": 8_800.0},
    {"peak_drawdown_pct": "20%", "last_equity": 8_800.0},
    {"peak_drawdown_pct": [0.20], "last_equity": 8_800.0},
    {"day_realized": "-2000", "trades_today": 3},
    {"daily_drawdown": 0.15},
    {"pnl_pct": -15},
    {"peak_drawdown_pct": 0.15, "last_equity": 9_000.0},
])
def test_dressed_breach_fact_halts(tmp_path, over):
    g, _ = _g(tmp_path, _raw(**over))
    assert g.halted
    assert not _check(g, balance=8_800.0,
                      equity=8_800.0).allowed


@pytest.mark.parametrize("over", [
    {"peak_drawdown_pct": "0.20", "last_equity": 9_500.0},
    {"day_realized": "-2000", "last_equity": 9_500.0},
    {"peak_drawdown_pct": "0.05", "last_equity": 8_800.0},
    {"daily_drawdown": 0.14999999999999997},
    {"pnl_pct": -14.9},
    {"peak_drawdown_pct": 0.15,
     "last_equity": math.nextafter(9_000.0, 10_000.0)},
])
def test_dressed_recovered_or_small_stays_open(tmp_path, over):
    g, _ = _g(tmp_path, _raw(**over))
    assert not g.halted
    assert _check(g, balance=9_500.0, equity=9_500.0).allowed


def test_hard_invariants_and_registry(tmp_path):
    assert len(_BY_NAME) == 139
    cfg = RiskConfig()
    assert (cfg.max_drawdown_pct, cfg.max_positions,
            cfg.max_consecutive_losses) == (0.15, 3, 6)
    g, _ = _g(tmp_path, _raw())
    assert not _check(g, open_count=3).allowed
    assert _check(g, open_count=2).allowed
    for _ in range(6):
        g.record_outcome(-10.0, 9_900.0, equity=9_900.0)
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]
