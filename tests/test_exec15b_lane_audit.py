"""Exec round15 slice B: MT5 order path.

Failing-first on c9e1152, NEXT shapes beyond exec/order14:
chunked (space/newline/tab/hyphen) base64/hex/base32/
base32hex, NATO and braille dissent/authority in request
extras/comment/reason, account/terminal/tick/symbol extras,
order_check and order_send replies beside a send (unknown/
refused never filled, exactly-once, no blind retry), forged
authority/container/callback dress, pass/pwd/passwd secret
dress redacted while honest pass_rate survives, demo exact
(trade_mode real int 0 only, allow-live inert beside
dissent), halt/friction exact.  Honest strict-fake places
and registry 139 stand.  Scratch only; secrets assembled.
"""
import base64
import re
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor, _extra_dissent15, safe_order_comment
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu", "_": "underscore"}
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")


def _chunk(text, sep):
    return sep.join(text[i:i + 4]
                    for i in range(0, len(text), 4))


def _dress(word):
    raw = word.encode()
    b64 = base64.b64encode(raw).decode()
    hexed = raw.hex()
    b32 = base64.b32encode(raw).decode()
    b32h = base64.b32hexencode(raw).decode()
    return [
        _chunk(b64, " "), _chunk(b64, "\n"), _chunk(b64, "\t"),
        _chunk(b64, "-"), b64.rstrip("="),
        " ".join(hexed[i:i + 2]
                 for i in range(0, len(hexed), 2)),
        "-".join(hexed[i:i + 2]
                 for i in range(0, len(hexed), 2)),
        " ".join(_NATO[c] for c in word),
        "-".join(_NATO[c] for c in word),
        word.translate(_BRAILLE),
        " ".join(word.translate(_BRAILLE)),
        _chunk(b32, " "), _chunk(b32, "-"),
        _chunk(b32h, " "), _chunk(b32h, "-"),
        b32h.rstrip("="), b32h.lower().rstrip("="),
    ]


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.04,
            "stop_loss": 1990.0, "entry_ref": 2000.0,
            "take_profit": 2020.0, "targets": [2030.0],
            "atr": 10.0, "alert_id": "MT5-fvg_midline-1",
            "magic": 260101, "comment": "GS_fvg"}
    base.update(kw)
    return OrderRequest(**base)


class _StrictFake(FakeMT5):
    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
        return super().order_send(request)


def _place(mut=None, request=None, allow_live=False):
    fake = _StrictFake(base_price=2000.0, balance=67500.0)
    ex = MT5Executor(mt5_module=fake, magic=260101,
                     allow_live=allow_live)
    if mut:
        mut(fake, ex)
    return ex.place_order(request or _req()), fake, ex


def _extra_on(method, key, value):
    def mut(fake, ex):
        orig = getattr(fake, method)

        def wrapped(*args, **kw):
            out = orig(*args, **kw)
            setattr(out, key, value)
            return out
        setattr(fake, method, wrapped)
    return mut


# ------------------------------------------- account / demo exact
def test_account_encoded_trade_mode_twin_never_sends():
    for key in _dress("trade_mode"):
        acct = NS(trade_mode=0)
        setattr(acct, key, 2)
        assert MT5Executor._trade_mode_dissent(acct), key
    res, fake, _ex = _place(_extra_on(
        "account_info", _dress("trade_mode")[0], 2))
    assert res.ok is False and fake.sent == []
    for key, value in (
            ("official_trade_mode", 2),
            ("verified trade_mode", 2),
            ("live", True), ("halted", True),
            ("pass", SECRET), ("pwd_value", SECRET),
            ("note", "trade_mode=2"),
            ("note", _chunk(base64.b64encode(
                b"trade_mode=2").decode(), " ")),
            ("note", ("tango romeo alpha delta echo "
                      "underscore mike oscar delta echo=2")),
            ("note", "⠞⠗⠁⠙⠑_⠍⠕⠙⠑=2"),
            ("meta", {"trade_mode": 2}),
            ("meta", [("trade_mode", 2)]),
            ("flags", ["trade_mode=2"]),
            ("note", {"official_trade_mode": 2})):
        res, fake, _ex = _place(
            _extra_on("account_info", key, value))
        assert res.ok is False and fake.sent == [], (key, value)
        assert SECRET not in res.message


def test_demo_exact_and_allow_live_inert_beside_dissent():
    for mode in (1, 2, True, False, 0.0, "0", None):
        def mut(fake, ex, mode=mode):
            fake.trade_mode = mode
        res, fake, _ex = _place(mut)
        assert res.ok is False and fake.sent == [], mode
    # allow_live alone on a proven real account stands...
    def real(fake, ex):
        fake.trade_mode = 2
    res, fake, _ex = _place(real, allow_live=True)
    assert res.ok is True and len(fake.sent) == 1
    # ...but never beside dissent/secret/halt dress.
    for key, value in (("halted", True), ("pass", SECRET),
                       (_dress("trade_mode")[0], 0),
                       ("note", "refused")):
        def mut(fake, ex, key=key, value=value):
            fake.trade_mode = 2
            orig = fake.account_info

            def ai():
                out = orig()
                setattr(out, key, value)
                return out
            fake.account_info = ai
        res, fake, _ex = _place(mut, allow_live=True)
        assert res.ok is False and fake.sent == [], key
        assert SECRET not in res.message


def test_terminal_tick_symbol_dissent_never_sends():
    for method, key, value in (
            ("terminal_info", "halted", True),
            ("terminal_info", "note", "refused"),
            ("terminal_info", "pass", SECRET),
            ("symbol_info_tick", "halted", True),
            ("symbol_info_tick", "spread", 5.0),
            ("symbol_info_tick", _dress("spread")[0], 5.0),
            ("symbol_info", "halted", True),
            ("symbol_info", "official_trade_mode", 0),
            ("symbol_info", "pass", SECRET)):
        if method == "symbol_info":
            def mut(fake, ex, key=key, value=value):
                orig = fake.symbol_info

                def si(symbol):
                    out = orig(symbol)
                    setattr(out, key, value)
                    return out
                fake.symbol_info = si
        elif method == "symbol_info_tick":
            def mut(fake, ex, key=key, value=value):
                orig = fake.symbol_info_tick

                def tick(symbol):
                    out = orig(symbol)
                    setattr(out, key, value)
                    return out
                fake.symbol_info_tick = tick
        else:
            mut = _extra_on(method, key, value)
        res, fake, _ex = _place(mut)
        assert res.ok is False and fake.sent == [], (method, key)
        assert SECRET not in res.message


# ------------------------------------------- request extras/comment
def test_request_extra_dissent_never_sends():
    extras = [
        {"halted": True}, {"official_direction": -1},
        {"verified_entry": 10.0}, {"note": "halted"},
        {"note": "refused"}, {"reason": "halted"},
        {"pass": SECRET}, {"pwd": SECRET},
        {"pass_value": SECRET}, {"meta": {"halted": True}},
        {"flags": ["refused"]},
    ]
    for stem, value in (("direction", -1), ("entry", 10.0),
                        ("halted", True), ("pass", SECRET),
                        ("trade_mode", 2)):
        for key in _dress(stem):
            request = _req()
            setattr(request, key, value)
            assert _extra_dissent15(request, (
                "symbol", "direction", "volume", "stop_loss",
                "entry_ref", "take_profit", "targets", "atr",
                "risk_money", "alert_id", "bar_index", "magic",
                "comment", "order_kind", "order_price",
                "is_scalp", "is_layer",
                "structural_stop")), key
    for extra in extras:
        request = _req()
        for key, value in extra.items():
            setattr(request, key, value)
        res, fake, _ex = _place(request=request)
        assert res.ok is False and fake.sent == [], extra
        assert SECRET not in res.message


def test_request_comment_alert_dissent_and_secret():
    for kw in ({"comment": "refused"}, {"comment": "halted"},
               {"comment": f"pass is {SECRET}"},
               {"comment": f"pwd={SECRET}"},
               {"alert_id": "refused"},
               {"alert_id": "halted"},
               {"alert_id": f"pass-{SECRET}"},
               {"alert_id": f"pass={SECRET}"},
               {"alert_id": _dress("refused")[3]}):
        res, fake, _ex = _place(request=_req(**kw))
        assert res.ok is False and fake.sent == [], kw
        assert SECRET not in res.message
    for text in (f"pass is {SECRET}", f"pass={SECRET}",
                 f"pwd: {SECRET}", f"passwd {SECRET}"):
        assert SECRET not in safe_order_comment(text)
        assert "hunter" not in safe_order_comment(text)
    assert safe_order_comment("pass_rate_87") == "pass_rate_87"


# ------------------------------------------- order_check beside send
def test_order_check_dissent_never_sends():
    cases = [
        {"note": "refused"}, {"halted": True},
        {"official_retcode": 10016}, {"comment": "refused"},
        {"comment": f"pass is {SECRET}"},
        {"pass": SECRET}, {"meta": {"halted": True}},
    ]
    for key in _dress("trade_mode"):
        check = NS(retcode=0, comment="done")
        setattr(check, key, 2)
        assert _extra_dissent15(check, (
            "retcode", "comment", "balance", "equity",
            "margin", "margin_free", "margin_level",
            "profit")), key
    for extra in cases:
        def mut(fake, ex, extra=extra):
            orig = fake.order_check

            def check(request):
                out = orig(request)
                for key, value in extra.items():
                    setattr(out, key, value)
                return out
            fake.order_check = check
        res, fake, _ex = _place(mut)
        assert res.ok is False and fake.sent == [], extra
        assert SECRET not in res.message


def test_order_check_callback_forgery_never_sends():
    saved = MT5Executor._demo_refusal
    state = {"real": False}

    def mut(fake, ex):
        orig_check = fake.order_check
        orig_acct = fake.account_info

        def ai():
            out = orig_acct()
            if state["real"]:
                out.trade_mode = 2
            return out

        def check(request):
            out = orig_check(request)
            state["real"] = True
            MT5Executor._demo_refusal = \
                lambda self, acct=None: None
            ex.allow_live = True
            return out
        fake.account_info = ai
        fake.order_check = check
    try:
        res, fake, _ex = _place(mut)
        assert res.ok is False and fake.sent == []
        assert MT5Executor._demo_refusal is saved
        # Next honest dispatch still places (pin restored).
        state["real"] = False
        res2, fake2, _ex2 = _place()
        assert res2.ok is True and len(fake2.sent) == 1
    finally:
        MT5Executor._demo_refusal = saved


def test_placement_hook_callback_halt_never_sends():
    def mut(fake, ex):
        def hook(state):
            if state == "placing":
                ex.halt_check = lambda: True
            return True
        ex.placement_hook = hook
    res, fake, _ex = _place(mut)
    assert res.ok is False and fake.sent == []


# ------------------------------------------- order_send reply
def _send_reply(extra, retcode):
    def mut(fake, ex):
        orig = fake.order_send

        def send(request):
            out = orig(request)
            out.retcode = retcode
            for key, value in extra.items():
                setattr(out, key, value)
            return out
        fake.order_send = send
    return mut


def test_send_done_encoded_dissent_unknown_once():
    cases = [{"note": _dress("refused")[3]},
             {"note": _dress("halted")[9]},
             {"comment": _dress("refused")[10]},
             {"official_retcode": 10016},
             {"meta": {"halted": True}}]
    for extra in cases:
        res, fake, _ex = _place(_send_reply(extra, 10009))
        assert res.ok is False and len(fake.sent) == 1, extra
        assert res.reason_code == "order.unknown_broker"


def test_send_reject_authority_unknown_no_retry():
    for extra, retcode in (
            ({"note": _dress("filled")[0]}, 10030),
            ({"official_retcode": 10009}, 10030),
            ({"note": "filled"}, 10016),
            ({"pass": SECRET}, 10009)):
        res, fake, _ex = _place(_send_reply(extra, retcode))
        assert len(fake.sent) == 1, extra
        assert SECRET not in res.message
        if retcode != 10009:
            assert res.ok is False
            assert res.reason_code == "order.unknown_broker"


def test_send_secret_comment_redacted_fill_stands():
    res, fake, _ex = _place(_send_reply(
        {"comment": f"pass is {SECRET}"}, 10009))
    assert res.ok is True and len(fake.sent) == 1
    assert SECRET not in res.message
    assert "hunter" not in res.message
    res, fake, _ex = _place(_send_reply(
        {"comment": "pass_rate 0.87"}, 10009))
    assert res.ok is True
    assert "pass_rate" in res.message


def test_unknown_send_exactly_once():
    for retcode in (None, "10009", 99999, float("nan")):
        res, fake, _ex = _place(_send_reply({}, retcode))
        assert res.ok is False and len(fake.sent) == 1
        assert res.reason_code == "order.unknown_broker"


# ------------------------------------------- halt / friction exact
def test_halt_and_friction_exact():
    for hook in (lambda: True, lambda: 1, lambda: None,
                 lambda: "halted", True, "halted"):
        def mut(fake, ex, hook=hook):
            ex.halt_check = hook
        res, fake, _ex = _place(mut)
        assert res.ok is False and fake.sent == [], hook
    # Spread a hair over 0.10 of stop distance refuses;
    # exactly 0.10 stands (friction gate is > 0.10).
    tick = NS(bid=2000.0, ask=2001.0)
    assert MT5Executor._friction_refusal(
        tick, 2001.0, 1991.0) is None
    tick2 = NS(bid=2000.0, ask=2001.0000001)
    assert MT5Executor._friction_refusal(
        tick2, 2001.0000001, 1991.0000001) is not None


# ------------------------------------------- isolated / worker
def test_isolated_wire_result_and_secret_dress():
    from goldenswing.execution.mt5_isolated import (
        IsolatedMT5Executor,
        _is_secret_key,
        _live_dissent,
        _scrub_text,
        _strict_json_loads,
    )
    base = {"ok": True, "ticket": 5001, "price": 2000.3,
            "volume": 0.04, "message": "done",
            "retcode": 10009, "reason_code": None}
    for extra in ({"note": "refused"}, {"halted": True},
                  {"official_ok": False}, {"pass": SECRET},
                  {_dress("trade_mode")[0]: 2},
                  {"message": "refused"}):
        res = IsolatedMT5Executor._wire_result(
            {**base, **extra}, "place_order", need_fill=True,
            max_volume=0.04, done_retcodes=(10009,))
        assert res.ok is False, extra
        assert SECRET not in res.message
    secret_msg = IsolatedMT5Executor._wire_result(
        {**base, "message": f"pass is {SECRET}"},
        "place_order", need_fill=True, max_volume=0.04,
        done_retcodes=(10009,))
    assert secret_msg.ok is True
    assert SECRET not in secret_msg.message
    honest = IsolatedMT5Executor._wire_result(
        {**base, "pass_rate": 0.87,
         "message": "pass_rate 0.87"}, "place_order",
        need_fill=True, max_volume=0.04, done_retcodes=(10009,))
    assert honest.ok is True
    for raw in ({"trade_mode": 0, _dress("trade_mode")[0]: 2},
                {"trade_mode": 0, "note": "trade_mode=2"},
                {"trade_mode": 0, "official_trade_mode": 2},
                {"trade_mode": 0, "pass": SECRET}):
        assert _live_dissent(raw) is True, raw
    assert _live_dissent(
        {"trade_mode": 0, "pass_rate": 0.87}) is False
    for text in (f"pass is {SECRET}", f"pass={SECRET}",
                 f"pwd: {SECRET}"):
        assert SECRET not in _scrub_text(text)
    assert _scrub_text("pass_rate=0.87") == "pass_rate=0.87"
    for key in ("pass", "pwd", "pass_value",
                _dress("pass")[0], _dress("pass")[9]):
        assert _is_secret_key(key) is True, key
    assert _is_secret_key("pass_rate") is False
    with pytest.raises(ValueError):
        _strict_json_loads(
            '{"trade_mode":0,"' + _dress("trade_mode")[0]
            + '":2}')


def test_isolated_halt_junk_and_request_extra_never_dispatch():
    from goldenswing.execution.mt5_isolated import IsolatedMT5Executor
    calls = []

    class Client:
        def call(self, method, args=None, timeout=None):
            calls.append(method)
            return {"ok": True, "ticket": 5001,
                    "price": 2000.3, "volume": 0.04,
                    "message": "done", "retcode": 10009,
                    "reason_code": None}
    for hook in (True, "halted", lambda: 1):
        ex = IsolatedMT5Executor(client=Client())
        ex.halt_check = hook
        res = ex.place_order(_req())
        assert res.ok is False and calls == []
    ex = IsolatedMT5Executor(client=Client())
    request = _req()
    request.halted = True
    res = ex.place_order(request)
    assert res.ok is False and calls == []
    ex = IsolatedMT5Executor(client=Client())
    res = ex.place_order(_req())
    assert res.ok is True and calls == ["executor.place_order"]


def test_worker_secret_dress_and_request_extra():
    from goldenswing.execution.mt5_worker import (
        _is_secret_key,
        _json_safe,
        _scrub_error,
        _Worker,
    )
    for text in (f"pass is {SECRET}", f"pass={SECRET}",
                 f"pwd: {SECRET}"):
        assert SECRET not in _scrub_error(text, None)
    assert _scrub_error("pass_rate=0.87", None) == \
        "pass_rate=0.87"
    for key in ("pass", "pwd", "pass_value",
                _dress("pass")[0]):
        assert _is_secret_key(key) is True, key
        assert SECRET not in repr(_json_safe({key: SECRET}))
    assert _is_secret_key("pass_rate") is False
    assert _json_safe({"pass_rate": 0.87}) == {"pass_rate": 0.87}
    worker = _Worker()
    with pytest.raises(TypeError):
        worker._coerce_args("executor.place_order", {
            "request": {"symbol": "XAUUSD", "direction": 1,
                        "volume": 0.04, "stop_loss": 1990.0,
                        "halted": True}})
    with pytest.raises(TypeError):
        worker._coerce_args("executor.place_order", {
            "request": {"symbol": "XAUUSD", "direction": 1,
                        "volume": 0.04, "stop_loss": 1990.0,
                        "comment": "refused"}})


# ------------------------------------------- honest / 139
def test_honest_strict_fake_and_registry_139():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    res, fake, _ex = _place()
    assert res.ok is True and res.ticket == 5001
    assert fake.positions_store[0].volume == \
        pytest.approx(0.04)
    request = _req(alert_id="MT5-auction_rejection_hier-1")
    request.session_label = "london"
    request.pin_bar = True
    request.sweep_index = 90
    request.planned_targets = [2030.0]
    request.token_count = 5
    request.fencing_token = 3
    request.pass_rate = 0.87
    request.pwd_changed_at = "2026-01-01"
    res, fake, _ex = _place(request=request)
    assert res.ok is True and len(fake.sent) == 1
    for name in PLAYBOOK_NAMES:
        comment = safe_order_comment(name)
        assert comment.startswith(name[:17].rstrip("_")), name
        assert len(comment) <= 24, name
