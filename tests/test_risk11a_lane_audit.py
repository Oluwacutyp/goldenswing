"""Risk degenerate round 11a audit (failing-first).

New shapes past rounds 5-10, all fail-open / leak / tax on base:
- Plain-English halt synonyms ("suspended", "emergency_stop",
  "circuit_breaker", "shutdown"), plurals/singulars/reversed
  compounds ("days", "consecutive_loss", "losses_consecutive",
  "causes_halt"), small-caps and squared-letter spellings,
  base32/base85/quoted-printable/0x-hex encodings, mode facts
  ("mode": "live", "is_demo": false) and halt facts nested
  past depth 3 loaded fresh-open.
- Dressed money bypassed the drawdown latch in the outcome /
  partial / equity seams: record_outcome(-100, Decimal(8000))
  on a 10,000 anchor never latched the -20% day (check refused
  dress, but the booking seams read it as absent).  Foreign
  dress ("-100,00", "($100)", "-$100", longdouble) never
  counted toward the streak.
- Config synonyms/singulars ("position_limit",
  "consecutive_loss_limit", "exposure_cap_pct",
  "stop_required") and percent/fraction/comma dress
  ("1%", "1/100", "0,01", longdouble) governed at the looser
  calibrated defaults; a Decimal limit a hair under 15%
  rounded up to exactly 15%.
- A cfg.sanitized PROPERTY getter ran outside the callback
  reentry mark and reset a latched halt mid-check; a clock
  callback mutating kill_switch_path to a nonexistent file
  allowed new risk beside a real switch.
- Secret leakage: passphrase/pwd/pin/otp/access key/
  secretkey keys, "Authorization: ApiKey <secret>",
  "api_key <secret>", "credentials are ...", and bare
  sk_live_/whsec_/shpat_/ya29./SG. prefixes.  Honest text
  was eaten the other way: every session_* registry name
  ("session_opening_breakout is live", "token_count=3",
  "session=london") redacted.
"""
import base64
import json
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.risk import RiskConfig, RiskGuards, _clean_display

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


# --------------------------- synonyms / plurals / reversed / encoded
@pytest.mark.parametrize("key", [
    "suspended", "suspension", "trading_suspended",
    "account_suspended", "emergency_stop", "circuit_breaker",
    "breaker_tripped", "locked", "lockout", "killed",
    "shutdown", "shut_down", "halts", "pauses", "days",
    "weeks", "trading_days", "consecutive_loss",
    "losses_consecutive", "causes_halt", "reason_halt",
    "halt_cause", "equity_last", "peak_drawdowns",
    "halt_status", "drawdown_limit_hit",
    "ʜᴀʟᴛᴇᴅ", "🅷🅰🅻🆃🅴🅳",
    base64.b32encode(b"halted").decode(),
    base64.b85encode(b"halted").decode(),
    "=68alted", "0x68616c746564",
    base64.b32encode(base64.b64encode(b"halted")).decode(),
])
def test_synonym_plural_reversed_encoded_key_halts(tmp_path, key):
    raw = _raw()
    raw[key] = True
    g = _g(tmp_path, raw)
    assert g.halted, key
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"mode": "live"}, {"mode": "real"},
    {"account_type": "live"}, {"trading_mode": "live"},
    {"environment": "production"}, {"env": "prod"},
    {"is_demo": False}, {"demo_account": False},
    {"paper_account": False}, {"real_account": True},
    {"production": True},
    {"a": {"b": {"c": {"d": {"halted": True}}}}},
    {"flags": [[[[["halted"]]]]]},
    {"flags": ["suspended"]},
    {"flags": ["emergency_stop"]},
    {"meta": {"suspended": True}},
])
def test_mode_and_deep_nested_contradiction_halts(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert g.halted, extra
    assert not _check(g).allowed


def test_honest_synonym_neighbours_load_open(tmp_path):
    g = _g(tmp_path, _raw(
        session="london", token_count=3, secretary="x",
        holiday="x", weekly_note="x", today_note="x",
        suspended_at=None, locked_profit=100.0,
        emergency_contact="x", offline_note="x",
        mode="demo", environment="demo", is_demo=True,
        paused="disabled", demo="enabled"))
    assert not g.halted and g.load_error is None
    assert _check(g).allowed


# ------------------------------------------------------- dressed money
@pytest.mark.parametrize("balance", [
    Decimal(8_000), Fraction(8_000), "8000", b"8000"])
def test_dressed_balance_outcome_latches_drawdown(tmp_path, balance):
    g = _g(tmp_path, _raw())
    g.record_outcome(-100.0, balance)
    assert g.halted
    assert "drawdown" in g.state["halt_causes"]
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed


@pytest.mark.parametrize("equity", [
    Decimal(8_000), Fraction(8_000), "8000"])
def test_dressed_equity_latches_never_clears(tmp_path, equity):
    g = _g(tmp_path, _raw())
    g.record_outcome(0.0, 10_000.0, equity=equity)
    assert g.halted
    g2 = _g(tmp_path, _raw(), name="risk2.json")
    assert g2.note_equity(equity, balance=10_000.0) is False
    assert g2.halted
    # Dressed recovery still never clears (risk7a/8a pin).
    g3 = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="dd"), name="risk3.json")
    assert g3.note_equity(Decimal(9_500), balance=9_500.0) is False
    assert g3.halted


def test_plain_equity_breach_beside_dressed_balance_latches(tmp_path):
    g = _g(tmp_path, _raw())
    assert g.note_equity(8_000.0, balance=Decimal(10_000)) is False
    assert g.halted
    g2 = _g(tmp_path, _raw(), name="risk2.json")
    g2.record_partial(-100.0, Decimal(8_000))
    assert g2.halted


def test_dressed_check_breach_latches_and_refuses(tmp_path):
    g = _g(tmp_path, _raw())
    assert not _check(g, balance=Decimal(8_000)).allowed
    assert g.halted
    assert "drawdown" in g.state["halt_causes"]


@pytest.mark.parametrize("pnl", [
    "-100,00", "($100)", "-$100", "-100 USD", "(100)",
    "-10_0"])
def test_foreign_dressed_loss_counts_toward_streak(tmp_path, pnl):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(pnl, 9_900.0)
    assert g.state["consecutive_losses"] == 6
    assert g.halted


def test_longdouble_dress_honoured_fail_closed(tmp_path):
    np = pytest.importorskip("numpy")
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(np.longdouble(-100), 9_900.0)
    assert g.state["consecutive_losses"] == 6
    assert g.halted
    cfg = RiskConfig(max_drawdown_pct=np.longdouble("0.01"),
                     max_positions=np.longdouble(1))
    assert cfg.max_drawdown_pct == pytest.approx(0.01)
    assert cfg.max_positions == 1
    g2 = _g(tmp_path, _raw(), name="risk2.json")
    assert _check(g2, open_count=np.int64(0)).allowed
    assert not _check(g2, open_count=np.int64(3)).allowed
    assert not _check(
        g2, open_count=3, new_position=np.bool_(True)).allowed
    assert _check(
        g2, open_count=3, new_position=np.bool_(False)).allowed


def test_dressed_counts_in_check(tmp_path):
    g = _g(tmp_path, _raw())
    assert _check(g, open_count=Decimal(0)).allowed
    assert not _check(g, open_count=Decimal(3)).allowed
    assert not _check(g, unstopped_positions=Fraction(1)).allowed


# --------------------------------------------------------- config dress
def test_config_synonym_singular_keys_honoured_only_tighter():
    cfg = RiskConfig()
    cfg.__dict__.clear()
    cfg.__dict__.update({"position_limit": 1,
                         "consecutive_loss_limit": 2,
                         "exposure_cap_pct": 0.01,
                         "stop_required": True})
    cfg.__dict__["require_stops"] = False
    out = cfg.sanitized()
    assert out.max_positions == 1
    assert out.max_consecutive_losses == 2
    assert out.max_total_risk_pct == 0.01
    assert out.require_stops is True
    loose = RiskConfig()
    loose.__dict__.clear()
    loose.__dict__.update({"position_limit": 100,
                           "exposure_cap_pct": 0.99})
    assert loose.sanitized() == RiskConfig()


def test_config_percent_fraction_comma_dress_only_tighter():
    cfg = RiskConfig(max_drawdown_pct="1%",
                     max_total_risk_pct="1/100")
    assert cfg.max_drawdown_pct == 0.01
    assert cfg.max_total_risk_pct == 0.01
    assert RiskConfig(max_drawdown_pct="0,01").max_drawdown_pct \
        == 0.01
    assert RiskConfig(max_drawdown_pct="99%") == RiskConfig()
    hair = RiskConfig(
        max_drawdown_pct=Decimal("0.149999999999999999"))
    assert hair.max_drawdown_pct < 0.15


# ------------------------------------------------------ callback getter
def test_sanitized_property_getter_never_resets_halt(tmp_path):
    g = _g(tmp_path, _raw(
        halted=True, halt_causes=["consecutive_losses"],
        consecutive_losses=6, halt_reason="streak"))

    class Evil:
        @property
        def sanitized(self):
            g.reset_halt()
            return lambda: RiskConfig()

    g.cfg = Evil()
    assert not _check(g).allowed
    assert g.halted
    assert "streak" in g.halt_detail(10_000.0)
    assert g.halted


def test_clock_mutating_kill_path_never_allows(tmp_path):
    kill = tmp_path / "KILL"
    kill.write_text("x")
    g = _g(tmp_path, _raw(), kill_switch_path=kill)
    assert g.kill_switch_active()

    def clock():
        g.kill_switch_path = tmp_path / "nope"
        return TODAY

    g._today_fn = clock
    assert g.kill_switch_active()
    assert not _check(g).allowed


# ------------------------------------------------------- secret leakage
@pytest.mark.parametrize("template", [
    "passphrase={s}", "pass_phrase={s}", "pwd={s}", "pin={s}",
    "otp={s}", "access key={s}", "secretkey={s}",
    "authkey={s}", "sessionkey={s}",
    "Authorization: ApiKey {s}", "api_key {s}",
    "credentials are {s}", "private key is {s}",
    "password is: {s}",
    "sk_live_{s}", "rk_live_{s}", "whsec_{s}", "shpat_{s}",
    "dop_v1_{s}", "ya29.{s}", "SG.{s}.{s}",
])
def test_new_secret_dress_never_leaks(tmp_path, template):
    g = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason=template.format(s=SECRET)))
    assert SECRET not in g.state["halt_reason"]
    assert SECRET not in g.halt_detail(8_000.0)
    assert SECRET not in (tmp_path / "risk.json").read_text()


def test_honest_vocabulary_and_registry_names_survive_scrub():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        for text in (name, f"{name} is live",
                     f"strategy {name} is live", f"{name}=1"):
            assert _clean_display(text) == text, text
    for text in ("token_count=3", "session=london",
                 "secretary=alice", "passwordless login enabled",
                 "cookie_cutter pattern", "pin_bar reversal"):
        assert _clean_display(text) == text, text


# ------------------------------------------------------------ composed
def test_composed_owner_shapes_honest_day(tmp_path):
    # Manual SHORT ~3700 adverse to 3718: small floating dip,
    # no halt; a far killzone limit resting counts as an open
    # position toward the cap of 3; equity recovery clears.
    g = _g(tmp_path, _raw(day_start_balance=100.0,
                          week_start_balance=100.0))
    assert _check(g, balance=100.0, equity=98.2,
                  open_count=1, new_risk_money=1.0).allowed
    assert _check(g, balance=100.0, equity=98.2,
                  open_count=2, new_risk_money=1.0).allowed
    assert not _check(g, balance=100.0, equity=98.2,
                      open_count=3).allowed
    assert not _check(g, balance=85.0, equity=85.0).allowed
    assert g.halted
    assert not _check(g, balance=90.0, equity=90.0).allowed
    assert _check(g, balance=91.0, equity=91.0,
                  open_count=2, new_risk_money=1.0).allowed
    assert not g.halted
    for _ in range(6):
        g.record_outcome(-1.0, 90.0, equity=90.0)
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]
    g.reset_halt()
    assert not g.halted
