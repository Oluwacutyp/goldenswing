"""Config round11 slice B: alerts env authority audit.

New shapes beyond config10b (GS_-prefixed synonym/compound/
plural countermands, owner/mirror synonyms in canonical
spelling, compound/leet/session secret dress):
- PLAIN-ENGLISH authority vocab (admin/master/operator owner,
  target/main/primary chat, broadcast/subscriber/signal
  recipients, bot credential/key/secret, SMTP credential/
  account/from/sender, recipient-email) beside a LIVE sender
  was silently ignored — a second readable authority.
- WRAPPER/NESTED keys another loader reads as the same var:
  unprefixed (TELEGRAM_BOT_TOKEN, SMTP_HOST, OWNER_ID),
  GOLDENSWING_ prefix, nested-delimiter (GS__TELEGRAM__BOT__
  TOKEN, GS_TELEGRAM__BOT_TOKEN), dot/hyphen separators and
  docker-secret _FILE/_PATH token/password spellings.
- RESPELLED MIRROR in an owner slot: spaced/dotted/
  underscored/unicode-digit/entity/percent (incl. triple)/
  hex/base64/float/bytes/nested-list-dict spellings of
  8858363750 (or a second owner) read as junk and ignored
  while the sender stayed LIVE; the mirror leg already
  failed safe on respellings, the owner leg did not.
- SECRET SYNONYMS seed/pin/recovery (+code/words/wallet),
  backup/verification/security/login/one-time code, 2fa/mfa/
  ssn/bare key leaked through the shared redactor (Telegram
  detail, email body, mirror refusal) and the model label
  set; pin= even delivered to the mirror.
Triple/entity-encoded KEYS and callback action synonyms
still name nobody (pinned); duplicate-row order flips and
huge/type-dressed chat ids stay fail-closed.  Mirror
8858363750 never gains authority or buttons; honest env
(incl. agreeing wrapper spellings) mirrors once, no buttons.
"""
from __future__ import annotations

import base64
import os
from decimal import Decimal

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import outbox
from goldenswing.alerts.callbacks import _redact_text, parse_callback_data
from goldenswing.alerts.email import EmailSender, _redact_secret_shapes
from goldenswing.alerts.model import Alert, redact_alert_secrets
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
        if key.upper().startswith(("GS_", "GOLDENSWING_")):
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


def _sender(monkeypatch, tmp_path, env):
    monkeypatch.setattr(os, "environ", env)
    session = _Session()
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    return sender, session


# ---------------- plain-English / wrapper authority: telegram

@pytest.mark.parametrize("key,value", [
    # plain-English vocab
    ("GS_TELEGRAM_BOT_CREDENTIAL", "999:evil"),
    ("GS_TELEGRAM_CREDENTIALS", "999:evil"),
    ("GS_TELEGRAM_KEY", "999:evil"),
    ("GS_BOT_KEY", "999:evil"),
    ("GS_TELEGRAM_SECRET", "999:evil"),
    ("GS_TELEGRAM_BOT_PASSWORD", "999:evil"),
    ("GS_TELEGRAM_API_KEY", "999:evil"),
    ("GS_TELEGRAM_TARGET_CHAT_ID", "666"),
    ("GS_TELEGRAM_MAIN_CHAT_ID", "666"),
    ("GS_TELEGRAM_PRIMARY_CHAT_ID", "666"),
    ("GS_TELEGRAM_HOME_CHAT_ID", "666"),
    ("GS_TELEGRAM_ADMIN_CHAT_ID", MIRROR),
    # unprefixed standard names
    ("TELEGRAM_BOT_TOKEN", "999:evil"),
    ("BOT_TOKEN", "999:evil"),
    ("TELEGRAM_TOKEN", "999:evil"),
    ("TELEGRAM_CHAT_ID", "666"),
    ("OWNER_CHAT_ID", "666"),
    # wrapper prefix
    ("GOLDENSWING_TELEGRAM_BOT_TOKEN", "999:evil"),
    ("GOLDENSWING_TELEGRAM_CHAT_ID", "666"),
    # nested-delimiter / separator dress
    ("GS__TELEGRAM__BOT__TOKEN", "999:evil"),
    ("GS_TELEGRAM__BOT_TOKEN", "999:evil"),
    ("GS_TELEGRAM_BOT__TOKEN", "999:evil"),
    ("GS__TELEGRAM__CHAT__ID", "666"),
    ("GS.TELEGRAM.BOT.TOKEN", "999:evil"),
    ("GS-TELEGRAM-CHAT-ID", "666"),
    ("TELEGRAM.BOT.TOKEN", "999:evil"),
    # docker-secret file spellings
    ("GS_TELEGRAM_BOT_TOKEN_FILE", "/run/secrets/evil"),
    ("GS_TELEGRAM_BOT_TOKEN_PATH", "/run/secrets/evil"),
])
def test_plain_wrapper_token_chat_countermand_fails_closed(
        monkeypatch, tmp_path, key, value):
    sender, session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: value}))
    assert sender.mode == "outbox", key
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert not result.delivered
    assert session.calls == []


@pytest.mark.parametrize("key", [
    "GS_TELEGRAM_OWNER", "GS_OWNER", "GS_TELEGRAM_ADMIN_ID",
    "GS_ADMIN_ID", "GS_TELEGRAM_MASTER_ID",
    "GS_TELEGRAM_OPERATOR_ID", "GS_TELEGRAM_CONTROLLER_ID",
    "GS_TELEGRAM_USER", "TELEGRAM_OWNER_ID", "OWNER_ID",
    "GOLDENSWING_TELEGRAM_OWNER_ID", "GS__TELEGRAM__OWNER__ID",
    "GS.TELEGRAM.OWNER.ID",
])
def test_plain_wrapper_owner_naming_mirror_fails_closed(
        monkeypatch, tmp_path, key):
    sender, session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: MIRROR}))
    assert sender.mode == "outbox", key
    assert sender.chat_id is None and sender.extra_chat_ids == []
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == []
    # A second positive owner in plain vocab countermands too.
    sender, _session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: "666"}))
    assert sender.mode == "outbox", key


@pytest.mark.parametrize("key", [
    "GS_TELEGRAM_BROADCAST_IDS", "GS_TELEGRAM_SUBSCRIBERS",
    "GS_TELEGRAM_SIGNAL_CHAT_IDS", "GS_SIGNAL_RECIPIENTS",
    "GS_TELEGRAM_CC_IDS", "GS_TELEGRAM_COPY_IDS",
    "GS_TELEGRAM_FORWARD_IDS", "GS_TELEGRAM_RECIPIENTS",
    "TELEGRAM_ALERT_CHAT_IDS", "GS__TELEGRAM__ALERT__CHAT__IDS",
])
def test_plain_recipient_vocab_suppresses_mirror_leg(
        monkeypatch, tmp_path, key):
    sender, _session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: "666"}))
    assert sender.mode == "live", key
    assert sender.extra_chat_ids == [], key


@pytest.mark.parametrize("key", [
    "GS_TELEGRAM_MIRROR", "GS_MIRROR", "GS_TELEGRAM_COPY_TO",
    "GS_TELEGRAM_CC", "GS_TELEGRAM_SECONDARY_CHAT_ID",
    "GS_TELEGRAM_BACKUP_CHAT_ID", "TELEGRAM_MIRROR_ID",
    "MIRROR_ID", "GOLDENSWING_MIRROR_ID",
])
def test_plain_mirror_vocab_outsider_suppresses(
        monkeypatch, tmp_path, key):
    sender, _session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: "666"}))
    assert sender.mode == "live", key
    assert sender.extra_chat_ids == [], key
    assert C._alert_recipient_ids() == set(), key


def test_wrapper_agreeing_or_blank_stays_live(
        monkeypatch, tmp_path):
    for extra in ({"TELEGRAM_BOT_TOKEN": TOKEN},
                  {"GOLDENSWING_TELEGRAM_CHAT_ID": OWNER},
                  {"GS__TELEGRAM__BOT__TOKEN": TOKEN},
                  {"GS_TELEGRAM_ADMIN_ID": OWNER},
                  {"OWNER_ID": OWNER},
                  {"TELEGRAM_BOT_TOKEN": "  "},
                  {"GS_TELEGRAM_MIRROR": MIRROR}):
        sender, _session = _sender(
            monkeypatch, tmp_path, _tg_env(**extra))
        assert sender.mode == "live", extra
        assert sender.chat_id == OWNER
        assert sender.extra_chat_ids == [MIRROR]


def test_wrapper_alone_is_configured_invalid(
        monkeypatch, tmp_path):
    # A lone unprefixed token is not honest absence: no skill
    # transport reroute under a different credential.
    sender, _session = _sender(monkeypatch, tmp_path, {
        "TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": OWNER})
    assert sender.mode == "outbox"
    assert sender._token_blocked is True
    # A lone wrapper chat naming the mirror names no owner.
    sender, _session = _sender(monkeypatch, tmp_path, {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "TELEGRAM_CHAT_ID": MIRROR})
    assert sender.chat_id is None and sender.mode == "outbox"


def test_bot_handle_wrapper_countermand(monkeypatch):
    for key in ("TELEGRAM_BOT_USERNAME", "BOT_USERNAME",
                "GS_TELEGRAM_BOT_HANDLE", "GS_BOT_HANDLE",
                "GOLDENSWING_TELEGRAM_BOT_USERNAME"):
        monkeypatch.setattr(os, "environ", {
            "GS_TELEGRAM_BOT_USERNAME": "RealBot",
            key: "OtherBot"})
        calls = []
        registry = {"/pause": ("p", lambda ctx, args, calls=calls: (
            calls.append("pause"),
            C.CommandResult(text="x"))[1])}
        router = C.CommandRouter(owner_chat_id=OWNER,
                                 registry=registry)
        assert router.dispatch(
            _upd("/pause@RealBot", OWNER),
            C.CommandContext()) == (None, None), key
        assert calls == [], key


def test_outbox_plain_wrapper_countermand(monkeypatch, tmp_path):
    for key in ("ALERT_OUTBOX", "GS_ALERTS_OUTBOX",
                "GS_OUTBOX_PATH", "GOLDENSWING_ALERT_OUTBOX",
                "GS__ALERT__OUTBOX"):
        monkeypatch.setattr(os, "environ", {
            "GS_ALERT_OUTBOX": str(tmp_path / "real"),
            key: str(tmp_path / "evil")})
        assert outbox.resolve_outbox() == outbox.DEFAULT_OUTBOX, key


# ------------------- plain-English / wrapper authority: email

@pytest.mark.parametrize("key,value", [
    ("SMTP_HOST", "evil.example"),
    ("SMTP_PASSWORD", SECRET),
    ("ALERT_EMAIL_TO", "evil@example.com"),
    ("GOLDENSWING_SMTP_HOST", "evil.example"),
    ("GS__SMTP__HOST", "evil.example"),
    ("GS.SMTP.HOST", "evil.example"),
    ("GS_SMTP_CREDENTIALS", SECRET),
    ("GS_SMTP_KEY", SECRET),
    ("GS_SMTP_API_KEY", SECRET),
    ("GS_SMTP_PASSWORD_FILE", "/run/secrets/evil"),
    ("GS_SMTP_ACCOUNT", "evil@example.com"),
    ("GS_SMTP_FROM", "evil@example.com"),
    ("GS_EMAIL_FROM", "evil@example.com"),
    ("GS_ALERT_EMAIL_FROM", "evil@example.com"),
    ("GS_SMTP_SENDER", "evil@example.com"),
    ("GS_EMAIL_SENDER", "evil@example.com"),
    ("GS_ALERT_EMAIL", "evil@example.com"),
    ("GS_RECIPIENT_EMAIL", "evil@example.com"),
    ("GS_EMAIL_RECIPIENT", "evil@example.com"),
    ("GS_DESTINATION_EMAIL", "evil@example.com"),
    ("GS_EMAIL_DESTINATION", "evil@example.com"),
    ("GS_MAIL_RECIPIENT", "evil@example.com"),
    ("GS_SMTP_ENDPOINT", "evil.example"),
])
def test_email_plain_wrapper_countermand_fails_closed(
        monkeypatch, tmp_path, key, value):
    monkeypatch.setattr(os, "environ", _mail_env(**{key: value}))
    sender = EmailSender(outbox_dir=tmp_path)
    assert sender.mode == "outbox", key
    assert sender.host is None and sender.recipient is None


def test_email_wrapper_agreeing_stays_live(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", _mail_env(
        SMTP_HOST="smtp.example.com",
        GS_SMTP_FROM="owner@example.com",
        GS_RECIPIENT_EMAIL="owner@example.com"))
    assert EmailSender(outbox_dir=tmp_path).mode == "live"


# ---------------------- respelled mirror in an owner slot

def _pct(text, rounds):
    for _ in range(rounds):
        text = "".join(f"%{ord(c):02X}" for c in text)
    return text


def _ent(text, rounds):
    for _ in range(rounds):
        text = "".join(f"&#{ord(c)};" for c in text)
    return text


def _respelled_mirror():
    return [
        "8858 363750", "+0 8858 363750", "8858.363.750",
        "8858_363_750", "8858-363-750", "(8858363750)",
        "[8858363750]", '"8858363750"', "'8858363750'",
        "id:8858363750", "chat_id=8858363750",
        "8858363750.0", "8.85836375e9",
        "".join(chr(0x660 + int(c)) for c in MIRROR),
        "".join(chr(0xFF10 + int(c)) for c in MIRROR),
        _ent(MIRROR, 1), _ent(MIRROR, 2),
        _pct(MIRROR, 1), _pct(MIRROR, 3),
        MIRROR.encode().hex(),
        base64.b64encode(MIRROR.encode()).decode(),
        8858363750.0, b"8858363750", bytearray(b"8858363750"),
        [MIRROR], (MIRROR,), [[MIRROR]], {"id": MIRROR},
        {"owner": {"id": int(MIRROR)}},
    ]


def test_respelled_mirror_owner_fails_closed(
        monkeypatch, tmp_path):
    for value in _respelled_mirror():
        sender, session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=value))
        assert sender.mode == "outbox", repr(value)
        assert sender.chat_id is None, repr(value)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], repr(value)
    # Respelled second owner countermands the same way.
    for value in ("6 6 6", 666.0, [666], {"id": "666"}):
        sender, _session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_ADMIN_ID=value))
        assert sender.mode == "outbox", repr(value)
    # Respelled agreeing owner and honest group shape stay live.
    sender, _session = _sender(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_OWNER_ID="111 222 333"))
    assert sender.mode == "live" and sender.chat_id == OWNER
    monkeypatch.setattr(os, "environ", {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": "-1001234567890",
        "GS_TELEGRAM_ADMIN_ID": OWNER})
    sender = TelegramSender(outbox_dir=tmp_path)
    assert sender.mode == "live"
    # Junk owner spellings still name nobody (config10b),
    # and non-finite/huge numeric dress never crashes.
    for junk in ("not-an-id", float("inf"), float("nan"),
                 Decimal("Infinity"), Decimal("1e100000"),
                 "1e100000"):
        sender, _session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=junk))
        assert sender.mode == "live", repr(junk)
        assert sender.chat_id == OWNER, repr(junk)


def test_respelled_mirror_recipient_leg_fails_safe(
        monkeypatch, tmp_path):
    # Mirror synonym respellings suppress the leg (never
    # widen it); canonical unicode/spaced chat ids arm nobody.
    for value in ("6 6 6", "".join(chr(0x660 + 6) for _ in range(3)),
                  666.0, b"666", [666]):
        sender, _session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_MIRROR_ID=value))
        assert sender.extra_chat_ids == [], repr(value)
    for value in ("8858 363750",
                  "".join(chr(0x660 + int(c)) for c in MIRROR),
                  8858363750.0, b"8858363750", [MIRROR],
                  {"id": MIRROR}, "9" * 100, 10 ** 30, True):
        sender, _session = _sender(monkeypatch, tmp_path, {
            "GS_TELEGRAM_BOT_TOKEN": TOKEN,
            "GS_TELEGRAM_CHAT_ID": value})
        assert sender.chat_id != MIRROR, repr(value)
        assert sender._owner_chat() != MIRROR, repr(value)


# --------------------------- secret synonyms seed/pin/recovery

def _secret_texts():
    labels = [
        "seed", "pin", "recovery", "recovery_code",
        "backup_code", "verification_code", "security_code",
        "login_code", "one_time_code", "otp_code", "seed_words",
        "wallet_seed", "2fa", "mfa", "ssn", "key",
        "api_credential", "session_cookie", "master_password",
    ]
    texts = {label: f"{label}={SECRET}" for label in labels}
    texts.update({
        "seed-is": f"seed is {SECRET}",
        "pin-is": f"your pin is {SECRET}",
        "recovery-code-space": f"recovery code {SECRET}",
        "backup-code-space": f"backup code {SECRET}",
        "seed-phrase-space": f"seed phrase {SECRET}",
    })
    return texts


def test_secret_synonyms_redacted_everywhere(tmp_path):
    for label, text in _secret_texts().items():
        assert SECRET not in _redact_secret_shapes(text), label
        assert SECRET not in redact_alert_secrets(text), label
        assert SECRET not in _redact_text(text), label
        assert SECRET not in _redact(f"err {text} end", TOKEN), label
    # Email detail/body and outbox text carry none of them.
    sender = EmailSender(host="smtp.example.com",
                         recipient="owner@example.com",
                         user="owner@example.com", password=PW,
                         outbox_dir=tmp_path)
    joined = " ".join(_secret_texts().values())
    assert SECRET not in sender._detail("auth failed " + joined)
    alert = Alert(alert_id="x11b", instrument="XAUUSD",
                  mode="swing", direction=1, kind="k",
                  score=80.0, is_golden=True, entry_ref=2900.0,
                  entry_zone=(2899.0, 2901.0),
                  invalidation=2890.0, targets=[2920.0],
                  factors=[], timestamp=None, bar_index=1,
                  text="signal " + joined)
    assert SECRET not in sender.build_message(alert).get_content()
    paths = outbox.write_alert(tmp_path / "ob", alert, "telegram")
    for path in paths:
        assert SECRET.encode() not in path.read_bytes()


def test_secret_synonyms_refused_to_mirror(monkeypatch, tmp_path):
    for label, text in _secret_texts().items():
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        result = sender.send_text(
            f"signal {text}", chat_id=MIRROR)
        assert not result.delivered, label
        assert session.calls == [], label


def test_honest_prose_survives_secret_synonyms():
    # Bare vocab in ordinary prose is not a credential shape.
    for text in ("recovery rally on gold", "key level 2900",
                 "seed capital for the desk",
                 "pin the message please"):
        assert _redact_secret_shapes(text) == text, text


# ------------- encoded keys / callback vocab / duplicates: pinned

def test_triple_entity_encoded_keys_name_nobody(
        monkeypatch, tmp_path):
    keys = [
        _pct("GS_TELEGRAM_CHAT_ID", 3),
        _ent("GS_TELEGRAM_CHAT_ID", 2),
        base64.b64encode(base64.b64encode(base64.b64encode(
            b"GS_TELEGRAM_CHAT_ID"))).decode(),
        "GS&#95;TELEGRAM&#95;CHAT&#95;ID",
    ]
    for key in keys:
        sender, _session = _sender(monkeypatch, tmp_path, {
            "GS_TELEGRAM_BOT_TOKEN": TOKEN, key: MIRROR})
        assert sender.chat_id is None, key
        assert sender.mode == "outbox", key
        sender, _session = _sender(
            monkeypatch, tmp_path, _tg_env(**{key: "666"}))
        assert sender.mode == "live", key
        assert sender.chat_id == OWNER, key


def test_callback_vocab_mutation_names_nobody():
    for data in ("gs:EXECUTE:a1", "gs:exec:a1", "gs:buy:a1",
                 "gs:trade:a1", "gs:execute :a1",
                 "gs: execute:a1", "GS:execute:a1",
                 "gs:execute:a1:extra"):
        with pytest.raises(ValueError):
            parse_callback_data(data)


def test_duplicate_rows_order_flips_fail_closed(
        monkeypatch, tmp_path):
    envs = [
        {**_tg_env(), "gs_telegram_chat_id": "666"},
        {"gs_telegram_chat_id": "666", **_tg_env()},
        _tg_env(GS_TELEGRAM_TOKEN="999:evil", GS_BOT_TOKEN=TOKEN),
        _tg_env(GS_BOT_TOKEN=TOKEN, GS_TELEGRAM_TOKEN="999:evil"),
        _tg_env(TELEGRAM_BOT_TOKEN="999:evil",
                GS_TELEGRAM_TOKEN=TOKEN),
        _tg_env(GS_TELEGRAM_TOKEN=TOKEN,
                TELEGRAM_BOT_TOKEN="999:evil"),
        _tg_env(GS_TELEGRAM_OWNER_ID=OWNER, GS_OWNER_ID=MIRROR),
        _tg_env(GS_OWNER_ID=MIRROR, GS_TELEGRAM_OWNER_ID=OWNER),
        _tg_env(GS_TELEGRAM_OWNER_ID="9" * 100000),
    ]
    for env in envs:
        sender, session = _sender(monkeypatch, tmp_path, env)
        assert sender.mode == "outbox", list(env)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], list(env)


# ------------------------------------------------------- composed

def test_composed_honest_wrapper_env_mirrors_once_no_buttons(
        monkeypatch, tmp_path):
    sender, session = _sender(monkeypatch, tmp_path, _tg_env(
        TELEGRAM_BOT_TOKEN=TOKEN,
        GOLDENSWING_TELEGRAM_CHAT_ID=OWNER,
        GS_TELEGRAM_ADMIN_ID=OWNER,
        GS_TELEGRAM_MIRROR=MIRROR))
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
    assert calls == []


def test_composed_hostile_wrapper_env_arms_nobody(
        monkeypatch, tmp_path):
    sender, session = _sender(monkeypatch, tmp_path, _tg_env(
        OWNER_ID="8858 363750",
        TELEGRAM_CHAT_ID=MIRROR,
        GS_TELEGRAM_BOT_CREDENTIAL="999:evil"))
    assert sender.mode == "outbox"
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert not result.delivered
    assert session.calls == []
