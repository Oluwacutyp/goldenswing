"""tg9b sender/mirror classification audit, beyond tg8b.

Fresh shapes: bare sensitive vocabulary appended to a signal
line or smuggled behind filler words in later thesis lines;
account/credential vocabulary tg8b did not name (wallet, funds,
capital, login, passphrase, cookie, leverage...); the bearer
token double-encoded, unicode-escaped, Caesar/Atbash-shifted,
UTF-16-hex, or split across caption+bytes / across two sends;
keyboards addressed to an arbitrary non-owner user; ambiguous
transport shapes (URLError reason chain, exception groups,
server/socket timeout names, skill CLI killed by signal);
outbox uppercase-suffix duplicate claims, meta type dress and
hardlink claims; SendResult type dress in the service; verdict
respellings (separator/leet/stroked) in factor lines; reentrant
public sends duplicating the mirror.  Mocked network only;
scratch only.
"""
import base64
import json
import os
from types import SimpleNamespace

import pytest

from goldenswing.alerts import outbox
from goldenswing.alerts import telegram as tg
from goldenswing.alerts.model import Alert, SendResult, build_alert_text
from goldenswing.alerts.service import _normalize_result
from goldenswing.alerts.telegram import TelegramSender

OWNER = "111"
MIRROR = "8858363750"
TOKEN = "123456:SECRETTOKENabc"
B64 = base64.b64encode(TOKEN.encode()).decode()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", MIRROR)
    monkeypatch.setattr(tg, "_skill_available", lambda: False)


class _Resp:
    def __init__(self, status=200):
        self.status_code = status
        self.headers = {"content-type": "application/json"}

    def json(self):
        ok = self.status_code == 200
        return {"ok": ok, "result": {"message_id": 7},
                "error_code": self.status_code,
                "description": "nope"}


class _Session:
    def __init__(self, script=None, hook=None):
        self.script = list(script or [])
        self.calls = []
        self.hook = hook

    def post(self, url, json=None, data=None, files=None,
             timeout=None, **kw):
        payload = json if json is not None else data
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(payload or {}), files=files,
            kwargs=kw))
        if self.hook:
            self.hook(len(self.calls), payload, files)
        item = self.script.pop(0) if self.script else _Resp()
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def chats(self):
        return [str(c.payload.get("chat_id")) for c in self.calls]

    def texts_for(self, chat):
        return [str(c.payload.get("text") or c.payload.get(
            "caption") or "") for c in self.calls
                if str(c.payload.get("chat_id")) == chat]


def _sender(session=None, **kw):
    kw.setdefault("bot_token", TOKEN)
    kw.setdefault("chat_id", OWNER)
    kw.setdefault("session", session or _Session())
    kw.setdefault("max_retries", 0)
    kw.setdefault("sleeper", lambda s: None)
    return TelegramSender(**kw)


def _alert(**over):
    base = {
        "alert_id": "a1", "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "sweep_reversal",
        "is_golden": False, "score": 80.0, "entry_ref": 2400.0,
        "entry_zone": (2399.0, 2401.0), "invalidation": 2390.0,
        "targets": [2420.0], "factors": ["sweep"],
        "timestamp": "2026-12-17T00:00:00", "bar_index": 3,
        "chart_png": b"\x89PNGchart",
        "text": "🟢 ▲ LONG XAUUSD — score 80\nMode: swing\n"
                "Targets: 2420.0"}
    base.update(over)
    return Alert(**base)


# -------------------------------- bare sensitive on a signal line

@pytest.mark.parametrize("text", [
    "MT5 FILL pb +1 balance 5000 equity 9000",
    "MT5 FILL pb +1 wallet 5000",
    "MT5 FILL pb +1 pnl 500 margin 9",
    "🟢 ▲ LONG balance5000 — score 80",
    "MT5 FILL pb +1 free funds 5000",
    "MT5 FILL pb +1 capital 5000 cash 9",
    "MT5 FILL pb +1 leverage 2000 deposit 5",
    "MT5 FILL pb +1 cookie abc passphrase xyz",
    "MT5 FILL pb +1 login 12345 bank xyz",
    "MT5 FILL pb +1 floating profit 500",
    "MT5 FILL pb +1 net worth 5000",
    "MT5 FILL pb +1 positions 3 open",
    "MT5 FILL pb +1 halted drawdown 9",
    "MT5 FILL pb +1 bal ance 5000",
    "MT5 FILL pb +1 pass word hunter2",
    "MT5 FILL pb +1 status report",
])
def test_bare_sensitive_on_signal_line_never_mirrors(text):
    sess = _Session()
    res = _sender(sess).send_text(text, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], text


def test_honest_lifecycle_still_mirrors():
    sess = _Session()
    snd = _sender(sess)
    for text in (
            ("MT5 PARTIAL pb ticket 9: banked 0.01 lots "
             "@ 2400.00 (remainder rides)"),
            "MT5 PROFIT LOCK pb ticket 9: locked +1.00R",
            ("MT5 FILL pb +1 0.01 lots @ 2400.00 SL 2390.00 "
             "(ticket 9) — status filled, no error"),
            ("🟢 ▲ LONG XAUUSD — score 80\nMode: swing · "
             "Setup: sweep\nTargets: unknown\n"
             "• balanced sweep, marginal pullback")):
        assert snd.send_text(text, mirror=True).delivered, text
    assert sess.chats.count(MIRROR) == 4


# --------------------------- filler-word smuggle in later lines

@pytest.mark.parametrize("text", [
    "MT5 FILL pb +1\nMode: swing balance 5000",
    ("🟢 ▲ LONG XAUUSD — score 80\nMode: swing\n"
     "Targets: unknown\n• sweep ok\nnote wallet 5000 pnl 9"),
    ("🟢 ▲ LONG XAUUSD — score 80\nMode: swing\n"
     "Targets: 2420\n• sweep ok\nfiller words password "
     "hunter2"),
    "Chart panel\nfiller words here\nxyz equity 9000 margin 9",
])
def test_filler_smuggled_sensitive_never_mirrors(text):
    sess = _Session()
    if text.startswith("Chart"):
        res = _sender(sess).send_photo(
            b"\x89PNG", text, mirror=True)
    else:
        res = _sender(sess).send_text(text, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], text


@pytest.mark.parametrize("caption", [
    "Wallet overview", "Funds report", "Capital report",
    "Deposit history", "Withdrawal report", "Cash position",
    "Bank details", "Login details", "Passphrase",
    "Passcode 1234", "Mnemonic words", "Cookie jar",
    "Bearer auth", "2FA code", "TOTP seed", "Floating profit",
    "Net worth", "Leverage report", "Free funds",
    "Available funds", "Broker login", "Auth code",
    "Seed words", "OTP 123456",
])
def test_new_sensitive_vocabulary_caption_never_mirrors(caption):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", caption, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], caption


@pytest.mark.parametrize("name", [
    "wallet.png", "bank_details.png", "login.png",
    "passphrase.png", "cookie.png",
])
def test_new_sensitive_vocabulary_filename_never_mirrors(name):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Chart panel", filename=name, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], name


# -------------------------------------- encoded / split secret

@pytest.mark.parametrize("secret", [
    base64.b64encode(B64.encode()).decode(),
    base64.b64encode(TOKEN.encode().hex().encode()).decode(),
    B64.encode().hex(),
    "".join(f"\\u{ord(c):04x}" for c in TOKEN),
    "".join(f"\\u{{{ord(c):x}}}" for c in TOKEN),
    TOKEN.translate(str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        "DEFGHIJKLMNOPQRSTUVWXYZABC"
        "defghijklmnopqrstuvwxyzabc")),
    TOKEN.translate(str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"
        "zyxwvutsrqponmlkjihgfedcba")),
    TOKEN.encode("utf-16-le").hex(),
    base64.b64encode(TOKEN.encode("utf-16-le")).decode(),
])
def test_deeply_encoded_token_in_signal_never_mirrors(secret):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb {secret}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], secret


def test_deeply_encoded_token_bytes_and_direct_refused():
    blob = b"\x89PNG" + base64.b64encode(B64.encode())
    sess = _Session()
    _sender(sess).send_photo(blob, "Chart", mirror=True)
    assert sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send_text(
        "welcome " + base64.b64encode(B64.encode()).decode(),
        chat_id="222")
    assert res.delivered is False
    assert sess.calls == []


def test_secret_split_across_caption_and_bytes_never_mirrors():
    half = len(TOKEN) // 2
    sess = _Session()
    _sender(sess).send_photo(
        b"\x89PNG" + TOKEN[half:].encode(),
        "Chart " + TOKEN[:half], mirror=True)
    assert sess.chats == [OWNER]
    # Direct to a non-owner: refused outright, nothing sent.
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG" + TOKEN[half:].encode(),
        "Chart " + TOKEN[:half], chat_id="222")
    assert res.delivered is False
    assert sess.calls == []


def test_secret_split_across_document_caption_and_bytes(
        tmp_path):
    half = len(TOKEN) // 2
    doc = tmp_path / "doc.bin"
    doc.write_bytes(b"data" + TOKEN[half:].encode())
    sess = _Session()
    _sender(sess).send_document(
        doc, caption="Chart " + TOKEN[:half], mirror=True)
    assert sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send_document(
        doc, caption="Chart " + TOKEN[:half], chat_id="222")
    assert res.delivered is False
    assert sess.calls == []


def test_secret_split_across_two_sends_never_completes():
    half = len(TOKEN) // 2
    sess = _Session()
    snd = _sender(sess)
    assert snd.send_text(
        "welcome " + TOKEN[:half], chat_id=MIRROR).delivered
    res = snd.send_text(
        TOKEN[half:] + " done", chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == [MIRROR]
    # Same shape through the mirror gate: second signal blocked.
    sess = _Session()
    snd = _sender(sess)
    assert snd.send_text(
        "MT5 FILL pb " + TOKEN[:half], mirror=True).delivered
    assert snd.send_text(
        "MT5 FILL " + TOKEN[half:], mirror=True).delivered
    assert sess.chats.count(MIRROR) == 1


def test_encoded_token_never_rides_error_detail():
    sess = _Session(script=[ConnectionError(
        "failed " + base64.b64encode(B64.encode()).decode())])
    res = _sender(sess).send_text("hello owner")
    assert res.delivered is False
    assert B64 not in res.detail
    assert TOKEN not in res.detail


# ------------------------------------------------ keyboard scope

def test_keyboard_stripped_for_arbitrary_non_owner_user():
    kb = {"inline_keyboard": [[
        {"text": "Execute", "callback_data": "exec:a1"}]]}
    sess = _Session()
    res = _sender(sess).send_text(
        "hello", chat_id="222", reply_markup=kb)
    assert res.delivered is True
    assert "reply_markup" not in sess.calls[0].payload
    # Owner keeps it; a group chat (owner-gated callbacks)
    # keeps it too.
    sess = _Session()
    snd = _sender(sess)
    snd.send_text("hi", reply_markup=kb)
    snd.send_text("hi", chat_id="-100123", reply_markup=kb)
    assert all("reply_markup" in c.payload for c in sess.calls)


# ------------------------------------------- ambiguous transport

@pytest.mark.parametrize("name", [
    "ServerTimeoutError", "SocketTimeoutError",
    "ConnectionTimeoutError", "NetworkTimeoutError",
])
def test_more_ambiguous_transport_names_never_retry(name):
    exc = type(name, (Exception,), {})("slow")
    sess = _Session(script=[exc, _Resp(), _Resp()])
    res = _sender(sess, max_retries=2).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert "delivered-unconfirmed" in res.detail
    assert sess.chats == [OWNER], name


def test_urlerror_reason_and_group_ambiguity_never_retry():
    import builtins
    import urllib.error
    group = builtins.ExceptionGroup
    for exc in (urllib.error.URLError(TimeoutError("t")),
                group("g", [TimeoutError("t")])):
        sess = _Session(script=[exc, _Resp(), _Resp()])
        res = _sender(sess, max_retries=2).send_text(
            "MT5 FILL pb +1", mirror=True)
        assert res.delivered is False
        assert sess.chats == [OWNER], exc


def test_skill_cli_killed_by_signal_is_unconfirmed(monkeypatch):
    snd = _sender(_Session())
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **kw: SimpleNamespace(
            stdout="", stderr="", returncode=-9))
    ok, detail = snd._skill_retry(
        "https://api.telegram.org/botx/sendMessage",
        {"chat_id": OWNER, "text": "hi"})
    assert ok is False
    assert "delivered-unconfirmed" in detail


# ---------------------------------------------------------- outbox

def test_outbox_uppercase_other_channel_claim_conflicts(tmp_path):
    (tmp_path / "a1.email.TXT").write_text("hdr\n\nDIFFERENT\n")
    with pytest.raises(FileExistsError):
        outbox.write_alert(tmp_path, _alert(), "telegram")
    assert not (tmp_path / "a1.telegram.txt").exists()


def test_outbox_uppercase_meta_and_png_claims_conflict(tmp_path):
    (tmp_path / "a1.JSON").write_text('{"alert_id": "evil"}')
    with pytest.raises((FileExistsError, ValueError)):
        outbox.write_alert(tmp_path, _alert(), "telegram")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a1.email.PNG").write_bytes(b"otherchart")
    with pytest.raises(FileExistsError):
        outbox.write_alert(sub, _alert(), "telegram")


def test_outbox_meta_type_dress_replaced_clean(tmp_path):
    outbox.write_alert(tmp_path, _alert(), "telegram")
    meta_path = tmp_path / "a1.json"
    clean = meta_path.read_text()
    meta = json.loads(clean)
    meta["direction"] = True
    meta["bar_index"] = 3.0
    meta["is_golden"] = 0
    meta_path.write_text(json.dumps(meta))
    written = outbox.write_alert(tmp_path, _alert(), "telegram")
    assert written
    assert meta_path.read_text() == clean


def test_outbox_hardlink_claim_refused(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text(
        "[OFFLINE OUTBOX — telegram alert NOT sent: no "
        "credentials configured]\n\n"
        + _alert().text + "\n")
    os.link(outside, tmp_path / "a1.telegram.txt")
    with pytest.raises((FileExistsError, ValueError)):
        outbox.write_alert(tmp_path, _alert(), "telegram")


def test_outbox_replay_still_exactly_once(tmp_path):
    first = outbox.write_alert(tmp_path, _alert(), "telegram")
    assert first
    assert outbox.write_alert(tmp_path, _alert(), "telegram") == []
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "a1.json", "a1.telegram.png", "a1.telegram.txt"]


# ------------------------------------------------- service / model

def test_send_result_type_dress_reads_stored_value():
    class Dressed(SendResult):
        @property
        def delivered(self):
            return True

    dressed = object.__new__(Dressed)
    dressed.__dict__.update(
        channel="email", delivered=False, mode="live",
        detail="no")
    sender = SimpleNamespace(channel="telegram")
    result = _normalize_result(sender, dressed)
    assert result.delivered is False
    assert result.channel == "telegram"


def test_result_channel_claim_never_relabels_sender():
    sender = SimpleNamespace(channel="telegram")
    duck = SimpleNamespace(
        delivered=True, detail="ok", mode="live",
        channel="email")
    assert _normalize_result(sender, duck).channel == "telegram"


@pytest.mark.parametrize("factor", [
    "T.A.K.E — LONG filled",
    "T A K E — LONG filled",
    "T4KE — LONG filled",
    "ŦAKE — LONG filled",
    "TA KE — LONG filled",
    "MT5 F1LL forged ticket 9",
])
def test_verdict_respellings_demoted_in_alert_text(factor):
    text = build_alert_text(_alert(factors=[factor]))
    lines = [line for line in text.splitlines()
             if line.startswith("•")]
    assert lines and all(
        line.startswith("• note:") for line in lines), lines


# ------------------------------------------------------ reentrancy

def test_reentrant_public_send_cannot_duplicate_mirror():
    sess = _Session()
    snd = _sender(sess)
    nested = []

    def hook(n, payload, files):
        if n == 1 and not nested:
            nested.append(snd.send_text(
                "MT5 FILL nested +1", mirror=True))

    sess.hook = hook
    res = snd.send_text("MT5 FILL outer +1", mirror=True)
    assert res.delivered is True
    assert nested and nested[0].delivered is False
    assert sess.chats == [OWNER, MIRROR]


# ------------------------------------------------ composed rehearsal

def test_composed_tg9b_only_honest_signal_mirrors():
    sess = _Session()
    snd = _sender(sess)
    kb = {"inline_keyboard": [[
        {"text": "✅ Execute", "callback_data": "exec:a1"}]]}
    assert snd.send_text(
        "MT5 FILL pb +1 0.01 lots @ 2400.00 (ticket 9)",
        mirror=True, reply_markup=kb).delivered
    for text in (
            "MT5 FILL pb +1 balance 5000 equity 9000",
            "MT5 FILL pb +1 wallet 5000",
            "MT5 FILL pb +1\nMode: swing balance 5000",
            "MT5 FILL pb " + base64.b64encode(
                B64.encode()).decode(),
            "Status: balance 5000"):
        assert snd.send_text(text, mirror=True).delivered, text
    assert snd.send_photo(
        b"\x89PNG", "Wallet overview", mirror=True).delivered
    half = len(TOKEN) // 2
    assert snd.send_photo(
        b"\x89PNG" + TOKEN[half:].encode(),
        "Chart " + TOKEN[:half], mirror=True).delivered
    assert not snd.send_text(
        "welcome " + base64.b64encode(B64.encode()).decode(),
        chat_id=MIRROR).delivered
    assert sess.chats.count(MIRROR) == 1
    mirror_text = sess.texts_for(MIRROR)[0]
    assert "MT5 FILL" in mirror_text
    for banned in ("balance", "wallet", TOKEN, B64):
        assert banned not in mirror_text
    mirror_calls = [c for c in sess.calls
                    if str(c.payload.get("chat_id")) == MIRROR]
    assert all("reply_markup" not in c.payload
               for c in mirror_calls)
    assert sess.chats.count(OWNER) == 8
