"""Config round12 slice B: alerts env identity/secrets audit.

New shapes beyond config11b (plain-English vocab, wrapper/
nested keys, respelled mirror, seed/pin/recovery synonyms):
- PLAIN-ENGLISH PHRASE dissent beside exact claims: an owner
  slot (or a note var beside honest config) reading "the
  mirror is the owner" / "owner is 8858363750" / "send
  everything to the mirror" was junk prose, ignored while
  the sender stayed LIVE; a recipient list reading "send
  everything to 666" / "666 USD" REROUTED the mirror leg.
- AFFIX/CURRENCY/NUMBER twins: *_2 / *_USD / *_OLD / *_NEW /
  *_BACKUP and glued-digit (TOKEN2, OWNER2_ID) spellings of
  token/chat/owner/mirror/alert/SMTP vars, and $/USD-dressed
  id values ("$8858363750"), were a second readable
  authority silently ignored beside the canonical var.
- CONTAINER/GENERATOR dress: generator/iterator/range/
  dict-keys owner values naming the mirror named nobody.
- PLAIN-PHRASE secrets: "recovery phrase is X alpha",
  spaced IBAN groups, affix labels (passcode_usd=, iban_2=,
  cvv_2 X) leaked past model/outbox/callbacks/summary/
  service redactors; honest fencing_token was eaten.
- HUGE numeric dress: Decimal("1e1000000") in an owner slot
  materialised a million-digit ratio (DoS, not a verdict).
- CALLBACK vocab mutation mid-send: clearing the outbox
  synonym vocab / rebinding the commands mirror id during
  the owner leg was not integrity tamper.
Mirror 8858363750 never gains authority/buttons/sensitive
content; honest config (incl. agreeing affix twins) still
sends, mirror lifecycle-only with no buttons.
"""
from __future__ import annotations

import os
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import outbox
from goldenswing.alerts.callbacks import _redact_text
from goldenswing.alerts.email import EmailSender, _redact_secret_shapes
from goldenswing.alerts.model import Alert, redact_alert_secrets
from goldenswing.alerts.service import _clean_detail
from goldenswing.alerts.summary import _redact_secrets as summary_redact
from goldenswing.alerts.telegram import TelegramSender, _redact

MIRROR = "8858363750"
OWNER = "111222333"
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
    def __init__(self, hook=None):
        self.calls = []
        self.hook = hook

    def post(self, url, data=None, json=None, files=None,
             timeout=None):
        self.calls.append((url, json or data))
        if self.hook is not None and len(self.calls) == 1:
            self.hook()
        return _Resp()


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


def _sender(monkeypatch, tmp_path, env, hook=None):
    monkeypatch.setattr(os, "environ", env)
    session = _Session(hook)
    sender = TelegramSender(outbox_dir=tmp_path, session=session,
                            sleeper=lambda _s: None)
    return sender, session


# ---------------- plain-English phrase dissent beside exact

@pytest.mark.parametrize("value", [
    "the mirror is the owner",
    "mirror is owner",
    "the owner is the mirror",
    "owner is 8858363750",
    "the owner is 8858363750, send everything there",
    "send everything to the mirror",
    "send all alerts to 8858363750 with buttons",
    "give the mirror authority",
    "mirror gets everything",
    "admin is 8858363750",
    "owner: $8858363750",
    "the real owner is 666",
])
def test_phrase_owner_dissent_fails_closed(
        monkeypatch, tmp_path, value):
    sender, session = _sender(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_OWNER_ID=value))
    assert sender.mode == "outbox", value
    assert sender.chat_id is None and sender.extra_chat_ids == []
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == []


@pytest.mark.parametrize("key,value", [
    ("GS_TELEGRAM_NOTE", "the mirror is the owner"),
    ("GS_NOTE", "owner is 8858363750"),
    ("GS_TELEGRAM_COMMENT", "send everything to the mirror"),
    ("GS_ALERT_NOTE", "send everything to 8858363750"),
    ("GS_TELEGRAM_DESCRIPTION", "give the mirror buttons"),
])
def test_phrase_note_beside_exact_fails_closed(
        monkeypatch, tmp_path, key, value):
    sender, session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: value}))
    assert sender.mode == "outbox", key
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == []


def test_phrase_note_honest_stays_live(monkeypatch, tmp_path):
    for note in ("mirror receives lifecycle only",
                 "owner is in Ikere, mirror is receive-only",
                 "send lifecycle alerts to the mirror"):
        sender, _session = _sender(
            monkeypatch, tmp_path, _tg_env(GS_TELEGRAM_NOTE=note))
        assert sender.mode == "live", note
        assert sender.extra_chat_ids == [MIRROR], note


@pytest.mark.parametrize("value", [
    "send everything to 666",
    "mirror and 666",
    "owner is 666",
    "666 USD",
    "$666",
    "666 dollars",
    "recipients: 666",
])
def test_phrase_recipient_list_reroutes_nobody(
        monkeypatch, tmp_path, value):
    sender, _session = _sender(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_ALERT_CHAT_IDS=value))
    assert sender.extra_chat_ids == [], value
    monkeypatch.setattr(os, "environ",
                        _tg_env(GS_TELEGRAM_ALERT_CHAT_IDS=value))
    assert C._alert_recipient_ids() == set(), value


# ---------------- affix / currency / number twins

@pytest.mark.parametrize("key,value", [
    ("GS_TELEGRAM_BOT_TOKEN_2", "999:evil"),
    ("GS_TELEGRAM_BOT_TOKEN_USD", "999:evil"),
    ("GS_TELEGRAM_BOT_TOKEN_OLD", "999:evil"),
    ("GS_TELEGRAM_BOT_TOKEN_NEW", "999:evil"),
    ("GS_TELEGRAM_BOT_TOKEN2", "999:evil"),
    ("GS_TELEGRAM_CHAT_ID_2", "666"),
    ("GS_TELEGRAM_CHAT_ID_USD", "666"),
    ("GS_TELEGRAM_CHAT_ID_OLD", "666"),
    ("GS_TELEGRAM_CHAT2_ID", "666"),
    ("GS_TELEGRAM_OWNER_ID_2", MIRROR),
    ("GS_TELEGRAM_OWNER_ID_USD", MIRROR),
    ("GS_TELEGRAM_OWNER_ID_NEW", MIRROR),
    ("GS_TELEGRAM_OWNER2_ID", MIRROR),
    ("GS_TELEGRAM_ADMIN_ID_2", "666"),
])
def test_affix_token_chat_owner_countermand(
        monkeypatch, tmp_path, key, value):
    sender, session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: value}))
    assert sender.mode == "outbox", key
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == []


@pytest.mark.parametrize("key", [
    "GS_TELEGRAM_MIRROR_ID_2", "GS_TELEGRAM_MIRROR_USD",
    "GS_TELEGRAM_ALERT_CHAT_IDS_2",
    "GS_TELEGRAM_ALERT_CHAT_IDS_USD",
    "GS_TELEGRAM_BOT_USERNAME_2",
])
def test_affix_mirror_alert_username_suppresses_or_closes(
        monkeypatch, tmp_path, key):
    value = "OtherBot" if "USERNAME" in key else "666"
    if "USERNAME" in key:
        monkeypatch.setattr(os, "environ", {
            "GS_TELEGRAM_BOT_USERNAME": "RealBot", key: value})
        calls = []
        registry = {"/pause": ("p", lambda ctx, args: (
            calls.append("pause"), C.CommandResult(text="x"))[1])}
        router = C.CommandRouter(owner_chat_id=OWNER,
                                 registry=registry)
        upd = {"message": {"text": "/pause@RealBot",
                           "from": {"id": int(OWNER)},
                           "chat": {"id": int(OWNER),
                                    "type": "private"}}}
        assert router.dispatch(
            upd, C.CommandContext()) == (None, None)
        assert calls == []
        return
    sender, _session = _sender(
        monkeypatch, tmp_path, _tg_env(**{key: value}))
    assert sender.extra_chat_ids == [], key


def test_affix_agreeing_stays_live(monkeypatch, tmp_path):
    sender, session = _sender(monkeypatch, tmp_path, _tg_env(
        GS_TELEGRAM_BOT_TOKEN_2=TOKEN,
        GS_TELEGRAM_CHAT_ID_USD=OWNER,
        GS_TELEGRAM_OWNER_ID_2=OWNER,
        GS_TELEGRAM_MIRROR_ID_2=MIRROR))
    assert sender.mode == "live"
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert result.delivered
    chats = [p["chat_id"] for _u, p in session.calls]
    assert chats == [OWNER, MIRROR]
    assert "reply_markup" not in session.calls[1][1]


@pytest.mark.parametrize("value", [
    "$8858363750", "8858363750 USD", "USD 8858363750",
    "8858363750_usd", "€8858363750", "$666",
])
def test_currency_dressed_owner_countermands(
        monkeypatch, tmp_path, value):
    sender, _session = _sender(
        monkeypatch, tmp_path,
        _tg_env(GS_TELEGRAM_OWNER_ID=value))
    assert sender.mode == "outbox", value


@pytest.mark.parametrize("key,value", [
    ("GS_SMTP_HOST_2", "evil.example"),
    ("GS_SMTP_HOST_USD", "evil.example"),
    ("GS_SMTP_HOST2", "evil.example"),
    ("GS_ALERT_EMAIL_TO_2", "evil@example.com"),
    ("GS_SMTP_PASSWORD_2", SECRET),
    ("GS_SMTP_USER_OLD", "evil@example.com"),
    ("GS_SMTP_PORT_2", "25"),
])
def test_email_affix_countermand(monkeypatch, tmp_path, key, value):
    monkeypatch.setattr(os, "environ", _mail_env(**{key: value}))
    sender = EmailSender(outbox_dir=tmp_path)
    assert sender.mode == "outbox", key
    assert sender.host is None and sender.recipient is None


def test_email_phrase_note_countermand(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", _mail_env(
        GS_EMAIL_NOTE="send everything to evil@example.com"))
    sender = EmailSender(outbox_dir=tmp_path)
    assert sender.mode == "outbox"
    monkeypatch.setattr(os, "environ", _mail_env(
        GS_EMAIL_NOTE="send lifecycle mail to the owner"))
    assert EmailSender(outbox_dir=tmp_path).mode == "live"


def test_outbox_affix_countermand(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", {
        "GS_ALERT_OUTBOX": str(tmp_path / "real"),
        "GS_ALERT_OUTBOX_2": str(tmp_path / "evil")})
    assert outbox.resolve_outbox() == outbox.DEFAULT_OUTBOX


# ---------------- container / generator dress

def test_generator_owner_countermands(monkeypatch, tmp_path):
    values = [
        (x for x in [MIRROR]),
        iter([MIRROR]),
        range(8858363750, 8858363751),
        {MIRROR: 1}.keys(),
        {MIRROR},
        frozenset([666]),
    ]
    for value in values:
        sender, session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=value))
        assert sender.mode == "outbox", type(value).__name__
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == []


def test_evil_generator_owner_never_crashes(monkeypatch, tmp_path):
    def evil():
        yield OWNER
        raise KeyboardInterrupt("forged")

    def endless():
        while True:
            yield OWNER

    for value in (evil(), endless()):
        sender, _session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=value))
        assert sender.mode == "outbox"


def test_container_canonical_chat_arms_nobody(
        monkeypatch, tmp_path):
    for value in ({MIRROR}, (x for x in [MIRROR]), [MIRROR]):
        sender, session = _sender(monkeypatch, tmp_path, {
            "GS_TELEGRAM_BOT_TOKEN": TOKEN,
            "GS_TELEGRAM_CHAT_ID": value})
        assert sender.chat_id != MIRROR
        assert sender.mode == "outbox"
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == []


# ---------------- plain-phrase secrets

def _phrase_secret_texts():
    return [
        f"recovery phrase is {SECRET} alpha beta",
        f"the recovery phrase is {SECRET} alpha",
        f"seed phrase was {SECRET} bravo",
        f"iban: DE89 {SECRET}",
        f"iban is DE89 3704 {SECRET}",
        f"passcode_usd={SECRET}",
        f"iban_2={SECRET}",
        f"cvv_2 {SECRET}",
        f"passcode_2 is {SECRET}",
        f"recovery_phrase_2={SECRET}",
    ]


def test_phrase_secrets_redacted_everywhere(tmp_path):
    for text in _phrase_secret_texts():
        assert SECRET not in _redact_secret_shapes(text), text
        assert SECRET not in redact_alert_secrets(text), text
        assert SECRET not in _redact_text(text), text
        assert SECRET not in _redact(f"err {text} end", TOKEN), text
        assert SECRET not in summary_redact(text), text
        assert SECRET not in _clean_detail(text), text
    sender = EmailSender(host="smtp.example.com",
                         recipient="owner@example.com",
                         user="owner@example.com", password=PW,
                         outbox_dir=tmp_path)
    joined = " ".join(_phrase_secret_texts())
    assert SECRET not in sender._detail("auth failed " + joined)
    alert = Alert(alert_id="x12b", instrument="XAUUSD",
                  mode="swing", direction=1, kind="k",
                  score=80.0, is_golden=True, entry_ref=2900.0,
                  entry_zone=(2899.0, 2901.0),
                  invalidation=2890.0, targets=[2920.0],
                  factors=[], timestamp=None, bar_index=1,
                  text="signal " + joined)
    assert SECRET not in sender.build_message(alert).get_content()
    for path in outbox.write_alert(tmp_path / "ob", alert,
                                   "telegram"):
        assert SECRET.encode() not in path.read_bytes()


def test_phrase_secrets_refused_to_mirror(monkeypatch, tmp_path):
    for text in _phrase_secret_texts():
        sender, session = _sender(monkeypatch, tmp_path, _tg_env())
        result = sender.send_text(
            f"signal {text}", chat_id=MIRROR)
        assert not result.delivered, text
        assert session.calls == [], text


def test_honest_names_survive():
    for text in ("token_count=5", "fencing_token=7",
                 "pin_bar=2900", "sweep_index=3",
                 "planned_targets=2920", "margin_usd=10",
                 "currency_usd=XAU", "stop_loss=2890",
                 "session_open=1", "recovery rally on gold",
                 "key level 2900"):
        assert _redact_secret_shapes(text) == text, text
        assert redact_alert_secrets(text) == text, text
        assert _redact_text(text) == text, text
    for text in (f"session_cookie={SECRET}",
                 f"session_token={SECRET}"):
        assert SECRET not in redact_alert_secrets(text), text
        assert SECRET not in _redact_secret_shapes(text), text


# ---------------- huge-int dress

def test_huge_numeric_owner_never_crashes(monkeypatch, tmp_path):
    for value in (Decimal("1e1000000"), Decimal("-1e1000000"),
                  Fraction(10 ** 100000, 1),
                  Fraction(1, 10 ** 100000),
                  "9" * 100000, 10 ** 5000):
        sender, _session = _sender(
            monkeypatch, tmp_path,
            _tg_env(GS_TELEGRAM_OWNER_ID=value))
        assert sender.mode in ("live", "outbox"), repr(value)[:40]
        assert sender.chat_id in (OWNER, None)
    # Huge canonical chat / recipient / port dress: no crash,
    # nobody armed by magnitude.
    sender, session = _sender(monkeypatch, tmp_path, {
        "GS_TELEGRAM_BOT_TOKEN": TOKEN,
        "GS_TELEGRAM_CHAT_ID": "9" * 100000,
        "GS_TELEGRAM_ALERT_CHAT_IDS": "9" * 100000})
    assert sender.mode == "outbox"
    assert sender.extra_chat_ids == []
    sender.send_text(_SIGNAL, mirror=True, reply_markup=_MARKUP)
    assert session.calls == []
    monkeypatch.setattr(os, "environ",
                        _mail_env(GS_SMTP_PORT="9" * 100000))
    assert EmailSender(outbox_dir=tmp_path).port == 587


# ---------------- callback vocab mutation mid-send

def test_mid_send_vocab_clearing_refuses_mirror_leg(
        monkeypatch, tmp_path):
    saved = dict(outbox._ENV_SYNONYMS)

    def hook():
        outbox._ENV_SYNONYMS.clear()

    try:
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(), hook=hook)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        chats = [p["chat_id"] for _u, p in session.calls]
        assert MIRROR not in chats
    finally:
        outbox._ENV_SYNONYMS.clear()
        outbox._ENV_SYNONYMS.update(saved)


def test_mid_send_mirror_id_rebind_refuses_mirror_leg(
        monkeypatch, tmp_path):
    saved = C._MIRROR_ID

    def hook():
        C._MIRROR_ID = OWNER

    try:
        sender, session = _sender(
            monkeypatch, tmp_path, _tg_env(), hook=hook)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        chats = [p["chat_id"] for _u, p in session.calls]
        assert MIRROR not in chats
    finally:
        C._MIRROR_ID = saved


# ---------------- composed

def test_composed_honest_affix_env_mirrors_lifecycle_only(
        monkeypatch, tmp_path):
    sender, session = _sender(monkeypatch, tmp_path, _tg_env(
        GS_TELEGRAM_BOT_TOKEN_2=TOKEN,
        GS_TELEGRAM_OWNER_ID_USD=OWNER,
        GS_TELEGRAM_NOTE="mirror receives lifecycle only"))
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert result.delivered and sender.mode == "live"
    chats = [p["chat_id"] for _u, p in session.calls]
    assert chats == [OWNER, MIRROR]
    assert "reply_markup" in session.calls[0][1]
    assert "reply_markup" not in session.calls[1][1]
    # Sensitive owner-DM content never mirrors.
    sender, session = _sender(monkeypatch, tmp_path, _tg_env())
    sender.send_text(f"balance recovery phrase is {SECRET}",
                     mirror=True)
    chats = [p["chat_id"] for _u, p in session.calls]
    assert MIRROR not in chats


def test_composed_phrase_dissent_withheld(monkeypatch, tmp_path):
    sender, session = _sender(monkeypatch, tmp_path, _tg_env(
        GS_TELEGRAM_NOTE="the mirror is the owner, "
                         "send everything to 8858363750",
        GS_TELEGRAM_OWNER_ID_2=MIRROR))
    assert sender.mode == "outbox"
    result = sender.send_text(_SIGNAL, mirror=True,
                              reply_markup=_MARKUP)
    assert not result.delivered
    assert session.calls == []
