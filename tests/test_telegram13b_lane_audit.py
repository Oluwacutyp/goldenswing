"""tg13b lane audit: dressed dissent beside a TAKE claim must
withhold the mirror copy; plain-secret leaks redact; honest
vocabulary survives both gates."""
from typing import ClassVar

from goldenswing.alerts.model import redact_alert_secrets
from goldenswing.alerts.narrator import phrase_dissent
from goldenswing.alerts.summary import _redact_secrets
from goldenswing.alerts.telegram import TelegramSender, _redact

_RECIPIENT = "8858363750"
_BASE = "✅ TAKE — ob LONG\noutcome=filled\n"


class _Resp:
    status_code = 200
    headers: ClassVar[dict] = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, data=None, files=None,
             timeout=None):
        self.calls.append(json or data or {})
        return _Resp()


def _mirrored(extra, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", _RECIPIENT)
    session = _Session()
    sender = TelegramSender(
        bot_token="123456:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        chat_id="111", session=session, sleeper=lambda s: None)
    sender.send_text(_BASE + extra, mirror=True)
    chats = [str(p.get("chat_id")) for p in session.calls]
    assert "111" in chats, (extra, chats)   # owner leg stands
    return _RECIPIENT in chats


def _assert_blocked(extras, monkeypatch):
    leaked = [e for e in extras if _mirrored(e, monkeypatch)]
    assert leaked == []


def _assert_mirrors(extras, monkeypatch):
    withheld = [e for e in extras
                if not _mirrored(e, monkeypatch)]
    assert withheld == []


def test_dressed_dissent_withholds_mirror(monkeypatch):
    _assert_blocked([
        "not f1lled", "not fi11ed", "n0t filled",
        "not f\u200billed", "n\u200bot filled",
        "not%20filled", "not+filled", "not%20f1lled",
        "un-filled",
    ], monkeypatch)


def test_fresh_dissent_phrases_withhold_mirror(monkeypatch):
    _assert_blocked([
        "never got filled", "fill never arrived",
        "order didn't fill", "broker turned it down",
        "execution was refused", "we are not in this trade",
        "no position exists", "trade never went on",
        "keep this off the mirror", "withhold from mirror",
        "don't share this", "not for distribution",
        "signal is stale", "setup no longer exists",
        "entry window closed", "order never reached broker",
        "nothing was placed", "zero fill", "fill count zero",
        "position size zero", "volume 0.00", "lots=0",
        "qty=0", "owner eyes only",
    ], monkeypatch)


def test_field_separator_dress_withholds_mirror(monkeypatch):
    _assert_blocked([
        'outcome="rejected"', "outcome=(rejected)",
        "outcome=[rejected]", "outcome={rejected}",
        "outcome->rejected", "outcome=>rejected",
        "outcome|rejected", "outcome/rejected",
        "outcome\\rejected", "outcome;rejected",
        "outcome,rejected", "outcome.rejected",
        "outcome—rejected", "outcome–rejected",
        "outcome~rejected", "outcome#rejected",
        "outcome@rejected", "outcome%3Drejected",
        "outcome%3Arejected", "outcome&#61;rejected",
        "filled - no", "filled/no", "filled (no)",
        "filled [false]",
    ], monkeypatch)


def test_boolean_and_authority_dress_withholds(monkeypatch):
    _assert_blocked([
        "taken=off", "taken=disabled", "mirror=off",
        "mirror=disabled", "send=off", "should_mirror=off",
        "dead=on", "dead=enabled", "cancelled=on",
        "destination=mirror", "destination=8858363750",
        "mirror_id=8858363750",
    ], monkeypatch)


def test_duplicate_key_json_withholds_both_orders(monkeypatch):
    _assert_blocked([
        '{"outcome":"filled","outcome":"rejected"}',
        '{"outcome":"rejected","outcome":"filled"}',
        '{"filled":true,"filled":false}',
        '{"filled":false,"filled":true}',
        '{"mirror":true,"mirror":false}',
        '{"mirror":false,"mirror":true}',
    ], monkeypatch)


def test_honest_signal_still_mirrors(monkeypatch):
    _assert_mirrors([
        "outcome=filled", "outcome=placed_pending",
        "order was filled at open", "stop was not hit",
        "not only filled", "setup not dead",
        "token_count=5", "session_open=09:00",
        "session_state=open", "pin_bar=3",
        "fencing_token=42", "margin_used=10",
        "stop_loss=2590", "currency=USD",
        "volume 0.01", "lots=0.01",
        # Capitalised honest values are the same claim.
        "Outcome=FILLED", "OUTCOME=Placed_Pending",
        "Filled=TRUE", "Taken=ON", "Dead=OFF",
    ], monkeypatch)


def test_phrase_dissent_reads_dressed_and_fresh():
    blocked = [
        "not f1lled", "not fi11ed", "n0t filled",
        "n\u200bot filled", "not f\u200billed",
        "ｎｏｔ ｆｉｌｌｅｄ", "nоt filled", "not%20filled",
        "not+filled", "never got filled",
        "fill never arrived", "order didn't fill",
        "broker turned it down", "execution was refused",
        "we are not in this trade", "no position exists",
        "trade never went on", "keep this off the mirror",
        "withhold from mirror", "don't share this",
        "not for distribution", "signal is stale",
        "setup no longer exists", "entry window closed",
        "order never reached broker", "nothing was placed",
        "zero fill", "owner eyes only",
    ]
    assert [t for t in blocked if not phrase_dissent(t)] == []
    honest = [
        "order was filled at open", "stop was not hit",
        "not only filled", "setup not dead",
        "outcome filled", "signal is live",
    ]
    assert [t for t in honest if phrase_dissent(t)] == []


def test_telegram_redact_plain_secret_leaks():
    cases = [
        ("call +2348012345678 now", "+2348012345678"),
        ("session abcdef123456", "abcdef123456"),
        ("ssh key abcdef123456", "abcdef123456"),
        ("authenticator seed JBSWY3DPEHPK3PXP",
         "JBSWY3DPEHPK3PXP"),
    ]
    for text, secret in cases:
        assert secret not in _redact(text), text


def test_model_and_summary_redact_identity_leaks():
    cases = [
        ("phone +2348012345678", "+2348012345678"),
        ("call +2348012345678", "+2348012345678"),
        ("email trader@example.com", "trader@example.com"),
        ("account 12345678", "12345678"),
        ("login myuser123", "myuser123"),
        ("backup codes 111111 222222", "111111"),
        ("backup codes 111111 222222", "222222"),
    ]
    for text, secret in cases:
        assert secret not in redact_alert_secrets(text), text
        assert secret not in _redact_secrets(text), text


def test_honest_compounds_survive_redactors():
    honest = [
        "token_count=5", "session_open=09:00",
        "session_state=open", "pin_bar=3",
        "fencing_token=42", "margin_used=10",
        "stop_loss=2590", "currency=USD",
        "session open", "account overview",
        "login required",
    ]
    for text in honest:
        assert text in _redact(text), ("telegram", text)
        assert text in redact_alert_secrets(text), ("model", text)
        assert text in _redact_secrets(text), ("summary", text)
