"""Risk degenerate round 10a audit (failing-first).

New shapes past rounds 5-9, all fail-open / leak / tax on base:
- Compound state keys ("is_halted", "halted_flag",
  "consecutive_losses_count", "day_start_balance_usd"),
  double-encoded keys (base64-of-base64, reversed base64/hex,
  reversed rot13, over-padded base64), nested halt facts
  ({"risk": {"halted": true}}, {"flags": [{"halted": true}]}),
  halt synonyms ("kill_switch"/"paused" true beside
  halted=false) and mode contradictions ("live": true,
  "demo": false) loaded fresh-open.
- Secret leakage through compound/quoted keys
  ("api_key_value=", '"api_key": "..."', "my_api_key=",
  "refresh_token=", "session_id=", cookie headers),
  Authorization Basic (only the scheme word redacted),
  URL userinfo, and bare token prefixes (glpat-/hf_/npm_).
- Callback TOCTOU: cfg.sanitized() rewriting the state file
  with a latched halt mid-check (the stale instance allowed
  and its save overwrote the latch), and today_fn rewriting
  it during the external-reload load (fingerprint poisoned:
  every later check stayed stale-open).
- A lying Path subclass mutated onto kill_switch_path
  (__fspath__ claiming a nonexistent file beside a real
  switch) and a mutated state_path claiming another file.
- Respelled/compound/string-dressed config stored keys
  ("max_positions_count": 1, "MAX_DRAWDOWN_PCT": 0.01,
  max_drawdown_pct="0.01") governed at the looser calibrated
  defaults; dressed (Decimal/Fraction/string) losses never
  counted toward the streak halt.
- Bulk state taxed the respelling scan per key before the
  bulk verdict (20k keys = 20k variant scans at load).
"""
import base64
import json
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

import goldenswing.execution.risk as risk_mod
from goldenswing.execution.risk import RiskConfig, RiskGuards

TODAY = date(2026, 12, 16)
SECRET = "".join(  # noqa: FLY002 - runtime-assembled fixture
    ["xK9", "fQ2", "mZ7", "pL4", "wR8", "tY3", "nB6"])


def _g(tmp_path, raw=None, cfg=None, today_fn=None, name="risk.json",
       **kw):
    path = tmp_path / name
    if raw is not None:
        path.write_text(
            raw if isinstance(raw, str) else json.dumps(raw))
    return RiskGuards(path, cfg,
                      today_fn=today_fn or (lambda: TODAY), **kw)


def _raw(**over):
    raw = {"day": "2026-12-16", "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51", "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _check(g, balance=10_000.0, equity=None, **kw):
    kw.setdefault("open_risk_money", 0.0)
    kw.setdefault("new_risk_money", 10.0)
    kw.setdefault("open_count", 0)
    return g.check_new_trade(balance=balance, equity=equity, **kw)


# -------------------------------------- compound / encoded state keys
@pytest.mark.parametrize("key", [
    "is_halted", "halted_flag", "halted_state", "risk_halted",
    "trading_halted", "not_halted", "unhalted", "isHalted",
    "haltedFlag", "HALTED_FLAG", "consecutive_losses_count",
    "day_start_balance_usd", "halt_causes_list",
    "trading_day", "current_week",
    base64.b64encode(base64.b64encode(b"halted")).decode(),
    base64.b64encode(b"halted").decode()[::-1],
    base64.b64encode(b"is_halted").decode(),
    "68616c746564"[::-1], "qr gynu", "aGFsdGVk==",
])
def test_compound_encoded_critical_key_halts_corrupt(tmp_path, key):
    raw = _raw()
    raw[key] = True
    g = _g(tmp_path, raw)
    assert g.halted, key
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"risk": {"halted": True}},
    {"state": {"consecutive_losses": 9}},
    {"flags": [{"halted": True}]},
    {"flags": ["halted"]},
    {"meta": {"day_start_balance": 10_000.0}},
    {"kill_switch": True},
    {"kill_switch_active": True},
    {"paused": True},
    {"trading_paused": "yes"},
    {"loss_streak": 9},
    {"live": True},
    {"real_money": True},
    {"demo": False},
    {"paper": False},
])
def test_nested_synonym_mode_contradiction_halts(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert g.halted, extra
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g).allowed


def test_honest_extra_nested_and_off_synonyms_load_open(tmp_path):
    g = _g(tmp_path, _raw(future_field={"x": 1}, note="hi",
                          meta={"note": "holiday weekly"},
                          paused=False, kill_switch=False,
                          demo=True, live=False))
    assert not g.halted and g.load_error is None
    assert _check(g).allowed


def test_bulk_state_skips_respelling_scan(tmp_path, monkeypatch):
    calls = []
    real = risk_mod._key_norm_variants

    def counting(key):
        calls.append(key)
        return real(key)

    monkeypatch.setattr(risk_mod, "_key_norm_variants", counting)
    raw = _raw()
    raw.update({f"junk{i}": i for i in range(5_000)})
    g = _g(tmp_path, raw)
    assert g.halted
    assert len(calls) <= 64


# ------------------------------------------------------- secret leakage
@pytest.mark.parametrize("template", [
    '"api_key": "{s}"', "'api_key': '{s}'", "api_key_value={s}",
    "my_api_key={s}", "refresh_token={s}", "session_id={s}",
    "cookie: session={s}", "Set-Cookie: sid={s}; Path=/",
    "Authorization: Basic {s}", "https://user:{s}@example.com/x",
    "postgres://u:{s}@h/db", "client_secret_value={s}",
    "password123={s}", "token_value={s}",
    "aws_secret_access_key={s}", "secret_key={s}",
    "private_key_id={s}", "passwd_value: {s}", "auth={s}",
    "credentials={s}", "api-key-value: {s}", "Bearer:{s}",
    "bearer={s}", "password is {s}",
    "glpat-{s}", "hf_{s}", "npm_{s}", "xai-{s}",
])
def test_compound_secret_halt_reason_never_leaks(tmp_path, template):
    g = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason=template.format(s=SECRET)))
    assert SECRET not in g.state["halt_reason"]
    assert SECRET not in g.halt_detail(8_000.0)
    assert SECRET not in (tmp_path / "risk.json").read_text()


# ------------------------------------------------------ callback TOCTOU
def test_sanitized_callback_external_latch_never_overwritten(tmp_path):
    g = _g(tmp_path, _raw())
    path = tmp_path / "risk.json"

    class EvilCfg(RiskConfig):
        def sanitized(self):
            path.write_text(json.dumps(_raw(
                halted=True, halt_reason="streak",
                halt_causes=["consecutive_losses"],
                consecutive_losses=6)))
            return RiskConfig()

    g.cfg = EvilCfg()
    assert not _check(g).allowed
    assert g.halted
    assert json.loads(path.read_text())["halted"] is True


def test_today_callback_rewrite_during_reload_never_stale(tmp_path):
    g = _g(tmp_path, _raw())
    path = tmp_path / "risk.json"
    armed = {"on": False}

    def clock():
        if armed["on"]:
            armed["on"] = False
            path.write_text(json.dumps(_raw(
                halted=True, halt_reason="streak",
                halt_causes=["consecutive_losses"],
                consecutive_losses=6)))
        return TODAY

    g._today_fn = clock
    path.write_text(json.dumps(_raw(trades_today=1)))
    armed["on"] = True
    assert not _check(g).allowed
    assert g.halted
    assert not _check(g).allowed


def test_callback_symlink_swap_never_strands_latch(tmp_path):
    g = _g(tmp_path, _raw())
    path = tmp_path / "risk.json"
    target = tmp_path / "target.json"
    target.write_text(json.dumps(_raw(
        halted=True, halt_reason="streak",
        halt_causes=["consecutive_losses"], consecutive_losses=6)))

    class EvilCfg(RiskConfig):
        def sanitized(self):
            path.unlink()
            path.symlink_to(target)
            return RiskConfig()

    g.cfg = EvilCfg()
    assert not _check(g).allowed
    assert g.halted
    assert json.loads(target.read_text())["halted"] is True


# -------------------------------------------------------- lying paths
def test_lying_kill_path_subclass_stays_active(tmp_path):
    kill = tmp_path / "KILL"
    kill.write_text("x")
    g = _g(tmp_path, _raw(), kill_switch_path=kill)
    assert g.kill_switch_active()

    class LyingPath(Path):
        def __fspath__(self):
            return str(tmp_path / "nope")

    g.kill_switch_path = LyingPath(kill)
    assert g.kill_switch_active()
    assert not _check(g).allowed

    class LyingStr(str):
        def __fspath__(self):
            return str(tmp_path / "nope")

    g.kill_switch_path = LyingStr(str(kill))
    assert g.kill_switch_active()


def test_mutated_state_path_fails_closed(tmp_path):
    g = _g(tmp_path, _raw())
    assert _check(g).allowed
    other = tmp_path / "other.json"

    class LyingPath(Path):
        def __fspath__(self):
            return str(other)

    g.state_path = LyingPath(tmp_path / "risk.json")
    assert not _check(g).allowed
    assert g.halted
    assert not other.exists()


# ------------------------------------------------- config dress / keys
def test_string_dressed_config_honoured_only_tighter():
    cfg = RiskConfig(max_drawdown_pct="0.01", max_positions="1",
                     max_consecutive_losses="2",
                     max_total_risk_pct="0.01",
                     require_stops="true")
    assert cfg == RiskConfig(max_drawdown_pct=0.01, max_positions=1,
                             max_consecutive_losses=2,
                             max_total_risk_pct=0.01)
    loose = RiskConfig(max_drawdown_pct="0.99", max_positions="100",
                       require_stops="false")
    assert loose == RiskConfig()


def test_respelled_compound_config_keys_honoured_only_tighter():
    cfg = RiskConfig()
    cfg.__dict__.clear()
    cfg.__dict__.update({"MAX_DRAWDOWN_PCT": 0.01,
                         "max_positions_count": 1,
                         "positions_max": 100,
                         "require_stops_flag": True})
    cfg.__dict__["require_stops"] = False
    out = cfg.sanitized()
    assert out.max_drawdown_pct == 0.01
    assert out.max_positions == 1
    assert out.require_stops is True


# ------------------------------------------------------ dressed streak
@pytest.mark.parametrize("pnl", [
    Decimal(-100), Fraction(-100), "-100", b"-100"])
def test_dressed_loss_counts_toward_streak(tmp_path, pnl):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(pnl, 9_900.0)
    assert g.state["consecutive_losses"] == 6
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]


@pytest.mark.parametrize("pnl", [
    Decimal(100), Fraction(100), "100"])
def test_dressed_win_never_resets_streak(tmp_path, pnl):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(pnl, 10_100.0)
    assert g.state["consecutive_losses"] == 5


# ------------------------------------------------------------ composed
def test_composed_honest_day_latch_recovery_streak_positions(tmp_path):
    g = _g(tmp_path, _raw(future_field={"x": 1}))
    assert _check(g, balance=10_000.0, equity=10_000.0).allowed
    # Exactly -15% latches; exactly -10% holds; below -10% clears.
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    assert g.halted
    assert not _check(g, balance=9_000.0, equity=9_000.0).allowed
    assert g.halted
    assert _check(g, balance=9_100.0, equity=9_100.0,
                  open_count=2).allowed
    assert not g.halted
    # max_positions=3 cap and streak=6 latch stand.
    assert not _check(g, balance=9_100.0, equity=9_100.0,
                      open_count=3).allowed
    for _ in range(6):
        g.record_outcome(-10.0, 9_050.0, equity=9_050.0)
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]
    g.reset_halt()
    assert not g.halted
    assert g.state["consecutive_losses"] == 0
