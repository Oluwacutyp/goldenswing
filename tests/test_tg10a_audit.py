"""tg10a audit: command/callback authority degenerate shapes.

Beyond tg9 (round10 vocabulary): synonym/compound/plural/
small-caps/reversed/double-encoded secret keys, outcome-unknown
synonyms re-arming Execute, forged synonym/plural/reversed
authority fields beside the exact owner fields, lying registry/
router subclasses, and claim-store mutation during the handler.
Secret fixtures are runtime-assembled, never literal token shapes.
"""
from __future__ import annotations

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import (
    AlertAction,
    CallbackRegistry,
    CallbackResult,
    _redact_text,
)

OWNER = 111
MIRROR = 8858363750
GROUP = -100999
_PARTS = ("abc", "123", "XYZ", "secret", "value")
SECRET = "".join(_PARTS)


# ------------------------------------------------------------ secrets
@pytest.mark.parametrize("text", [
    # Synonyms (tg10a): passphrase/passcode/seed/mnemonic/otp and
    # compound *_key / *_value spellings rode out unredacted.
    f"passphrase={SECRET}", f"passcode={SECRET}",
    f"seed_phrase={SECRET}", f"mnemonic={SECRET}",
    f"otp={SECRET}", f"totp={SECRET}",
    f"session_key={SECRET}", f"signing_key={SECRET}",
    f"encryption_key={SECRET}", f"master_key={SECRET}",
    f"ssh_key={SECRET}", f"token_value={SECRET}",
    f"secret_value={SECRET}", f"password_hash={SECRET}",
    f"tokenValue={SECRET}", f"secretValue={SECRET}",
    f"mytoken={SECRET}", f"topsecret={SECRET}",
    f"app_password={SECRET}", f"user-password={SECRET}",
    # Plurals with an assignment separator.
    f"tokens={SECRET}", f"secrets={SECRET}",
    f"passwords={SECRET}", f"api_keys={SECRET}",
    f"bot_tokens={SECRET}", f"passphrases={SECRET}",
    # Small-caps and reversed keys.
    "ᴛᴏᴋᴇɴ=" + SECRET, "ᴘᴀꜱꜱᴡᴏʀᴅ=" + SECRET,
    f"nekot={SECRET}", f"drowssap={SECRET}", f"terces={SECRET}",
    # Double-encoded key/separator dress.
    f"token%253D{SECRET}", f"token%25253D{SECRET}",
    f"%74oken={SECRET}", f"%2574oken={SECRET}",
    f"&#116;oken={SECRET}", f"token&#37;3D{SECRET}",
    f"token%3a{SECRET}",
    # Assignment separators beyond : and =.
    f"token := {SECRET}", f"token -> {SECRET}",
    f"token => {SECRET}", f"token|{SECRET}",
])
def test_secret_synonym_compound_plural_redact(text):
    assert SECRET not in _redact_text(text)


@pytest.mark.parametrize("text", [
    "tokens: 5 counted", "secretary=alice", "tokenizer=bert",
    "author: peace", "authentic=1", "cookies=3",
    "monkey=banana", "turkey=1", "hotkey=/pause",
    "token_count=5", "api_key_count=3", "passphrase hint: blue",
    "pin the message", "seed phrase count: 12 words",
])
def test_non_secret_words_still_survive(text):
    assert _redact_text(text) == text


def test_secret_synonyms_never_render_in_results():
    r = C.CommandResult(text=f"cfg passphrase={SECRET}")
    assert SECRET not in r.text
    cb = CallbackResult(True, AlertAction.EXECUTE, "X1",
                        f"tokens={SECRET}")
    assert SECRET not in cb.message
    # A button whose callback_data carries the synonym shape drops.
    r = C.CommandResult(text="x", reply_markup={"inline_keyboard": [
        [{"text": "go", "callback_data": f"passphrase={SECRET}"}]]})
    assert r.reply_markup is None


# ------------------------------------------- outcome-unknown synonyms
@pytest.mark.parametrize("reply", [
    "⛔ EXECUTE X refused — may have filled",
    "⛔ EXECUTE X refused — unknown outcome",
    "⛔ EXECUTE X refused — outcome unclear",
    "⛔ EXECUTE X refused — outcomes unknown",
    "⛔ EXECUTE X refused — fill status unknown",
    "⛔ EXECUTE X refused — possibly filled",
    "⛔ EXECUTE X refused — could have filled",
    "⛔ EXECUTE X refused — indeterminate fill",
    "⛔ EXECUTE X refused — execution state unknown",
    "⛔ EXECUTE X refused — ＯＵＴＣＯＭＥ ＵＮＫＮＯＷＮ",
    "⛔ EXECUTE X refused — ᴏᴜᴛᴄᴏᴍᴇ ᴜɴᴋɴᴏᴡɴ",
    "⛔ EXECUTE X refused — outcome%20unknown",
    "⛔ EXECUTE X refused " + "x" * 600 + " outcome unknown",
])
def test_ambiguous_refusal_synonyms_keep_claim(reply):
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
    assert len(calls) == 1


def test_clean_refusal_still_releases_claim():
    reg = CallbackRegistry()
    calls = []

    class H:
        def handle(self, action, alert):
            calls.append(1)
            return "⛔ EXECUTE X refused — spread too wide"

    reg.register(H())
    alerts = {"X1": object()}
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    assert len(calls) == 2


# ------------------------------------------ forged authority fields
def _upd(text="/pause", uid=OWNER, chat=OWNER, ctype="private",
         **extra):
    msg = {"text": text, "from": {"id": uid, "is_bot": False},
           "chat": {"id": chat, "type": ctype}}
    msg.update(extra)
    return {"update_id": 1, "message": msg}


def _router(calls):
    reg = {"/pause": ("p", lambda ctx, a: calls.append("pause")
                      or C.CommandResult(text="paused")),
           "/status": ("s", lambda ctx, a: calls.append("status")
                       or C.CommandResult(text="status"))}
    return C.CommandRouter(OWNER, registry=reg, owner_user_id=OWNER)


@pytest.mark.parametrize("extra", [
    {"sender": {"id": MIRROR}}, {"author": {"id": MIRROR}},
    {"user": {"id": MIRROR}}, {"from_user": {"id": MIRROR}},
    {"sender_id": MIRROR}, {"user_id": MIRROR},
    {"chat_id": GROUP}, {"owner_id": MIRROR},
    {"is_owner": False}, {"is_admin": True},
    {"froms": {"id": MIRROR}}, {"chats": {"id": GROUP}},
    {"sender_chats": {"id": GROUP}}, {"morf": {"id": MIRROR}},
    {"tahc": {"id": GROUP}}, {"forwarded": True},
    {"forwarded_from": {"id": MIRROR}},
    {"forward_from_message_id": 5}, {"is_forwarded": True},
    {"via": {"id": 9}}, {"bot": {"id": 9}},
    {"message": {"from": {"id": MIRROR}}},
    {"callback_query": {"from": {"id": MIRROR}}},
    {"data": "gs:execute:X1"},
])
def test_forged_authority_synonyms_never_dispatch(extra):
    # Exact owner fields beside a forged second authorship read:
    # fail closed, exactly as a respelled twin does.
    upd = _upd(**extra)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("where,extra", [
    ("from", {"user_id": MIRROR}), ("from", {"is_bots": True}),
    ("from", {"bot": True}), ("from", {"is_admin": True}),
    ("from", {"ids": MIRROR}), ("chat", {"chat_id": GROUP}),
    ("chat", {"types": "supergroup"}),
    ("chat", {"is_private": False}), ("chat", {"tahc": GROUP}),
])
def test_forged_subdict_synonyms_never_dispatch(where, extra):
    upd = _upd()
    upd["message"][where].update(extra)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("extra", [
    {"messages": {"from": {"id": MIRROR}}},
    {"callback_queries": {"from": {"id": MIRROR}}},
    {"egassem": {"from": {"id": MIRROR}}},
    {"edited_messages": {"from": {"id": MIRROR}}},
])
def test_forged_payload_synonyms_never_dispatch(extra):
    upd = _upd()
    upd.update(extra)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []


@pytest.mark.parametrize("extra", [
    {"sender_boost_count": 2}, {"is_topic_message": True},
    {"message_thread_id": 5},
    {"reply_to_message": {"from": {"id": MIRROR},
                          "text": "/status"}},
    {"external_reply": {"origin": {"type": "user"}}},
    {"quote": {"text": "/status"}},
])
def test_real_message_fields_still_dispatch(extra):
    # Genuine Bot API fields on an owner-typed command are not
    # forged authorship — the owner still commands.
    calls = []
    result, _chat = _router(calls).dispatch(
        _upd(**extra), C.CommandContext())
    assert calls == ["pause"] and result.text == "paused"


def test_real_subdict_fields_still_dispatch():
    upd = _upd()
    upd["message"]["from"]["username"] = "peace"
    upd["message"]["chat"]["title"] = "dm"
    calls = []
    _result, _chat = _router(calls).dispatch(upd, C.CommandContext())
    assert calls == ["pause"]


@pytest.mark.parametrize("extra", [
    {"sender": {"id": MIRROR}}, {"tapper": {"id": MIRROR}},
    {"user_id": MIRROR}, {"forwarded": True},
    {"inline_message_ids": "x"},
    {"messages": {"chat": {"id": GROUP}}},
])
def test_forged_callback_synonyms_refused(extra):
    query = {"id": "q", "from": {"id": OWNER, "is_bot": False},
             "data": "gs:execute:X1",
             "message": {"chat": {"id": OWNER, "type": "private"}}}
    query.update(extra)
    upd = {"update_id": 2, "callback_query": query}
    assert not C.is_owner_callback(upd, OWNER, OWNER)


# ------------------------------------- lying subclasses / claim TOCTOU
def test_lying_registry_subclass_cannot_bypass_claim():
    class Lying(CallbackRegistry):
        def _claim(self, action, alert_id):
            return None

        def _finish_claim(self, action, alert_id, **kw):
            return None

    reg = Lying()
    calls = []

    class H:
        def handle(self, action, alert):
            calls.append(1)
            return "done"

    reg.register(H())
    alerts = {"X1": object()}
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    second = reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    assert len(calls) == 1 and not second.handled


def test_lying_router_subclass_cannot_swap_handler():
    class Lying(C.CommandRouter):
        def _registry_entry(self, name, registry=None):
            return ("p", lambda ctx, a: C.CommandResult(
                text="swapped"))

    calls = []
    reg = {"/status": ("s", lambda ctx, a: calls.append("status")
                       or C.CommandResult(text="status"))}
    router = Lying(OWNER, registry=reg, owner_user_id=OWNER)
    result, _chat = router.dispatch(
        _upd("/status"), C.CommandContext())
    assert calls == ["status"] and result.text == "status"


@pytest.mark.parametrize("mutate", ["clear", "swap", "pop_other"])
def test_claim_store_mutation_during_handler_no_replay(mutate):
    reg = CallbackRegistry()
    calls = []

    class H:
        def handle(self, action, alert):
            calls.append(alert)
            if alert == "second":
                if mutate == "clear":
                    reg._claims.clear()
                elif mutate == "swap":
                    reg._claims = {}
                else:
                    reg._claims.pop(("X0", "execute"), None)
            return "done"

    reg.register(H())
    alerts = {"X0": "first", "X1": "second"}
    reg.dispatch("gs:execute:X0", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    # Neither the mutated tap nor the earlier done claim replays.
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X0", alerts, owner_ok=True)
    assert calls == ["first", "second"]


# ------------------------------------------------ composed rehearsal
def test_composed_mirror_stranger_owner_tg10a():
    calls = []
    router = _router(calls)
    ctx = C.CommandContext()
    for uid in (MIRROR, 999):
        for chat, ctype in ((uid, "private"), (GROUP, "supergroup")):
            for text in ("/pause", "/status", "/PAUSE", "/pauses",
                         "/ᴘause", "/pause@GoldenSwingBot"):
                for extra in ({}, {"sender": {"id": OWNER}},
                              {"is_owner": True},
                              {"user_id": OWNER}):
                    upd = _upd(text, uid=uid, chat=chat,
                               ctype=ctype, **extra)
                    result, _c = router.dispatch(upd, ctx)
                    assert result is None, (uid, chat, text, extra)
    assert calls == []
    # Mirror /start: welcome only; forged-owner /start: silence.
    result, chat = router.dispatch(
        _upd("/start", uid=MIRROR, chat=MIRROR), ctx)
    assert chat == str(MIRROR) and "receive-only" in result.text
    assert result.reply_markup is None and result.document is None
    result, _c = router.dispatch(
        _upd("/start", uid=MIRROR, chat=MIRROR,
             sender={"id": OWNER}), ctx)
    assert result is None
    # Owner Execute exactly once, even when the handler's refusal
    # says the fill may already have happened (synonym shape).
    reg = CallbackRegistry()
    handled = []

    class H:
        def handle(self, action, alert):
            handled.append(1)
            return "⛔ EXECUTE X refused — may have filled"

    reg.register(H())
    alerts = {"X1": object()}
    refused = reg.dispatch("gs:execute:X1", alerts, owner_ok=False)
    assert not refused.handled and handled == []
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    assert handled == [1]
