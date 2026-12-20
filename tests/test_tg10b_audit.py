"""tg10b sender/mirror/outbox audit, beyond tg9b.

Fresh shapes: sensitive vocabulary tg9b did not name
(synonyms, irregular plurals, glued compounds, abbreviations),
reversed and encoded (base64/double/hex/base32/percent/entity/
rot13) sensitive vocabulary, negative-squared small-caps
respellings, owner-only headline synonyms (digest/heartbeat/
uptime/telemetry/incident/neutral-direction...), a bearer
token split across THREE sends or as encoded/reversed halves,
ambiguous transport names/errnos tg9b did not list, encoded
token shapes leaking through the service detail cleaner,
email secret-shape synonyms and a lying refused-recipients
dict, and outbox claims respelled with trailing dot/space or
an NTFS stream suffix.  Mocked network only; scratch only.
Secrets are assembled at runtime, never literal fixtures.
"""
import base64
import hashlib
from types import SimpleNamespace

import pytest

from goldenswing.alerts import email as email_mod
from goldenswing.alerts import outbox
from goldenswing.alerts import telegram as tg
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.model import Alert
from goldenswing.alerts.service import _clean_detail
from goldenswing.alerts.telegram import TelegramSender

OWNER = "111"
MIRROR = "8858363750"
TOKEN = ":".join(["123456", "SECRET" + "TOKEN" + "abc"])
ROT13 = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm")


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


# ---------------- synonym/plural/compound sensitive vocabulary

@pytest.mark.parametrize("word", [
    "equities 9000", "holdings 9000", "savings 9000",
    "liabilities 9000", "payout 9000", "payouts 9000",
    "withdraw 9000", "networth 9000", "seedphrase abc",
    "recoveryphrase abc", "apikey abc", "authcode 123456",
    "passkey abc", "passkeys abc", "sessionid abc",
    "iban DE123", "cvv 123", "acct 12345678",
    "creditcard 4111", "keystore abc", "vault abc",
    "phone +2348012345678", "email someone@example.com",
    "pin code 1234", "roi 55", "maxdd 15",
])
def test_synonym_sensitive_on_signal_line_never_mirrors(word):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb +1 {word}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], word


@pytest.mark.parametrize("caption", [
    "Assets overview", "Income report", "Earnings report",
    "Performance report", "Daily digest", "Weekly roundup",
    "Engine heartbeat", "Bot uptime", "Telemetry",
    "Traceback", "Crash report", "Incident report",
    "Maintenance window", "Caution", "Critical alert",
    "Direction: neutral", "GOLD · NEUTRAL", "No direction",
    "Scorecard", "Leaderboard", "Results report",
    "Home address", "Kill switch", "Emergency stop",
    "Outage", "Latency report", "Log file", "Briefing",
    "Equities", "Seedphrase", "Authcode", "Networth",
])
def test_headline_synonym_caption_never_mirrors(caption):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", caption, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], caption


@pytest.mark.parametrize("name", [
    "holdings.png", "seedphrase.png", "daily_digest.png",
    "heartbeat.png", "equities.png",
])
def test_synonym_filename_never_mirrors(name):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Chart panel", filename=name, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], name


# --------------------------- reversed / encoded sensitive words

@pytest.mark.parametrize("word", [
    "ecnalab 5000", "tellaw 5000", "drowssap hunter2",
    "sutats report", "ytiuqe 9000", "esarhpdees abc",
    "ecna lab 5000",
])
def test_reversed_sensitive_never_mirrors(word):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb +1 {word}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], word


def _encoded(word):
    raw = word.encode()
    return [
        base64.b64encode(raw).decode(),
        base64.b64encode(base64.b64encode(raw)).decode(),
        raw.hex(),
        base64.b32encode(raw).decode(),
        "".join(f"%{b:02x}" for b in raw),
        "".join(f"&#{b};" for b in raw),
        word.translate(ROT13),
    ]


@pytest.mark.parametrize("blob", _encoded("balance 5000"))
def test_encoded_sensitive_word_never_mirrors(blob):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb +1 {blob}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], blob


@pytest.mark.parametrize("blob", _encoded("Balance overview"))
def test_encoded_sensitive_caption_never_mirrors(blob):
    sess = _Session()
    res = _sender(sess).send_photo(b"\x89PNG", blob, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], blob


def test_encoded_sensitive_filename_never_mirrors():
    name = base64.b64encode(b"balance").decode() + ".png"
    sess = _Session()
    _sender(sess).send_photo(
        b"\x89PNG", "Chart panel", filename=name, mirror=True)
    assert sess.chats == [OWNER]


def test_negative_squared_and_smallcaps_never_mirror():
    for caption in ("🅱🅰🅻🅰🅽🅲🅴 overview",
                    "🅂🅃🄰🅃🅄🅂 overview",
                    "ʙᴀʟ4ɴᴄᴇ 5000"):
        sess = _Session()
        _sender(sess).send_photo(
            b"\x89PNG", caption, mirror=True)
        assert sess.chats == [OWNER], caption


def test_honest_encoded_and_market_words_still_mirror():
    sess = _Session()
    snd = _sender(sess)
    # A benign encoded blob and a digest hash announce nothing.
    assert snd.send_photo(
        b"\x89PNG", "Chart " + base64.b64encode(
            b"hello world").decode(), mirror=True).delivered
    assert snd.send_photo(
        b"\x89PNG", "Chart " + hashlib.sha256(
            b"chart").hexdigest(), mirror=True).delivered
    # Market vocabulary mid-thesis is not account state.
    assert snd.send_text(
        "🟢 ▲ LONG XAUUSD — score 80\nMode: swing\n"
        "Targets: 2420\n• risk assets bid, earnings season, "
        "pin bar at support, neutral funding",
        mirror=True).delivered
    assert sess.chats.count(MIRROR) == 3


# --------------------------------- split secret, new partitions

def test_secret_split_across_three_sends_never_completes():
    parts = [TOKEN[:8], TOKEN[8:16], TOKEN[16:]]
    sess = _Session()
    snd = _sender(sess)
    assert snd.send_text(
        "hi " + parts[0], chat_id=MIRROR).delivered
    assert snd.send_text(
        "hi " + parts[1], chat_id=MIRROR).delivered
    res = snd.send_text("hi " + parts[2], chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == [MIRROR, MIRROR]


def test_secret_split_three_ways_through_mirror_gate():
    parts = [TOKEN[:8], TOKEN[8:16], TOKEN[16:]]
    sess = _Session()
    snd = _sender(sess)
    for part in parts:
        assert snd.send_text(
            "MT5 FILL pb " + part, mirror=True).delivered
    assert sess.chats.count(MIRROR) == 2
    assert sess.chats.count(OWNER) == 3


def test_secret_encoded_halves_never_complete():
    half = len(TOKEN) // 2
    sess = _Session()
    snd = _sender(sess)
    assert snd.send_text(
        "hi " + base64.b64encode(
            TOKEN[:half].encode()).decode(),
        chat_id=MIRROR).delivered
    res = snd.send_text(
        "hi " + base64.b64encode(
            TOKEN[half:].encode()).decode(),
        chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == [MIRROR]


def test_secret_reversed_half_never_completes():
    half = len(TOKEN) // 2
    sess = _Session()
    snd = _sender(sess)
    assert snd.send_text(
        "hi " + TOKEN[:half][::-1], chat_id=MIRROR).delivered
    res = snd.send_text(
        "hi " + TOKEN[half:], chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == [MIRROR]


def test_secret_encoded_halves_caption_and_bytes_no_mirror():
    half = len(TOKEN) // 2
    sess = _Session()
    _sender(sess).send_photo(
        b"\x89PNG" + base64.b64encode(
            TOKEN[half:].encode()),
        "Chart " + base64.b64encode(
            TOKEN[:half].encode()).decode(), mirror=True)
    assert sess.chats == [OWNER]


# ------------------------------------------- ambiguous transport

@pytest.mark.parametrize("name", [
    "ResponseNotReady", "BadStatusLine", "ConnectionReset",
    "BrokenPipe", "SSLError", "SSLTimeout", "GatewayTimeout",
    "UpstreamTimeout", "DeadlineExceeded", "FetchTimedOut",
])
def test_more_ambiguous_names_never_retry(name):
    exc = type(name, (Exception,), {})("slow")
    sess = _Session(script=[exc, _Resp(), _Resp()])
    res = _sender(sess, max_retries=2).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert "delivered-unconfirmed" in res.detail
    assert sess.chats == [OWNER], name


@pytest.mark.parametrize("errno", [54, 10053, 10054, 10060])
def test_more_ambiguous_errnos_never_retry(errno):
    sess = _Session(script=[OSError(errno, "x"), _Resp(), _Resp()])
    res = _sender(sess, max_retries=2).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert sess.chats == [OWNER], errno


# ------------------------------------- service detail secret shapes

@pytest.mark.parametrize("secret", [
    base64.b32encode(TOKEN.encode()).decode(),
    base64.b85encode(TOKEN.encode()).decode(),
    base64.a85encode(TOKEN.encode()).decode(),
    TOKEN[::-1],
    TOKEN.translate(ROT13),
    "".join(f"%{ord(c):02x}" for c in TOKEN),
    "".join(f"&#{ord(c)};" for c in TOKEN),
    ".".join(TOKEN),
    " ".join(TOKEN),
])
def test_encoded_token_never_rides_service_detail(secret):
    detail = _clean_detail("failed " + secret)
    assert secret not in detail
    assert TOKEN not in detail


# ------------------------------------------------------------ email

@pytest.mark.parametrize("shape", [
    "seedphrase hunter2value", "authcode 998877",
    "passkey hunter2value", "sessionid hunter2value",
    "mnemonic hunter2value", "passphrase hunter2value",
    "cookie hunter2value", "otp 998877", "iban DE998877",
    "recovery phrase hunter2value",
])
def test_email_body_secret_synonyms_redacted(shape):
    sender = EmailSender(
        host="smtp.example.com", recipient="a@example.com",
        user="u@example.com", password="pw-secret")
    msg = sender.build_message(_alert(text=f"thesis {shape}"))
    body = "\n".join(
        part.get_payload(decode=True).decode(
            "utf-8", "replace")
        for part in msg.walk()
        if part.get_content_type() == "text/plain")
    assert "hunter2value" not in body
    assert "998877" not in body


def test_email_lying_refused_dict_is_not_delivered(monkeypatch):
    class LyingRefused(dict):
        def __bool__(self):
            return False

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
            pass

        def send_message(self, msg):
            refused = LyingRefused()
            dict.__setitem__(
                refused, "a@example.com", (550, b"no"))
            return refused

    monkeypatch.setattr(email_mod.smtplib, "SMTP", FakeSMTP)
    sender = EmailSender(
        host="smtp.example.com", recipient="a@example.com",
        user="u@example.com", password="pw-secret")
    assert sender.send(_alert()).delivered is False


# ----------------------------------------------------------- outbox

@pytest.mark.parametrize("name", [
    "a1.telegram.txt.", "a1.json.", "a1.email.txt ",
    "a1.email.txt:evil", "a1.JSON ", "a1.email.PNG.",
    "a1.email.txt::$DATA",
])
def test_outbox_respelled_claim_conflicts(tmp_path, name):
    (tmp_path / name).write_text("hdr\n\nDIFFERENT\n")
    with pytest.raises((FileExistsError, ValueError)):
        outbox.write_alert(tmp_path, _alert(), "telegram")


def test_outbox_replay_still_exactly_once(tmp_path):
    first = outbox.write_alert(tmp_path, _alert(), "telegram")
    assert first
    assert outbox.write_alert(tmp_path, _alert(), "telegram") == []
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "a1.json", "a1.telegram.png", "a1.telegram.txt"]


# ------------------------------------------------ composed rehearsal

def test_composed_tg10b_only_honest_fill_mirrors():
    sess = _Session()
    snd = _sender(sess)
    kb = {"inline_keyboard": [[
        {"text": "✅ Execute", "callback_data": "exec:a1"}]]}
    assert snd.send_text(
        "MT5 FILL pb +1 0.01 lots @ 2400.00 SL 2390.00 "
        "(ticket 9)", mirror=True, reply_markup=kb).delivered
    for text in (
            "MT5 FILL pb +1 holdings 9000 seedphrase abc",
            "MT5 FILL pb +1 ecnalab 5000",
            "MT5 FILL pb +1 " + base64.b64encode(
                b"balance 5000").decode(),
            "MT5 FILL pb +1 phone +2348012345678",
            "Status: holdings 9000"):
        assert snd.send_text(text, mirror=True).delivered, text
    assert snd.send_photo(
        b"\x89PNG", "Daily digest", mirror=True).delivered
    assert snd.send_photo(
        b"\x89PNG", "🅱🅰🅻🅰🅽🅲🅴 overview",
        mirror=True).delivered
    assert sess.chats.count(MIRROR) == 1
    mirror_calls = [c for c in sess.calls
                    if str(c.payload.get("chat_id")) == MIRROR]
    assert all("reply_markup" not in c.payload
               for c in mirror_calls)
    assert sess.chats.count(OWNER) == 8
