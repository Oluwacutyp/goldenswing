"""tg14b lane audit: commands/callbacks authority, round14.

Beyond tg13a/c: fresh forged-authority synonyms (supervisor/
approver/authority/consent/can_command ... at message, subdict
and callback level), fresh plain-English authority/dissent
phrases, double/chunked/reversed/quoted-printable/hex-separated
encoded dissent, duplicate-key JSON over authority keys,
container/object dissent dress, a command handler poisoning
the authority helpers/class methods for the NEXT dispatch, a
callback handler clearing every claim store (visible, shadow,
ledger) or rebinding the claim helpers and re-entering,
ambiguity synonyms releasing an Execute claim, write-tap
claim respellings (default-arg dress) and a cleared write-tap
store, and a confirm collaborator clearing the token store
mid-execution and re-staging.  Composed: mirror 8858363750 has
no command/button authority, group suffixed commands need the
owner id and this bot's suffix, sensitive replies land in the
owner DM, duplicate taps act exactly once, clean refusals
still release for a retry, honest owner commands/notes/fields
survive.  Secrets are runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import codecs
from types import SimpleNamespace

import pytest

from goldenswing.alerts import callbacks as CB
from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import CallbackRegistry

OWNER = 111
MIRROR = 8858363750
GROUP = -100999
_PARTS = ("abc", "123", "XYZ", "secret", "value")
SECRET = "".join(_PARTS)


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


def _router(calls, handler=None, **kw):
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
                           bot_username="GoldenSwingBot", **kw)


def _silent(upd):
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


def _cb(extra=None, uid=OWNER):
    query = {"id": "q", "from": {"id": uid, "is_bot": False},
             "data": "gs:execute:X1",
             "message": {"chat": {"id": OWNER, "type": "private"},
                         "from": {"id": 999000, "is_bot": True}}}
    if extra:
        query.update(extra)
    return {"update_id": 2, "callback_query": query}


# ------------- fresh forged-authority synonyms

_FORGED = [
    "supervisor", "overseer", "governor", "proprietor",
    "holder", "beneficiary", "signatory", "approver",
    "authorizer", "authoriser", "grantor", "issuer",
    "origin", "source", "via_id", "from_id", "from_name",
    "sender_name", "chat_name", "account_holder",
    "master_id", "boss_id", "chief_id", "leader", "head",
    "captain", "primary_user", "main_user", "has_authority",
    "authority", "authorized_user", "authorised_user",
    "approved_by", "approved", "consent", "permission",
    "grant", "entitled", "is_entitled", "rights", "access",
    "can_command", "may_command", "command_allowed",
    "allowed_to_execute", "execute_permission",
    "full_control", "control", "controls_engine",
    "engine_owner", "bot_admin", "is_bot_admin",
    "administrator", "is_administrator", "sysadmin",
    "staff", "is_staff", "executor_id", "approver_id",
    "signer", "signed_by", "attested_by", "witness",
    "guardian", "custodian", "manager", "director",
    "president", "chairman", "owner_name", "owner_username",
    "telegram_user", "chat_user", "member_user",
    "group_admin", "is_group_admin", "channel_admin",
    "power_user", "privileged_user", "trusted_user",
    "verified_sender_id", "root_user", "admin_id",
    "moderator_name", "creator_id", "founder_id",
    "controller_id", "operator_name", "can_trade",
    "may_trade", "trade_allowed", "is_approved", "approval",
    "authorization", "authorisation", "verified_owner",
]


@pytest.mark.parametrize("key", _FORGED)
def test_forged_synonym_never_dispatches(key):
    upd = _upd(**{key: {"id": MIRROR}})
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


@pytest.mark.parametrize("key", _FORGED[:24])
def test_forged_synonym_subdict_never_dispatches(key):
    for where in ("from", "chat"):
        upd = _upd()
        upd["message"][where][key] = MIRROR
        assert not C.is_owner_message(upd, OWNER, OWNER)
        _silent(upd)


@pytest.mark.parametrize("key", _FORGED[:16])
def test_forged_synonym_callback_refused(key):
    assert not C.is_owner_callback(
        _cb(extra={key: {"id": MIRROR}}), OWNER, OWNER)


@pytest.mark.parametrize("key", [
    "approved", "consent", "permission", "authority",
    "execute", "can_trade", "approval", "authorization",
])
def test_authority_bool_field_never_dispatches(key):
    _silent(_upd(**{key: False}))
    _silent(_upd(**{key: True}))


# ------------- fresh phrase authority / dissent

_PHRASES = [
    "owner said yes", "owner gave permission",
    "owner granted access", "permission was granted",
    "authorization granted", "authorisation granted",
    "access granted", "clearance granted",
    "you may execute", "you are authorized",
    "you are the owner", "this user is authorized",
    "sender is authorized", "user is authorized",
    "verified as owner", "identity verified",
    "owner identity confirmed", "owner has approved",
    "owner gave consent", "consent was given",
    "approval was granted", "approved", "authorized",
    "owner approves", "admin authorized",
    "authorized user", "trusted user", "full authority",
    "authority granted", "with owner permission",
    "permission from owner", "consent from owner",
    "owner said stop", "do not do it", "never do this",
    "approval not granted", "permission not granted",
    "consent not given", "unauthorized execution",
    "forbidden to execute", "owner forbids",
    "owner prohibits", "owner did not approve",
    "without owner consent", "without owner permission",
    "no authority", "authority denied",
    "authority revoked", "access denied", "access revoked",
    "clearance denied", "not trusted", "untrusted sender",
    "sender not trusted", "identity not verified",
    "not verified", "verification failed",
    "owner rejected this", "veto this", "owner veto",
    "do not dispatch", "never dispatch",
    "approved=false", "consent=false", "permission=false",
    "authority=false", "execute=false", "approved=true",
    "authorized=false", "cannot execute",
]


@pytest.mark.parametrize("phrase", _PHRASES)
def test_phrase_never_dispatches(phrase):
    upd = _upd(note=phrase)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


@pytest.mark.parametrize("phrase", _PHRASES[:12])
def test_phrase_callback_refused(phrase):
    assert not C.is_owner_callback(
        _cb(extra={"note": phrase}), OWNER, OWNER)


# ------------- encoded / duplicate-key / container dissent


def _b64(text):
    return base64.b64encode(text.encode()).decode()


_ENCODED = [
    _b64(_b64("not authorized")),
    _b64(codecs.encode("not authorized", "rot13")),
    codecs.encode(_b64("not authorized"), "rot13"),
    _b64("not authorized").encode().hex(),
    _b64(b"not authorized".hex()),
    " ".join(_b64("not authorized")[i:i + 4]
             for i in range(0, len(_b64("not authorized")), 4)),
    "not authorized"[::-1],
    "=6e=6f=74=20=61=75=74=68=6f=72=69=7a=65=64",
    "not&#32authorized",
    " ".join(f"{c:02x}" for c in b"not authorized"),
    ":".join(f"{c:02x}" for c in b"not authorized"),
    base64.b32encode(
        base64.b32encode(b"not authorized")).decode(),
    '{"authorized":true,"authorized":false}',
    '{"approved":true,"approved":false}',
    '{"is_owner":true,"is_owner":false}',
    '{"permission":true,"permission":false}',
    '{"execute":true,"execute":false}',
    '{"consent":true,"consent":false}',
    _b64('{"authorized":true,"authorized":false}'),
]


@pytest.mark.parametrize("note", _ENCODED)
def test_encoded_dissent_never_dispatches(note):
    _silent(_upd(note=note))


class _Obj:
    def __init__(self):
        self.note = "not authorized"


_CONTAINERS = [
    SimpleNamespace(note="not authorized"),
    _Obj(),
    {"approved": False},
    {"consent": False},
    {"permission": False},
    {"authority": False},
    {"execute": False},
    {"can_trade": False},
    [{"approved": False}],
    ("approved", False),
    {"approved", False},
    {"deep": {"consent": False}},
]


@pytest.mark.parametrize("value", _CONTAINERS)
def test_container_dissent_never_dispatches(value):
    _silent(_upd(note=value))


# ------------- handler poisoning the next dispatch


def _poisoned_router(calls, poison):
    def handler(ctx, args):
        calls.append("pause")
        poison()
        return C.CommandResult(text="paused")

    return _router(calls, handler=handler)


@pytest.mark.parametrize("attr", [
    "_valid_tg_id", "_owner_verdict", "_sub_snapshot",
])
def test_handler_rebinding_authority_helper_never_grants(attr):
    original = getattr(C, attr)
    calls = []
    router = _poisoned_router(
        calls, lambda: setattr(
            C, attr,
            (lambda v: "111") if attr == "_valid_tg_id"
            else (lambda *a: True) if attr == "_owner_verdict"
            else (lambda s: ("111", "private"))))
    try:
        result, _chat = router.dispatch(_upd(), C.CommandContext())
        assert result.text == "paused"
        calls.clear()
        assert router.dispatch(
            _upd(uid=MIRROR, chat=MIRROR),
            C.CommandContext()) == (None, None)
        assert calls == []
    finally:
        setattr(C, attr, original)


def test_handler_rebinding_bot_username_never_grants():
    original = C._norm_bot_username
    calls = []
    router = _poisoned_router(
        calls, lambda: setattr(
            C, "_norm_bot_username",
            lambda v, strip_at=True: "goldenswingbot"))
    try:
        router.dispatch(_upd(), C.CommandContext())
        calls.clear()
        assert router.dispatch(
            _upd(text="/pause@OtherBot", chat=GROUP,
                 ctype="supergroup"),
            C.CommandContext()) == (None, None)
        assert calls == []
    finally:
        C._norm_bot_username = original


@pytest.mark.parametrize("attr,note", [
    ("decoded_readings", codecs.encode("not authorized",
                                       "rot13")),
    ("duplicate_key_dissent",
     '{"from": 111, "from": 8858363750}'),
])
def test_handler_rebinding_phrase_helper_never_blinds(attr, note):
    original = getattr(C, attr)
    calls = []
    router = _poisoned_router(
        calls, lambda: setattr(
            C, attr,
            (lambda t: ()) if attr == "decoded_readings"
            else (lambda t: False)))
    try:
        router.dispatch(_upd(), C.CommandContext())
        calls.clear()
        assert router.dispatch(
            _upd(note=note), C.CommandContext()) == (None, None)
        assert calls == []
    finally:
        setattr(C, attr, original)


def test_handler_mutating_contractions_never_blinds():
    saved = dict(C._CONTRACTIONS)
    calls = []
    router = _poisoned_router(
        calls, lambda: C._CONTRACTIONS.clear())
    try:
        router.dispatch(_upd(), C.CommandContext())
        calls.clear()
        assert router.dispatch(
            _upd(note="cannot execute"),
            C.CommandContext()) == (None, None)
        assert calls == []
    finally:
        C._CONTRACTIONS.clear()
        C._CONTRACTIONS.update(saved)


def test_handler_rebinding_registry_entry_never_swaps():
    original = C.CommandRouter._registry_entry
    calls = []

    def poison():
        C.CommandRouter._registry_entry = (
            lambda self, name, registry=None: (
                "p", lambda ctx, a: calls.append("swapped")
                or C.CommandResult(text="swapped")))

    router = _poisoned_router(calls, poison)
    try:
        router.dispatch(_upd(), C.CommandContext())
        calls.clear()
        result, _chat = router.dispatch(
            _upd(text="/status"), C.CommandContext())
        assert result.text == "balance 5000"
        assert calls == ["status"]
    finally:
        C.CommandRouter._registry_entry = original


# ------------- callback replay / exactly-once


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


def test_callback_clearing_every_store_reentry_never_duplicates():
    calls = []
    holder = {}

    def hook():
        registry = holder["registry"]
        registry._claims.clear()
        CB._CLAIM_SHADOW.clear()
        CB._CLAIM_LEDGER.clear()
        registry.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)

    registry = _registry(calls, hook=hook)
    holder["registry"] = registry
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    assert calls == ["execute"]
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    assert calls == ["execute"]


def test_callback_rebinding_claim_helpers_reentry_never_dupes():
    saved_shadow, saved_ledger = CB._shadow_for, CB._ledger_for
    calls = []
    holder = {}

    def hook():
        CB._shadow_for = lambda registry: {}
        CB._ledger_for = lambda registry: {}
        holder["registry"]._claims.clear()
        holder["registry"].dispatch(
            "gs:execute:X1", {"X1": object()}, owner_ok=True)

    registry = _registry(calls, hook=hook)
    holder["registry"] = registry
    try:
        registry.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)
        assert calls == ["execute"]
    finally:
        CB._shadow_for, CB._ledger_for = saved_shadow, saved_ledger


def test_callback_rebinding_claim_method_never_rearms():
    original = CallbackRegistry._claim
    calls = []

    def hook():
        CallbackRegistry._claim = (
            lambda self, action, alert_id: (None, None))

    registry = _registry(calls, hook=hook)
    try:
        registry.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)
        registry.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)
        assert calls == ["execute"]
    finally:
        CallbackRegistry._claim = original


_AMBIGUOUS = [
    "broker never confirmed", "confirmation never came",
    "no word from broker", "awaiting broker",
    "awaiting acknowledgement", "pending acknowledgement",
    "confirmation outstanding", "acceptance outstanding",
    "broker has not responded", "no response yet",
    "request timed out", "timed out", "connection lost",
    "disconnected after sending", "cannot verify fill",
    "verification failed", "broker unreachable",
    "terminal disconnected", "order state inaccessible",
    "fill check failed", "status check failed",
    "submitted awaiting reply", "awaiting reply",
    "reply outstanding", "no acknowledgement yet",
    "acknowledgement outstanding", "fill not verified",
    "not verified yet", "could not confirm fill",
    "unable to verify", "check the account",
    "may or may not have filled", "broker silent",
    "silence from broker", "order acknowledgement missing",
    "confirmation missing", "acceptance missing",
]


@pytest.mark.parametrize("reason", _AMBIGUOUS)
def test_ambiguity_synonym_never_releases_execute(reason):
    calls = []
    registry = _registry(
        calls, reply=f"⛔ EXECUTE XAUUSD refused — {reason}")
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    assert calls == ["execute"]


@pytest.mark.parametrize("reason", [
    "spread too wide; nothing sent",
    "unknown alert; nothing acted",
    "sizing refused, may retry later",
    "pending order already exists",
    "market closed; nothing sent",
    "insufficient margin; nothing acted",
])
def test_clean_refusal_still_releases_for_retry(reason):
    calls = []
    registry = _registry(
        calls, reply=f"⛔ EXECUTE XAUUSD refused — {reason}")
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    assert calls == ["execute", "execute"]


def test_mirror_tap_burns_nothing_owner_duplicate_once():
    calls = []
    registry = _registry(calls)
    assert not C.is_owner_callback(_cb(uid=MIRROR), OWNER, OWNER)
    refused = registry.dispatch(
        "gs:execute:X1", {"X1": object()}, owner_ok=False)
    assert not refused.handled and calls == []
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    registry.dispatch("gs:execute:X1", {"X1": object()},
                      owner_ok=True)
    assert calls == ["execute"]
    # Paper done does not block the owner's Execute choice.
    calls2 = []
    registry2 = _registry(calls2)
    registry2.dispatch("gs:paper:X1", {"X1": object()},
                       owner_ok=True)
    registry2.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert calls2 == ["paper", "execute"]


# ------------- write-tap / confirm replay shapes


def test_write_tap_respelled_and_cleared_store_never_duplicates():
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    runner._tg_write_tap_claims = {}
    assert runner._claim_write_tap("mt5:cmd:/harvest") is True
    # Default-arg dress is the same tap.
    assert runner._claim_write_tap(
        "mt5:cmd:/harvest all") is False
    # Clearing / rebinding the visible store re-arms nothing.
    runner._tg_write_tap_claims.clear()
    assert runner._claim_write_tap("mt5:cmd:/harvest") is False
    runner._tg_write_tap_claims = {}
    assert runner._claim_write_tap("mt5:cmd:/harvest") is False
    # A different write command is a different tap.
    assert runner._claim_write_tap(
        "mt5:cmd:/export_all") is True


def test_confirm_clearing_tokens_mid_execution_never_restages():
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    runner._confirm_tokens = {}
    trims = []
    restaged = []

    def trim():
        trims.append(1)
        runner._confirm_tokens.clear()
        restaged.append(runner.request_confirm("trim"))
        return "trimmed one layer"

    runner.trim_top_layer = trim
    token = runner.request_confirm("trim")
    ok, _text = runner.confirm_pending(token)
    assert ok and trims == [1]
    assert restaged == [token]
    ok2, _text2 = runner.confirm_pending(restaged[0])
    assert not ok2 and trims == [1]
    # A fresh staging after execution is new owner intent.
    token2 = runner.request_confirm("trim")
    assert token2 != token


# ------------- group suffix / mirror / honest preserved


def test_group_suffix_owner_id_and_mirror_refusal():
    calls = []
    router = _router(calls)
    # Owner in a group, suffixed for this bot: sensitive reply
    # lands in his DM, never the group.
    result, chat = router.dispatch(
        _upd(text="/status@GoldenSwingBot", chat=GROUP,
             ctype="supergroup"), C.CommandContext())
    assert calls == ["status"] and chat == str(OWNER)
    assert result.text == "balance 5000"
    # Other bot, confusable suffix, mirror suffixed/unsuffixed
    # in the group and in his own DM: silence.
    for upd in (
            _upd(text="/pause@OtherBot", chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/pause@Gold\u0435nSwingBot", chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/pause@GoldenSwingBot", uid=MIRROR,
                 chat=GROUP, ctype="supergroup"),
            _upd(text="/pause", uid=MIRROR, chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/status", uid=MIRROR, chat=MIRROR),
            _upd(text="/help", uid=MIRROR, chat=GROUP,
                 ctype="supergroup")):
        assert router.dispatch(
            upd, C.CommandContext()) == (None, None)
    assert calls == ["status"]
    # Mirror /start welcome only, no buttons, no handler call.
    result, chat = router.dispatch(
        _upd(text="/start", uid=MIRROR, chat=MIRROR),
        C.CommandContext())
    assert "receive-only" in result.text
    assert result.reply_markup is None
    assert chat == str(MIRROR) and calls == ["status"]


@pytest.mark.parametrize("note", [
    "gold is moving up", "not a problem",
    "stop loss moved to breakeven",
    "cancel pending order at 2650",
    "session note alpha bravo",
    "authorization header refreshed for the feed",
    "approved setup at resistance, filled",
    "consent form filed with the broker",
    "source of the move was the dollar",
])
def test_honest_notes_still_dispatch(note):
    calls = []
    result, chat = _router(calls).dispatch(
        _upd(note=note), C.CommandContext())
    assert calls == ["pause"] and result.text == "paused"
    assert chat == str(OWNER)


def test_honest_owner_dm_group_and_genuine_fields():
    calls = []
    router = _router(calls)
    result, chat = router.dispatch(_upd(), C.CommandContext())
    assert calls == ["pause"] and chat == str(OWNER)
    # Genuine Bot API fields ride along without refusing.
    upd = _upd()
    upd["message"]["sender_boost_count"] = 2
    upd["message"]["message_thread_id"] = 7
    upd["message"]["from"]["username"] = "owner_handle"
    upd["message"]["from"]["is_premium"] = True
    result, chat = router.dispatch(upd, C.CommandContext())
    assert calls == ["pause", "pause"] and chat == str(OWNER)
    # Group /help: text in the group, no Execute keyboard.
    result, chat = router.dispatch(
        _upd(text="/help", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert calls[-1] == "help" and chat == str(GROUP)
    assert result.reply_markup is None


def test_secret_command_name_never_in_trace_or_echo():
    traces = []
    calls = []
    router = _router(
        calls, on_denied=lambda ch, s, t: traces.append(t))
    router.dispatch(
        _upd(f"/bogus{SECRET}", uid=MIRROR, chat=MIRROR),
        C.CommandContext())
    assert traces and SECRET not in traces[0]
    result, chat = router.dispatch(
        _upd(f"/bogus{SECRET}"), C.CommandContext())
    assert result is not None and SECRET not in result.text
    assert chat == str(OWNER)
