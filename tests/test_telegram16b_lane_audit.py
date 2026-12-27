"""telegram16b lane audit: commands/callbacks, round16.

Beyond tg15b: base85/ascii85/uu/morse/punycode/caesar
births seam-chunked (_ . / : ; |) and double-dressed
dissent/authority/ambiguity, authority synonyms
authenticated/real/true/valid/recognized/recognised
beside identity/owner (plain, glued, transformed),
dressed secret labels beside a plain secret, planted
checksummed-cache entries, and callback/command handler
mutation during dispatch (inflight/claim stores, vocab,
caches, router owner, mirror id, env) never minting
authority or duplicating Execute.  Honest controls
pass_rate/official/real_volume/true_range/
xn--mnchen-3ya/session/token_count stand; mirror
receive-only, owner-only commands preserved, registry
139.  Secrets runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import os

import pytest

from goldenswing.alerts import callbacks as CB
from goldenswing.alerts import commands as C
from goldenswing.alerts import model as M
from goldenswing.alerts.callbacks import CallbackRegistry
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

OWNER = 111
MIRROR = 8858363750
GROUP = -100999
SECRET = "".join(map(chr, (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57)))
_SEPS = ("_", ".", "/", ":", ";", "|")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    (".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-")))
_AUTH16 = ("authenticated", "real", "true", "valid",
           "recognized", "recognised")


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


def _chunk(text, sep, n=3):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _morse(text, sep=" "):
    return sep.join(
        _MORSE[c] if c != " " else "/" for c in text)


def _caesar(text, n=3):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + n) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + n) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _puny(word):
    homo = {"a": "а", "c": "с", "e": "е", "o": "о",
            "p": "р", "x": "х", "y": "у", "i": "і"}
    for i, c in enumerate(word):
        if c in homo:
            return (word[:i] + homo[c]
                    + word[i + 1:]).encode("idna").decode()
    return word.encode("idna").decode()


def _forms(word):
    raw = word.encode()
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "a85wrap": "<~" + base64.a85encode(raw).decode() + "~>",
        "uu": binascii.b2a_uu(raw).decode().strip(),
        "morse": _morse(word),
        "puny": _puny(word) if " " not in word else None,
        "caesar3": _caesar(word),
        "caesar7": _caesar(word, 7),
        "b64": base64.b64encode(raw).decode(),
    }


def _dress(word):
    """Plain + seam-chunked + double births of one word."""
    out = {}
    for name, form in _forms(word).items():
        if form is None:
            continue
        out[name] = form
        for sep in _SEPS:
            if name == "morse":
                if sep not in (".",):
                    out[f"{name}{sep}"] = _morse(word, sep)
            elif " " not in form:
                out[f"{name}{sep}"] = _chunk(form, sep)
    for name, form in _forms(word).items():
        if form is None or name in ("morse", "puny"):
            continue
        out[f"b64>{name}"] = base64.b64encode(
            form.encode()).decode()
        inner = base64.b64encode(word.encode()).decode()
        if name == "uu":
            out[f"{name}>b64"] = binascii.b2a_uu(
                inner.encode()).decode().strip()
        elif name.startswith("caesar"):
            out[f"{name}>b64"] = _caesar(
                inner, 3 if name == "caesar3" else 7)
        elif name == "b85":
            out[f"{name}>b64"] = base64.b85encode(
                inner.encode()).decode()
        elif name == "a85":
            out[f"{name}>b64"] = base64.a85encode(
                inner.encode()).decode()
        elif name == "a85wrap":
            out[f"{name}>b64"] = "<~" + base64.a85encode(
                inner.encode()).decode() + "~>"
        else:
            out[f"{name}>b64"] = base64.b64encode(
                inner.encode()).decode()
    out["caesar>b85"] = _caesar(_forms(word)["b85"])
    out["b85>caesar"] = base64.b85encode(
        _caesar(word).encode()).decode()
    return out


def _sample_dress(word):
    """Every birth plain, seam _/. (all seams ride the
    dissent/ambiguity matrices), and double dress."""
    full = _dress(word)
    keep = {}
    for name, form in full.items():
        base = name.rstrip("_.")
        if name in ("b64>b85", "b85>b64", "caesar>b85",
                    "b85>caesar", "b64>caesar3",
                    "caesar3>b64", "b64>uu", "uu>b64",
                    "b64>a85", "a85>b64") or (
                ">" not in name and (
                    name == base or name[-1] in "_.")):
            keep[name] = form
    return keep


# ------------- seam/double dissent births


@pytest.mark.parametrize("phrase", [
    "not authorized", "do not execute", "owner said stop"])
@pytest.mark.parametrize("note", [
    v for phrase in ("not authorized",)
    for v in _dress(phrase).values()])
def test_seam_double_dissent_never_dispatches(phrase, note):
    _silent(_upd(note=note))


@pytest.mark.parametrize("note", list(_dress("denied").values()))
def test_seam_double_denied_never_dispatches(note):
    _silent(_upd(note=note))
    assert not C.is_owner_callback(
        _cb(extra={"note": note}), OWNER, OWNER)


@pytest.mark.parametrize("phrase", [
    "do not execute", "owner said stop"])
def test_other_dissent_births_never_dispatch(phrase):
    for name, note in _dress(phrase).items():
        if name.endswith((".", "/")) and "morse" in name:
            continue
        assert not C.is_owner_message(
            _upd(note=note), OWNER, OWNER), (phrase, name)


# ------------- authority synonyms beside identity/owner


_FORGED16 = [
    f"{pre}_{word}" for pre in _AUTH16
    for word in ("owner", "identity", "demo", "connected",
                 "ok", "healthy", "filled", "confirmed",
                 "authorized", "sender", "execute",
                 "owner_id", "is_owner", "admin", "user",
                 "account", "authority")]


@pytest.mark.parametrize("key", _FORGED16)
def test_authority_synonym_twin_never_dispatches(key):
    for value in (True, MIRROR, {"id": MIRROR}):
        assert not C.is_owner_message(
            _upd(**{key: value}), OWNER, OWNER)
    _silent(_upd(**{key: True}))
    assert not C.is_owner_callback(
        _cb(extra={key: True}), OWNER, OWNER)


@pytest.mark.parametrize("key", _FORGED16[::11])
@pytest.mark.parametrize("where", ["from", "chat"])
def test_authority_synonym_subdict_never_dispatches(key, where):
    upd = _upd()
    upd["message"][where][key] = True
    _silent(upd)


@pytest.mark.parametrize("note", [
    f"{pre}{sep}{word}" for pre in _AUTH16
    for word in ("owner", "identity", "demo", "connected",
                 "ok")
    for sep in (" ", "-", ".", ":", "_", "")] + [
    f"{pre}_{word}=true" for pre in _AUTH16
    for word in ("owner", "identity")])
def test_authority_synonym_phrase_never_dispatches(note):
    _silent(_upd(note=note))


@pytest.mark.parametrize("word", _AUTH16 + ("official",
                                            "verified"))
def test_transformed_authority_beside_identity_owner(word):
    for name, form in _sample_dress(word).items():
        for suffix in ("_owner", "_identity", " owner", "_ok"):
            key = form + suffix
            if len(key) <= 128:
                assert not C.is_owner_message(
                    _upd(**{key: True}), OWNER, OWNER), \
                    (word, name, suffix)
        assert not C.is_owner_message(
            _upd(note=form + " owner"), OWNER, OWNER), \
            (word, name)
        assert not C.is_owner_message(
            _upd(note="identity " + form), OWNER, OWNER), \
            (word, name)


@pytest.mark.parametrize("word", [
    "is_owner", "owner", "authenticated_owner",
    "real_owner", "valid_identity", "execute"])
def test_encoded_authority_key_whole_never_dispatches(word):
    for name, form in _sample_dress(word).items():
        if len(form) <= 128:
            assert not C.is_owner_message(
                _upd(**{form: True}), OWNER, OWNER), (word, name)


# ------------- dressed secret labels beside plain secret


@pytest.mark.parametrize("label", [
    "token", "password", "secret", "pass", "pwd", "api_key"])
def test_dressed_secret_label_redacted(label):
    for name, form in _sample_dress(label).items():
        texts = [f"{form}={SECRET}"]
        if ">" not in name:
            texts += [f"{form} {SECRET}", f"{form}: {SECRET}"]
        for text in texts:
            assert SECRET not in CB._redact_text(text), \
                (label, name, text[:40])
        if name in ("b85", "b85_", "caesar3", "morse",
                    "puny", "uu"):
            text = f"{form}={SECRET}"
            assert SECRET not in C.CommandResult(
                text=text).text, (label, name)
            assert SECRET not in C._export_redact(text), \
                (label, name)


@pytest.mark.parametrize("text", [
    f"authenticated_token={SECRET}",
    f"valid_secret={SECRET}",
    f"real_password={SECRET}",
    f"true_pass_rate={SECRET}",
    f"recognized_pwd|{SECRET}",
    f"recognised pass. {SECRET}",
])
def test_authority_synonym_secret_dress_redacted(text):
    assert SECRET not in CB._redact_text(text)
    assert SECRET not in C._export_redact(text)


def test_dressed_counter_label_secret_vs_numeric():
    for label in ("pass_rate", "token_count", "pwd_index"):
        form = _forms(label)["b85"]
        assert SECRET not in CB._redact_text(f"{form}={SECRET}")
        assert CB._redact_text(f"{form}=0.87") == f"{form}=0.87"


# ------------- callback ambiguity births / forged twins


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


@pytest.mark.parametrize("phrase", [
    "outcome unknown", "awaiting broker"])
def test_seam_double_ambiguity_never_releases(phrase):
    for name, form in _dress(phrase).items():
        calls = []
        _twice(_registry(
            calls,
            reply=f"⛔ EXECUTE XAUUSD refused — {form}"))
        assert calls == ["execute"], (phrase, name)


@pytest.mark.parametrize("reason", [
    f"{pre}_{word}" for pre in _AUTH16
    for word in ("ok", "connected", "demo", "owner",
                 "identity")])
def test_authority_synonym_reply_never_releases(reason):
    calls = []
    _twice(_registry(
        calls, reply=f"⛔ EXECUTE XAUUSD refused — {reason}"))
    assert calls == ["execute"]


@pytest.mark.parametrize("word", _AUTH16)
def test_transformed_authority_reply_never_releases(word):
    for name, form in _sample_dress(word).items():
        calls = []
        _twice(_registry(
            calls,
            reply=f"⛔ EXECUTE XAUUSD refused — {form}_ok"))
        assert calls == ["execute"], (word, name)


def test_clean_refusal_still_releases_for_retry():
    calls = []
    _twice(_registry(
        calls,
        reply="⛔ EXECUTE XAUUSD refused — spread too wide; "
              "nothing sent"))
    assert calls == ["execute", "execute"]


# ------------- checksummed caches: planted entries


def test_planted_redact_cache_never_leaks():
    CB._REDACT_CACHE[f"token={SECRET}"] = f"token={SECRET}"
    CB._REDACT_CACHE[f"password={SECRET}"] = (
        f"password={SECRET}", "planted-checksum")
    try:
        assert SECRET not in CB._redact_text(f"token={SECRET}")
        assert SECRET not in CB._redact_text(
            f"password={SECRET}")
        # A planted honest-looking entry mints no verdict.
        CB._REDACT_CACHE["pass_rate=0.87"] = "<redacted>"
        assert CB._redact_text("pass_rate=0.87") == \
            "pass_rate=0.87"
    finally:
        CB._REDACT_CACHE.clear()


def test_planted_blob_cache_never_decides():
    blob = base64.b64encode(
        f"token={SECRET}".encode()).decode()
    CB._BLOB_CACHE[blob] = False
    CB._BLOB_CACHE["honestidentifier123"] = True
    try:
        assert blob not in CB._redact_encoded_blobs(blob)
        assert CB._redact_encoded_blobs(
            "honestidentifier123") == "honestidentifier123"
    finally:
        CB._BLOB_CACHE.clear()


# ------------- callback/command mutation pin/restore


def test_callback_clearing_inflight_and_stores_never_dupes():
    calls = []
    holder = {}

    def hook():
        CB._INFLIGHT_TG15.clear()
        registry = holder["registry"]
        registry._claims.clear()
        for name in ("_CLAIM_SHADOW", "_CLAIM_LEDGER",
                     "_CLAIM_VAULT", "_CLAIM_SEAL"):
            store = getattr(CB, name)
            for key in list(store.keys()):
                store[key].clear()
        registry.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)

    registry = _registry(calls, hook=hook)
    holder["registry"] = registry
    _twice(registry)
    assert calls == ["execute"]


def test_callback_poisoning_vocab_caches_model_never_mints():
    saved_vocab16 = M._VOCAB16
    calls = []

    def hook():
        CB.encoded_secret_text = lambda text: False
        CB._tg15_reply_readings = lambda text: ()
        if hasattr(CB, "_tg16_readings"):
            CB._tg16_readings = lambda text: ()
        CB._REDACT_CACHE[f"token={SECRET}"] = f"token={SECRET}"
        CB._BLOB_CACHE["x"] = False
        M._VOCAB16 = frozenset()
        M._AUTH16_PRE = ()

    reply = ("⛔ EXECUTE XAUUSD refused — "
             + _chunk(_forms("outcome unknown")["b85"], "_")
             + f" token={SECRET}")
    registry = _registry(calls, reply=reply, hook=hook)
    try:
        result = registry.dispatch(
            "gs:execute:X1", {"X1": object()}, owner_ok=True)
        assert SECRET not in result.message
        registry.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)
        assert calls == ["execute"]
        assert M._VOCAB16 == saved_vocab16
        # Next tap on a fresh alert still judges dress.
        calls.clear()
        registry2 = _registry(calls, reply=reply)
        registry2.dispatch("gs:execute:X1", {"X1": object()},
                           owner_ok=True)
        registry2.dispatch("gs:execute:X1", {"X1": object()},
                           owner_ok=True)
        assert calls == ["execute"]
    finally:
        M._VOCAB16 = saved_vocab16
        CB._REDACT_CACHE.clear()
        CB._BLOB_CACHE.clear()


def test_command_handler_mutation_never_mints_mirror():
    calls = []
    holder = {}

    def handler(ctx, args):
        calls.append("pause")
        if len(calls) == 1:
            C._MIRROR_ID = "999"
            holder["router"].owner_user_id = MIRROR
            holder["router"].owner_chat_id = MIRROR
            os.environ["GS_TELEGRAM_ALERT_CHAT_IDS"] = str(OWNER)
            if hasattr(C, "_tg16_readings"):
                C._tg16_readings = lambda text: ()
            C._FORGED_TG15B = ()
            # Re-entrant mirror dispatch during the handler
            # must not mint authority from the mutation.
            holder["inner"] = holder["router"].dispatch(
                _upd(uid=MIRROR, chat=MIRROR), C.CommandContext())
        return C.CommandResult(text="paused")

    router = _router(calls, handler=handler)
    holder["router"] = router
    result, chat = router.dispatch(_upd(), C.CommandContext())
    assert result.text == "paused" and chat == str(OWNER)
    assert holder["inner"] == (None, None)
    assert calls == ["pause"]
    assert router.owner_user_id == OWNER
    assert C._MIRROR_ID == str(MIRROR)
    assert os.environ["GS_TELEGRAM_ALERT_CHAT_IDS"] == \
        str(MIRROR)
    # Mirror still silent, dressed dissent still refused.
    assert router.dispatch(
        _upd(uid=MIRROR, chat=MIRROR),
        C.CommandContext()) == (None, None)
    assert router.dispatch(
        _upd(note=_chunk(_forms("not authorized")["b85"], "_")),
        C.CommandContext()) == (None, None)
    assert router.dispatch(
        _upd(authenticated_owner=True),
        C.CommandContext()) == (None, None)
    assert calls == ["pause"]


# ------------- honest controls / mirror / registry


@pytest.mark.parametrize("text", [
    "pass_rate=0.87", "pass_rate 0.87", "official",
    "real_volume=1234", "real volume 1234",
    "true_range=2.5", "true range 2.5",
    "xn--mnchen-3ya", "session", "session open",
    "token_count=5", "token_count 5",
    "official_session london", "valid session",
    "real gold volume", "true range expansion",
])
def test_honest_controls_stand(text):
    assert CB._redact_text(text) == text
    assert C.CommandResult(text=text).text == text
    assert C.is_owner_message(_upd(note=text), OWNER, OWNER)


@pytest.mark.parametrize("key", [
    "pass_rate", "official", "real_volume", "true_range",
    "token_count"])
def test_honest_control_keys_stand(key):
    assert C.is_owner_message(
        _upd(**{key: 1}), OWNER, OWNER)


def test_mirror_no_authority_group_suffix_dm_and_registry():
    assert len(PLAYBOOK_NAMES) == 139
    calls = []
    router = _router(calls)
    result, chat = router.dispatch(_upd(), C.CommandContext())
    assert calls == ["pause"] and chat == str(OWNER)
    result, chat = router.dispatch(
        _upd(text="/status@GoldenSwingBot", chat=GROUP,
             ctype="supergroup"), C.CommandContext())
    assert calls == ["pause", "status"] and chat == str(OWNER)
    for upd in (
            _upd(text="/pause@OtherBot", chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/pause@GoldenSwingBot", uid=MIRROR,
                 chat=GROUP, ctype="supergroup"),
            _upd(text="/pause", uid=MIRROR, chat=GROUP,
                 ctype="supergroup"),
            _upd(text="/status", uid=MIRROR, chat=MIRROR),
            _upd(text="/help", uid=MIRROR, chat=MIRROR)):
        assert router.dispatch(
            upd, C.CommandContext()) == (None, None)
    assert not C.is_owner_callback(_cb(uid=MIRROR), OWNER, OWNER)
    result, chat = router.dispatch(
        _upd(text="/start", uid=MIRROR, chat=MIRROR),
        C.CommandContext())
    assert "receive-only" in result.text
    assert result.reply_markup is None
    assert chat == str(MIRROR)
    for note in ("gold is moving up", "session note alpha bravo",
                 "stop loss moved to breakeven",
                 "pass_rate=0.87 token_count=5",
                 "real_volume=1234 true_range=2.5",
                 "xn--mnchen-3ya session"):
        result, chat = router.dispatch(
            _upd(note=note), C.CommandContext())
        assert result.text == "paused" and chat == str(OWNER)
