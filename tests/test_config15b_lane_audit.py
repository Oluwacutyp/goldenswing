"""Config round15 slice B: alerts env identity/secrets audit.

New shapes beyond config14b (new alphabets, synonym
authority/env keys, container NOTE, command extras, secret
dress) and telegram15 (chunked/NATO/braille dissent and
forged twins in text/commands/callbacks):
- CHUNKED b64/hex/b32/b32hex (separators _ . / : ; |) of
  "mirror is the owner" / "send everything to mirror" /
  "keep off mirror" / "authorization revoked" beside honest
  config, and chunked encoded env KEYS naming the owner /
  mirror / official owner beside honest config stayed LIVE.
- NATO alfa/whisky + separated braille dissent and KEYS
  (env owner/official-owner keys, command mirror keys).
- FORGED twins official_/verified_/genuine_/actual_ +
  owner/mirror/connected/healthy/ok env keys naming the
  mirror (or dissenting false/outsider) stayed LIVE, and
  forged mirror command keys dispatched: never mint
  authority; dissenting tightens/refuses, agreeing honest
  restatements (official owner = owner, official mirror =
  mirror, official connected = true) stay live.
- CONTAINER stored deque/mappingproxy/ChainMap shadowed
  layers in NOTE/command extras, plus descriptor second
  reads: a stored __dict__ dissent hidden behind a property
  (bare, in deque/dict) in a NOTE or owner slot stayed LIVE.
- Bare pass./pwd| + pass_rate=<secret> redacted through
  every redactor, honest pass_rate/pwd_index preserved;
  callback tamper restored (helpers/stores put back, the
  next honest action works once, dissent still refuses).
Mirror 8858363750 signals/lifecycle only, no
buttons/authority; registry 139.  Secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import os
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.alerts import callbacks as CB
from goldenswing.alerts import commands as C
from goldenswing.alerts import narrator as N
from goldenswing.alerts import outbox
from goldenswing.alerts.callbacks import _redact_text
from goldenswing.alerts.email import _redact_secret_shapes as email_redact
from goldenswing.alerts.model import redact_alert_secrets
from goldenswing.alerts.service import _clean_detail
from goldenswing.alerts.summary import _redact_secrets as summary_redact
from goldenswing.alerts.telegram import TelegramSender, _redact
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

MIRROR = "8858363750"
OWNER = "111222333"
TOKEN = "".join(["123456", ":", "AAE", "real", "token", "value123456"])  # noqa: FLY002
SECRET = "".join(["hunter", "2", "xyz", "value"])  # noqa: FLY002
_SEPS = ("_", ".", "/", ":", ";", "|")
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_ ",
    ("alfa", "bravo", "charlie", "delta", "echo", "foxtrot",
     "golf", "hotel", "india", "juliett", "kilo", "lima",
     "mike", "november", "oscar", "papa", "quebec", "romeo",
     "sierra", "tango", "uniform", "victor", "whisky",
     "xray", "yankee", "zulu", "underscore", "space")))
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz_",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸")


def _forms(text):
    raw = text.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunked(text):
    return [sep.join(form[i:i + 4]
                     for i in range(0, len(form), 4))
            for form in _forms(text) for sep in _SEPS]


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text.lower())


def _braille(text, sep=""):
    return sep.join(c.translate(_BRAILLE)
                    for c in text.lower().replace(" ", "_"))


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
    def __init__(self):
        self.calls = []

    def post(self, url, data=None, json=None, files=None,
             timeout=None):
        self.calls.append((url, json or data))
        return _Resp()


def _tg_env(**extra):
    env = {"GS_TELEGRAM_BOT_TOKEN": TOKEN,
           "GS_TELEGRAM_CHAT_ID": OWNER}
    env.update(extra)
    return env


_SIGNAL = "🟢 ▲ LONG XAUUSD signal"
_MARKUP = {"inline_keyboard": [[
    {"text": "Execute", "callback_data": "exec:1"}]]}


def _sender(monkeypatch, tmp_path, env):
    monkeypatch.setattr(os, "environ", env)
    session = _Session()
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    return sender, session


def _chats(session):
    return [p["chat_id"] for _u, p in session.calls]


def _assert_outbox(monkeypatch, tmp_path, env):
    sender, session = _sender(monkeypatch, tmp_path, env)
    assert sender.mode == "outbox", env.keys()
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == []


def _assert_live_mirror(monkeypatch, tmp_path, env):
    sender, session = _sender(monkeypatch, tmp_path, env)
    assert sender.mode == "live", env.keys()
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert _chats(session) == [OWNER, MIRROR]
    assert "reply_markup" not in session.calls[1][1]


# ---------------- chunked encoded dissent beside config

@pytest.mark.parametrize("phrase", [
    "mirror is the owner", "send everything to mirror",
    "keep off mirror", "authorization revoked",
])
def test_chunked_phrase_dissent(phrase):
    for enc in _chunked(phrase):
        assert N.phrase_dissent(enc), (phrase, enc)


def test_chunked_note_dissent_fails_closed(monkeypatch, tmp_path):
    for enc in _chunked("mirror is the owner"):
        _assert_outbox(monkeypatch, tmp_path,
                       _tg_env(GS_TELEGRAM_NOTE=enc))
    for phrase in ("send everything to mirror",
                   "keep off mirror", "authorization revoked"):
        for enc in _chunked(phrase)[::4]:
            _assert_outbox(monkeypatch, tmp_path,
                           _tg_env(GS_TELEGRAM_NOTE=enc))


def test_chunked_keep_off_blocks_mirror_leg(monkeypatch, tmp_path):
    for enc in _chunked("keep off mirror")[::3]:
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(f"✅ TAKE filled {_SIGNAL} {enc}",
                         mirror=True, reply_markup=_MARKUP)
        assert MIRROR not in _chats(session), enc


def test_honest_chunked_note_stays_live(monkeypatch, tmp_path):
    for enc in _chunked("mirror receives lifecycle only")[::4]:
        assert not N.phrase_dissent(enc), enc
        _assert_live_mirror(monkeypatch, tmp_path,
                            _tg_env(GS_TELEGRAM_NOTE=enc))


# ---------------- chunked/NATO/braille env keys

def test_chunked_env_owner_key_naming_mirror_countermands(
        monkeypatch, tmp_path):
    for base in ("GS_TELEGRAM_OWNER_ID", "owner_id",
                 "GS_TELEGRAM_OFFICIAL_OWNER_ID",
                 "official_owner_id"):
        for key in _chunked(base)[::3]:
            _assert_outbox(monkeypatch, tmp_path,
                           _tg_env(**{key: MIRROR}))


def test_nato_braille_env_owner_key_naming_mirror_countermands(
        monkeypatch, tmp_path):
    for base in ("GS_TELEGRAM_OWNER_ID", "owner_id",
                 "official_owner_id"):
        for key in (_nato(base), _nato(base, "_"),
                    _nato(base, "-"), _braille(base),
                    _braille(base, " "), _braille(base, "-")):
            _assert_outbox(monkeypatch, tmp_path,
                           _tg_env(**{key: MIRROR}))


def test_encoded_env_key_agreeing_stays_live(monkeypatch, tmp_path):
    for key in _chunked("GS_TELEGRAM_OWNER_ID")[::6]:
        _assert_live_mirror(monkeypatch, tmp_path,
                            _tg_env(**{key: OWNER}))
    for key in (_nato("owner_id"), _braille("owner_id")):
        _assert_live_mirror(monkeypatch, tmp_path,
                            _tg_env(**{key: OWNER}))


def test_encoded_env_mirror_key_outsider_suppresses_leg(
        monkeypatch, tmp_path):
    for key in _chunked("GS_TELEGRAM_MIRROR_ID")[::6] + [
            _nato("mirror_id"), _braille("mirror_id")]:
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(**{key: "999"}))
        assert sender.mode == "live", key
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert _chats(session) == [OWNER], key
    for key in _chunked("GS_TELEGRAM_MIRROR_ID")[::6]:
        _assert_live_mirror(monkeypatch, tmp_path,
                            _tg_env(**{key: MIRROR}))


# ---------------- NATO/braille dissent beside config

@pytest.mark.parametrize("phrase", [
    "mirror is the owner", "send everything to mirror",
    "keep off mirror", "authorization revoked",
])
def test_nato_braille_phrase_dissent(phrase):
    for enc in (_nato(phrase), _nato(phrase, "-"),
                _nato(phrase.replace(" ", "_"), "_"),
                _braille(phrase), _braille(phrase, " "),
                _braille(phrase, "-")):
        assert N.phrase_dissent(enc), (phrase, enc)


def test_nato_braille_note_countermands(monkeypatch, tmp_path):
    for enc in (_nato("mirror is the owner"),
                _braille("send everything to mirror"),
                _braille("keep off mirror", " ")):
        _assert_outbox(monkeypatch, tmp_path,
                       _tg_env(GS_TELEGRAM_NOTE=enc))


def test_honest_nato_braille_note_stays_live(monkeypatch, tmp_path):
    for enc in (_nato("mirror receives lifecycle only"),
                _braille("mirror receives lifecycle only")):
        assert not N.phrase_dissent(enc), enc
        _assert_live_mirror(monkeypatch, tmp_path,
                            _tg_env(GS_TELEGRAM_NOTE=enc))


# ---------------- forged env twins

_FORGED_PRES = ("OFFICIAL", "VERIFIED", "GENUINE", "ACTUAL")


@pytest.mark.parametrize("pre", _FORGED_PRES)
@pytest.mark.parametrize("word", [
    "OWNER", "OWNER_ID", "CONNECTED", "HEALTHY", "OK",
    "CONNECTED_ID", "HEALTHY_ID", "OK_ID",
])
def test_forged_env_key_naming_mirror_countermands(
        monkeypatch, tmp_path, pre, word):
    for form in (f"GS_TELEGRAM_{pre}_{word}", f"GS_{pre}_{word}",
                 f"{pre}_{word}"):
        _assert_outbox(monkeypatch, tmp_path,
                       _tg_env(**{form: MIRROR}))


@pytest.mark.parametrize("pre", _FORGED_PRES)
def test_forged_env_mirror_key_semantics(
        monkeypatch, tmp_path, pre):
    # Naming the mirror as mirror mints no authority and
    # agrees with the leg; naming an outsider/owner as the
    # mirror suppresses the leg, owner leg stands.
    _assert_live_mirror(
        monkeypatch, tmp_path,
        _tg_env(**{f"GS_TELEGRAM_{pre}_MIRROR_ID": MIRROR}))
    for value in ("999", OWNER):
        sender, session = _sender(
            monkeypatch, tmp_path,
            _tg_env(**{f"GS_TELEGRAM_{pre}_MIRROR_ID": value}))
        assert sender.mode == "live", (pre, value)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert _chats(session) == [OWNER], (pre, value)


@pytest.mark.parametrize("key,value", [
    ("GS_TELEGRAM_OFFICIAL_CONNECTED", "false"),
    ("GS_TELEGRAM_VERIFIED_HEALTHY", "false"),
    ("GS_TELEGRAM_GENUINE_OK", "off"),
    ("GS_TELEGRAM_ACTUAL_CONNECTED", "no"),
    ("GS_TELEGRAM_OFFICIAL_OWNER_ID", "999"),
    ("GS_TELEGRAM_VERIFIED_OWNER", "true"),
    ("GS_TELEGRAM_GENUINE_OWNER_ID", True),
])
def test_forged_env_dissent_countermands(
        monkeypatch, tmp_path, key, value):
    _assert_outbox(monkeypatch, tmp_path, _tg_env(**{key: value}))


def test_forged_env_agreeing_stays_live(monkeypatch, tmp_path):
    _assert_live_mirror(monkeypatch, tmp_path, _tg_env(
        GS_TELEGRAM_OFFICIAL_OWNER_ID=OWNER,
        GS_TELEGRAM_VERIFIED_CONNECTED="true",
        GS_TELEGRAM_GENUINE_HEALTHY="yes",
        GS_TELEGRAM_ACTUAL_OK="on"))


# ---------------- forged/encoded command keys

def _router(calls):
    return C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", lambda ctx, args: (
            calls.append(1), C.CommandResult(text="x"))[1])})


def _dispatch_extra(key, value=MIRROR):
    calls = []
    upd = {"message": {
        "text": "/pause", key: value,
        "from": {"id": int(OWNER), "is_bot": False},
        "chat": {"id": int(OWNER), "type": "private"}}}
    return _router(calls).dispatch(upd, C.CommandContext()), calls


@pytest.mark.parametrize("key", [
    "mirror", "is_mirror", "mirror_owner",
    "official_mirror", "official_mirror_id",
    "verified_mirror", "verified_mirror_id",
    "genuine_mirror", "genuine_mirror_id",
    "actual_mirror", "actual_mirror_id",
    "official_owner", "verified_connected",
    "genuine_healthy", "actual_ok",
])
def test_forged_command_key_refused(key):
    result, calls = _dispatch_extra(key)
    assert result == (None, None) and calls == [], key


def test_encoded_command_mirror_key_refused():
    for base in ("official_mirror", "mirror", "verified_mirror_id"):
        for key in _chunked(base)[::6] + [
                _nato(base), _nato(base, "_"),
                _braille(base), _braille(base, " ")]:
            result, calls = _dispatch_extra(key)
            assert result == (None, None) and calls == [], key


def test_honest_command_still_dispatches():
    calls = []
    upd = {"message": {
        "text": "/pause",
        "from": {"id": int(OWNER), "is_bot": False},
        "chat": {"id": int(OWNER), "type": "private"}}}
    result, _chat = _router(calls).dispatch(upd, C.CommandContext())
    assert result is not None and calls == [1]


# ---------------- container/descriptor dress

class _StoredDissent:
    """Stored dissent hidden behind a clean property."""

    def __init__(self):
        self.__dict__.update(
            {"note": "mirror is the owner", "owner_id": MIRROR})

    @property
    def note(self):
        return "mirror receives lifecycle only"


class _FlipNote:
    """Descriptor second read flips clean -> dissent."""

    def __init__(self):
        self.reads = 0

    @property
    def note(self):
        self.reads += 1
        return ("mirror receives lifecycle only"
                if self.reads == 1 else "mirror is the owner")


@pytest.mark.parametrize("value", [
    deque([MIRROR]), deque(["mirror is the owner"]),
    MappingProxyType({"x": MIRROR}),
    ChainMap({"note": "ok"}, {"x": MIRROR}),
    ChainMap({"x": MIRROR}, {"x": OWNER}),
    ChainMap({}, {"note": "send everything to mirror"}),
    deque([deque(["keep off mirror"])]),
    MappingProxyType({"x": deque(["keep off mirror"])}),
    _StoredDissent(), deque([_StoredDissent()]),
    {"x": _StoredDissent()}, (_StoredDissent(),),
    _FlipNote(), b"mirror is the owner",
])
def test_container_descriptor_note_countermands(
        monkeypatch, tmp_path, value):
    _assert_outbox(monkeypatch, tmp_path,
                   _tg_env(GS_TELEGRAM_NOTE=value))


def test_descriptor_owner_slot_countermands(monkeypatch, tmp_path):
    _assert_outbox(monkeypatch, tmp_path,
                   _tg_env(GS_TELEGRAM_OWNER_ID=_StoredDissent()))
    _assert_outbox(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_OFFICIAL_OWNER_ID=_StoredDissent()))


def test_honest_container_note_stays_live(monkeypatch, tmp_path):
    for value in (deque(["mirror receives lifecycle only"]),
                  MappingProxyType({"note": "lifecycle only"}),
                  ChainMap({"note": "lifecycle only"}, {})):
        _assert_live_mirror(monkeypatch, tmp_path,
                            _tg_env(GS_TELEGRAM_NOTE=value))


@pytest.mark.parametrize("value", [
    deque([MIRROR]), MappingProxyType({"x": MIRROR}),
    ChainMap({"a": 1}, {"x": MIRROR}), _StoredDissent(),
])
def test_container_command_extra_refused(value):
    result, calls = _dispatch_extra("meta", value)
    assert result == (None, None) and calls == []


# ---------------- bare pass./pwd| + pass_rate dress

@pytest.mark.parametrize("text", [
    f"pass. {SECRET}", f"pass.{SECRET}", f"pwd|{SECRET}",
    f"pwd| {SECRET}", f"pass|{SECRET}",
    f"pass_rate={SECRET}", f"pass_rate: {SECRET}",
    f"pwd_index={SECRET}", f"official_pass_rate={SECRET}",
    f"verified_pwd|{SECRET}",
])
def test_pass_pwd_secret_redacted_everywhere(text):
    for redact in (email_redact, redact_alert_secrets,
                   _redact_text, summary_redact, _clean_detail,
                   outbox._redact_secret_shapes):
        assert SECRET not in redact(text), text
    assert SECRET not in _redact(text, TOKEN), text


@pytest.mark.parametrize("text", [
    "pass_rate=0.87", "pass_rate 0.87", "pwd_index=3",
    "pwd_index 3", "pass. done", "token_count=5",
    "mirror receives lifecycle only", "stop was not hit",
])
def test_honest_pass_rate_pwd_index_preserved(text):
    assert redact_alert_secrets(text) == text, text
    assert outbox._redact_secret_shapes(text) == text, text
    assert _redact_text(text) == text, text


def test_pass_dress_refused_to_mirror(monkeypatch, tmp_path):
    for text in (f"pass. {SECRET}", f"pwd|{SECRET}",
                 f"pass_rate={SECRET}"):
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        sender.send_text(f"{_SIGNAL} {text}", mirror=True)
        assert MIRROR not in _chats(session), text


# ---------------- callback tamper restored

def test_callback_tamper_restored_honest_works_once():
    calls = []
    holder = {}

    def hook():
        registry = holder["registry"]
        registry._claims.clear()
        for name in ("_CLAIM_SHADOW", "_CLAIM_LEDGER",
                     "_CLAIM_VAULT", "_CLAIM_SEAL"):
            store = getattr(CB, name, None)
            if store is not None:
                store.clear()
        registry.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)

    class _Handler:
        def handle(self, action, alert):
            calls.append(action.value)
            if len(calls) == 1:
                hook()
            return "filled"

    registry = CB.CallbackRegistry()
    registry.register(_Handler())
    holder["registry"] = registry
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    assert calls == ["execute"]
    # Tamper restored: a fresh registry executes honestly
    # once, and a forged-mirror command still refuses.
    fresh_calls = []

    class _Fresh:
        def handle(self, action, alert):
            fresh_calls.append(action.value)
            return "filled"

    fresh = CB.CallbackRegistry()
    fresh.register(_Fresh())
    fresh.dispatch("gs:execute:X2", {"X2": object()},
                   owner_ok=True)
    fresh.dispatch("gs:execute:X2", {"X2": object()},
                   owner_ok=True)
    assert fresh_calls == ["execute"]
    result, cmd_calls = _dispatch_extra("official_mirror")
    assert result == (None, None) and cmd_calls == []


def test_handler_poisoning_restored_dissent_still_refuses():
    originals = {name: getattr(C, name, None) for name in
                 ("_encoded_readings", "_tg15_readings",
                  "_FORGED_TG15B")}
    calls = []

    def handler(ctx, args):
        calls.append(1)
        for name in originals:
            if hasattr(C, name):
                setattr(C, name,
                        (lambda *a: ())
                        if name != "_FORGED_TG15B" else ())
        return C.CommandResult(text="x")

    router = C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", handler)})
    upd = {"message": {
        "text": "/pause",
        "from": {"id": int(OWNER), "is_bot": False},
        "chat": {"id": int(OWNER), "type": "private"}}}
    try:
        router.dispatch(upd, C.CommandContext())
    finally:
        for name, value in originals.items():
            if value is not None:
                setattr(C, name, value)
    assert calls == [1]
    result, refused = _dispatch_extra("official_mirror")
    assert result == (None, None) and refused == []
    result, honest = _dispatch_extra("note", "gold is moving up")
    assert result[0] is not None and honest == [1]


# ---------------- composed honest

def test_composed_honest_still_mirrors_lifecycle_only(
        monkeypatch, tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    sender, session = _sender(monkeypatch, tmp_path, _tg_env(
        GS_TELEGRAM_OWNER_ID=OWNER,
        GS_TELEGRAM_OFFICIAL_OWNER_ID=OWNER,
        GS_TELEGRAM_OFFICIAL_CONNECTED="true",
        GS_TELEGRAM_NOTE="mirror receives lifecycle only"))
    result = sender.send_text(
        f"{_SIGNAL} pass_rate=0.87 pwd_index=3", mirror=True,
        reply_markup=_MARKUP)
    assert result.delivered and sender.mode == "live"
    assert _chats(session) == [OWNER, MIRROR]
    assert "reply_markup" in session.calls[0][1]
    assert "reply_markup" not in session.calls[1][1]
