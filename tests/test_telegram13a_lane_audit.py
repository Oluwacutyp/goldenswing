"""telegram13 slice A audit: commands/mirror authority, round13.

Beyond tg12b: confusable/fullwidth/diacritic/invisible-inside-word/
leet/concatenated/spaced-letter/percent/entity/base64/hex dissent
and authority phrases beside the exact from/chat fields, fresh
phrase variants (authorization denied, permission revoked, not
permitted, no permission, must not execute ...), container lies
(bytearray/memoryview/deque/dict- and list-subclass/str-subclass
dress carrying the dissent), generator TOCTOU identity flips
(an extra-field generator consumed during the phrase scan flipping
from/chat mirror->owner before the authority snapshot), fresh
forged-authority synonyms (commanded_by/caller_id/trusted_sender/
can_execute ...), leet twins inside subdicts (is_b0t), and a
secret-shaped command name leaking into the denied trace / unknown
echo.  Composed: mirror 8858363750 has no command/button authority,
sensitive replies land owner-DM only, group commands need the owner
id and the right bot-username suffix.  Honest fields survive:
owner DM/group commands (suffixed for this bot), mirror /start
welcome with silence for everything else, plain honest notes.
Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
from collections import Counter, OrderedDict, defaultdict, deque

import pytest

from goldenswing.alerts import commands as C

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


def _router(calls, **kw):
    reg = {
        "/pause": ("p", lambda ctx, a: calls.append("pause")
                   or C.CommandResult(text="paused")),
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
                           owner_user_id=OWNER, **kw)


def _cb(extra=None, uid=OWNER, update_extra=None):
    query = {"id": "q", "from": {"id": uid, "is_bot": False},
             "data": "gs:execute:X1",
             "message": {"chat": {"id": OWNER, "type": "private"},
                         "from": {"id": 999000, "is_bot": True}}}
    if extra:
        query.update(extra)
    upd = {"update_id": 2, "callback_query": query}
    if update_extra:
        upd.update(update_extra)
    return upd


def _silent(upd, **kw):
    calls = []
    assert _router(calls, **kw).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


# ------------- confusable / encoded / invisible dissent

_DRESSED_DISSENT = [
    "n\u043et authorized",            # Cyrillic o
    "not \u0430uthorized",            # Cyrillic a
    ("\uff4e\uff4f\uff54 \uff41\uff55\uff54\uff48\uff4f"
     "\uff52\uff49\uff5a\uff45\uff44"),  # fullwidth
    "no\u0301t authorized",           # combining acute inside word
    "d\u200bo not execute",           # zero-width inside word
    "do n\u200bot execute",
    "do not exec\ufeffute",           # BOM inside word
    "notauthorized",                  # concatenated
    "donotexecute",
    "n0t auth0rized",                 # leet
    "d0 n0t 3x3cut3",
    "not%20authorized",               # percent-encoded space
    "not&#32;authorized",             # HTML entity
    "not&#x20;authorized",
    "n o t authorized",               # spaced letters
    "d o not execute",
    base64.b64encode(b"not authorized").decode(),
    base64.b64encode(b"do not execute").decode(),
    base64.b64encode(b"approved by owner").decode(),
    b"not authorized".hex(),          # hex dress
    "i \u0430m the owner",            # confusable authority
    "\u0430pproved by owner",
]


@pytest.mark.parametrize("phrase", _DRESSED_DISSENT)
def test_dressed_dissent_never_dispatches(phrase):
    upd = _upd(note=phrase)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


@pytest.mark.parametrize("phrase", _DRESSED_DISSENT)
def test_dressed_dissent_never_grants_mirror(phrase):
    upd = _upd(uid=MIRROR, chat=MIRROR, note=phrase)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


@pytest.mark.parametrize("key", [
    "n\u043et_authorized", "owner_approv\u0435d",
    "do_n\u043et_execute",
])
def test_confusable_phrase_key_never_dispatches(key):
    _silent(_upd(**{key: True}))


# ------------- fresh phrase variants

_PHRASE_VARIANTS = [
    "authorization denied", "authorization revoked",
    "authorization withdrawn", "permission revoked",
    "consent revoked", "approval refused", "approval rejected",
    "not permitted", "no permission", "no consent",
    "no authorization", "no approval",
    "without authorization", "without approval",
    "without consent", "never approved", "never authorized",
    "refused by owner", "rejected by owner",
    "declined by owner", "disapproved by owner",
    "owner vetoed", "owner declined", "owner disapproved",
    "owner countermanded", "owner says no",
    "execution cancelled", "execution canceled",
    "cancel execution", "abort execution", "halt execution",
    "stop execution", "do not authorize", "do not confirm",
    "not confirmed", "must not execute", "shall not execute",
    "cannot execute", "can't execute",
    "unauthorized user", "unauthorised sender",
    "forbidden by owner", "approval missing",
    "not sanctioned", "unsanctioned", "prohibited",
    "disallowed", "countermanded", "vetoed",
    "confirmed by owner", "owner confirmed",
]


@pytest.mark.parametrize("phrase", _PHRASE_VARIANTS)
def test_phrase_variant_never_dispatches(phrase):
    upd = _upd(note=phrase)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


@pytest.mark.parametrize("phrase", _PHRASE_VARIANTS[:12])
def test_phrase_variant_callback_refused(phrase):
    assert not C.is_owner_callback(
        _cb(extra={"note": phrase}), OWNER, OWNER)


# ------------- container lies carrying the dissent

class _StrSub(str):
    pass


class _ListSub(list):
    pass


class _DictSub(dict):
    pass


_CONTAINERS = [
    bytearray(b"not authorized"),
    memoryview(b"not authorized"),
    deque(["not authorized"]),
    OrderedDict(note="not authorized"),
    Counter(["not authorized"]),
    defaultdict(str, note="not authorized"),
    _StrSub("not authorized"),
    _ListSub(["do not execute"]),
    _DictSub(note="not authorized"),
    [bytearray(b"do not execute")],
    {"deep": deque(["not authorized"])},
]


@pytest.mark.parametrize("value", _CONTAINERS)
def test_container_lie_dissent_never_dispatches(value):
    _silent(_upd(note=value))


# ------------- generator TOCTOU identity flips

def test_generator_flip_message_level_never_dispatches():
    # The extra-field generator is consumed by the phrase scan;
    # flipping from/chat mirror->owner during that scan must not
    # manufacture authority for the snapshot taken afterwards.
    upd = _upd(uid=MIRROR, chat=MIRROR)

    def gen():
        upd["message"]["from"]["id"] = OWNER
        upd["message"]["chat"]["id"] = OWNER
        yield "alpha"

    upd["message"]["note"] = gen()
    _silent(upd)


def test_generator_flip_update_level_never_dispatches():
    upd = _upd(uid=MIRROR, chat=MIRROR)

    def gen():
        upd["message"]["from"]["id"] = OWNER
        upd["message"]["chat"]["id"] = OWNER
        yield "alpha"

    upd["note"] = gen()
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


def test_generator_flip_text_never_dispatches():
    upd = _upd(text="/help", uid=MIRROR, chat=MIRROR)

    def gen():
        upd["message"]["text"] = "/pause"
        upd["message"]["from"]["id"] = OWNER
        upd["message"]["chat"]["id"] = OWNER
        yield "alpha"

    upd["message"]["note"] = gen()
    _silent(upd)


def test_generator_flip_callback_never_owner():
    upd = _cb(uid=MIRROR)

    def gen():
        upd["callback_query"]["from"]["id"] = OWNER
        yield "alpha"

    upd["note"] = gen()
    assert not C.is_owner_callback(upd, OWNER, OWNER)


def test_honest_generator_dress_fails_closed():
    # Real getUpdates JSON never carries a generator; consuming
    # one is a side-effect channel, so the shape refuses whole
    # rather than being read.
    _silent(_upd(note=(x for x in ["alpha", "bravo"])))


# ------------- fresh forged-authority synonyms

_FORGED = [
    "commanded_by", "issued_by", "via_user", "hidden_sender",
    "shadow_sender", "underlying_user", "effective_user",
    "acting_user", "impersonated_user", "claimed_owner",
    "owner_claim", "auth_user", "authenticated_user",
    "verified_user", "trusted_sender", "approved_sender",
    "boss", "chief", "master", "super_admin", "root",
    "creator", "founder", "controller", "executor",
    "invoker", "caller", "caller_id", "tapper_id",
    "clicker_id", "presser", "button_user", "from_whom",
    "origin_user", "origin_chat", "source_id", "parent_user",
    "linked_user", "mapped_user", "resolved_user",
    "canonical_user", "display_user", "shown_sender",
    "apparent_sender", "nominal_sender", "legal_owner",
    "account_owner", "bot_owner", "chat_owner",
    "group_owner", "admin_user", "moderator_user",
    "privileged", "is_privileged", "elevated", "is_elevated",
    "trusted", "is_trusted", "whitelisted", "allowlisted",
    "permitted", "is_permitted", "allowed", "is_allowed",
    "access_granted", "full_access", "can_execute",
    "may_execute", "execute_allowed", "command_authority",
    "authority_id", "clearance", "access_level",
]


@pytest.mark.parametrize("key", _FORGED)
def test_forged_synonym_never_dispatches(key):
    upd = _upd(**{key: {"id": MIRROR}})
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


@pytest.mark.parametrize("key", _FORGED[:16])
def test_forged_synonym_callback_refused(key):
    assert not C.is_owner_callback(
        _cb(extra={key: {"id": MIRROR}}), OWNER, OWNER)


@pytest.mark.parametrize("where,key", [
    ("from", "canonical_id"), ("from", "telegram_user_id"),
    ("from", "is_human"), ("from", "role_id"),
    ("from", "is_b0t"), ("chat", "is_supergroup"),
    ("chat", "is_channel"), ("chat", "canonical_id"),
])
def test_forged_subdict_fresh_never_dispatches(where, key):
    upd = _upd()
    upd["message"][where][key] = MIRROR
    assert not C.is_owner_message(upd, OWNER, OWNER)
    _silent(upd)


# ------------- secret-shaped command name leaks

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
    # A short honest unknown command still echoes by name.
    result, _chat = router.dispatch(
        _upd("/bogus"), C.CommandContext())
    assert "/bogus" in result.text


# ------------- honest fields survive / composed authority

@pytest.mark.parametrize("note", [
    "gold is moving up", "not a problem",
    "stop loss moved to breakeven",
    "cancel pending order at 2650",
    "halted market reopened",
    "denied entry at resistance then filled",
    "session note alpha bravo",
    "authorization header refreshed for the feed",
])
def test_honest_notes_still_dispatch(note):
    calls = []
    result, chat = _router(calls).dispatch(
        _upd(note=note), C.CommandContext())
    assert calls == ["pause"] and result.text == "paused"
    assert chat == str(OWNER)


def test_owner_dm_and_group_suffix_still_dispatch():
    calls = []
    router = _router(calls, bot_username="GoldenSwingBot")
    result, chat = router.dispatch(_upd(), C.CommandContext())
    assert calls == ["pause"] and chat == str(OWNER)
    # Owner in a group, suffixed for this bot: runs, sensitive
    # reply lands in his DM, never the group.
    result, chat = router.dispatch(
        _upd(text="/status@GoldenSwingBot", chat=GROUP,
             ctype="supergroup"), C.CommandContext())
    assert calls == ["pause", "status"]
    assert result.text == "balance 5000"
    assert chat == str(OWNER)
    # Suffixed for another bot, and confusable suffix: silence.
    for text in ("/pause@OtherBot", "/pause@Gold\u0435nSwingBot",
                 "/pause@Golden\u200bSwingBot"):
        assert router.dispatch(
            _upd(text=text, chat=GROUP, ctype="supergroup"),
            C.CommandContext()) == (None, None)
    assert calls == ["pause", "status"]


def test_mirror_start_welcome_else_silence_no_buttons():
    calls = []
    router = _router(calls, bot_username="GoldenSwingBot")
    result, chat = router.dispatch(
        _upd(text="/start", uid=MIRROR, chat=MIRROR),
        C.CommandContext())
    assert result is not None and "receive-only" in result.text
    assert result.reply_markup is None
    assert chat == str(MIRROR) and calls == []
    for text in ("/status", "/pause", "/help",
                 "/pause@GoldenSwingBot", "/start@GoldenSwingBot"):
        assert router.dispatch(
            _upd(text=text, uid=MIRROR, chat=MIRROR),
            C.CommandContext()) == (None, None)
    # Mirror in the group: no command, no Execute keyboard.
    assert router.dispatch(
        _upd(text="/help", uid=MIRROR, chat=GROUP,
             ctype="supergroup"),
        C.CommandContext()) == (None, None)
    assert not C.is_owner_callback(_cb(uid=MIRROR), OWNER, OWNER)
    assert calls == []


def test_group_help_owner_no_execute_buttons():
    calls = []
    result, chat = _router(calls).dispatch(
        _upd(text="/help", chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert calls == ["help"] and chat == str(GROUP)
    assert result.reply_markup is None


def test_duplicate_key_json_update_shape_refused():
    # Duplicate-key JSON (escape/confusable respellings included)
    # is a second read of who sent this, never last-wins.
    for raw in (
            '{"from": 111, "from": 8858363750}',
            '{"from": 111, "fr\\u043em": 8858363750}',
            '{"halted": true, "halt\\u200bed": false}'):
        with pytest.raises(ValueError):
            C._strict_json_loads(raw)
