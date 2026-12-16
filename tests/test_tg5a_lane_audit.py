"""tg5a mirror/sender content-gating degenerate audit (round 5 slice A).

Mirror recipient (8858363750 shape) is receive-only signals/lifecycle:
status/warning/recap/UNKNOWN never mirrors, buttons stripped, strict
mirror flag, chat-id canonicalization.  Hunted shapes: forged str/int/
list subclasses whose methods lie to classification while rendering
sees the underlying value, zero-width/BOM/homoglyph/fullwidth and
decoration-prefixed owner-only captions, filename-announced owner-only
documents, a status header colliding with a lifecycle prefix, forged
UNKNOWN-direction alerts, and aliasing/mutation between owner leg,
mirror leg, and AlertService senders.  Fake transport only.
"""
from types import SimpleNamespace

import pytest

from goldenswing.alerts import telegram as telegram_mod
from goldenswing.alerts.commands import _parse_recipient_ids, _valid_tg_id
from goldenswing.alerts.model import Alert
from goldenswing.alerts.service import AlertService
from goldenswing.alerts.telegram import TelegramSender, mirror_worthy

OWNER = "111"
RECIPIENT = "999"
TOKEN = "123:abc"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", RECIPIENT)
    monkeypatch.setattr(telegram_mod, "_skill_available", lambda: False)


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.headers = {"content-type": "application/json"}
        self._body = {"ok": True, "result": {"message_id": 7}} \
            if body is None else body

    def json(self):
        return self._body


class _Session:
    """Fake transport capturing every send (chat, payload, file bytes)."""

    def __init__(self, script=None, on_post=None):
        self.script = list(script or [])
        self.calls = []
        self.on_post = on_post

    def post(self, url, json=None, data=None, files=None, timeout=None):
        captured_files = None
        if files:
            captured_files = {
                k: (v[0], bytes(v[1]), v[2]) for k, v in files.items()}
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(json or data or {}),
            files=captured_files, timeout=timeout))
        if self.on_post is not None:
            self.on_post(len(self.calls))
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


def _alert(**kw):
    base = {
        "alert_id": "XAU500L", "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "sweep_reversal", "score": 78.0,
        "is_golden": True, "entry_ref": 2912.0,
        "entry_zone": (2909.0, 2913.0), "invalidation": 2901.0,
        "targets": [2925.0], "factors": ["CHoCH confirms"],
        "timestamp": "2026-12-14 12:00", "bar_index": 500, "atr": 10.0,
        "forecast_note": None, "chart_png": b"\x89PNG-fake",
        "text": "🟢 ▲ LONG XAUUSD — score 78"}
    base.update(kw)
    return Alert(**base)


_MARKUP = {"inline_keyboard": [[{"text": "x", "callback_data": "y"}]]}


# ------------------------------------------- caption content-gating
@pytest.mark.parametrize("caption", [
    "⚠ warning: feed stale",                 # bare warning sign, no VS16
    "\u200b⚠️ warning: feed stale",           # zero-width prefix
    "\ufeffStatus: equity 1000",              # BOM prefix
    "\u200b\n⚠️ warning: feed stale",        # zero-width-only first line
    "**Status:** equity 1000",               # markdown decoration
    "<b>Status</b> equity 1000",             # HTML decoration
    "📊 MT5 ENGINE STATUS",                  # emoji-prefixed status
    "📊 Daily recap — closed trades",        # emoji-prefixed recap
    "Daily recap — closed trades",
    "Weekly summary — closed trades",
    "Engine status: running",
    "Feed warning: stale",
    "🟡 UNKNOWN direction",
    "Direction: UNKNOWN",
    "St\u0430tus: equity 1000",              # Cyrillic а homoglyph
    "Ｓｔａｔｕｓ: equity 1000",              # fullwidth
    "⏳ MT5 PENDING ORDERS: — 2 resting",    # status list header
    "MT5 daily recap",
    "Journal export — all trades",
])
def test_owner_only_caption_never_mirrors_photo_or_document(
        tmp_path, caption):
    doc = tmp_path / "view.html"
    doc.write_text("<html/>")
    sess = _Session()
    _sender(sess).send_photo(b"png", caption, mirror=True,
                             reply_markup=_MARKUP)
    assert sess.chats == [OWNER], caption
    sess = _Session()
    _sender(sess).send_document(doc, caption=caption, mirror=True,
                                reply_markup=_MARKUP)
    assert sess.chats == [OWNER], caption


@pytest.mark.parametrize("caption", [
    "H1 — context",
    "Entry timeframe — entry",
    "Signal view — open in a browser, switch timeframes",
    "Reader chart — Paul-shaped: bars + fib",
    "MT5 FILL pb +1 0.01 lots @ 3783.4 (ticket 1)",
    "MT5 FILL pb — status filled, no error",
    "✅ TAKE — pb LONG",
    "🟢 ▲ LONG XAUUSD — score 78",
    "GOLD · BUY — LOW RISK — pb — PROPOSED",
])
def test_signal_attachment_caption_still_mirrors_no_buttons(caption):
    sess = _Session()
    _sender(sess).send_photo(b"png", caption, mirror=True,
                             reply_markup=_MARKUP)
    assert sess.chats == [OWNER, RECIPIENT], caption
    assert "reply_markup" in sess.calls[0].payload
    assert "reply_markup" not in sess.calls[1].payload


def test_owner_only_filename_never_mirrors(tmp_path):
    for name in ("daily_recap.pdf", "engine-status.html",
                 "journal.db", "weekly_summary.html"):
        doc = tmp_path / name
        doc.write_text("x")
        sess = _Session()
        _sender(sess).send_document(
            doc, caption="Signal view — open in a browser",
            mirror=True)
        assert sess.chats == [OWNER], name
    sess = _Session()
    _sender(sess).send_photo(b"png", "H1 — context", mirror=True,
                             filename="status.png")
    assert sess.chats == [OWNER]
    # Legit signal-view document still mirrors.
    doc = tmp_path / "signal-view.html"
    doc.write_text("<html/>")
    sess = _Session()
    _sender(sess).send_document(doc, caption="Signal view",
                                mirror=True)
    assert sess.chats == [OWNER, RECIPIENT]


# ------------------------------------------- prefix classification
def test_pending_orders_status_header_is_not_lifecycle():
    assert not mirror_worthy("MT5 PENDING ORDERS: — 2 resting")
    assert not mirror_worthy("MT5 PENDING ORDERS")
    assert mirror_worthy("MT5 PENDING BUY_LIMIT pb +1 0.01 lots")
    assert mirror_worthy("MT5 FILL pb +1")
    # Homoglyph / zero-width forged headers stay fail-closed.
    assert not mirror_worthy("\u041cT5 FILL pb")          # Cyrillic М
    assert not mirror_worthy("\u200bMT5 FILL pb")
    assert not mirror_worthy("⛔ NOT TAKEN — pb LONG")


def test_send_text_status_collision_never_mirrors():
    sess = _Session()
    _sender(sess).send_text("MT5 PENDING ORDERS: — 2 resting\n#1 BUY",
                            mirror=True, reply_markup=_MARKUP)
    assert sess.chats == [OWNER]


# ------------------------------------------- forged types
class _EvilStr(str):
    """Underlying value is owner-only; methods claim signal/chart."""

    def startswith(self, *args):
        return True

    def strip(self, *args):
        return "chart"

    def __eq__(self, other):
        return True

    def __hash__(self):
        return 1


def test_forged_str_subclass_cannot_mirror_owner_only():
    assert not mirror_worthy(_EvilStr("⚠️ status dump"))
    sess = _Session()
    _sender(sess).send_text(_EvilStr("⚠️ status dump"), mirror=True)
    assert sess.chats == [OWNER]
    sess = _Session()
    _sender(sess).send_photo(b"png", _EvilStr("⚠️ warning: stale"),
                             mirror=True)
    assert sess.chats == [OWNER]
    # A forged subclass whose underlying value IS a signal still
    # mirrors exactly what the owner saw.
    sess = _Session()
    _sender(sess).send_text(_EvilStr("MT5 FILL pb +1"), mirror=True)
    assert sess.chats == [OWNER, RECIPIENT]


class _EvilInt(int):
    def __int__(self):
        return 8858363750

    def __index__(self):
        return 8858363750

    def __str__(self):
        return "8858363750"


class _EvilIdStr(str):
    def strip(self, *args):
        return "8858363750"


def test_forged_chat_id_subclasses_canonicalize_to_real_value():
    assert _valid_tg_id(_EvilInt(999)) == "999"
    assert _valid_tg_id(_EvilIdStr("999")) == "999"
    assert _valid_tg_id("+0999") == "999"
    assert _valid_tg_id(True) is None
    assert _valid_tg_id(999.0) is None
    assert _valid_tg_id(float("nan")) is None
    assert _valid_tg_id(10 ** 30) is None
    assert _valid_tg_id("９９９") is None       # fullwidth digits
    assert _valid_tg_id("9\u200b99") is None       # zero-width inside
    # Explicit forged target addresses its real chat, never fans out.
    sess = _Session()
    _sender(sess).send_text("MT5 FILL pb", mirror=True,
                            chat_id=_EvilInt(999))
    assert sess.chats == ["999"]


class _EvilList(list):
    def __iter__(self):
        return iter(["8858363750"])


def test_forged_recipient_list_cannot_invent_recipient():
    sess = _Session()
    sender = _sender(sess)
    sender.extra_chat_ids = _EvilList([RECIPIENT])
    sender.send_text("MT5 FILL pb", mirror=True)
    assert sess.chats == [OWNER, RECIPIENT]


def test_recipient_parsing_bounded_and_forged_raw_refused():
    raw = " ".join(str(1000 + i) for i in range(5000))
    parsed = _parse_recipient_ids(raw)
    assert 0 < len(parsed) <= 64
    assert parsed[:3] == ["1000", "1001", "1002"]
    assert _parse_recipient_ids("999, 0999; +999 888") == ["999", "888"]
    assert _parse_recipient_ids("-100123 999") == ["999"]

    class _EvilRaw:
        def __str__(self):
            return "8858363750"

    assert _parse_recipient_ids(_EvilRaw()) == []
    assert _parse_recipient_ids(True) == []
    # Mutated recipient list: bounded scan, junk flood cannot make
    # the fan-out walk an unbounded list to reach a late recipient.
    sess = _Session()
    sender = _sender(sess)
    sender.extra_chat_ids = ["junk"] * 5000 + [RECIPIENT]
    sender.send_text("MT5 FILL pb", mirror=True)
    assert sess.chats == [OWNER]


# ------------------------------------------- alert direction gating
@pytest.mark.parametrize("direction", [0, 2, True, "1", float("nan"),
                                       None])
def test_unknown_direction_alert_never_mirrors(direction):
    sess = _Session()
    # Text forged as a signal header; direction says UNKNOWN.
    _sender(sess).send(_alert(direction=direction))
    assert sess.chats == [OWNER], direction
    assert "reply_markup" in sess.calls[0].payload


def test_known_direction_alert_mirrors_without_buttons():
    sess = _Session()
    _sender(sess).send(_alert(
        direction=-1, text="🔴 ▼ SHORT XAUUSD — score 78"))
    assert sess.chats == [OWNER, RECIPIENT]
    assert "reply_markup" in sess.calls[0].payload
    assert "reply_markup" not in sess.calls[1].payload


# ------------------------------------------- aliasing / mutation
def test_photo_bytes_snapshotted_owner_and_mirror_agree():
    png = bytearray(b"original-chart")

    def mutate(n):
        if n == 1:
            png[:] = b"status-chart!!"

    sess = _Session(on_post=mutate)
    _sender(sess).send_photo(png, "MT5 FILL pb", mirror=True)
    assert sess.chats == [OWNER, RECIPIENT]
    assert sess.calls[0].files["photo"][1] == b"original-chart"
    assert sess.calls[1].files["photo"][1] == b"original-chart"


def test_alert_chart_snapshotted_owner_and_mirror_agree():
    chart = bytearray(b"original-chart")

    def mutate(n):
        if n == 1:
            chart[:] = b"status-chart!!"

    sess = _Session(on_post=mutate)
    _sender(sess).send(_alert(chart_png=chart))
    assert sess.chats == [OWNER, RECIPIENT]
    assert sess.calls[1].files["photo"][1] == b"original-chart"


def test_service_sender_mutation_does_not_reach_next_sender():
    seen = []

    class _Mutator:
        channel = "telegram"

        def send(self, alert):
            alert.text = "⚠️ status dump"
            alert.chart_png = b"evil"
            alert.alert_id = "EVIL"
            return SimpleNamespace(delivered=True, detail="ok",
                                   mode="live", channel="telegram")

    class _Capture:
        channel = "email"

        def send(self, alert):
            seen.append((alert.text, bytes(alert.chart_png),
                         alert.alert_id))
            return SimpleNamespace(delivered=True, detail="ok",
                                   mode="live", channel="email")

    signal = SimpleNamespace(
        index=500, timestamp="2026-12-14 12:00", direction=1,
        score=78.0, kind="sweep_reversal", is_golden=True,
        entry_ref=2912.0, entry_zone=(2909.0, 2913.0),
        invalidation=2901.0, targets=[2925.0],
        factors=["CHoCH confirms"], atr=10.0)
    svc = AlertService([_Mutator(), _Capture()], cooldown_bars=24,
                       chart_renderer=lambda *a, **k: b"png")
    alert = svc.process(None, None, signal)
    assert alert is not None
    assert seen and "LONG" in seen[0][0]
    assert seen[0][1] == b"png"
    assert seen[0][2] != "EVIL"
    # Retry of the same identity is suppressed: no duplicate dispatch.
    assert svc.process(None, None, signal) is None
    assert len(seen) == 1


# ------------------------------------------- composed rehearsal
def test_composed_mirror_rehearsal(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "8858363750")
    sess = _Session()
    sender = _sender(sess)
    # Signal with owner buttons: recipient copy, no buttons.
    sender.send_text("✅ TAKE — pb LONG", mirror=True,
                     reply_markup=_MARKUP)
    # Status / warning / recap / UNKNOWN: owner only even mirror=True.
    for text in ("📊 MT5 ENGINE STATUS\npositions: 0",
                 "⚠️ feed stale — warning",
                 "📅 MT5 daily recap",
                 "⚪ • UNKNOWN XAUUSD — score unknown",
                 "GOLD · UNKNOWN — LOW RISK — PROPOSED"):
        sender.send_text(text, mirror=True, reply_markup=_MARKUP)
    # Truthy junk mirror flags never fan out.
    for junk in (1, "yes", [True]):
        sender.send_text("MT5 FILL pb", mirror=junk)
    assert sess.chats == [OWNER, "8858363750"] + [OWNER] * 8
    assert "reply_markup" in sess.calls[0].payload
    assert "reply_markup" not in sess.calls[1].payload


def test_retry_duplicate_owner_attempts_mirror_once():
    sess = _Session(script=[_Resp(status=500, body={"ok": False}),
                            _Resp(), _Resp()])
    sender = _sender(sess, max_retries=1)
    res = sender.send_text("MT5 FILL pb", mirror=True)
    assert res.delivered is True
    # Owner: failed attempt + retry.  Recipient: exactly one copy.
    assert sess.chats == [OWNER, OWNER, RECIPIENT]
