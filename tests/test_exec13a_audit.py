"""Exec round13 slice A — executor/MT5 boundary, new shapes.

Beyond round12 (nested/wrapper/plain-English dissent, callback
vocab rebinding, huge-int, phrase secrets): accented/Armenian/
Cherokee homoglyph twins and currency/affix twins beside DONE,
bytearray dissent, bare retcode-int/string dissent under an
innocent extra, rot13/base32/base64/hex-encoded dissent,
duplicate-key JSON dissent, descriptor flipping on the re-read
(result/account/tick), Decimal hairs across the ATR floors,
split-secret tails and rot13/base32 secret dress, honest
token_count=/fencing_token= counters eaten by redaction, and
evil/flipping tzinfo crashing the export commands instead of a
named refusal.  Honest extras and all 139 registry names must
keep working; owner payloads rehearse through a strict fake.
"""
from __future__ import annotations

import base64
import codecs
import re
import time
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
)
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment
from goldenswing.execution.mt5_commands import (
    ExportAllError,
    build_export_all,
    build_export_fx,
)

SEC = "S3cr3t" + "Value99"


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def pos(ticket=5001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 0,
         "volume": 0.01, "price_open": 2000.0, "sl": 1990.0,
         "tp": 2020.0, "magic": 260101, "comment": "GS_other",
         "time": int(time.time())}
    d.update(kw)
    return NS(**d)


class StrictFake(FakeMT5):
    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
            assert request["volume"] >= 0.01
        return super().order_send(request)


def scripted(result):
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return result(request) if callable(result) else result
    return F()


def done(extra):
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="done", **extra))
    return fake, MT5Executor(fake).place_order(req())


# ---------------- homoglyph twins: accented / Armenian / Cherokee
@pytest.mark.parametrize("extra", [
    {"st\u00e4te": "rejected"},          # ä for a
    {"st\u00e0te": "rejected"},
    {"sta\u0301te": "rejected"},         # combining acute
    {"\u00e9xecuted": False},
    {"ex\u00e9cuted": False},
    {"r\u00e9tcode": 10006},
    {"retc\u00f6de": 10006},
    {"v\u0585lume": 0.0},                # Armenian oh for o
    {"c\u0585mment": "rejected"},
    {"tick\u0565t": 9999},
    {"d\u0565al": 0},
    {"st\u0561\u057f\u0565": "rejected"},
    {"st\u13aate": "rejected"},          # Cherokee GO ~ A
    {"pri\u0581e": 0.0},                 # Armenian ben ~ c
])
def test_homoglyph_twin_dissent_unknown(extra):
    fake, res = done(extra)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


# ------------------------- affix / currency twins
@pytest.mark.parametrize("extra", [
    {"state_usd": "rejected"},
    {"usd_state": "rejected"},
    {"state_gbp": "rejected"},
    {"state_xau": "rejected"},
    {"state_1": "rejected"},
    {"state2": "rejected"},
    {"state_v2": "rejected"},
    {"my_state": "rejected"},
    {"state_final": "rejected"},
    {"is_demo_usd": False},
    {"account_type_usd": "real"},
    {"retcode_usd": 10006},
    {"volume_usd": 0.0},
    {"price_eur": 0.0},
    {"ticket_gbp": 9999},
    {"deal_xau": 0},
    {"order_usd": 0},
    {"detail": {"state_usd": "rejected"}},
])
def test_affix_currency_twin_dissent_unknown(extra):
    fake, res = done(extra)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_affix_account_dissent_refused_presend():
    class F(FakeMT5):
        def account_info(self):
            info = super().account_info()
            info.is_demo_usd = False
            return info

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# ---------------- bytearray / bare retcode dissent
@pytest.mark.parametrize("extra", [
    {"detail": bytearray(b"rejected")},
    {"detail": [bytearray(b"rejected")]},
    {"detail": {"state": bytearray(b"rejected")}},
    {"detail": 10006},
    {"detail": [10006]},
    {"detail": (10006,)},
    {"detail": {10006}},
    {"extra": 10006},
    {"note": 10006},
    {"detail": "10006"},
    {"detail": ["10006"]},
])
def test_bytearray_and_bare_retcode_dissent_unknown(extra):
    fake, res = done(extra)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


@pytest.mark.parametrize("extra", [
    {"detail": 10009}, {"detail": [10009]}, {"detail": "10009"},
    {"detail": bytearray(b"filled")},
])
def test_reject_with_bare_positive_unknown(extra):
    fake = scripted(lambda r: NS(
        retcode=10006, order=0, deal=0, price=r["price"],
        volume=0.0, comment="rej", **extra))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


# ---------------- encoded dissent dress
@pytest.mark.parametrize("value", [
    codecs.encode("rejected", "rot_13"),
    codecs.encode("order was rejected", "rot_13"),
    base64.b32encode(b"rejected").decode(),
    base64.b32encode(b"order rejected").decode(),
    base64.b64encode(b"rejected").decode(),
    b"rejected".hex(),
])
def test_encoded_dissent_unknown(value):
    fake, res = done({"detail": value})
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


# ---------------- duplicate-key JSON dissent
@pytest.mark.parametrize("msg", [
    '{"retcode":10006,"retcode":10009}',
    '{"ok":false,"ok":true}',
    '{"ticket":0,"ticket":5001}',
    '{"deal":0,"deal":5001}',
    '{"executed":false,"executed":true}',
])
def test_duplicate_key_json_dissent_unknown(msg):
    _fake, res = done({"detail": msg})
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    r = OrderResult(True, ticket=5001, price=2000.3, volume=0.01,
                    message=msg, retcode=10009)
    assert r.ok is False
    assert r.reason_code == "order.unknown_broker"


# ---------------- descriptor flipping on the re-read
def test_result_retcode_flipping_after_first_read_unknown():
    class Flip:
        def __init__(self, r):
            self.order = 5001
            self.deal = 5001
            self.price = r["price"]
            self.volume = r["volume"]
            self.comment = "done"
            self.n = 0

        @property
        def retcode(self):
            self.n += 1
            return 10009 if self.n <= 1 else 10006

    fake = scripted(lambda r: Flip(r))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_result_ticket_flipping_after_first_read_unknown():
    class Flip:
        def __init__(self, r):
            self.retcode = 10009
            self.deal = 5001
            self.price = r["price"]
            self.volume = r["volume"]
            self.comment = "done"
            self.n = 0

        @property
        def order(self):
            self.n += 1
            return 5001 if self.n <= 1 else 0

    fake = scripted(lambda r: Flip(r))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_normalize_ok_flipping_unknown():
    class Flip:
        def __init__(self):
            self.ticket = 5001
            self.price = 2000.3
            self.volume = 0.01
            self.message = "done"
            self.retcode = 10009
            self.reason_code = None
            self.n = 0

        @property
        def ok(self):
            self.n += 1
            return self.n <= 1

    out = normalize_order_result(Flip())
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


def test_account_trade_mode_flipping_after_gate_never_clean():
    class FlipAcct:
        def __init__(self):
            self.n = 0
            self.login = 123
            self.currency = "USD"
            self.leverage = 500
            self.balance = 10000.0
            self.equity = 10000.0
            self.margin = 0.0
            self.margin_free = 10000.0
            self.trade_allowed = True
            self.name = "x"
            self.server = "s"
            self.company = "c"

        @property
        def trade_mode(self):
            self.n += 1
            return 0 if self.n <= 5 else 2

    class F(FakeMT5):
        def account_info(self):
            return self.acct

        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

    fake = F()
    fake.acct = FlipAcct()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False


def test_tick_bid_flipping_after_first_read_refused():
    class F(FakeMT5):
        def symbol_info_tick(self, symbol):
            tick = super().symbol_info_tick(symbol)

            class T:
                def __init__(self, t):
                    self.ask = t.ask
                    self.time = t.time
                    self.time_msc = t.time_msc
                    self.n = 0
                    self.b = t.bid

                @property
                def bid(self):
                    self.n += 1
                    return self.b if self.n <= 1 else 100.0

            return T(tick)

        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# ---------------- Decimal hairs across ATR floors
@pytest.mark.parametrize("kw", [
    {"atr": Decimal(10),
     "stop_loss": Decimal(1997) + Decimal("1e-15")},
    {"atr": Decimal(10),
     "take_profit": Decimal(2010) - Decimal("1e-15"),
     "targets": [2020.0]},
])
def test_decimal_hair_across_atr_floor_refused(kw):
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="done"))
    res = MT5Executor(fake).place_order(req(**kw))
    assert res.ok is False and fake.sent == []


# ---------------- secret tails / encoded secret dress
@pytest.mark.parametrize("msg", [
    "password=" + SEC[:6] + " " + SEC[6:],
    "password=" + SEC[:6] + "\n" + SEC[6:],
    "password is " + SEC[:6] + " " + SEC[6:],
    "token: " + SEC[:4] + " " + SEC[4:8] + " " + SEC[8:],
    codecs.encode("password=" + SEC, "rot_13"),
    base64.b32encode(("password=" + SEC).encode()).decode(),
    base64.b32hexencode(("password=" + SEC).encode()).decode(),
])
def test_secret_tail_and_encoded_dress_redacted(msg):
    out = OrderResult(False, message=msg).message
    assert SEC not in out
    assert SEC[6:] not in out
    assert codecs.encode(SEC, "rot_13") not in out
    assert base64.b32encode(
        ("password=" + SEC).encode()).decode() not in out


@pytest.mark.parametrize("msg", [
    "token_count=3", "fencing_token=7", "token_count: 3",
    "done token_count=3 fencing_token=7", "<redacted>",
    "password=<redacted>",
])
def test_honest_counters_and_redacted_survive(msg):
    out = OrderResult(True, ticket=5001, price=2000.3,
                      volume=0.01, message=msg,
                      retcode=10009).message
    assert out == msg


# ---------------- evil / flipping tzinfo in export commands
class _EvilTZ(tzinfo):
    def utcoffset(self, dt):
        raise RuntimeError("boom")

    def dst(self, dt):
        return None

    def tzname(self, dt):
        return "EVIL"


class _FlipTZ(tzinfo):
    def __init__(self):
        self.n = 0

    def utcoffset(self, dt):
        self.n += 1
        return timedelta(0) if self.n <= 1 else timedelta(hours=14)

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "FLIP"


@pytest.mark.parametrize("tz", [_EvilTZ(), _FlipTZ()])
def test_export_all_evil_tz_named_refusal(tz, tmp_path):
    with pytest.raises(ExportAllError, match="tz"):
        build_export_all(
            object(), tmp_path,
            from_dt=datetime(2026, 1, 1, tzinfo=tz),
            to_dt=datetime(2026, 1, 2, tzinfo=timezone.utc),
            tick_days=1)


@pytest.mark.parametrize("tz", [_EvilTZ(), _FlipTZ()])
def test_export_fx_evil_tz_named_refusal(tz, tmp_path):
    with pytest.raises(ExportAllError, match="tz"):
        build_export_fx(
            object(), tmp_path, months=1,
            now=datetime(2026, 1, 1, tzinfo=tz))


def test_export_lying_datetime_subclass_refused(tmp_path):
    class EvilDT(datetime):
        @property
        def year(self):
            return 2025

    with pytest.raises(ExportAllError, match="tz|datetime"):
        build_export_all(
            object(), tmp_path,
            from_dt=EvilDT(2026, 1, 1, tzinfo=timezone.utc),
            to_dt=datetime(2026, 1, 2, tzinfo=timezone.utc),
            tick_days=1)


# ---------------- honest extras / registry keep working
def test_honest_extras_and_registry_names_survive():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        comment = safe_order_comment("GS_" + name)
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)
        r = OrderResult(True, ticket=5001, price=2000.3,
                        volume=0.01, message=name, retcode=10009)
        assert r.ok is True and r.message == name
    fake, res = done({"detail": {
        "sweep_index": 3, "planned_targets": [2020.0],
        "session_open": True, "pin_bar": True,
        "token_count": 3, "fencing_token": 7}})
    assert res.ok is True and len(fake.sent) == 1


def test_honest_market_and_limit_place_strict():
    fake = StrictFake()
    ex = MT5Executor(fake)
    res = ex.place_order(req())
    assert res.ok is True
    assert fake.sent[-1]["action"] == 1
    res = ex.place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0],
        alert_id="t2"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 2  # BUY_LIMIT


# ---------------- owner rehearsal
def test_owner_payloads_strict_fake():
    # Killzone: market at 3668, named limit rests at 3719.9 —
    # never converted to a market order.
    fake = StrictFake(base_price=3668.0)
    ex = MT5Executor(fake)
    res = ex.place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone1"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 3  # SELL_LIMIT
    assert fake.sent[-1]["price"] == 3719.9
    assert ex.cancel_pending(res.ticket).ok is True

    # Manual SHORT adoption: SL survives, TP >= 1.50R.
    fake2 = StrictFake(base_price=3717.7)
    fake2.positions_store = [pos(
        ticket=7001, type=1, price_open=3700.0, sl=3733.0,
        tp=3650.0, magic=0, comment="manual")]
    ex2 = MT5Executor(fake2)
    res = ex2.modify_sl(7001, 3733.0, tp=3650.0)
    assert res.ok is True
    assert fake2.sent[-1]["sl"] == 3733.0
    assert (3700.0 - 3650.0) >= 1.50 * (3733.0 - 3700.0)
