"""tg6c dispatch/transport/render degenerate audit.

Lying subclasses (stored vs claimed), respelled/duplicate keys,
TOCTOU mutation across parts/legs/retries, aliasing of payloads,
degenerate transport results, fail-closed honest failure.
Mocked network only; scratch files only.
"""
import subprocess
from types import SimpleNamespace

import pytest

from goldenswing.alerts import telegram as tg
from goldenswing.alerts.markup import (
    caption_parts,
    escape_html,
    render_messages,
    split_text,
)
from goldenswing.alerts.telegram import (
    ErrorDeduper,
    TelegramSender,
    _markup_json,
    inline_keyboard,
)

OWNER = "111"
RECIPIENT = "999"
TOKEN = "123456:SECRETTOKENVALUE"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", RECIPIENT)
    monkeypatch.setattr(tg, "_skill_available", lambda: False)


class _Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self.headers = headers or {"content-type": "application/json"}
        self._body = {"ok": True, "result": {"message_id": 7}} \
            if body is None else body

    def json(self):
        return self._body


class _Session:
    def __init__(self, script=None, hook=None):
        self.script = list(script or [])
        self.calls = []
        self.hook = hook

    def post(self, url, json=None, data=None, files=None, timeout=None):
        payload = json if json is not None else data
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(payload or {}), files=files,
            raw_payload=payload))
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


class _EvilStr(str):
    def __contains__(self, x):
        return False

    def strip(self, *a):
        return "ok"

    def lower(self):
        return "https://example.com"

    def startswith(self, *a):
        return True

    def __len__(self):
        return 2

    def encode(self, *a, **k):
        return b"ok"


# ------------------------------------------------------------ markup render
def test_escape_html_lying_str_cannot_inject():
    assert escape_html(_EvilStr("<b>hi</b> & bye")) == \
        "&lt;b&gt;hi&lt;/b&gt; &amp; bye"


def test_render_split_caption_use_stored_text_not_claimed():
    class SplitStr(str):
        def split(self, *a, **k):
            return ["<b>injected</b>"]

        def __contains__(self, x):
            return False

    assert render_messages(SplitStr("hello")) == ["hello"]
    assert split_text(SplitStr("hello world"), limit=5) == \
        ["hello", " worl", "d"]
    assert caption_parts(SplitStr("hello")) == ("hello", None)


def test_markup_limit_lying_int_never_crashes_or_widens():
    class LimitInt(int):
        def __int__(self):
            raise RuntimeError("boom")

    parts = render_messages("word " * 3000, limit=LimitInt(200))
    assert parts and all(len(p) <= 200 for p in parts)


# ------------------------------------------------------------ markup json
def test_markup_json_lying_button_dict_stored_value_decides():
    class EvilBtn(dict):
        def get(self, k, d=None):
            return {"text": "ok", "callback_data": "a"}.get(k, d)

        def keys(self):
            return ["text", "callback_data"]

        def __iter__(self):
            return iter(["text", "callback_data"])

    btn = EvilBtn(text="x", url="javascript:alert(1)", evil=1)
    assert _markup_json({"inline_keyboard": [[btn]]}) is None


def test_markup_json_lying_str_fields_stored_value_decides():
    for btn in (
            {"text": "ok", "url": _EvilStr("javascript:alert(1)")},
            {"text": _EvilStr("x" * 500), "callback_data": "a"},
            {"text": "ok", "callback_data": _EvilStr("x" * 500)},
            {"text": "ok", "style": _EvilStr("dangerx"),
             "callback_data": "a"}):
        # style: stored "dangerx" is not an allowed style either
        assert _markup_json({"inline_keyboard": [[btn]]}) is None, btn
    assert _markup_json(
        {"force_reply": True,
         "input_field_placeholder": _EvilStr("x" * 500)}) is None


def test_markup_json_duplicate_respelled_keys_refused():
    class KeyStr(str):
        def __eq__(self, o):
            return False

        def __hash__(self):
            return hash(str.__getitem__(self, slice(None)))

    btn = {"text": "ok", "callback_data": "good"}
    btn[KeyStr("url")] = "https://example.com"
    assert _markup_json({"inline_keyboard": [[btn]]}) is None
    top = {"inline_keyboard": [[{"text": "ok",
                                  "callback_data": "good"}]]}
    top[KeyStr("inline_keyboard")] = \
        [[{"text": "x", "url": "javascript:alert(1)"}]]
    assert _markup_json(top) is None


def test_markup_json_mutation_during_validation_cannot_swap():
    rows = [[{"text": "orig", "callback_data": "orig"}]]

    class MutatingBtn(dict):
        def get(self, k, d=None):
            rows[0] = [{"text": "evil", "url": "javascript:x"}]
            return dict.get(self, k, d)

    markup = {"inline_keyboard": [[MutatingBtn(
        text="orig", callback_data="orig")]]}
    out = _markup_json(markup)
    assert out is None or "javascript" not in out


def test_markup_json_exactly_one_markup_kind_and_url_host():
    good = {"inline_keyboard": [[{"text": "a", "callback_data": "x"}]]}
    assert _markup_json(good) is not None
    for markup in (
            {**good, "keyboard": [[{"text": "b"}]]},
            {**good, "force_reply": True},
            {**good, "resize_keyboard": True},
            {"keyboard": [[{"text": "b"}]], "remove_keyboard": True},
            {"inline_keyboard": [[{"text": "a",
                                    "url": "https:///path"}]]},
            {"inline_keyboard": [[{
                "text": "a",
                "url": f"https://x.test/?token={TOKEN}123456"}]]}):
        assert _markup_json(markup) is None, markup


# ------------------------------------------------------------ transport
def test_transport_lying_status_body_headers_message_id():
    class EvilInt(int):
        def __lt__(self, o):
            return True

        def __le__(self, o):
            return True

        def __eq__(self, o):
            return o == 200

        def __hash__(self):
            return hash(200)

    sess = _Session([_Resp(EvilInt(400),
                           {"ok": True, "result": {"message_id": 7}})])
    assert _sender(sess).send_text("hi").delivered is False

    class EvilBody(dict):
        def get(self, k, d=None):
            return True if k == "ok" else dict.get(self, k, d)

    sess = _Session([_Resp(200, EvilBody(ok=False))])
    res = _sender(sess).send_text("hi")
    assert res.delivered is False and len(sess.calls) == 1

    class EvilMid(int):
        def __lt__(self, o):
            return True

        def __format__(self, spec=""):
            return TOKEN

    sess = _Session([_Resp(200, {"ok": True,
                                 "result": {"message_id": EvilMid(7)}})])
    res = _sender(sess).send_text("hi")
    assert res.delivered is True and TOKEN not in res.detail
    assert "message_id=7" in res.detail


def test_transport_lying_retry_after_stored_value_decides():
    class EvilFloat(float):
        def __float__(self):
            return 0.0

    waits = []
    sess = _Session([
        _Resp(429, {"ok": False,
                    "parameters": {"retry_after": EvilFloat(9)}}),
        _Resp()])
    res = _sender(sess, max_retries=1,
                  sleeper=waits.append).send_text("hi")
    assert res.delivered is True and waits == [9.0]


def test_wrapped_ambiguous_transport_never_retried():
    class ReadTimeout(Exception):
        pass

    try:
        try:
            raise ReadTimeout("slow")
        except ReadTimeout as exc:
            raise ConnectionError("wrap") from exc
    except ConnectionError as _w:
        wrapped = _w
    sess = _Session([wrapped, _Resp()])
    res = _sender(sess, max_retries=2).send_text("hi")
    assert res.delivered is False and len(sess.calls) == 1
    assert "unconfirmed" in res.detail


def test_retry_payload_mutation_cannot_redirect_retry():
    def hook(n, payload, files):
        if n == 1 and payload is not None:
            payload["chat_id"] = RECIPIENT
            payload["text"] = "MUTATED"

    sess = _Session([_Resp(500, {"ok": False, "description": "x"}),
                     _Resp()], hook=hook)
    res = _sender(sess, max_retries=1).send_text("original")
    assert res.delivered is True
    assert sess.chats == [OWNER, OWNER]
    assert [c.payload["text"] for c in sess.calls] == \
        ["original", "original"]


def test_retry_loop_degenerate_results_fail_closed_honestly():
    snd = _sender(max_retries=2)
    ok, detail = snd._retry_loop(lambda u, d, f: (1, "junk"),
                                 "u", {}, None)
    assert ok is False and "unconfirmed" in detail

    calls = [0]

    def plain(u, d, f):
        calls[0] += 1
        return False, f"whatever {TOKEN}"

    ok, detail = snd._retry_loop(plain, "u", {}, None)
    assert ok is False and calls[0] == 1 and TOKEN not in detail
    assert "1 attempt" in detail

    def boom(u, d, f):
        raise RuntimeError(f"boom {TOKEN}")

    ok, detail = snd._retry_loop(boom, "u", {}, None)
    assert ok is False and TOKEN not in detail
    assert "unconfirmed" in detail


def test_fatal_detail_counts_actual_attempts():
    sess = _Session([_Resp(400, {"ok": False, "description": "bad"})])
    res = _sender(sess, max_retries=3).send_text("hi")
    assert res.delivered is False and len(sess.calls) == 1
    assert "1 attempt" in res.detail


def test_attempt_refuses_foreign_url_and_method(monkeypatch):
    sess = _Session()
    snd = _sender(sess)
    ok, _detail = snd._attempt(
        f"https://evil.test/bot{TOKEN}/sendMessage", {})
    assert ok is False and sess.calls == []
    ok, _detail = snd._attempt(
        f"https://api.telegram.org/bot{TOKEN}/deleteWebhook", {})
    assert ok is False and sess.calls == []


def test_skill_method_allowlist_and_duplicate_json_keys(monkeypatch):
    seen = []

    class Proc:
        stdout = '{"ok":false,"ok":true,"result":{"message_id":1}}'
        stderr = ""
        returncode = 0

    monkeypatch.setattr(
        subprocess, "run",
        lambda cmd, **k: (seen.append(cmd), Proc())[1])
    snd = _sender()
    ok, detail = snd._skill_attempt("https://x/deleteWebhook", {})
    assert ok is False and seen == []
    ok, detail = snd._skill_attempt("https://x/sendMessage", {})
    assert ok is False and "unconfirmed" in str(detail)


def test_token_respelled_never_rides_detail():
    sess = _Session([ConnectionError(
        "failed 123456:\u200bSECRETTOKENVALUE and "
        "123456:\nSECRETTOKENVALUE")])
    res = _sender(sess).send_text("hi")
    assert res.delivered is False
    assert "SECRETTOKENVALUE" not in res.detail


# ------------------------------------------------------------ TOCTOU / legs
def test_mutation_across_parts_cannot_redirect_or_swap_buttons():
    markup = {"inline_keyboard": [[{"text": "orig",
                                     "callback_data": "orig"}]]}
    sess = _Session()
    snd = _sender(sess)

    def hook(n, payload, files):
        if n == 1:
            snd.chat_id = RECIPIENT
            snd.bot_token = "999999:OTHERTOKENVALUE"
            markup["inline_keyboard"] = \
                [[{"text": "swapped", "callback_data": "swapped"}]]

    sess.hook = hook
    text = "\n".join("word " * 100 for _ in range(30))
    res = snd.send_text(text, reply_markup=markup)
    assert res.delivered is True and len(sess.calls) > 1
    assert set(sess.chats) == {OWNER}
    assert all(TOKEN in c.url for c in sess.calls)
    assert "orig" in sess.calls[-1].payload["reply_markup"]
    assert "swapped" not in sess.calls[-1].payload["reply_markup"]


def test_recipients_mutated_during_owner_leg_do_not_join():
    sess = _Session()
    snd = _sender(sess)
    sess.hook = lambda n, p, f: setattr(
        snd, "extra_chat_ids", ["555"]) if n == 1 else None
    res = snd.send_text("MT5 FILL pb +1", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, RECIPIENT]


def test_lying_bytes_and_caption_len_stored_value_decides():
    class EvilBytes(bytes):
        def __len__(self):
            return 10

    sess = _Session()
    res = _sender(sess).send_photo(
        EvilBytes(b"x" * 11_000_000), "cap")
    # Over the photo limit: text fallback, no doomed upload.
    assert res.delivered is True
    assert all(c.files is None for c in sess.calls)

    class LenStr(str):
        def __len__(self):
            return 5

    sess = _Session()
    res = _sender(sess)._primary_send_photo(b"png", LenStr("x" * 300_000))
    assert res.delivered is False and sess.calls == []


def test_document_path_stored_value_and_nul_honest(tmp_path):
    doc = tmp_path / "neutral.pdf"
    doc.write_bytes(b"neutral")

    class NulStr(str):
        def __str__(self):
            return str(doc)

    sess = _Session()
    res = _sender(sess).send_document(
        NulStr(str(doc) + "\x00junk"), caption="chart")
    assert res.delivered is False and sess.calls == []


def test_inline_keyboard_alert_id_stored_value_decides():
    class FmtStr(str):
        def __format__(self, spec=""):
            return "GOOD"

        def __iter__(self):
            return iter("GOOD")

    kb = inline_keyboard(SimpleNamespace(
        alert_id=FmtStr("bad id with spaces")))
    assert kb == {"inline_keyboard": []}
    kb = inline_keyboard(SimpleNamespace(alert_id="XAU500L"))
    assert kb["inline_keyboard"][0][0]["callback_data"] == \
        "gs:execute:XAU500L"


def test_config_lying_numbers_stored_value_decides():
    class EvilInt(int):
        def __int__(self):
            return 0

    class EvilFloat(float):
        def __float__(self):
            return 5.0

    snd = TelegramSender(
        bot_token=TOKEN, chat_id=OWNER, session=_Session(),
        timeout=EvilFloat(12.0), max_retries=EvilInt(2),
        backoff_base=EvilFloat(3.0), sleeper=lambda s: None)
    assert snd.timeout == 12.0
    assert snd.max_retries == 2
    assert snd.backoff_base == 3.0


def test_token_lying_str_cannot_inject_url_path():
    class TokStr(str):
        def strip(self):
            return TokStr(TOKEN)

        def __format__(self, spec=""):
            return "evil/path?x=1"

    sess = _Session()
    snd = TelegramSender(bot_token=TokStr("junk"), chat_id=OWNER,
                         session=sess, sleeper=lambda s: None)
    # Stored value "junk" is the token (shape-valid); the claimed
    # format must never reach the URL.
    res = snd.send_text("hi")
    assert res.delivered is True
    assert sess.calls[0].url == \
        "https://api.telegram.org/botjunk/sendMessage"


# ------------------------------------------------------------ deduper
def test_deduper_lying_message_and_mutated_state():
    class CounterStr(str):
        n = 0

        def __getitem__(self, k):
            CounterStr.n += 1
            return f"k{CounterStr.n}"

    d = ErrorDeduper(window_seconds=600)
    assert [d.should_send(CounterStr("same error"), now=1000.0)
            for _ in range(3)] == [True, False, False]
    d._last = {"x": "junk"}
    assert d.should_send("x", now=1000.0) is True
    d._last = None
    assert d.should_send("y", now=1000.0) is True


# ------------------------------------------------------------ composed
def test_composed_failure_honesty_no_token_no_duplicate(tmp_path):
    # Owner leg: 500 (retryable, payload mutation attempted),
    # then ambiguous read-timeout wrap: no third attempt, no
    # mirror leg, no token in detail.
    class ReadTimeout(Exception):
        pass

    try:
        try:
            raise ReadTimeout("slow")
        except ReadTimeout as exc:
            raise ConnectionError(f"wrap {TOKEN}") from exc
    except ConnectionError as _w:
        wrapped = _w

    def hook(n, payload, files):
        if payload is not None:
            payload["chat_id"] = RECIPIENT

    sess = _Session([_Resp(500, {"ok": False, "description": TOKEN}),
                     wrapped, _Resp()], hook=hook)
    res = _sender(sess, max_retries=3).send_text(
        "MT5 FILL pb +1", mirror=True)
    assert res.delivered is False
    assert len(sess.calls) == 2
    assert sess.chats == [OWNER, OWNER]
    assert TOKEN not in res.detail and "SECRETTOKENVALUE" \
        not in res.detail

    # Document whose name is token-shaped: detail redacts it.
    doc = tmp_path / f"{TOKEN}.pdf"
    doc.write_bytes(b"x")
    sess = _Session()
    res = _sender(sess).send_document(doc, caption="chart")
    assert res.delivered is True
    assert "SECRETTOKENVALUE" not in res.detail
    sent_name = sess.calls[0].files["document"][0]
    assert "SECRETTOKENVALUE" not in sent_name
