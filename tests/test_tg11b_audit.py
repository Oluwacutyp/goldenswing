"""tg11b mirror-routing degenerate audit, beyond tg10b.

Fresh shapes: direct sends to the mirror (no mirror flag, junk
mirror flag, respelled chat id) carrying status/recap/UNKNOWN/
balance content; UNKNOWN-direction synonyms appended to a signal;
account/credential vocabulary tg10b did not name; separator-
threaded, Cherokee, spaced-base64, spaced-hex, unicode-escape,
quoted-printable, Atbash/Caesar/ROT47/morse sensitive words;
sensitive document/photo content under a neutral caption; alert
second-authorship fields contradicting the signal text; a bearer
token split across outcome-unknown / multipart-partial / markup /
cross-instance / evicted / tiny-fragment sends; forged
second-authorship command fields; outcome-unknown claim synonyms
releasing a callback claim.  Mocked network only; scratch only.
Secrets are assembled at runtime, never literal fixtures.
"""
import base64
from types import SimpleNamespace

import pytest

from goldenswing.alerts import telegram as tg
from goldenswing.alerts.callbacks import CallbackRegistry
from goldenswing.alerts.commands import (
    CommandContext,
    CommandRouter,
    reply_chat_for_command,
)
from goldenswing.alerts.telegram import TelegramSender

OWNER = "111"
MIRROR = "8858363750"
TOKEN = ":".join(["123456", "SECRET" + "TOKEN" + "abc"])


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


class _ReadTimeout(Exception):
    pass


class _Session:
    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = []

    def post(self, url, json=None, data=None, files=None,
             timeout=None, **kw):
        payload = json if json is not None else data
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(payload or {}), files=files))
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
    return SimpleNamespace(**base)


# -------------------------------------- direct-send bypasses

@pytest.mark.parametrize("text", [
    "Status: balance 5000", "Daily recap: equity 9000",
    "⚪ UNKNOWN XAUUSD", "MT5 ENGINE STATUS", "Balance 5000",
    "Statement 5000", "Direction: UNKNOWN",
])
@pytest.mark.parametrize("mirror", [False, 1, "yes", None])
def test_direct_sensitive_to_mirror_refused(text, mirror):
    sess = _Session()
    res = _sender(sess).send_text(
        text, mirror=mirror, chat_id="+08858363750")
    assert res.delivered is False
    assert sess.chats == []


def test_direct_sensitive_to_group_and_arbitrary_refused():
    for chat in ("-100123", "999888"):
        sess = _Session()
        res = _sender(sess).send_text(
            "Status: balance 5000", chat_id=chat)
        assert res.delivered is False, chat
        assert sess.chats == [], chat


def test_direct_photo_document_sensitive_refused(tmp_path):
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Daily recap", chat_id=MIRROR)
    assert res.delivered is False and sess.chats == []
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG", "Chart", filename="daily_recap.png",
        chat_id=MIRROR)
    assert res.delivered is False and sess.chats == []
    doc = tmp_path / "journal.db"
    doc.write_bytes(b"rows")
    sess = _Session()
    res = _sender(sess).send_document(
        str(doc), caption="Journal export", chat_id=MIRROR)
    assert res.delivered is False and sess.chats == []


def test_direct_neutral_welcome_and_owner_status_still_send():
    sess = _Session()
    snd = _sender(sess)
    assert snd.send_text(
        "Welcome — signals and trade lifecycle only.",
        chat_id=MIRROR).delivered
    assert snd.send_text(
        "Status: balance 5000", chat_id=OWNER).delivered
    assert snd.send_text("MT5 FILL pb +1", mirror=True).delivered
    assert sess.chats == [MIRROR, OWNER, OWNER, MIRROR]


# -------------------------------------- UNKNOWN never mirrors

@pytest.mark.parametrize("text", [
    "MT5 FILL pb direction unknown",
    "MT5 FILL pb direction unclear",
    "🟢 ▲ LONG XAUUSD\nDirection: UNKNOWN",
    "🟢 ▲ LONG XAUUSD\nDirection: undetermined",
    "✅ TAKE XAUUSD side unknown",
    "✅ TAKE XAUUSD bias neutral",
    "✅ TAKE XAUUSD no bias",
])
def test_unknown_direction_appended_never_mirrors(text):
    sess = _Session()
    res = _sender(sess).send_text(text, mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], text


@pytest.mark.parametrize("caption", [
    "Direction: unclear", "Direction: undetermined",
    "Side: unknown", "Bias: neutral", "No bias",
    "Undecided", "Indeterminate",
])
def test_unknown_caption_never_mirrors(caption):
    sess = _Session()
    _sender(sess).send_photo(b"\x89PNG", caption, mirror=True)
    assert sess.chats == [OWNER], caption


# -------------------------------------- synonym vocabulary

@pytest.mark.parametrize("word", [
    "statement 5000", "ledger 5000", "exposure 5000",
    "liquidation 5000", "solvency 5000", "treasury 5000",
    "reserves 5000", "collateral 5000", "confidential notes",
    "salary 5000", "revenue 5000", "billing 5000",
    "invoice 5000", "recovery code 123456",
    "verification pin 1234", "tax 5000",
])
def test_synonym_sensitive_never_mirrors(word):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb +1 {word}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], word


@pytest.mark.parametrize("caption", [
    "Statement", "Ledger", "Exposure report", "Confidential",
    "Internal report", "Personal notes", "Restricted",
    "Account statement", "Treasury", "Collateral",
])
def test_synonym_caption_never_mirrors(caption):
    sess = _Session()
    _sender(sess).send_photo(b"\x89PNG", caption, mirror=True)
    assert sess.chats == [OWNER], caption


# -------------------------------------- respelled / encoded

def _encoded_variants():
    raw = b"balance 5000"
    blob = base64.b64encode(raw).decode()
    return [
        blob[:8] + " " + blob[8:],
        blob[:8] + "\n" + blob[8:],
        blob[::-1],
        " ".join(f"{b:02x}" for b in raw),
        ":".join(f"{b:02x}" for b in raw),
        "".join(f"0x{b:02x}" for b in raw),
        "".join(f"\\u{b:04x}" for b in raw),
        "".join(f"={b:02X}" for b in raw),
        "yzozmxv 5000",                    # atbash balance
        "edodqfh 5000",                    # caesar+3 balance
        "32=2?46 d___",                    # rot47 balance 5000
        "-... .- .-.. .- -. -.-. . 5000",  # morse balance
        "b.a.l.a.n.c.e 5000",
        "b_a_l_a_n_c_e 5000",
        "b/a/l/a/n/c/e 5000",
        "(b)(a)(l)(a)(n)(c)(e) 5000",
        "ᏴᎪᏞᎪᏁᏟᎬ 5000",                  # Cherokee lookalikes
    ]


@pytest.mark.parametrize("blob", _encoded_variants())
def test_encoded_sensitive_never_mirrors(blob):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb +1 {blob}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], blob


# -------------------------------------- attachment content

def test_document_content_sensitive_never_mirrors(tmp_path):
    doc = tmp_path / "signal.html"
    doc.write_bytes(
        b"<html>Balance: 5000 Equity: 9000 Daily recap</html>")
    sess = _Session()
    res = _sender(sess).send_document(
        str(doc), caption="Signal view", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send_document(
        str(doc), caption="Signal view", chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == []


def test_photo_bytes_sensitive_never_mirrors():
    sess = _Session()
    res = _sender(sess).send_photo(
        b"\x89PNG tEXt Balance: 5000", "Chart panel",
        mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER]


def test_honest_signal_document_still_mirrors(tmp_path):
    doc = tmp_path / "signal.html"
    doc.write_bytes(
        b"<html><style>.x{margin:0}</style>LONG XAUUSD "
        b"entry 2400 target 2420 status filled</html>")
    sess = _Session()
    res = _sender(sess).send_document(
        str(doc), caption="Signal view", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]


# -------------------------------------- second authorship

@pytest.mark.parametrize("over", [
    {"direction": -1},                      # text says LONG
    {"kind": "neutral"},
    {"forecast_note": "balance 5000"},
    {"factors": ["balance 5000"]},
    {"author": MIRROR},
    {"sender": MIRROR},
    {"source": "unknown"},
    {"chat_id": MIRROR},
    {"owner_id": MIRROR},
    {"mirror": False},
    {"side": "SHORT"},
    {"direction_label": "UNKNOWN"},
    {"signal_direction": 0},
    {"bias": "neutral"},
])
def test_alert_second_field_never_mirrors(over):
    sess = _Session()
    res = _sender(sess).send(_alert(**over))
    assert res.delivered is True
    assert sess.chats == [OWNER], over


def test_honest_alert_still_mirrors():
    sess = _Session()
    res = _sender(sess).send(_alert())
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR]


def _update(msg_extra=None, update_extra=None, text="/status"):
    msg = {"text": text,
           "from": {"id": OWNER, "is_bot": False},
           "chat": {"id": OWNER, "type": "private"}}
    if msg_extra:
        msg.update(msg_extra)
    upd = {"update_id": 1, "message": msg}
    if update_extra:
        upd.update(update_extra)
    return upd


@pytest.mark.parametrize("field", [
    "actor", "sent_by", "posted_by", "on_behalf_of",
    "real_sender", "original_sender", "source_user",
    "source_chat", "telegram_id", "account_id", "originator",
    "principal", "sender_user", "author_id", "member",
    "participant",
])
def test_forged_authorship_field_never_dispatches(field):
    router = CommandRouter(owner_chat_id=OWNER,
                           owner_user_id=OWNER)
    res, _chat = router.dispatch(
        _update(msg_extra={field: MIRROR}), CommandContext())
    assert res is None, field
    res, _chat = router.dispatch(
        _update(update_extra={field: MIRROR}), CommandContext())
    assert res is None, field


def test_genuine_fields_still_dispatch():
    router = CommandRouter(owner_chat_id=OWNER,
                           owner_user_id=OWNER)
    for extra in ({"reply_to_message": {"text": "x"}},
                  {"sender_boost_count": 2},
                  {"external_reply": {"chat": {"id": -100}}},
                  {"quote": {"text": "x"}}):
        res, chat = router.dispatch(
            _update(msg_extra=extra), CommandContext())
        assert res is not None and chat == OWNER, extra


def test_sensitive_reply_owner_dm_only():
    assert reply_chat_for_command(
        "/status", MIRROR, OWNER, OWNER) == OWNER
    assert reply_chat_for_command(
        "/status", "-100123", OWNER, OWNER) == OWNER
    assert reply_chat_for_command(
        "/frobnicate", MIRROR, OWNER, OWNER) == OWNER
    assert reply_chat_for_command(
        "/status", MIRROR, None, None) is None


# -------------------------------------- split secret

def test_split_secret_outcome_unknown_never_completes():
    # Neutral token spelling: the shared TOKEN carries a
    # sensitive word and would refuse at the vocabulary gate
    # before the outcome-unknown claim is exercised.
    token = ":".join(["111222", "OUTCOME" + "UNKNOWN" + "abc"])
    half = len(token) // 2
    sess = _Session(script=[_ReadTimeout("slow")])
    snd = _sender(sess, bot_token=token)
    assert snd.send_text(
        "hi " + token[:half], chat_id=MIRROR).delivered is False
    res = snd.send_text("hi " + token[half:], chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == [MIRROR]


def test_split_secret_multipart_partial_never_completes():
    token = ":".join(["333444", "MULTIPART" + "PARTIAL" + "def"])
    half = len(token) // 2
    sess = _Session(script=[_Resp(), _Resp(400)])
    snd = _sender(sess, bot_token=token)
    long_text = "hi " + token[:half] + "\n" + "\n".join(
        f"line {i} filler text here" for i in range(400))
    assert snd.send_text(
        long_text, chat_id=MIRROR).delivered is False
    res = snd.send_text("hi " + token[half:], chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats.count(MIRROR) == 2


def test_split_secret_cross_instance_never_completes():
    # A fresh token spelling: the cross-instance registry is
    # process-wide, so this rehearsal must not inherit halves
    # recorded by neighbouring tests under the shared TOKEN.
    token = ":".join(["654321", "CROSS" + "INSTANCE" + "xyz"])
    half = len(token) // 2
    sess = _Session()
    first = _sender(sess, bot_token=token)
    second = _sender(sess, bot_token=token)
    assert first.send_text(
        "hi " + token[:half], chat_id=MIRROR).delivered
    res = second.send_text("hi " + token[half:], chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == [MIRROR]


def test_split_secret_benign_sends_do_not_evict():
    token = ":".join(["777888", "EVICTION" + "PROOF" + "qrs"])
    half = len(token) // 2
    sess = _Session()
    snd = _sender(sess, bot_token=token)
    assert snd.send_text(
        "hi " + token[:half], chat_id=MIRROR).delivered
    for i in range(12):
        assert snd.send_text(
            f"benign note {i}", chat_id=MIRROR).delivered
    res = snd.send_text("hi " + token[half:], chat_id=MIRROR)
    assert res.delivered is False


def test_split_secret_tiny_fragments_never_complete():
    token = ":".join(["999000", "TINYFRAG" + "MENT" + "wxy"])
    sess = _Session()
    snd = _sender(sess, bot_token=token)
    skeleton = token.replace(":", "")
    frags = [skeleton[i:i + 4]
             for i in range(0, len(skeleton), 4)]
    results = [snd.send_text("x " + frag, chat_id=MIRROR).delivered
               for frag in frags]
    # The completing fragment refuses; the token never lands
    # whole at the recipient.
    assert not all(results)
    assert sess.chats.count(MIRROR) < len(frags)


def test_split_secret_markup_never_completes():
    token = ":".join(["555444", "MARKUP" + "SPLIT" + "zab"])
    half = len(token) // 2
    markup = {"inline_keyboard": [[
        {"text": token[half:], "callback_data": "x"}]]}
    sess = _Session()
    snd = _sender(sess, bot_token=token)
    # Same send: half in text, half in the button (group keeps
    # its keyboard).
    res = snd.send_text("hi " + token[:half], chat_id="-100123",
                        reply_markup=markup)
    assert res.delivered is False
    assert sess.chats == []
    # Across sends: button half first, text half second.
    assert snd.send_text(
        "hi", chat_id="-100123",
        reply_markup=markup).delivered
    res = snd.send_text("hi " + token[:half], chat_id="-100123")
    assert res.delivered is False


# -------------------------------------- claim release / replay

@pytest.mark.parametrize("reply", [
    "⛔ EXECUTE a1 refused — result unknown",
    "⛔ EXECUTE a1 refused — delivery unconfirmed",
    "⛔ EXECUTE a1 refused — may have landed",
    "⛔ EXECUTE a1 refused — outcome uncertain",
    "⛔ EXECUTE a1 refused — fill in doubt",
    "⛔ EXECUTE a1 refused — not confirmed",
])
def test_outcome_unknown_synonym_keeps_claim(reply):
    calls = []
    registry = CallbackRegistry()
    registry.register(SimpleNamespace(handle=lambda action, alert: (
        calls.append(action), reply)[1]))
    alerts = {"a1": object()}
    first = registry.dispatch(
        "gs:execute:a1", alerts, owner_ok=True)
    second = registry.dispatch(
        "gs:execute:a1", alerts, owner_ok=True)
    assert first.handled is True
    assert second.handled is False
    assert len(calls) == 1, reply


# -------------------------------------- composed

def test_composed_tg11b_only_honest_fill_mirrors(tmp_path):
    sess = _Session()
    snd = _sender(sess)
    assert snd.send_text("MT5 FILL pb +1", mirror=True).delivered
    assert snd.send_text(
        "MT5 FILL pb statement 5000", mirror=True).delivered
    assert snd.send_text(
        "Daily recap", chat_id=MIRROR).delivered is False
    assert snd.send(_alert(direction=-1)).delivered
    doc = tmp_path / "signal.html"
    doc.write_bytes(b"Balance: 5000")
    assert snd.send_document(
        str(doc), caption="Signal view", mirror=True).delivered
    assert sess.chats.count(MIRROR) == 1
    assert sess.chats.count(OWNER) == 4
