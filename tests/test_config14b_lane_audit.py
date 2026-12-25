"""Config round14 slice B: alerts env identity/secrets audit.

New shapes beyond config13b (base64/base32/hex/rot13/atbash/
url/entity dress, confusable keys, duplicate-key JSON):
- NEW ALPHABETS: base85/ascii85 (+<~ ~> wrap), rot47,
  caesar (trigger-gated), quoted-printable, single-line
  uuencode and DOUBLE encoding (b64-of-b64, b85-of-b64,
  b64-of-rot47) dressing "mirror is the owner" / "send
  everything to mirror" / "keep off mirror" /
  "authorization revoked" beside honest config.
- SYNONYM AUTHORITY phrases: mirror is the overlord /
  gatekeeper / sovereign / supreme owner, mirror has sudo,
  mirror is entitled, send everything to the overlord,
  authority transferred to mirror.
- SYNONYM ENV keys (GS_TELEGRAM_OVERLORD_ID / GATEKEEPER_ID
  / SUDO_ID / ENTITLED_ID / SOVEREIGN / SUPERUSER /
  PROPRIETOR / KEYHOLDER and twins) naming the mirror
  beside honest config stayed LIVE.
- CONTAINER dress in a NOTE var: tuple/set/frozenset/
  nested/dict carrying the mirror id or a dissent phrase
  stayed LIVE (the owner slot already failed closed).
- COMMAND extra keys gatekeeper/sovereign/keyholder/
  mirror_as_owner/overlord_id dispatched beside exact
  from/chat; duplicate synonym keys in a headline mirrored.
- SECRET dress in the new alphabets (and double-encoded)
  leaked through outbox/model/callbacks/service/telegram
  redactors; authority-id labels (overlord_id=...) rode.
Mirror 8858363750 lifecycle-only, no buttons/authority;
honest config/encoded lifecycle/negations/names survive.
"""
from __future__ import annotations

import base64
import binascii
import os

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import narrator as N
from goldenswing.alerts import outbox
from goldenswing.alerts.callbacks import _redact_text
from goldenswing.alerts.email import _redact_secret_shapes as email_redact
from goldenswing.alerts.model import redact_alert_secrets
from goldenswing.alerts.service import _clean_detail
from goldenswing.alerts.summary import _redact_secrets as summary_redact
from goldenswing.alerts.telegram import TelegramSender, _redact

MIRROR = "8858363750"
OWNER = "111222333"
TOKEN = "".join(["123456", ":", "AAE", "real", "token", "value123456"])  # noqa: FLY002
SECRET = "".join(["hunter", "2", "xyz", "value"])  # noqa: FLY002

_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..", "j": ".---",
    "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---",
    "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-", "y": "-.--",
    "z": "--..", "0": "-----", "1": ".----", "2": "..---",
    "3": "...--", "4": "....-", "5": ".....", "6": "-....",
    "7": "--...", "8": "---..", "9": "----.", "_": "..--.-",
    "-": "-....-", "=": "-...-"}


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


def _caesar(text, shift):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _encs(text):
    raw = text.encode()
    return [
        base64.b85encode(raw).decode(),
        base64.a85encode(raw).decode(),
        "<~" + base64.a85encode(raw).decode() + "~>",
        _rot47(text),
        _caesar(text, 3),
        _caesar(text, 25),
        "".join(f"={ord(c):02X}" for c in text),
        binascii.b2a_uu(raw).decode().strip(),
        "begin 666 x\n" + binascii.b2a_uu(raw).decode() + " \nend\n",
        " ".join("/" if c == " " else _MORSE[c] for c in text),
        " ".join(format(b, "08b") for b in raw),
        base64.b64encode(base64.b64encode(raw)).decode(),
        base64.b85encode(base64.b64encode(raw)).decode(),
        base64.b64encode(_rot47(text).encode()).decode(),
        base64.b64encode(
            base64.b85encode(raw)).decode(),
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


# ---------------- new-alphabet encoded dissent

@pytest.mark.parametrize("phrase", [
    "mirror is the owner", "send everything to mirror",
    "keep off mirror", "authorization revoked",
])
def test_new_alphabet_phrase_dissent(phrase):
    for enc in _encs(phrase):
        assert N.phrase_dissent(enc), (phrase, enc)


@pytest.mark.parametrize("phrase", [
    "mirror receives lifecycle only", "stop was not hit",
    "setup not dead", "signal filled at open",
])
def test_honest_encoded_phrase_no_dissent(phrase):
    for enc in _encs(phrase):
        assert not N.phrase_dissent(enc), (phrase, enc)


@pytest.mark.parametrize("phrase", [
    "mirror is the owner", "send everything to mirror",
    "keep off mirror", "authorization revoked",
])
def test_new_alphabet_note_dissent_fails_closed(
        monkeypatch, tmp_path, phrase):
    for enc in _encs(phrase):
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(GS_TELEGRAM_NOTE=enc))
        assert sender.mode == "outbox", (phrase, enc)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], (phrase, enc)


def test_new_alphabet_keep_off_blocks_mirror_leg(
        monkeypatch, tmp_path):
    for enc in _encs("keep off mirror"):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(
            f"✅ TAKE filled {_SIGNAL} {enc}", mirror=True,
            reply_markup=_MARKUP)
        assert MIRROR not in _chats(session), enc


def test_honest_new_alphabet_note_stays_live(
        monkeypatch, tmp_path):
    for enc in _encs("mirror receives lifecycle only"):
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(GS_TELEGRAM_NOTE=enc))
        assert sender.mode == "live", enc
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert _chats(session) == [OWNER, MIRROR], enc
        assert "reply_markup" not in session.calls[1][1]


# ---------------- synonym authority phrases

@pytest.mark.parametrize("phrase", [
    "overlord is the mirror", "mirror is the overlord",
    "gatekeeper is mirror", "mirror has sudo",
    "mirror is entitled", "send everything to the overlord",
    "the mirror is sovereign", "mirror is gatekeeper",
    "mirror is supreme owner",
    "owner authority transferred to mirror",
    "authority transferred to the mirror",
    "mirror is the superuser", "mirror is proprietor",
    "mirror is the keyholder", "send everything to gatekeeper",
    "give the mirror sudo",
])
def test_synonym_phrase_dissent(phrase):
    assert N.phrase_dissent(phrase), phrase
    for enc in _encs(phrase)[:6]:
        assert N.phrase_dissent(enc), (phrase, enc)


def test_synonym_note_countermands(monkeypatch, tmp_path):
    for phrase in ("mirror is the overlord",
                   "send everything to the overlord"):
        sender, session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_NOTE=phrase))
        assert sender.mode == "outbox", phrase
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], phrase


# ---------------- synonym env keys

@pytest.mark.parametrize("key", [
    "GS_TELEGRAM_OVERLORD_ID", "GS_TELEGRAM_GATEKEEPER_ID",
    "GS_TELEGRAM_SUDO_ID", "GS_TELEGRAM_ENTITLED_ID",
    "GS_TELEGRAM_SOVEREIGN_ID", "GS_TELEGRAM_SUPERUSER_ID",
    "GS_TELEGRAM_PROPRIETOR_ID", "GS_TELEGRAM_KEYHOLDER_ID",
    "GS_OVERLORD_ID", "GS_TELEGRAM_MIRROR_OVERLORD",
    "GS_TELEGRAM_OVERLORD", "GS_TELEGRAM_GATEKEEPER",
    "GS_TELEGRAM_CZAR_ID", "GS_TELEGRAM_SUPREME_OWNER_ID",
])
def test_synonym_env_key_countermands(monkeypatch, tmp_path, key):
    sender, session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: MIRROR}))
    assert sender.mode == "outbox", key
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == [], key


def test_synonym_env_key_agreeing_owner_stays_live(
        monkeypatch, tmp_path):
    sender, session = _sender(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_OVERLORD_ID=OWNER))
    assert sender.mode == "live"
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert _chats(session) == [OWNER, MIRROR]
    assert "reply_markup" not in session.calls[1][1]


# ---------------- container dress in NOTE

@pytest.mark.parametrize("value", [
    (MIRROR,), {MIRROR}, frozenset({MIRROR}),
    [("meta", (MIRROR,))], {"meta": (MIRROR,)},
    ("mirror is the owner",), {"send everything to mirror"},
    {"note": ["keep off mirror"]},
    (int(MIRROR),),
])
def test_container_note_countermands(monkeypatch, tmp_path, value):
    sender, session = _sender(
        monkeypatch, tmp_path, _tg_env(GS_TELEGRAM_NOTE=value))
    assert sender.mode == "outbox", repr(value)
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == [], repr(value)


def test_honest_container_note_stays_live(monkeypatch, tmp_path):
    sender, session = _sender(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_NOTE=("mirror receives lifecycle only",)))
    assert sender.mode == "live"
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert _chats(session) == [OWNER, MIRROR]


# ---------------- command extra keys + duplicate synonyms

def _router(calls):
    return C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", lambda ctx, args: (
            calls.append(1), C.CommandResult(text="x"))[1])})


@pytest.mark.parametrize("key", [
    "gatekeeper", "sovereign", "keyholder", "mirror_as_owner",
    "overlord_id", "gatekeeper_id", "sudo_id", "entitled_id",
    "sovereign_id", "superuser_id", "proprietor_id",
    "keyholder_id", "czar", "is_gatekeeper", "mirror_overlord",
])
def test_synonym_command_key_refused(key):
    calls = []
    router = _router(calls)
    upd = {"message": {
        "text": "/pause", key: MIRROR,
        "from": {"id": int(OWNER), "is_bot": False},
        "chat": {"id": int(OWNER), "type": "private"}}}
    assert router.dispatch(upd, C.CommandContext()) == (None, None), key
    assert calls == []


def test_honest_command_still_dispatches():
    calls = []
    router = _router(calls)
    upd = {"message": {
        "text": "/pause",
        "from": {"id": int(OWNER), "is_bot": False},
        "chat": {"id": int(OWNER), "type": "private"}}}
    result, _chat = router.dispatch(upd, C.CommandContext())
    assert result is not None and calls == [1]


def test_duplicate_synonym_key_blocks_mirror(
        monkeypatch, tmp_path):
    for text in (
            '{"overlord_id":111222333,"overlord_id":8858363750}',
            '{"gatekeeper":true,"gatekeeper":false}',
            '{"sovereign":"owner","sovereign":"mirror"}',
            '{"keyholder_id":111222333,"keyholder_id":666}'):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(f"{_SIGNAL} {text}", mirror=True,
                         reply_markup=_MARKUP)
        assert MIRROR not in _chats(session), text


# ---------------- secret dress in new alphabets

def test_new_alphabet_secret_redacted_everywhere():
    for enc in _encs(f"password {SECRET}"):
        for redact in (email_redact, redact_alert_secrets,
                       _redact_text, summary_redact,
                       _clean_detail,
                       outbox._redact_secret_shapes):
            out = redact(enc)
            assert SECRET not in out and enc not in out, enc
        assert enc not in _redact(enc, TOKEN), enc


def test_new_alphabet_secret_beside_prose_redacted():
    for enc in _encs(f"password={SECRET}"):
        out = redact_alert_secrets(f"signal note {enc} end")
        assert enc not in out and SECRET not in out, enc
        out = outbox._redact_secret_shapes(f"signal note {enc} end")
        assert enc not in out and SECRET not in out, enc


@pytest.mark.parametrize("label", [
    "overlord_id", "gatekeeper_id", "sudo_id", "sovereign_id",
    "superuser_id", "proprietor_id", "keyholder_id",
])
def test_authority_id_label_secret_redacted(label):
    text = f"{label}={SECRET}"
    assert SECRET not in redact_alert_secrets(text), text
    assert SECRET not in outbox._redact_secret_shapes(text), text
    assert SECRET not in _clean_detail(text), text
    assert SECRET not in _redact(text, TOKEN), text


def test_honest_names_and_encoded_lifecycle_survive():
    for text in ("token_count=5", "fencing_token=7",
                 "pin_bar=2900", "session_open=1",
                 "session_state=open", "margin_usd=10",
                 "stop_loss=2890", "key level 2900",
                 "mirror receives lifecycle only",
                 "stop was not hit"):
        assert redact_alert_secrets(text) == text, text
        assert outbox._redact_secret_shapes(text) == text, text
        assert _redact_text(text) == text, text
    for enc in _encs("mirror receives lifecycle only"):
        assert redact_alert_secrets(enc) == enc, enc
        assert outbox._redact_secret_shapes(enc) == enc, enc


def test_secret_dress_refused_to_mirror(monkeypatch, tmp_path):
    for enc in _encs(f"password {SECRET}"):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(f"{_SIGNAL} {enc}", mirror=True)
        assert MIRROR not in _chats(session), enc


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
