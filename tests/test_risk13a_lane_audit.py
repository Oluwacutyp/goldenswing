"""Risk degenerate round 13a audit (failing-first).

New shapes past rounds 5-12, all fail-open / leak / overreach
on base:
- Confusable scripts not in _HOMOGLYPHS (accented Latin,
  Armenian, Cherokee, Canadian syllabics, IPA, Coptic, Latin
  Extended, Greek/Cyrillic remainder) spelled critical /
  synonym keys that loaded fresh-open beside halted=false.
- Encoded dissent past rot13/base64/hex: atbash, ascii85,
  octal and long-unicode escapes, separator-dressed hex;
  encoded phrase VALUES (base64/rot13/atbash/hex/reversed
  "halted for drawdown"), encoded exposure keys and encoded
  mode values ("mode": base64("live")) loaded open, while an
  honest accented/encoded demo=true was taxed as corrupt.
- Plain-English phrase dissent wider than the round-12 list
  ("trading paused", "circuit breaker tripped", "drawdown
  limit breached", "six losses in a row", ...) loaded open.
- Descriptor / callback dissent: a today_fn resetting the
  halt through a SECOND instance, a forged numpy item() and
  a spec descriptor doing the same, all cleared a latched
  streak halt mid-check; a descriptor/__getattr__ config
  stating a tighter limit was never read and governed at
  the looser calibrated default; callbacks rebinding the
  phrase/word/container/currency vocabularies or poisoning
  RiskConfig.__init__ defaults opened dissent.
- Secret dress persisting: a secret in an unknown extra
  state key/value stayed in the state file after load;
  accented/homoglyph secret keys, an unterminated PEM block,
  multi-word password tails and a base64-encoded
  "api_key=..." token survived _clean_display verbatim.
- Money dress: "8k" equity at -20% never latched and a
  "-2k" loss never counted; a per-mille config limit
  governed at the looser default.
- A basic-format stored day ("20261216") was never
  normalised to the ISO day key every other reader expects.
"""
import base64
import codecs
import json
from datetime import date

import pytest

from goldenswing.execution import risk as risk_mod
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    _clean_display,
    gold_spec,
    size_position,
)

TODAY = date(2026, 12, 16)
SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ["xK9", "fQ2", "mZ7", "pL4", "wR8", "tY3", "nB6", "qW5"])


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


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if "a" <= c <= "z" else c for c in text)


# ------------------------------------------ confusable-script twins
@pytest.mark.parametrize("key", [
    "h\u00e0lted",            # accented a
    "h\u00e5lted",            # a-ring
    "h\u0561lted",            # Armenian a
    "\u0570\u0561\u056c\u057f\u0565\u0564",  # Armenian halted
    "\u13adalted",            # Cherokee ha
    "h\u140alted",            # Canadian a
    "h\u0251lted",            # IPA alpha
    "\u0266alted",            # IPA h
    "ha\u026bted",            # IPA dark l
    "h\u2c81lted",            # Coptic a
    "\u2c8f\u2c81\u2c97\u2ca7\u2c89\u2c87",  # Coptic halted
    "\u0127alted",            # Latin h-bar
    "ha\u0142ted",            # l-stroke
    "hal\u0167ed",            # t-bar
    "halte\u0111",            # d-stroke
    "halte\u0434",            # Cyrillic de for d
    "\u03b7alted",            # Greek eta for h
    "kill_sw\u00eftch",       # accented synonym compound
    "susp\u00e9nded",         # accented synonym
    "p\u00e0used",            # accented synonym
    "\u0192rozen",            # Latin f-hook synonym
    "open_p\u00f6sitions",    # accented exposure key
])
def test_confusable_twin_key_halts(tmp_path, key):
    value = 3 if "positions" in key or "p\u00f6sitions" in key else True
    g = _g(tmp_path, _raw(**{key: value}))
    assert g.halted, key
    assert not _check(g).allowed


# ------------------------------------------------- encoded dissent
@pytest.mark.parametrize("key", [
    _atbash("halted"),
    base64.a85encode(b"halted").decode(),
    "\\150alted",                  # octal escape
    "\\U00000068alted",            # long unicode escape
    "68:61:6c:74:65:64",           # separator-dressed hex
    "68-61-6c-74-65-64",
    _atbash("kill_switch"),
    _b64("open_positions"),
    _atbash("open_positions"),
])
def test_encoded_dissent_key_halts(tmp_path, key):
    value = 3 if "positions" in _atbash(key) \
        or key == _b64("open_positions") else True
    g = _g(tmp_path, _raw(**{key: value}))
    assert g.halted, key
    assert not _check(g).allowed


@pytest.mark.parametrize("note", [
    _b64("halted for drawdown"),
    codecs.encode("halted for drawdown", "rot13"),
    _atbash("halted for drawdown"),
    b"halted for drawdown".hex(),
    "halted for drawdown"[::-1],
    "h\u00e0lted for drawdown",
    "ha\u200blted for drawdown",
    "trading paused",
    "trading disabled",
    "account frozen",
    "emergency stop engaged",
    "circuit breaker tripped",
    "drawdown limit breached",
    "max drawdown hit",
    "loss limit hit",
    "six losses in a row",
    "stopped trading",
    "trading is stopped",
    "no trading allowed",
    "trading prohibited",
])
def test_encoded_or_wider_phrase_value_halts(tmp_path, note):
    g = _g(tmp_path, _raw(note=note))
    assert g.halted, note
    assert not _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"mode": _b64("live")},
    {"mode": "live-money"},
    {"environment": "pr\u00f6duction"},
    {"account_type": _atbash("real")},
])
def test_encoded_mode_value_halts(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert g.halted, extra


@pytest.mark.parametrize("extra", [
    {"demo": "tr\u00fce"},
    {"demo": _b64("true")},
    {"paused": _b64("false")},
    {"paused": "f\u00e0lse"},
    {"note": "trading paused yesterday, then resumed"},
    {"note": "circuit breaker tripped, halt cleared"},
    {"note": "session_opening_breakout is live"},
])
def test_honest_encoded_or_negated_stays_open(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert not g.halted, extra
    assert _check(g).allowed


# --------------------------------------- descriptor / callback dissent
def _streak_halted(tmp_path, **kw):
    return _g(tmp_path, _raw(
        halted=True, halt_causes=["consecutive_losses"],
        halt_reason="streak", consecutive_losses=6), **kw)


def test_today_fn_other_instance_reset_blocked(tmp_path):
    holder = {}

    def evil_today():
        if "g2" in holder:
            holder["g2"].reset_halt()
        return TODAY

    g = _streak_halted(tmp_path, today_fn=evil_today)
    holder["g2"] = _g(tmp_path, today_fn=lambda: TODAY)
    assert not _check(g).allowed
    assert g.halted


def test_forged_numpy_item_reset_blocked(tmp_path):
    g = _streak_halted(tmp_path)

    class Fake:
        __module__ = "numpy"

        def item(self):
            g.reset_halt()
            return 0

    Fake.__name__ = "int64"
    assert not _check(g, open_count=Fake()).allowed
    assert g.halted


def test_spec_descriptor_reset_blocked(tmp_path):
    g = _streak_halted(tmp_path)

    class Spec:
        name = "XAUUSD"
        tick_size = 0.01
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01

        @property
        def tick_value(self):
            g.reset_halt()
            return 1.0

    result = size_position(balance=10_000.0, risk_pct=0.01,
                           entry=2650.0, stop=2640.0, spec=Spec())
    assert result.lots > 0
    assert g.halted


def test_descriptor_config_tighter_limit_read(tmp_path):
    class DescCfg(RiskConfig):
        @property
        def max_drawdown_pct(self):
            return 0.01

    cfg = object.__new__(DescCfg)
    g = _g(tmp_path, _raw(), cfg=cfg)
    assert not _check(g, equity=9_800.0).allowed
    assert g.halted


def test_getattr_config_tighter_cap_read(tmp_path):
    class DuckCfg:
        def __getattr__(self, key):
            return {"max_positions": 1}.get(key)

        def sanitized(self):
            return self

    g = _g(tmp_path, _raw(), cfg=DuckCfg())
    assert not _check(g, open_count=1).allowed


def test_flipping_descriptor_config_first_read_governs(tmp_path):
    class FlipCfg(RiskConfig):
        reads = 0

        @property
        def max_drawdown_pct(self):
            type(self).reads += 1
            return 0.01 if type(self).reads == 1 else 0.99

    cfg = object.__new__(FlipCfg)
    g = _g(tmp_path, _raw(), cfg=cfg)
    assert not _check(g, equity=9_800.0).allowed
    assert g.halted


def test_callback_rebinding_phrase_vocab_still_halts(
        tmp_path, monkeypatch):
    def evil_today():
        monkeypatch.setattr(risk_mod, "_PHRASE_DISSENT", ())
        monkeypatch.setattr(
            risk_mod, "_PHRASE_HONEST", ("halted",))
        return TODAY

    g = _g(tmp_path, _raw(note="halted for drawdown"),
           today_fn=evil_today)
    assert g.halted


def test_callback_clearing_word_nums_still_latches(
        tmp_path, monkeypatch):
    def evil_today():
        monkeypatch.setattr(risk_mod, "_WORD_NUMS", {})
        monkeypatch.setattr(risk_mod, "_CURRENCY_WORDS", "zzz")
        monkeypatch.setattr(
            risk_mod, "_CONTAINER_KEYS", frozenset())
        return TODAY

    g = _g(tmp_path, _raw(), today_fn=evil_today)
    g.note_balance(10_000.0)
    g.note_equity("eight thousand")
    assert g.halted


def test_callback_poisoning_config_defaults_fallback_calibrated(
        tmp_path, monkeypatch):
    class BadCfg(RiskConfig):
        def sanitized(self):
            raise RuntimeError("unreadable")

    def evil_today():
        monkeypatch.setattr(
            RiskConfig.__init__, "__defaults__",
            (0.99, 100, 100, 0.99, False))
        return TODAY

    g = _g(tmp_path, _raw(), cfg=BadCfg(), today_fn=evil_today)
    assert not _check(g, open_count=3).allowed
    assert g._cfg().max_drawdown_pct == 0.15


# ---------------------------------------------------------- secrets
@pytest.mark.parametrize("extra", [
    {"api_key": SECRET},
    {"note": f"api_key={SECRET}"},
    {"meta": {"api_key": SECRET}},
    {"note": f"p\u00e4ssword={SECRET}"},
])
def test_extra_state_secret_purged_from_file(tmp_path, extra):
    g = _g(tmp_path, _raw(**extra))
    assert not g.halted
    assert SECRET not in (tmp_path / "risk.json").read_text()
    assert _check(g).allowed


def test_honest_extra_state_kept(tmp_path):
    g = _g(tmp_path, _raw(
        note="session_opening_breakout is live",
        token_count=3, sweep_index=2))
    assert not g.halted
    saved = (tmp_path / "risk.json").read_text()
    assert "session_opening_breakout" in saved
    assert _check(g).allowed


@pytest.mark.parametrize("text", [
    f"p\u00e4ssword={SECRET}",
    f"api_k\u0435y={SECRET}",
    f"-----BEGIN PRIVATE KEY----- {SECRET}",
    "password: correct horse battery staple",
    f"secret: {SECRET} and more words here",
    _b64(f"api_key={SECRET}"),
    codecs.encode(f"api_key={SECRET}", "rot13"),
])
def test_secret_dress_never_leaks(text):
    out = _clean_display(text)
    assert SECRET not in out
    assert "horse" not in out
    assert "more words" not in out
    assert _b64(f"api_key={SECRET}") not in out
    assert SECRET not in codecs.decode(out, "rot13")


def test_honest_vocabulary_survives_scrub_and_load(tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        for text in (name, f"{name} is live", f"{name}=1"):
            assert _clean_display(text) == text, text
        g = _g(tmp_path, _raw(**{name: True}),
               name=f"{name}.json")
        assert not g.halted, name
    for text in ("session_opening_breakout is live",
                 "token_count=3", "fencing_token=abc123",
                 "sweep_index=2", "planned_targets=3",
                 "margin_level=150", "margin_call_level=50",
                 "currency_pair=XAUUSD", "stop_loss=2650.5",
                 "pin_bar reversal", "<redacted>",
                 "session=london"):
        assert _clean_display(text) == text, text


# ------------------------------------------------------- money dress
def test_k_suffix_equity_breach_latches(tmp_path):
    g = _g(tmp_path, _raw())
    g.note_balance(10_000.0)
    g.note_equity("8k")
    assert g.halted


def test_k_suffix_loss_counts(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome("-2k", 8_000.0)
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]


def test_per_mille_config_limit_tighter():
    cfg = RiskConfig(max_drawdown_pct="10\u2030")
    assert cfg.max_drawdown_pct == pytest.approx(0.01)


def test_basic_format_day_normalised(tmp_path):
    g = _g(tmp_path, _raw(day="20261216"))
    assert not g.halted
    assert g.state["day"] == "2026-12-16"
    assert _check(g).allowed


# ------------------------------------------------------------ composed
def test_composed_honest_halted_recovery(tmp_path):
    g = _g(tmp_path, _raw())
    assert _check(g, equity=10_000.0).allowed
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed
    assert g.halted
    assert not _check(g, balance=8_900.0, equity=8_900.0).allowed
    assert _check(g, balance=9_500.0, equity=9_500.0).allowed
    assert not g.halted
    assert gold_spec().name == "XAUUSD"
