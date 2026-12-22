"""Order round12 slice B audit: dispatch seams.

NEW degenerate shapes beyond order11b/exec12b: error/reason/
code-field dissent beside a DONE claim (error="rejected",
error_code/return_code=10006, reason="rejected"), filled-
volume / position-ticket facts beside a clean refusal,
plain-English outcome wording the phrase scan never read
(declined / not accepted / zero fill / no execution /
bounced / aborted / killed beside DONE; submitted / resting
/ working beside a refusal), dynamic __getattr__ dissent
under reversed/underscore/fullwidth spellings and the new
field names, environment/feed-status/is-stale dissent at
the result seam, eligibility synonyms beyond exec12b
(approved/allowed/enabled/ready, blocked/veto/halted/
paused/disabled, watch-only/shadow/paper-only/dry-run,
do-not-trade) on candidate/feed/funnel/validity/dispatch
records, order_side/symbol_name/magic_id identity synonyms,
funnel error/retcode/filled-volume dissent beside a fill
and a prose container hiding a verdict dict, unknown-send
booking missing filled-volume/position-ticket/submitted
facts, ATR geometry floors at the shared validate guard
(stop < 0.30 ATR / target < 1.00 ATR with ATR declared),
and registry-name overreach (vol_failed_expansion /
auction_value_rejection dispatch messages refused as
refusals).  Every degenerate fails closed named; honest
shapes (session_*/pin_bar/sweep_index/planned_targets/
token_count/fencing_token, pending filled_volume=0,
error_code=0, agreeing synonyms, all 139 registry names)
stand.  A rejected limit never converts to market.
Demo-only, registry 139.  Scratch only.
"""
import re
import threading
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5
from test_order6a_lane_audit import PB, _gate_runner, _live_runner, _live_sig, _req

from goldenswing.execution import funnel as fn
from goldenswing.execution import validity
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import _candidate_dissent, _feed_dissent
from goldenswing.execution.runner import _dispatch_ok, _signal_ok


def _ok(**kw):
    base = {"ok": True, "ticket": 7, "price": 2000.0,
            "volume": 0.01, "message": "done",
            "retcode": 10009}
    base.update(kw)
    return NS(**base)


def _no(**kw):
    base = {"ok": False, "ticket": None, "price": 0.0,
            "volume": 0.0, "message": "rej", "retcode": 10006,
            "reason_code": "order.broker_rejected"}
    base.update(kw)
    return NS(**base)


# --- (1) error/reason/code dissent beside DONE -------------------
@pytest.mark.parametrize("kw", [
    {"error": "rejected"}, {"error": "order declined"},
    {"error_message": "not accepted"},
    {"reason": "rejected"}, {"reason": "zero fill"},
    {"error_code": 10006}, {"return_code": 10006},
    {"broker_code": 10016}, {"response_code": 10006},
    {"code": 10006}, {"error_code": 5},
    {"approved": False}, {"allowed": False},
    {"enabled": False}, {"ready": False},
    {"blocked": True}, {"veto": True}, {"halted": True},
    {"paused": True}, {"disabled": True},
    {"watch_only": True}, {"observe_only": True},
    {"shadow": True}, {"paper_only": True},
    {"dry_run": True}, {"do_not_trade": True},
    {"is_stale": True}, {"disconnected": True},
    {"offline": True}, {"feed_status": "closed"},
    {"connection_status": "disconnected"},
    {"environment": "live"}, {"environment": "real"},
    {"env": "production"}, {"account_env": "mainnet"},
    {"detail": {"error": "rejected"}},
    {"wrapper": {"error_code": 10006}},
    {"flags": ["blocked"]},
])
def test_error_code_eligibility_dissent_never_take(kw):
    out = normalize_order_result(_ok(**kw))
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("kw", [
    {"filled_volume": 0.01}, {"executed_volume": 0.01},
    {"filled_qty": 1}, {"position_ticket": 99},
    {"order_id": 99}, {"ticket_id": 99},
    {"error": "filled successfully"},
    {"error_code": 10009}, {"return_code": 10008},
    {"detail": {"filled_volume": 0.01}},
])
def test_fill_fact_beside_refusal_is_unknown(kw):
    out = normalize_order_result(_no(**kw))
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


def test_result_honest_extras_stand():
    out = normalize_order_result(_ok(
        error="", error_code=0, return_code=0,
        approved=True, blocked=False, watch_only=False,
        is_stale=False, feed_status="open",
        environment="demo", filled_volume=0.01,
        position_ticket=7, session_label="london",
        pin_bar=True, sweep_index=90,
        planned_targets=[2030.0], token_count=12,
        fencing_token=3))
    assert out.ok is True and out.ticket == 7
    # A resting pending honestly carries filled_volume=0.
    out = normalize_order_result(_ok(
        retcode=10008, price=1995.0, filled_volume=0.0,
        message="placed pending"))
    assert out.ok is True
    # A clean refusal with agreeing error fields stands.
    out = normalize_order_result(_no(
        error="rejected", error_code=10006,
        filled_volume=0.0, environment="demo"))
    assert out.ok is False
    assert out.reason_code == "order.broker_rejected"


# --- (2) plain-English outcome wording ---------------------------
@pytest.mark.parametrize("msg", [
    "order declined by broker", "order not accepted",
    "unaccepted", "zero fill", "no execution",
    "order bounced", "order aborted", "order killed",
    "order dropped", "never went through",
    "did not go through", "broker said no",
    "position not found", "fill zero",
])
def test_message_refusal_wording_never_take(msg):
    out = normalize_order_result(_ok(message=msg))
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"
    out = OrderResult(True, ticket=7, price=2000.0,
                      volume=0.01, message=msg,
                      retcode=10009)
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("msg", [
    "order submitted", "order resting", "order working",
    "order queued", "now resting at broker",
    "position live",
])
def test_message_placed_wording_beside_refusal_unknown(msg):
    out = normalize_order_result(_no(message=msg))
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


def test_message_honest_wording_stands():
    out = normalize_order_result(_ok(
        message="done, kill switch not active"))
    assert out.ok is True
    out = normalize_order_result(_no(
        message="kill switch active, order rejected"))
    assert out.reason_code == "order.broker_rejected"


# --- (3) dynamic / encoded dissent providers ---------------------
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
    {"error": "rejected"}, {"error_code": 10006},
    {"filled_volume": 0.01, "ok2": 1},
    {"emoctuo": "rejected"}, {"detcejer": True},
    {"_error": "rejected"}, {"error_": "rejected"},
    {"\uff45rror": "rejected"}, {"3rr0r": "rejected"},
    {"is_stale": True}, {"feed_status": "closed"},
    {"environment": "live"}, {"approved": False},
    {"blocked": True}, {"watch_only": True},
    {"position_ticket": 999},
])
def test_dynamic_new_dissent_never_take(extra):
    # filled_volume>0 beside ok agrees; pair it with a
    # refusal claim so the dynamic fact must be read.
    if "filled_volume" in extra:
        extra = {"error": "rejected", **extra}
    out = normalize_order_result(_Dyn(extra))
    assert out.ok is False
    assert out.reason_code in ("order.unknown_broker",
                               "order.result_unreadable")


def test_dynamic_honest_stands():
    out = normalize_order_result(_Dyn({}))
    assert out.ok is True and out.ticket == 7


# --- (4) dispatch record wording + fields ------------------------
@pytest.mark.parametrize("suffix", [
    " not accepted", " unaccepted", " zero fill",
    " no execution", " killed", " dropped",
    " submitted only", " in transit", " broker said no",
    " order died", " never went through",
    " did not go through", " fill zero",
    " position not found", " paper trade", " test order",
    " would have filled", " pending approval",
    " requires approval", " on hold",
    " trade context busy", " server busy",
    " connection lost", " deviation exceeded",
])
def test_dispatch_wording_never_placed(suffix):
    msg = "✅ BUY 0.01 lots @ ~2000.0 (ticket 7)" + suffix
    assert _dispatch_ok(NS(handled=True, message=msg)) is False


@pytest.mark.parametrize("extra", [
    {"error": "rejected"}, {"outcome": "rejected"},
    {"state": "rejected"}, {"is_filled": False},
    {"filled": False}, {"approved": False},
    {"blocked": True}, {"watch_only": True},
    {"is_stale": True}, {"is_live": True},
    {"environment": "live"},
    {"detail": {"outcome": "rejected"}},
    {"flags": ["rejected"]}, {"error_code": 10006},
    {"filled_volume": 0},
])
def test_dispatch_field_dissent_never_placed(extra):
    res = NS(handled=True,
             message="✅ BUY 0.01 lots @ ~2000.0 (ticket 7)")
    for k, v in extra.items():
        setattr(res, k, v)
    assert _dispatch_ok(res) is False


def test_dispatch_registry_names_and_honest_stand():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _dispatch_ok(NS(
            handled=True,
            message=f"✅ {name} BUY 0.01 lots @ ~2000.0 "
                    "(ticket 7)")) is True, name
        assert _signal_ok(
            NS(direction=1, score=80.0, index=100,
               playbook=name, session_label="london",
               pin_bar=True, sweep_index=90,
               planned_targets=[2030.0], token_count=5,
               fencing_token=2),
            bar_t=100, n_bars=200) is True, name
    # A refusal beside the registry name still refuses.
    assert _dispatch_ok(NS(
        handled=True,
        message="✅ auction_value_rejection rejected "
                "0.01 lots @ ~2000.0 (ticket 7)")) is False
    assert _dispatch_ok(NS(
        handled=True,
        message="📄 BUY 0.01 lots @ ~1995.0 (ticket 7) "
                "limit pending")) is True


@pytest.mark.parametrize("key,value", [
    ("approved", False), ("allowed", False),
    ("enabled", False), ("ready", False),
    ("blocked", True), ("veto", True), ("halted", True),
    ("watch_only", True), ("shadow", True),
    ("is_stale", True), ("error", "rejected"),
    ("outcome", "rejected"), ("environment", "live"),
    ("is_live", True),
])
def test_signal_new_dissent(key, value):
    sig = NS(direction=1, score=80.0, index=100)
    setattr(sig, key, value)
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False


# --- (5) candidate / feed identity dissent -----------------------
@pytest.mark.parametrize("key,value", [
    ("approved", False), ("allowed", False),
    ("enabled", False), ("ready", False),
    ("qualified", False), ("gate_passed", False),
    ("blocked", True), ("veto", True), ("halted", True),
    ("paused", True), ("disabled", True),
    ("do_not_trade", True), ("no_trade", True),
    ("skip", True), ("watch_only", True),
    ("observe_only", True), ("monitor_only", True),
    ("shadow", True), ("paper_only", True),
    ("test_only", True), ("dry_run", True),
    ("is_stale", True), ("feed_connected", False),
    ("connected", False), ("error", "rejected"),
    ("outcome", "rejected"), ("state", "rejected"),
    ("account_type", "real"), ("real_money", True),
    ("live_account", True), ("order_side", "sell"),
    ("position_side", "short"), ("entry_side", "sell"),
    ("symbol_name", "EURUSD"),
    ("instrument_name", "EURUSD"), ("magic_id", 999999),
    ("ea_magic", 999999), ("expert_magic", 999999),
    ("nested", {"approved": False}),
    ("detail", {"outcome": "rejected"}),
    ("wrapper", {"blocked": True}),
    ("meta", {"watch_only": True}),
    ("flags", ["rejected"]), ("tags", ["blocked"]),
])
def test_candidate_new_dissent(key, value):
    sig = _live_sig()
    setattr(sig, key, value)
    assert _candidate_dissent(
        sig, 1, "XAUUSD", 260101, 2000.0, 1990.0) is not None


def test_candidate_honest_extras_stand():
    sig = _live_sig()
    sig.session_label = "london"
    sig.session_direction = 1
    sig.pin_bar = True
    sig.pin_bar_score = 9
    sig.sweep_index = 90
    sig.planned_targets = [2030.0]
    sig.token_count = 12
    sig.fencing_token = 3
    sig.approved = True
    sig.blocked = False
    sig.watch_only = False
    sig.simulated = True  # demo/simulated agrees demo-only
    sig.order_side = "buy"
    sig.symbol_name = "XAUUSD"
    sig.magic_id = 260101
    sig.live_context = {"direction": -1, "bias": 0}
    assert _candidate_dissent(
        sig, 1, "XAUUSD", 260101, 2000.0, 1990.0) is None


@pytest.mark.parametrize("key,value", [
    ("is_stale", True), ("feed_status", "closed"),
    ("market_open", False), ("trading_enabled", False),
    ("enabled", False), ("halted", True),
    ("paused", True), ("disconnected", True),
    ("offline", True), ("account_type", "real"),
    ("real_money", True), ("symbol_name", "EURUSD"),
    ("ticker", "EURUSD"), ("error", "rejected"),
    ("outcome", "rejected"), ("state", "disconnected"),
    ("nested", {"connected": False}),
    ("detail", {"connected": False}),
])
def test_feed_new_dissent(key, value):
    feed = NS()
    setattr(feed, key, value)
    assert _feed_dissent(feed, "XAUUSD") is not None


def test_feed_honest_stands():
    feed = NS(connected=True, is_stale=False,
              feed_status="open", symbol_name="XAUUSD",
              session_label="london", token_count=4)
    assert _feed_dissent(feed, "XAUUSD") is None


def test_composed_candidate_watch_only_never_places(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    sig.watch_only = True
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


def test_composed_honest_extras_still_place(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    sig.session_label = "london"
    sig.pin_bar = True
    sig.sweep_index = 90
    sig.planned_targets = [2030.0]
    sig.token_count = 12
    sig.fencing_token = 3
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


# --- (6) funnel / validity dissent beside a fill -----------------
_FILL = {"result": "accepted", "order_result": "filled"}


@pytest.mark.parametrize("extra", [
    {"error": "rejected"}, {"error_code": 10006},
    {"return_code": 10006}, {"retcode": 10006},
    {"is_filled": False}, {"filled_volume": 0},
    {"approved": False}, {"allowed": False},
    {"enabled": False}, {"ready": False},
    {"halted": True}, {"paused": True},
    {"disabled": True}, {"do_not_trade": True},
    {"watch_only": True}, {"observe_only": True},
    {"shadow": True}, {"paper_only": True},
    {"dry_run": True}, {"is_live": True},
    {"environment": "live"}, {"demo": False},
    {"connected": False}, {"feed_connected": False},
    {"is_stale": True}, {"disconnected": True},
    {"status": "not accepted"},
    {"detail": {"outcome": "rejected"}},
    {"note": {"status": "refused"}},
])
def test_funnel_new_dissent_never_ordered(extra):
    dec = {**_FILL, **extra}
    assert fn.decision_bucket(dec) != "ordered"
    term = fn.terminal_decision(dec)
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


def test_funnel_honest_stands():
    dec = {**_FILL, "session_score": 80, "pin_bar": True,
           "planned_targets": [2030.0], "sweep_index": 90,
           "token_count": 5, "fencing_token": 2,
           "error": "", "error_code": 0, "retcode": 10009,
           "filled_volume": 0.01, "approved": True,
           "environment": "demo", "demo": True,
           "reason": "rejected alternatives discussed",
           "note": "order rejected earlier, then filled"}
    assert fn.decision_bucket(dec) == "ordered"


def test_funnel_resolved_narration_vs_live_dissent():
    # Battery79: resolved rejection narration beside exact
    # fill facts stands; live dissent beside the same fill
    # still refuses, including a second live phrase after a
    # resolved one.
    for note in ("order rejected earlier, then filled",
                 "broker rejected previously, later placed",
                 "order rejected initially, now executed"):
        dec = {**_FILL, "retcode": 10009,
               "filled_volume": 0.01, "note": note}
        assert fn.decision_bucket(dec) == "ordered", note
    for note in ("order rejected", "broker rejected it",
                 "order was not filled",
                 ("order rejected earlier, then filled; "
                  "broker rejected it"),
                 "order rejected earlier"):
        dec = {**_FILL, "retcode": 10009,
               "filled_volume": 0.01, "note": note}
        assert fn.decision_bucket(dec) != "ordered", note


@pytest.mark.parametrize("extra", [
    {"eligible": False}, {"approved": False},
    {"blocked": True}, {"veto": True}, {"stale": True},
    {"is_stale": True}, {"replay": True},
    {"is_live": True}, {"environment": "live"},
    {"demo": False}, {"connected": False},
    {"feed_connected": False}, {"outcome": "rejected"},
    {"error": "rejected"}, {"watch_only": True},
    {"shadow": True}, {"halted": True}, {"paused": True},
    {"nested": {"approved": False}},
])
def test_validity_new_dissent_kills(extra):
    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0, **extra}
    ev = validity.gather_evidence(ctx)
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is False


def test_validity_honest_stands():
    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0, "session_label": "london",
           "pin_bar": True, "sweep_index": 90,
           "planned_targets": [2030.0], "approved": True,
           "environment": "demo", "token_count": 5,
           "fencing_token": 2}
    ev = validity.gather_evidence(ctx)
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is True


# --- (7) unknown-send booking ------------------------------------
@pytest.mark.parametrize("kw", [
    {"filled_volume": 0.01}, {"executed_volume": 0.01},
    {"position_ticket": 99}, {"deal_ticket": 99},
    {"order_id": 99}, {"outcome": "filled"},
    {"error": "filled successfully"},
    {"error_code": 10009}, {"return_code": 10009},
    {"message": "order submitted"},
    {"message": "order resting"},
    {"message": "order working"},
])
def test_book_unknown_new_fill_facts(tmp_path, kw):
    r = _gate_runner(tmp_path)
    base = {"ok": False, "ticket": None, "price": 0.0,
            "volume": 0.0, "message": "rej",
            "retcode": 10006,
            "reason_code": "order.broker_rejected"}
    base.update(kw)
    stats = {}
    assert r._book_unknown_send(stats, "pb", NS(**base)) is True
    assert stats.get("order_unknown") == 1


def test_book_unknown_clean_refusal_stands(tmp_path):
    r = _gate_runner(tmp_path)
    stats = {}
    assert r._book_unknown_send(stats, "pb", NS(
        ok=False, ticket=None, price=2000.0, volume=0.0,
        message="requote", retcode=10004,
        reason_code="order.requote",
        error="requote", error_code=10004)) is False
    assert stats == {}


# --- (8) ATR geometry floors at the shared guard -----------------
def _req2(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1", "atr": 10.0}
    d.update(kw)
    return OrderRequest(**d)


@pytest.mark.parametrize("kw", [
    {"stop_loss": 1999.9},                    # 0.01 ATR stop
    {"stop_loss": 1997.1},                    # 0.29 ATR stop
    {"take_profit": 2005.0, "targets": [2005.0]},
    {"targets": [2009.0]},                    # 0.90 ATR target
    {"direction": -1, "stop_loss": 2000.5,
     "take_profit": 1980.0, "targets": [1980.0]},
    {"order_kind": "limit", "order_price": 1995.0,
     "entry_ref": 1995.0, "stop_loss": 1994.0,
     "take_profit": 2015.0, "targets": [2015.0]},
])
def test_atr_geometry_floors_at_validate(kw):
    out = validate_order_request(_req2(**kw))
    assert out is not None and out.ok is False
    assert out.reason_code == "order.invalid_stops"
    assert "ATR" in out.message


def test_atr_geometry_honest_stands():
    assert validate_order_request(_req2()) is None
    # Exactly at the floors stands.
    assert validate_order_request(_req2(
        stop_loss=1997.0, take_profit=2010.0,
        targets=[2010.0])) is None
    # No ATR declared stays absent, never invented.
    assert validate_order_request(_req2(
        atr=0.0, stop_loss=1999.9)) is None
    # FX-scale coherent geometry stands.
    assert validate_order_request(_req2(
        symbol="EURUSD", entry_ref=1.10, stop_loss=1.09,
        take_profit=1.12, targets=[1.12], atr=0.005)) is None
    # Owner killzone shape: far SELL limit, coherent ATR.
    assert validate_order_request(_req2(
        direction=-1, order_kind="limit",
        order_price=3719.9, entry_ref=3719.9,
        stop_loss=3735.0, take_profit=3650.0,
        targets=[3650.0])) is None


# --- (9) composed strict-fake + callback + owner shapes ----------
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


def test_composed_strict_fake_market_and_limit(tmp_path):
    # Regression pin: the exec12b account "data" synonym
    # compound-matched __dataclass_fields__ on AccountState
    # and the demo gate refused every MT5Executor send.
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
    assert fake2.sent[-1]["type"] == 2


def test_failed_limit_never_converts_to_market(tmp_path):
    class Rejecting(_StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10006, order=0, deal=0,
                      price=request.get("price", 0.0),
                      volume=0.0, comment="declined")

    fake = Rejecting(base_price=2000.0, balance=67500.0)
    r = _gate_runner(tmp_path)
    out = r._place_order_gated(
        MT5Executor(mt5_module=fake, magic=260101),
        _req(order_kind="limit", order_price=1995.0,
             entry_ref=1995.0, stop_loss=1985.0,
             take_profit=2015.0, targets=[2015.0]))
    assert out.ok is False
    assert len(fake.sent) == 1
    assert fake.sent[0]["action"] == 5
    assert fake.sent[0]["type"] == 2  # BUY_LIMIT, never market


def test_callback_clearing_locks_never_duplicate(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    orig = r.executor.place_order
    sent = []
    nested = []

    def place(request):
        sent.append(request)
        if len(sent) == 1:
            for attr in ("_order_dispatch_active",
                         "_layer_dispatch_active",
                         "_order_send_inflight"):
                if hasattr(r, attr):
                    setattr(r, attr, False)
            for attr in ("_order_dispatch_lock",
                         "_layer_dispatch_lock",
                         "_order_send_lock",
                         "_mutation_lock"):
                if hasattr(r, attr):
                    setattr(r, attr, threading.RLock())
            nested.append(
                r._dispatch_order_or_layer(PB, _live_sig(), {}))
            nested.append(
                r._place_order_gated(r.executor, _req()))
        return orig(request)

    r.executor.place_order = place
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert len(sent) == 1
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1
    assert nested[0] == "refused"
    assert nested[1].ok is False
    assert nested[1].reason_code == "order.duplicate_inflight"


def test_owner_killzone_limit_and_inversion_market(tmp_path):
    def result(req, out):
        return OrderResult(True, ticket=out.ticket,
                           price=req.order_price,
                           volume=req.volume, retcode=10008)

    r = _live_runner(tmp_path, result)
    r._last_tick = {**(r._last_tick or {}), "mid": 3668.0,
                    "bid": 3667.85, "ask": 3668.15}
    sig = NS(direction=-1, score=80.0, entry_ref=3719.9,
             invalidation=3735.0, targets=[3650.0], atr=10.0,
             index=100, session_label="killzone",
             pin_bar=True, sweep_index=90,
             planned_targets=[3650.0])
    stats = {}
    pre = r._order_snapshot(stats)
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    state = next(iter(r._pending_orders.values()))
    assert state.kind == "limit"
    assert state.level == pytest.approx(3719.9)
    assert r._order_outcome(stats, pre, holding=False) == (
        "placed_pending", None)


def test_registry_139():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
