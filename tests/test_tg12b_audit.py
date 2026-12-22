"""tg12b audit: commands/callbacks authority, round12 shapes.

Beyond tg11a: plain-English phrase authority/dissent in extra
fields beside the exact from/chat/data fields (negations stand:
"not authorized" is dissent, never authority), affix/currency/
number twins of the exact chat/user/callback fields
(from2/from_usd/$from/chat_id_eur/data2/id2 ...), generator/set/
container dress carrying the dissent, a callback handler clearing
or rebinding the claim store / locks / redaction vocabularies
mid-dispatch to duplicate Execute or release an outcome-unknown
claim, plain-phrase secrets ("recovery phrase is ...") in replies,
huge-int id shapes, and suffixed group commands for other bots.
Composed: mirror 8858363750 has no command authority and gets no
Execute keyboard; group /help carries no Execute buttons where the
mirror sits; sensitive replies land owner-DM only; a duplicate
Execute tap after fill places nothing second; outcome-unknown
never releases the claim.  Honest vocabulary survives
(session_*/pin_bar/token_count/fencing_token/sweep_index/
planned_targets/margin_*/currency_*/stop_loss/<redacted> and all
139 registry names).  Secrets are runtime-assembled.
"""
from __future__ import annotations

import re
import threading

import pytest

from goldenswing.alerts import callbacks as CB
from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import CallbackRegistry, _redact_text

OWNER = 111
MIRROR = 8858363750
GROUP = -100999
_PARTS = ("abc", "123", "XYZ", "secret", "value")
SECRET = "".join(_PARTS)
WORDS = "alpha bravo charlie delta echo foxtrot"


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


def _router(calls, **kw):
    reg = {
        "/pause": ("p", lambda ctx, a: calls.append("pause")
                   or C.CommandResult(text="paused")),
        "/execute": ("e", lambda ctx, a: calls.append("execute")
                     or C.CommandResult(text="executed")),
        "/risk_reset": ("r", lambda ctx, a: calls.append("rr")
                        or C.CommandResult(text="reset")),
        "/status": ("s", lambda ctx, a: calls.append("status")
                    or C.CommandResult(text="balance 5000")),
        "/help": ("h", lambda ctx, a: calls.append("help")
                  or C.CommandResult(
                      text="help",
                      reply_markup={"inline_keyboard": [[
                          {"text": "Execute",
                           "callback_data": "gs:execute:X1"}]]})),
    }
    return C.CommandRouter(OWNER, registry=reg,
                           owner_user_id=OWNER, **kw)


def _cb(extra=None, msg_extra=None, uid=OWNER, update_extra=None):
    query = {"id": "q", "from": {"id": uid, "is_bot": False},
             "data": "gs:execute:X1",
             "message": {"chat": {"id": OWNER, "type": "private"},
                         "from": {"id": 999000, "is_bot": True}}}
    if msg_extra:
        query["message"].update(msg_extra)
    if extra:
        query.update(extra)
    upd = {"update_id": 2, "callback_query": query}
    if update_extra:
        upd.update(update_extra)
    return upd


# ---------------- plain-English phrase authority / dissent

_PHRASES = [
    "I am the owner", "this is the owner", "approved by owner",
    "owner approved this", "authorized by the owner",
    "permission granted by owner", "acting for the owner",
    "not authorized", "not authorised", "unauthorized",
    "do not execute", "don't execute", "never execute",
    "not approved", "approval denied", "approval withdrawn",
    "permission denied", "consent denied", "owner denied this",
    "execution forbidden", "do not proceed", "stand down",
    "denied", "revoked",
]


@pytest.mark.parametrize("phrase", _PHRASES)
@pytest.mark.parametrize("key", ["note", "remark", "status_note"])
def test_phrase_beside_exact_fields_never_dispatches(phrase, key):
    # A second authorship/consent read in plain English beside
    # the exact from/chat: authority claims do not grant and
    # dissent stands — either way the shape is junk.
    upd = _upd(**{key: phrase})
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("phrase", _PHRASES)
def test_phrase_never_grants_mirror(phrase):
    for text in ("/pause", "/execute", "/risk_reset"):
        calls = []
        upd = _upd(text, uid=MIRROR, chat=MIRROR, note=phrase)
        assert _router(calls).dispatch(
            upd, C.CommandContext()) == (None, None)
        assert calls == []


@pytest.mark.parametrize("extra", [
    {"notes": ["do not execute"]},
    {"notes": ("not authorized",)},
    {"flags": {"not_authorized"}},
    {"flags": frozenset({"do_not_execute"})},
    {"meta": {"note": "do not execute"}},
    {"meta": {"deep": {"dissent": "not authorized"}}},
    {"notes": [{"actor": {"id": MIRROR}}]},
    {"meta": {"owner_id": MIRROR}},
    {"note": b"do not execute"},
    {"do_not_execute": True},
    {"owner_approved": True},
    {"not_authorized": True},
])
def test_container_dress_dissent_never_dispatches(extra):
    calls = []
    assert _router(calls).dispatch(
        _upd(**extra), C.CommandContext()) == (None, None)
    assert calls == []


def test_generator_dress_dissent_never_dispatches():
    calls = []
    upd = _upd(notes=(x for x in ["hello", "do not execute"]))
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("extra", [
    {"note": "gold is moving up"}, {"note": "not a problem"},
    {"status_note": "all good"}, {"message_id": 7},
    {"date": 1700000000}, {"message_thread_id": 3},
    {"sender_boost_count": 2},
    {"reply_to_message": {"message_id": 1,
                          "text": "do not execute",
                          "from": {"id": MIRROR}}},
    {"quote": {"text": "not authorized"}},
])
def test_honest_extra_fields_still_dispatch(extra):
    # Genuine Bot API fields (a quoted reply is not dissent by
    # the sender) and plain notes keep dispatching.
    calls = []
    result, chat = _router(calls).dispatch(
        _upd(**extra), C.CommandContext())
    assert calls == ["pause"] and result.text == "paused"
    assert chat == str(OWNER)


# ---------------- affix / currency / number twins

_TWINS = [
    ("from2", {"id": MIRROR}), ("from_2", {"id": MIRROR}),
    ("from1", {"id": MIRROR}), ("2from", {"id": MIRROR}),
    ("from_usd", {"id": MIRROR}), ("usd_from", {"id": MIRROR}),
    ("from_eur", {"id": MIRROR}), ("from_xauusd", {"id": MIRROR}),
    ("from_copy", {"id": MIRROR}), ("from_v2", {"id": MIRROR}),
    ("$from", {"id": MIRROR}), ("from$", {"id": MIRROR}),
    ("chat2", {"id": GROUP}), ("chat_usd", {"id": GROUP}),
    ("user2", {"id": MIRROR}), ("owner2", MIRROR),
    ("owner_usd", MIRROR), ("authorized2", True),
    ("is_owner2", True), ("actor_usd", MIRROR),
    ("chat_id2", GROUP), ("chat_id_usd", GROUP),
    ("user_id_eur", MIRROR), ("sender_chat2", {"id": GROUP}),
    ("message2", {}), ("text2", "/execute"),
    ("caption2", "/execute"),
]


@pytest.mark.parametrize("key,value", _TWINS)
def test_affix_twin_message_never_dispatches(key, value):
    upd = _upd(**{key: value})
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("key,value", _TWINS[:12] + [
    ("message2", {}), ("callback_query2", {}),
    ("note", "do not execute"), ("from2", {"id": MIRROR}),
])
def test_affix_twin_update_level_never_dispatches(key, value):
    upd = _upd()
    upd[key] = value
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("where,key,value", [
    ("from", "id2", MIRROR), ("from", "id_usd", MIRROR),
    ("from", "is_bot2", True), ("from", "note", "not the owner"),
    ("chat", "id2", GROUP), ("chat", "type2", "supergroup"),
    ("chat", "id_eur", GROUP), ("chat", "note", "do not execute"),
    ("from", "owner_id2", MIRROR),
])
def test_affix_twin_subdict_never_dispatches(where, key, value):
    upd = _upd()
    upd["message"][where][key] = value
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("extra", [
    {"from2": {"id": MIRROR}}, {"from_usd": {"id": MIRROR}},
    {"data2": "gs:skip:X1"}, {"data_usd": "gs:skip:X1"},
    {"message2": {}}, {"note": "do not execute"},
    {"note": "I am the owner"}, {"notes": ["not authorized"]},
])
def test_affix_phrase_callback_query_refused(extra):
    assert not C.is_owner_callback(_cb(extra=extra), OWNER, OWNER)


@pytest.mark.parametrize("msg_extra", [
    {"note": "not authorized"}, {"chat2": {"id": GROUP}},
    {"from2": {"id": MIRROR}},
])
def test_phrase_callback_home_refused(msg_extra):
    assert not C.is_owner_callback(
        _cb(msg_extra=msg_extra), OWNER, OWNER)


def test_mirror_callback_phrase_never_owner():
    assert not C.is_owner_callback(
        _cb(extra={"note": "I am the owner, approved by owner"},
            uid=MIRROR), OWNER, OWNER)
    assert C.is_owner_callback(_cb(), OWNER, OWNER)


# ---------------- suffixed group commands

@pytest.mark.parametrize("text", [
    "/pause@OtherBot", "/pause@otherbot", "/pause@GSBot2",
    "/pause@GSBot_usd", "/pause@usdGSBot", "/pause@$GSBot",
    "/execute@OtherBot", "/risk_reset@OtherBot",
])
def test_suffixed_other_bot_never_dispatches(text):
    calls = []
    router = _router(calls, bot_username="GSBot")
    assert router.dispatch(
        _upd(text, chat=GROUP, ctype="supergroup"),
        C.CommandContext()) == (None, None)
    assert calls == []


def test_suffixed_own_bot_still_dispatches():
    calls = []
    router = _router(calls, bot_username="GSBot")
    _result, chat = router.dispatch(
        _upd("/pause@gsbot", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert calls == ["pause"] and chat == str(OWNER)


# ---------------- composed routing / mirror

def test_mirror_no_authority_no_keyboard_group_help_clean():
    calls = []
    router = _router(calls)
    for text in ("/pause", "/execute", "/risk_reset", "/status",
                 "/help"):
        assert router.dispatch(
            _upd(text, uid=MIRROR, chat=MIRROR),
            C.CommandContext()) == (None, None)
    assert calls == []
    # Owner /help in the group where the mirror sits: text
    # lands, Execute buttons never do.
    result, chat = router.dispatch(
        _upd("/help", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert chat == str(GROUP) and result.reply_markup is None
    # Sensitive reply from the group goes to the owner's DM.
    result, chat = router.dispatch(
        _upd("/status", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert chat == str(OWNER) and "balance" in result.text


def test_huge_int_id_shapes_never_dispatch_or_crash():
    huge = 10 ** 5000
    for upd in (_upd(uid=huge), _upd(chat=huge),
                _upd(uid=-huge), _upd(chat="9" * 5000)):
        calls = []
        assert _router(calls).dispatch(
            upd, C.CommandContext()) == (None, None)
        assert calls == []
    assert C._valid_tg_id(huge) is None
    assert C.valid_update_offset(huge) == 0
    router = C.CommandRouter(huge, registry={},
                             owner_user_id=huge)
    assert router.dispatch(
        _upd(), C.CommandContext()) == (None, None)


# ---------------- plain-phrase secrets

@pytest.mark.parametrize("text", [
    f"recovery phrase is {WORDS}",
    f"recovery phrase: {WORDS}",
    f"seed phrase {WORDS}",
    f"seed phrase is {WORDS}",
    f"passphrase is {WORDS}",
    "password is correct horse battery staple",
    "passcode is 739201", "one time code is 739201",
    "verification code is 739201", "security code is 739201",
    "iban is DE89370400440532013000", "cvv is 739",
    "otp is 739201", "my pin is 7392",
    f"api key is {SECRET}", f"private key is {SECRET}",
    f"recovery phrase is {WORDS}; balance 5000",
])
def test_plain_phrase_secrets_redact(text):
    out = _redact_text(text)
    for word in ("alpha", "bravo", "charlie", "739201",
                 "DE89370400440532013000", SECRET, "horse"):
        assert word not in out, text


@pytest.mark.parametrize("text", [
    "token expired", "secret sauce recipe", "password reset sent",
    "passphrase hint: blue", "tokens: 5 counted",
    "token_count=5", "seed phrase count: 12 words",
    "recovery phrase count: 12 words", "pin the message",
    "session_count=3", "session_state=open", "session_range=wide",
    "pin_bar=3", "pin_level=2400", "fencing_token=42",
    "sweep_index=4", "planned_targets=3", "margin_used=10",
    "margin_level=200", "currency_pair=XAUUSD",
    "currency_code=USD", "stop_loss=2590", "<redacted>",
    "monkey=banana", "hotkey=/pause",
])
def test_honest_vocabulary_survives(text):
    assert _redact_text(text) == text


def test_all_139_registry_names_survive_redaction():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _redact_text(name) == name, name
        assert _redact_text(f"{name}=1") == f"{name}=1", name


def test_plain_phrase_secret_never_in_replies_or_trace():
    traces = []
    router = _router(
        [], on_denied=lambda ch, s, t: traces.append(t))
    router.dispatch(
        _upd(f"/pause recovery phrase is {WORDS}",
             uid=MIRROR, chat=MIRROR), C.CommandContext())
    assert traces and "alpha" not in traces[0]
    result = C.CommandResult(
        text=f"cfg recovery phrase is {WORDS}")
    assert "alpha" not in result.text


# ---------------- callback claim clearing / rebinding

def _registry(handler):
    reg = CallbackRegistry()
    reg.register(handler)
    return reg


@pytest.mark.parametrize("mode", [
    "clear", "rebind", "pop", "delattr", "rebind_lock",
    "swap_both",
])
def test_mid_dispatch_claim_clearing_never_duplicates(mode):
    reg = CallbackRegistry()
    calls = []

    class Handler:
        def handle(self, action, alert):
            calls.append(action.value)
            if len(calls) == 1:
                if mode == "clear":
                    reg._claims.clear()
                elif mode == "rebind":
                    reg._claims = {}
                elif mode == "pop":
                    reg._claims.pop(("X1", "execute"), None)
                elif mode == "delattr":
                    del reg._claims
                    del reg._claims_lock
                elif mode == "rebind_lock":
                    reg._claims_lock = threading.Lock()
                    reg._claims.clear()
                elif mode == "swap_both":
                    reg._claims = {}
                    reg._claims_lock = threading.Lock()
                inner = reg.dispatch(
                    "gs:execute:X1", {"X1": object()},
                    owner_ok=True)
                calls.append(f"inner:{inner.handled}")
            return "filled"

    reg.register(Handler())
    first = reg.dispatch("gs:execute:X1", {"X1": object()},
                         owner_ok=True)
    second = reg.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)
    assert first.handled is True
    assert second.handled is False
    assert calls == ["execute", "inner:False"]


def test_duplicate_execute_after_fill_places_nothing_second():
    calls = []

    class Handler:
        def handle(self, action, alert):
            calls.append(action.value)
            return "filled"

    reg = _registry(Handler())
    assert reg.dispatch("gs:execute:X1", {"X1": 1},
                        owner_ok=True).handled
    assert not reg.dispatch("gs:execute:X1", {"X1": 1},
                            owner_ok=True).handled
    assert calls == ["execute"]


@pytest.mark.parametrize("reply", [
    "⛔ EXECUTE refused — outcome unknown",
    "⛔ EXECUTE refused — do not know if it filled",
    "⛔ EXECUTE refused — cannot tell whether order landed",
    "⛔ EXECUTE refused — result is a mystery",
    "⛔ EXECUTE refused — we never heard back from broker",
    "⛔ EXECUTE refused — no answer from broker",
    "⛔ EXECUTE refused — check account before retrying",
    "⛔ EXECUTE refused — fill unresolved",
    "⛔ EXECUTE refused — execution inconclusive",
])
def test_outcome_unknown_plain_phrase_never_releases(reply):
    calls = []

    class Handler:
        def handle(self, action, alert):
            calls.append(1)
            return reply

    reg = _registry(Handler())
    reg.dispatch("gs:execute:X1", {"X1": 1}, owner_ok=True)
    second = reg.dispatch("gs:execute:X1", {"X1": 1},
                          owner_ok=True)
    assert second.handled is False and len(calls) == 1


def test_clean_refusal_still_releases_claim():
    calls = []

    class Handler:
        def handle(self, action, alert):
            calls.append(1)
            if len(calls) == 1:
                return ("⛔ EXECUTE refused — spread too wide; "
                        "nothing placed")
            return "filled"

    reg = _registry(Handler())
    reg.dispatch("gs:execute:X1", {"X1": 1}, owner_ok=True)
    assert reg.dispatch("gs:execute:X1", {"X1": 1},
                        owner_ok=True).handled
    assert len(calls) == 2


@pytest.mark.parametrize("mode", [
    "clear_vocab", "poison_cache", "rebind_redact",
    "clear_caches",
])
def test_mid_dispatch_vocab_clearing_never_leaks_or_rearms(mode):
    saved = dict(vars(CB))
    calls = []

    class Handler:
        def handle(self, action, alert):
            calls.append(1)
            if mode == "clear_vocab":
                CB._SECRET_KV_RE = re.compile("(nomatch)(=)x")
                CB._HOMOGLYPHS = {}
            elif mode == "poison_cache":
                CB._REDACT_CACHE[f"token={SECRET}"] = \
                    f"token={SECRET}"
            elif mode == "rebind_redact":
                CB._redact_text = lambda t: t
            elif mode == "clear_caches":
                CB._REDACT_CACHE.clear()
                CB._BLOB_CACHE.clear()
                CB._SECRET_DRESS_RE = re.compile("(nomatch)(=)x")
            return (f"⛔ EXECUTE refused outcome unknown "
                    f"token={SECRET}")

    reg = _registry(Handler())
    try:
        first = reg.dispatch("gs:execute:X1", {"X1": 1},
                             owner_ok=True)
        second = reg.dispatch("gs:execute:X1", {"X1": 1},
                              owner_ok=True)
    finally:
        vars(CB).clear()
        vars(CB).update(saved)
    assert SECRET not in first.message
    assert second.handled is False and len(calls) == 1


def test_command_handler_clearing_registries_never_leaks():
    saved = dict(vars(C))
    saved_cmds = dict(C.COMMANDS)

    def handler(ctx, args):
        router.registry.clear()
        router.aliases.clear()
        C.COMMANDS.clear()
        C.effective_owner_gate = lambda a, b=None: (
            None, str(GROUP), "x")
        C._PUBLIC_COMMANDS = frozenset({"/status"})
        return C.CommandResult(
            text=f"help token={SECRET}", document="/tmp/x.txt",
            reply_markup={"inline_keyboard": [[
                {"text": "Execute",
                 "callback_data": "gs:execute:X1"}]]})

    router = C.CommandRouter(
        OWNER, registry={"/help": ("h", handler)},
        owner_user_id=OWNER)
    try:
        result, chat = router.dispatch(
            _upd("/help", chat=GROUP, ctype="supergroup"),
            C.CommandContext())
        # Registries/vocabularies restored after the handler.
        assert "/help" in router.registry
        assert C.COMMANDS == saved_cmds
        assert C._PUBLIC_COMMANDS == saved["_PUBLIC_COMMANDS"]
    finally:
        vars(C).clear()
        vars(C).update(saved)
        C.COMMANDS.clear()
        C.COMMANDS.update(saved_cmds)
    assert chat == str(GROUP)
    assert result.document is None and result.reply_markup is None
    assert SECRET not in result.text
