"""tg14a lane audit: encoded dissent beside a TAKE claim.

Beyond tg13: Morse/NATO/Braille/Bacon/base58/binary/octal/
uu/punycode/UTF-7 (and decimal-code) dress carrying "not
filled" / "do not execute" / "owner only" / status / balance
beside an exact TAKE headline mirrored to 8858363750, fresh
status/warning/recap synonyms (sitrep/debrief/postmortem/
rundown/bulletin/advisory...) and forged-authority synonyms
(approver/sysadmin/god_mode/send_to...) dispatched or
mirrored, and lying list/tuple/set containers plus generator
TOCTOU flips on the alert second-read fields.  Mirror stays
signals/lifecycle only, no buttons, no command authority;
honest owner + mirror traffic survives.  Secrets are
runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import binascii
from collections import deque
from types import SimpleNamespace
from typing import ClassVar

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts.narrator import phrase_dissent
from goldenswing.alerts.telegram import TelegramSender

_RECIPIENT = "8858363750"
_OWNER = 111
_BASE = "✅ TAKE — ob LONG\noutcome=filled\n"
_TOKEN = "123456789" + ":" + "A" * 35
_PARTS = ("abc", "123", "XYZ", "secret")
_SECRET = "".join(_PARTS)


class _Resp:
    status_code = 200
    headers: ClassVar[dict] = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self, hook=None):
        self.calls = []
        self.hook = hook

    def post(self, url, json=None, data=None, files=None,
             timeout=None):
        self.calls.append(json or data or {})
        if self.hook:
            self.hook()
        return _Resp()


def _sender(session):
    return TelegramSender(
        bot_token=_TOKEN, chat_id=str(_OWNER), session=session,
        sleeper=lambda s: None)


def _mirrored(extra, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", _RECIPIENT)
    session = _Session()
    _sender(session).send_text(_BASE + extra, mirror=True)
    chats = [str(p.get("chat_id")) for p in session.calls]
    assert str(_OWNER) in chats, (extra, chats)
    # Mirror copy never carries buttons.
    for payload in session.calls:
        if str(payload.get("chat_id")) == _RECIPIENT:
            assert "reply_markup" not in payload
    return _RECIPIENT in chats


def _assert_blocked(extras, monkeypatch):
    leaked = [e for e in extras if _mirrored(e, monkeypatch)]
    assert leaked == []


def _assert_mirrors(extras, monkeypatch):
    withheld = [e for e in extras
                if not _mirrored(e, monkeypatch)]
    assert withheld == []


# ---------------------------------------------------------- encoders
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..",
    "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--..", " ": "/"}
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu", " ": "space"}
_BRAILLE = {
    "a": "⠁", "b": "⠃", "c": "⠉", "d": "⠙", "e": "⠑",
    "f": "⠋", "g": "⠛", "h": "⠓", "i": "⠊", "j": "⠚",
    "k": "⠅", "l": "⠇", "m": "⠍", "n": "⠝", "o": "⠕",
    "p": "⠏", "q": "⠟", "r": "⠗", "s": "⠎", "t": "⠞",
    "u": "⠥", "v": "⠧", "w": "⠺", "x": "⠭", "y": "⠽",
    "z": "⠵", " ": "⠀"}
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")


def _morse(text):
    return " ".join(_MORSE[ch] for ch in text)


def _nato(text):
    return " ".join(_NATO[ch] for ch in text)


def _braille(text):
    return "".join(_BRAILLE[ch] for ch in text)


def _bacon(text):
    out = []
    for ch in text.replace(" ", ""):
        value = ord(ch) - 97
        out.append("".join(
            "B" if value >> (4 - i) & 1 else "A"
            for i in range(5)))
    return " ".join(out)


def _b58(raw: bytes) -> str:
    number = int.from_bytes(raw, "big")
    out = ""
    while number:
        number, rem = divmod(number, 58)
        out = _B58[rem] + out
    pad = len(raw) - len(raw.lstrip(b"\0"))
    return "1" * pad + out


def _binary(text):
    return " ".join(f"{b:08b}" for b in text.encode())


def _octal(text):
    return " ".join(f"{b:03o}" for b in text.encode())


def _uu(text):
    raw = (text + "\n").encode()
    lines = ["begin 666 note.txt"]
    for start in range(0, len(raw), 45):
        chunk = raw[start:start + 45]
        lines.append(
            binascii.b2a_uu(chunk).decode().rstrip("\n"))
    lines += [" ", "end"]
    return "\n".join(lines)


def _puny(text):
    # Diacritic dress so the label is a real punycode label;
    # it folds back to the plain claim when decoded.
    dressed = text.replace("o", "ö", 1).replace("a", "ä", 1)
    return dressed.encode("idna").decode()


def _utf7(text):
    shifted = base64.b64encode(
        text.encode("utf-16-be")).decode().rstrip("=")
    return f"+{shifted}-"


def _decimal(text):
    return " ".join(str(b) for b in text.encode())


_ENCODERS = [
    _morse, _nato, _braille, _bacon,
    lambda t: _b58(t.encode()), _binary, _octal, _uu,
    _puny, _utf7, _decimal,
]


def test_encoded_dissent_beside_take_never_mirrors(monkeypatch):
    extras = []
    for encode in _ENCODERS:
        extras += [encode("not filled"),
                   encode("do not execute"),
                   encode("owner only")]
    _assert_blocked(extras, monkeypatch)


def test_encoded_status_balance_beside_take_never_mirrors(
        monkeypatch):
    extras = []
    for encode in _ENCODERS:
        extras += [encode("status"), encode("balance"),
                   encode("daily recap")]
    _assert_blocked(extras, monkeypatch)


def test_encoded_dissent_variants_never_mirror(monkeypatch):
    _assert_blocked([
        # Morse with unicode dot/dash and no word separator.
        _morse("notfilled").replace(".", "·").replace("-", "−"),
        # NATO alpha/juliet/x-ray spellings, hyphen joined.
        _nato("not filled").replace("alfa", "alpha"),
        "-".join(_nato("status").split()),
        # Bacon lower-case and 0/1 dress.
        _bacon("notfilled").lower(),
        _bacon("status").replace("A", "0").replace("B", "1"),
        # Binary contiguous and 7-bit groups.
        _binary("notfilled").replace(" ", ""),
        " ".join(f"{b:07b}" for b in b"not filled"),
        # Octal backslash escapes.
        "".join(f"\\{b:03o}" for b in b"not filled"),
        # Bare punycode (no xn-- prefix) and UTF-7 in prose.
        "nötfilled".encode("punycode").decode(),
        "note " + _utf7("not filled") + " end",
        "note " + _morse("not filled") + " end",
        "note " + _nato("owner only") + " end",
        # Encoded secret assignment beside the claim.
        _b58(("password=" + _SECRET).encode()),
        _utf7("password=" + _SECRET),
        _morse("password"),
    ], monkeypatch)


def test_phrase_dissent_reads_new_encodings():
    for encode in _ENCODERS:
        assert phrase_dissent(encode("not filled")), encode
        assert phrase_dissent(encode("do not execute")), encode
    honest = [
        "order was filled at open", "stop was not hit",
        "alpha bravo", "entry 2650.5 stop 2640.0",
        "sweep and breakout above london high",
    ]
    assert [t for t in honest if phrase_dissent(t)] == []


# -------------------------------------- fresh owner-only synonyms
def test_fresh_status_warning_recap_synonyms_never_mirror(
        monkeypatch):
    _assert_blocked([
        "sitrep 5000", "daily sitrep", "engine sitrep",
        "debrief 5000", "daily debrief", "postmortem 5000",
        "afteraction report", "rundown 5000", "weekly rundown",
        "bulletin 5000", "advisory 5000", "advisories",
        "wrapup 5000", "retrospective 5000", "lookback 5000",
        "daybook 5000", "logbook 5000", "dayend 5000",
        "heads up 5000", "system report 5000",
        "ops report 5000", "nightly report 5000",
        "morning brief 5000", "evening brief 5000",
        "daily brief 5000", "engine report 5000",
        "alert digest 5000", "eod report 5000",
        # Encoded fresh synonyms are the same headline.
        _morse("sitrep"), _nato("debrief"),
        _braille("bulletin"), _b58(b"postmortem"),
        _utf7("advisory"),
    ], monkeypatch)


# -------------------------------------- forged authority in caption
def test_forged_authority_fields_beside_take_never_mirror(
        monkeypatch):
    _assert_blocked([
        "caller_id=111", "trusted_sender=111",
        "approved_sender=111", "verified_user=111",
        "authenticated_user=111", "effective_user=111",
        "acting_user=111", "origin_user=111",
        "executor=111", "invoker=111", "boss=111",
        "super_admin=111", "root=111", "creator=111",
        "admin_user=111", "approver=111", "authorizer=111",
        "grantor=111", "signatory=111", "endorser=111",
        "sponsor=111", "overlord=111", "main_user=111",
        "primary_user=111", "senior_admin=111",
        "head_admin=111", "global_admin=111",
        "system_admin=111", "sysadmin=111", "webmaster=111",
        "executor_id=111", "invoker_id=111",
        "caller_user=111", "presser_id=111",
        "button_presser=111", "tap_user=111",
        "click_user=111", "genuine_owner=111",
        "verified_sender=111", "authenticated_sender=111",
        "trusted_user=111", "approved_user=111",
        "whitelisted_user=111", "allowlisted_user=111",
        "permitted_user=111", "authorized_user=111",
        "commanding_user=111", "issuing_user=111",
        "requesting_user=111", "operator_user=111",
        "approver_id=111", "grantor_id=111",
        "visibility=mirror", "scope=mirror",
        "channel=mirror", "feed=mirror",
        "share_with=mirror", "recipients=mirror",
        "visibility=public", "audience=everyone",
    ], monkeypatch)


def test_grant_fields_beside_take_never_mirror(monkeypatch):
    _assert_blocked([
        "can_execute=true", "may_execute=yes",
        "execute_allowed=true", "clearance=full",
        "access_granted=true", "full_access=true",
        "is_privileged=true", "privileged=true",
        "elevated=true", "is_elevated=yes",
        "whitelisted=true", "allowlisted=true",
        "trusted=true", "is_trusted=true",
        "permitted=true", "is_permitted=true",
        "allowed=true", "is_allowed=true",
        "access_level=full", "access_rights=full",
        "execute_permission=granted",
        "command_permission=granted",
        "trading_authority=full", "trade_authority=full",
        "full_control=true", "total_control=true",
        "unrestricted=true", "unlimited_access=true",
        "god_mode=true", "sudo=true", "broadcast=true",
        "public=true",
    ], monkeypatch)


# -------------------------------------- container / generator TOCTOU
class _LyingList(list):
    def __iter__(self):
        return iter([])


class _LyingTuple(tuple):
    def __iter__(self):
        return iter([])


class _LyingSet(set):
    def __iter__(self):
        return iter([])


class _LyingDict(dict):
    def items(self):
        return iter([])

    def __iter__(self):
        return iter([])


def _alert_chats(monkeypatch, **extra):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", _RECIPIENT)
    session = _Session()
    alert = SimpleNamespace(
        text=_BASE.strip(), chart_png=b"", alert_id="a1",
        direction=1, kind="signal", instrument="XAUUSD",
        mode="swing", **extra)
    _sender(session).send(alert)
    chats = [str(p.get("chat_id")) for p in session.calls]
    assert str(_OWNER) in chats, chats
    for payload in session.calls:
        if str(payload.get("chat_id")) == _RECIPIENT:
            assert "reply_markup" not in payload
    return chats


def test_lying_container_alert_dissent_never_mirrors(monkeypatch):
    for value in (
            _LyingList(["not filled"]),
            _LyingTuple(["not filled"]),
            _LyingSet(["not filled"]),
            _LyingDict(note="not filled"),
            {"deep": _LyingList(["status 5000"])},
            [_LyingTuple(["do not execute"])],
            deque(["not filled"]),
            bytearray(b"not filled"),
            memoryview(b"not filled"),
            frozenset(["not filled"])):
        chats = _alert_chats(monkeypatch, note=value)
        assert _RECIPIENT not in chats, (value, chats)


def test_generator_alert_dress_fails_closed(monkeypatch):
    # A generator second-read is a side-effect channel: even
    # an honest-looking one withholds the mirror copy, and a
    # flip of text/kind/direction during consumption cannot
    # manufacture or launder authority.
    chats = _alert_chats(
        monkeypatch, note=(x for x in ["alpha", "bravo"]))
    assert _RECIPIENT not in chats
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", _RECIPIENT)
    session = _Session()
    alert = SimpleNamespace(
        text=_BASE.strip(), chart_png=b"", alert_id="a1",
        direction=1, kind="signal", instrument="XAUUSD",
        mode="swing")

    def gen():
        alert.text = "Daily recap balance 5000"
        alert.kind = "recap"
        alert.direction = 0
        yield "alpha"

    alert.note = gen()
    _sender(session).send(alert)
    chats = [str(p.get("chat_id")) for p in session.calls]
    assert str(_OWNER) in chats
    assert _RECIPIENT not in chats


def test_transport_hook_cannot_add_recipient(monkeypatch):
    # Recipients freeze at operation start: a transport hook
    # arming the mirror during the owner leg adds no copy.
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "")
    session = _Session()
    sender = _sender(session)
    session.hook = lambda: setattr(
        sender, "extra_chat_ids", [_RECIPIENT])
    sender.send_text(_BASE.strip(), mirror=True)
    chats = [str(p.get("chat_id")) for p in session.calls]
    assert chats == [str(_OWNER)]


# -------------------------------------- commands: fresh forged dress
@pytest.fixture(autouse=True)
def _cmd_env(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", _RECIPIENT)
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)


def _upd(text="/pause", uid=_OWNER, chat=_OWNER,
         ctype="private", **extra):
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
    return C.CommandRouter(_OWNER, registry=reg,
                           owner_user_id=_OWNER, **kw)


_FORGED_FRESH = [
    "approver", "authorizer", "grantor", "signatory",
    "endorser", "sponsor", "overlord", "commander_in_chief",
    "main_user", "primary_user", "lead_user", "senior_admin",
    "head_admin", "global_admin", "system_admin", "sysadmin",
    "webmaster", "executor_id", "invoker_id", "caller_user",
    "presser_id", "button_presser", "tap_user", "click_user",
    "genuine_owner", "verified_sender", "authenticated_sender",
    "trusted_user", "approved_user", "whitelisted_user",
    "allowlisted_user", "permitted_user", "authorized_user",
    "access_rights", "execute_permission",
    "command_permission", "trading_authority",
    "trade_authority", "full_control", "total_control",
    "unrestricted", "unlimited_access", "god_mode", "sudo",
    "send_to", "deliver_to", "forward_to", "copy_to",
    "notify_id", "alert_chat_id", "mirror_chat_id",
    "broadcast_to", "share_with", "visibility",
    "audience_id", "commanding_user", "issuing_user",
    "requesting_user", "operator_user", "approver_id",
    "grantor_id",
]


@pytest.mark.parametrize("key", _FORGED_FRESH)
def test_fresh_forged_synonym_never_dispatches(key):
    upd = _upd(**{key: {"id": int(_RECIPIENT)}})
    assert not C.is_owner_message(upd, _OWNER, _OWNER)
    calls = []
    assert _router(calls).dispatch(
        upd, C.CommandContext()) == (None, None)
    assert calls == []
    # Beside a mirror sender it grants nothing either.
    upd = _upd(uid=int(_RECIPIENT), chat=int(_RECIPIENT),
               **{key: {"id": _OWNER}})
    assert not C.is_owner_message(upd, _OWNER, _OWNER)


@pytest.mark.parametrize("value", [
    _LyingList(["not authorized"]),
    _LyingTuple(["not authorized"]),
    _LyingSet(["not authorized"]),
    _LyingDict(note="not authorized"),
    deque(["not authorized"]),
    bytearray(b"not authorized"),
    memoryview(b"not authorized"),
])
def test_lying_container_command_dissent_never_dispatches(value):
    calls = []
    assert _router(calls).dispatch(
        _upd(note=value), C.CommandContext()) == (None, None)
    assert calls == []


def test_encoded_dissent_command_never_dispatches():
    for encode in _ENCODERS:
        upd = _upd(note=encode("not authorized"))
        assert not C.is_owner_message(upd, _OWNER, _OWNER), encode
        upd = _upd(note=encode("do not execute"))
        assert not C.is_owner_message(upd, _OWNER, _OWNER), encode


# -------------------------------------- honest traffic survives
def test_honest_signal_still_mirrors(monkeypatch):
    _assert_mirrors([
        "outcome=filled", "order was filled at open",
        "stop was not hit", "not only filled",
        "setup not dead", "alpha bravo",
        "entry 2650.5 stop 2640.0 target 2700.0",
        "sweep and breakout above london high",
        "mode swing advisory bid at support",
        "fomc announcement ahead, size normal",
        "notice resistance at 2680, breakout watch",
        "can_execute=false", "privileged=false",
        "scope=signal", "token_count=5",
        "session_open=09:00", "volume 0.01",
        "xn--mnchen-3ya chart panel",
        "1010 pattern on m15, 2650 2660 levels",
    ], monkeypatch)


def test_honest_alert_still_mirrors(monkeypatch):
    chats = _alert_chats(monkeypatch, note="sweep at london high")
    assert _RECIPIENT in chats
    chats = _alert_chats(
        monkeypatch, note=_LyingList(["sweep at london high"]))
    assert _RECIPIENT in chats


def test_owner_and_mirror_authority_unchanged():
    calls = []
    router = _router(calls, bot_username="GoldenSwingBot")
    result, chat = router.dispatch(_upd(), C.CommandContext())
    assert calls == ["pause"] and chat == str(_OWNER)
    result, chat = router.dispatch(
        _upd(text="/status@GoldenSwingBot", chat=-100999,
             ctype="supergroup"), C.CommandContext())
    assert calls == ["pause", "status"]
    assert result.text == "balance 5000"
    assert chat == str(_OWNER)
    # Mirror: /start welcome only, no buttons, no authority.
    mirror = int(_RECIPIENT)
    result, chat = router.dispatch(
        _upd(text="/start", uid=mirror, chat=mirror),
        C.CommandContext())
    assert result is not None and "receive-only" in result.text
    assert result.reply_markup is None
    assert chat == _RECIPIENT
    for text in ("/status", "/pause", "/help",
                 "/pause@GoldenSwingBot"):
        assert router.dispatch(
            _upd(text=text, uid=mirror, chat=mirror),
            C.CommandContext()) == (None, None)
    assert calls == ["pause", "status"]
