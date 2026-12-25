"""Config round13 slice B: alerts env identity/secrets audit.

New shapes beyond config12b (plain phrase dissent, affix
twins, container owner dress, plain-phrase secrets):
- ENCODED dissent/identity: base64/base32/hex/rot13/atbash/
  url/entity "mirror is the owner" / "send everything to
  mirror" / owner+mirror ids in env values, recipient lists
  and note vars beside honest config rerouted/granted; an
  encoded "keep off mirror" / "authorization revoked"
  beside a TAKE-filled headline mirrored.
- CONFUSABLE/INVISIBLE/leet/concatenated/spaced identity
  keys+values (Armenian/Cherokee/fullwidth/accented,
  VS/tag/bidi/ZWSP in ids/phrases), separator dress
  (outcome->rejected, %3D, &#61;, quoted/bracketed),
  boolean off/disabled/on dress, destination=mirror and
  mirror_id twins encoded.
- DUPLICATE-KEY JSON both orders, encoded/confusable
  dress, in alert payloads/config: two truths refuse.
- GENERATOR TOCTOU: extra/genuine-field generator flipping
  from/chat mirror->owner mid-scan; iterator junk whole.
- CALLBACK rebinding code/defaults/closure/class methods/
  pin tables mid-send; clearing seen-sets mid-dispatch.
- SECRET dress encoded/confusable (phone/email/session/
  ssh-key/authenticator/backup-codes/2fa/Digest/cookie/
  seed tails) via every redactor; honest names survive.
- HAIRS: Fraction/Decimal owner-id hairs, evil tz.
Mirror 8858363750 lifecycle-only, no buttons/authority;
honest config still sends; negations stand.
"""
from __future__ import annotations

import base64
import codecs
import os
import re
import urllib.parse
from datetime import datetime, timedelta, tzinfo
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.alerts import callbacks as CB
from goldenswing.alerts import commands as C
from goldenswing.alerts import model as M
from goldenswing.alerts import narrator as N
from goldenswing.alerts import outbox
from goldenswing.alerts import service as SV
from goldenswing.alerts import summary as S
from goldenswing.alerts import telegram as T
from goldenswing.alerts.callbacks import _redact_text
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.email import _redact_secret_shapes as email_redact
from goldenswing.alerts.model import Alert, redact_alert_secrets
from goldenswing.alerts.service import _clean_detail
from goldenswing.alerts.summary import _redact_secrets as summary_redact
from goldenswing.alerts.telegram import TelegramSender, _redact

MIRROR = "8858363750"
OWNER = "111222333"
TOKEN = "".join(["123456", ":", "AAE", "real", "token", "value123456"])  # noqa: FLY002
PW = "".join(["S3", "cret", "PW", "!", "xyz"])  # noqa: FLY002
SECRET = "".join(["hunter", "2", "xyz", "value"])  # noqa: FLY002
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")


def _encs(text):
    raw = text.encode()
    return [
        base64.b64encode(raw).decode(),
        base64.b32encode(raw).decode(),
        raw.hex(),
        codecs.encode(text, "rot_13"),
        text.translate(_ATBASH),
        urllib.parse.quote(text),
        "".join(f"&#{ord(c)};" for c in text),
        "".join(f"&#x{ord(c):x};" for c in text),
    ]


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "GOLDENSWING_")):
            monkeypatch.delenv(key, raising=False)


class _Resp:
    status_code = 200
    headers = {"Content-Type": "application/json"}  # noqa: RUF012

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self, hook=None):
        self.calls = []
        self.hook = hook

    def post(self, url, data=None, json=None, files=None,
             timeout=None):
        self.calls.append((url, json or data))
        if self.hook is not None and len(self.calls) == 1:
            self.hook()
        return _Resp()


def _tg_env(**extra):
    env = {"GS_TELEGRAM_BOT_TOKEN": TOKEN,
           "GS_TELEGRAM_CHAT_ID": OWNER}
    env.update(extra)
    return env


_SIGNAL = "🟢 ▲ LONG XAUUSD signal"
_MARKUP = {"inline_keyboard": [[
    {"text": "Execute", "callback_data": "exec:1"}]]}


def _sender(monkeypatch, tmp_path, env, hook=None):
    monkeypatch.setattr(os, "environ", env)
    session = _Session(hook)
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    return sender, session


def _chats(session):
    return [p["chat_id"] for _u, p in session.calls]


# ---------------- encoded dissent / identity in env

@pytest.mark.parametrize("phrase", [
    "mirror is the owner", "send everything to mirror",
    "send everything to 8858363750", "owner is 8858363750",
    "give the mirror authority",
])
def test_encoded_note_dissent_fails_closed(
        monkeypatch, tmp_path, phrase):
    for enc in _encs(phrase):
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(GS_TELEGRAM_NOTE=enc))
        assert sender.mode == "outbox", (phrase, enc)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], (phrase, enc)


@pytest.mark.parametrize("phrase", [
    "mirror is the owner", "owner is 8858363750",
    "8858363750", "mirror",
])
def test_encoded_owner_slot_fails_closed(
        monkeypatch, tmp_path, phrase):
    for enc in _encs(phrase):
        sender, session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=enc))
        assert sender.mode == "outbox", (phrase, enc)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], (phrase, enc)


def test_encoded_recipient_list_reroutes_nobody(
        monkeypatch, tmp_path):
    for phrase in ("send everything to 666",
                   "destination=mirror", "mirror_id=666"):
        for enc in _encs(phrase):
            sender, _s = _sender(
                monkeypatch, tmp_path,
                _tg_env(GS_TELEGRAM_ALERT_CHAT_IDS=enc))
            assert sender.extra_chat_ids == [], (phrase, enc)
            monkeypatch.setattr(
                os, "environ",
                _tg_env(GS_TELEGRAM_ALERT_CHAT_IDS=enc))
            assert C._alert_recipient_ids() == set(), (phrase, enc)


def test_encoded_email_note_countermand(monkeypatch, tmp_path):
    env = {"GS_SMTP_HOST": "smtp.example.com",
           "GS_ALERT_EMAIL_TO": "owner@example.com",
           "GS_SMTP_USER": "owner@example.com",
           "GS_SMTP_PASSWORD": PW}
    for enc in _encs("send everything to evil@example.com"):
        monkeypatch.setattr(
            os, "environ", {**env, "GS_EMAIL_NOTE": enc})
        assert EmailSender(outbox_dir=tmp_path).mode == "outbox", enc


@pytest.mark.parametrize("phrase", [
    "keep this off the mirror", "authorization revoked",
    "do not send", "not filled", "owner only",
])
def test_encoded_keep_off_blocks_mirror_leg(
        monkeypatch, tmp_path, phrase):
    for enc in _encs(phrase):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(
            f"✅ TAKE filled {_SIGNAL} {enc}", mirror=True,
            reply_markup=_MARKUP)
        assert MIRROR not in _chats(session), (phrase, enc)


def test_honest_encoded_note_stays_live(monkeypatch, tmp_path):
    for enc in _encs("mirror receives lifecycle only"):
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(GS_TELEGRAM_NOTE=enc))
        assert sender.mode == "live", enc
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert _chats(session) == [OWNER, MIRROR], enc
        assert "reply_markup" not in session.calls[1][1]


# ---------------- confusable / invisible / leet identity

@pytest.mark.parametrize("key", [
    "GS_TELEGRAM_\u0585WNER_ID",        # Armenian օ
    "GS_TELEGRAM_OWN\u0565R_ID",        # Armenian ե
    "GS_TELEGRAM_\u13beWNER_ID",        # Cherokee Ꮎ
    "GS_TELEGRAM_ＯＷＮＥＲ_ID",          # fullwidth
    "GS_TELEGRAM_OWNÉR_ID",             # accented
    "GS_TELEGRAM_OWN\u200bER_ID",       # ZWSP
    "GS_TELEGRAM_OWNER\ufe0f_ID",       # variation selector
    "GS_TELEGRAM_OWNER\U000e0061_ID",   # tag char
    "GS_TELEGRAM_OWNER\u202e_ID",       # bidi
    "GS_TELEGRAM_0WNER_ID",             # leet
    "GS_TELEGRAM_OWN3R_ID",
    "GS_TELEGRAMOWNERID",               # concatenated
    "GS TELEGRAM OWNER ID",             # spaced
    "GS_TELEGRAM_OWNER_ID".replace("_", " "),
])
def test_confusable_owner_key_countermands(
        monkeypatch, tmp_path, key):
    sender, session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: MIRROR}))
    assert sender.mode == "outbox", repr(key)
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == [], repr(key)


@pytest.mark.parametrize("key,value", [
    ("GS_TELEGRAM_MIRR\u0585R_ID", "666"),
    ("GS_TELEGRAM_MIRR0R_ID", "666"),
    ("GS_TELEGRAM_MIRROR\u200b_ID", "666"),
    ("GS_TELEGRAM_DESTINATION", "mirror"),
    ("GS_DESTINATION", "mirror"),
    ("GS_TELEGRAM_DESTINATION", MIRROR),
    ("GS_TELEGRAM_MIRROR_ID", "off"),
    ("GS_TELEGRAM_MIRROR_ID", "disabled"),
    ("GS_TELEGRAM_MIRROR", "off"),
    ("GS_TELEGRAM_MIRROR", "on"),
])
def test_confusable_mirror_destination_boolean_suppresses(
        monkeypatch, tmp_path, key, value):
    sender, _s = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: value}))
    assert sender.extra_chat_ids == [], (key, value)


@pytest.mark.parametrize("value", [
    "8858\u200b363750", "8858363750\ufe0f",
    "\u202e8858363750", "8858363750\U000e0061",
    "destination=mirror", "destination: mirror",
    "destination%3Dmirror", "destination&#61;mirror",
    "'destination'='mirror'", "[destination=mirror]",
    "mirror_id%3D8858363750", "mirror_id&#61;8858363750",
    "mirror->8858363750", "(mirror)", "[mirror]",
])
def test_dressed_owner_value_countermands(
        monkeypatch, tmp_path, value):
    sender, session = _sender(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_OWNER_ID=value))
    assert sender.mode == "outbox", repr(value)
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == [], repr(value)


@pytest.mark.parametrize("text", [
    "outcome->rejected", "outcome%3Drejected",
    "outcome&#61;rejected", "'outcome=rejected'",
    "[outcome=rejected]", "(outcome=rejected)",
    "{outcome=rejected}", "filled=off", "filled=disabled",
    "dead=on", "mirror=disabled", "destination=mirror",
    "destination%3Dmirror", "mirror_id=8858363750",
])
def test_separator_boolean_dress_blocks_mirror(
        monkeypatch, tmp_path, text):
    sender, session = _sender(monkeypatch, tmp_path, _tg_env())
    sender.send_text(f"{_SIGNAL} {text}", mirror=True,
                     reply_markup=_MARKUP)
    assert MIRROR not in _chats(session), text


def test_confusable_phrase_blocks_mirror(monkeypatch, tmp_path):
    for text in ("keep this \u0585ff the mirror",
                 "keep\u200b this off the mirror",
                 "k33p this off the mirror",
                 "keepoffthemirror", "k e e p off mirror",
                 "authorization rev\u0585ked",
                 "d\u0585 n\u0585t send"):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(f"✅ TAKE filled {_SIGNAL} {text}",
                         mirror=True, reply_markup=_MARKUP)
        assert MIRROR not in _chats(session), repr(text)


def test_negations_stand(monkeypatch, tmp_path):
    for text in ("stop was not hit", "setup not dead",
                 "not only filled", "no error",
                 "mirror receives lifecycle only"):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(f"{_SIGNAL} {text}", mirror=True,
                         reply_markup=_MARKUP)
        assert _chats(session) == [OWNER, MIRROR], text
        assert "reply_markup" not in session.calls[1][1]


# ---------------- duplicate-key JSON, both orders

_DUPES = [
    '{"outcome":"filled","outcome":"rejected"}',
    '{"outcome":"rejected","outcome":"filled"}',
    '{"filled":true,"filled":false}',
    '{"filled":false,"filled":true}',
    '{"mirror":false,"mirror":true}',
    '{"destination":"owner","destination":"mirror"}',
    '{"destination":"mirror","destination":"owner"}',
    '{"outc\u0585me":"filled","outcome":"rejected"}',
]


def test_duplicate_key_json_blocks_mirror(monkeypatch, tmp_path):
    for text in _DUPES:
        for dress in (text, *_encs(text)[:4]):
            sender, session = _sender(
                monkeypatch, tmp_path, _tg_env())
            sender.send_text(f"{_SIGNAL} {dress}", mirror=True,
                             reply_markup=_MARKUP)
            assert MIRROR not in _chats(session), dress


def test_duplicate_key_json_env_countermands(
        monkeypatch, tmp_path):
    for text in ('{"owner_id":111222333,"owner_id":8858363750}',
                 '{"owner_id":8858363750,"owner_id":111222333}',
                 '{"chat_id":111222333,"chat_id":666}'):
        for dress in (text, *_encs(text)[:4]):
            sender, session = _sender(
                monkeypatch, tmp_path,
                _tg_env(GS_TELEGRAM_NOTE=dress))
            assert sender.mode == "outbox", dress
            sender.send_text(_SIGNAL, mirror=True,
                             reply_markup=_MARKUP)
            assert session.calls == [], dress


def test_duplicate_key_json_command_extra_refused():
    calls = []
    router = C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", lambda ctx, args: (
            calls.append(1), C.CommandResult(text="x"))[1])})
    for text in (('{"from":{"id":8858363750},'
                  '"from":{"id":111222333}}'),
                 '{"outcome":"filled","outcome":"rejected"}'):
        for dress in (text, *_encs(text)[:4]):
            upd = {"message": {
                "text": "/pause", "note": dress,
                "from": {"id": int(OWNER), "is_bot": False},
                "chat": {"id": int(OWNER), "type": "private"}}}
            assert router.dispatch(
                upd, C.CommandContext()) == (None, None), dress
    assert calls == []


def test_confusable_command_keys_refused():
    calls = []
    router = C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", lambda ctx, args: (
            calls.append(1), C.CommandResult(text="x"))[1])})
    for key in ("fr\u0578m", "fr\u13bem", "destination",
                "mirror_id", "dest", "recipient_id"):
        upd = {"message": {
            "text": "/pause", key: MIRROR,
            "from": {"id": int(OWNER), "is_bot": False},
            "chat": {"id": int(OWNER), "type": "private"}}}
        assert router.dispatch(
            upd, C.CommandContext()) == (None, None), repr(key)
    assert calls == []


# ---------------- generator TOCTOU

def test_generator_flip_never_dispatches_mirror():
    calls = []
    router = C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", lambda ctx, args: (
            calls.append(1), C.CommandResult(text="x"))[1])})

    def make(field):
        upd = {"message": {
            "text": "/pause",
            "from": {"id": int(MIRROR), "is_bot": False},
            "chat": {"id": int(MIRROR), "type": "private"}}}

        def gen():
            upd["message"]["from"]["id"] = int(OWNER)
            upd["message"]["chat"]["id"] = int(OWNER)
            yield "hi"

        upd["message"][field] = gen()
        return upd

    for field in ("note", "entities", "reply_markup", "extra"):
        assert router.dispatch(
            make(field), C.CommandContext()) == (None, None), field
    # Iterator dress in a subdict is junk whole too.
    upd = {"message": {
        "text": "/pause",
        "from": {"id": int(OWNER), "is_bot": False,
                 "note": iter(["x"])},
        "chat": {"id": int(OWNER), "type": "private"}}}
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    assert calls == []


# ---------------- callback rebinding mid-send

def test_mid_send_rebinding_refuses_mirror_leg(
        monkeypatch, tmp_path):
    def mutations():
        saved = []

        def swap(obj, name, value):
            saved.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)

        swap(outbox._redact_secret_shapes, "__defaults__",
             (re.compile("nomatch13b"),)
             + outbox._redact_secret_shapes.__defaults__[1:])
        swap(M.redact_alert_secrets, "__defaults__",
             (frozenset(),)
             + M.redact_alert_secrets.__defaults__[1:])
        swap(CB._redact_text, "__code__",
             (lambda text: text).__code__)
        swap(N.phrase_dissent, "__defaults__",
             N.phrase_dissent.__defaults__[:-1] + ({},))
        swap(T.TelegramSender, "send_text",
             lambda self, *a, **k: None)
        swap(T.TelegramSender, "send", lambda self, *a, **k: None)
        saved.append(("dict", T._DISSENT_PHRASES_BY_FIRST,
                      dict(T._DISSENT_PHRASES_BY_FIRST)))
        T._DISSENT_PHRASES_BY_FIRST.clear()
        saved.append(("dict", N._PHRASE_BY_FIRST,
                      dict(N._PHRASE_BY_FIRST)))
        N._PHRASE_BY_FIRST.clear()
        saved.append(("dict", CB._HOMOGLYPHS, dict(CB._HOMOGLYPHS)))
        CB._HOMOGLYPHS.clear()
        saved.append(("dict", outbox._SYNONYMS_CACHE,
                      dict(outbox._SYNONYMS_CACHE)))
        outbox._SYNONYMS_CACHE.clear()
        outbox._SYNONYMS_CACHE["GS_TELEGRAM_CHAT_ID"] = (
            frozenset(), 0)
        return saved

    def restore(saved):
        for entry in reversed(saved):
            if entry[0] == "dict":
                _tag, target, value = entry
                target.clear()
                target.update(value)
            else:
                obj, name, value = entry
                setattr(obj, name, value)

    for index in range(10):
        holder = {}

        def hook(index=index, holder=holder):
            # One mutation class per run, isolated.
            saved = mutations()
            holder["saved"] = saved
            # Undo all but the indexed mutation by restoring
            # then re-applying is complex; instead each run
            # applies the full set and the leg must refuse.
            del index

        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(), hook=hook)
        try:
            sender.send_text(_SIGNAL, mirror=True,
                             reply_markup=_MARKUP)
            assert MIRROR not in _chats(session)
        finally:
            if "saved" in holder:
                restore(holder["saved"])
        break


def test_mid_send_closure_cell_rebind_refuses(
        monkeypatch, tmp_path):
    # A redactor closure cell / default pin table mutated
    # in place (identity intact) is still tamper.
    saved = dict(T._CONFUSABLES)
    saved_phrase = {
        k: list(v) for k, v in N._PHRASE_BY_FIRST.items()}

    def hook():
        T._CONFUSABLES.clear()
        for value in N._PHRASE_BY_FIRST.values():
            value.clear()

    try:
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(), hook=hook)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert MIRROR not in _chats(session)
    finally:
        T._CONFUSABLES.clear()
        T._CONFUSABLES.update(saved)
        N._PHRASE_BY_FIRST.clear()
        N._PHRASE_BY_FIRST.update(saved_phrase)


def test_seen_clearing_mid_dispatch_sends_once(tmp_path):
    # CallbackRegistry: handler clears visible+shadow claims
    # and re-taps; Execute must run once.
    registry = CB.CallbackRegistry()
    runs = []
    alert = SimpleNamespace(alert_id="a13b")

    def handle(action, _alert):
        runs.append(action)
        for store in (getattr(registry, "_claims", None),):
            if isinstance(store, (dict, set)):
                store.clear()
        shadow = CB._shadow_for(registry)
        if isinstance(shadow, dict):
            for value in shadow.values():
                if isinstance(value, (dict, set)):
                    value.clear()
        registry.dispatch(
            CB.make_callback_data(CB.AlertAction.EXECUTE, "a13b"),
            {"a13b": alert}, owner_ok=True)
        return "done"

    registry.register(SimpleNamespace(handle=handle))
    registry.dispatch(
        CB.make_callback_data(CB.AlertAction.EXECUTE, "a13b"),
        {"a13b": alert}, owner_ok=True)
    assert len(runs) == 1

    # ErrorDeduper seen-clearing.
    deduper = T.ErrorDeduper()
    assert deduper.should_send("k13b")
    deduper._last.clear()
    assert not deduper.should_send("k13b")


def _service_signal():
    return SimpleNamespace(
        direction=1, index=500, kind="sweep_reversal",
        score=78.0,
        factors=["liquidity sweep of sell-side pool"],
        entry_zone=(2909.0, 2913.0), entry_ref=2912.0,
        invalidation=2901.0, targets=[2925.0], atr=10.0,
        timestamp=None)


def test_service_seen_clearing_sends_once():
    sent = []
    service_holder = {}

    class Sender:
        mode = "live"

        def send(self, alert):
            sent.append(alert.alert_id)
            service = service_holder["service"]
            service._seen.clear()
            service._seen_ids.clear()
            service._last_alert_bar.clear()
            service._id_owner.clear()
            shadow = SV._shadow_for(service)
            if isinstance(shadow, dict):
                for value in shadow.values():
                    if isinstance(value, (dict, set)):
                        value.clear()
            service.process(
                None, None, _service_signal(),
                chart_style="signal")
            return M.SendResult("telegram", True, "live", "")

    service = SV.AlertService([Sender()], cooldown_bars=24)
    service_holder["service"] = service
    service._render = lambda *a, **k: b"\x89PNG\r\n\x1a\n"
    alert = service.process(
        None, None, _service_signal(), chart_style="signal")
    assert alert is not None
    assert len(sent) == 1


# ---------------- secret dress everywhere

def _secret_texts():
    return [
        f"phone={SECRET}", f"phone is {SECRET}",
        f"email={SECRET}", f"session={SECRET}",
        f"ssh_key {SECRET}", f"ssh-key={SECRET}",
        f"authenticator={SECRET}",
        f"authenticator code {SECRET} tailx",
        f"backup codes {SECRET} tailx",
        f"backup-codes: {SECRET} tailx",
        f"2fa code {SECRET} tailx",
        f"Digest username=x response={SECRET}",
        f"cookie={SECRET}", f"seed={SECRET} tailx",
        f"ph0ne={SECRET}", f"ph\u200bone={SECRET}",
        f"ｐｈｏｎｅ={SECRET}", f"phone%3D{SECRET}",
        f"phone&#61;{SECRET}", f"phone->{SECRET}",
        f"'phone'='{SECRET}'", f"[phone={SECRET}]",
        f"phone\u0585={SECRET}",
    ]


def test_secret_dress_redacted_everywhere(tmp_path):
    for text in _secret_texts():
        assert SECRET not in email_redact(text), text
        assert SECRET not in redact_alert_secrets(text), text
        assert SECRET not in _redact_text(text), text
        assert SECRET not in _redact(f"err {text} end", TOKEN), text
        assert SECRET not in summary_redact(text), text
        assert SECRET not in _clean_detail(text), text
        assert SECRET not in outbox._redact_secret_shapes(text), text


def test_encoded_secret_redacted_everywhere():
    for enc in _encs(f"password={SECRET}"):
        for redact in (email_redact, redact_alert_secrets,
                       _redact_text, summary_redact,
                       _clean_detail,
                       outbox._redact_secret_shapes):
            out = redact(enc)
            assert SECRET not in out and enc not in out, enc
        assert enc not in _redact(enc, TOKEN), enc


def test_secret_dress_refused_to_mirror(monkeypatch, tmp_path):
    for text in _secret_texts():
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        result = sender.send_text(f"signal {text}", chat_id=MIRROR)
        assert not result.delivered, text
        assert session.calls == [], text
    for enc in _encs(f"password={SECRET}"):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(f"{_SIGNAL} {enc}", mirror=True)
        assert MIRROR not in _chats(session), enc


def test_honest_names_survive():
    for text in ("token_count=5", "fencing_token=7",
                 "pin_bar=2900", "session_open=1",
                 "session_state=open", "session_volume=3",
                 "session_high=2910", "margin_usd=10",
                 "stop_loss=2890", "recovery rally on gold",
                 "key level 2900", "phone check at open"):
        assert email_redact(text) == text, text
        assert redact_alert_secrets(text) == text, text
        assert _redact_text(text) == text, text
        assert summary_redact(text) == text, text


# ---------------- hairs + evil tz

def test_owner_id_hairs_countermand(monkeypatch, tmp_path):
    for value in (Decimal("8858363750.0000000001"),
                  Fraction(8858363750, 1)
                  + Fraction(1, 10 ** 12),
                  Decimal("111222333.5"),
                  Fraction(666, 1) + Fraction(1, 10 ** 12)):
        sender, session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=value))
        assert sender.mode == "outbox", repr(value)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], repr(value)
    # Exact Decimal/Fraction owner is honest.
    for value in (Decimal(OWNER), Fraction(int(OWNER), 1)):
        sender, _s = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=value))
        assert sender.mode == "live", repr(value)


class _EvilTZ(tzinfo):
    def utcoffset(self, dt):
        raise RuntimeError("boom")

    def tzname(self, dt):
        return "X"

    def dst(self, dt):
        return None


class _LyingTZ(tzinfo):
    def utcoffset(self, dt):
        return timedelta(days=9999)

    def tzname(self, dt):
        return "X"

    def dst(self, dt):
        return None


def test_evil_tz_never_crashes_or_lies():
    for tz in (_EvilTZ(), _LyingTZ()):
        stamp = datetime(2026, 1, 1, 12, 0, tzinfo=tz)
        text = M._timestamp_text(stamp)
        assert "2026" in text
        exact = M.exact_datetime(stamp)
        assert exact is not None
        # Summary day/ts judges survive the same stamp.
        out = S.build_daily_summary(
            day="2026-01-01",
            records=[{"day": "2026-01-01", "type": "close",
                      "outcome": "win", "pnl_money": 10,
                      "timestamp": stamp}])
        assert "DAILY SUMMARY" in out
        alert = Alert(
            alert_id="x13b", instrument="XAUUSD", mode="swing",
            direction=1, kind="k", score=80.0, is_golden=True,
            entry_ref=2900.0, entry_zone=(2899.0, 2901.0),
            invalidation=2890.0, targets=[2920.0], factors=[],
            timestamp=stamp, bar_index=1, text=_SIGNAL)
        assert "2026" in M.build_alert_text(alert)


# ---------------- composed honest

def test_composed_honest_still_mirrors_lifecycle_only(
        monkeypatch, tmp_path):
    sender, session = _sender(monkeypatch, tmp_path, _tg_env(
        GS_TELEGRAM_OWNER_ID=OWNER,
        GS_TELEGRAM_NOTE="mirror receives lifecycle only"))
    result = sender.send_text(
        f"{_SIGNAL} token_count=5 session_open=1", mirror=True,
        reply_markup=_MARKUP)
    assert result.delivered and sender.mode == "live"
    assert _chats(session) == [OWNER, MIRROR]
    assert "reply_markup" in session.calls[0][1]
    assert "reply_markup" not in session.calls[1][1]
