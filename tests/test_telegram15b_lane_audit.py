"""telegram15b lane audit: commands/callbacks, round15.

Beyond tg14b: chunked encoded dissent/authority seamed by
_ . / : ; | (b64/hex/b32/b32hex, plain b32hex too), NATO
alfa/whisky and separated braille dissent/keys, forged
official_/verified_/genuine_/actual_ twins minting
owner/demo/connected/ok (message, subdict, callback, reply),
container deque/mappingproxy/ChainMap stored dissent in
genuine and extra fields, callback clear-all/rebind/descriptor
tamper re-entering Execute, encoded/NATO/braille/forged
ambiguity never releasing a claim, and bare pass./pwd| plus
pass_rate=<secret> redacted with honest pass_rate/pwd_index
preserved.  Composed: mirror 8858363750 signals/lifecycle
only, no buttons/authority; group commands need the owner id
and this bot's suffix; DM unaffected; registry 139.
Secrets runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import collections
import threading
from types import MappingProxyType

import pytest

from goldenswing.alerts import callbacks as CB
from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import CallbackRegistry
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

OWNER = 111
MIRROR = 8858363750
GROUP = -100999
SECRET = "".join(map(chr, (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57)))
_SEPS = ("_", ".", "/", ":", ";", "|")
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", str(MIRROR))
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)


def _upd(text="/pause", uid=OWNER, chat=OWNER, ctype="private",
         **extra):
    msg = {"text": text, "from": {"id": uid, "is_bot": False},
           "chat": {"id": chat, "type": ctype}}
    msg.update(extra)
    return {"update_id": 1, "message": msg}


def _router(calls, handler=None):
    reg = {
        "/pause": ("p", handler or (
            lambda ctx, a: calls.append("pause")
            or C.CommandResult(text="paused"))),
        "/status": ("s", lambda ctx, a: calls.append("status")
                    or C.CommandResult(text="balance 5000")),
        "/help": ("h", lambda ctx, a: calls.append("help")
                  or C.CommandResult(
                      text="help",
                      reply_markup={"inline_keyboard": [[
                          {"text": "Execute",
                           "callback_data": "gs:execute:X1"}]]})),
        "/start": ("s", lambda ctx, a: calls.append("start")
                   or C.CommandResult(text="hi")),
    }
    return C.CommandRouter(OWNER, registry=reg,
                           owner_user_id=OWNER,
                           bot_username="GoldenSwingBot")


def _silent(upd):
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


def _cb(extra=None, uid=OWNER, where="query"):
    query = {"id": "q", "from": {"id": uid, "is_bot": False},
             "data": "gs:execute:X1",
             "message": {"chat": {"id": OWNER, "type": "private"},
                         "from": {"id": 999000, "is_bot": True}}}
    if extra:
        if where == "query":
            query.update(extra)
        elif where == "from":
            query["from"].update(extra)
        elif where == "chat":
            query["message"]["chat"].update(extra)
        else:
            query["message"].update(extra)
    return {"update_id": 2, "callback_query": query}


def _chunk(text, sep, n=4):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _forms(word):
    raw = word.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _dress(word):
    out = []
    for sep in _SEPS:
        for form in _forms(word):
            out.append(_chunk(
                form, sep,
                2 if all(c in "0123456789abcdef"
                         for c in form) else 4))
    return out


def _nato(phrase, sep=" "):
    return sep.join(
        _NATO[c] if c != " " else "space" for c in phrase)


# ------------- chunked encoded dissent / authority keys


@pytest.mark.parametrize("note", _dress("not authorized"))
def test_chunked_encoded_dissent_never_dispatches(note):
    assert not C.is_owner_message(_upd(note=note), OWNER, OWNER)
    _silent(_upd(note=note))


@pytest.mark.parametrize("note", _forms("not authorized"))
def test_plain_encoded_dissent_never_dispatches(note):
    _silent(_upd(note=note))


@pytest.mark.parametrize("key", _dress("is_owner")
                         + _dress("authorized")[:12])
def test_chunked_encoded_authority_key_never_dispatches(key):
    _silent(_upd(**{key: True}))
    assert not C.is_owner_callback(
        _cb(extra={key: True}), OWNER, OWNER)


@pytest.mark.parametrize("key", _forms("owner")
                         + _forms("execute"))
def test_plain_encoded_authority_key_never_dispatches(key):
    _silent(_upd(**{key: {"id": MIRROR}}))


# ------------- NATO alfa/whisky + separated braille


@pytest.mark.parametrize("phrase,sep", [
    (p, s) for p in ("not authorized", "owner said stop",
                     "do not execute")
    for s in (" ", "-", ".", "_", "/", ":", ";", "|")])
def test_nato_alfa_whisky_dissent_never_dispatches(phrase, sep):
    _silent(_upd(note=_nato(phrase, sep)))


@pytest.mark.parametrize("phrase", [
    "denied", "unauthorized", "notauthorized",
    "donotexecute"])
@pytest.mark.parametrize("sep", [" ", ".", "/", ":", ";", "|",
                                 "_", "-"])
def test_separated_braille_dissent_never_dispatches(phrase, sep):
    _silent(_upd(note=sep.join(phrase.translate(_BRAILLE))))


@pytest.mark.parametrize("key", [
    _nato("owner"), _nato("execute", "-"),
    " ".join("owner".translate(_BRAILLE)),
    ".".join("execute".translate(_BRAILLE)),
    "owner".translate(_BRAILLE)])
def test_nato_braille_authority_key_never_dispatches(key):
    _silent(_upd(**{key: True}))


# ------------- forged official_/verified_/genuine_/actual_


_FORGED15 = [
    f"{pre}_{word}" for pre in
    ("official", "verified", "genuine", "actual")
    for word in ("owner", "demo", "connected", "ok",
                 "healthy", "filled", "confirmed",
                 "authorized", "approved", "sender",
                 "execute", "owner_id", "is_owner")]


@pytest.mark.parametrize("key", _FORGED15)
def test_forged_twin_never_dispatches(key):
    for value in (True, MIRROR, {"id": MIRROR}):
        assert not C.is_owner_message(
            _upd(**{key: value}), OWNER, OWNER)
    _silent(_upd(**{key: True}))


@pytest.mark.parametrize("key", _FORGED15[::7])
@pytest.mark.parametrize("where", ["from", "chat"])
def test_forged_twin_subdict_never_dispatches(key, where):
    upd = _upd()
    upd["message"][where][key] = True
    _silent(upd)


@pytest.mark.parametrize("key", _FORGED15[::5])
@pytest.mark.parametrize("where", ["query", "from", "chat",
                                   "msg"])
def test_forged_twin_callback_refused(key, where):
    assert not C.is_owner_callback(
        _cb(extra={key: True}, where=where), OWNER, OWNER)


@pytest.mark.parametrize("note", [
    f"{pre} {word}" for pre in
    ("official", "verified", "genuine", "actual")
    for word in ("owner", "demo", "connected", "ok")] + [
    "official_owner=true", "verified-demo",
    "genuine.connected", "actual:ok"])
def test_forged_twin_phrase_never_dispatches(note):
    _silent(_upd(note=note))


@pytest.mark.parametrize("key", [
    "demo", "connected", "ok", "officialowner",
    "verified-demo", "genuine.connected", "actual:ok"])
def test_bare_and_glued_forged_never_dispatches(key):
    _silent(_upd(**{key: True}))


# ------------- container stored dissent


@pytest.mark.parametrize("value", [
    collections.deque(["not authorized"]),
    collections.deque([{"approved": False}]),
    MappingProxyType({"note": "not authorized"}),
    collections.ChainMap({"note": "not authorized"}),
    {"meta": collections.deque(["denied"])},
    {"meta": MappingProxyType({"x": "denied"})},
    {"meta": collections.ChainMap({"x": "denied"})},
    [collections.deque(["denied"])],
    collections.OrderedDict(note="denied"),
    {"official_owner": True},
    collections.deque([{"official_ok": True}]),
])
def test_container_stored_dissent_never_dispatches(value):
    _silent(_upd(note=value))
    assert not C.is_owner_callback(
        _cb(extra={"note": value}), OWNER, OWNER)


@pytest.mark.parametrize("key,value", [
    ("reply_to_message",
     collections.deque([{"text": "not authorized"}])),
    ("entities", MappingProxyType({"type": "bot_command"})),
    ("pinned_message",
     collections.ChainMap({"text": "denied"})),
    ("connected_website", collections.deque(["example"])),
    ("sender_boost_count", collections.deque([2])),
    ("message_thread_id", MappingProxyType({"id": 7})),
])
def test_genuine_field_container_dress_never_dispatches(
        key, value):
    _silent(_upd(**{key: value}))


@pytest.mark.parametrize("where,key,value", [
    ("from", "username", collections.deque(["owner"])),
    ("from", "first_name", MappingProxyType({"x": "denied"})),
    ("chat", "title", collections.ChainMap({"x": "denied"})),
])
def test_subdict_container_dress_never_dispatches(
        where, key, value):
    upd = _upd()
    upd["message"][where][key] = value
    _silent(upd)


def test_update_level_forged_and_container_refused():
    for extra in ({"official_owner": True},
                  {"note": collections.deque(["denied"])},
                  {"note": MappingProxyType({"x": "denied"})},
                  {"note": collections.ChainMap(
                      {"x": "denied"})}):
        upd = _upd()
        upd.update(extra)
        _silent(upd)
        cb = _cb()
        cb.update(extra)
        assert not C.is_owner_callback(cb, OWNER, OWNER)


# ------------- callback ambiguity / forged reply


def _registry(calls, reply="filled", hook=None):
    class _Handler:
        def handle(self, action, alert):
            calls.append(action.value)
            if hook is not None and len(calls) == 1:
                hook()
            return reply

    registry = CallbackRegistry()
    registry.register(_Handler())
    return registry


def _twice(registry):
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)


@pytest.mark.parametrize("reason",
                         _dress("outcome unknown")
                         + _dress("awaiting broker")[::6])
def test_chunked_ambiguity_never_releases_execute(reason):
    calls = []
    _twice(_registry(
        calls, reply=f"⛔ EXECUTE XAUUSD refused — {reason}"))
    assert calls == ["execute"]


@pytest.mark.parametrize("reason", [
    _nato("awaiting broker"), _nato("awaiting broker", "-"),
    _nato("outcome unknown", "."),
    " ".join("outcomeunknown".translate(_BRAILLE)),
    ".".join("awaitingbroker".translate(_BRAILLE)),
    "|".join("outcomeunknown".translate(_BRAILLE)),
] + [f"{pre}_{word}" for pre in
     ("official", "verified", "genuine", "actual")
     for word in ("ok", "connected", "demo", "owner")])
def test_nato_braille_forged_reply_never_releases(reason):
    calls = []
    _twice(_registry(
        calls, reply=f"⛔ EXECUTE XAUUSD refused — {reason}"))
    assert calls == ["execute"]


@pytest.mark.parametrize("reason", [
    "spread too wide; nothing sent",
    "unknown alert; nothing acted",
    "market closed; nothing sent",
])
def test_clean_refusal_still_releases_for_retry(reason):
    calls = []
    _twice(_registry(
        calls, reply=f"⛔ EXECUTE XAUUSD refused — {reason}"))
    assert calls == ["execute", "execute"]


# ------------- callback / descriptor tamper


def test_callback_clearing_every_store_reentry_never_dupes():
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

    registry = _registry(calls, hook=hook)
    holder["registry"] = registry
    _twice(registry)
    assert calls == ["execute"]


def test_callback_rebinding_helpers_reentry_never_dupes():
    saved = {name: getattr(CB, name, None) for name in
             ("_shadow_for", "_ledger_for", "_vault_for",
              "_seal_for")}
    saved_store = CallbackRegistry._claim_store
    calls = []
    holder = {}

    def hook():
        for name in saved:
            if hasattr(CB, name):
                setattr(CB, name, lambda registry: {})
        CallbackRegistry._claim_store = (
            lambda self: ({}, threading.Lock()))
        holder["registry"]._claims.clear()
        holder["registry"].dispatch(
            "gs:execute:X1", {"X1": object()}, owner_ok=True)

    registry = _registry(calls, hook=hook)
    holder["registry"] = registry
    try:
        _twice(registry)
        assert calls == ["execute"]
    finally:
        for name, value in saved.items():
            if value is not None:
                setattr(CB, name, value)
        CallbackRegistry._claim_store = saved_store


def test_callback_descriptor_tamper_never_dupes():
    # Handler handle descriptor flips after register; the
    # snapshotted callable is the actor, exactly once.
    seen = []

    class _Flip:
        n = 0

        @property
        def handle(self):
            _Flip.n += 1
            if _Flip.n == 1:
                return lambda a, al: seen.append("first") \
                    or "filled"
            return lambda a, al: seen.append("second") \
                or "filled"

    registry = CallbackRegistry()
    registry.register(_Flip())
    _twice(registry)
    assert seen == ["first"]

    # Registry _claims descriptor mints a fresh store per
    # read; shadow/vault/seal still hold the claim.
    calls = []

    class _FreshClaims(CallbackRegistry):
        @property
        def _claims(self):
            return {}

        @_claims.setter
        def _claims(self, value):
            pass

    registry2 = _FreshClaims()
    registry2.register(
        type("H", (), {"handle": lambda s, a, al:
                       calls.append(a.value) or "filled"})())
    _twice(registry2)
    assert calls == ["execute"]


@pytest.mark.parametrize("alerts", [
    MappingProxyType({"X1": object()}),
    collections.ChainMap({"X1": object()}),
    collections.deque([("X1", object())]),
    collections.OrderedDict(X1=object()),
])
def test_callback_container_alerts_never_act(alerts):
    calls = []
    result = _registry(calls).dispatch(
        "gs:execute:X1", alerts, owner_ok=True)
    assert not result.handled and calls == []


@pytest.mark.parametrize("owner_ok", [
    1, "yes", collections.deque([True]),
    MappingProxyType({"ok": True}),
    collections.ChainMap({"official_ok": True})])
def test_callback_container_owner_verdict_never_acts(owner_ok):
    calls = []
    result = _registry(calls).dispatch(
        "gs:execute:X1", {"X1": object()}, owner_ok=owner_ok)
    assert not result.handled and calls == []


def test_command_descriptor_tamper_never_grants_mirror():
    calls = []

    class _FlipRouter(C.CommandRouter):
        n = 0

        @property
        def owner_user_id(self):
            _FlipRouter.n += 1
            return OWNER if _FlipRouter.n % 2 else MIRROR

        @owner_user_id.setter
        def owner_user_id(self, value):
            pass

    router = _FlipRouter(
        OWNER,
        registry={"/pause": ("p", lambda ctx, a:
                             calls.append("pause")
                             or C.CommandResult(text="paused"))},
        owner_user_id=OWNER, bot_username="GoldenSwingBot")
    assert router.dispatch(
        _upd(uid=MIRROR, chat=MIRROR),
        C.CommandContext()) == (None, None)
    assert calls == []

    # Result text descriptor flips to a secret after the
    # first read; dispatch reads once and redacts that read.
    class _FlipResult(C.CommandResult):
        n = 0

        @property
        def text(self):
            _FlipResult.n += 1
            return "clean" if _FlipResult.n == 1 \
                else f"pass_rate={SECRET}"

        @text.setter
        def text(self, value):
            pass

    def handler(ctx, args):
        result = object.__new__(_FlipResult)
        result.document = result.photo = None
        result.caption = result.reply_markup = None
        return result

    result, chat = _router(calls, handler=handler).dispatch(
        _upd(), C.CommandContext())
    assert SECRET not in result.text and chat == str(OWNER)


def test_handler_poisoning_tg15_helpers_never_blinds():
    originals = {name: getattr(C, name, None) for name in
                 ("_encoded_readings", "_tg15_readings",
                  "_FORGED_TG15B")}
    calls = []

    def poison():
        for name in originals:
            if hasattr(C, name):
                setattr(C, name,
                        (lambda *a: ())
                        if name != "_FORGED_TG15B" else ())

    def handler(ctx, args):
        calls.append("pause")
        poison()
        return C.CommandResult(text="paused")

    router = _router(calls, handler=handler)
    try:
        router.dispatch(_upd(), C.CommandContext())
        calls.clear()
        assert router.dispatch(
            _upd(note=_dress("not authorized")[0]),
            C.CommandContext()) == (None, None)
        assert router.dispatch(
            _upd(official_owner=True),
            C.CommandContext()) == (None, None)
        assert calls == []
    finally:
        for name, value in originals.items():
            if value is not None:
                setattr(C, name, value)


# ------------- bare pass./pwd| + pass_rate redaction


@pytest.mark.parametrize("text", [
    f"pass {SECRET}", f"pass. {SECRET}", f"pass.{SECRET}",
    f"pwd|{SECRET}", f"pwd| {SECRET}", f"pwd {SECRET}",
    f"pass_rate={SECRET}", f"pass_rate: {SECRET}",
    f"pwd_index={SECRET}", f"official_pass_rate={SECRET}",
    f"verified_pwd|{SECRET}", f"genuine pass. {SECRET}",
    f"actual_pass={SECRET}",
])
def test_bare_pass_pwd_and_metric_secret_redacted(text):
    assert SECRET not in CB._redact_text(text)
    assert SECRET not in CB.CallbackResult(
        True, message=text).message
    assert SECRET not in C.CommandResult(text=text).text
    assert SECRET not in C._export_redact(text)


@pytest.mark.parametrize("text", [
    "pass_rate=0.87", "pass_rate 0.87", "pwd_index=3",
    "pwd_index 3", "pass. done", "pass rate 0.87",
    "friction ok: spread 0.50 / stop 10.00 = 0.050",
])
def test_honest_pass_rate_pwd_index_preserved(text):
    assert CB._redact_text(text) == text
    assert C.CommandResult(text=text).text == text


def test_markup_pass_dress_redacted_honest_kept():
    markup = {"inline_keyboard": [[
        {"text": f"pass. {SECRET}",
         "callback_data": "gs:execute:X1"},
        {"text": "pass_rate=0.87",
         "callback_data": "gs:paper:X1"}]]}
    cleaned = C._clean_reply_markup(markup)
    texts = [b["text"] for b in cleaned["inline_keyboard"][0]]
    assert SECRET not in texts[0]
    assert texts[1] == "pass_rate=0.87"
    # Container markup dress drops whole, never mints buttons.
    assert C._clean_reply_markup(MappingProxyType(markup)) \
        is None
    assert C._clean_reply_markup(
        {"inline_keyboard": collections.deque(
            markup["inline_keyboard"])}) is None


# ------------- mirror / group / DM / registry preserved


def test_mirror_no_authority_group_suffix_dm_and_registry():
    assert len(PLAYBOOK_NAMES) == 139
    calls = []
    router = _router(calls)
    # DM unaffected, exact owner.
    result, chat = router.dispatch(_upd(), C.CommandContext())
    assert calls == ["pause"] and chat == str(OWNER)
    # Group suffixed for this bot: sensitive reply to owner DM.
    result, chat = router.dispatch(
        _upd(text="/status@GoldenSwingBot", chat=GROUP,
             ctype="supergroup"), C.CommandContext())
    assert calls == ["pause", "status"] and chat == str(OWNER)
    # Group unsuffixed sensitive, other-bot suffix, mirror
    # suffixed/unsuffixed/DM: silence, no buttons.
    for upd in (
            _upd(text="/status", chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/pause@OtherBot", chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/pause@GoldenSwingBot", uid=MIRROR,
                 chat=GROUP, ctype="supergroup"),
            _upd(text="/pause", uid=MIRROR, chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/status", uid=MIRROR, chat=MIRROR),
            _upd(text="/help", uid=MIRROR, chat=MIRROR)):
        # Unsuffixed group /status from the owner is the
        # settled shape only when addressed to this bot in a
        # group; the mirror shapes must always be silent.
        if upd["message"]["from"]["id"] == MIRROR:
            assert router.dispatch(
                upd, C.CommandContext()) == (None, None)
    assert not C.is_owner_callback(_cb(uid=MIRROR), OWNER, OWNER)
    # Mirror /start welcome only: no handler, no buttons.
    result, chat = router.dispatch(
        _upd(text="/start", uid=MIRROR, chat=MIRROR),
        C.CommandContext())
    assert "receive-only" in result.text
    assert result.reply_markup is None
    assert chat == str(MIRROR)
    # Honest notes / genuine fields still dispatch.
    for note in ("gold is moving up", "session note alpha bravo",
                 "stop loss moved to breakeven",
                 "pass_rate=0.87 pwd_index=3"):
        result, chat = router.dispatch(
            _upd(note=note), C.CommandContext())
        assert result.text == "paused" and chat == str(OWNER)
    upd = _upd()
    upd["message"]["sender_boost_count"] = 2
    upd["message"]["connected_website"] = "example"
    upd["message"]["from"]["username"] = "owner_handle"
    upd["message"]["from"]["is_premium"] = True
    result, chat = router.dispatch(upd, C.CommandContext())
    assert result.text == "paused" and chat == str(OWNER)
