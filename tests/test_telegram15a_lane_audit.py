"""telegram15 slice A: transport/send/mirror routing.

Round15 shapes beside an exact TAKE claim: chunked encoded
(b64/hex/b32/b32hex, separators _ . / : ; |) and separated-
braille dissent, forged-authority twins
(official_/verified_/genuine_/actual_ + connected/healthy/
ok/filled/confirmed/demo) in text and stored fields,
deque/mappingproxy/ChainMap stored dissent, descriptor
second reads, and bare pass./pwd| plus pass_rate=<secret>
secret dress in detail redaction.  Honest pass_rate=0.87 /
pwd_index=3, coherent authority restatements and the mirror
contract (signals/lifecycle only, no buttons) survive.
Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
from collections import ChainMap, deque
from types import MappingProxyType, SimpleNamespace
from typing import ClassVar

from goldenswing.alerts import email as E
from goldenswing.alerts import service as SV
from goldenswing.alerts import telegram as T

MIRROR = "8858363750"
BASE = "✅ TAKE — ob LONG\noutcome=filled\n"
SECRET = "".join(  # noqa: FLY002 -- runtime-assembled
    ("abc", "123", "XYZ", "secret", "value"))
TOKEN = "123456789:" + "".join(  # noqa: FLY002
    ("AAE", "abc", "123", "XYZ", "secret", "value", "more"))
PASSWORD = "".join(  # noqa: FLY002
    ("hunter", "2secret", "value99"))
_SEPS = "_./:;|"
_BRAILLE = {
    c: chr(0x2800 + o) for c, o in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encodings(raw: bytes):
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def _braille(word, sep=""):
    return sep.join(_BRAILLE[c] for c in word)


class _Resp:
    status_code = 200
    headers: ClassVar[dict] = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self, callback=None):
        self.calls = []
        self.callback = callback

    def post(self, url, json=None, data=None, files=None,
             timeout=None):
        self.calls.append(json or data or {})
        if self.callback is not None:
            self.callback()
        return _Resp()


def _sender(session, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", MIRROR)
    return T.TelegramSender(
        bot_token=TOKEN, chat_id="111", session=session,
        sleeper=lambda s: None)


def _chats(session):
    return [str(p.get("chat_id")) for p in session.calls]


# ------------- chunked encoded / separated braille dissent

def test_chunked_encoded_dissent_withholds_mirror():
    leaked = []
    for name, enc in _encodings(
            b"not filled do not mirror").items():
        if not T._mirror_blocked_caption(BASE + enc):
            leaked.append((name, "plain"))
        for sep in _SEPS:
            dressed = _chunk(enc.rstrip("="), sep)
            if not T._mirror_blocked_caption(BASE + dressed):
                leaked.append((name, sep))
    assert leaked == []


def test_separated_braille_dissent_withholds_mirror():
    leaked = []
    for sep in (" ", ".", "_", "/", "|", "-", ":"):
        for word in ("notfilled", "balance", "withdrawn"):
            if not T._mirror_blocked_caption(
                    BASE + _braille(word, sep) + " 5000"):
                leaked.append((word, sep))
    assert leaked == []


def test_honest_chunked_and_braille_still_mirror():
    honest = _chunk(
        base64.b64encode(b"gold long entry").decode()
        .rstrip("="), "_")
    assert not T._mirror_blocked_caption(BASE + honest)
    assert not T._mirror_blocked_caption(
        BASE + _braille("gold", " "))


# ------------- forged-authority twins

_TWIN_DISSENT = [
    "official_filled=false", "verified_filled=false",
    "genuine_filled=false", "actual_filled=false",
    "official_connected=false", "verified_healthy=false",
    "genuine_ok=false", "actual_confirmed=false",
    "official_demo=live", "verified_demo=false",
    "genuine_connected=offline", "actual_healthy=down",
    "official_outcome=rejected", "verified_outcome=rejected",
    "official.filled=false", "official/filled=false",
    "official-filled=false", "official|filled=false",
    "connected=false", "healthy=false", "ok=false",
    "confirmed=false", "demo=live",
]


def test_forged_authority_twins_withhold_mirror():
    leaked = [x for x in _TWIN_DISSENT
              if not T._mirror_blocked_caption(BASE + x)]
    assert leaked == []


def test_honest_authority_twins_still_mirror():
    # merged C stricter: agreeing forged twins are a second voice and
    # withhold the mirror; honest non-authority fields still mirror.
    withheld = [x for x in (
        "official_range=open", "pass_rate=0.87",
        "pwd_index=3")
        if T._mirror_blocked_caption(BASE + x)]
    assert withheld == []
    for x in ("official_filled=true", "verified_connected=true",
              "genuine_demo=true", "actual_ok=true"):
        assert T._mirror_blocked_caption(BASE + x)


def test_stored_twin_and_container_dissent_blocks_alert():
    def blocked(**kw):
        return T._alert_dissent_blocked(
            SimpleNamespace(**kw), BASE)

    assert blocked(official_filled=False)
    assert blocked(verified_connected=False)
    assert blocked(genuine_demo="live")
    assert blocked(actual_ok=False)
    assert blocked(healthy=False)
    assert blocked(confirmed=False)
    assert blocked(note=deque(["not filled"]))
    assert blocked(note=MappingProxyType({"x": "not filled"}))
    assert blocked(note=ChainMap({"x": "not filled"}))
    assert blocked(official_filled=True)  # merged C stricter: forged twin is second voice even agreeing
    assert not blocked(pass_rate=0.87, pwd_index=3)


def test_descriptor_second_read_blocks_alert_and_signal():
    class _Desc:
        def __get__(self, obj, objtype=None):
            return False

    class _Alert:
        official_filled = _Desc()

    assert T._alert_dissent_blocked(_Alert(), BASE)

    class _NoteDesc:
        def __get__(self, obj, objtype=None):
            return "not filled"

    class _Signal:
        note = _NoteDesc()

    assert SV._signal_dissent(_Signal(), None) is not None


# ------------- service signal dissent

def test_service_container_and_twin_dissent_withholds():
    def dissent(**kw):
        return SV._signal_dissent(
            SimpleNamespace(direction=1, index=5, **kw), None)

    assert dissent(note=deque(["not filled"]))
    assert dissent(note=MappingProxyType({"x": "not filled"}))
    assert dissent(note=ChainMap({"x": "not filled"}))
    assert dissent(official_filled=False)
    assert dissent(verified_connected=False)
    assert dissent(genuine_demo="live")
    assert dissent(actual_ok=False)
    assert dissent(healthy=False)
    chunked = _chunk(
        base64.b64encode(b"not filled do not mirror")
        .decode().rstrip("="), "_")
    assert dissent(note=chunked)
    assert dissent(note=_braille("notfilled", " "))
    assert dissent(note="pass_rate=0.87 pwd_index=3") is None
    assert dissent(official_filled=True)  # merged C stricter


# ------------- secret dress in redaction

def test_telegram_redact_pass_pwd_and_chunked_token():
    for dressed in (f"pass. {SECRET}", f"pwd|{SECRET}",
                    f"pass_rate={SECRET}",
                    f"pwd_index={SECRET}"):
        assert SECRET not in T._redact(dressed), dressed
    leaked = []
    for name, enc in _encodings(TOKEN.encode()).items():
        for sep in _SEPS:
            dressed = _chunk(enc.rstrip("="), sep)
            if dressed[:14] in T._redact("err " + dressed,
                                         TOKEN):
                leaked.append((name, sep))
    assert leaked == []
    assert T._redact("pass_rate=0.87 pwd_index=3") == \
        "pass_rate=0.87 pwd_index=3"


def test_contains_secret_b32hex_plain_and_chunked():
    enc = base64.b32hexencode(TOKEN.encode()).decode()
    assert T._contains_secret(enc, TOKEN)
    for sep in _SEPS:
        assert T._contains_secret(
            _chunk(enc.rstrip("="), sep), TOKEN), sep


def test_service_detail_chunked_token_and_honest_vocab():
    leaked = []
    for name, enc in _encodings(TOKEN.encode()).items():
        for sep in _SEPS:
            dressed = _chunk(enc.rstrip("="), sep)
            if dressed[:14] in SV._clean_detail(
                    "err " + dressed):
                leaked.append((name, sep))
    assert leaked == []
    assert SECRET not in SV._clean_detail(f"pwd|{SECRET}")
    assert SECRET not in SV._clean_detail(f"pass. {SECRET}")
    assert SECRET not in SV._clean_detail(
        f"pass_rate={SECRET}")
    detail = SV._clean_detail("pass_rate=0.87 pwd_index=3")
    assert "pass_rate=0.87" in detail
    assert "pwd_index=3" in detail


def test_email_chunked_password_and_detail_dress():
    leaked = []
    for name, enc in _encodings(PASSWORD.encode()).items():
        for sep in _SEPS:
            dressed = _chunk(enc.rstrip("="), sep)
            if dressed in E._redact_password(
                    "err " + dressed, PASSWORD):
                leaked.append((name, sep))
    assert leaked == []
    sender = E.EmailSender(host=None, recipient=None,
                           password=PASSWORD)
    assert SECRET not in sender._detail(f"pwd|{SECRET}")
    assert SECRET not in sender._detail(f"pass. {SECRET}")
    assert SECRET not in sender._detail(f"pass_rate={SECRET}")
    detail = sender._detail("pass_rate=0.87 pwd_index=3")
    assert "pass_rate=0.87" in detail
    assert "pwd_index=3" in detail


# ------------- composed mirror routing

def test_composed_twin_and_chunked_never_mirror(monkeypatch):
    chunked = _chunk(
        base64.b64encode(b"not filled do not mirror")
        .decode().rstrip("="), "_")
    for extra in ("official_filled=false", chunked,
                  _braille("notfilled", " ")):
        session = _Session()
        result = _sender(session, monkeypatch).send_text(
            BASE + extra, mirror=True)
        assert result.delivered is True
        assert _chats(session) == ["111"], extra


def test_composed_honest_mirror_no_buttons(monkeypatch):
    session = _Session()
    markup = {"inline_keyboard": [[
        {"text": "Execute", "callback_data": "gs:execute:X1"}]]}
    result = _sender(session, monkeypatch).send_text(
        BASE + "pass_rate=0.87 pwd_index=3", mirror=True,
        reply_markup=markup)
    assert result.delivered is True
    assert _chats(session) == ["111", MIRROR]
    mirror_leg = session.calls[1]
    assert "reply_markup" not in mirror_leg


def test_callback_reentry_never_mirrors_status(monkeypatch):
    holder = {}

    def callback():
        sender = holder.get("sender")
        if sender is not None:
            holder["nested"] = sender.send_text(
                "⚠️ status balance 5000", mirror=True)

    session = _Session(callback=callback)
    sender = _sender(session, monkeypatch)
    holder["sender"] = sender
    result = sender.send_text(BASE, mirror=True)
    assert result.delivered is True
    assert holder["nested"].delivered is False
    assert _chats(session) == ["111", MIRROR]
    assert all("balance" not in str(p.get("text", ""))
               for p in session.calls)
