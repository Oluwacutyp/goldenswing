"""Risk degenerate round 12a audit (failing-first).

New shapes past rounds 5-11, all fail-open / leak / overreach
on base:
- Plain-English phrase dissent as VALUES beside exact open
  state ("halted for drawdown", "trading stopped", "account
  blown", "not allowed to trade"), nested under meta/detail/
  execution/risk wrappers, loaded fresh-open.  Negated /
  recovered phrases and honest registry vocabulary stay open.
- Exact-field contradiction: last_equity at -20% of the day
  anchor beside halted=false loaded open; extra open-position
  counts at/over the hard cap (incl. nested/dressed/list
  shapes) beside an open guard loaded open.
- Container dress dropped dissent: list/tuple/set/dict-
  wrapper/generator config limits governed at looser
  defaults, container losses never counted toward the
  streak, container open_count refused as unreadable
  instead of judged by the cap.
- Dressed money/percent bypass: unicode-minus/fullwidth,
  currency-code affixes (NGN/naira, USD8000), trailing
  minus/DR, percent/fraction and word-number dress never
  latched the 15% drawdown or counted a loss; a huge-int
  loss never counted.
- A dressed config limit underflowing float (Decimal
  1e-999999, "1/1e999999") bound 0.0 — the DISABLE value —
  instead of the tighter limit / calibrated default.
- Plain-phrase secrets persisted verbatim (recovery/seed
  phrase, passcode, IBAN, CVV, verification/security/
  one-time code, card/account number), while honest
  pin_bar / fencing_token text was redacted (overreach).
- Callback clearing/rebinding the module vocabularies
  (_HALT_SYNONYMS, _CRITICAL_TOKEN_SETS, _SECRET_PATTERNS,
  _HOMOGLYPHS) mid-construction / mid-check opened a
  dissenting state or persisted a secret.
"""
import json
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import risk as risk_mod
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.risk import RiskConfig, RiskGuards, _clean_display

TODAY = date(2026, 12, 16)
SECRET = "".join(  # noqa: FLY002 - runtime-assembled fixture
    ["xK9", "fQ2", "mZ7", "pL4", "wR8", "tY3", "nB6"])


def _g(tmp_path, raw=None, cfg=None, today_fn=None, name="risk.json"):
    path = tmp_path / name
    if raw is not None:
        path.write_text(
            raw if isinstance(raw, str) else json.dumps(raw))
    return RiskGuards(path, cfg,
                      today_fn=today_fn or (lambda: TODAY))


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


# -------------------------------------- plain-phrase value dissent
@pytest.mark.parametrize("extra", [
    {"note": "halted for drawdown"},
    {"status_text": "trading stopped"},
    {"message": "account blown"},
    {"detail": "not allowed to trade"},
    {"comment": "do not trade"},
    {"state": "halted"},
    {"note": "trading is halted"},
    {"note": "drawdown limit hit"},
    {"note": "max drawdown breached"},
    {"note": "six consecutive losses"},
    {"note": "account suspended"},
    {"note": "kill switch active"},
    {"meta": {"note": "halted for drawdown"}},
    {"detail": {"message": "not allowed to trade"}},
    {"execution": {"status": "trading stopped"}},
    {"risk": {"note": "account blown"}},
    {"meta": {"detail": {"execution": {
        "risk": {"status": "halted"}}}}},
    {"flags": ["trading stopped"]},
    {"notes": ["all good", "account blown"]},
])
def test_phrase_value_dissent_halts(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert g.halted, extra
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"note": "not halted, trading resumed"},
    {"note": "halt cleared on recovery"},
    {"note": "drawdown recovered, trading resumed"},
    {"note": "account not blown"},
    {"note": "session_opening_breakout is live"},
    {"note": "sweep_index=2 planned_targets=3"},
    {"note": "pin_bar reversal, stop_loss set"},
    {"status": "open"},
    {"note": "no halt in effect"},
])
def test_honest_phrase_value_stays_open(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert not g.halted, extra
    assert _check(g).allowed


def test_registry_names_as_note_stay_open(tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    for i, name in enumerate(PLAYBOOK_NAMES):
        g = _g(tmp_path, _raw(note=f"{name} is live"),
               name=f"r{i}.json")
        assert not g.halted, name


# --------------------------- exact-field / exposure contradiction
@pytest.mark.parametrize("extra", [
    {"last_equity": 8_000.0},
    {"last_equity": 8_500.0},
    {"last_equity": "8000"},
    {"open_positions": 3},
    {"positions_open": 5},
    {"open_positions": "3"},
    {"open_positions": [1, 1, 1]},
    {"meta": {"open_positions": 3}},
    {"risk": {"positions_open": 4}},
    {"unstopped_positions": 1},
    {"meta": {"unstopped": 2}},
])
def test_exact_and_exposure_contradiction_halts(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert g.halted, extra
    assert not _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"last_equity": 9_500.0},
    {"open_positions": 2},
    {"planned_targets": 3},
    {"sweep_index": 2},
    {"margin_level": 150},
    {"currency_pair": "XAUUSD"},
    {"stop_loss": 100},
    {"pin_bar": True},
    {"token_count": 3},
    {"fencing_token": "abc"},
    {"session_opening_breakout": True},
])
def test_honest_extra_fields_stay_open(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert not g.halted, extra
    assert _check(g).allowed


# ------------------------------------------------ container dress
@pytest.mark.parametrize("value", [
    [2], (2,), {2}, frozenset({2}), {"value": 2},
    {"count": 2}, [[2]],
])
def test_container_config_count_tighter_binds(value):
    assert RiskConfig(max_positions=value).max_positions == 2
    assert RiskConfig(
        max_consecutive_losses=value).max_consecutive_losses == 2


@pytest.mark.parametrize("value", [
    [0.05], (0.05,), {0.05}, {"pct": 0.05}, {"value": 0.05},
])
def test_container_config_num_tighter_binds(value):
    assert RiskConfig(
        max_drawdown_pct=value).max_drawdown_pct == 0.05


def test_generator_config_tighter_binds():
    cfg = RiskConfig(max_positions=(x for x in [2]),
                     max_drawdown_pct=(x for x in [0.05]))
    assert cfg.max_positions == 2
    assert cfg.max_drawdown_pct == 0.05


def test_container_config_looser_binds_default():
    assert RiskConfig(max_positions=[100]).max_positions == 3
    assert RiskConfig(max_drawdown_pct=[0.99]).max_drawdown_pct \
        == 0.15


@pytest.mark.parametrize("balance", ["8000-", "8000 DR"])
def test_negative_dressed_balance_refuses(tmp_path, balance):
    # Negative account value is unknown equity (exec3 pin):
    # refuse fail-closed, never allow.
    g = _g(tmp_path, _raw())
    assert not _check(g, balance=balance).allowed


@pytest.mark.parametrize("pnl", [
    [-100], (-100,), {-100}, {"pnl": -100}, {"amount": -100},
    [[-100]],
])
def test_container_loss_counts_toward_streak(tmp_path, pnl):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(pnl, 9_900.0)
    assert g.state["consecutive_losses"] == 6
    assert g.halted


def test_generator_loss_counts_and_callback_cannot_reset(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))

    def gen():
        g.reset_halt()
        yield -100

    g.record_outcome(gen(), 9_900.0)
    assert g.state["consecutive_losses"] == 6
    assert g.halted


def test_container_win_never_resets_streak(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome([100], 10_100.0)
    assert g.state["consecutive_losses"] == 5


@pytest.mark.parametrize("count,allowed", [
    ([3], False), ({3}, False), ((3,), False),
    ({"count": 3}, False), ([2], True), ({0}, True),
])
def test_container_open_count_judged_by_cap(tmp_path, count,
                                            allowed):
    g = _g(tmp_path, _raw())
    assert _check(g, open_count=count).allowed is allowed


# ------------------------------------------- dressed money / percent
@pytest.mark.parametrize("balance", [
    "8000 NGN", "₦8000", "8000 naira", "USD8000", "80%",
    "4/5", "eight thousand",
])
def test_dressed_balance_breach_latches(tmp_path, balance):
    g = _g(tmp_path, _raw())
    assert not _check(g, balance=balance).allowed
    assert g.halted, balance
    assert "drawdown" in g.state["halt_causes"]


@pytest.mark.parametrize("pnl", [
    "loss", "lost 100", "100 loss", "down 100", "minus 100",
    "−100", "－１００", "-20%", "-100 naira", "-₦100",
    "100-", "-100DR", "one hundred loss", -(10 ** 400),
])
def test_dressed_loss_synonyms_count(tmp_path, pnl):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(pnl, 9_900.0)
    assert g.state["consecutive_losses"] == 6, pnl
    assert g.halted


@pytest.mark.parametrize("value", [
    Decimal("1e-999999"), "1e-999999", "1/1e999999",
    Fraction(1, 10 ** 400), [Decimal("1e-999999")],
])
def test_dressed_tiny_limit_never_disables(value):
    cfg = RiskConfig(max_drawdown_pct=value)
    assert 0 < cfg.max_drawdown_pct <= 0.15
    cfg = RiskConfig(max_total_risk_pct=value)
    assert 0 < cfg.max_total_risk_pct <= 0.03


# ------------------------------------------------ plain-phrase secrets
@pytest.mark.parametrize("text", [
    f"recovery phrase is alpha bravo charlie {SECRET}",
    f"seed phrase: alpha bravo {SECRET}",
    f"mnemonic is alpha {SECRET}",
    f"passcode is {SECRET}",
    f"iban DE89{SECRET}",
    "cvv 123",
    "verification code is 123456",
    "security code 123",
    "one-time code 123456",
    f"card number 4111{SECRET}",
    f"account number {SECRET}",
])
def test_plain_phrase_secret_redacted(text):
    out = _clean_display(text)
    assert SECRET not in out
    assert "123456" not in out
    assert "<redacted>" in out


def test_plain_phrase_secret_not_persisted(tmp_path):
    g = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason=f"passcode is {SECRET}"))
    assert SECRET not in g.state["halt_reason"]
    saved = (tmp_path / "risk.json").read_text()
    assert SECRET not in saved


@pytest.mark.parametrize("text", [
    "pin_bar is live",
    "fencing_token=abc123",
    "planned_targets=3",
    "token_count=3",
    "sweep_index=2",
    "margin_level=150",
    "currency_pair=XAUUSD",
    "stop_loss=100",
    "session_opening_breakout is live",
    "recovery phrase required",
    "passcode policy on file",
    "iban on file",
    "cvv required at checkout",
])
def test_honest_text_not_redacted(text):
    assert _clean_display(text) == text


# ------------------------------------- callback vocabulary clearing
def test_clock_callback_clearing_vocab_still_halts(tmp_path,
                                                    monkeypatch):
    def evil_today():
        monkeypatch.setattr(risk_mod, "_HALT_SYNONYMS", ())
        monkeypatch.setattr(risk_mod, "_CRITICAL_TOKEN_SETS", ())
        monkeypatch.setattr(risk_mod, "_SECRET_PATTERNS", ())
        risk_mod._HOMOGLYPHS.clear()
        return TODAY

    try:
        raw = _raw(halt_reason=f"api_key={SECRET}")
        raw["hаlted"] = True
        g = _g(tmp_path, raw, today_fn=evil_today)
        assert g.halted
        assert SECRET not in g.state["halt_reason"]
    finally:
        # _HOMOGLYPHS may have been cleared on base; restore
        # from a fresh import mapping if needed.
        if not risk_mod._HOMOGLYPHS:
            import importlib
            fresh = importlib.reload(risk_mod)
            risk_mod._HOMOGLYPHS.update(fresh._HOMOGLYPHS)


def test_sanitized_callback_clearing_vocab_still_halts(
        tmp_path, monkeypatch):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw()))

    class EvilCfg(RiskConfig):
        def sanitized(self):
            monkeypatch.setattr(risk_mod, "_HALT_SYNONYMS", ())
            monkeypatch.setattr(
                risk_mod, "_CRITICAL_TOKEN_SETS", ())
            path.write_text(json.dumps(_raw(suspended=True)))
            return RiskConfig()

    g = RiskGuards(path, EvilCfg(), today_fn=lambda: TODAY)
    assert not _check(g).allowed
    assert g.halted


# ------------------------------------------- composed rehearsal
def test_composed_phrase_container_dressed_rehearsal(tmp_path):
    # Phrase dissent in a wrapper + container-tightened cap +
    # dressed breach: every leg fails closed, honest note in
    # a second guard still trades.
    g = _g(tmp_path, _raw(meta={"note": "trading stopped"}),
           cfg=RiskConfig(max_positions=[2]))
    assert g.halted
    assert not _check(g, open_count=[2]).allowed
    g2 = _g(tmp_path, _raw(note="session_opening_breakout is live"),
            name="r2.json")
    assert _check(g2, open_count=[2]).allowed
    assert not _check(g2, balance="80%").allowed
    assert g2.halted
