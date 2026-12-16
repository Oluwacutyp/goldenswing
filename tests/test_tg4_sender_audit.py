"""tg4 sender audit: service dedupe races/guards, outbox races/caps,
mirror only on owner success, caps, retry structure, sanitizers."""
import json
import re
import threading
import time
from types import SimpleNamespace

import pytest

from goldenswing.alerts import outbox as outbox_mod
from goldenswing.alerts.model import Alert, SendResult
from goldenswing.alerts.outbox import write_alert
from goldenswing.alerts.service import AlertService
from goldenswing.alerts.telegram import (
    ErrorDeduper,
    TelegramSender,
    inline_keyboard,
)

OWNER = "111"
RECIPIENT = "999"
TOKEN = "123456:SECRET-TOKEN-XYZ"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", RECIPIENT)


class _Resp:
    def __init__(self, status=200, body=None, ctype="application/json",
                 header_key="content-type", bad_json=False):
        self.status_code = status
        self.headers = {header_key: ctype}
        self._body = {"ok": True, "result": {"message_id": 7}} \
            if body is None else body
        self._bad = bad_json

    def json(self):
        if self._bad:
            raise ValueError("not json")
        return self._body


class _Session:
    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = []

    def post(self, url, json=None, data=None, files=None, timeout=None):
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(json or data or {}), files=files))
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


def _signal(**kw):
    base = {
        "index": 500, "timestamp": "2026-12-14 12:00", "direction": 1,
        "score": 78.0, "kind": "sweep_reversal", "is_golden": True,
        "entry_ref": 2912.0, "entry_zone": (2909.0, 2913.0),
        "invalidation": 2901.0, "targets": [2925.0],
        "factors": ["CHoCH confirms"], "atr": 10.0}
    base.update(kw)
    return SimpleNamespace(**base)


class _StubSender:
    def __init__(self):
        self.sent = []

    def send(self, alert):
        self.sent.append(alert.alert_id)
        return SendResult("stub", True, "live", "ok")


def _svc(senders, **kw):
    kw.setdefault("chart_renderer", lambda *a, **k: b"png")
    return AlertService(senders, **kw)


# ---------------------------------------------------------- 1 service
def test_service_concurrent_identical_sends_once():
    entered = threading.Event()

    def render(*a, **k):
        entered.set()
        time.sleep(0.15)
        return b"png"

    sender = _StubSender()
    svc = _svc([sender], chart_renderer=render)
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(
            svc.process(None, None, _signal(index=500))))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert len(sender.sent) == 1
    assert sum(r is not None for r in results) == 1


def test_service_render_failure_rolls_back_claim():
    sender = _StubSender()
    calls = {"n": 0}

    def render(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("chart boom")
        return b"png"

    svc = _svc([sender], chart_renderer=render)
    with pytest.raises(RuntimeError):
        svc.process(None, None, _signal(index=500))
    assert svc.process(None, None, _signal(index=500)) is not None
    assert len(sender.sent) == 1


def test_service_sender_raising_channel_mode_isolated():
    class Bad:
        @property
        def channel(self):
            raise RuntimeError("channel boom")

        @property
        def mode(self):
            raise RuntimeError("mode boom")

        def send(self, alert):
            raise RuntimeError("send boom")

    good = _StubSender()
    svc = _svc([Bad(), good])
    alert = svc.process(None, None, _signal(index=500))
    assert alert is not None and len(good.sent) == 1
    assert [r.delivered for r in alert.send_results] == [False, True]


def test_service_sender_raising_attrs_on_success_and_result():
    class WeirdResult:
        @property
        def delivered(self):
            raise RuntimeError("delivered boom")

        @property
        def detail(self):
            raise RuntimeError("detail boom")

        @property
        def mode(self):
            raise RuntimeError("mode boom")

        @property
        def channel(self):
            raise RuntimeError("channel boom")

    class Weird:
        @property
        def channel(self):
            raise RuntimeError("channel boom")

        def send(self, alert):
            return WeirdResult()

    svc = _svc([Weird()])
    alert = svc.process(None, None, _signal(index=500))
    assert alert.send_results[0].delivered is False


def test_service_sender_send_property_raising_is_type_error():
    class Bad:
        @property
        def send(self):
            raise RuntimeError("send boom")

    with pytest.raises(TypeError):
        _svc([Bad()])


def test_service_duplicate_sender_object_sends_once():
    sender = _StubSender()
    svc = _svc([sender, sender])
    alert = svc.process(None, None, _signal(index=500))
    assert len(sender.sent) == 1
    assert len(alert.send_results) == 1


def test_service_instrument_alert_id_collision_disambiguated():
    sender = _StubSender()
    svc = _svc([sender], cooldown_bars=24)
    a = svc.process(None, None, _signal(index=500), instrument="XAUUSD")
    b = svc.process(None, None, _signal(index=500), instrument="XAUJPY")
    assert a is not None and b is not None
    assert a.alert_id != b.alert_id
    assert len(sender.sent) == 2


def test_service_negative_bar_refused():
    svc = _svc([_StubSender()])
    assert svc.is_duplicate("XAUUSD", 1, -1) is True
    with pytest.raises(ValueError):
        svc.process(None, None, _signal(index=-1))


def test_service_seen_bounded(monkeypatch):
    monkeypatch.setattr(AlertService, "_MAX_SEEN", 8, raising=False)
    svc = _svc([_StubSender()], cooldown_bars=1)
    for i in range(20):
        svc.process(None, None, _signal(index=500 + i * 2))
    assert len(svc._seen) <= 8
    assert len(svc._seen_ids) <= 8


# ----------------------------------------------------------- 2 outbox
def test_outbox_concurrent_same_id_different_text_one_wins(
        tmp_path, monkeypatch):
    orig = outbox_mod._atomic_write

    def slow(path, data):
        time.sleep(0.05)
        return orig(path, data)

    monkeypatch.setattr(outbox_mod, "_atomic_write", slow)
    outcomes = []

    def run(text):
        try:
            write_alert(tmp_path, _alert(text=text), "telegram")
            outcomes.append("ok")
        except Exception as exc:  # noqa: BLE001
            outcomes.append(type(exc).__name__)

    threads = [threading.Thread(target=run, args=(f"text {i}",))
               for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert outcomes.count("ok") == 1
    txt = (tmp_path / "XAU500L.telegram.txt").read_text()
    assert ("text 0" in txt) != ("text 1" in txt)


def test_outbox_corrupt_meta_recursion_and_oversized_replaced(tmp_path):
    alert = _alert()
    write_alert(tmp_path, alert, "telegram")
    meta = tmp_path / "XAU500L.json"
    meta.write_text("[" * 10000 + "]" * 10000)
    write_alert(tmp_path, alert, "telegram")   # no RecursionError
    assert json.loads(meta.read_text())["alert_id"] == "XAU500L"
    meta.write_text("x" * 300_000)
    write_alert(tmp_path, alert, "telegram")   # oversized: capped parse
    assert json.loads(meta.read_text())["alert_id"] == "XAU500L"


def test_outbox_existing_png_size_mismatch_is_conflict(tmp_path):
    (tmp_path / "XAU500L.telegram.png").write_bytes(b"different-size!")
    with pytest.raises(FileExistsError):
        write_alert(tmp_path, _alert(chart_png=b"\x00size-mismatch"),
                    "telegram")


@pytest.mark.parametrize("kw", [{"factors": ["x"] * 1000},
                                {"targets": [1.0] * 1000}])
def test_outbox_oversized_meta_payload_refused(tmp_path, kw):
    with pytest.raises((TypeError, ValueError)):
        write_alert(tmp_path, _alert(**kw), "telegram")
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------- 3 mirror owner-success
def test_mirror_not_on_primary_failure_text_photo_document(
        tmp_path):
    sess = _Session([_Resp(400, {"ok": False})])
    assert _sender(sess).send_text(
        "MT5 FILL pb", mirror=True).delivered is False
    assert sess.chats == [OWNER]

    sess = _Session([_Resp(400, {"ok": False}),
                     _Resp(400, {"ok": False})])
    assert _sender(sess).send_photo(
        b"png", "MT5 FILL pb", mirror=True).delivered is False
    assert sess.chats == [OWNER, OWNER]      # photo + text fallback

    doc = tmp_path / "r.txt"
    doc.write_text("x")
    sess = _Session([_Resp(400, {"ok": False})])
    assert _sender(sess).send_document(
        doc, caption="MT5 FILL pb", mirror=True).delivered is False
    assert sess.chats == [OWNER]


def test_mirror_not_on_partial_text_or_caption_followup_failure(
        tmp_path):
    sess = _Session([_Resp(), _Resp(400, {"ok": False})])
    res = _sender(sess).send_text("word " * 1500, mirror=True)
    assert res.delivered is False
    assert RECIPIENT not in sess.chats

    long_caption = "MT5 FILL " + "word " * 400
    sess = _Session([_Resp(), _Resp(400, {"ok": False})])
    res = _sender(sess).send_photo(b"png", long_caption, mirror=True)
    assert res.delivered is False
    assert "follow-up" in res.detail and "failed" in res.detail
    assert RECIPIENT not in sess.chats

    doc = tmp_path / "r.txt"
    doc.write_text("x")
    sess = _Session([_Resp(), _Resp(400, {"ok": False})])
    res = _sender(sess).send_document(
        doc, caption=long_caption, mirror=True)
    assert res.delivered is False
    assert RECIPIENT not in sess.chats


def test_mirror_not_on_alert_primary_failure():
    sess = _Session([_Resp(400, {"ok": False}),
                     _Resp(400, {"ok": False})])
    res = _sender(sess).send(_alert())
    assert res.delivered is False
    assert RECIPIENT not in sess.chats


def test_mirror_default_recipient_signals_only_no_buttons(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_ALERT_CHAT_IDS", raising=False)
    sess = _Session()
    markup = {"inline_keyboard": [[
        {"text": "Go", "callback_data": "x"}]]}
    _sender(sess).send_text("MT5 FILL pb", mirror=True,
                            reply_markup=markup)
    assert sess.chats == [OWNER, "8858363750"]
    assert "reply_markup" in sess.calls[0].payload
    assert "reply_markup" not in sess.calls[1].payload
    sess.calls.clear()
    _sender(sess).send(_alert(text="📅 daily recap"))
    assert sess.chats == [OWNER]
    sess.calls.clear()
    _sender(sess).send(_alert())
    assert sess.chats == [OWNER, "8858363750"]
    assert "reply_markup" not in sess.calls[1].payload


# ------------------------------------------------- 4 outbox-mode send
def _outbox_sender(tmp_path):
    return _sender(bot_token="", chat_id=None, outbox_dir=tmp_path)


def test_outbox_send_junk_and_conflict_return_false(tmp_path):
    s = _outbox_sender(tmp_path)
    assert s.mode == "outbox"
    for junk in (_alert(factors="not-a-list"),
                 _alert(entry_zone="junk"),
                 _alert(text=None),
                 _alert(chart_png="junk")):
        res = s.send(junk)
        assert res.delivered is False and res.mode == "outbox"

    class Raising:
        @property
        def text(self):
            raise RuntimeError("text boom")

    assert s.send(Raising()).delivered is False
    assert s.send(_alert()).delivered is False
    conflict = s.send(_alert(text="different thesis"))
    assert conflict.delivered is False


def test_outbox_send_identical_duplicate_detail(tmp_path):
    s = _outbox_sender(tmp_path)
    first = s.send(_alert())
    assert "wrote" in first.detail
    second = s.send(_alert())
    assert second.delivered is False
    assert "already in outbox" in second.detail
    assert not second.detail.rstrip().endswith("wrote")


# ------------------------------------------------------------- 5 caps
def test_photo_over_10mb_falls_back_to_text_pre_upload():
    sess = _Session()
    res = _sender(sess).send_photo(
        b"x" * 10_000_001, "MT5 FILL pb", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, RECIPIENT]
    assert all(c.files is None for c in sess.calls)
    assert all("sendMessage" in c.url for c in sess.calls)


def test_photo_over_10mb_no_caption_refused_no_upload():
    sess = _Session()
    res = _sender(sess).send_photo(b"x" * 10_000_001, "")
    assert res.delivered is False
    assert sess.calls == []


def test_text_parts_cap_refused_honestly_no_sends():
    sess = _Session()
    res = _sender(sess).send_text("a " * 60_000)
    assert res.delivered is False
    assert sess.calls == []
    assert "20" in res.detail


def test_recipients_capped_at_8(monkeypatch):
    monkeypatch.setenv(
        "GS_TELEGRAM_ALERT_CHAT_IDS",
        ",".join(str(1000 + i) for i in range(12)))
    s = _sender()
    assert s.extra_chat_ids == [str(1000 + i) for i in range(8)]


@pytest.mark.parametrize("markup", [
    # tg5c: row cap 16 -> 32 (real /status details hub is 19 rows);
    # 33 rows is over the house cap and drops.
    {"inline_keyboard": [[{"text": "b", "callback_data": "x"}]] * 33},
    {"inline_keyboard": [[{"text": "b", "callback_data": "x"}] * 9]},
    {"inline_keyboard": [[{"text": "b", "callback_data": "x"}] * 8
                         for _ in range(9)]},
    {"inline_keyboard": [[{"text": "b" * 65, "callback_data": "x"}]]},
    {"inline_keyboard": [[{"text": "b", "callback_data": "x",
                           "url": "https://example.com"}]]},
    {"inline_keyboard": [[{"text": "b",
                           "url": "https://e.com/" + "u" * 3000}]]},
    {"inline_keyboard": [[{"text": "b", "callback_data": "x",
                           "junk": "y" * 9000}]]},
    {"inline_keyboard": [[]]},
])
def test_markup_caps_drop_markup_text_still_sends(markup):
    sess = _Session()
    res = _sender(sess).send_text("hi", reply_markup=markup)
    assert res.delivered is True
    assert "reply_markup" not in sess.calls[0].payload


def test_markup_valid_still_rides():
    sess = _Session()
    markup = {"inline_keyboard": [[
        {"text": "Site", "url": "https://example.com"}]]}
    assert _sender(sess).send_text(
        "hi", reply_markup=markup).delivered is True
    assert "reply_markup" in sess.calls[0].payload


# ------------------------------------------------- 6 explicit junk token
@pytest.mark.parametrize("junk", ["", "   ", 123, False, b"tok"])
def test_explicit_junk_bot_token_no_env_fallback(monkeypatch, junk):
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "env-token")
    s = _sender(bot_token=junk)
    assert s.bot_token is None


def test_none_bot_token_uses_env(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "env-token")
    assert _sender(bot_token=None).bot_token == "env-token"


# ------------------------------------------------------------ 7 retry
@pytest.mark.parametrize("ctype,header_key", [
    ("Application/JSON; charset=utf-8", "Content-Type"),
    ("application/vnd.telegram+json", "content-type"),
    ("application/json;charset=utf-8", "CONTENT-TYPE"),
])
def test_content_type_case_and_json_suffix(ctype, header_key):
    sess = _Session([_Resp(ctype=ctype, header_key=header_key)])
    assert _sender(sess).send_text("hi").delivered is True
    assert len(sess.calls) == 1


def test_200_bad_json_delivered_unconfirmed_no_retry():
    sess = _Session([_Resp(bad_json=True)] * 4)
    res = _sender(sess, max_retries=3).send_text("hi")
    assert res.delivered is False
    assert len(sess.calls) == 1
    assert "unconfirmed" in res.detail


def test_skill_error_code_string_coerced(monkeypatch):
    s = _sender()
    for code, needle in (("400", "fatal"), ("429", "rate-limited")):
        proc = SimpleNamespace(
            stdout=json.dumps({"ok": False, "error_code": code,
                               "description": "x",
                               "parameters": {"retry_after": 7}}),
            stderr="", returncode=0)
        monkeypatch.setattr(
            "subprocess.run", lambda *a, _p=proc, **k: _p)
        ok, info = s._skill_attempt("https://x/sendMessage", {})
        assert ok is False and needle in str(info)


def test_retry_after_not_spoofable_via_description():
    waits = []
    sess = _Session([
        _Resp(500, {"ok": False,
                    "description": "retry_after=60s evil"}),
        _Resp()])
    res = _sender(sess, max_retries=2, backoff_base=1.0,
                  sleeper=waits.append).send_text("hi")
    assert res.delivered is True
    assert waits == [1.0]


def test_skill_retry_after_structural_only(monkeypatch):
    waits = []
    procs = [
        SimpleNamespace(
            stdout=json.dumps(
                {"ok": False, "error_code": "429",
                 "description": "retry_after=60s evil",
                 "parameters": {"retry_after": 7}}),
            stderr="", returncode=0),
        SimpleNamespace(
            stdout=json.dumps({"ok": True,
                               "result": {"message_id": 1}}),
            stderr="", returncode=0)]
    monkeypatch.setattr("subprocess.run",
                        lambda *a, **k: procs.pop(0))
    s = _sender(max_retries=2, backoff_base=1.0,
                sleeper=waits.append)
    ok, _detail = s._skill_retry("https://x/sendMessage", {})
    assert ok is True
    assert waits == [7.0]


# ------------------------------------------- 8 photo fallback markup
def test_photo_fallback_preserves_owner_markup_not_recipient():
    sess = _Session([_Resp(400, {"ok": False}), _Resp(),
                     _Resp(400, {"ok": False}), _Resp()])
    markup = {"inline_keyboard": [[
        {"text": "Go", "callback_data": "x"}]]}
    res = _sender(sess).send_photo(
        b"png", "MT5 FILL pb", reply_markup=markup, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, OWNER, RECIPIENT, RECIPIENT]
    assert "reply_markup" in sess.calls[1].payload
    assert "reply_markup" not in sess.calls[3].payload


# ------------------------------------------------- 9 inline keyboard
def test_inline_keyboard_reads_alert_id_once_guarded():
    class Flaky:
        def __init__(self):
            self.reads = 0

        @property
        def alert_id(self):
            self.reads += 1
            if self.reads > 1:
                raise RuntimeError("second read boom")
            return "XAU1L"

    flaky = Flaky()
    kb = inline_keyboard(flaky)
    assert flaky.reads == 1
    datas = [b["callback_data"] for b in kb["inline_keyboard"][0]]
    assert all(d.endswith(":XAU1L") for d in datas)

    class Raising:
        @property
        def alert_id(self):
            raise RuntimeError("boom")

    assert inline_keyboard(Raising()) == {"inline_keyboard": []}
    assert inline_keyboard(None) == {"inline_keyboard": []}


# ------------------------------------------------------ 10 token redact
def test_token_redacted_in_api_description_detail():
    sess = _Session([_Resp(400, {
        "ok": False,
        "description": f"bad token {TOKEN} /bot{TOKEN}/send"})])
    res = _sender(sess).send_text("hi")
    assert res.delivered is False
    assert TOKEN not in res.detail
    assert "SECRET" not in res.detail


# --------------------------------------------------------- 11 ctor strict
@pytest.mark.parametrize("junk", ["5", True, 0, -1, float("nan"),
                                  float("inf"), None, [5]])
def test_ctor_timeout_strict(junk):
    assert _sender(timeout=junk).timeout == 30.0


def test_ctor_timeout_valid_and_capped():
    assert _sender(timeout=5).timeout == 5.0
    assert _sender(timeout=10 ** 9).timeout == 300.0


@pytest.mark.parametrize("junk", ["2", 2.0, True, None, [2]])
def test_ctor_retries_strict(junk):
    assert _sender(max_retries=junk).max_retries == 3


def test_ctor_retries_clamped_and_sleeper_guarded():
    assert _sender(max_retries=-5).max_retries == 0
    assert _sender(max_retries=99).max_retries == 10
    sess = _Session([_Resp(500, {"ok": False}), _Resp()])
    s = _sender(sess, max_retries=1, backoff_base=0.0,
                sleeper="not-callable")
    assert s.send_text("hi").delivered is True
    assert len(sess.calls) == 2


def test_ctor_backoff_strict():
    assert _sender(backoff_base="1").backoff_base == 1.0
    assert _sender(backoff_base=True).backoff_base == 1.0
    assert _sender(backoff_base=0.0).backoff_base == 0.0


# ---------------------------------------------------- 12 error deduper
def test_error_deduper_window_floor_and_last_never_backwards():
    assert ErrorDeduper(window_seconds=0.5).window_seconds == 1.0
    d = ErrorDeduper(window_seconds=10)
    assert d.should_send("boom", now=100.0) is True
    assert d.should_send("boom", now=90.0) is False
    assert d.should_send("boom", now=105.0) is False
    assert d.should_send("boom", now=111.0) is True


# --------------------------------------------------------- 13 filename
def test_photo_filename_sanitized_bounded_printable():
    sess = _Session()
    evil = "../../evil\r\nX: y " + "a" * 200 + ".png"
    assert _sender(sess).send_photo(b"png", "cap",
                                    filename=evil).delivered is True
    fname = sess.calls[0].files["photo"][0]
    assert len(fname) <= 100
    assert re.fullmatch(r"[A-Za-z0-9._-]+", fname)
    assert ".." not in fname
    sess.calls.clear()
    _sender(sess).send_photo(
        b"png", "cap", filename="evil\r\nX: y " + "a" * 200 + ".png")
    fname = sess.calls[0].files["photo"][0]
    assert len(fname) <= 100
    assert re.fullmatch(r"[A-Za-z0-9._-]+", fname)


def test_alert_filename_sanitized():
    sess = _Session()
    _sender(sess).send(_alert(alert_id="../../evil\r\nx"))
    fname = sess.calls[0].files["photo"][0]
    assert len(fname) <= 100
    assert re.fullmatch(r"[A-Za-z0-9._-]+", fname)
