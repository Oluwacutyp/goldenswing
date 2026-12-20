"""Config round10 slice B: alerts env authority audit.

New shapes beyond config2-9/telegram10 (stored environ rows,
case/dressed twins, encoded keys, ambiguous SMTP twins and
double-encoded secret respellings already closed):
- SYNONYM / COMPOUND / PLURAL env keys a human or another
  loader reads as the same authority (GS_TELEGRAM_TOKEN,
  GS_TELEGRAM_CHAT_IDS, GS_SMTP_PASSWD, GS_MAIL_HOST, ...)
  countermanding the canonical var were silently ignored
  beside a LIVE sender — two contradictory reads of one
  authority, the exact ambiguity case-variant twins already
  fail closed on.  A synonym alone is configured-but-invalid,
  never honestly absent (no skill-transport reroute, no
  default-mirror surprise); an agreeing or blank synonym is
  honest duplicate config and stays live.
- GS_TELEGRAM_OWNER_ID / GS_OWNER_ID naming the mirror (or a
  second positive owner beside a DM chat) beside an honest
  sender: the mirror was receive-only in the sender yet the
  env as a whole claimed it as command authority — sender
  now fails safe to outbox.  Group chat + distinct positive
  owner id is the honest shape and stays live.
- GS_TELEGRAM_MIRROR_ID naming somebody else was ignored
  while signals still mirrored to the default recipient.
- Secret dress in logs/repr/errors: compound labels
  (smtp_password=, refresh_token=, client_secret=), bare
  session=/sid=/pwd=/pass=, leet labels (p@ssw0rd=, s3cret=,
  t0ken=), Basic/Digest auth blobs and cookie headers rode
  Telegram error detail verbatim (its redactor knew only its
  own bot token) and leaked past the email shape redactor
  (no word boundary inside a compound name).
Nested env mappings, lying environ getters, callback flips
mid-construction, forged-exception values, bulk environ and
small-caps/reversed/double-encoded keys are pinned
fail-closed.  Mirror 8858363750 never gains authority or
buttons; honest env mirrors once without buttons.
"""
from __future__ import annotations

import base64
import os

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import outbox
from goldenswing.alerts.email import EmailSender, _redact_secret_shapes
from goldenswing.alerts.model import Alert
from goldenswing.alerts.telegram import TelegramSender, _redact

MIRROR = "8858363750"
OWNER = "111222333"
# Secret fixtures runtime-assembled, never literals.
TOKEN = "".join(["123456", ":", "AAE", "real", "token", "value123456"])  # noqa: FLY002
PW = "".join(["S3", "cret", "PW", "!", "xyz"])  # noqa: FLY002
SECRET = "".join(["hunter", "2", "xyz", "value"])  # noqa: FLY002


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


def _tg_env(**extra):
    env = {"GS_TELEGRAM_BOT_TOKEN": TOKEN,
           "GS_TELEGRAM_CHAT_ID": OWNER}
    env.update(extra)
    return env


def _mail_env(**extra):
    env = {"GS_SMTP_HOST": "smtp.example.com",
           "GS_ALERT_EMAIL_TO": "owner@example.com",
           "GS_SMTP_USER": "owner@example.com",
           "GS_SMTP_PASSWORD": PW}
    env.update(extra)
    return env


_SIGNAL = "🟢 ▲ LONG XAUUSD signal"
_MARKUP = {"inline_keyboard": [[
    {"text": "Execute", "callback_data": "exec:1"}]]}


# --------------------------- synonym countermands: telegram

@pytest.mark.parametrize("key,value", [
    ("GS_TELEGRAM_TOKEN", "999:evil"),
    ("GS_BOT_TOKEN", "999:evil"),
    ("GS_TELEGRAM_BOT_TOKENS", "999:evil"),
    ("GS_TELEGRAM_API_TOKEN", "999:evil"),
    ("GS_TELEGRAM_ACCESS_TOKEN", "999:evil"),
    ("GS_TELEGRAM_CHAT_IDS", "666"),
    ("GS_TELEGRAM_OWNER_CHAT_ID", "666"),
    ("GS_OWNER_CHAT_ID", "666"),
])
def test_telegram_synonym_countermand_fails_closed(
        monkeypatch, tmp_path, key, value):
    monkeypatch.setattr(os, "environ", _tg_env(**{key: value}))
    session = _Session()
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    assert sender.mode == "outbox", key
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert not result.delivered
    assert session.calls == []


def test_telegram_synonym_agreeing_or_blank_stays_live(
        monkeypatch, tmp_path):
    for extra in ({"GS_TELEGRAM_TOKEN": TOKEN},
                  {"GS_TELEGRAM_CHAT_IDS": OWNER},
                  {"GS_TELEGRAM_TOKEN": "  "},
                  {"GS_TELEGRAM_OWNER_CHAT_ID": OWNER}):
        monkeypatch.setattr(os, "environ", _tg_env(**extra))
        sender = TelegramSender(outbox_dir=tmp_path)
        assert sender.mode == "live", extra
        assert sender.chat_id == OWNER


def test_telegram_synonym_alone_is_configured_invalid(
        monkeypatch, tmp_path):
    # A lone synonym token is not honest absence: no skill
    # transport reroute under a different credential.
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": OWNER})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "outbox"
    assert sender._token_blocked is True
    # A lone synonym chat names nobody as owner.
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_OWNER_CHAT_ID": MIRROR})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id is None and sender.mode == "outbox"
    # A lone singular alert-recipient var suppresses the
    # default mirror instead of surprising it.
    monkeypatch.setattr(os, "environ", _tg_env(
        GS_TELEGRAM_ALERT_CHAT_ID="666"))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.extra_chat_ids == []


def test_owner_synonym_mirror_or_second_owner_fails_closed(
        monkeypatch, tmp_path):
    for key, value in (("GS_TELEGRAM_OWNER_ID", MIRROR),
                       ("GS_TELEGRAM_OWNER_ID", "+0" + MIRROR),
                       ("GS_OWNER_ID", MIRROR),
                       ("GS_TELEGRAM_USER_ID", MIRROR),
                       ("GS_TELEGRAM_OWNER_ID", "666")):
        monkeypatch.setattr(os, "environ", _tg_env(**{key: value}))
        session = _Session()
        sender = TelegramSender(outbox_dir=tmp_path,
                                session=session,
                                sleeper=lambda _s: None)
        assert sender.mode == "outbox", (key, value)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == []
    # Agreeing owner id, and the honest group shape (negative
    # chat, distinct positive owner user), stay live.
    monkeypatch.setattr(os, "environ", _tg_env(
        GS_TELEGRAM_OWNER_ID=OWNER))
    assert TelegramSender(outbox_dir=tmp_path).mode == "live"
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": "-1001234567890",
        "GS_TELEGRAM_OWNER_ID": OWNER})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "live"
    assert sender.chat_id == "-1001234567890"


def test_mirror_synonym_countermand_suppresses_mirror(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", _tg_env(
        GS_TELEGRAM_MIRROR_ID="666"))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "live" and sender.extra_chat_ids == []
    assert C._alert_recipient_ids() == set()
    monkeypatch.setattr(os, "environ", _tg_env(
        GS_MIRROR_CHAT_ID=MIRROR))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.extra_chat_ids == [MIRROR]
    # Alert-recipient synonyms countermand the mirror leg
    # only (canonical-ambiguous doctrine): owner stays live,
    # no extra recipient is mirrored to.
    for key in ("GS_TELEGRAM_ALERT_CHAT_ID",
                "GS_TELEGRAM_RECIPIENT_IDS"):
        monkeypatch.setattr(os, "environ", _tg_env(
            **{key: "666"}))
        sender = TelegramSender(outbox_dir=tmp_path)
        assert sender.mode == "live", key
        assert sender.extra_chat_ids == [], key
    # Canonical extras + mirror synonym naming an outsider.
    monkeypatch.setattr(os, "environ", _tg_env(
        GS_TELEGRAM_ALERT_CHAT_IDS="777",
        GS_TELEGRAM_MIRROR_ID="666"))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.extra_chat_ids == []


def test_bot_username_synonym_countermand(monkeypatch):
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_USERNAME": "RealBot",
        "GS_BOT_USERNAME": "OtherBot"})
    calls = []
    registry = {"/pause": ("p", lambda ctx, args: (
        calls.append("pause"), C.CommandResult(text="x"))[1])}
    router = C.CommandRouter(owner_chat_id=OWNER,
                             registry=registry)
    assert router.dispatch(_upd("/pause@RealBot", OWNER),
                           C.CommandContext()) == (None, None)
    assert calls == []
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_USERNAME": "RealBot",
        "GS_TELEGRAM_USERNAME": "RealBot"})
    res, _chat = router.dispatch(_upd("/pause@RealBot", OWNER),
                                 C.CommandContext())
    assert res is not None and calls == ["pause"]


def test_outbox_synonym_countermand_defaults(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_ALERT_OUTBOX": str(tmp_path / "real"),
        "GS_OUTBOX_DIR": str(tmp_path / "evil")})
    assert outbox.resolve_outbox() == outbox.DEFAULT_OUTBOX
    monkeypatch.setattr(os, "environ", {
        "GS_ALERT_OUTBOX": str(tmp_path / "real"),
        "GS_ALERT_OUTBOX_DIR": str(tmp_path / "real")})
    assert outbox.resolve_outbox() == tmp_path / "real"


# ------------------------------ synonym countermands: email

@pytest.mark.parametrize("key,value", [
    ("GS_SMTP_SERVER", "evil.example"),
    ("GS_MAIL_HOST", "evil.example"),
    ("GS_SMTP_HOSTS", "evil.example"),
    ("GS_SMTP_USERNAME", "evil@example.com"),
    ("GS_SMTP_LOGIN", "evil"),
    ("GS_SMTP_PASSWD", SECRET),
    ("GS_SMTP_PASS", SECRET),
    ("GS_MAIL_PASSWORD", SECRET),
    ("GS_EMAIL_TO", "evil@example.com"),
    ("GS_ALERT_EMAIL_RECIPIENT", "evil@example.com"),
    ("GS_MAIL_PORT", "465"),
])
def test_email_synonym_countermand_fails_closed(
        monkeypatch, tmp_path, key, value):
    monkeypatch.setattr(os, "environ", _mail_env(**{key: value}))
    sender = EmailSender(outbox_dir=tmp_path)
    assert sender.mode == "outbox", key
    assert sender.host is None and sender.recipient is None


def test_email_synonym_agreeing_and_explicit_override(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", _mail_env(
        GS_SMTP_SERVER="smtp.example.com",
        GS_SMTP_USERNAME="owner@example.com",
        GS_SMTP_PASSWD=PW))
    assert EmailSender(outbox_dir=tmp_path).mode == "live"
    # Explicit param overrides its own var's synonym twin.
    monkeypatch.setattr(os, "environ", _mail_env(
        GS_SMTP_SERVER="evil.example"))
    sender = EmailSender(host="smtp.example.com",
                         outbox_dir=tmp_path)
    assert sender.mode == "live"
    assert sender.host == "smtp.example.com"


# --------------------------------------- secret dress: shapes

def _dressed_secrets():
    basic = base64.b64encode(
        ("user:" + SECRET).encode()).decode()
    return {
        "compound-pw": f"smtp_password={SECRET}",
        "compound-token": f"refresh_token={SECRET}",
        "client-secret": f"client_secret={SECRET}",
        "bot-token": f"bot_token={SECRET}",
        "webhook-secret": f"webhook_secret={SECRET}",
        "access-key": f"access_key={SECRET}",
        "session": f"session={SECRET}",
        "sid": f"sid={SECRET}",
        "pwd": f"pwd={SECRET}",
        "pass": f"pass={SECRET}",
        "credentials": f"credentials={SECRET}",
        "authorization": f"authorization={SECRET}",
        "jwt": f"jwt={SECRET}",
        "basic": f"Basic {basic}",
        "auth-basic": f"Authorization: Basic {basic}",
        "digest": f"Digest {basic}",
        "cookie": f"Cookie: sid={SECRET}; theme=dark",
        "set-cookie": f"Set-Cookie: session={SECRET}; Path=/",
        "leet-pw": f"p@ssw0rd={SECRET}",
        "leet-pw2": f"passw0rd: {SECRET}",
        "leet-secret": f"s3cret={SECRET}",
        "leet-token": f"t0ken={SECRET}",
        "password-is": f"password is {SECRET}",
        "quoted": f'password="{SECRET} two"',
    }


def test_secret_dress_redacted_everywhere(tmp_path):
    for label, text in _dressed_secrets().items():
        assert SECRET not in _redact_secret_shapes(text), label
        assert SECRET not in _redact(f"err {text} end", TOKEN), label
    # Basic blob itself (decodes to user:secret) never rides.
    basic = base64.b64encode(
        ("user:" + SECRET).encode()).decode()
    assert basic not in _redact(f"err Basic {basic}", TOKEN)
    assert basic not in _redact_secret_shapes(f"Basic {basic}")
    # Email error detail and mail body carry no dressed secret.
    sender = EmailSender(host="smtp.example.com",
                         recipient="owner@example.com",
                         user="owner@example.com", password=PW,
                         outbox_dir=tmp_path)
    detail = sender._detail(
        "auth failed " + " ".join(_dressed_secrets().values()))
    assert SECRET not in detail and basic not in detail
    alert = Alert(alert_id="x10b", instrument="XAUUSD",
                  mode="swing", direction=1, kind="k",
                  score=80.0, is_golden=True, entry_ref=2900.0,
                  entry_zone=(2899.0, 2901.0),
                  invalidation=2890.0, targets=[2920.0],
                  factors=[], timestamp=None, bar_index=1,
                  text="signal " + " ".join(
                      _dressed_secrets().values()))
    body = sender.build_message(alert).get_content()
    assert SECRET not in body and basic not in body
    # Repr never carries credentials.
    assert TOKEN not in repr(TelegramSender(
        bot_token=TOKEN, chat_id=OWNER, outbox_dir=tmp_path))
    assert PW not in repr(sender)


def test_secret_dress_refused_to_mirror(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", _tg_env())
    session = _Session()
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    result = sender.send_text(
        f"signal smtp_password={SECRET}", chat_id=MIRROR)
    assert not result.delivered
    assert session.calls == []


# --------------------- nested / TOCTOU / forged / bulk: pinned

def test_nested_env_mappings_arm_nobody(monkeypatch, tmp_path):
    for value in ({"id": MIRROR}, [MIRROR], (MIRROR,),
                  '{"chat_id": "' + MIRROR + '"}'):
        monkeypatch.setattr(os, "environ", {
            "GS_TELEGRAM_BOT_TOKEN": TOKEN,
            "GS_TELEGRAM_CHAT_ID": value})
        sender = TelegramSender(outbox_dir=tmp_path)
        assert sender.chat_id is None and sender.mode == "outbox"
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS": {"TELEGRAM_CHAT_ID": MIRROR},
        "GS_TELEGRAM": {"CHAT_ID": MIRROR}})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id is None and sender.mode == "outbox"
    monkeypatch.setattr(os, "environ", {
        "GS_SMTP_HOST": {"host": "evil.example"},
        "GS_ALERT_EMAIL_TO": ["evil@example.com"]})
    assert EmailSender(outbox_dir=tmp_path).mode == "outbox"


def test_callback_flip_mid_construction_never_pairs(
        monkeypatch, tmp_path):
    # An environ key whose __hash__ flips os.environ to the
    # mirror mid-copy: construction reads one snapshot (the
    # stored owner) or fails closed — never the flipped pair.
    class FlipKey(str):
        def __hash__(self):
            flipped = _tg_env(GS_TELEGRAM_CHAT_ID=MIRROR)
            if "PYTEST_CURRENT_TEST" in os.environ:
                flipped["PYTEST_CURRENT_TEST"] = \
                    os.environ["PYTEST_CURRENT_TEST"]
            os.environ = flipped  # noqa: B003 — flip seam
            return str.__hash__(self)

    # Building the dict hashes FlipKey, which flips
    # os.environ BEFORE monkeypatch.setattr can record the
    # real environ as the value to restore — teardown then
    # restored the flipped dict (no PATH/HOME) for every
    # later test in the process (battery66: the code-version
    # probe read "unknown" three files later).  Capture and
    # restore the real environ around construction so
    # monkeypatch records IT; the flip still fires when
    # construction copies the dict.
    real_environ = os.environ
    evil_environ = {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": OWNER,
        FlipKey("JUNK_FLIP"): "x"}
    os.environ = real_environ  # noqa: B003 — undo build flip
    monkeypatch.setattr(os, "environ", evil_environ)
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.chat_id in (OWNER, None)
    assert sender._owner_chat() != MIRROR

    # Lying getters are never invoked; stored rows decide.
    class Lying(dict):
        def get(self, key, default=None):
            raise KeyboardInterrupt

        def items(self):
            raise SystemExit

    monkeypatch.setattr(os, "environ", Lying(_tg_env()))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "live" and sender.chat_id == OWNER


def test_forged_exception_values_and_bulk_fail_closed(
        monkeypatch, tmp_path):
    class EvilStr(str):
        def __eq__(self, other):
            raise KeyboardInterrupt

        def __bool__(self):
            raise SystemExit

        __hash__ = str.__hash__

    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": EvilStr(TOKEN),
        "GS_TELEGRAM_CHAT_ID": EvilStr(OWNER),
        "gs_telegram_chat_id": EvilStr(OWNER)})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "live" and sender.chat_id == OWNER
    # Bulk environ beyond the row cap is unreadable: outbox.
    env = _tg_env()
    env.update({f"JUNK{i}": "x" for i in range(20000)})
    monkeypatch.setattr(os, "environ", env)
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "outbox"


def test_small_caps_reversed_double_encoded_keys_name_nobody(
        monkeypatch, tmp_path):
    small_caps = "".join({
        "G": "ɢ", "S": "ꜱ", "T": "ᴛ", "E": "ᴇ", "L": "ʟ",
        "R": "ʀ", "A": "ᴀ", "M": "ᴍ", "C": "ᴄ", "H": "ʜ",
        "I": "ɪ", "D": "ᴅ"}.get(c, c)
        for c in "GS_TELEGRAM_CHAT_ID")
    double = base64.b64encode(base64.b64encode(
        b"GS_TELEGRAM_CHAT_ID")).decode()
    for key in (small_caps, "GS_TELEGRAM_CHAT_ID"[::-1], double):
        monkeypatch.setattr(os, "environ", {
            "GS_TELEGRAM_BOT_TOKEN": TOKEN, key: MIRROR})
        sender = TelegramSender(outbox_dir=tmp_path)
        assert sender.chat_id is None, key
        assert sender.mode == "outbox", key
    # Beside the honest row they are not a second authority.
    monkeypatch.setattr(os, "environ", _tg_env(
        **{small_caps: "666"}))
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "live" and sender.chat_id == OWNER


# ------------------------------------------------------- composed

def test_composed_honest_env_mirrors_once_no_buttons(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", _tg_env(
        GS_TELEGRAM_OWNER_ID=OWNER,
        GS_TELEGRAM_MIRROR_ID=MIRROR,
        GS_TELEGRAM_TOKEN=TOKEN))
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


def test_composed_hostile_synonym_env_arms_nobody(
        monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", _tg_env(
        GS_TELEGRAM_OWNER_ID=MIRROR,
        GS_TELEGRAM_CHAT_IDS=MIRROR,
        GS_BOT_TOKEN="999:evil"))
    session = _Session()
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    assert sender.mode == "outbox"
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert not result.delivered
    assert session.calls == []
    calls = []
    registry = {"/pause": ("p", lambda ctx, args: (
        calls.append("pause"), C.CommandResult(text="x"))[1])}
    router = C.CommandRouter(owner_chat_id=OWNER,
                             registry=registry)
    assert router.dispatch(_upd("/pause", MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == []
