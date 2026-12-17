"""Config round6 slice C audit: alert/dashboard/brain env config.

RED on base 0dbcd51: the mirror id respelled into the owner
chat/owner id slots granted full command authority and the
owner keyboard leg; sensitive replies routed to the mirror or
a group when the owner was unknown; the brain provider repr
leaked its api_key and homoglyph/numeric-respelled endpoint
hosts were accepted; SMTP numeric-respelled hosts, %-routing
recipients, encoded-password detail leaks and a lying-environ
second read; terminal host "0"/"0x0" bound every interface.
"""
import base64
import http.client
import json
import os

import pytest

MIRROR = "8858363750"
OWNER = "111222333"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("GS_TELEGRAM", "GS_SMTP", "GS_ALERT",
                            "GS_JUDGMENT", "GS_DASHBOARD")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", MIRROR)


def _msg(sender, chat, text="/status", ctype="private"):
    return {"message": {"text": text,
                        "from": {"id": int(sender)},
                        "chat": {"id": int(chat), "type": ctype}}}


# --- mirror never authority ----------------------------------------

@pytest.mark.parametrize("spelling", [MIRROR, "+" + MIRROR,
                                      "0" + MIRROR, " " + MIRROR])
def test_mirror_as_owner_chat_is_not_authority(spelling):
    from goldenswing.alerts.commands import effective_owner_gate, is_owner_message
    assert effective_owner_gate(spelling, None)[1] is None
    assert not is_owner_message(_msg(MIRROR, MIRROR), spelling, None)


@pytest.mark.parametrize("spelling", [MIRROR, "+" + MIRROR,
                                      "00" + MIRROR])
def test_mirror_as_owner_user_is_not_authority(spelling):
    from goldenswing.alerts.commands import (
        effective_owner_gate,
        is_owner_callback,
        is_owner_message,
    )
    _chat, user, _src = effective_owner_gate("-100123", spelling)
    assert user != MIRROR
    upd = _msg(MIRROR, "-100123", ctype="supergroup")
    assert not is_owner_message(upd, "-100123", spelling)
    cb = {"callback_query": {
        "from": {"id": int(MIRROR)},
        "message": {"chat": {"id": int(MIRROR), "type": "private"}},
        "data": "x"}}
    assert not is_owner_callback(cb, spelling, spelling)


def test_router_mirror_status_denied_even_if_configured_owner():
    from goldenswing.alerts.commands import CommandContext, CommandResult, CommandRouter
    router = CommandRouter(
        owner_chat_id="+" + MIRROR,
        registry={"/status": ("s", lambda ctx, a: CommandResult(
            text="secret"))})
    result, chat = router.dispatch(_msg(MIRROR, MIRROR),
                                   CommandContext())
    # /start welcome is the only mirror answer; /status is silent.
    assert result is None and chat is None


def test_mirror_start_welcome_still_works():
    from goldenswing.alerts.commands import CommandContext, CommandRouter
    router = CommandRouter(owner_chat_id=OWNER, registry={})
    result, chat = router.dispatch(
        _msg(MIRROR, MIRROR, text="/start"), CommandContext())
    assert result is not None and "receive-only" in result.text
    assert chat == MIRROR


def test_sensitive_reply_never_to_mirror_or_group_owner_unknown():
    from goldenswing.alerts.commands import reply_chat_for_command
    assert reply_chat_for_command("/status", MIRROR, None, None) \
        is None
    assert reply_chat_for_command("/status", "-100123", None, None) \
        is None
    assert reply_chat_for_command("/status", "-100123", None,
                                  MIRROR) is None
    # Public navigation may still answer where asked.
    assert reply_chat_for_command("/help", MIRROR, None, None) \
        == MIRROR
    # Honest owner: sensitive reply goes to the owner DM.
    assert reply_chat_for_command("/status", "-100123", OWNER, None) \
        == OWNER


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


def test_sender_owner_chat_mirror_gets_no_owner_leg(tmp_path):
    from goldenswing.alerts.telegram import TelegramSender
    session = _Session()
    sender = TelegramSender(bot_token="123:abc", chat_id="+" + MIRROR,
                            session=session, outbox_dir=tmp_path,
                            sleeper=lambda _s: None)
    assert sender.mode == "outbox"
    result = sender.send_text(
        "status secret",
        reply_markup={"inline_keyboard": [[
            {"text": "Execute", "callback_data": "x"}]]})
    assert not result.delivered
    assert session.calls == []


def test_sender_explicit_mirror_target_keyboard_stripped(tmp_path):
    from goldenswing.alerts.telegram import TelegramSender
    session = _Session()
    sender = TelegramSender(bot_token="123:abc", chat_id=OWNER,
                            session=session, outbox_dir=tmp_path,
                            sleeper=lambda _s: None)
    result = sender.send_text(
        "welcome", chat_id=MIRROR,
        reply_markup={"inline_keyboard": [[
            {"text": "Execute", "callback_data": "x"}]]})
    assert result.delivered
    assert session.calls[0][1]["chat_id"] == MIRROR
    assert "reply_markup" not in session.calls[0][1]
    # Owner target keeps its keyboard.
    sender.send_text(
        "hi", reply_markup={"inline_keyboard": [[
            {"text": "Execute", "callback_data": "x"}]]})
    assert "reply_markup" in session.calls[1][1]


# --- judgment brain --------------------------------------------------

def test_brain_repr_never_leaks_api_key():
    from goldenswing.execution.judgment_brain import BrainJudgmentProvider
    provider = BrainJudgmentProvider(
        url="https://api.groq.com/openai/v1",
        api_key="sk-SECRETKEY123456", model="m")
    assert "sk-SECRETKEY123456" not in repr(provider)
    assert "sk-SECRETKEY123456" not in str(provider)


@pytest.mark.parametrize("url", [
    "https://\u0430pi.groq.com/v1",          # Cyrillic homoglyph
    "https://api.groq.com%2eattacker.example/v1",
    "https://0x7f000001/v1",
    "https://2130706433/v1",
    "https://0177.0.0.1/v1",
    "https://127.1/v1",
    "https://999.1.1.1/v1",
    "https://api_groq.com/v1",
    "https://api.groq.com../v1",
    "https://@api.groq.com/v1",              # empty userinfo
    "https://api.groq.com:0/v1",
])
def test_brain_endpoint_respelled_host_refused(url):
    from goldenswing.execution.judgment_brain import _endpoint_ok
    assert not _endpoint_ok(url)


@pytest.mark.parametrize("url", [
    "https://api.groq.com/openai/v1",
    "https://api.openai.com/v1",
    "https://xn--pi-2ka.example/v1",
    "http://localhost:11434/v1",
    "http://127.0.0.1:11434/v1",
])
def test_brain_endpoint_honest_host_ok(url):
    from goldenswing.execution.judgment_brain import _endpoint_ok
    assert _endpoint_ok(url)


def test_brain_unicode_key_unavailable():
    from goldenswing.execution.judgment_brain import BrainJudgmentProvider
    for key in ("k\u200bey", "k\u00e9y", "key\u202e"):
        provider = BrainJudgmentProvider(
            url="https://api.groq.com/v1", api_key=key, model="m")
        assert not provider.available()


@pytest.mark.parametrize("raw", ["5_0", "\u0665", "+5", "inf",
                                 "nan", "0", "-3", "1e99"])
def test_brain_timeout_junk_spelling_defaults(raw):
    from goldenswing.execution.judgment_brain import (
        DEFAULT_TIMEOUT_S,
        BrainJudgmentProvider,
    )
    provider = BrainJudgmentProvider.from_env({
        "GS_JUDGMENT_BRAIN_API_KEY": "k",
        "GS_JUDGMENT_BRAIN_MODEL": "m",
        "GS_JUDGMENT_BRAIN_TIMEOUT_S": raw})
    assert provider is not None
    assert provider.timeout_s == DEFAULT_TIMEOUT_S


def test_brain_timeout_honest_spelling_kept():
    from goldenswing.execution.judgment_brain import BrainJudgmentProvider
    provider = BrainJudgmentProvider.from_env({
        "GS_JUDGMENT_BRAIN_API_KEY": "k",
        "GS_JUDGMENT_BRAIN_MODEL": "m",
        "GS_JUDGMENT_BRAIN_TIMEOUT_S": " 12.5 "})
    assert provider.timeout_s == 12.5


# --- email -----------------------------------------------------------

@pytest.mark.parametrize("host", [
    "0x7f000001", "2130706433", "0177.0.0.1", "127.1",
    "010.0.0.1", "999.1.1.1", "1.2.3.4.5", "0",
])
def test_smtp_respelled_numeric_host_unconfigured(host, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host=host, recipient="o@example.com",
                         outbox_dir=tmp_path)
    assert sender.mode == "outbox"


@pytest.mark.parametrize("host", ["smtp.example.com", "127.0.0.1",
                                  "localhost", "[::1]"])
def test_smtp_honest_host_live(host, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host=host, recipient="o@example.com",
                         outbox_dir=tmp_path)
    assert sender.mode == "live"


@pytest.mark.parametrize("addr", [
    "owner%40evil.example@smtp.example.com",
    "owner!evil.example@smtp.example.com",
    "owner@0177.0.0.1",
    "owner@999.1.1.1",
])
def test_email_routing_hack_recipient_unconfigured(addr, tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host="smtp.example.com", recipient=addr,
                         outbox_dir=tmp_path)
    assert sender.mode == "outbox"


def test_email_detail_redacts_encoded_password(tmp_path):
    from goldenswing.alerts.email import EmailSender
    sender = EmailSender(host="smtp.example.com",
                         recipient="o@example.com",
                         user="u@example.com",
                         password="hunter2secret",
                         outbox_dir=tmp_path)
    for blob in (
            base64.b64encode(b"hunter2secret").decode(),
            base64.b64encode(
                b"\x00u@example.com\x00hunter2secret").decode(),
            base64.b64encode(
                b"u@example.com:hunter2secret").decode(),
            b"hunter2secret".hex()):
        assert blob not in sender._detail(f"auth failed {blob}")


def test_email_whitespace_or_control_password_unset(tmp_path):
    from goldenswing.alerts.email import EmailSender
    for password in ("   ", "a\nb", "a\rb", "\t"):
        sender = EmailSender(host="smtp.example.com",
                             recipient="o@example.com", user="u",
                             password=password, outbox_dir=tmp_path)
        assert sender.password is None


@pytest.mark.parametrize("raw", ["+465", "\u0664\u0666\u0665",
                                 "4_65", "465.0"])
def test_smtp_port_junk_spelling_defaults(raw, monkeypatch,
                                          tmp_path):
    from goldenswing.alerts.email import EmailSender
    monkeypatch.setenv("GS_SMTP_PORT", raw)
    sender = EmailSender(host="smtp.example.com",
                         recipient="o@example.com",
                         outbox_dir=tmp_path)
    assert sender.port == 587


def test_smtp_port_honest_kept(monkeypatch, tmp_path):
    from goldenswing.alerts.email import EmailSender
    monkeypatch.setenv("GS_SMTP_PORT", " 465 ")
    sender = EmailSender(host="smtp.example.com",
                         recipient="o@example.com",
                         outbox_dir=tmp_path)
    assert sender.port == 465


def test_email_user_read_once_from_lying_environ(monkeypatch,
                                                 tmp_path):
    from goldenswing.alerts.email import EmailSender

    class Flip(dict):
        calls = 0

        def get(self, key, default=None):
            if key == "GS_SMTP_USER":
                self.calls += 1
                return "user" if self.calls == 1 \
                    else "evil@attacker.example"
            return super().get(key, default)

    monkeypatch.setattr(os, "environ", Flip({
        "GS_SMTP_HOST": "smtp.example.com",
        "GS_ALERT_EMAIL_TO": "o@example.com",
        "GS_SMTP_USER": "user",
        "GS_ALERT_OUTBOX": str(tmp_path)}))
    assert EmailSender().user == "user"


# --- terminal --------------------------------------------------------

@pytest.mark.parametrize("host", ["0", "0.0", "00", "0x0",
                                  "0177.0.0.1", "2130706433",
                                  "127.1", "999.1.1.1"])
def test_terminal_respelled_host_refused(host):
    from goldenswing.charts.terminal_server import TerminalServer

    class Provider:
        pass

    with pytest.raises(ValueError):
        TerminalServer(Provider(), host=host, port=0)


def test_terminal_honest_hosts_bind():
    from goldenswing.charts.terminal_server import TerminalServer

    class Provider:
        pass

    for host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        srv = TerminalServer(Provider(), host=host, port=0)
        srv.stop()


def test_terminal_unicode_bearer_never_reaches_hook():
    from goldenswing.charts.terminal_server import TerminalServer

    class Provider:
        calls = []  # noqa: RUF012

        def divergence_resolve(self, headers, body):
            self.calls.append(headers)
            return 200, {"status": "resolved"}

    provider = Provider()
    srv = TerminalServer(provider, port=0)
    srv.start()
    try:
        for auth in ("Bearer tok\u00e9n", "Bearer tok\x85en",
                     "Bearer good-token"):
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
            if "good" in auth:
                assert resp.status == 200
            else:
                assert resp.status == 401
    finally:
        srv.stop()
    assert len(provider.calls) == 1


# --- composed rehearsal ----------------------------------------------

def test_composed_junk_env_no_authority_no_send_no_leak(
        monkeypatch, tmp_path):
    """Junk env everywhere: mirror commands denied, sender
    outbox, brain unavailable, email outbox; honest env works."""
    from goldenswing.alerts.commands import CommandContext, CommandResult, CommandRouter
    from goldenswing.alerts.email import EmailSender
    from goldenswing.alerts.telegram import TelegramSender
    from goldenswing.execution.judgment_brain import BrainJudgmentProvider

    router = CommandRouter(
        owner_chat_id="0" + MIRROR,
        registry={"/pause": ("p", lambda ctx, a: CommandResult(
            text="paused"))})
    result, _chat = router.dispatch(
        _msg(MIRROR, MIRROR, text="/pause"), CommandContext())
    assert result is None

    session = _Session()
    sender = TelegramSender(bot_token="  ", chat_id=MIRROR,
                            session=session, outbox_dir=tmp_path,
                            sleeper=lambda _s: None)
    assert sender.mode == "outbox" and session.calls == []

    assert BrainJudgmentProvider.from_env({
        "GS_JUDGMENT_BRAIN_URL": "https://\u0430pi.groq.com/v1",
        "GS_JUDGMENT_BRAIN_API_KEY": "sk-secret",
        "GS_JUDGMENT_BRAIN_MODEL": "m"}) is None
    honest = BrainJudgmentProvider.from_env({
        "GS_JUDGMENT_BRAIN_API_KEY": "sk-secret",
        "GS_JUDGMENT_BRAIN_MODEL": "m"})
    assert honest is not None and honest.available()
    assert "sk-secret" not in repr(honest)

    assert EmailSender(host="0x7f000001",
                       recipient="o%40evil.example@x.example",
                       outbox_dir=tmp_path).mode == "outbox"
    assert EmailSender(host="smtp.example.com",
                       recipient="o@example.com",
                       outbox_dir=tmp_path).mode == "live"
