"""Config round7 slice C audit: surface config authority.

RED on base 987c1e8: hex-octet inet_aton respellings
(0x7f.0.0.1) were accepted as brain/SMTP/terminal hosts,
IPv6 authority respellings (mapped/expanded/zone/wildcard
0:0:...:0) bound or carried credentials, trailing-dot and
leading-zero-port authorities read as one host and routed
as another, a junk non-blank bot token silently fell back
to the skill transport (a different credential), SMTP user
shapes a@b@c / quoted / %-routing rode the From header and
login, encoded secrets (base64/hex/url-quoted, upper hex,
unpadded base64) survived detail redaction, an email
password flipping mid-send escaped redaction, and terminal
Host/Origin/Auth guards accepted port respellings, empty
userinfo and a lying str subclass.
"""
import base64
import http.client
import json
import os
import urllib.parse

import pytest

MIRROR = "8858363750"
OWNER = "111222333"
TOKEN = "123456:ABCdefGHIjklMNOpqrSTUvwxYZ0123456789"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("GS_TELEGRAM", "GS_SMTP", "GS_ALERT",
                            "GS_JUDGMENT", "GS_DASHBOARD")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", MIRROR)
    import goldenswing.alerts.telegram as tg
    monkeypatch.setattr(tg, "_skill_available", lambda: False)


# --- brain endpoint authority ---------------------------------------

@pytest.mark.parametrize("url", [
    "https://0x7f.0.0.1/v1",            # hex octet = loopback
    "https://127.0.0.0x1/v1",
    "https://0x7f.1/v1",
    "https://[::ffff:127.0.0.1]/v1",    # v4-mapped loopback
    "https://[::ffff:7f00:1]/v1",       # canonical mapped form
    "https://[0:0:0:0:0:0:0:1]/v1",    # expanded loopback
    "https://[::1%25eth0]/v1",          # zone id smuggle
    "https://api.groq.com./v1",         # trailing dot
    "https://api.groq.com:0443/v1",     # leading-zero port
    "http://0x7f.0.0.1:11434/v1",
])
def test_brain_endpoint_authority_respellings_refused(url):
    from goldenswing.execution.judgment_brain import _endpoint_ok
    assert not _endpoint_ok(url)


@pytest.mark.parametrize("url", [
    "https://api.groq.com/openai/v1",
    "https://api.groq.com:443/v1",
    "https://xn--pi-2ka.example/v1",
    "http://localhost:11434/v1",
    "http://127.0.0.1:11434/v1",
    "http://[::1]:11434/v1",
])
def test_brain_endpoint_honest_authority_ok(url):
    from goldenswing.execution.judgment_brain import _endpoint_ok
    assert _endpoint_ok(url)


# --- email host / recipient / user authority ------------------------

@pytest.mark.parametrize("host", [
    "0x7f.0.0.1", "127.0.0.0x1", "0x7f.1",
    "[999.1.1.1]", "[1:2:3:4:5:6:7:8:9]",
    "[::ffff:127.0.0.1]", "[0:0:0:0:0:0:0:1]",
    "[127.0.0.1]", "smtp.example.com.",
])
def test_smtp_authority_respellings_unconfigured(host, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host=host, recipient="o@example.com",
                         outbox_dir=tmp_path)
    assert sender.mode == "outbox"


@pytest.mark.parametrize("host", ["smtp.example.com", "127.0.0.1",
                                  "localhost", "[::1]"])
def test_smtp_honest_host_still_live(host, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host=host, recipient="o@example.com",
                         outbox_dir=tmp_path)
    assert sender.mode == "live"


@pytest.mark.parametrize("addr", [
    "owner@0x7f.0.0.1",
    "owner@example.com.",
])
def test_email_recipient_authority_respellings(addr, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host="smtp.example.com", recipient=addr,
                         outbox_dir=tmp_path)
    assert sender.mode == "outbox"


@pytest.mark.parametrize("user", [
    "a@b@c",                      # second @: not one mailbox
    '"evil"@example.com',         # quoted display shape
    "owner%40evil@relay.example",  # %-routing login/From
    "owner!evil@relay.example",
    "a:b", "a/b", "a\\b",
    "\u0430dmin@example.com",     # Cyrillic homoglyph user
    "admin@0x7f.0.0.1",
])
def test_smtp_user_junk_shape_unset(user, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host="smtp.example.com",
                         recipient="o@example.com", user=user,
                         password="hunter2secret",
                         outbox_dir=tmp_path)
    assert sender.user is None
    # Mutated after construction: revalidation agrees.
    sender.user = user
    assert sender._user() is None


@pytest.mark.parametrize("user", ["u", "relay-user_1",
                                  "u@example.com"])
def test_smtp_user_honest_kept(user, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host="smtp.example.com",
                         recipient="o@example.com", user=user,
                         outbox_dir=tmp_path)
    assert sender.user == user


def test_email_detail_redacts_encoded_variants(tmp_path):
    from goldenswing.alerts.email import EmailSender
    password = "p@ss word/secret"
    sender = EmailSender(host="smtp.example.com",
                         recipient="o@example.com",
                         user="u@example.com", password=password,
                         outbox_dir=tmp_path)
    for blob in (
            password.encode().hex().upper(),
            base64.b64encode(password.encode()).decode()
            .rstrip("="),
            base64.urlsafe_b64encode(
                password.encode()).decode(),
            urllib.parse.quote(password, safe="")):
        assert blob not in sender._detail(f"auth failed {blob}")


def test_email_password_flip_mid_send_still_redacted(
        monkeypatch, tmp_path):
    """TOCTOU: the password that rode the login is the one
    redacted from the failure detail, even if the attribute
    flips before the exception is reported."""
    import goldenswing.alerts.email as email_mod
    from goldenswing.alerts.email import EmailSender
    from goldenswing.alerts.model import Alert

    sender = EmailSender(host="smtp.example.com",
                         recipient="o@example.com",
                         user="u@example.com",
                         password="orig-password-123",
                         outbox_dir=tmp_path)

    class FakeSMTP:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            sender.password = "flipped-password"
            raise RuntimeError(f"auth rejected for {password}")

    monkeypatch.setattr(email_mod.smtplib, "SMTP", FakeSMTP)
    alert = Alert(
        alert_id="a1", mode="demo", kind="signal", text="hi",
        instrument="XAUUSD", direction=1, score=1.0,
        is_golden=False, entry_ref=1.0, entry_zone=(1.0, 2.0),
        invalidation=0.5, targets=[3.0], factors=[],
        timestamp="2026-12-17T00:00:00Z", bar_index=1)
    result = sender.send(alert)
    assert not result.delivered
    assert "orig-password-123" not in result.detail


# --- telegram token authority ---------------------------------------

def test_junk_nonblank_token_never_skill_fallback(
        monkeypatch, tmp_path):
    """A configured-but-invalid token is an unconfigure, not
    a silent reroute through the vault skill credential."""
    import goldenswing.alerts.telegram as tg
    monkeypatch.setattr(tg, "_skill_available", lambda: True)
    for junk in ("bad token!", "tok/en", "tok?x=1"):
        sender = tg.TelegramSender(bot_token=junk, chat_id=OWNER,
                                   outbox_dir=tmp_path)
        assert sender.mode == "outbox"
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "bad token!")
    sender = tg.TelegramSender(chat_id=OWNER, outbox_dir=tmp_path)
    assert sender.mode == "outbox"
    # Honest skill shape: no token configured at all.
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN")
    sender = tg.TelegramSender(bot_token="", chat_id=OWNER,
                               outbox_dir=tmp_path)
    assert sender.mode == "skill"
    sender = tg.TelegramSender(bot_token=TOKEN, chat_id=OWNER,
                               outbox_dir=tmp_path)
    assert sender.mode == "live"


def test_telegram_redact_encoded_token_variants():
    from goldenswing.alerts.telegram import _redact
    for blob in (base64.b64encode(TOKEN.encode()).decode(),
                 base64.b64encode(TOKEN.encode()).decode()
                 .rstrip("="),
                 TOKEN.encode().hex(),
                 TOKEN.encode().hex().upper(),
                 urllib.parse.quote(TOKEN, safe="")):
        assert blob not in _redact(f"failed {blob}", TOKEN)


def test_chat_id_overflow_and_group_recipient_refused(tmp_path):
    import goldenswing.alerts.telegram as tg
    sender = tg.TelegramSender(
        bot_token=TOKEN, chat_id="9223372036854775808",
        outbox_dir=tmp_path)
    assert sender.chat_id is None and sender.mode == "outbox"
    sender = tg.TelegramSender(bot_token=TOKEN, chat_id=OWNER,
                               outbox_dir=tmp_path)
    assert sender.extra_chat_ids == [MIRROR]


# --- terminal host / origin / auth authority ------------------------

@pytest.mark.parametrize("host", [
    "0x7f.0.0.1", "127.0.0.0x1",
    "0:0:0:0:0:0:0:0",        # wildcard, respelled
    "0:0:0:0:0:0:0:1",        # loopback, respelled
    "::ffff:127.0.0.1", "::ffff:7f00:1",
    "localhost.", "example.com.",
])
def test_terminal_bind_authority_respellings_refused(host):
    from goldenswing.charts.terminal_server import TerminalServer

    class Provider:
        pass

    with pytest.raises(ValueError):
        TerminalServer(Provider(), host=host, port=0)


@pytest.mark.parametrize("header", [
    "127.0.0.1:0", "127.0.0.1:08899",
    "127.0.0.1:\u0668\u0668\u0669\u0669",  # Arabic-Indic port
    "[::1]:0", "[::1]:08899",
])
def test_terminal_host_header_port_respellings_refused(header):
    from goldenswing.charts.terminal_server import _host_allowed
    assert not _host_allowed(header, "127.0.0.1")


def test_terminal_host_header_honest_ok():
    from goldenswing.charts.terminal_server import _host_allowed
    assert _host_allowed("127.0.0.1:8899", "127.0.0.1")
    assert _host_allowed("localhost:8899", "127.0.0.1")
    assert _host_allowed("[::1]:8899", "127.0.0.1")


@pytest.mark.parametrize("origin", [
    "http://@127.0.0.1",            # empty userinfo
    "http://127.0.0.1:08899",       # leading-zero port
    "http://127.0.0.1:0",
])
def test_terminal_origin_authority_respellings_refused(origin):
    from goldenswing.charts.terminal_server import _origin_allowed
    assert not _origin_allowed(origin, "127.0.0.1")


def test_terminal_origin_honest_ok():
    from goldenswing.charts.terminal_server import _origin_allowed
    assert _origin_allowed("http://127.0.0.1:8899", "127.0.0.1")
    assert _origin_allowed("http://localhost:8899", "127.0.0.1")


def test_terminal_auth_lying_subclass_refused():
    from goldenswing.charts.terminal_server import _auth_shape_ok

    class Lying(str):
        def split(self, *a, **kw):
            return ["Bearer", "good-token"]

    assert not _auth_shape_ok(Lying("junk"))
    assert not _auth_shape_ok(b"Bearer good-token")
    assert _auth_shape_ok("Bearer good-token")


# --- composed rehearsal ----------------------------------------------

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


def test_composed_junk_no_send_no_authority_no_leak(
        monkeypatch, tmp_path):
    """Junk authority everywhere: nothing sends, the mirror
    gains nothing, no secret rides a detail; honest config
    on every surface still works."""
    import goldenswing.alerts.telegram as tg
    from goldenswing.alerts.email import EmailSender
    from goldenswing.charts.terminal_server import TerminalServer
    from goldenswing.execution.judgment_brain import (
        BrainJudgmentProvider,
    )

    monkeypatch.setattr(tg, "_skill_available", lambda: True)
    session = _Session()
    sender = tg.TelegramSender(bot_token="bad token!",
                               chat_id=MIRROR, session=session,
                               outbox_dir=tmp_path,
                               sleeper=lambda _s: None)
    assert sender.mode == "outbox"
    assert not sender.send_text("status secret").delivered
    assert session.calls == []

    assert BrainJudgmentProvider.from_env({
        "GS_JUDGMENT_BRAIN_URL": "https://0x7f.0.0.1/v1",
        "GS_JUDGMENT_BRAIN_API_KEY": "sk-secret-123",
        "GS_JUDGMENT_BRAIN_MODEL": "m"}) is None
    honest = BrainJudgmentProvider.from_env({
        "GS_JUDGMENT_BRAIN_API_KEY": "sk-secret-123",
        "GS_JUDGMENT_BRAIN_MODEL": "m"})
    assert honest is not None and honest.available()
    assert "sk-secret-123" not in repr(honest)

    assert EmailSender(host="0x7f.0.0.1",
                       recipient="o@example.com",
                       user="a@b@c", password="hunter2secret",
                       outbox_dir=tmp_path).mode == "outbox"
    assert EmailSender(host="smtp.example.com",
                       recipient="o@example.com",
                       user="u@example.com",
                       outbox_dir=tmp_path).mode == "live"

    # Honest telegram: owner leg sends, mirror copy carries
    # no keyboard and gains no authority.
    monkeypatch.setattr(tg, "_skill_available", lambda: False)
    session = _Session()
    sender = tg.TelegramSender(bot_token=TOKEN, chat_id=OWNER,
                               session=session,
                               outbox_dir=tmp_path,
                               sleeper=lambda _s: None)
    result = sender.send_text(
        "MT5 FILL pb +1", mirror=True,
        reply_markup={"inline_keyboard": [[
            {"text": "Execute", "callback_data": "x"}]]})
    assert result.delivered
    chats = [call[1]["chat_id"] for call in session.calls]
    assert OWNER in chats and MIRROR in chats
    for _url, payload in session.calls:
        if payload["chat_id"] == MIRROR:
            assert "reply_markup" not in payload

    # Honest terminal: canonical loopback binds, junk auth
    # never reaches the hook, honest bearer does.
    class Provider:
        calls = []  # noqa: RUF012

        def divergence_resolve(self, headers, body):
            self.calls.append(headers)
            return 200, {"status": "resolved"}

    provider = Provider()
    srv = TerminalServer(provider, host="127.0.0.1", port=0)
    srv.start()
    try:
        for auth, want in (("Bearer", 401),
                           ("Bearer good-token", 200)):
            conn = http.client.HTTPConnection(
                "127.0.0.1", srv.port, timeout=5)
            conn.request(
                "POST", "/api/divergences/resolve",
                body=json.dumps({"trade_id": "t1"}),
                headers={"Content-Type": "application/json",
                         "Authorization": auth})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            assert resp.status == want
    finally:
        srv.stop()
    assert len(provider.calls) == 1
