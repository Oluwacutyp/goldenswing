"""Exec round13 slice B: runner dispatch audit.

NEW shapes beyond round12: infix-affix / homoglyph key
twins (x_direction_x, mɑgic, ꭰirection), container dissent
(side=["sell"], nested=[{...}], flags generator, env set),
duplicate-key / encoded JSON dissent in notes, descriptor
side claims flipping after the gate, feed/tick dissent
injected in the account callback between judge and send
(TOCTOU), Decimal hairs past leverage/margin caps, secret
tails (dotted/spaced chunks, rot13/base32 dress), and
honest-field overreach (69/139 registry names redacted as
secret runs in refusal text).  Every degenerate fails
closed named; honest owner payloads still place.
Scratch only.
"""
import base64
import codecs
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from test_order6a_lane_audit import PB, _gate_runner, _live_runner, _live_sig, _req

from goldenswing.execution import funnel as fn
from goldenswing.execution import validity
from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_runner import _respelled_twin_fields, _safe_refusal_text
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.runner import _signal_ok


def _place(tmp_path, mutate=None, sig=None):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = sig or _live_sig()
    if mutate:
        mutate(r, sig)
    stats = {}
    r._place_live_order(PB, sig, stats)
    return r, stats


# ------------------------------------- infix / homoglyph twins
@pytest.mark.parametrize("key,value", [
    ("x_direction_x", -1), ("pre_side_post", "sell"),
    ("my_direction_2", -1), ("xdirectionx", -1),
    ("m\u0251gic", 999999), ("ma\u0261ic", 999999),
    ("\u13a0irection", -1), ("x_magic_x", 999999),
    ("usd_symbol_usd", "EURUSD"),
    ("pre_eligible_post", False),
    ("x_environment_x", "live"),
])
def test_candidate_infix_homoglyph_dissent_refused(
        tmp_path, key, value):
    r, stats = _place(
        tmp_path, lambda r, s: setattr(s, key, value))
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


# ------------------------------------------ container dissent
@pytest.mark.parametrize("key,value", [
    ("side", ["sell"]), ("side", {"sell"}),
    ("side", ("buy", "sell")),
    ("eligible", [False]), ("environment", ["live"]),
    ("environment", {"live"}),
    ("nested", [{"direction": -1}]),
    ("nested", ({"side": "sell"},)),
    ("flags", (x for x in ["refused"])),
    ("nested", (x for x in [{"direction": -1}])),
    ("symbol", ["EURUSD"]),
])
def test_candidate_container_dissent_refused(
        tmp_path, key, value):
    r, stats = _place(
        tmp_path, lambda r, s: setattr(s, key, value))
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


def test_candidate_agreeing_containers_still_place(tmp_path):
    def mut(r, s):
        s.side = ["buy"]
        s.eligible = [True]
        s.environment = ["demo"]
        s.nested = [{"direction": 1}]

    r, stats = _place(tmp_path, mut)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


# --------------------------------- JSON / encoded note dissent
@pytest.mark.parametrize("note", [
    '{"side":"sell"}',
    '{"direction":1,"direction":-1}',
    '{"nested":{"environment":"live"}}',
    codecs.encode('{"side":"sell"}', "rot_13"),
    base64.b32encode(b'{"side":"sell"}').decode(),
    "side=sell",
    codecs.encode("side=sell", "rot_13"),
])
def test_candidate_json_encoded_note_dissent_refused(
        tmp_path, note):
    r, _stats = _place(
        tmp_path, lambda r, s: setattr(s, "note", note))
    assert r.executor.orders == []


def test_candidate_honest_note_still_places(tmp_path):
    r, stats = _place(
        tmp_path,
        lambda r, s: setattr(s, "note", '{"side":"buy"}'))
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


# --------------------------------------- descriptor dissent
def test_candidate_descriptor_side_flip_refused(tmp_path):
    class FlipSide:
        direction = 1
        score = 80.0
        entry_ref = 2000.0
        invalidation = 1990.0
        targets = (2030.0,)
        atr = 10.0
        index = 100

        def __init__(self):
            self._n = 0

        @property
        def side(self):
            self._n += 1
            return "buy" if self._n == 1 else "sell"

    r, _stats = _place(tmp_path, sig=FlipSide())
    assert r.executor.orders == []


def test_candidate_descriptor_sell_refused(tmp_path):
    class SellSide:
        direction = 1
        score = 80.0
        entry_ref = 2000.0
        invalidation = 1990.0
        targets = (2030.0,)
        atr = 10.0
        index = 100
        side = "sell"

    r, _stats = _place(tmp_path, sig=SellSide())
    assert r.executor.orders == []


# -------------------------------------- feed / tick containers
@pytest.mark.parametrize("mutate", [
    lambda r, s: setattr(r.feed, "nested",
                         [{"connected": False}]),
    lambda r, s: setattr(r.feed, "environment", ["live"]),
    lambda r, s: setattr(r.feed, "symbol", ["EURUSD"]),
    lambda r, s: setattr(r.feed, "x_connected_x", False),
    lambda r, s: r._last_tick.update(
        {"nested": {"stale": True}}),
    lambda r, s: r._last_tick.update({"x_stale_x": True}),
    lambda r, s: r._last_tick.update({"symbol": ["EURUSD"]}),
    lambda r, s: r._last_tick.update(
        {"note": '{"stale":true}'}),
])
def test_feed_tick_container_infix_dissent_refused(
        tmp_path, mutate):
    r, _stats = _place(tmp_path, mutate)
    assert r.executor.orders == []


# ---------------------------------------------------- account
_BASE_ACCT = {"trade_mode": 0, "equity": 67500.0,
              "balance": 67500.0, "free_margin": 67500.0,
              "margin": 0.0}


def _gated(tmp_path, acct):
    r = _gate_runner(tmp_path)
    r.feed = NS(account_state=lambda: acct)
    return r, r._place_order_gated(r.executor, _req())


@pytest.mark.parametrize("extra", [
    {"x_trade_mode_x": 2}, {"pre_equity_post": 1.0},
    {"x_environment_x": "live"},
    {"note": '{"trade_mode":0,"trade_mode":2}'},
    {"note": '{"environment":"live"}'},
    {"leverage": Decimal(100000000000001).scaleb(-10)},
    {"margin_level": Decimal(10000000000000001).scaleb(-9)},
    {"account": [{"trade_mode": 2}]},
])
def test_account_infix_json_decimal_dissent_refused(
        tmp_path, extra):
    r, res = _gated(tmp_path, {**_BASE_ACCT, **extra})
    assert res.ok is False and r.executor.orders == []


def test_account_honest_decimal_still_places(tmp_path):
    acct = {**_BASE_ACCT, "leverage": Decimal(20001).scaleb(-1),
            "margin_level": Decimal(1).scaleb(-1)}
    r, res = _gated(tmp_path, acct)
    assert res.ok is True and len(r.executor.orders) == 1


# ------------------------------------------- TOCTOU judge/send
@pytest.mark.parametrize("flip", [
    lambda r, s: r._last_tick.update({"stale": True}),
    lambda r, s: setattr(r.feed, "environment", "live"),
    lambda r, s: setattr(r.feed, "connected", False),
])
def test_account_callback_feed_tick_flip_refused(
        tmp_path, flip):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    orig = r.feed.account_state
    done = []

    def acct():
        if not done:
            done.append(True)
            flip(r, sig)
        return orig()

    r.feed.account_state = acct
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []


# ------------------------------------------------------- book
@pytest.mark.parametrize("extra", [
    {"side": ["sell"]}, {"x_side_x": "sell"},
    {"nested": [{"side": "sell"}]},
    {"note": '{"side":"sell"}'},
    {"\u0455ide": "sell"},
])
def test_book_container_infix_dissent_refused(tmp_path, extra):
    r = _gate_runner(tmp_path)
    row = NS(ticket=501, symbol="XAUUSD", direction=1,
             volume=0.04, entry_price=2000.0, sl=1990.0,
             magic=r.cfg.magic, **extra)
    r.executor.positions = lambda symbol=None: [row]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_book_descriptor_side_refused(tmp_path):
    class DescRow:
        ticket = 501
        symbol = "XAUUSD"
        direction = 1
        volume = 0.04
        entry_price = 2000.0
        sl = 1990.0
        magic = 260101
        side = "sell"

    r = _gate_runner(tmp_path)
    r.executor.positions = lambda symbol=None: [DescRow()]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# ---------------------------------------------- runner records
@pytest.mark.parametrize("key,value", [
    ("side", ["sell"]), ("nested", [{"direction": -1}]),
    ("note", '{"side":"sell"}'), ("x_side_x", "sell"),
    ("\u0455ide", "sell"),
])
def test_signal_ok_container_infix_dissent(key, value):
    sig = NS(direction=1, score=80.0, index=100)
    setattr(sig, key, value)
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False


def test_signal_ok_honest_fields_still_pass():
    sig = NS(direction=1, score=80.0, index=100,
             session_score=80, session_direction=1,
             pin_bar=True, pin_bar_score=9,
             sweep_index=90, planned_targets=[2030.0],
             token_count=3, fencing_token=12345,
             side="buy")
    assert _signal_ok(sig, bar_t=100, n_bars=200) is True
    assert _respelled_twin_fields(
        sig, ("direction", "score", "index")) == []


@pytest.mark.parametrize("extra", [
    {"status": {"refused": True}},
    {"note": '{"status":"refused"}'},
    {"note": '{"result":"accepted","result":"refused"}'},
    {"x_status_x": "refused"},
])
def test_funnel_json_dictkey_dissent(extra):
    dec = {"result": "accepted", "order_result": "filled",
           **extra}
    assert fn.decision_bucket(dec) != "ordered"
    term = fn.terminal_decision(dec)
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


def test_funnel_honest_fields_still_order():
    dec = {"result": "accepted", "order_result": "filled",
           "session_score": 80, "pin_bar": True,
           "planned_targets": [2030.0], "sweep_index": 90,
           "token_count": 3, "fencing_token": 12345,
           "status": {"refused": False}}
    assert fn.decision_bucket(dec) == "ordered"


# ---------------------------------------------------- validity
@pytest.mark.parametrize("extra", [
    {"side": ["sell"]}, {"nested": [{"side": "sell"}]},
    {"note": '{"side":"sell"}'}, {"x_side_x": "sell"},
    {"\u0455ide": "sell"},
    {"flags": (x for x in ["refused"])},
    {"eligible": [False]},
])
def test_validity_container_infix_dissent_kills(extra):
    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0, **extra}
    ev = validity.gather_evidence(ctx)
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is False


# ------------------------------------------------ secret tails
def test_secret_tails_redacted():
    dotted = _safe_refusal_text(
        "note password=abcd1234.efgh5678 done")
    assert "efgh5678" not in dotted
    spaced = _safe_refusal_text(
        "api_key=abcd1234 efgh5678 ijkl9012")
    assert "efgh5678" not in spaced
    assert "ijkl9012" not in spaced
    rot = _safe_refusal_text(
        codecs.encode("password=secret12345", "rot_13"))
    assert "frperg12345" not in rot
    b32 = _safe_refusal_text(
        "note " + base64.b32encode(
            b"password=secret12345").decode())
    assert "OBQXG43X" not in b32


def test_honest_identifiers_not_redacted():
    assert _safe_refusal_text("token_count=3") == \
        "token_count=3"
    assert _safe_refusal_text("fencing_token=12345") == \
        "fencing_token=12345"
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _safe_refusal_text(f"{name} refused") == \
            f"{name} refused", name


# ------------------------------------------------ composed owner
def test_composed_honest_candidate_places(tmp_path):
    def mut(r, s):
        s.session_label = "london"
        s.session_score = 80
        s.session_direction = 1
        s.pin_bar = True
        s.pin_bar_score = 9
        s.sweep_index = 90
        s.planned_targets = [2030.0]
        s.token_count = 3
        s.fencing_token = 12345

    r, stats = _place(tmp_path, mut)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


def test_composed_killzone_far_entry_rests_limit(tmp_path):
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


def test_refused_candidate_not_taken_named(tmp_path):
    r, stats = _place(
        tmp_path, lambda r, s: setattr(s, "side", ["sell"]))
    assert r.executor.orders == []
    assert any("NOT TAKEN" in n or "refused" in n
               for n in r.notes)
    assert stats.get("executed", 0) == 0
