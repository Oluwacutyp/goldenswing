"""Order round11 slice B audit: dispatch/placement seams
adjacent to the contract (not the MT5 boundary, not runner
identity pinning, not sizing).

NEW degenerate shapes beyond order10a/exec11a-b: synonym
outcome vocabulary under field names the dissent scan never
read (outcome/result/verdict/disposition/fill_status/
order_status/execution, is_filled/was_rejected/done, a deal
ticket beside a refusal); the same dissent answered
dynamically by __getattr__ (state/outcome/is_filled) and
encoded twin spellings the dynamic probe never asked for
(double-leet, underscore-dressed, homoglyph/fullwidth); a
refusal carrying volume beside ticket or price (or price+
volume with no ticket, or all three with no retcode) booked
as a clean refusal a caller re-arms beside a possible fill;
foreign-scale geometry at the shared guard (stop/target a
foreign instrument's scale from entry, a pending price a
factor-100 from entry_ref, epsilon/huge ATR); secret dress
in the request comment/alert identity and in refusal text
(JWT, URL credentials, OTP/PIN, seed/mnemonic, phrase keys);
dispatch wording synonyms (void/invalid/requote/frozen/
locked/trade-disabled/...) counted as placed; unknown-send
booking missing a volume-only fill fact and the
too-many-requests / reject-cancel outcomes; and a callback
swapping the send lock mid-dispatch reentering a duplicate
send.  Every degenerate fails closed named; honest shapes
(ticket+price refusal echo, pending-placed wording, FX-scale
geometry) stand.  A failed limit never converts to market.
Demo-only, registry 139.  Scratch only.
"""
import re
import threading
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5
from test_order6a_lane_audit import _gate_runner, _req

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.runner import _dispatch_ok

SEC = "S3cr3t" + "Value99"


def _ok_result(**kw):
    base = {"ok": True, "ticket": 7, "price": 2000.0,
            "volume": 0.01, "message": "done", "retcode": 10009}
    base.update(kw)
    return NS(**base)


def _req2(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


# --- (1) synonym outcome vocabulary ------------------------------
@pytest.mark.parametrize("kw", [
    {"outcome": "rejected"}, {"result": "rejected"},
    {"verdict": "cancelled"}, {"disposition": "unfilled"},
    {"fill_status": "rejected"}, {"order_status": "failed"},
    {"execution": "failed"}, {"execution_status": "denied"},
    {"outcome": 10006}, {"result": "error"},
    {"is_filled": False}, {"has_filled": False},
    {"was_rejected": True}, {"is_rejected": True},
    {"is_cancelled": True}, {"done": False},
    {"filled_flag": False},
])
def test_synonym_field_dissent_never_clean_take(kw):
    out = normalize_order_result(_ok_result(**kw))
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("kw", [
    {"outcome": "filled"}, {"fill_status": "filled"},
    {"is_filled": True}, {"was_rejected": False,
                            "outcome": "filled"},
    {"deal_ticket": 99}, {"deal": 99}, {"fill_price": 2000.0},
    {"state": "fully filled"}, {"status": "complete"},
])
def test_synonym_positive_beside_refusal_is_unknown(kw):
    # was_rejected=False alone agrees with a refusal; paired
    # with outcome=filled the fill claim dissents.
    out = normalize_order_result(NS(
        ok=False, ticket=None, price=0.0, volume=0.0,
        message="rej", retcode=10006,
        reason_code="order.broker_rejected", **kw))
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


def test_synonym_agreeing_claims_stand():
    out = normalize_order_result(_ok_result(
        outcome="filled", is_filled=True, was_rejected=False,
        state="fully filled"))
    assert out.ok is True and out.ticket == 7
    out = normalize_order_result(NS(
        ok=False, ticket=7, price=2000.0, volume=0.0,
        message="rej", retcode=10006,
        reason_code="order.broker_rejected",
        outcome="rejected", is_filled=False))
    assert out.ok is False
    assert out.reason_code == "order.broker_rejected"


# --- (2) dynamic / encoded dissent -------------------------------
class _Dyn:
    def __init__(self, extra):
        self.__dict__.update(
            ok=True, ticket=7, price=2000.0, volume=0.01,
            message="done", retcode=10009)
        self._extra = extra

    def __getattr__(self, name):
        if name in self._extra:
            return self._extra[name]
        raise AttributeError(name)


@pytest.mark.parametrize("extra", [
    {"state": "rejected"}, {"outcome": "rejected"},
    {"is_filled": False}, {"filled": False},
    {"executed": False}, {"t1ck3t": 8}, {"ticket_": 8},
    {"_ticket": 8}, {"tick\u0435t": 8}, {"\uff54icket": 8},
    {"r3tc0d3": 10006},
])
def test_dynamic_dissent_never_clean_take(extra):
    out = normalize_order_result(_Dyn(extra))
    assert out.ok is False
    assert out.reason_code in ("order.unknown_broker",
                               "order.result_unreadable")


def test_dynamic_honest_delegation_stands():
    out = normalize_order_result(_Dyn({}))
    assert out.ok is True and out.ticket == 7


# --- (3) refusal carrying fill facts -----------------------------
@pytest.mark.parametrize("kw", [
    {"ticket": 7, "volume": 0.01},
    {"price": 2000.0, "volume": 0.01},
    {"ticket": 7, "price": 2000.0, "volume": 0.01},
])
@pytest.mark.parametrize("retcode,reason", [
    (10006, "order.broker_rejected"),
    (10016, "order.invalid_stops"),
    (None, "order.invalid_stops"),
])
def test_refusal_with_volume_fact_is_unknown(kw, retcode, reason):
    # Volume is the fact honest refusal producers strip (the
    # ticket+price echo of a rejected order is pinned clean);
    # volume beside ticket/price is a possible partial fill.
    out = OrderResult(False, retcode=retcode,
                      reason_code=reason, message="rej", **kw)
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"
    assert out.ticket == kw.get("ticket")


def test_refusal_ticket_price_echo_stays_clean():
    out = OrderResult(False, ticket=7, price=2000.0,
                      retcode=10006,
                      reason_code="order.broker_rejected")
    assert out.reason_code == "order.broker_rejected"
    out = OrderResult(False, ticket=7, retcode=10006,
                      reason_code="order.broker_rejected")
    assert out.reason_code == "order.broker_rejected"


# --- (4) foreign-scale / hair geometry at the shared guard -------
@pytest.mark.parametrize("kw", [
    {"stop_loss": 20.0},                       # FX-scale stop
    {"stop_loss": 900.0},                      # >half entry away
    {"take_profit": 3100.0, "targets": [3100.0]},
    {"targets": [2020.0, 3100.0]},
    {"order_kind": "limit", "order_price": 20.0,
     "stop_loss": 19.0, "take_profit": 22.0, "targets": [22.0]},
    {"order_kind": "stop", "order_price": 200000.0,
     "stop_loss": 199000.0, "take_profit": 203000.0,
     "targets": [203000.0]},
    {"atr": 5000.0},                           # ATR > half entry
    {"atr": 0.001},                            # epsilon ATR
])
def test_foreign_scale_geometry_refused(kw):
    out = validate_order_request(_req2(**kw))
    assert out is not None and out.ok is False
    assert out.reason_code.startswith("order.")


def test_honest_geometry_scales_stand():
    assert validate_order_request(_req2()) is None
    # FX-scale instrument, coherent on its own scale.
    assert validate_order_request(_req2(
        symbol="EURUSD", entry_ref=1.10, stop_loss=1.09,
        take_profit=1.12, targets=[1.12], atr=0.005)) is None
    # Pending at the POI, entry_ref the same level.
    assert validate_order_request(_req2(
        order_kind="limit", order_price=1995.0,
        entry_ref=1995.0, stop_loss=1985.0,
        take_profit=2015.0, targets=[2015.0], atr=10.0)) is None
    # No ATR declared stays absent, never invented.
    assert validate_order_request(_req2(atr=0.0)) is None


# --- (5) secret dress in comment / alert / refusal text ----------
@pytest.mark.parametrize("kw", [
    {"comment": f"password={SEC}"},
    {"comment": f"token {SEC}"},
    {"alert_id": "login" + "12345678"},
    {"comment": f"https://user:{SEC}@example.com/x"},
])
def test_secret_dress_request_refused(kw):
    out = validate_order_request(_req2(**kw))
    assert out is not None and out.ok is False
    assert SEC not in out.message


@pytest.mark.parametrize("text", [
    f"jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.{SEC}xyz",
    f"https://user:{SEC}@example.com/x",
    f"mysql://root:{SEC}@host/db",
    "otp 123456 code", "otp is 123456", "pin: 9876",
    "verification code 123456",
    f"seed phrase {SEC}", f"mnemonic {SEC}",
    f"pass word is {SEC}", f"credentials are {SEC}",
    f"secret key is {SEC}", f"access key {SEC}",
    f"private key {SEC}", f"token -> {SEC}",
    f"-----BEGIN PRIVATE KEY----- {SEC}",
    f"Authorization: Digest username=x response={SEC}",
])
def test_secret_dress_refusal_text_redacted(text):
    out = OrderResult(False, message=text,
                      reason_code="order.broker_rejected")
    assert SEC not in out.message
    assert "123456" not in out.message
    assert "9876" not in out.message


def test_ordinary_refusal_wording_stands():
    out = OrderResult(
        False, message="account blown margin call rejected",
        reason_code="order.no_money")
    assert out.message == "account blown margin call rejected"


# --- (6) dispatch wording synonyms -------------------------------
@pytest.mark.parametrize("suffix", [
    " void", " invalid", " requote", " trade disabled",
    " off quotes", " price changed", " too many requests",
    " order changed", " frozen", " locked", " will execute",
    " not opened", " never filled", " no money",
    " autotrading disabled",
])
def test_dispatch_synonym_refusal_never_placed(suffix):
    msg = "✅ BUY 0.01 lots @ ~2000.0 (ticket 7)" + suffix
    assert _dispatch_ok(NS(handled=True, message=msg)) is False


def test_dispatch_honest_placed_stands():
    assert _dispatch_ok(NS(
        handled=True,
        message="✅ BUY 0.01 lots @ ~2000.0 (ticket 7)")) is True
    # A resting limit is placed truth, not a refusal.
    assert _dispatch_ok(NS(
        handled=True,
        message="📄 BUY 0.01 lots @ ~1995.0 (ticket 7) "
                "limit pending")) is True


# --- (7) unknown-send booking ------------------------------------
def test_book_unknown_volume_only_and_ambiguous_codes(tmp_path):
    r = _gate_runner(tmp_path)
    for res in (
            NS(ok=False, ticket=None, price=0.0, volume=0.01,
               message="rej", retcode=10006,
               reason_code="order.broker_rejected"),
            NS(ok=False, ticket=None, price=0.0, volume=0.0,
               message="slow down", retcode=10024,
               reason_code="order.too_many_requests"),
            NS(ok=False, ticket=None, price=0.0, volume=0.0,
               message="activation rejected", retcode=10041,
               reason_code="order.reject_cancel")):
        stats = {}
        assert r._book_unknown_send(stats, "pb", res) is True
        assert stats.get("order_unknown") == 1
    # A definitive requote with no fill facts stays clean.
    stats = {}
    assert r._book_unknown_send(stats, "pb", NS(
        ok=False, ticket=None, price=0.0, volume=0.0,
        message="requote", retcode=10004,
        reason_code="order.requote")) is False
    assert stats == {}


# --- (8) callback flipping state mid-dispatch --------------------
def test_lock_swap_callback_never_duplicate_send(tmp_path):
    r = _gate_runner(tmp_path)
    sent = []
    nested = []

    class Exec:
        def account_state(self):
            return NS(trade_mode=0, login=123, connected=True,
                      balance=67500.0, equity=67500.0,
                      free_margin=67500.0, currency="USD",
                      server=None, trade_allowed=True,
                      trade_expert=True)

        def positions(self, symbol=None):
            return []

        def pending_orders(self, symbol=None):
            return []

        def place_order(self, request):
            sent.append(request)
            if len(sent) == 1:
                # Flip every plain-attribute pin, then reenter.
                r._order_send_inflight = False
                r._order_send_lock = threading.Lock()
                nested.append(
                    r._place_order_gated(self, _req()))
            return OrderResult(True, ticket=7001, price=2000.0,
                               volume=request.volume,
                               retcode=10009)

    out = r._place_order_gated(Exec(), _req())
    assert out.ok is True
    assert len(sent) == 1
    assert nested and nested[0].ok is False
    assert nested[0].reason_code == "order.duplicate_inflight"


# --- (9) composed strict-fake rehearsals -------------------------
class _StrictFake(FakeMT5):
    """Terminal rules: comment alnum+underscore <=24, canonical
    action/type/filling/time enums only."""

    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
        return super().order_send(request)


def test_composed_market_and_limit_strict_fake(tmp_path):
    fake = _StrictFake(base_price=2000.0, balance=67500.0)
    r = _gate_runner(tmp_path)
    out = r._place_order_gated(
        MT5Executor(mt5_module=fake, magic=260101), _req())
    assert out.ok is True and out.ticket
    assert fake.sent[-1]["action"] == 1

    fake2 = _StrictFake(base_price=2000.0, balance=67500.0)
    r2 = _gate_runner(tmp_path)
    out2 = r2._place_order_gated(
        MT5Executor(mt5_module=fake2, magic=260101),
        _req(order_kind="limit", order_price=1995.0,
             entry_ref=1995.0, stop_loss=1985.0,
             take_profit=2015.0, targets=[2015.0]))
    assert out2.ok is True and out2.ticket
    assert fake2.sent[-1]["action"] == 5
    assert fake2.sent[-1]["type"] == 2  # BUY_LIMIT


def test_failed_limit_never_converts_to_market(tmp_path):
    class Rejecting(_StrictFake):
        def order_send(self, request):
            assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                                request.get("comment", "GS"))
            self.sent.append(dict(request))
            return NS(retcode=10006, order=0, deal=0,
                      price=request.get("price", 0.0),
                      volume=0.0, comment="rejected")

    fake = Rejecting(base_price=2000.0, balance=67500.0)
    r = _gate_runner(tmp_path)
    out = r._place_order_gated(
        MT5Executor(mt5_module=fake, magic=260101),
        _req(order_kind="limit", order_price=1995.0,
             entry_ref=1995.0, stop_loss=1985.0,
             take_profit=2015.0, targets=[2015.0]))
    assert out.ok is False
    # Exactly one send, and it stayed a pending limit.
    assert len(fake.sent) == 1
    assert fake.sent[0]["action"] == 5
    assert fake.sent[0]["type"] == 2


def test_registry_139():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
