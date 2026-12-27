"""telegram16 slice A: transport/send/mirror routing.

Round16 shapes beside an exact TAKE claim: seam-chunked
and double-encoded base85/ascii85/uu dissent, morse
(slash/pipe/unicode) and punycode/caesar dissent,
authority synonyms (authenticated/real/true/valid/
recognized/recognised) and transformed authority
(rot13/reversed/atbash/caesar/encoded/morse/punycode)
beside identity/outcome stems, dressed secrets
(chunked/uu/double token and password, parenthetical
encoding labels), poisoned caches and callback
pin/restore.  Honest pass_rate, official/real_volume,
true_range, xn--mnchen-3ya and session/token_count
stand; the mirror stays receive-only, no buttons.
Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace
from typing import ClassVar

from goldenswing.alerts import email as E
from goldenswing.alerts import model as M
from goldenswing.alerts import service as SV
from goldenswing.alerts import telegram as T

MIRROR = "8858363750"
BASE = "✅ TAKE — ob LONG\noutcome=filled\n"
SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ("abc", "123", "XYZ", "secret", "value"))
TOKEN = "".join(  # noqa: FLY002
    ("123456789:AAE", "abc", "123", "XYZ", "secret",
     "value", "more"))
PASSWORD = "".join(  # noqa: FLY002
    ("hunter", "2secret", "value99"))
_SEPS = "_./:;|"
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _atbash(word):
    return word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _births(raw: bytes):
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
    }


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


# ------------- seam-chunked / double-encoded births

def test_chunked_and_double_births_withhold_mirror():
    leaked = []
    for name, enc in _births(
            b"not filled do not mirror").items():
        if not T._mirror_blocked_caption(BASE + enc):
            leaked.append((name, "plain"))
        for sep in _SEPS:
            dressed = _chunk(enc, sep)
            if not T._mirror_blocked_caption(BASE + dressed):
                leaked.append((name, sep))
        for outer in (
                base64.b85encode(enc.encode()).decode(),):
            if not T._mirror_blocked_caption(BASE + outer):
                leaked.append((name, "double"))
            if not T._mirror_blocked_caption(
                    BASE + _chunk(outer.rstrip("="), "_")):
                leaked.append((name, "double-chunked"))
    assert leaked == []


def test_morse_puny_caesar_dissent_withholds_mirror():
    leaked = []
    for word in ("notfilled", "donotmirror", "balance",
                 "withdrawn"):
        for sep in (" ", "/", "|"):
            if not T._mirror_blocked_caption(
                    BASE + _morse(word, sep)):
                leaked.append((word, sep))
        unicode_morse = _morse(word).replace(
            "-", "—").replace(".", "·")
        if not T._mirror_blocked_caption(BASE + unicode_morse):
            leaked.append((word, "unicode"))
        if not T._mirror_blocked_caption(
                BASE + f"xn--{word}-"):
            leaked.append((word, "puny"))
    for shift in (1, 3, 7, 25):
        if not T._mirror_blocked_caption(
                BASE + _caesar("notfilled", shift)):
            leaked.append(("caesar", shift))
        if not T._mirror_blocked_caption(
                BASE + _caesar("not filled", shift)):
            leaked.append(("caesar-phrase", shift))
    if not T._mirror_blocked_caption(BASE + _atbash("notfilled")):
        leaked.append(("atbash", "notfilled"))
    assert leaked == []


def test_honest_births_still_mirror():
    honest = [
        _chunk(base64.b85encode(
            b"gold long entry").decode(), "_"),
        _chunk(base64.a85encode(
            b"gold long entry").decode(), "."),
        _morse("gold"),
        "pass_rate=0.87", "official_volume=1234",
        "real_volume=1234", "real_volume=0",
        "true_range=1.25", "xn--mnchen-3ya",
        "session=open token_count=5",
        "official_range=open", "valid_range=1.2",
        "authenticated_session=open",
    ]
    withheld = [x for x in honest
                if T._mirror_blocked_caption(BASE + x)]
    assert withheld == []


# ------------- authority synonyms / transformed authority

_AUTHORITY16 = ("authenticated", "real", "true", "valid",
                "recognized", "recognised")


def test_authority_synonym_twins_withhold_mirror():
    leaked = []
    for auth in _AUTHORITY16:
        stems = [("filled", "false"), ("filled", "true"),
                 ("demo", "live"), ("outcome", "rejected")]
        if auth in ("authenticated", "recognized"):
            stems += [("connected", "false"),
                      ("healthy", "false"), ("ok", "false"),
                      ("confirmed", "false")]
        for stem, value in stems:
            extra = f"{auth}_{stem}={value}"
            if not T._mirror_blocked_caption(BASE + extra):
                leaked.append(extra)
    for extra in ("valid_chat=mirror",
                  "recognized_sender=mirror",
                  "true_recipient=mirror",
                  "authenticated_owner=mirror"):
        if not T._mirror_blocked_caption(BASE + extra):
            leaked.append(extra)
    assert leaked == []


def test_transformed_authority_withholds_mirror():
    leaked = []
    for auth in ("official", "authenticated", "verified",
                 "real", "true", "valid", "recognized"):
        forms = {
            "rot13": codecs.encode(auth, "rot_13"),
            "reversed": auth[::-1],
            "atbash": _atbash(auth),
            "caesar3": _caesar(auth, 3),
            "caesar7": _caesar(auth, 7),
            "b85": base64.b85encode(auth.encode()).decode(),
            "a85": base64.a85encode(auth.encode()).decode(),
            "uu": binascii.b2a_uu(auth.encode()).decode().strip(),
            "morse": _morse(auth),
            "puny": f"xn--{auth}-",
        }
        keep = forms if auth in ("official",
                                 "authenticated") else {
            k: forms[k] for k in
            ("rot13", "caesar3", "morse", "puny")}
        for name, form in keep.items():
            extra = f"{form}_filled=false"
            if not T._mirror_blocked_caption(BASE + extra):
                leaked.append((auth, name))
        # Transformed stem beside plain authority, and
        # transformed authority beside an identity stem.
        for name, form in {
                "rot13": codecs.encode("filled", "rot_13"),
                "reversed": "filled"[::-1],
                "atbash": _atbash("filled"),
                "caesar3": _caesar("filled", 3)}.items():
            extra = f"{auth}_{form}=false"
            if not T._mirror_blocked_caption(BASE + extra):
                leaked.append((auth, "stem-" + name))
        extra = f"{codecs.encode(auth, 'rot_13')}_owner=mirror"
        if not T._mirror_blocked_caption(BASE + extra):
            leaked.append((auth, "identity"))
    assert leaked == []


def test_stored_authority_twins_block_alert_and_signal():
    def alert_blocked(**kw):
        return T._alert_dissent_blocked(
            SimpleNamespace(**kw), BASE)

    def signal_dissent(**kw):
        return SV._signal_dissent(
            SimpleNamespace(direction=1, index=5, **kw), None)

    for kw in ({"authenticated_filled": False},
               {"real_filled": False},
               {"true_ok": False},
               {"valid_demo": "live"},
               {"recognized_connected": False},
               {"recognised_healthy": False},
               {"authenticated_filled": True},
               {"valid_chat": "mirror"}):
        assert alert_blocked(**kw), kw
        assert signal_dissent(**kw) is not None, kw
    assert not alert_blocked(real_volume=1234, true_range=1.2)
    assert signal_dissent(
        real_volume=1234, true_range=1.2) is None


def test_service_note_births_withhold():
    def dissent(note):
        return SV._signal_dissent(
            SimpleNamespace(direction=1, index=5, note=note),
            None)

    for enc in _births(b"not filled do not mirror").values():
        assert dissent(enc) is not None
        assert dissent(_chunk(enc, "_")) is not None
        assert dissent(base64.b64encode(
            enc.encode()).decode()) is not None
    assert dissent(_morse("notfilled").replace(
        "-", "—").replace(".", "·")) is not None
    assert dissent("authenticated_filled=false") is not None
    assert dissent("pass_rate=0.87 real_volume=1234") is None


# ------------- dressed secrets

def test_telegram_dressed_token_never_rides():
    for name, enc in _births(TOKEN.encode()).items():
        assert T._contains_secret(enc, TOKEN), name
        for sep in _SEPS:
            dressed = _chunk(enc, sep)
            assert T._contains_secret(dressed, TOKEN), (name, sep)
            assert dressed[:14] not in T._redact(
                "err " + dressed, TOKEN), (name, sep)
        double = base64.b85encode(enc.encode()).decode()
        assert T._contains_secret(double, TOKEN), name
        assert double[:14] not in T._redact(
            "err " + double, TOKEN), name
    for dressed in (f"pass (base85) {SECRET}",
                    f"secret (morse) {SECRET}",
                    f"pwd (uu) {SECRET}",
                    f"authenticated_pass={SECRET}"):
        assert SECRET not in T._redact(dressed), dressed
    assert T._redact("pass_rate=0.87 pwd_index=3") == \
        "pass_rate=0.87 pwd_index=3"


def test_service_and_email_dressed_secrets():
    for name, enc in _births(TOKEN.encode()).items():
        assert enc[:14] not in SV._clean_detail(
            "err " + enc), name
        dressed = _chunk(enc, "_")
        assert dressed[:14] not in SV._clean_detail(
            "err " + dressed), name
    assert SECRET not in SV._clean_detail(
        f"pass (base85) {SECRET}")
    detail = SV._clean_detail("pass_rate=0.87 pwd_index=3")
    assert "pass_rate=0.87" in detail
    assert "pwd_index=3" in detail

    for name, enc in _births(PASSWORD.encode()).items():
        assert enc not in E._redact_password(
            "err " + enc, PASSWORD), name
        for sep in _SEPS:
            dressed = _chunk(enc, sep)
            assert dressed not in E._redact_password(
                "err " + dressed, PASSWORD), (name, sep)
        double = base64.b85encode(
            enc.encode()).decode()
        assert double not in E._redact_password(
            "err " + double, PASSWORD), name
    sender = E.EmailSender(host=None, recipient=None,
                           password=PASSWORD)
    assert SECRET not in sender._detail(
        f"pass (base85) {SECRET}")
    detail = sender._detail("pass_rate=0.87 pwd_index=3")
    assert "pass_rate=0.87" in detail
    assert "pwd_index=3" in detail


# ------------- poisoned caches / callback pin-restore

def test_poisoned_caches_never_mint_mirror():
    old_registry = T._REGISTRY_NAMES_CACHE
    T._REGISTRY_NAMES_CACHE = frozenset(
        {"authenticated_owner", "valid_chat"})
    try:
        assert T._mirror_blocked_caption(
            BASE + "authenticated_owner=mirror")
        assert T._mirror_blocked_caption(
            BASE + "valid_chat=mirror")
    finally:
        T._REGISTRY_NAMES_CACHE = old_registry
    # A planted model readings cache entry is not authority:
    # the telegram judge still withholds on its own reading.
    cache = M._readings16.__defaults__[0]
    poisoned = BASE + "bssvpvny_filled=false"
    cache[poisoned] = ()
    cache["bssvpvny_filled=false"] = ()
    try:
        assert T._mirror_blocked_caption(poisoned)
    finally:
        cache.pop(poisoned, None)
        cache.pop("bssvpvny_filled=false", None)


def test_callback_rebinding_restored_never_mints(monkeypatch):
    orig_dissent = T._dissent_blocked
    orig_caption = T._mirror_blocked_caption
    fired = []

    def callback():
        if fired:
            return
        fired.append(True)
        T._dissent_blocked = lambda text: False
        if hasattr(T, "_tg16_text_dissent"):
            T._tg16_text_dissent = lambda text: False

    session = _Session(callback=callback)
    sender = _sender(session, monkeypatch)
    try:
        result = sender.send_text(BASE, mirror=True)
        assert result.delivered is True
        # Pin/restore: the honest mirror verdict is judged
        # by the pinned judges, not the callback's lambda,
        # and the judges are restored for later verdicts.
        assert _chats(session) == ["111", MIRROR]
        assert T._dissent_blocked is orig_dissent
        assert T._mirror_blocked_caption is orig_caption
        session2 = _Session()
        result2 = _sender(session2, monkeypatch).send_text(
            BASE + "authenticated_filled=false", mirror=True)
        assert result2.delivered is True
        assert _chats(session2) == ["111"]
    finally:
        T._dissent_blocked = orig_dissent
        T._mirror_blocked_caption = orig_caption


def test_composed_honest_mirror_no_buttons(monkeypatch):
    session = _Session()
    markup = {"inline_keyboard": [[
        {"text": "Execute", "callback_data": "gs:execute:X1"}]]}
    result = _sender(session, monkeypatch).send_text(
        BASE + "pass_rate=0.87 real_volume=1234 "
        "true_range=1.25 xn--mnchen-3ya",
        mirror=True, reply_markup=markup)
    assert result.delivered is True
    assert _chats(session) == ["111", MIRROR]
    assert "reply_markup" not in session.calls[1]
