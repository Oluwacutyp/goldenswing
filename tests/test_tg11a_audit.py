"""tg11a audit: command/callback authority degenerate shapes.

Beyond tg10a: forged-authority synonyms (actor/principal/
account/peer/role/authorized/...) at message, update, callback
query, callback-message and from/chat subdict level; a present
but contradictory callback button home (junk message,
sender_chat, non-bot author, junk chat) beside an explicit
owner tapper; secret synonym/compound/plural vocabulary
(signingkey, auth_code, pass_phrase, session_id, passkey,
creds, pin/cvv/ssn/iban), separator dress (space/comma/hash/
slash/underscore/dot) and encoded (base64/base32/hex/rot13/
reversed) secret assignments; outcome-ambiguity synonyms and
encoded outcome dress re-arming Execute; forged mt5 cmd/page
callback grammar; denied-trace and /help-description secret
dress; group /help caption-only substance.  Mirror 8858363750
stays receive-only throughout.  Secret fixtures are
runtime-assembled, never literal token shapes.
"""
from __future__ import annotations

import base64
import codecs

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import (
    AlertAction,
    CallbackRegistry,
    CallbackResult,
    _redact_text,
)
from goldenswing.execution.mt5_commands import parse_mt5_callback

OWNER = 111
MIRROR = 8858363750
GROUP = -100999
_PARTS = ("abc", "123", "XYZ", "secret", "value")
SECRET = "".join(_PARTS)


def _upd(text="/pause", uid=OWNER, chat=OWNER, ctype="private",
         **extra):
    msg = {"text": text, "from": {"id": uid, "is_bot": False},
           "chat": {"id": chat, "type": ctype}}
    msg.update(extra)
    return {"update_id": 1, "message": msg}


def _router(calls, **kw):
    reg = {"/pause": ("p", lambda ctx, a: calls.append("pause")
                      or C.CommandResult(text="paused")),
           "/status": ("s", lambda ctx, a: calls.append("status")
                       or C.CommandResult(text="status"))}
    return C.CommandRouter(OWNER, registry=reg,
                           owner_user_id=OWNER, **kw)


# --------------------------------------- forged authority synonyms
_FORGED = [
    ("actor", {"id": MIRROR}), ("actor_id", MIRROR),
    ("actors", {"id": MIRROR}), ("rotca", {"id": MIRROR}),
    ("principal", {"id": MIRROR}), ("principal_id", MIRROR),
    ("identity", {"id": MIRROR}), ("identity_id", MIRROR),
    ("identities", {"id": MIRROR}),
    ("account", {"id": MIRROR}), ("account_id", MIRROR),
    ("accounts", {"id": MIRROR}), ("tnuocca", {"id": MIRROR}),
    ("telegram_id", MIRROR), ("tg_id", MIRROR),
    ("uid", MIRROR), ("cid", GROUP),
    ("peer", {"id": MIRROR}), ("peer_id", MIRROR),
    ("originator", {"id": MIRROR}), ("initiator", {"id": MIRROR}),
    ("requester", {"id": MIRROR}), ("commander", {"id": MIRROR}),
    ("operator", {"id": MIRROR}), ("operator_id", MIRROR),
    ("moderator", {"id": MIRROR}), ("moderator_id", MIRROR),
    ("role", "admin"), ("roles", ["admin"]),
    ("authorized", True), ("is_authorized", True),
    ("verified", True), ("is_verified", True),
    ("superuser", True), ("is_superuser", True),
    ("owner_chat_id", MIRROR), ("owner_user_id", MIRROR),
    ("guest", {"id": MIRROR}), ("guest_id", MIRROR),
    ("on_behalf_of", {"id": MIRROR}),
    ("behalf_of", {"id": MIRROR}),
    ("impersonator", {"id": MIRROR}), ("proxy", {"id": MIRROR}),
    ("delegate", {"id": MIRROR}),
    ("representative", {"id": MIRROR}),
    ("member", {"id": MIRROR}), ("member_id", MIRROR),
    ("participant", {"id": MIRROR}),
    ("human", {"id": MIRROR}), ("person", {"id": MIRROR}),
    ("profile", {"id": MIRROR}), ("profile_id", MIRROR),
    ("login", {"id": MIRROR}), ("login_id", MIRROR),
    ("session", {"id": MIRROR}), ("session_id", MIRROR),
    ("token_owner", {"id": MIRROR}),
]


@pytest.mark.parametrize("key,value", _FORGED)
def test_forged_synonym_message_never_dispatch(key, value):
    upd = _upd(**{key: value})
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("key,value", _FORGED[:24] + [
    ("sender", {"id": MIRROR}), ("owner_id", MIRROR),
    ("user_id", MIRROR), ("chat_id", GROUP),
    ("is_owner", False), ("data", "gs:execute:X1"),
    ("from", {"id": MIRROR}), ("chat", {"id": GROUP}),
    ("payload", {"from": {"id": MIRROR}}),
])
def test_forged_synonym_update_level_never_dispatch(key, value):
    upd = _upd()
    upd[key] = value
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("where,key,value", [
    ("from", "account_id", MIRROR), ("from", "telegram_id", MIRROR),
    ("from", "uid", MIRROR), ("from", "role", "admin"),
    ("from", "actor", {"id": MIRROR}), ("from", "peer_id", MIRROR),
    ("from", "authorized", True), ("from", "session_id", MIRROR),
    ("chat", "account_id", MIRROR), ("chat", "peer_id", GROUP),
    ("chat", "actor", {"id": MIRROR}), ("chat", "role", "admin"),
    ("chat", "owner_chat_id", MIRROR),
])
def test_forged_synonym_subdict_never_dispatch(where, key, value):
    upd = _upd()
    upd["message"][where][key] = value
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("where,extra", [
    ("chat", {"parent_chat": {"id": GROUP, "type": "supergroup"}}),
    ("chat", {"personal_chat": {"id": OWNER, "type": "private"}}),
    ("chat", {"linked_chat_id": GROUP}),
    ("chat", {"permissions": {"can_send_messages": True}}),
    ("chat", {"pinned_message": {"message_id": 3}}),
    ("from", {"is_premium": True}),
    ("from", {"language_code": "en"}),
])
def test_genuine_subdict_fields_still_dispatch(where, extra):
    # Real Bot API User/Chat fields are not forged authorship.
    upd = _upd()
    upd["message"][where].update(extra)
    calls = []
    result, _chat = _router(calls).dispatch(upd, C.CommandContext())
    assert calls == ["pause"] and result.text == "paused"


def _cb(query_extra=None, update_extra=None, msg="default"):
    query = {"id": "q", "from": {"id": OWNER, "is_bot": False},
             "data": "gs:execute:X1",
             "message": {"chat": {"id": OWNER, "type": "private"}}}
    if msg != "default":
        query["message"] = msg
    if query_extra:
        query.update(query_extra)
    upd = {"update_id": 2, "callback_query": query}
    if update_extra:
        upd.update(update_extra)
    return upd


@pytest.mark.parametrize("key,value", _FORGED[:24])
def test_forged_synonym_callback_query_refused(key, value):
    assert not C.is_owner_callback(
        _cb(query_extra={key: value}), OWNER, OWNER)


@pytest.mark.parametrize("key,value", [
    ("actor", {"id": MIRROR}), ("owner_id", MIRROR),
    ("from", {"id": MIRROR}), ("account_id", MIRROR),
    ("data", "mt5:pause"),
])
def test_forged_synonym_callback_update_refused(key, value):
    assert not C.is_owner_callback(
        _cb(update_extra={key: value}), OWNER, OWNER)


@pytest.mark.parametrize("msg", [
    "junk", None, ["chat"], 42,
    {"chat": {"id": GROUP, "type": "supergroup"},
     "sender_chat": {"id": GROUP, "type": "supergroup"}},
    {"chat": {"id": OWNER, "type": "private"},
     "actor": {"id": MIRROR}},
    {"chat": {"id": OWNER, "type": "private"},
     "account_id": MIRROR},
    {"chat": {"id": OWNER, "type": "private"},
     "from": {"id": MIRROR, "is_bot": False}},
    {"chat": {"id": OWNER, "type": "private"},
     "from": {"id": OWNER, "is_bot": False}},
    {"chat": {"id": OWNER, "type": "private"}, "from": "junk"},
    {"chat": "junk"}, {"chat": {"id": "junk"}},
    {"chat": {"id": 0}}, {"text": "x", "chat": None},
])
def test_contradictory_button_home_refused(msg):
    # A present button home that contradicts the bot's own
    # button message is a second read, even for the owner
    # tapper.  (Absent home stays the settled tg4b shape.)
    assert not C.is_owner_callback(_cb(msg=msg), OWNER, OWNER)


@pytest.mark.parametrize("msg", [
    {"chat": {"id": GROUP, "type": "supergroup"},
     "from": {"id": 999000, "is_bot": True}},
    {"chat": {"id": OWNER, "type": "private"}, "message_id": 5},
    {},
])
def test_real_button_home_still_owner(msg):
    assert C.is_owner_callback(_cb(msg=msg), OWNER, OWNER)
    upd = _cb()
    del upd["callback_query"]["message"]
    assert C.is_owner_callback(upd, OWNER, OWNER)


# --------------------------------------------------------- secrets
@pytest.mark.parametrize("word", [
    "signingkey", "encryptionkey", "masterkey", "sessionkey",
    "authkey", "walletkey", "recoverykey", "backupkey",
    "pass_phrase", "pass_code", "pass-word", "pass_word",
    "passcodes", "mnemonics", "otps", "totps", "pwds",
    "passwds", "auth_code", "authcode", "otp_code", "totp_code",
    "login_code", "verification_code", "verify_code",
    "security_code", "pin_code", "pincode", "one_time_code",
    "onetimecode", "2fa_code", "mfa_code", "backup_code",
    "recovery_code", "reset_code", "access_code", "secret_code",
    "private_code", "session_id", "sessionid", "token_id",
    "creds", "cred", "pass", "pw", "passwd_hash", "pwd_hash",
    "recovery_phrase", "recoveryphrase", "secret_phrase",
    "private_phrase", "auth_phrase", "keystore", "passkey",
    "passkeys", "pin", "cvv", "ssn", "iban",
])
def test_secret_synonym_compounds_redact(word):
    assert SECRET not in _redact_text(f"{word}={SECRET}")


@pytest.mark.parametrize("sep", [
    " ", "\t", ",", ";", "#", "@", "~", "/", "\\",
    "%09", "%20", "%2520", "&#32;", "&#9;", " - ", "_", ".",
])
def test_secret_separator_dress_redacts(sep):
    assert SECRET not in _redact_text(f"token{sep}{SECRET}")


@pytest.mark.parametrize("text", [
    "token expired", "secret sauce recipe", "password reset sent",
    "passphrase hint: blue", "tokens: 5 counted",
    "token_count=5", "seed phrase count: 12 words",
    "pin the message", "monkey=banana", "hotkey=/pause",
    "session open", "author: peace", "tokenizer=bert",
    "secretary=alice", "pass the salt", "code review done",
])
def test_non_secret_prose_still_survives(text):
    assert _redact_text(text) == text


@pytest.mark.parametrize("blob", [
    base64.b64encode(f"token={SECRET}".encode()).decode(),
    base64.b32encode(f"token={SECRET}".encode()).decode(),
    f"token={SECRET}".encode().hex(),
    codecs.encode(f"token={SECRET}", "rot_13"),
    f"token={SECRET}"[::-1],
    base64.b64encode(f"signingkey={SECRET}".encode()).decode(),
])
def test_encoded_secret_assignment_redacts(blob):
    out = _redact_text(f"cfg {blob} end")
    assert blob not in out and SECRET not in out


def test_secret_synonyms_never_render_anywhere():
    r = C.CommandResult(text=f"cfg signingkey={SECRET}")
    assert SECRET not in r.text
    cb = CallbackResult(True, AlertAction.EXECUTE, "X1",
                        f"auth_code={SECRET}")
    assert SECRET not in cb.message
    # A button carrying the synonym shape drops; a button
    # labelled with it is redacted, never rendered whole.
    r = C.CommandResult(text="x", reply_markup={"inline_keyboard": [
        [{"text": "go", "callback_data": f"signingkey={SECRET}"}]]})
    assert r.reply_markup is None
    r = C.CommandResult(text="x", reply_markup={"inline_keyboard": [
        [{"text": f"signingkey={SECRET}",
          "callback_data": "gs:execute:X1"}]]})
    assert SECRET not in str(r.reply_markup)
    # Unknown-command echo and handler-error dress.
    calls = []
    router = _router(calls)
    result, chat = router.dispatch(
        _upd(f"/signingkey={SECRET}"), C.CommandContext())
    assert SECRET not in result.text and chat == str(OWNER)

    def boom(ctx, args):
        raise RuntimeError(f"auth_code={SECRET}")

    router = C.CommandRouter(
        OWNER, registry={"/status": ("s", boom)},
        owner_user_id=OWNER)
    result, chat = router.dispatch(
        _upd("/status", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert SECRET not in result.text and chat == str(OWNER)


def test_denied_trace_never_carries_secret():
    traces = []
    router = _router(
        [], on_denied=lambda ch, s, t: traces.append(t))
    router.dispatch(
        _upd(f"/pause signingkey={SECRET} token {SECRET}",
             uid=MIRROR, chat=MIRROR), C.CommandContext())
    assert traces and SECRET not in traces[0]


def test_command_description_secret_never_renders_in_help():
    name = "/tg11probe"
    try:
        @C.command(name, f"signingkey={SECRET} do thing")
        def _probe(ctx, args):
            return C.CommandResult(text="x")

        assert SECRET not in C.COMMANDS[name][0]
        router = C.CommandRouter(
            OWNER, registry={"/help": C.COMMANDS["/help"]},
            owner_user_id=OWNER)
        result, chat = router.dispatch(
            _upd("/help", chat=GROUP, ctype="supergroup"),
            C.CommandContext())
        assert chat == str(GROUP) and SECRET not in result.text
        assert result.reply_markup is None
    finally:
        C.COMMANDS.pop(name, None)


# ------------------------------------------- outcome-unknown dress
def _execute_twice(reply):
    reg = CallbackRegistry()
    calls = []

    class H:
        def handle(self, action, alert):
            calls.append(1)
            return reply

    reg.register(H())
    alerts = {"X1": object()}
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    return calls


@pytest.mark.parametrize("phrase", [
    "fill may have happened", "order may be live",
    "possibly placed", "may have placed", "execution uncertain",
    "result unknown", "unknown result", "fill uncertain",
    "uncertain fill", "not sure if filled",
    "broker outcome pending", "pending confirmation",
    "awaiting confirmation", "fill in doubt", "unconfirmed fill",
    "fill unconfirmed", "confirmation pending",
    "might be filled", "may be filled", "could be live",
    "possibly live", "order status unclear",
    "unknown execution", "execution unknown",
    "trade may have opened", "position may exist",
    "may have opened", "possibly opened",
    "sent but unconfirmed", "submitted unconfirmed",
    "maybe filled", "perhaps filled", "outcome pending",
    "result pending", "status pending", "execution pending",
    "may have traded", "possibly traded",
    "could have executed", "might have executed",
    "uncertain outcome", "outcome uncertain",
    "unknown whether filled", "unclear whether filled",
    "ambiguous outcome", "outcome ambiguous",
    "cannot confirm fill", "unable to confirm",
    "confirmation unknown", "unverified fill",
    "possibly sent", "may have sent", "order might exist",
    codecs.encode("outcome unknown", "rot_13"),
    "outcome unknown"[::-1],
    base64.b64encode(b"outcome unknown").decode(),
    b"outcome unknown".hex(),
    base64.b32encode(b"outcome unknown").decode(),
])
def test_ambiguous_outcome_synonyms_keep_claim(phrase):
    reply = f"⛔ EXECUTE X refused — {phrase}"
    assert len(_execute_twice(reply)) == 1


@pytest.mark.parametrize("reply", [
    "⛔ EXECUTE X refused — spread too wide",
    "⛔ EXECUTE X refused — unknown alert; nothing acted",
    "⛔ EXECUTE X refused — margin unreadable",
    "⛔ EXECUTE X refused — sizing refused, may retry later",
    "⛔ EXECUTE X refused — pending order already exists",
])
def test_clean_refusals_still_release_claim(reply):
    assert len(_execute_twice(reply)) == 2


# ---------------------------------------------- mt5 callback grammar
@pytest.mark.parametrize("data", [
    "mt5:cmd://pause", "mt5:cmd:/PAUSE", "mt5:cmd:/pause@OtherBot",
    "mt5:cmd:/pause;rm", "mt5:cmd:/pause\n/status",
    "mt5:cmd:/status token=x", "mt5:cmd:/pause ",
    "mt5:cmd:/pause  extra", "mt5:page:/PAUSE:1",
    "mt5:page://status:1", "mt5:page:/status@OtherBot:1",
    "mt5:page:/status;rm:1",
])
def test_forged_mt5_cmd_page_grammar_refused(data):
    assert parse_mt5_callback(data) is None


@pytest.mark.parametrize("data,want", [
    ("mt5:cmd:/status", ("cmd", "/status")),
    ("mt5:cmd:/status details", ("cmd", "/status details")),
    ("mt5:cmd:/assess all", ("cmd", "/assess all")),
    ("mt5:page:/status:0", ("page", "/status:0")),
    ("mt5:page:/status details:2", ("page", "/status details:2")),
])
def test_minted_mt5_cmd_page_grammar_still_parses(data, want):
    assert parse_mt5_callback(data) == want


# ------------------------------------------------- group /help dress
def test_group_help_caption_only_withheld():
    # Caption is attachment material; converting it to text
    # must not publish it into the asking group.
    reg = {"/help": ("h", lambda ctx, a: C.CommandResult(
        caption=f"desk caption signingkey={SECRET}"))}
    router = C.CommandRouter(OWNER, registry=reg,
                             owner_user_id=OWNER)
    result, chat = router.dispatch(
        _upd("/help", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert chat == str(GROUP)
    assert SECRET not in result.text
    assert "desk caption" not in result.text
    assert result.reply_markup is None
    # In the owner's DM the caption still arrives as text.
    result, chat = router.dispatch(_upd("/help"), C.CommandContext())
    assert chat == str(OWNER) and "desk caption" in result.text


def test_group_help_execute_buttons_and_secret_text_stripped():
    reg = {"/help": ("h", lambda ctx, a: C.CommandResult(
        text=f"help signingkey={SECRET}",
        reply_markup={"inline_keyboard": [[
            {"text": "✅ Execute",
             "callback_data": "gs:execute:X1"}]]}))}
    router = C.CommandRouter(OWNER, registry=reg,
                             owner_user_id=OWNER)
    result, chat = router.dispatch(
        _upd("/help", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert chat == str(GROUP) and result.reply_markup is None
    assert SECRET not in result.text


# ------------------------------------------------------- TOCTOU pins
@pytest.mark.parametrize("mutate", [
    "lock_junk", "del_claims", "del_lock", "reregister",
    "alerts_swap", "handle_none",
])
def test_callback_toctou_mutation_no_replay(mutate):
    reg = CallbackRegistry()
    calls = []
    alerts = {"X1": "orig"}

    class H:
        def handle(self, action, alert):
            calls.append(alert)
            if mutate == "lock_junk":
                reg._claims_lock = object()
            elif mutate == "del_claims":
                del reg._claims
            elif mutate == "del_lock":
                del reg._claims_lock
            elif mutate == "reregister":
                class H2:
                    def handle(self, a2, al2):
                        calls.append("H2")
                        return "done2"
                reg.register(H2())
            elif mutate == "alerts_swap":
                alerts["X1"] = "swapped"
            elif mutate == "handle_none":
                reg._handle = None
            return "done"

    reg.register(H())
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    assert calls == ["orig"]


def test_router_toctou_mutation_during_handler():
    calls = []
    reg = {}

    def handler(ctx, args):
        calls.append("status")
        router.owner_user_id = MIRROR
        router.owner_chat_id = MIRROR
        reg["/status"] = ("s", lambda c, a: C.CommandResult(
            text="swapped"))
        return C.CommandResult(
            text="status",
            reply_markup={"inline_keyboard": [[
                {"text": "✅ Execute",
                 "callback_data": "gs:execute:X1"}]]})

    reg["/status"] = ("s", handler)
    router = C.CommandRouter(OWNER, registry=reg,
                             owner_user_id=OWNER)
    result, chat = router.dispatch(
        _upd("/status", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    # Sensitive reply + Execute button go to the owner DM the
    # gate judged, not the mirror the handler named mid-tap.
    assert chat == str(OWNER) and result.text == "status"
    assert result.reply_markup is not None


# ------------------------------------------------ composed rehearsal
def test_composed_mirror_stranger_owner_tg11a(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", str(MIRROR))
    calls = []
    router = _router(calls)
    ctx = C.CommandContext()
    for uid in (MIRROR, 999):
        for chat, ctype in ((uid, "private"),
                            (GROUP, "supergroup")):
            for text in ("/pause", "/status", "/PAUSES",
                         "/pause.", "//pause", "/ｐause",
                         "pause", "⏸️ Pause"):
                for extra in ({}, {"actor": {"id": OWNER}},
                              {"account_id": OWNER},
                              {"role": "admin"}):
                    result, _c = router.dispatch(
                        _upd(text, uid=uid, chat=chat,
                             ctype=ctype, **extra), ctx)
                    assert result is None, (uid, chat, text, extra)
    assert calls == []
    # Mirror /start: welcome only, no buttons; forged /start:
    # silence.
    result, chat = router.dispatch(
        _upd("/start", uid=MIRROR, chat=MIRROR), ctx)
    assert chat == str(MIRROR) and "receive-only" in result.text
    assert result.reply_markup is None and result.document is None
    result, _c = router.dispatch(
        _upd("/start", uid=MIRROR, chat=MIRROR,
             actor={"id": OWNER}), ctx)
    assert result is None
    # Owner in group: sensitive reply routed to DM; mirror tap
    # on the Execute button refused and does not burn the
    # owner's exactly-once dispatch, even when the refusal
    # dress says the fill is unconfirmed (synonym shape).
    result, chat = router.dispatch(
        _upd("/status", chat=GROUP, ctype="supergroup"), ctx)
    assert chat == str(OWNER) and calls == ["status"]
    assert not C.is_owner_callback(
        {"update_id": 3, "callback_query": {
            "id": "q", "from": {"id": MIRROR, "is_bot": False},
            "data": "gs:execute:X1",
            "message": {"chat": {"id": GROUP,
                                 "type": "supergroup"}}}},
        OWNER, OWNER)
    reg = CallbackRegistry()
    handled = []

    class H:
        def handle(self, action, alert):
            handled.append(1)
            return "⛔ EXECUTE X refused — fill unconfirmed"

    reg.register(H())
    alerts = {"X1": object()}
    assert not reg.dispatch(
        "gs:execute:X1", alerts, owner_ok=False).handled
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    assert handled == [1]
