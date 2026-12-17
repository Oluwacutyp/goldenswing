"""Comment lane audit — owner live evidence 2026-12-14 10:55 UTC.

bpr_hier_m1 order_send died: last_error (-2, 'Invalid "comment"
argument'), comment 'GS:MT5-bpr_hier_m1-2026-12-14-1' (31 chars,
colon+hyphens+underscores).  The prior safe_order_comment allowed
[A-Za-z0-9_:-] <=31 — the terminal still rejects it (colon and/or
length).  New shape: alphanumerics+underscore only, <=24 chars,
deterministic, playbook prefix + short hash.  Plus retry-once with
minimal 'GS' if the terminal ever rejects a comment again, so a
comment shape never kills a qualified trade.
"""
import re
import time
from types import SimpleNamespace

from mt5_fakes import FakeMT5 as _SharedFakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment

OWNER_COMMENT = "GS:MT5-bpr_hier_m1-2026-12-14-1"
_SHAPE = re.compile(r"^[A-Za-z0-9_]{1,24}$")


class FakeMT5(_SharedFakeMT5):
    def account_info(self):
        return SimpleNamespace(balance=10_000.0, equity=10_050.0,
                               margin_free=9_900.0, currency="USD",
                               login=555001, trade_mode=0)

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(ask=3681.87, bid=3681.63,
                               time=int(time.time()))


def _request(**kw):
    base = {"symbol": "XAUUSD", "direction": -1, "volume": 0.01,
            "stop_loss": 3692.577, "entry_ref": 3683.11,
            "targets": [3670.58], "atr": 10.0, "risk_money": 10.0,
            "alert_id": "MT5-bpr_hier_m1-2026-12-14-1",
            "bar_index": 1, "magic": 260101}
    base.update(kw)
    return OrderRequest(**base)


def test_owner_comment_sanitized_strict_shape():
    out = safe_order_comment(OWNER_COMMENT)
    assert _SHAPE.match(out), out
    assert len(out) <= 24
    assert "bpr_hier_m1" in out          # playbook recoverable
    assert out == safe_order_comment(OWNER_COMMENT)   # deterministic


def test_safe_comment_shapes_total():
    for raw in (None, b"GS:x", 42, "", "GS", "GS:T1", "GS-close",
                "a b+c/d:e-f", "x" * 200, "é" * 50, "___", ":::"):
        out = safe_order_comment(raw)
        assert _SHAPE.match(out), (raw, out)
    # Distinct long ids stay distinct via the hash suffix.
    a = safe_order_comment("GS:MT5-bpr_hier_m1-2026-12-14-1")
    b = safe_order_comment("GS:MT5-bpr_hier_m1-2026-12-14-2")
    assert a != b


def test_owner_order_places_with_strict_comment():
    fake = FakeMT5()
    res = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _request())
    assert res.ok, res.message
    assert _SHAPE.match(fake.sent[-1]["comment"])


def test_pending_and_close_comments_strict():
    fake = FakeMT5()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_request(
        direction=1, stop_loss=3670.0, targets=[3700.0],
        order_kind="limit", order_price=3675.0))
    assert res.ok, res.message
    assert _SHAPE.match(fake.sent[-1]["comment"])
    res = ex.place_order(_request())
    assert res.ok, res.message
    ticket = ex.positions()[0].ticket
    res = ex.close_position(ticket)
    assert res.ok, res.message
    assert _SHAPE.match(fake.sent[-1]["comment"])


def test_invalid_comment_retries_once_with_gs():
    """Terminal rejects the (already strict) comment anyway — the
    executor resends ONCE with minimal 'GS' and journals it in the
    result message; the qualified trade still places."""
    fake = FakeMT5()
    real_send = fake.order_send
    calls = []

    def rejecting_send(request):
        calls.append(dict(request))
        if request.get("comment") not in (None, "GS"):
            fake._last_error = (-2, 'Invalid "comment" argument')
            return None
        return real_send(request)

    fake.order_send = rejecting_send
    res = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _request())
    assert res.ok, res.message
    assert len(calls) == 2
    assert calls[1]["comment"] == "GS"
    assert "comment" in res.message and "GS" in res.message


def test_invalid_comment_retry_also_rejected_no_loop():
    fake = FakeMT5()
    calls = []

    def always_reject(request):
        calls.append(dict(request))
        fake._last_error = (-2, 'Invalid "comment" argument')

    fake.order_send = always_reject
    res = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _request())
    assert not res.ok
    assert len(calls) == 2               # original + one retry, no loop
    assert calls[1]["comment"] == "GS"


def test_fake_enforces_strict_comment():
    fake = FakeMT5()
    base = {"action": FakeMT5.TRADE_ACTION_DEAL, "symbol": "XAUUSD",
            "volume": 0.01, "type": FakeMT5.ORDER_TYPE_SELL,
            "price": 3681.63, "sl": 3692.58, "tp": 3651.95,
            "deviation": 201, "magic": 260101,
            "type_time": FakeMT5.ORDER_TIME_GTC,
            "type_filling": FakeMT5.ORDER_FILLING_IOC}
    assert fake.order_send(
        dict(base, comment=OWNER_COMMENT)) is None
    assert fake.last_error() == (-2, 'Invalid "comment" argument')
    assert fake.order_send(
        dict(base, comment="A" * 25)) is None
    assert fake.order_send(
        dict(base, comment="GS_bpr_hier_m1")) is not None
