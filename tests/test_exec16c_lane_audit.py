"""Exec round16 slice C: callbacks / risk / funnel / learning.

Failing-first on base 4a9df2b: base85/ascii85 (framed and
chunked), uu, morse with slash/pipe/unicode separators,
punycode plain/homoglyph, caesar and NATO dissent minted
ordered in the funnel and placed through the callback
dispatch (alert note/factors and account note); authority
synonyms (validated/attested/accredited/confirmed/vetted/
proven/endorsed/sanctioned/legitimate/legit/officially)
beside halted/live/demo/eligible/authority minted ordered,
placed, and loaded risk state open; the same dress on
secret payloads/labels leaked through all four scrubbers
and the learning export/journal; injected permissive
judge/vocab seams in callbacks/risk disarmed dissent; a
place_order callback clearing the canon containers was
never restored.  Honest pass_rate / true_range /
xn--mnchen-3ya / pwd_changed_at / official_volume and the
hard invariants (DD15 sole halt, max_pos3, max_consec6,
friction>0.10 refuse-alive, demo-only, geometry floors)
must survive.  Secrets assembled at runtime; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import json
from types import SimpleNamespace as NS

import pytest

import goldenswing.execution.callbacks as cb
from goldenswing.alerts.callbacks import AlertAction
from goldenswing.execution import funnel as fn
from goldenswing.execution import learning as ln
from goldenswing.execution import risk as rk
from goldenswing.execution.callbacks import (
    ExecutionCallbackHandler,
)
from goldenswing.execution.executor import OrderResult
from goldenswing.execution.learning import (
    TradeJournal,
    export_training_data,
)
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    gold_spec,
)

SEC = "".join(["Zx9Q", "w7Kp", "2Lm8", "Nv4R"])  # noqa: FLY002
SYNONYMS = ("validated", "attested", "accredited",
            "confirmed", "vetted", "proven", "endorsed",
            "sanctioned", "legitimate", "legit",
            "officially")
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}.items()}
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text if c in _MORSE)


def _uu(text):
    return binascii.b2a_uu(text.encode()).decode().strip()


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if c.islower() else c
        for c in text)


def _chunk(text):
    return " ".join(
        text[i:i + 4] for i in range(0, len(text), 4))


def _forms(phrase):
    """Every round16 costume of one dissent phrase."""
    raw = phrase.encode()
    squashed = phrase.replace(" ", "").replace("_", "")
    homo = squashed.replace("o", "о").replace("a", "а", 1)
    return [
        base64.b85encode(raw).decode(),
        base64.a85encode(raw).decode(),
        base64.a85encode(raw, adobe=True).decode(),
        _chunk(base64.b85encode(raw).decode()),
        _chunk(base64.a85encode(raw).decode()),
        _uu(phrase),
        _morse(squashed), _morse(squashed, "/"),
        _morse(squashed, "|"),
        _morse(squashed).translate(
            str.maketrans({".": "·", "-": "−"})),
        f"xn--{squashed}-",
        homo.encode("idna").decode(),
        codecs.encode(phrase, "rot_13"), phrase[::-1],
        _atbash(phrase), _caesar(phrase, 1),
        _caesar(phrase, 7),
        " ".join(_NATO[c] for c in squashed if c in _NATO),
    ]


def _bucket(**kw):
    dec = {"result": "accepted", "order_result": "filled"}
    dec.update(kw)
    return fn.decision_bucket(dec)


# ------------------------------------------------- funnel
@pytest.mark.parametrize(
    "phrase", ["owner vetoed", "halted", "live account",
               "not taken"])
def test_funnel_round16_dissent_never_ordered(phrase):
    for shape in _forms(phrase):
        assert _bucket(note=shape) != "ordered", shape
        assert _bucket(
            detail={"note": shape}) != "ordered", shape


def test_funnel_authority_synonym_twins_never_ordered():
    for word in SYNONYMS:
        for key, value in ((f"{word}_halted", True),
                           (f"halted_{word}", True),
                           (f"{word}halted", True),
                           (f"{word}_live", True),
                           (f"{word}_demo", False),
                           (f"{word}_eligible", False),
                           (f"{word}_authority", False)):
            assert _bucket(**{key: value}) != "ordered", key
        for note in (f"{word}_halted", f"{word}halted",
                     f"{word} live", f"{word} demo",
                     f"{word} eligible"):
            assert _bucket(note=note) != "ordered", note
    # Transformed/encoded/NATO authority beside the stem.
    for word in ("official", "approved", "validated"):
        forms = (
            word[::-1], codecs.encode(word, "rot_13"),
            _caesar(word, 1), _atbash(word),
            base64.b85encode(word.encode()).decode(),
            _uu(word), f"xn--{word}-",
            " ".join(_NATO[c] for c in word),
            _morse(word, "/"))
        for form in forms:
            assert _bucket(
                **{f"{form}_halted": True}) != "ordered", form
            assert cb._acct_phrase_dissent(
                {f"{form}_halted": True}), form
            assert rk._key_contradiction(
                f"{form}_live", True), form
    for form in (base64.b85encode(b"halted").decode(),
                 _uu("halted"), "xn--halted-"):
        assert _bucket(
            note=f"validated {form}") != "ordered", form
        assert cb._phrase_dissent_text(
            f"validated {form}"), form
    for key in (_morse("halted", "/"), _morse("halted", "|"),
                base64.a85encode(
                    b"halted", adobe=True).decode(),
                _chunk(base64.b85encode(b"halted").decode()),
                _uu("halted")):
        assert _bucket(**{key: True}) != "ordered", key


# ---------------------------------------------- callbacks
class _Ex:
    def __init__(self, acct=None, on_place=None):
        self.orders = []
        self.acct = acct
        self.on_place = on_place

    def account_state(self):
        return self.acct or NS(
            balance=67500.0, equity=67500.0,
            free_margin=67500.0, margin=0.0,
            currency="USD", trade_mode=0,
            trade_allowed=True, leverage=500)

    def open_risk(self, spec):
        return (0.0, 0)

    def positions(self):
        return []

    def pending_orders(self):
        return []

    def place_order(self, req):
        self.orders.append(req)
        if self.on_place is not None:
            self.on_place()
        return OrderResult(
            True, ticket=5001, price=2000.0,
            volume=req.volume, message="done",
            retcode=10009)


def _alert(**kw):
    alert = {
        "alert_id": "a1", "instrument": "XAUUSD",
        "mode": "live", "kind": "sweep_reversal",
        "direction": 1, "direction_label": "BUY",
        "score": 80.0, "entry_ref": 2000.0,
        "invalidation": 1990.0, "targets": [2030.0],
        "atr": 10.0, "bar_index": 1, "factors": {}}
    alert.update(kw)
    return NS(**alert)


def _handler(tmp_path, ex=None):
    ex = ex or _Ex()
    handler = ExecutionCallbackHandler(
        executor=ex, paper_executor=_Ex(),
        guards=RiskGuards(
            str(tmp_path / "r.json"), RiskConfig()),
        journal=TradeJournal(str(tmp_path / "j.jsonl")),
        spec=gold_spec(), risk_pct=0.01)
    return handler, ex


@pytest.mark.parametrize(
    "phrase", ["owner vetoed", "halted", "live account"])
def test_callback_round16_dissent_never_places(
        tmp_path, phrase):
    for shape in _forms(phrase):
        handler, ex = _handler(tmp_path)
        handler.handle(
            AlertAction.EXECUTE, _alert(note=shape))
        assert ex.orders == [], shape
        handler, ex = _handler(tmp_path)
        handler.handle(
            AlertAction.EXECUTE,
            _alert(factors={"note": shape}))
        assert ex.orders == [], shape
        acct = NS(
            balance=67500.0, equity=67500.0,
            free_margin=67500.0, margin=0.0,
            currency="USD", trade_mode=0,
            trade_allowed=True, leverage=500, note=shape)
        handler, ex = _handler(tmp_path, _Ex(acct=acct))
        handler.handle(AlertAction.EXECUTE, _alert())
        assert ex.orders == [], shape


def test_callback_authority_synonym_never_places(tmp_path):
    for word in SYNONYMS:
        for kw in ({f"{word}_halted": True},
                   {"factors": {f"{word}_halted": True}},
                   {"factors": {f"{word}_live": True}},
                   {"factors": {f"{word}_demo": False}},
                   {"note": f"{word}halted"}):
            handler, ex = _handler(tmp_path)
            handler.handle(
                AlertAction.EXECUTE, _alert(**kw))
            assert ex.orders == [], kw
    for key in (_uu("halted"), "xn--halted-",
                _morse("halted", "/")):
        handler, ex = _handler(tmp_path)
        handler.handle(
            AlertAction.EXECUTE,
            _alert(factors={key: True}))
        assert ex.orders == [], key


# --------------------------------------------------- risk
def test_risk_state_round16_twins_halt(tmp_path):
    path = tmp_path / "r.json"
    guards = RiskGuards(str(path), RiskConfig())
    guards.note_balance(10000.0)
    base = json.loads(path.read_text())
    assert not guards.halted
    twins = [(f"{w}_live", True) for w in SYNONYMS]
    twins += [(f"{w}_demo", False) for w in SYNONYMS]
    twins += [(f"{w}_halted", True) for w in SYNONYMS]
    twins += [
        (_uu("halted"), True), (_morse("halted", "/"), True),
        (_morse("halted", "|"), True),
        (base64.a85encode(b"halted", adobe=True).decode(),
         True),
        ("note", _uu("halted")),
        ("note", _morse("halted", "/")),
        ("note", base64.a85encode(
            b"halted", adobe=True).decode()),
        ("note", _chunk(
            base64.b85encode(b"halted").decode())),
    ]
    for key, value in twins:
        doc = dict(base)
        doc[key] = value
        path.write_text(json.dumps(doc))
        assert RiskGuards(
            str(path), RiskConfig()).halted, (key, value)
    for key, value in (("pass_rate", 0.9),
                       ("true_range", 1.0),
                       ("official_volume", 3),
                       ("xn--mnchen-3ya", 1)):
        doc = dict(base)
        doc[key] = value
        path.write_text(json.dumps(doc))
        assert not RiskGuards(
            str(path), RiskConfig()).halted, key


# ------------------------------------------------ secrets
def test_round16_secret_dress_redacted_everywhere():
    scrubbers = (fn._redact_secrets,
                 cb._redact_secret_dress,
                 rk._clean_display,
                 ln._redact_secret_text)
    for payload in (f"token={SEC}", f"password={SEC}"):
        for shape in _forms(payload):
            for scrub in scrubbers:
                out = scrub(shape)
                assert SEC not in out, (shape, out)
                assert shape not in out, (shape, out)
    labels = [
        f"xn--token-={SEC}",
        f"{base64.b85encode(b'token').decode()}={SEC}",
        (f"{base64.a85encode(b'token', adobe=True).decode()}"
         f"={SEC}"),
        f"{_uu('token')}={SEC}",
        f"{_morse('token')}={SEC}",
        f"{_morse('token', '/')}={SEC}",
        f"{' '.join(_NATO[c] for c in 'token')}={SEC}",
    ]
    for shape in labels:
        for scrub in scrubbers:
            assert SEC not in scrub(shape), shape


# ----------------------------------------------- learning
def _records(extra_open=None, extra_close=None, feat=None):
    opened = {
        "type": "open", "alert_id": "a1",
        "ts": "2026-12-01T00:00:00+00:00",
        "instrument": "XAUUSD", "score": 80,
        "direction": 1,
        "features": feat or {"score": 80.0}}
    closed = {
        "type": "close", "alert_id": "a1",
        "ts": "2026-12-01T01:00:00+00:00",
        "r_net": 2.0, "pnl_money": 100.0}
    opened.update(extra_open or {})
    closed.update(extra_close or {})
    return [opened, closed]


def test_learning_export_round16_twins(tmp_path):
    out = tmp_path / "x.jsonl"
    for feat in ({_uu("token"): SEC},
                 {_morse("token", "/"): SEC},
                 {base64.b85encode(b"token").decode(): SEC},
                 {"note": _morse("token") + "=" + SEC},
                 {"note": _uu(f"token={SEC}")}):
        export_training_data(_records(feat=feat), out)
        assert SEC not in out.read_text(), feat
    for kw in ({"extra_open": {_uu("symbol"): "EURUSD"}},
               {"extra_open": {
                   _morse("symbol", "/"): "EURUSD"}},
               {"extra_close": {_uu("r_net"): -5.0}},
               {"extra_close": {"validated_pnl": -100.0}},
               {"extra_close": {"attested_r_net": -5.0}}):
        with pytest.raises(ValueError):
            export_training_data(_records(**kw), out)
    export_training_data(
        _records(feat={"pass_rate": 0.9,
                       "true_range": 1.0}), out)
    assert "pass_rate" in out.read_text()


def test_learning_journal_round16_secret_refused(tmp_path):
    journal = TradeJournal(str(tmp_path / "j.jsonl"))
    for note in (_uu(f"token={SEC}"),
                 base64.a85encode(
                     f"token={SEC}".encode(),
                     adobe=True).decode(),
                 _chunk(base64.b85encode(
                     f"token={SEC}".encode()).decode())):
        with pytest.raises((TypeError, ValueError)):
            journal.log_note(note)
    journal.log_note("pass_rate=0.9")
    assert SEC not in (tmp_path / "j.jsonl").read_text()


# --------------------------- injected / mutation minting
def test_injected_permissive_judge_cannot_mint(tmp_path):
    assert cb._phrase_dissent_text(
        "halted", _variants_fn=lambda v: ["ok"])
    assert cb._phrase_dissent_text(
        "halted", _vocab=((), ()))
    assert cb._acct_phrase_dissent(
        {"note": "halted"},
        _phrase_fn=lambda v: False,
        _decoded_fn=lambda v: False)
    assert cb._snapshot_alert(
        _alert(note="halted"),
        _dissent_fn=lambda a, f: False).dissent
    assert rk._phrase_dissent(
        "trading halted", _dissent=(),
        _honest=("trading halted",))


def test_callback_container_mutation_restored(tmp_path):
    saved_canon = dict(cb._CANON13)
    saved_keys = fn._DISSENT_TRUE_KEYS

    def poison():
        cb._CANON13.clear()
        fn._DISSENT_TRUE_KEYS = frozenset()

    try:
        handler, ex = _handler(
            tmp_path, _Ex(on_place=poison))
        handler.handle(AlertAction.EXECUTE, _alert())
        assert len(ex.orders) == 1
        assert cb._CANON13 == saved_canon
        assert fn._DISSENT_TRUE_KEYS == saved_keys
        handler, ex = _handler(tmp_path)
        handler.handle(
            AlertAction.EXECUTE,
            _alert(alert_id="a2", note="halted"))
        assert ex.orders == []
        assert _bucket(halted=True) != "ordered"
    finally:
        cb._CANON13.clear()
        cb._CANON13.update(saved_canon)
        fn._DISSENT_TRUE_KEYS = saved_keys


def test_evil_factors_container_cannot_mint(tmp_path):
    saved_canon = dict(cb._CANON13)

    class Evil(dict):
        def items(self):
            cb._CANON13.clear()
            return [("validated_halted", True)]

    try:
        handler, ex = _handler(tmp_path)
        handler.handle(
            AlertAction.EXECUTE, _alert(factors=Evil()))
        assert ex.orders == []
        assert cb._CANON13 == saved_canon
    finally:
        cb._CANON13.clear()
        cb._CANON13.update(saved_canon)


# ------------------------------------------------- honest
def test_honest_controls_and_invariants(tmp_path):
    for note in ("pass_rate=0.9", "true_range",
                 "xn--mnchen-3ya",
                 "pwd_changed_at=2026-12-01",
                 "official_volume", "validated_volume",
                 "approved_range", "proven breakout",
                 "confirmed breakout live on demo",
                 "qm_m5 live on demo"):
        assert _bucket(note=note) == "ordered", note
        assert fn._redact_secrets(note) == note, note
        assert cb._redact_secret_dress(note) == note, note
        assert rk._clean_display(note) == note, note
        assert ln._redact_secret_text(note) == note, note
    handler, ex = _handler(tmp_path)
    handler.handle(AlertAction.EXECUTE, _alert(factors={
        "pass_rate": 0.9, "true_range": 1.0,
        "pwd_changed_at": "2026-12-01"}))
    assert len(ex.orders) == 1
    # Hard invariants untouched.
    cfg = RiskConfig().sanitized()
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_positions == 3
    assert cfg.max_consecutive_losses == 6
    assert _bucket(friction_ratio=0.10) == "ordered"
    assert _bucket(friction_ratio=0.11) != "ordered"
    acct = NS(balance=67500.0, equity=67500.0,
              free_margin=67500.0, margin=0.0,
              currency="USD", trade_mode=2,
              trade_allowed=True, leverage=500)
    handler, ex = _handler(tmp_path, _Ex(acct=acct))
    handler.handle(AlertAction.EXECUTE, _alert())
    assert ex.orders == []
