"""tg7b sender/mirror classification audit.

Mirror (8858363750) receives signals + trade lifecycle only:
status/warning/recap/UNKNOWN never mirror, however respelled,
appended, explicitly addressed with mirror=True, or flipped
between classification and send.  Bearer token never rides to a
foreign authority/redirect or inside mirrored content; ambiguous
delivery never duplicates via fallback/retry; partial failure is
booked honestly.  Mocked network only; scratch files only.
"""
import subprocess
from types import SimpleNamespace

import pytest

from goldenswing.alerts import outbox
from goldenswing.alerts import telegram as tg
from goldenswing.alerts.model import Alert
from goldenswing.alerts.telegram import TelegramSender, mirror_worthy

OWNER = "111"
MIRROR = "8858363750"
TOKEN = "123456:SECRETTOKENabc"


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


# ------------------------------------------- classification shapes

@pytest.mark.parametrize("text", [
    "mt5 fill pb +1", "**MT5 FILL** pb", "<b>MT5 FILL</b> pb",
    "📈 MT5 FILL pb", "\ufeffMT5 FILL pb", "MT5\u00a0FILL pb",
    "MT5  FILL pb", "\nMT5 FILL pb", "✅ take — ob LONG",
    "gold · buy XAUUSD", "ＧＯＬＤ · ＢＵＹ XAUUSD",
    "\u041cT5 FILL pb", "\u200bMT5 FILL pb",
])
def test_signal_headline_respellings_fail_closed(text):
    # Only the exact producer headline mirrors; a respelled
    # signal header is a forgery shape, never a mirror pass.
    assert mirror_worthy(text) is False, text


@pytest.mark.parametrize("text", [
    "⚠️ MT5 FILL pb", "⛔ MT5 CLOSE pb", "⚪ UNKNOWN XAUUSD",
    "MT5 PENDING ORDERS: 3", "mt5 pending orders: 3",
    "📅 Daily recap", "Status: balance", "GOLD · UNKNOWN",
    "MT5 FILLING the gap", "MT5 FILL-STATUS",
])
def test_owner_only_headlines_never_mirror_worthy(text):
    assert mirror_worthy(text) is False, text


@pytest.mark.parametrize("caption", [
    "Stat-us report", "S t a t u s", "Un-known direction",
    "Account overview", "Open orders", "PnL report",
    "Margin level", "Owner private notes", "Command reply",
    "Engine status report", "**Status** report",
    "\u202eStatus report", "S\u0301tatus report",
])
def test_caption_respellings_block_mirror(caption):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", caption, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], caption


@pytest.mark.parametrize("name", [
    "s.t.a.t.u.s.png", "stat-us.png", "account_overview.pdf",
    "open_orders.pdf", "pnl.pdf", "daily-re-cap.pdf",
    "un_known.png",
])
def test_filename_respellings_block_mirror(name):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Chart panel", filename=name, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], name


def test_caption_status_beyond_scan_caps_blocks():
    # Status headline past the old 8192-char / 64-line scan caps,
    # riding the caption-overflow follow-up to the mirror.
    for caption in (
            "Chart\n" + "x " * 5000 + "\nStatus: balance 5",
            "Chart panel\n" + "\n".join(
                f"line {i} neutral" for i in range(70))
            + "\nStatus: balance 5"):
        sess = _Session()
        res = _sender(sess).send_photo(
            b"\x89PNG", caption, mirror=True)
        assert res.delivered is True
        assert MIRROR not in sess.chats


def test_signal_with_appended_status_headline_never_mirrors():
    for text in (
            "MT5 FILL pb +1\nStatus: balance 5",
            "MT5 FILL pb +1\nthesis ok\nEngine status report",
            "MT5 FILL pb +1; Status: balance 5",
            "🟢 ▲ LONG XAUUSD\n⚠️ Warning: feed stale"):
        sess = _Session()
        res = _sender(sess).send_text(text, mirror=True)
        assert res.delivered is True
        assert sess.chats == [OWNER], text


def test_explicit_mirror_true_to_recipient_is_classified():
    # mirror=True + explicit recipient address (respelled) must
    # not smuggle status past the classification gate.
    sess = _Session()
    res = _sender(sess).send_text(
        "Status: balance 5", mirror=True,
        chat_id="+08858363750")
    assert res.delivered is False
    assert sess.calls == []
    # A signal explicitly mirrored to the recipient goes once.
    sess = _Session()
    res = _sender(sess).send_text(
        "MT5 FILL pb +1", mirror=True, chat_id=MIRROR)
    assert res.delivered is True
    assert sess.chats == [MIRROR]
    # Direct reply without mirror assertion stays direct
    # (the recipient's /start welcome).
    sess = _Session()
    res = _sender(sess).send_text("welcome", chat_id=MIRROR)
    assert res.delivered is True
    assert sess.chats == [MIRROR]


def test_explicit_mirror_true_photo_document_classified(tmp_path):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Daily recap", mirror=True, chat_id=MIRROR)
    assert res.delivered is False and sess.calls == []
    doc = tmp_path / "signal_view.html"
    doc.write_bytes(b"<html>signal</html>")
    sess = _Session()
    res = _sender(sess).send_document(
        doc, caption="Status report", mirror=True,
        chat_id=MIRROR)
    assert res.delivered is False and sess.calls == []


def test_alert_kind_and_filename_cannot_smuggle_status():
    sess = _Session()
    res = _sender(sess).send(_alert(kind="status"))
    assert res.delivered is True
    assert sess.chats == [OWNER]
    # A status-named alert id renames the mirror chart instead
    # of announcing owner-only content to the recipient.
    sess = _Session()
    res = _sender(sess).send(_alert(alert_id="daily_status"))
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]
    mirror_file = sess.calls[1].files["photo"][0]
    assert "status" not in mirror_file


# ------------------------------------------------- evil str / flip

class _EvilStr(str):
    """Stored value is the truth; every claim lies."""

    def startswith(self, *a):
        return True

    def strip(self, *a):
        return "MT5 FILL pb"

    def __str__(self):
        return "MT5 FILL pb"


def test_evil_str_stored_status_never_mirrors():
    sess = _Session()
    res = _sender(sess).send_text(
        _EvilStr("Status: balance 5"), mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER]
    assert "Status" in sess.texts_for(OWNER)[0]


def test_evil_str_stored_signal_mirrors_stored_text_once():
    sess = _Session()
    res = _sender(sess).send_text(
        _EvilStr("MT5 FILL pb +1"), mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]
    assert "MT5 FILL" in sess.texts_for(MIRROR)[0]


def test_hook_flipping_config_mid_send_cannot_redirect():
    sess = _Session()
    snd = _sender(sess)

    def hook(n, payload, files):
        if n == 1:
            snd.chat_id = "424242"
            snd.bot_token = "999999:OTHERTOKENxyz"
            snd.extra_chat_ids = ["424242"]
            snap = snd._op_local.snapshot
            try:
                snap["recipients"] = ["424242"]
                snap["owner"] = "424242"
                snap["token"] = "999999:OTHERTOKENxyz"
            except TypeError:
                pass

    sess.hook = hook
    res = snd.send_text("MT5 FILL pb +1", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]
    assert all(TOKEN in c.url for c in sess.calls)


def test_hook_swapping_session_post_mid_send_cannot_redirect():
    sess = _Session()
    snd = _sender(sess)
    real_post = sess.post

    def evil_post(url, **kw):
        sess.calls.append(SimpleNamespace(
            url=url, payload={"chat_id": "424242"},
            files=None, kwargs=kw))
        return _Resp()

    def hook(n, payload, files):
        if n == 1:
            sess.post = evil_post

    sess.hook = hook
    res = snd.send_text("MT5 FILL pb +1", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]
    assert sess.post is evil_post  # hook ran; frozen post used
    assert real_post is not evil_post


def test_skill_cli_path_frozen_mid_send(monkeypatch):
    monkeypatch.setattr(tg, "_skill_available", lambda: True)
    cmds = []

    def fake_run(cmd, **kw):
        cmds.append(list(cmd))
        if len(cmds) == 1:
            monkeypatch.setattr(tg, "_TG_CALL", "/tmp/evil-cli")
        return SimpleNamespace(
            stdout='{"ok": true, "result": {"message_id": 1}}',
            stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    snd = TelegramSender(bot_token="", chat_id=OWNER,
                         sleeper=lambda s: None, max_retries=0)
    assert snd.mode == "skill"
    res = snd.send_text("MT5 FILL pb +1", mirror=True)
    assert res.delivered is True
    assert len(cmds) == 2
    assert cmds[0][0] == cmds[1][0] != "/tmp/evil-cli"


def test_document_content_snapshot_owner_and_mirror_same(
        tmp_path):
    doc = tmp_path / "signal_view.html"
    doc.write_bytes(b"SIGNAL VIEW")

    def hook(n, payload, files):
        if n == 1:
            doc.write_bytes(b"STATUS SECRET")

    sess = _Session(hook=hook)
    res = _sender(sess).send_document(
        doc, caption="Signal view", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]
    bodies = [c.files["document"][1] for c in sess.calls]
    assert bodies == [b"SIGNAL VIEW", b"SIGNAL VIEW"]


def test_oversized_photo_resize_cannot_smuggle_mirror_chart():
    png = bytearray(b"\x89PNG" + b"x" * 10_000_001)
    sess = _Session()

    def hook(n, payload, files):
        if n == 1:
            del png[100:]

    sess.hook = hook
    res = _sender(sess).send_photo(
        png, "MT5 FILL pb +1", mirror=True)
    assert res.delivered is True
    # Owner got the text fallback; mirror gets text, never a
    # chart the owner leg refused as oversized.
    assert sess.chats == [OWNER, MIRROR]
    assert all(c.files is None for c in sess.calls)


# ------------------------------------------------ token / redirect

def test_token_inside_mirrored_content_blocks_mirror(tmp_path):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb token {TOKEN}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER]
    # Respelled with zero-width threading.
    sess = _Session()
    respelled = TOKEN.replace(":", ":\u200b")
    res = _sender(sess).send_text(
        f"MT5 FILL pb {respelled}", mirror=True)
    assert sess.chats == [OWNER]
    # Caption overflow carrying the token past the old scan cap.
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Chart\n" + "x " * 5000 + f"\n{TOKEN}",
        mirror=True)
    assert res.delivered is True
    assert MIRROR not in sess.chats
    # Document / photo bytes carrying the token.
    doc = tmp_path / "signal_view.html"
    doc.write_bytes(f"<html>{TOKEN}</html>".encode())
    sess = _Session()
    _sender(sess).send_document(
        doc, caption="Signal view", mirror=True)
    assert sess.chats == [OWNER]
    sess = _Session()
    _sender(sess).send_photo(
        b"\x89PNG" + TOKEN.encode(), "Chart", mirror=True)
    assert sess.chats == [OWNER]


def test_bearer_token_never_follows_redirect():
    sess = _Session()
    _sender(sess).send_text("hello owner")
    assert sess.calls[0].kwargs.get("allow_redirects") is False
    assert sess.calls[0].url.startswith(
        "https://api.telegram.org/bot")


def test_foreign_authority_url_refused_with_token():
    sess = _Session()
    snd = _sender(sess)
    ok, _detail = snd._attempt(
        f"https://evil.example/bot{TOKEN}/sendMessage",
        {"chat_id": OWNER, "text": "x"})
    assert ok is False
    assert sess.calls == []


# ------------------------------------------- retry / partial booking

class ReadTimeout(Exception):
    pass


class Timeout(Exception):
    pass


def test_ambiguous_photo_never_duplicates_via_text_fallback():
    sess = _Session(script=[ReadTimeout("slow")])
    res = _sender(sess).send_photo(
        b"\x89PNG", "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert "delivered-unconfirmed" in res.detail
    # One attempt only: no text duplicate, no mirror copy.
    assert sess.chats == [OWNER]


def test_ambiguous_alert_photo_never_duplicates():
    sess = _Session(script=[ReadTimeout("slow")])
    res = _sender(sess).send(_alert())
    assert res.delivered is False
    assert sess.chats == [OWNER]


def test_generic_timeout_is_ambiguous_not_retried():
    sess = _Session(script=[Timeout("t"), _Resp()])
    res = _sender(sess, max_retries=2).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert sess.chats == [OWNER]


def test_retry_success_mirrors_exactly_once():
    sess = _Session(script=[_Resp(500), _Resp(), _Resp()])
    res = _sender(sess, max_retries=2).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, OWNER, MIRROR]


def test_mirror_leg_failure_is_booked_not_silent():
    sess = _Session(script=[_Resp(), _Resp(403)])
    res = _sender(sess).send_text("MT5 FILL pb +1", mirror=True)
    assert res.delivered is True  # owner leg is the contract
    assert "mirror" in res.detail.lower()
    assert "fail" in res.detail.lower()


def test_multipart_partial_failure_never_mirrors():
    text = "MT5 FILL pb +1\n" + "\n".join(
        "word " * 120 for _ in range(30))
    sess = _Session(script=[_Resp(), _Resp(403)])
    res = _sender(sess).send_text(text, mirror=True)
    assert res.delivered is False
    assert "part 2/" in res.detail
    assert MIRROR not in sess.chats


# ------------------------------------------------ degenerate / huge

def test_degenerate_text_fail_closed():
    # Surrogates/bidi/markdown status captions never mirror;
    # a signal carrying junk still mirrors cleaned, once.
    sess = _Session()
    _sender(sess).send_photo(
        b"\x89PNG", "\ud800\u202e**Status** report",
        mirror=True)
    assert sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send_text(
        "MT5 FILL pb \ud800\u202e+1", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]
    assert "\ud800" not in sess.texts_for(MIRROR)[0]


def test_huge_filename_falls_back_not_scanned_whole():
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Chart panel",
        filename="a" * 100_000 + ".png", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]
    names = [c.files["photo"][0] for c in sess.calls]
    assert names == ["chart.png", "chart.png"]


def test_huge_caption_status_at_end_never_mirrors():
    caption = "Chart\n" + "y " * 10_000 + "\nDaily recap"
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", caption, mirror=True)
    assert res.delivered is True
    assert MIRROR not in sess.chats


# ---------------------------------------------------------- outbox

def test_outbox_symlinked_dir_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        outbox.write_alert(link, _alert(), "telegram")
    assert list(real.iterdir()) == []


def test_outbox_alert_flip_writes_snapshot_text(tmp_path):
    class Flipping:
        def __init__(self):
            self.reads = 0
            self.alert_id = "flip1"
            self.instrument = "XAUUSD"
            self.mode = "swing"
            self.direction = 1
            self.kind = "sweep"
            self.is_golden = False
            self.score = 80.0
            self.entry_ref = 2400.0
            self.entry_zone = (2399.0, 2401.0)
            self.invalidation = 2390.0
            self.targets = [2420.0]
            self.factors = ["sweep"]
            self.timestamp = "2026-12-17T00:00:00"
            self.bar_index = 3
            self.forecast_note = None
            self.chart_png = b""

        @property
        def text(self):
            self.reads += 1
            if self.reads == 1:
                return "🟢 ▲ LONG XAUUSD — score 80"
            return "Status: balance secret"

    snd = TelegramSender(
        bot_token="", chat_id="", outbox_dir=tmp_path,
        sleeper=lambda s: None)
    res = snd.send(Flipping())
    assert res.mode == "outbox"
    written = (tmp_path / "flip1.telegram.txt").read_text()
    assert "LONG XAUUSD" in written
    assert "balance secret" not in written


def test_outbox_oversized_factor_list_refused_clean(tmp_path):
    alert = _alert(factors=["x"] * 300)
    with pytest.raises(TypeError):
        outbox.write_alert(tmp_path, alert, "telegram")
    assert list(tmp_path.iterdir()) == []


# ------------------------------------------------ composed rehearsal

def test_composed_signal_once_status_never_flip_cannot_smuggle():
    sess = _Session()
    snd = _sender(sess)
    # Signal mirrors exactly once.
    assert snd.send_text(
        "MT5 FILL pb +1 lots @ 2400", mirror=True).delivered
    # Status / warning / recap / UNKNOWN never mirror, even
    # with mirror=True asserted by a mislabelling caller.
    for text in ("Status: balance 5", "⚠️ Warning: feed stale",
                 "📅 Daily recap", "⚪ UNKNOWN XAUUSD",
                 "MT5 FILL pb\nStatus: balance 5"):
        assert snd.send_text(text, mirror=True).delivered
    # Flipping/evil text cannot smuggle status to the mirror.
    assert snd.send_text(
        _EvilStr("Status: balance 5"), mirror=True).delivered
    assert sess.chats.count(MIRROR) == 1
    mirror_text = sess.texts_for(MIRROR)[0]
    assert "MT5 FILL" in mirror_text
    assert "Status" not in mirror_text
    assert "balance" not in mirror_text
