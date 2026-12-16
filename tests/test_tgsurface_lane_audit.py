"""Telegram-surface lane audit: degenerate commands/buttons.

Defects pinned (probe-confirmed on base 0ec4bf2):
1. Owner gate fail-open: owner id "None" matched a missing sender
   (str(None) == "None") — anyone with no ``from`` was owner.
2. Markup: degenerate limit hung the splitter; escape expansion
   (& -> &amp;) produced 20,000-char parts Telegram refuses.
3. retry_after=inf/huge slept the sender thread forever; junk
   API bodies turned fatal 400s into retry loops.
4. Empty text / junk markup / junk photo-document rode to the API
   or crashed the send instead of an honest refusal.
5. Execute tap: direction-0 placed as SHORT, inf stop placed at
   minimum lots, inf balance sized 50 lots, wrong-side stop and
   corrupt targets rode to the executor.
6. Router/registry/callback parsing crashed on malformed shapes.
7. ErrorDeduper: NaN window flooded, key_len=0 silenced all,
   key dict grew for the process life.
8. OANDA poller dispatched Execute taps with NO owner gate.
"""
import math
from types import SimpleNamespace

import pytest

from goldenswing.alerts.callbacks import (
    AlertAction,
    CallbackRegistry,
    make_callback_data,
    parse_callback_data,
)
from goldenswing.alerts.commands import (
    CommandContext,
    CommandRouter,
    _is_owner,
    effective_owner_gate,
    is_owner_callback,
    next_button_rows,
)
from goldenswing.alerts.markup import render_messages, split_text
from goldenswing.alerts.model import Alert
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.alerts.telegram import (
    ErrorDeduper,
    TelegramSender,
    inline_keyboard,
    mirror_worthy,
)
from goldenswing.execution.callbacks import ExecutionCallbackHandler
from goldenswing.execution.mt5_commands import mt5_confirm_keyboard, parse_mt5_callback
from goldenswing.execution.risk import gold_spec


# ------------------------------------------------------------- gate
def test_gate_none_id_never_matches_missing_sender():
    assert _is_owner({"message": {"chat": {"id": 999}}},
                     "111", "None") is False
    assert _is_owner({"message": {}}, "None") is False
    assert is_owner_callback({"callback_query": {}}, "111", "None") is False
    assert is_owner_callback({"callback_query": {}}, "None") is False
    assert effective_owner_gate("None", "None") == (None, None, "unset")
    assert effective_owner_gate(" 111 ") == ("111", "111", "derived")
    assert effective_owner_gate("-100") == ("-100", None, "group")
    assert _is_owner({"message": {"from": {"id": True}}}, None, True) is False
    assert _is_owner({"message": {"from": {"id": 111}}}, None, 111) is True


def test_router_total_on_junk_updates():
    router = CommandRouter(owner_chat_id="111")
    ctx = CommandContext()
    for upd in (None, [], {"message": "/status"},
                {"message": {"text": 123, "chat": {"id": 111}}},
                {"message": {"text": "/status", "chat": "x"}},
                {"message": {"text": ["/status"], "chat": {"id": 111}}}):
        assert router.dispatch(upd, ctx) == (None, None)
    junk = CommandRouter(owner_chat_id="111",
                         registry={"/x": "junk"})
    res, _ = junk.dispatch(
        {"message": {"text": "/x", "from": {"id": 111},
                     "chat": {"id": 111}}}, ctx)
    assert "malformed" in res.text
    bad = CommandRouter(
        owner_chat_id="111",
        registry={"/x": ("d", lambda c, a: "hi")})
    res, _ = bad.dispatch(
        {"message": {"text": "/x", "from": {"id": 111},
                     "chat": {"id": 111}}}, ctx)
    assert "not a CommandResult" in res.text
    assert next_button_rows(None, "/status", "/" + "x" * 100)


# ------------------------------------------------------------- markup
def test_markup_degenerate_limit_and_escape_expansion():
    assert render_messages("hello world", limit=0) == ["hello world"]
    assert split_text("hello world", limit=-1) == ["hello world"]
    assert render_messages(123) == []
    for monster in ("&" * 4000, "<" * 4000):
        parts = render_messages(monster)
        assert all(len(p) <= 4096 for p in parts)
        assert "".join(parts).count("amp;") + \
            "".join(parts).count("lt;") == 4000
    assert render_messages("hi\x00\ud800there") == ["hithere"]


# ------------------------------------------------------------- sender
class _Resp:
    def __init__(self, code=200, body=None):
        self.status_code = code
        self._b = body if body is not None else {
            "ok": True, "result": {"message_id": 1}}
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._b


class _Sess:
    def __init__(self, resp=None):
        self.calls = []
        self.resp = resp or _Resp()

    def post(self, url, json=None, data=None, files=None, timeout=None):
        self.calls.append((url, json or data, files))
        return self.resp


def _sender(sess=None, **kw):
    return TelegramSender(bot_token="tok", chat_id="111",
                          session=sess or _Sess(),
                          sleeper=lambda s: None, **kw)


def test_sender_refuses_empty_and_drops_junk_markup():
    sess = _Sess()
    assert _sender(sess).send_text("").delivered is False
    assert _sender(sess).send_text(None).delivered is False
    assert sess.calls == []
    res = _sender(sess).send_text(
        "hi", reply_markup={"inline_keyboard": [[
            {"text": "b", "callback_data": "x" * 100}]]})
    assert res.delivered is True
    assert "reply_markup" not in sess.calls[-1][1]
    assert _sender().send_document("/tmp").delivered is False
    assert _sender().send_document(None).delivered is False
    assert _sender().send_photo(None, "").delivered is False
    assert mirror_worthy(123) is False
    assert _sender(timeout=float("nan")).timeout == 30.0


def test_retry_after_clamped_and_fatal_stays_fatal():
    waits = []
    body = {"ok": False, "parameters": {"retry_after": float("inf")}}
    snd = TelegramSender(bot_token="tok", chat_id="111",
                         session=_Sess(_Resp(429, body)),
                         sleeper=waits.append, max_retries=1)
    assert snd.send_text("hi").delivered is False
    assert waits and all(math.isfinite(w) and w <= 60 for w in waits)
    sess = _Sess(_Resp(400, []))
    assert _sender(sess).send_text("hi").delivered is False
    assert len(sess.calls) == 1          # fatal: no retry loop


def test_deduper_sanitized_and_bounded():
    d = ErrorDeduper(window_seconds=float("nan"))
    assert d.should_send("e", now=0) is True
    assert d.should_send("e", now=1) is False
    d = ErrorDeduper(key_len=0)
    assert d.should_send("aaa", now=0) is True
    assert d.should_send("bbb", now=1) is True
    d = ErrorDeduper()
    for i in range(600):
        d.should_send(f"error {i}", now=float(i))
    assert len(d._last) <= ErrorDeduper._MAX_KEYS


# ------------------------------------------------------------- callbacks
def test_callback_parse_make_registry_total():
    for junk in (None, b"gs:skip:a", 123):
        with pytest.raises(ValueError):
            parse_callback_data(junk)
    for junk_id in ("", None, 123):
        with pytest.raises(ValueError):
            make_callback_data(AlertAction.SKIP, junk_id)
    reg = CallbackRegistry()
    assert reg.dispatch("gs:skip:a", None).handled is False

    class Boom:
        def handle(self, action, alert):
            raise RuntimeError("boom")

    reg.register(Boom())
    res = reg.dispatch("gs:skip:a", {"a": object()}, owner_ok=True)
    assert res.handled is False and "boom" in res.message
    assert parse_mt5_callback("mt5:confirm:" + "x" * 100) is None
    kb = mt5_confirm_keyboard(None)
    assert "confirm:None" not in str(kb)


def _alert(**kw):
    base = {"alert_id": "A1", "instrument": "XAUUSD", "mode": "swing",
                "direction": 1, "kind": "continuation", "score": 80,
                "is_golden": False, "entry_ref": 4300.0,
                "entry_zone": (4299, 4301), "invalidation": 4290.0,
                "targets": [4320.0], "factors": ["f"], "timestamp": "t",
                "bar_index": 1, "atr": 5.0}
    base.update(kw)
    return Alert(**base)


def test_keyboard_long_alert_id_sends_without_buttons():
    assert inline_keyboard(_alert(alert_id="x" * 100)) == {
        "inline_keyboard": []}
    assert _alert(direction=0).direction_label == "UNKNOWN"


class _Exec:
    def __init__(self, balance=10000):
        self.orders = []
        self.balance = balance

    def account_state(self):
        return SimpleNamespace(balance=self.balance, currency="USD")

    def open_risk(self, spec):
        return 0.0, 0

    def positions(self):
        return []

    def place_order(self, req):
        self.orders.append(req)
        return SimpleNamespace(ok=True, ticket=42, message="")


class _Journal:
    def log_skip(self, **kw):
        pass

    def log_note(self, *a, **kw):
        pass

    def log_open(self, **kw):
        pass


class _Guards:
    def check_new_trade(self, **kw):
        return SimpleNamespace(allowed=True, reason="")


def _handler(balance=10000, **kw):
    ex = _Exec(balance)
    h = ExecutionCallbackHandler(
        executor=ex, paper_executor=ex, guards=_Guards(),
        spec=gold_spec(), journal=_Journal(), **kw)
    return h, ex


def test_execute_refuses_degenerate_alert_and_balance():
    for kw in ({"direction": 0}, {"direction": 2},
               {"entry_ref": float("nan")},
               {"invalidation": float("inf")},
               {"invalidation": 4310.0},          # wrong-side stop
               {"targets": [4200.0]},             # wrong-side target
               {"targets": [float("nan")]},
               {"targets": "4320"}, {"instrument": ""}):
        h, ex = _handler()
        out = h.handle(AlertAction.EXECUTE, _alert(**kw))
        assert "refused" in out and ex.orders == [], kw
    for balance in (float("nan"), float("inf"), -100, 0, "x"):
        h, ex = _handler(balance=balance)
        out = h.handle(AlertAction.EXECUTE, _alert())
        assert "refused" in out and ex.orders == [], balance
    h, ex = _handler()
    assert "✅ EXECUTE LONG" in h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1
    with pytest.raises(ValueError):
        _handler(risk_pct=float("nan"))
    with pytest.raises(ValueError):
        _handler(fixed_lots=float("inf"))


# ------------------------------------------------------------- renders
def test_position_and_summary_degenerate():
    n = PositionNotifier(None)
    out = n.on_close(ticket=1, direction=0, exit_price=float("nan"),
                     reason="x", pnl_money=float("nan"), r_net="x",
                     hold_bars=3)
    assert "UNKNOWN" in out and "PnL unknown" in out
    assert "nan" not in out.lower()
    txt = build_daily_summary(
        day="2026-01-01",
        records=[{"type": "close", "ts": "2026-01-01",
                  "pnl_money": float("nan"), "r_net": "x"}, "junk"],
        balance=float("inf"), halted="false")
    assert "Net: unknown" in txt and "Halt state: unknown" in txt
    assert "HALT" not in txt and "inf" not in txt.lower()
