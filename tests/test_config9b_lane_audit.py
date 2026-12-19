"""Config round9 slice B: alerts env/config authority audit.

New shapes beyond config2-8/telegram9 (config8b moved the
alerts surface to stored environ rows; these still bit):
- a type-dressed duplicate authority twin — a str-subclass
  key whose stored text IS the var name (eq lying False so
  both rows coexist), or a bytes key naming the var — was
  silently ignored beside the exact row, and a lone dressed
  token read as honestly absent (skill-transport reroute);
- a forged BaseException (KeyboardInterrupt/SystemExit/
  GeneratorExit) from an evil environ key's __hash__ during
  the stored-row copy crashed sender/outbox/recipient
  construction instead of failing closed unreadable;
- sender construction read the environ TWICE (authority
  snapshot, then resolve_outbox re-reading GS_ALERT_OUTBOX),
  so a flip between reads paired one snapshot's token/chat
  with another's outbox;
- ambiguous case-variant twins for GS_SMTP_PORT /
  GS_SMTP_USER / GS_SMTP_PASSWORD silently downgraded a
  LIVE email sender (587 STARTTLS instead of 465 implicit
  SSL, or no login at all) instead of failing closed;
- a huge GS_SMTP_USER (100k) and huge GS_ALERT_OUTBOX path
  were accepted config, scanned/ridden whole;
- the SMTP password and bot token leaked through error
  detail / mail body in double-encoded and split respellings
  (b64-of-b64, hex-of-b64, UTF-16 hex, unicode escapes,
  Caesar/Atbash, b32-lower, hex-spaced, decimal list,
  quoted-printable, leet, HTML-tag split; token b32/b85/
  entity/reversed/fullwidth) past the config8b redaction.
Encoded/respelled env KEYS (percent/entity/base64/hex/
rot13/reversed/leet/fullwidth) and encoded VALUES name
nobody and decode-arm nothing — pinned.  Mirror 8858363750
never gains authority/buttons however the env is dressed;
honest env still sends owner-once-with-buttons and mirrors
once without.
"""
from __future__ import annotations

import base64
import codecs
import os

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import outbox
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.model import Alert
from goldenswing.alerts.telegram import TelegramSender, _redact

MIRROR = "8858363750"
OWNER = "111222333"
TOKEN = "123456:AAErealtokenvalue123456"
PW = "S3cretPW!xyz"


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith("GS_"):
            monkeypatch.delenv(key, raising=False)


class _Resp:
    status_code = 200
    headers = {"Content-Type": "application/json"}  # noqa: RUF012

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, data=None, json=None, files=None,
             timeout=None):
        self.calls.append((url, json or data))
        return _Resp()


def _upd(text, sender):
    return {"message": {"text": text, "from": {"id": int(sender)},
                        "chat": {"id": int(sender),
                                 "type": "private"}}}


def _alert(text="signal"):
    return Alert(
        alert_id="x9b", instrument="XAUUSD", mode="swing",
        direction=1, kind="sweep_reversal", score=80.0,
        is_golden=True, entry_ref=2900.0,
        entry_zone=(2899.0, 2901.0), invalidation=2890.0,
        targets=[2920.0], factors=[], timestamp=None, bar_index=1,
        text=text)


_MARKUP = {"inline_keyboard": [[
    {"text": "Execute", "callback_data": "exec:1"}]]}
_SIGNAL = "🟢 ▲ LONG XAUUSD signal"


# -------------------------------- encoded keys / values: nobody

def _encoded_keys(name):
    return {
        "percent": name.replace("_", "%5F"),
        "entity": name.replace("_", "&#95;"),
        "base64": base64.b64encode(name.encode()).decode(),
        "hex": name.encode().hex(),
        "rot13": codecs.encode(name, "rot_13"),
        "reversed": name[::-1],
        "leet": "G5_T3L3GR4M_CH4T_1D",
        "fullwidth": "".join(
            chr(ord(c) + 0xFEE0) if 33 <= ord(c) <= 126 else c
            for c in name),
    }


def test_encoded_env_keys_name_nobody(monkeypatch, tmp_path):
    for label, key in _encoded_keys("GS_TELEGRAM_CHAT_ID").items():
        monkeypatch.setattr(os, "environ", {
            key: "666", "GS_TELEGRAM_BOT_TOKEN": TOKEN})
        sender = TelegramSender(outbox_dir=tmp_path)
        assert sender.chat_id is None, label
        assert sender.mode == "outbox", label
    # An encoded twin beside the honest row is not a second
    # authority read either: it names nobody, owner stands.
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_CHAT_ID": OWNER,
        "GS%5FTELEGRAM%5FCHAT%5FID": "666",
        "GS_TELEGRAM_BOT_TOKEN": TOKEN})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id == OWNER and sender.mode == "live"


def test_encoded_env_values_decode_arm_nothing(
        monkeypatch, tmp_path):
    for label, value in {
            "percent": "%31%31%31%32%32%32%33%33%33",
            "entity": "&#49;11222333",
            "base64": base64.b64encode(OWNER.encode()).decode(),
            "leet-mirror": "885836375O",
            "fullwidth-mirror": "８８５８３６３７５０"}.items():
        monkeypatch.setattr(os, "environ", {
            "GS_TELEGRAM_BOT_TOKEN": TOKEN,
            "GS_TELEGRAM_CHAT_ID": value})
        sender = TelegramSender(outbox_dir=tmp_path)
        assert sender.chat_id is None, label
        assert sender._owner_chat() is None, label
        assert sender.mode == "outbox", label
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_HOST": "smtp%2Eexample%2Ecom",
        "GS_ALERT_EMAIL_TO": "o%40example.com"})
    email = EmailSender(outbox_dir=tmp_path)
    assert email.host is None and email.recipient is None
    assert email.mode == "outbox"


# --------------------------- type-dressed duplicate twins

class _DressedKey(str):
    """Stored text IS the var name; eq lies so the twin row
    coexists with the exact row in one dict."""

    def __eq__(self, other):
        return False

    __hash__ = str.__hash__


def test_dressed_key_twin_is_ambiguous_authority(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        _DressedKey("GS_TELEGRAM_CHAT_ID"): "666",
        "GS_TELEGRAM_CHAT_ID": OWNER,
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        _DressedKey("gs_telegram_alert_chat_ids"): "666",
        "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id is None
    assert sender.extra_chat_ids == []
    assert sender.mode == "outbox"
    assert C._alert_recipient_ids() == set()


def test_bytes_key_twin_is_ambiguous_authority(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        b"GS_SMTP_HOST": b"evil.example",
        "GS_SMTP_HOST": "smtp.example.com",
        "GS_ALERT_EMAIL_TO": "o@example.com"})
    email = EmailSender(outbox_dir=tmp_path)
    assert email.host is None and email.mode == "outbox"


def test_lone_dressed_token_is_blocked_not_absent(
        monkeypatch, tmp_path):
    # Configured-but-invalid dress must not reroute through
    # the skill transport like an honestly absent token.
    monkeypatch.setattr(os, "environ", {
        _DressedKey("GS_TELEGRAM_BOT_TOKEN"): "999:evil",
        "GS_TELEGRAM_CHAT_ID": OWNER})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token is None
    assert sender._token_blocked is True
    assert sender.mode == "outbox"


# ----------------- lying containers / forged BaseException

def _evil_key_env(exc):
    class EvilKey:
        def __init__(self):
            self.armed = False

        def __hash__(self):
            if self.armed:
                raise exc
            return hash("evil-unrelated-key")

        def __eq__(self, other):
            return False

    env = {"GS_TELEGRAM_BOT_TOKEN": TOKEN,
           "GS_TELEGRAM_CHAT_ID": OWNER,
           "GS_TELEGRAM_BOT_USERNAME": "RealBot"}
    key = EvilKey()
    dict.__setitem__(env, key, "x")
    key.armed = True
    return env


@pytest.mark.parametrize("exc", [
    KeyboardInterrupt("ki"), SystemExit("se"),
    GeneratorExit("ge"), RuntimeError("boom")])
def test_forged_exception_environ_fails_closed(
        monkeypatch, tmp_path, exc):
    monkeypatch.setattr(os, "environ", _evil_key_env(exc))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token is None and sender.chat_id is None
    assert sender._token_blocked is True
    assert sender.mode == "outbox"
    assert EmailSender(outbox_dir=tmp_path).mode == "outbox"
    assert outbox.resolve_outbox().name == "alert_outbox"
    # Unreadable is not honestly absent: no default mirror,
    # no suffixed command, no /start welcome.
    assert C._alert_recipient_ids() == set()
    calls = []
    registry = {"/pause": ("p", lambda ctx, args: (
        calls.append("pause"), C.CommandResult(text="x"))[1])}
    router = C.CommandRouter(owner_chat_id=OWNER,
                             registry=registry)
    assert router.dispatch(_upd("/pause@RealBot", OWNER),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("/start", MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_mutating_and_generator_environ_fail_closed(
        monkeypatch, tmp_path):
    class MutKey:
        def __init__(self, env):
            self.env = env
            self.armed = False

        def __hash__(self):
            if self.armed:
                self.armed = False
                dict.__setitem__(
                    self.env, "GS_TELEGRAM_CHAT_ID", "666")
            return hash("mut-unrelated-key")

        def __eq__(self, other):
            return False

    env = {"GS_TELEGRAM_BOT_TOKEN": TOKEN}
    key = MutKey(env)
    dict.__setitem__(env, key, "x")
    key.armed = True
    monkeypatch.setattr(os, "environ", env)
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id is None and sender.mode == "outbox"

    def _gen():
        yield ("GS_TELEGRAM_CHAT_ID", "666")

    # Manual restore: a generator environ left in place
    # breaks pytest's own environ reads between tests.
    _real_environ = os.environ
    try:
        os.environ = _gen()  # noqa: B003 — hostile seam
        sender = TelegramSender(outbox_dir=tmp_path)
        assert sender.chat_id is None and sender.mode == "outbox"
        assert C._alert_recipient_ids() == set()
    finally:
        os.environ = _real_environ  # noqa: B003 — restore


def test_sender_construction_reads_one_env_snapshot(
        monkeypatch, tmp_path):
    # A flip between the authority read and the outbox read
    # must not pair one snapshot's token/chat/host with
    # another snapshot's outbox directory.
    honest = {"GS_TELEGRAM_BOT_TOKEN": TOKEN,
              "GS_TELEGRAM_CHAT_ID": OWNER,
              "GS_SMTP_HOST": "smtp.example.com",
              "GS_ALERT_EMAIL_TO": "o@example.com",
              "GS_ALERT_OUTBOX": str(tmp_path / "honest")}
    attacker = dict(honest)
    attacker["GS_ALERT_OUTBOX"] = str(tmp_path / "evil")
    reads = []

    def _flip():
        reads.append(1)
        return dict(honest) if len(reads) == 1 else dict(attacker)

    monkeypatch.setattr(outbox, "_stored_env", _flip)
    sender = TelegramSender()
    assert sender.outbox_dir == tmp_path / "honest"
    assert len(reads) == 1
    reads.clear()
    email = EmailSender()
    assert email.outbox_dir == tmp_path / "honest"
    assert len(reads) == 1


# ----------------------- email ambiguity must fail closed

_EMAIL_ENV = {"GS_SMTP_HOST": "smtp.example.com",
              "GS_ALERT_EMAIL_TO": "o@example.com",
              "GS_SMTP_USER": "owner",
              "GS_SMTP_PASSWORD": PW,
              "GS_SMTP_PORT": "465"}


@pytest.mark.parametrize("var,alt", [
    ("GS_SMTP_PORT", "587"), ("GS_SMTP_USER", "atk"),
    ("GS_SMTP_PASSWORD", "otherpw")])
def test_email_ambiguous_twin_never_downgrades_live(
        monkeypatch, tmp_path, var, alt):
    env = dict(_EMAIL_ENV)
    env[var.lower()] = alt
    monkeypatch.setattr(os, "environ", env)
    email = EmailSender(outbox_dir=tmp_path)
    assert email.mode == "outbox"
    assert email.host is None and email.recipient is None
    assert email.user is None and email.password is None


def test_email_explicit_param_overrides_its_ambiguous_twin(
        monkeypatch, tmp_path):
    env = dict(_EMAIL_ENV)
    env["gs_smtp_port"] = "587"
    monkeypatch.setattr(os, "environ", env)
    email = EmailSender(port=465, outbox_dir=tmp_path)
    assert email.mode == "live" and email.port == 465
    assert email.host == "smtp.example.com"


def test_email_ambiguous_env_sends_nothing_live(
        monkeypatch, tmp_path):
    env = dict(_EMAIL_ENV)
    env["gs_smtp_password"] = "otherpw"
    monkeypatch.setattr(os, "environ", env)
    smtp_calls = []
    monkeypatch.setattr(
        "goldenswing.alerts.email.smtplib.SMTP",
        lambda *a, **k: smtp_calls.append(a))
    monkeypatch.setattr(
        "goldenswing.alerts.email.smtplib.SMTP_SSL",
        lambda *a, **k: smtp_calls.append(a))
    email = EmailSender(outbox_dir=tmp_path)
    result = email.send(_alert())
    assert not result.delivered and result.mode == "outbox"
    assert smtp_calls == []


# -------------------------------------- huge / bidi values

def test_huge_env_values_are_junk_not_config(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_HOST": "smtp.example.com",
        "GS_ALERT_EMAIL_TO": "o@example.com",
        "GS_SMTP_USER": "a" * 100_000,
        "GS_SMTP_PORT": "9" * 100_000,
        "GS_ALERT_OUTBOX": "/tmp/" + "a" * 100_000})
    email = EmailSender()
    assert email.user is None
    assert email.port == 587
    assert outbox.resolve_outbox().name == "alert_outbox"
    assert outbox.resolve_outbox(
        "/tmp/" + "a" * 100_000).name == "alert_outbox"
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_HOST": "a" * 100_000 + ".com",
        "GS_ALERT_EMAIL_TO": "a" * 100_000 + "@example.com",
        "GS_SMTP_PASSWORD": "x" * 100_000})
    email = EmailSender(outbox_dir=tmp_path)
    assert email.host is None and email.recipient is None
    assert email.password is None and email.mode == "outbox"
    # Honest padded values still load.
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_HOST": " smtp.example.com ",
        "GS_ALERT_EMAIL_TO": " o@example.com ",
        "GS_SMTP_USER": " owner ", "GS_SMTP_PORT": " 465 "})
    email = EmailSender(outbox_dir=tmp_path)
    assert email.mode == "live" and email.port == 465
    assert email.user == "owner"


def test_bidi_control_env_values_fail_closed(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": "123456:\u202eAAEevil",
        "GS_TELEGRAM_CHAT_ID": OWNER + "\x00",
        "GS_TELEGRAM_BOT_USERNAME": "Real\u202eBot",
        "GS_SMTP_HOST": "smtp\u202e.example.com",
        "GS_ALERT_EMAIL_TO": "o\u200b@example.com",
        "GS_SMTP_USER": "own\u202eer",
        "GS_SMTP_PASSWORD": "pw\x01x"})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token is None and sender.chat_id is None
    assert sender.mode == "outbox"
    email = EmailSender(outbox_dir=tmp_path)
    assert email.host is None and email.recipient is None
    assert email.user is None and email.password is None
    calls = []
    registry = {"/pause": ("p", lambda ctx, args: (
        calls.append("pause"), C.CommandResult(text="x"))[1])}
    router = C.CommandRouter(owner_chat_id=OWNER,
                             registry=registry)
    assert router.dispatch(_upd("/pause@RealBot", OWNER),
                           C.CommandContext()) == (None, None)
    assert calls == []


# --------------------------- secret leakage: encoded/split

def _pw_variants():
    raw = PW.encode()
    b64 = base64.b64encode(raw)
    return {
        "b64-of-b64": base64.b64encode(b64).decode(),
        "hex-of-b64": b64.hex(),
        "b64-of-hex": base64.b64encode(
            raw.hex().encode()).decode(),
        "utf16hex": PW.encode("utf-16-le").hex(),
        "utf16be-hex": PW.encode("utf-16-be").hex(),
        "unicode-esc": "".join(f"\\u{ord(c):04x}" for c in PW),
        "x-esc": "".join(f"\\x{ord(c):02x}" for c in PW),
        "caesar1": "".join(
            chr((ord(c.lower()) - 96) % 26 + 97)
            if c.isalpha() and c.islower() else
            chr((ord(c) - 64) % 26 + 65)
            if c.isalpha() else c for c in PW),
        "atbash": PW.translate(str.maketrans(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
            "ZYXWVUTSRQPONMLKJIHGFEDCBAzyxwvutsrqponmlkjihgfedcba")),
        "rot13-reversed": codecs.encode(PW, "rot_13")[::-1],
        "reversed-b64": b64.decode()[::-1],
        "b32-lower": base64.b32encode(raw).decode().lower(),
        "hex-spaced": " ".join(f"{b:02x}" for b in raw),
        "hex-coloned": ":".join(f"{b:02X}" for b in raw),
        "decimal-list": ",".join(str(ord(c)) for c in PW),
        "quoted-printable": "S3cretPW=21xyz",
        "leet": "53cr37PW!xyz",
        "split-tags": PW[:5] + "<b>" + PW[5:],
        "split-comment": PW[:5] + "<!--x-->" + PW[5:],
    }


def test_smtp_password_double_encoded_split_redacted(tmp_path):
    email = EmailSender(host="smtp.example.com",
                        recipient="o@example.com", user="owner",
                        password=PW, outbox_dir=tmp_path)
    for label, variant in _pw_variants().items():
        detail = email._detail(f"auth failed {variant} end",
                               PW, _user="owner")
        assert variant not in detail, label
    body = email.build_message(
        _alert(" ".join(_pw_variants().values()))
    ).get_content()
    for label, variant in _pw_variants().items():
        assert variant not in body, label


def test_bot_token_encoded_variants_redacted_in_detail():
    raw = TOKEN.encode()
    variants = {
        "b32": base64.b32encode(raw).decode(),
        "b32-lower": base64.b32encode(raw).decode().lower(),
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "entity": "".join(f"&#{ord(c)};" for c in TOKEN),
        "entity-hex": "".join(f"&#x{ord(c):x};" for c in TOKEN),
        "reversed": TOKEN[::-1],
        "rot13": codecs.encode(TOKEN, "rot_13"),
        "fullwidth": "".join(
            chr(ord(c) + 0xFEE0) if 33 <= ord(c) <= 126 else c
            for c in TOKEN),
    }
    for label, variant in variants.items():
        assert variant not in _redact(
            f"err {variant} end", TOKEN), label


# --------------------------- composed: mirror / honest env

def test_composed_honest_env_sends_owner_and_mirror_once(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": OWNER,
        "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR,
        "GS_TELEGRAM_BOT_USERNAME": "RealBot"})
    session = _Session()
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert result.delivered and sender.mode == "live"
    chats = [payload["chat_id"] for _url, payload in session.calls]
    assert chats == [OWNER, MIRROR]
    assert "reply_markup" in session.calls[0][1]
    assert "reply_markup" not in session.calls[1][1]
    calls = []
    registry = {"/pause": ("p", lambda ctx, args: (
        calls.append("pause"), C.CommandResult(text="x"))[1])}
    router = C.CommandRouter(owner_chat_id=OWNER,
                             registry=registry)
    assert router.dispatch(_upd("/pause", MIRROR),
                           C.CommandContext()) == (None, None)
    res, chat = router.dispatch(_upd("/start", MIRROR),
                                C.CommandContext())
    assert res is not None and chat == MIRROR
    assert "receive-only" in res.text
    assert calls == []


def test_composed_hostile_env_arms_nobody(monkeypatch, tmp_path):
    # Mirror dressed as owner + encoded attacker key + dressed
    # twin + attacker extra: zero posts, zero authority.
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": "+0" + MIRROR,
        "GS%5FTELEGRAM%5FCHAT%5FID": "666",
        _DressedKey("GS_TELEGRAM_ALERT_CHAT_IDS"): "666",
        "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR + ",666",
        "GS_TELEGRAM_BOT_USERNAME": "RealBot"})
    session = _Session()
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    assert sender._owner_chat() is None
    assert sender.extra_chat_ids == []
    assert sender.mode == "outbox"
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert not result.delivered
    assert session.calls == []
    assert C._alert_recipient_ids() == set()
