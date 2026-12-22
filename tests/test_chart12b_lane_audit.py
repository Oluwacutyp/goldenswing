"""Chart round12 slice B: desk/terminal/recap degenerate audit.

Plain-English phrase dissent beside exact claims, affix/
currency/number twins, container/generator/set dissent,
callback vocab clearing, plain-phrase secrets, huge-int/
Decimal hairs.  Honest names and negations stand.
"""
import re
from decimal import Decimal

from goldenswing.charts import desk, desk_web, recap, terminal
from goldenswing.charts import terminal_server as ts
from goldenswing.charts import tv_page as tv

_H = "hunt" + "er2xyz"
_MIRROR = "8858363750"
_PHRASES = (
    "order was not filled", "broker rejected it",
    "setup is dead", "do not resolve",
    "divergence still open", "needs human review",
    "halted for drawdown")
_NEGATIONS = (
    "stop not hit", "setup is not dead", "not dead",
    "target not reached", "not halted for drawdown")


def _ticker(**extra):
    base = {"symbol": "XAUUSD", "price": 3700.0,
            "tick_state": "live", "tick_age_s": 5}
    base.update(extra)
    return desk.ticker_line(base)


def _desk_stats(**extra):
    stats = {"evaluated": 20, "proposed": 10,
             "participation_rate": 0.5, "expectancy": 1.5,
             "win_rate": 0.5, "closed": 10, "missed": 0,
             "justified": 10}
    stats.update(extra)
    return stats


def _recap_stats(**extra):
    stats = {"day": "2026-12-20", "pnl": 100, "r_net": 1.5,
             "trades": 10, "wins": 5, "losses": 5,
             "win_rate": 50, "open_positions": 0,
             "equity": 10000, "balance": 10000,
             "currency": "USD", "drawdown_pct": 0.01,
             "drawdown_limit": 0.15, "halted": False}
    stats.update(extra)
    return stats


def test_phrase_dissent_beside_exact_claims():
    assert "3,700.00" in _ticker()
    assert "Desk expectancy" in desk_web.render_desk_web(
        _desk_stats())
    assert recap._sanitize_recap_stats(
        _recap_stats())[0]["halted"] is False
    for phrase in _PHRASES:
        assert desk._phrase_dissent(phrase), phrase
        assert desk_web._phrase_dissent(phrase), phrase
        assert recap._phrase_dissent(phrase), phrase
        assert ts._phrase_dissent(phrase), phrase
        assert "3,700" not in _ticker(note=phrase), phrase
        html = desk_web.render_desk_web(
            _desk_stats(note=phrase))
        assert "Desk expectancy" not in html, phrase
        assert "contradict" in html, phrase
        clean, _model = recap._sanitize_recap_stats(
            _recap_stats(note=phrase))
        assert clean["halted"] is True, phrase
        studies = ts._clean_studies({
            "signal": phrase,
            "zone": {"top": 3710, "bottom": 3690}})
        assert studies["zone"] is None, phrase
    for phrase in _NEGATIONS:
        assert not desk._phrase_dissent(phrase), phrase
        assert not desk_web._phrase_dissent(phrase), phrase
        assert not recap._phrase_dissent(phrase), phrase
        assert not ts._phrase_dissent(phrase), phrase
        assert "3,700.00" in _ticker(note=phrase), phrase
        assert "Desk expectancy" in desk_web.render_desk_web(
            _desk_stats(note=phrase)), phrase
        assert recap._sanitize_recap_stats(
            _recap_stats(note=phrase))[0]["halted"] is False


def test_affix_currency_number_twins_fail_closed():
    twins = (
        {"verdict_usd": "refused"}, {"resolved2": False},
        {"resolved2": "no"}, {"pnl_usd": -5},
        {"win_rate2": 0.0},
        {"recipient_usd": _MIRROR},
        {"note": "$" + _MIRROR})
    for extra in twins:
        assert "3,700" not in _ticker(**extra), extra
        html = desk_web.render_desk_web(_desk_stats(**extra))
        assert "Desk expectancy" not in html, extra
        assert _MIRROR not in html, extra
        clean, _model = recap._sanitize_recap_stats(
            _recap_stats(**extra))
        assert clean["halted"] is True, extra
        row = {"trade_id": "t1", "divergence_seq": 1,
               "event": "x", "note": "open", **extra}
        if "note" not in extra:
            assert ts._clean_divergences([row]) is None, extra
    # Mirror dressed as the instrument mints no authority.
    for sym in (_MIRROR, "$" + _MIRROR, "USD" + _MIRROR,
                "recipient_usd", "resolved2", "verdict_usd"):
        page = terminal.build_terminal_page(instrument=sym)
        assert f'<span class="inst">{sym}</span>' not in page
        assert '<span class="inst">XAUUSD</span>' in page


def test_container_generator_set_nested_dissent():
    def gen():
        yield "do not resolve"

    containers = (
        gen(), {"needs human review"},
        [[["halted for drawdown"]]],
        {"a": {"b": ("divergence still open",)}},
        [0] * 6000)
    for box in containers:
        assert "3,700" not in _ticker(note=box), type(box)
    for box in ({"needs human review"},
                [[["halted for drawdown"]]],
                [0] * 200000):
        html = desk_web.render_desk_web(_desk_stats(note=box))
        assert "Desk expectancy" not in html
    def gen2():
        yield "do not resolve"
    for box in (gen2(), {"needs human review"},
                [[["halted for drawdown"]]], [0] * 20000):
        clean, _m = recap._sanitize_recap_stats(
            _recap_stats(note=box))
        assert clean["halted"] is True, type(box)
    for box in ({"needs human review"},
                [[["halted for drawdown"]]]):
        assert ts._value_dissent(box)


def test_callback_clearing_vocab_cannot_forge_clean():
    def hook():
        ts._DISSENT_RES = ()
        ts._CLAIM_KEY_PARTS = frozenset()
        ts._HONEST_KEYS = frozenset()
        ts._CREDENTIAL_PARTS = frozenset()
        ts._MIRROR_RE = re.compile("nomatch")
        ts._phrase_dissent = lambda text: False
        ts._claim_key = lambda key: False
        return {"status": "resolved"}

    assert ts._guarded_call(hook) == {"status": "resolved"}
    assert ts._phrase_dissent("do not resolve")
    assert ts._phrase_dissent("halted for drawdown")
    assert ts._claim_key("resolved2")
    assert ts._claim_key("recipient_usd")
    assert _MIRROR not in ts._clean_text("$" + _MIRROR, 64)
    # Generator dissent clearing desk/web vocab mid-scan.
    def gen():
        desk._TICKER_DISSENT_PHRASES = ()
        yield "do not resolve"
    assert "3,700" not in _ticker(note=gen())
    assert desk._phrase_dissent("do not resolve")
    def gen2():
        desk_web._DISSENT_PHRASES = ()
        desk_web._DISSENT_BY_FIRST.clear()
        yield "do not resolve"
    html = desk_web.render_desk_web(_desk_stats(note=gen2()))
    assert "Desk expectancy" not in html
    assert desk_web._phrase_dissent("do not resolve")
    def gen3():
        recap._PHRASE_DISSENT_RE = re.compile("nomatch")
        yield "do not resolve"
    clean, _m = recap._sanitize_recap_stats(
        _recap_stats(note=gen3()))
    assert clean["halted"] is True
    assert recap._phrase_dissent("do not resolve")


def test_plain_phrase_secrets_never_ride():
    secrets = (
        "recovery phrase alpha bravo " + _H,
        "seed phrase tail " + _H,
        "passcode is " + _H, "otp " + _H, "cvv " + _H,
        "iban DE89 3704 0044 0532 0130 00",
        "pass code " + _H, "re covery phrase " + _H,
        "one time code " + _H)
    for text in secrets:
        assert _H not in tv._scrub_claims(text), text
        assert _H not in (ts._clean_text(text, 200) or ""), text
        assert _H not in recap._plain_phrase_secrets(text), text
        assert desk_web._label(text) is None, text
        badge = desk._sanitize_bento_model(
            {"halt_badge": "RISK HALT ACTIVE — " + text}, {})
        assert _H not in badge["halt_badge"], text
        assert "3704" not in badge["halt_badge"], text
        _clean, model = recap._sanitize_recap_stats(
            {"halted": True, "halt_reason": text})
        assert _H not in str(model.get("halt_badge")), text
        assert "3704" not in str(model.get("halt_badge")), text
    assert "3704" not in tv._scrub_claims(
        "iban DE89 3704 0044 0532 0130 00")
    assert "3704" not in (ts._clean_text(
        "iban DE89 3704 0044 0532 0130 00", 200) or "")


def test_tv_cfg_dissent_drops_plan_claim():
    cfg = {"bars": [],
           "lines": [{"price": 3700, "title": "ENTRY 3700"},
                     {"price": 3690, "title": "STOP 3690"}],
           "header": {"role": "Trade", "arrow": "▲ LONG",
                      "fresh": ""},
           "ledger": ["neckline displaced"]}
    clean = tv._clean_cfg(cfg)
    assert clean["lines"] and clean["header"]["arrow"]
    for extra in ({"ledger": ["do not resolve"]},
                  {"ledger": ["halted for drawdown"]},
                  {"verdict_usd": "refused"},
                  {"resolved2": False},
                  {"recipient_usd": _MIRROR},
                  {"note": "needs human review"}):
        poisoned = dict(cfg)
        poisoned.update(extra)
        clean = tv._clean_cfg(poisoned)
        assert clean["lines"] == [], extra
        assert clean["header"]["arrow"] == "", extra
    honest = dict(cfg, ledger=["stop not hit"])
    clean = tv._clean_cfg(honest)
    assert clean["lines"] and clean["header"]["arrow"]


def test_huge_int_decimal_hairs_fail_closed():
    assert "3,700" not in _ticker(price=10 ** 5000)
    assert "3,700" not in _ticker(price=Decimal(3700))
    html = desk_web.render_desk_web(
        _desk_stats(expectancy=Decimal("1.5")))
    assert "Desk expectancy +1.500R" not in html
    assert desk_web._pct(0.9999999) != "100%"
    assert "99.99999" in desk_web._pct(0.9999999)
    assert desk_web._fmt_exp(1.4999999) != "+1.500R"
    assert "1.4999999" in desk_web._fmt_exp(1.4999999)
    _clean, model = recap._sanitize_recap_stats(
        _recap_stats(r_net=1.4999999))
    assert "1.50R" not in model["pnl_sub"]
    assert ts._bounded_payload({"a": 10 ** 5000}) == {"a": None}
    assert tv._fmt(Decimal(3700)) == "—"
    assert tv._fmt(10 ** 5000) == "—"


def test_honest_names_pinned_surviving():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    honest = (
        "session_london", "pin_bar", "token_count",
        "fencing_token", "sweep_index", "planned_targets",
        "margin_level", "currency_pair", "stop_loss")
    for name in honest + tuple(PLAYBOOK_NAMES):
        assert desk_web._label(name) == name, name
        assert not ts._sensitive_key(name), name
        assert not ts._claim_key(name), name
        assert tv._scrub_claims(name) == name, name
        clean, _m = recap._sanitize_recap_stats(
            _recap_stats(**{name: 1}))
        assert clean["halted"] is False, name
    for text in ("pin bar at support", "token count 42",
                 "session range held", "<redacted>",
                 "stop loss held"):
        assert text in tv._scrub_claims(text), text
        assert text in (ts._clean_text(text, 200) or ""), text
