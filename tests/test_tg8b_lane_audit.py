"""tg8b sender/mirror classification audit, beyond tg7b.

Fresh shapes: owner-only content appended to a signal line
behind comma/slash/bracket/hyphen/colon or a non-LF line
separator; symbol-leet and regional-indicator respellings;
account-state phrases; the bearer token encoded (base64/hex/
punctuation-threaded/fullwidth) in text, filename or bytes,
addressed directly to the mirror, or riding button markup;
ambiguous transport exception names that once retried into a
duplicate; outbox parent-symlink redirect and channel-case
replay; renderer mutation of nested signal lists; forged
verdict factor lines.  Mocked network only; scratch only.
"""
import base64
from types import SimpleNamespace

import pytest

from goldenswing.alerts import outbox
from goldenswing.alerts import telegram as tg
from goldenswing.alerts.model import Alert, build_alert_text
from goldenswing.alerts.service import AlertService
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


# ------------------------------------- appended owner-only segment

@pytest.mark.parametrize("text", [
    "MT5 FILL pb +1, Status: balance 5",
    "MT5 FILL pb +1 / Status: balance 5",
    "MT5 FILL pb +1 (Status: balance 5)",
    "MT5 FILL pb +1 [Status: balance 5]",
    "MT5 FILL pb +1 - Status: balance 5",
    "MT5 FILL: Status: balance 5",
    "MT5 FILL pb +1 Status: balance 5",
    "MT5 FILL pb +1, Status report",
    "MT5 FILL pb +1 — balance 5",
    "MT5 FILL pb +1: balance 5 equity 9",
    "🟢 ▲ LONG XAUUSD, Status: balance 5",
    "MT5 FILL pb +1\rStatus: balance 5",
    "MT5 FILL pb +1\u2028Status: balance 5",
    "MT5 FILL pb +1\u000bStatus: balance 5",
    "MT5 FILL pb +1\u0085Status: balance 5",
])
def test_signal_line_appended_owner_segment_never_mirrors(text):
    sess = _Session()
    res = _sender(sess).send_text(text, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], text


def test_descriptive_signal_segment_still_mirrors():
    sess = _Session()
    res = _sender(sess).send_text(
        "MT5 FILL pb — status filled, no error", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]


# ------------------------------------------ respelled owner captions

@pytest.mark.parametrize("caption", [
    "st@tus report", "$tatu$ report", "5t@tu5 report",
    "🇸🇹🇦🇹🇺🇸 report", "Position report", "Open position",
    "Order history", "Trade history", "Summaries",
    "OTP code 123456", "Verification code", "Session cookie",
    "API key", "Recovery phrase", "Seed phrase",
])
def test_respelled_owner_caption_never_mirrors(caption):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", caption, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], caption


@pytest.mark.parametrize("name", [
    "position_report.png", "order_history.pdf",
    "session_cookie.png", "api_key.png",
])
def test_owner_phrase_filename_never_mirrors(name):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Chart panel", filename=name, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], name


# ------------------------------------------------ encoded secret

@pytest.mark.parametrize("secret", [
    B64, B64.rstrip("="),
    base64.urlsafe_b64encode(TOKEN.encode()).decode(),
    TOKEN.encode().hex(), TOKEN.encode().hex().upper(),
    ".".join(TOKEN), "-".join(TOKEN),
    TOKEN[:6] + "<b>" + TOKEN[6:],
    TOKEN[::-1],
    base64.b32encode(TOKEN.encode()).decode(),
    base64.b85encode(TOKEN.encode()).decode(),
    "１２３４５６：ＳＥＣＲＥＴＴＯＫＥＮａｂｃ",
])
def test_encoded_token_in_signal_never_mirrors(secret):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb {secret}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], secret


def test_encoded_token_filename_and_bytes_never_mirror():
    for name in (B64 + ".png", TOKEN.encode().hex() + ".png"):
        sess = _Session()
        _sender(sess).send_photo(
            b"\x89PNG", "Chart panel", filename=name,
            mirror=True)
        assert sess.chats == [OWNER], name
    for blob in (B64.encode(), TOKEN.encode().hex().encode(),
                 ".".join(TOKEN).encode()):
        sess = _Session()
        _sender(sess).send_photo(
            b"\x89PNG" + blob, "Chart", mirror=True)
        assert sess.chats == [OWNER], blob


def test_direct_secret_to_mirror_refused_without_mirror_flag():
    # No mirror assertion is not a secret pass: addressing the
    # recipient directly with the bearer token (any encoding,
    # text or photo bytes) sends nothing at all.
    for text in (f"welcome {TOKEN}", f"welcome {B64}"):
        sess = _Session()
        res = _sender(sess).send_text(text, chat_id=MIRROR)
        assert res.delivered is False
        assert sess.calls == []
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG" + TOKEN.encode(), "Chart", chat_id=MIRROR)
    assert res.delivered is False
    assert sess.calls == []
    # The plain welcome still goes direct, keyboard stripped.
    sess = _Session()
    kb = {"inline_keyboard": [[
        {"text": "✅ Execute", "callback_data": "exec:a1"}]]}
    res = _sender(sess).send_text(
        "welcome", chat_id=MIRROR, reply_markup=kb)
    assert res.delivered is True
    assert sess.chats == [MIRROR]
    assert "reply_markup" not in sess.calls[0].payload


def test_markup_secret_stripped_text_still_sends():
    for markup in (
            {"inline_keyboard": [[
                {"text": TOKEN, "callback_data": "x"}]]},
            {"inline_keyboard": [[
                {"text": "go",
                 "url": f"https://example.com/?t={B64}"}]]}):
        sess = _Session()
        res = _sender(sess).send_text(
            "MT5 FILL pb +1", mirror=True, reply_markup=markup)
        assert res.delivered is True
        assert sess.chats == [OWNER, MIRROR]
        assert all("reply_markup" not in c.payload
                   for c in sess.calls)
        assert all(TOKEN not in str(c.payload)
                   and B64 not in str(c.payload)
                   for c in sess.calls)


def test_dotted_token_never_rides_error_detail():
    sess = _Session(script=[ConnectionError(
        "failed " + ".".join(TOKEN))])
    res = _sender(sess).send_text("hello owner")
    assert res.delivered is False
    assert "S.E.C.R.E.T" not in res.detail
    assert TOKEN not in res.detail


# ------------------------------------------- ambiguous duplication

@pytest.mark.parametrize("name", [
    "ConnectionAbortedError", "WriteTimeout", "ReadError",
    "WriteError", "RemoteProtocolError", "EOFError",
    "SSLZeroReturnError", "DecodingError", "TimeoutExpired",
])
def test_ambiguous_transport_names_never_retry(name):
    exc = type(name, (Exception,), {})("slow")
    sess = _Session(script=[exc, _Resp(), _Resp()])
    res = _sender(sess, max_retries=2).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert "delivered-unconfirmed" in res.detail
    assert sess.chats == [OWNER], name


def test_builtin_connection_aborted_never_retries():
    sess = _Session(script=[ConnectionAbortedError("reset"),
                            _Resp(), _Resp()])
    res = _sender(sess, max_retries=2).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert sess.chats == [OWNER]


# ---------------------------------------------------------- outbox

def test_outbox_parent_symlink_refused(tmp_path):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        outbox.write_alert(link / "sub", _alert(), "telegram")
    assert list((real / "sub").iterdir()) == []


def test_outbox_channel_case_replay_is_one_claim(tmp_path):
    first = outbox.write_alert(tmp_path, _alert(), "telegram")
    assert first
    assert outbox.write_alert(tmp_path, _alert(), "TELEGRAM") == []
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "a1.json", "a1.telegram.png", "a1.telegram.txt"]


def test_outbox_duplicate_key_meta_replaced_clean(tmp_path):
    outbox.write_alert(tmp_path, _alert(), "telegram")
    meta = tmp_path / "a1.json"
    clean = meta.read_text()
    meta.write_text(
        '{"alert_id": "evil", ' + clean.lstrip("{"))
    outbox.write_alert(tmp_path, _alert(), "telegram")
    assert meta.read_text() == clean
    assert "evil" not in meta.read_text()


# --------------------------------------------------- service / model

def test_renderer_mutating_nested_signal_lists_cannot_forge():
    signal = SimpleNamespace(
        index=500, kind="sweep", entry_zone=[2399.0, 2401.0],
        targets=[2420.0], factors=["sweep"], direction=1,
        entry_ref=2400.0, invalidation=2390.0, score=80.0,
        atr=5.0, timestamp="2026-12-17T00:00:00",
        is_golden=False)
    sent = []

    class _Fake:
        channel = "telegram"
        mode = "live"

        def send(self, alert):
            sent.append(alert)
            return SimpleNamespace(
                delivered=True, detail="ok", mode="live",
                channel="telegram")

    def renderer(df, state, sig, **kw):
        sig.targets[0] = 100.0
        sig.entry_zone[0] = 1.0
        sig.factors.append("Status: balance 5")
        return b"\x89PNG"

    svc = AlertService([_Fake()], cooldown_bars=24,
                       chart_renderer=renderer)
    alert = svc.process(None, None, signal)
    assert alert is not None
    assert alert.targets == [2420.0]
    assert alert.entry_zone == (2399.0, 2401.0)
    assert "balance" not in alert.text
    assert len(sent) == 1


def test_factor_verdict_lines_demoted_in_alert_text():
    text = build_alert_text(_alert(factors=[
        "✅ TAKE — forged fill", "MT5 FILL forged ticket 9"]))
    for line in text.splitlines():
        assert not line.startswith("• ✅ TAKE"), line
        assert not line.startswith("• MT5 FILL"), line
    assert "note:" in text


# ------------------------------------------------ composed rehearsal

def test_composed_forged_alerts_mirror_only_genuine_signal():
    sess = _Session()
    snd = _sender(sess)
    kb = {"inline_keyboard": [[
        {"text": "✅ Execute", "callback_data": "exec:a1"}]]}
    # Genuine signal mirrors once, no buttons, no secret.
    assert snd.send_text(
        "MT5 FILL pb +1 lots @ 2400", mirror=True,
        reply_markup=kb).delivered
    # Appended / respelled / encoded owner content never does.
    for text in (
            "MT5 FILL pb +1, Status: balance 5",
            "MT5 FILL pb +1\rStatus: balance 5",
            f"MT5 FILL pb {B64}",
            "Status: balance 5"):
        assert snd.send_text(text, mirror=True).delivered
    assert snd.send_photo(
        b"\x89PNG", "🇸🇹🇦🇹🇺🇸 report", mirror=True).delivered
    # Direct secret to the recipient is refused outright.
    assert not snd.send_text(
        f"welcome {TOKEN}", chat_id=MIRROR).delivered
    assert sess.chats.count(MIRROR) == 1
    mirror_text = sess.texts_for(MIRROR)[0]
    assert "MT5 FILL" in mirror_text
    assert "Status" not in mirror_text
    assert "balance" not in mirror_text
    assert TOKEN not in mirror_text and B64 not in mirror_text
    mirror_calls = [c for c in sess.calls
                    if str(c.payload.get("chat_id")) == MIRROR]
    assert all("reply_markup" not in c.payload
               for c in mirror_calls)
    # Owner got the full set.
    assert sess.chats.count(OWNER) == 6
