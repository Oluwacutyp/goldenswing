"""Order round14 slice B audit: dispatch / exactly-once.

NEW beyond order13b/exec14: duplicate dispatch identity
dress (same bar instant respelled T/space/Z/offset/epoch
dispatched twice; identical gated send re-sent), partial/
unknown-state re-dispatch (unnamed retcode / unknown reason
code booked clean NOT TAKEN and re-armed), fresh veto/halt/
permission/duplicate synonyms (embargoed/revoked/barred/
trade_ban/permission_denied/breaker_tripped/trading_halted/
already_dispatched/...), direction/mode/reason synonyms,
generator note + generator filled_volume lies, numeric/
word boolean dress (vetoed=2, eligible=0.0/"denied"), and
*_key secret dress.  Honest pins, strict fake, killzone
limit, layer cap, TAKE only filled/placed_pending and all
139 registry names stand.  Demo-only, registry 139.
Scratch only.
"""
import re
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5
from test_order6a_lane_audit import PB, _gate_runner, _live_runner, _live_sig, _req

from goldenswing.execution import funnel as fn
from goldenswing.execution import validity
from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import (
    _candidate_dissent,
    _feed_dissent,
    _safe_refusal_text,
    _sig_alert_id,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.runner import _dispatch_ok, _signal_ok

TRUE14 = [
    "embargoed", "revoked", "rescinded", "withdrawn",
    "annulled", "barred", "excluded", "prohibited",
    "forbidden", "disallowed", "trade_ban", "order_ban",
    "execution_ban", "permission_denied", "access_denied",
    "locked_out", "lockout", "breaker_tripped",
    "trading_halted", "trading_suspended",
    "trading_disabled", "orders_disabled",
    "execution_disabled", "dispatch_blocked", "send_blocked",
    "deactivated", "voided", "invalidated", "aborted",
    "suppressed", "cancelled", "canceled", "duplicate",
    "is_duplicate", "already_dispatched", "already_sent",
    "already_placed", "live_trading", "real_trading",
    "funded_trading",
]
FALSE14 = [
    "trading_allowed", "orders_allowed",
    "execution_permitted", "dispatch_allowed",
    "send_allowed", "may_execute", "can_send",
    "can_dispatch",
]


def _cand(key, value):
    sig = _live_sig()
    setattr(sig, key, value)
    return _candidate_dissent(
        sig, 1, "XAUUSD", 260101, 2000.0, 1990.0)


def _place(tmp_path, mutate=None, sig=None):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = sig or _live_sig()
    if mutate:
        mutate(r, sig)
    stats = {}
    r._place_live_order(PB, sig, stats)
    return r, stats


# --- (1) fresh veto/halt/permission/duplicate synonyms -------
@pytest.mark.parametrize("key", TRUE14)
def test_candidate_true_synonym_refused(key):
    assert _cand(key, True) is not None


@pytest.mark.parametrize("key", FALSE14)
def test_candidate_false_synonym_refused(key):
    assert _cand(key, False) is not None


@pytest.mark.parametrize("key,value", [
    ("bias_side", "sell"), ("trade_direction", -1),
    ("order_direction", -1), ("entry_direction", -1),
    ("signal_direction", -1), ("position_bias", "short"),
    ("market_bias", "short"), ("directional_bias", "short"),
    ("account_mode", "live"), ("trading_mode", "live"),
    ("mode", "live"), ("denial_reason", "risk"),
    ("rejection_reason", "risk"), ("skip_reason", "risk"),
    ("blocker", "risk"), ("blocking_reason", "risk"),
    ("veto_reason_text", "risk"), ("reason_for_veto", "risk"),
    ("flags", ["embargoed"]), ("flags", ["duplicate"]),
    ("flags", ["already_sent"]), ("status", "embargoed"),
    ("status", "revoked"), ("status", "duplicate"),
    ("status", "already_dispatched"), ("status", "void"),
    ("outcome", "duplicate"), ("state", "halted"),
    ("state", "suspended"), ("eligible", "revoked"),
    ("eligible", "denied"), ("eligible", "never"),
    ("eligible", "disabled"), ("eligible", 0.0),
    ("eligible", -1), ("can_trade", "denied"),
    ("vetoed", 2), ("vetoed", -1), ("vetoed", 0.5),
    ("vetoed", "embargoed"), ("vetoed", "affirmative"),
    ("note", (x for x in ['{"side":"sell"}'])),
    ("nested", {"embargoed": True}),
    ("nested", {"already_dispatched": True}),
])
def test_candidate_fresh_dissent_refused(key, value):
    assert _cand(key, value) is not None


def test_candidate_agreeing_fresh_stand():
    sig = _live_sig()
    for key in TRUE14:
        setattr(sig, key, False)
    for key in FALSE14:
        setattr(sig, key, True)
    sig.bias_side = "buy"
    sig.trade_direction = 1
    sig.mode = "demo"
    sig.account_mode = "demo"
    sig.denial_reason = ""
    sig.session_label = "london"
    sig.pin_bar = True
    sig.sweep_index = 90
    sig.planned_targets = [2030.0]
    sig.token_count = 12
    sig.fencing_token = 3
    sig.margin_level = 100.0
    sig.currency_digits = 2
    sig.stop_loss = 1990.0
    assert _candidate_dissent(
        sig, 1, "XAUUSD", 260101, 2000.0, 1990.0) is None


@pytest.mark.parametrize("key,value", [
    ("embargoed", True), ("revoked", True),
    ("trading_halted", True), ("permission_denied", True),
    ("already_dispatched", True),
    ("trading_allowed", False), ("mode", "live"),
])
def test_feed_fresh_dissent_refused(key, value):
    feed = NS()
    setattr(feed, key, value)
    assert _feed_dissent(feed, "XAUUSD") is not None


# --- (2) duplicate dispatch identity dress -------------------
@pytest.mark.parametrize("ts", [
    "2026-10-14T12:00:00+00:00",
    "2026-10-14 12:00:00+00:00",
    "2026-10-14T12:00:00Z",
    "2026-10-14T14:00:00+02:00",
    "2026-10-14T12:00:00.000000+00:00",
])
def test_alert_id_same_instant_one_identity(ts):
    sig = _live_sig()
    sig.timestamp = ts
    assert _sig_alert_id(PB.name, sig) == \
        "MT5-fvg_midline-2026-10-14 12:00:00+00:00"


def test_alert_id_distinct_bars_distinct():
    a = _live_sig()
    a.timestamp = "2026-10-14T12:00:00+00:00"
    b = _live_sig()
    b.timestamp = "2026-10-14T13:00:00+00:00"
    assert _sig_alert_id(PB.name, a) != _sig_alert_id(PB.name, b)
    bare = _live_sig()
    assert _sig_alert_id(PB.name, bare) == "MT5-fvg_midline-100"


def test_duplicate_respelled_instant_never_twice(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    stats = {}
    sig = _live_sig()
    sig.timestamp = "2026-10-14T12:00:00+00:00"
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    twin = _live_sig()
    twin.timestamp = "2026-10-14 12:00:00+00:00"
    r._dispatch_order_or_layer(PB, twin, stats)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


def test_gated_identical_resend_refused_named(tmp_path):
    r = _gate_runner(tmp_path)
    first = r._place_order_gated(r.executor, _req())
    assert first.ok is True
    second = r._place_order_gated(r.executor, _req())
    assert second.ok is False
    assert second.reason_code == "order.duplicate_candidate"
    assert len(r.executor.orders) == 1
    # A different alert is a different order and stands.
    third = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-2"))
    assert third.ok is True
    assert len(r.executor.orders) == 2


def test_gated_retry_after_definitive_reject_stands(tmp_path):
    r = _gate_runner(tmp_path)
    calls = []

    class RejectOnce:
        def symbol_spec(self, symbol):
            return r.executor.symbol_spec(symbol)

        def positions(self, symbol=None):
            return []

        def place_order(self, request):
            calls.append(request)
            if len(calls) == 1:
                return OrderResult(
                    False, message="invalid stops",
                    retcode=10016,
                    reason_code="order.invalid_stops")
            return OrderResult(
                True, ticket=7002, price=2000.0,
                volume=request.volume, retcode=10009)

    ex = RejectOnce()
    first = r._place_order_gated(ex, _req())
    assert first.ok is False
    second = r._place_order_gated(ex, _req())
    assert second.ok is True
    assert len(calls) == 2


# --- (3) unknown-result re-dispatch --------------------------
@pytest.mark.parametrize("first", [
    OrderResult(False, message="unknown", retcode=10001),
    OrderResult(False, message="embargoed",
                reason_code="order.embargoed"),
    OrderResult(False, message="???", retcode=99999),
])
def test_unknown_result_never_rearmed(tmp_path, first):
    calls = [0]

    def result(req, out):
        calls[0] += 1
        return first if calls[0] == 1 else out

    r = _live_runner(tmp_path, result)
    sig = _live_sig()
    stats = {}
    pre = r._order_snapshot(stats)
    r._dispatch_order_or_layer(PB, sig, stats)
    assert stats.get("order_unknown", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] \
        in ("filled", "placed_pending")
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1


def test_definitive_reject_redispatch_stands(tmp_path):
    calls = [0]

    def result(req, out):
        calls[0] += 1
        if calls[0] == 1:
            return OrderResult(
                False, message="invalid stops", retcode=10016,
                reason_code="order.invalid_stops")
        return out

    r = _live_runner(tmp_path, result)
    stats = {}
    r._dispatch_order_or_layer(PB, _live_sig(), stats)
    r._dispatch_order_or_layer(PB, _live_sig(), stats)
    assert len(r.executor.orders) == 2
    assert stats.get("executed", 0) == 1


# --- (4) funnel / validity / runner fresh family -------------
_FILL = {"result": "accepted", "order_result": "filled"}


@pytest.mark.parametrize("extra", [
    {"embargoed": True}, {"revoked": True},
    {"duplicate": True}, {"already_sent": True},
    {"already_dispatched": True}, {"trading_halted": True},
    {"permission_denied": True}, {"trade_ban": True},
    {"trading_allowed": False}, {"mode": "live"},
    {"denial_reason": "risk"},
    {"filled_volume": (x for x in [0])},
    {"filled_volume": [0]},
    {"note": "status=embargoed"},
    {"status": "embargoed"},
])
def test_funnel_fresh_dissent_never_ordered(extra):
    dec = {**_FILL, **extra}
    assert fn.decision_bucket(dec) != "ordered"
    term = fn.terminal_decision(dec)
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


def test_funnel_honest_fresh_stands():
    dec = {**_FILL, "embargoed": False, "duplicate": False,
           "already_sent": False, "trading_allowed": True,
           "mode": "demo", "denial_reason": "",
           "session_score": 80, "pin_bar": True,
           "planned_targets": [2030.0], "sweep_index": 90,
           "token_count": 5, "fencing_token": 3,
           "margin_level": 100, "currency_digits": 2,
           "stop_loss": 1990.0, "filled_volume": 0.01}
    assert fn.decision_bucket(dec) == "ordered"


@pytest.mark.parametrize("extra", [
    {"embargoed": True}, {"revoked": True},
    {"duplicate": True}, {"already_dispatched": True},
    {"trading_halted": True}, {"permission_denied": True},
    {"trading_allowed": False}, {"mode": "live"},
    {"trade_direction": -1}, {"denial_reason": "risk"},
    {"eligible": "denied"}, {"vetoed": 2},
])
def test_validity_fresh_dissent_kills(extra):
    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0, **extra}
    ev = validity.gather_evidence(ctx)
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is False


def test_validity_honest_fresh_stands():
    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0, "embargoed": False,
           "duplicate": False, "trading_allowed": True,
           "mode": "demo", "session_label": "london",
           "pin_bar": True, "sweep_index": 90,
           "planned_targets": [2030.0], "token_count": 5,
           "fencing_token": 3, "stop_loss": 1990.0}
    ev = validity.gather_evidence(ctx)
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is True


@pytest.mark.parametrize("key,value", [
    ("embargoed", True), ("revoked", True),
    ("duplicate", True), ("already_dispatched", True),
    ("trading_halted", True), ("permission_denied", True),
    ("trading_allowed", False), ("mode", "live"),
    ("trade_direction", -1),
])
def test_signal_fresh_dissent(key, value):
    sig = NS(direction=1, score=80.0, index=100)
    setattr(sig, key, value)
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False


@pytest.mark.parametrize("suffix", [
    " embargoed", " revoked", " already sent",
    " already dispatched", " breaker tripped",
    " order ban", " trade ban", " execution disabled",
    " dispatch blocked", " annulled", " barred",
    " prohibited", " forbidden",
])
def test_dispatch_wording_fresh_never_placed(suffix):
    msg = "✅ BUY 0.01 lots @ ~2000.0 (ticket 7)" + suffix
    assert _dispatch_ok(NS(handled=True, message=msg)) is False


@pytest.mark.parametrize("key,value", [
    ("embargoed", True), ("revoked", True),
    ("duplicate", True), ("already_sent", True),
    ("trading_halted", True), ("permission_denied", True),
    ("filled_volume", (x for x in [0])),
])
def test_dispatch_field_fresh_never_placed(key, value):
    res = NS(handled=True,
             message="✅ BUY 0.01 lots @ ~2000.0 (ticket 7)")
    setattr(res, key, value)
    assert _dispatch_ok(res) is False


# --- (5) account fresh synonyms at the gate ------------------
_BASE_ACCT = {"trade_mode": 0, "equity": 67500.0,
              "balance": 67500.0, "free_margin": 67500.0,
              "margin": 0.0}


@pytest.mark.parametrize("extra", [
    {"embargoed": True}, {"revoked": True},
    {"trading_halted": True}, {"permission_denied": True},
    {"trade_ban": True}, {"already_dispatched": True},
    {"trading_allowed": False},
])
def test_account_fresh_dissent_refused(tmp_path, extra):
    r = _gate_runner(tmp_path)
    acct = {**_BASE_ACCT, **extra}
    r.feed = NS(account_state=lambda: acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_account_honest_fresh_stands(tmp_path):
    r = _gate_runner(tmp_path)
    acct = {**_BASE_ACCT, "embargoed": False,
            "trading_allowed": True, "mode": "demo",
            "currency": "USD", "margin_level": 100.0,
            "stop_loss": 1990.0}
    r.feed = NS(account_state=lambda: acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# --- (6) secret *_key dress + honest pins --------------------
@pytest.mark.parametrize("text,needle", [
    ("encryption_key=abcdef123456", "abcdef123456"),
    ("signing_key=abcdef123456", "abcdef123456"),
    ("master_key=abcdef123456", "abcdef123456"),
    ("decryption_key=abcdef123456", "abcdef123456"),
    ("access_key=abcdef123456", "abcdef123456"),
    ("api_secret=abcdef123456", "abcdef123456"),
    ("key_material=abcdef123456", "abcdef123456"),
    ("ssh_key=abcdef123456", "abcdef123456"),
])
def test_secret_key_dress_redacted(text, needle):
    assert needle not in _safe_refusal_text(text)


def test_honest_pins_not_redacted():
    for text in ("sweep_index=90", "planned_targets=2030",
                 "session_label=london", "pin_bar=True",
                 "token_count=12", "fencing_token=3",
                 "fencing_token=12345", "margin_level=100",
                 "margin_free=67500", "currency_digits=2",
                 "currency=USD", "stop_loss=1990",
                 "<redacted>"):
        assert _safe_refusal_text(text) == text, text
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _safe_refusal_text(f"{name} refused") == \
            f"{name} refused", name


# --- (7) composed: strict fake, TAKE, killzone, layer, 139 ---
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


def test_composed_honest_places_strict_fake(tmp_path):
    fake = _StrictFake(base_price=2000.0, balance=67500.0)
    r = _gate_runner(tmp_path)
    out = r._place_order_gated(
        MT5Executor(mt5_module=fake, magic=260101), _req())
    assert out.ok is True and out.ticket
    assert fake.sent[-1]["action"] == 1


def test_composed_honest_candidate_places(tmp_path):
    def mut(r, s):
        s.session_label = "london"
        s.session_direction = 1
        s.pin_bar = True
        s.sweep_index = 90
        s.planned_targets = [2030.0]
        s.token_count = 12
        s.fencing_token = 3
        s.embargoed = False
        s.duplicate = False
        s.trading_allowed = True
        s.mode = "demo"

    r, stats = _place(tmp_path, mut)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


def test_composed_fresh_dissent_never_places_not_taken(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    sig.embargoed = True
    stats = {}
    pre = r._order_snapshot(stats)
    r._dispatch_order_or_layer(PB, sig, stats)
    assert r.executor.orders == []
    assert stats.get("executed", 0) == 0
    outcome, _reason = r._order_outcome(
        stats, pre, holding=False)
    assert outcome not in ("filled", "placed_pending")
    assert any("NOT TAKEN" in n or "refused" in n.lower()
               for n in r.notes)


def test_toctou_account_callback_embargo_never_places(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    orig = r.feed.account_state
    done = []

    def acct():
        if not done:
            done.append(True)
            sig.already_dispatched = True
        return orig()

    r.feed.account_state = acct
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []


def test_composed_killzone_sell_limit_rests_named(tmp_path):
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
             planned_targets=[3650.0], fencing_token=3)
    stats = {}
    pre = r._order_snapshot(stats)
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    state = next(iter(r._pending_orders.values()))
    assert state.kind == "limit"
    assert state.direction == -1
    assert state.level == pytest.approx(3719.9)
    assert r._order_outcome(stats, pre, holding=False) == (
        "placed_pending", None)


def test_layer_cap_skip_named_with_numbers(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._pending_orders = {
        i: NS(is_layer=False, direction=1, level=1900.0)
        for i in (301, 302, 303)}
    assert r._order_room() is False
    stats = {}
    branch = r._dispatch_order_or_layer(PB, _live_sig(), stats)
    assert branch == "layer"
    assert r.executor.orders == []
    refusal = r._last_layer_refusal
    assert refusal["code"] == "layer.max_positions"
    assert "3/3" in refusal["reason"]


def test_registry_139_emit_and_dispatch():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _signal_ok(
            NS(direction=1, score=80.0, index=100,
               playbook=name, session_label="london",
               pin_bar=True, sweep_index=90,
               planned_targets=[2030.0], token_count=5,
               fencing_token=3),
            bar_t=100, n_bars=200) is True, name
        assert _dispatch_ok(NS(
            handled=True,
            message=f"✅ {name} BUY 0.01 lots @ ~2000.0 "
                    "(ticket 7)")) is True, name
