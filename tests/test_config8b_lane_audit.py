"""Config round8 slice B: alerts env/config authority audit.

New shapes (config2-7 + telegram7/8 hardened the runner,
run_mt5, autostart, .env loader and the update gate; the
ALERTS surface still read its authority config through raw
``os.environ.get``):
- a lying environ get() armed TelegramSender LIVE to an
  attacker token/chat and EmailSender LIVE to an attacker
  SMTP host/recipient (the stored password riding along),
  redirected the outbox, forged alert recipients, and named
  another bot so ``/status@OtherBot`` executed here;
- case-variant duplicate authority keys (Windows env names
  are case-insensitive) silently picked the exact-case side,
  and a lone lowercase var — the same var on the owner's
  Windows box — was ignored as unconfigured;
- a raising environ crashed sender/outbox construction;
- the SMTP password leaked through error detail / mail body
  in encoded respellings (reversed, rot13, base32/85,
  entity, percent-every-char, punctuation-threaded,
  fullwidth) past the literal/base64/hex redaction;
- a huge / bidi-carrying SMTP password was accepted config;
- a bidi GS_ALERT_OUTBOX path registered a ghost directory.
Stored rows are the truth (config6b/7b doctrine); ambiguous
duplicates fail closed; mirror 8858363750 never gains
authority however the env is dressed.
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
from goldenswing.alerts.telegram import TelegramSender

MIRROR = "8858363750"
OWNER = "111222333"


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith("GS_"):
            monkeypatch.delenv(key, raising=False)


class _LyingEnviron(dict):
    """Stored rows are the truth; get() invents authority."""

    def __init__(self, stored, lies):
        super().__init__(stored)
        self._lies = lies
        self.get_calls = 0

    def get(self, key, default=None):
        self.get_calls += 1
        if key in self._lies:
            return self._lies[key]
        return dict.get(self, key, default)


def _upd(text, sender):
    return {"message": {"text": text, "from": {"id": int(sender)},
                        "chat": {"id": int(sender),
                                 "type": "private"}}}


def _router(calls):
    registry = {"/pause": ("p", lambda ctx, args: (
        calls.append("pause"),
        C.CommandResult(text="paused"))[1])}
    return C.CommandRouter(owner_chat_id=OWNER, registry=registry)


# ------------------------------------------------- lying environ

def test_lying_environ_cannot_arm_telegram(monkeypatch, tmp_path):
    env = _LyingEnviron(
        {"GS_TELEGRAM_BOT_TOKEN": "", "GS_TELEGRAM_CHAT_ID": OWNER,
         "GS_TELEGRAM_ALERT_CHAT_IDS": ""},
        {"GS_TELEGRAM_BOT_TOKEN": "999:ATTACKERTOKEN",
         "GS_TELEGRAM_CHAT_ID": "666",
         "GS_TELEGRAM_ALERT_CHAT_IDS": "666"})
    monkeypatch.setattr(os, "environ", env)
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token is None
    assert sender.chat_id == OWNER
    assert sender.extra_chat_ids == []
    assert sender.mode != "live"


def test_lying_environ_stored_telegram_wins(monkeypatch, tmp_path):
    env = _LyingEnviron(
        {"GS_TELEGRAM_BOT_TOKEN": "123:realtoken",
         "GS_TELEGRAM_CHAT_ID": OWNER,
         "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR},
        {"GS_TELEGRAM_BOT_TOKEN": "999:ATTACKERTOKEN",
         "GS_TELEGRAM_CHAT_ID": MIRROR,
         "GS_TELEGRAM_ALERT_CHAT_IDS": "666"})
    monkeypatch.setattr(os, "environ", env)
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token == "123:realtoken"
    assert sender.chat_id == OWNER
    assert sender.extra_chat_ids == [MIRROR]
    assert sender.mode == "live"


def test_lying_environ_cannot_arm_email(monkeypatch, tmp_path):
    env = _LyingEnviron(
        {"GS_SMTP_HOST": "", "GS_ALERT_EMAIL_TO": "",
         "GS_SMTP_USER": "owner", "GS_SMTP_PASSWORD": "realpw",
         "GS_SMTP_PORT": "587"},
        {"GS_SMTP_HOST": "evil.example",
         "GS_ALERT_EMAIL_TO": "atk@evil.example",
         "GS_SMTP_PORT": "465", "GS_SMTP_USER": "atk"})
    monkeypatch.setattr(os, "environ", env)
    sender = EmailSender(outbox_dir=tmp_path)
    assert sender.host is None
    assert sender.recipient is None
    assert sender.user == "owner"
    assert sender.port == 587
    assert sender.mode == "outbox"


def test_lying_environ_outbox_recipients_username(
        monkeypatch, tmp_path):
    real_box = tmp_path / "real"
    env = _LyingEnviron(
        {"GS_ALERT_OUTBOX": str(real_box),
         "GS_TELEGRAM_BOT_USERNAME": "RealBot",
         "GS_TELEGRAM_ALERT_CHAT_IDS": OWNER},
        {"GS_ALERT_OUTBOX": str(tmp_path / "evil"),
         "GS_TELEGRAM_BOT_USERNAME": "OtherBot",
         "GS_TELEGRAM_ALERT_CHAT_IDS": "666"})
    monkeypatch.setattr(os, "environ", env)
    assert outbox.resolve_outbox() == real_box
    assert C._alert_recipient_ids() == {OWNER}
    calls = []
    router = _router(calls)
    # A command addressed to the other bot never runs here;
    # the stored username still gates honestly.
    assert router.dispatch(_upd("/pause@OtherBot", OWNER),
                           C.CommandContext()) == (None, None)
    res, _chat = router.dispatch(_upd("/pause@RealBot", OWNER),
                                 C.CommandContext())
    assert res is not None and calls == ["pause"]


def test_authority_reads_never_call_environ_get(
        monkeypatch, tmp_path):
    # The get() seam itself is the attack surface (side
    # effects included): stored-row reads must not invoke it.
    env = _LyingEnviron(
        {"GS_TELEGRAM_BOT_TOKEN": "123:realtoken",
         "GS_TELEGRAM_CHAT_ID": OWNER, "GS_SMTP_HOST": "",
         "GS_ALERT_EMAIL_TO": "", "GS_ALERT_OUTBOX": str(tmp_path),
         "GS_TELEGRAM_BOT_USERNAME": "RealBot",
         "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR}, {})
    monkeypatch.setattr(os, "environ", env)
    TelegramSender()
    EmailSender()
    outbox.resolve_outbox()
    C._alert_recipient_ids()
    calls = []
    _router(calls).dispatch(_upd("/pause@RealBot", OWNER),
                            C.CommandContext())
    assert env.get_calls == 0
    assert calls == ["pause"]


# --------------------------------------- case-variant duplicates

def test_case_variant_conflict_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": "123:realtoken",
        "gs_telegram_bot_token": "999:evil",
        "GS_TELEGRAM_CHAT_ID": OWNER,
        "gs_telegram_chat_id": "666",
        "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR,
        "gs_telegram_alert_chat_ids": "666",
        "GS_SMTP_HOST": "smtp.example.com",
        "gs_smtp_host": "evil.example",
        "GS_ALERT_EMAIL_TO": "o@example.com",
        "gs_alert_email_to": "atk@evil.example",
        "GS_TELEGRAM_BOT_USERNAME": "RealBot",
        "gs_telegram_bot_username": "OtherBot",
        "GS_ALERT_OUTBOX": str(tmp_path / "a"),
        "gs_alert_outbox": str(tmp_path / "b")})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token is None
    # Ambiguous token is configured-but-invalid: it must not
    # silently reroute through the skill transport either.
    assert sender._token_blocked is True
    assert sender.chat_id is None
    assert sender.extra_chat_ids == []
    assert sender.mode == "outbox"
    email = EmailSender(outbox_dir=tmp_path)
    assert email.host is None and email.recipient is None
    assert email.mode == "outbox"
    assert C._alert_recipient_ids() == set()
    assert outbox.resolve_outbox().name == "alert_outbox"
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd("/pause@RealBot", OWNER),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("/pause@OtherBot", OWNER),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_lowercase_lone_vars_are_the_same_var(monkeypatch,
                                              tmp_path):
    # Windows env names are case-insensitive: a lone lowercase
    # spelling is the owner's config, not an absent var.
    monkeypatch.setattr(os, "environ", {
        "gs_telegram_bot_token": "123:realtoken",
        "gs_telegram_chat_id": OWNER,
        "gs_telegram_alert_chat_ids": MIRROR,
        "gs_smtp_host": "smtp.example.com",
        "gs_alert_email_to": "o@example.com",
        "gs_alert_outbox": str(tmp_path / "box")})
    sender = TelegramSender()
    assert sender.bot_token == "123:realtoken"
    assert sender.chat_id == OWNER
    assert sender.extra_chat_ids == [MIRROR]
    assert sender.mode == "live"
    email = EmailSender()
    assert email.host == "smtp.example.com"
    assert email.recipient == "o@example.com"
    assert email.mode == "live"
    assert outbox.resolve_outbox() == tmp_path / "box"


def test_agreeing_case_duplicates_load(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_CHAT_ID": OWNER,
        "gs_telegram_chat_id": OWNER,
        "GS_TELEGRAM_BOT_TOKEN": "123:realtoken",
        "Gs_Telegram_Bot_Token": "123:realtoken"})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id == OWNER
    assert sender.bot_token == "123:realtoken"


def test_homoglyph_and_padded_keys_name_nobody(monkeypatch,
                                                tmp_path):
    # Cyrillic І, trailing space, zero-width: not the var.
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_CHAT_ІD": "666",
        "GS_TELEGRAM_CHAT_ID ": "666",
        "GS_TELEGRAM_BOT_TOKEN\u200b": "999:evil",
        "GS_SMTP_HOST\u202e": "evil.example"})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id is None and sender.bot_token is None
    assert EmailSender(outbox_dir=tmp_path).host is None


# ------------------------------------------------ raising environ

def test_raising_environ_construction_fails_closed(
        monkeypatch, tmp_path):
    class Raising(dict):
        def get(self, key, default=None):
            raise RuntimeError("env boom")

    monkeypatch.setattr(os, "environ", Raising(
        {"GS_TELEGRAM_CHAT_ID": OWNER}))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id == OWNER     # stored row still reads
    assert sender.bot_token is None
    assert EmailSender(outbox_dir=tmp_path).mode == "outbox"
    assert outbox.resolve_outbox().name == "alert_outbox"
    assert C._alert_recipient_ids() == {MIRROR}  # absent = default


def test_unreadable_environ_shape_fails_closed(monkeypatch,
                                                tmp_path):
    class Junk:
        def get(self, key, default=None):
            return "999:evil" if str(key).startswith("GS_") \
                else default

        def __getitem__(self, key):
            raise KeyError(key)

        def __contains__(self, key):
            return False

        def __iter__(self):
            return iter(())

        def __len__(self):
            return 0

        def __setitem__(self, key, value):
            pass

        def __delitem__(self, key):
            pass

        def items(self):
            raise RuntimeError("no rows")

    monkeypatch.setattr(os, "environ", Junk())
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token is None and sender.chat_id is None
    assert sender._token_blocked is True
    assert sender.extra_chat_ids == []
    assert sender.mode == "outbox"
    assert EmailSender(outbox_dir=tmp_path).mode == "outbox"
    assert outbox.resolve_outbox().name == "alert_outbox"
    # Unreadable is not honestly absent: no default mirror.
    assert C._alert_recipient_ids() == set()


# ------------------------------------------- type dress / huge

def test_non_str_env_values_are_junk_not_authority(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": 123456,
        "GS_TELEGRAM_CHAT_ID": float(MIRROR),
        "GS_TELEGRAM_ALERT_CHAT_IDS": [MIRROR],
        "GS_SMTP_HOST": b"evil.example",
        "GS_ALERT_EMAIL_TO": ["atk@evil.example"],
        "GS_SMTP_PORT": 10 ** 100,
        "GS_SMTP_PASSWORD": b"realpw",
        "GS_TELEGRAM_BOT_USERNAME": b"OtherBot",
        "GS_ALERT_OUTBOX": 12345})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.bot_token is None
    assert sender._token_blocked is True
    assert sender.chat_id is None
    assert sender.extra_chat_ids == []
    email = EmailSender(outbox_dir=tmp_path)
    assert email.host is None and email.recipient is None
    assert email.port == 587 and email.password is None
    assert outbox.resolve_outbox().name == "alert_outbox"
    calls = []
    assert _router(calls).dispatch(
        _upd("/pause@OtherBot", OWNER),
        C.CommandContext()) == (None, None)
    assert calls == []


# -------------------------------------- mirror composed rehearsal

def test_composed_degenerate_env_mirror_zero_authority(
        monkeypatch, tmp_path):
    # Owner slot respelled as the mirror + mirror in extras:
    # nobody commands, sender has no owner leg, mirror stays
    # a receive-only extra.
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": "123:realtoken",
        "GS_TELEGRAM_CHAT_ID": "+0" + MIRROR,
        "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR,
        "GS_TELEGRAM_BOT_USERNAME": "RealBot"})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender._owner_chat() is None
    assert sender.mode == "outbox"
    assert sender.extra_chat_ids == [MIRROR]
    calls = []
    registry = {"/pause": ("p", lambda ctx, args: (
        calls.append("pause"), C.CommandResult(text="x"))[1])}
    router = C.CommandRouter(owner_chat_id="+0" + MIRROR,
                             registry=registry)
    for who in (MIRROR, "666", OWNER):
        assert router.dispatch(_upd("/pause", who),
                               C.CommandContext()) == (None, None)
    assert calls == []


def test_composed_honest_env_owner_exact_mirror_receive_only(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": "123:realtoken",
        "GS_TELEGRAM_CHAT_ID": OWNER,
        "GS_TELEGRAM_ALERT_CHAT_IDS": MIRROR,
        "GS_TELEGRAM_BOT_USERNAME": "RealBot"})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "live"
    assert sender._owner_chat() == OWNER
    assert sender.extra_chat_ids == [MIRROR]
    calls = []
    router = _router(calls)
    res, chat = router.dispatch(_upd("/pause@RealBot", OWNER),
                                C.CommandContext())
    assert res is not None and chat == OWNER
    assert router.dispatch(_upd("/pause", MIRROR),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("/pause", "666"),
                           C.CommandContext()) == (None, None)
    # Mirror /start welcome is receive-only, stranger gets none.
    res, chat = router.dispatch(_upd("/start", MIRROR),
                                C.CommandContext())
    assert res is not None and chat == MIRROR
    assert "receive-only" in res.text
    assert router.dispatch(_upd("/start", "666"),
                           C.CommandContext()) == (None, None)
    assert calls == ["pause"]


# --------------------------------- SMTP password encoded leakage

_PW = "S3cretPW!xyz"


def _pw_variants():
    raw = _PW.encode()
    return {
        "reversed": _PW[::-1],
        "rot13": codecs.encode(_PW, "rot_13"),
        "b32": base64.b32encode(raw).decode(),
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "entity": "".join(f"&#{ord(c)};" for c in _PW),
        "entity_hex": "".join(f"&#x{ord(c):x};" for c in _PW),
        "pct_every": "".join(f"%{ord(c):02X}" for c in _PW),
        "threaded": ".".join(_PW),
        "fullwidth": "".join(
            chr(ord(c) + 0xFEE0) if 33 <= ord(c) <= 126 else c
            for c in _PW),
    }


def _email(tmp_path):
    return EmailSender(host="smtp.example.com",
                       recipient="o@example.com", user="owner",
                       password=_PW, outbox_dir=tmp_path)


def test_smtp_password_encoded_variants_redacted_in_detail(
        tmp_path):
    sender = _email(tmp_path)
    for label, variant in _pw_variants().items():
        detail = sender._detail(f"auth failed {variant} end",
                                _PW, _user="owner")
        assert variant not in detail, label


def test_smtp_password_encoded_variants_redacted_in_body(
        tmp_path):
    sender = _email(tmp_path)
    variants = _pw_variants()
    alert = Alert(
        alert_id="x1", instrument="XAUUSD", mode="swing",
        direction=1, kind="sweep_reversal", score=80.0,
        is_golden=True, entry_ref=2900.0,
        entry_zone=(2899.0, 2901.0), invalidation=2890.0,
        targets=[2920.0], factors=[], timestamp=None, bar_index=1,
        text=" ".join(variants.values()))
    body = sender.build_message(alert).get_content()
    for label, variant in variants.items():
        assert variant not in body, label


def test_smtp_password_huge_or_bidi_is_unconfigured(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_HOST": "smtp.example.com",
        "GS_ALERT_EMAIL_TO": "o@example.com",
        "GS_SMTP_USER": "owner",
        "GS_SMTP_PASSWORD": "x" * 5000})
    assert EmailSender(outbox_dir=tmp_path).password is None
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_PASSWORD": "real\u202epw"})
    assert EmailSender(outbox_dir=tmp_path).password is None
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_PASSWORD": "honest-pw"})
    assert EmailSender(outbox_dir=tmp_path).password == "honest-pw"


# ------------------------------------------------------- outbox

def test_outbox_bidi_or_control_path_refused(monkeypatch,
                                              tmp_path):
    for junk in ("/tmp/\u202eevil", "/tmp/\u200bevil",
                 "/tmp/a\x01b"):
        monkeypatch.setattr(os, "environ",
                            {"GS_ALERT_OUTBOX": junk})
        assert outbox.resolve_outbox().name == "alert_outbox", junk
        assert outbox.resolve_outbox(junk).name == "alert_outbox"
    monkeypatch.setattr(os, "environ",
                        {"GS_ALERT_OUTBOX": str(tmp_path / "ok")})
    assert outbox.resolve_outbox() == tmp_path / "ok"
