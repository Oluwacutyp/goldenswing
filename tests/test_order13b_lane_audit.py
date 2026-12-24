"""Order round13 slice B audit: dispatch seams.

NEW degenerate shapes beyond order12b/exec13b: combining-
mark / dotless-i / squared-letter key twins (NFKC composed
s+acute into a letter no fold saw), eligibility/veto/
provenance synonyms (can_trade/may_trade/permitted/
authorized/cleared/sanctioned denying; vetoed/blacklisted/
banned/suspended/quarantined/kill_switch/emergency_stop/
circuit_breaker/risk_halt/disqualified/ineligible/
stand_down asserting; provenance/broker_env live;
demo_account/practice/sandbox denying), identity synonyms
(position_direction/stance/lean/orientation/exposure,
ticker_symbol/market_symbol, veto/block/halt/refusal/
ineligible reason text), deque/bytes/bytearray/Counter
container dissent, encoded dissent dress the note decoder
never read (hex / percent / HTML-entity / reversed /
single-quote JSON / colon form / semicolon multi-pair /
spaced letters / zero-width inside the key, folded
duplicate JSON keys), dynamic __getattr__ eligible flipping
and a descriptor score flipping after the gate, account
vetoed/provenance dissent and Decimal hairs past the money
cap, funnel vetoed/kill_switch/provenance + deque/bytes
labels + Decimal/Fraction zero filled volume, validity
vetoed/kill_switch/provenance + deque/bytes side, dispatch
wording/fields for the same families, and secret dress
(URL userinfo password, "pass word=", card= long digits,
token phrase tail) plus the fencing_token=3 honest pin
redacted as a secret.  Every degenerate fails closed
named; honest owner payloads (sweep_index/planned_targets/
session_*/pin_bar/token_count/fencing_token/margin_*/
currency_*/stop_loss, agreeing synonyms/containers, all
139 registry names) stand.  Demo-only, registry 139.
Scratch only.
"""
import base64
import codecs
import html
import re
import urllib.parse
from collections import Counter, deque
from decimal import Decimal
from fractions import Fraction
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
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.runner import _dispatch_ok, _signal_ok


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


# --- (1) combining / dotless / squared key twins -----------------
@pytest.mark.parametrize("key,value", [
    ("s\u0301ide", "sell"), ("si\u0301de", "sell"),
    ("side\u0301", "sell"), ("\U0001f162ide", "sell"),
    ("\u01a8ide", "sell"), ("d\u0131rection", -1),
    ("direct\u0131on", -1), ("elig\u0131ble", False),
    ("mag\u0131c", 999999), ("symbo\u0131", "EURUSD"),
    ("s\u0131de", "sell"), ("veto\u0301ed", True),
    ("k\u0131ll_switch", True),
])
def test_candidate_combining_dotless_twins_refused(key, value):
    assert _cand(key, value) is not None


def test_signal_dispatch_combining_twins():
    sig = NS(direction=1, score=80.0, index=100)
    sig.__dict__["s\u0301ide"] = "sell"
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False
    sig = NS(direction=1, score=80.0, index=100)
    sig.__dict__["s\u0131de"] = "sell"
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False


# --- (2) eligibility / veto / provenance synonyms ----------------
@pytest.mark.parametrize("key,value", [
    ("can_trade", False), ("may_trade", False),
    ("permitted", False), ("authorized", False),
    ("authorised", False), ("cleared", False),
    ("sanctioned", False), ("demo_account", False),
    ("practice", False), ("sandbox", False),
    ("vetoed", True), ("blacklisted", True),
    ("banned", True), ("suspended", True),
    ("quarantined", True), ("kill_switch", True),
    ("emergency_stop", True), ("circuit_breaker", True),
    ("risk_halt", True), ("disqualified", True),
    ("unqualified", True), ("ineligible", True),
    ("not_eligible", True), ("stand_down", True),
    ("frozen", True), ("rate_limited", True),
    ("provenance", "live"), ("provenance", "real"),
    ("broker_env", "production"),
    ("position_direction", -1), ("stance", "short"),
    ("lean", "short"), ("orientation", "short"),
    ("exposure", "short"), ("conviction_side", "sell"),
    ("ticker_symbol", "EURUSD"),
    ("market_symbol", "EURUSD"),
    ("veto_reason", "risk"), ("block_reason", "risk"),
    ("halt_reason", "risk"), ("refusal_reason", "risk"),
    ("ineligible_reason", "risk"),
    ("nested", {"vetoed": True}),
    ("nested", {"can_trade": False}),
    ("flags", ["vetoed"]),
])
def test_candidate_synonym_dissent_refused(key, value):
    assert _cand(key, value) is not None


def test_candidate_agreeing_synonyms_stand():
    sig = _live_sig()
    sig.can_trade = True
    sig.permitted = True
    sig.authorized = True
    sig.vetoed = False
    sig.kill_switch = False
    sig.provenance = "demo"
    sig.demo_account = True
    sig.practice = True
    sig.stance = "long"
    sig.position_direction = 1
    sig.ticker_symbol = "XAUUSD"
    sig.veto_reason = ""
    sig.provenance = {"route": "live", "source": "mt5"}
    sig.session_label = "london"
    sig.session_direction = 1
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
    ("vetoed", True), ("kill_switch", True),
    ("can_trade", False), ("provenance", "live"),
    ("blacklisted", True), ("suspended", True),
])
def test_feed_synonym_dissent_refused(key, value):
    feed = NS()
    setattr(feed, key, value)
    assert _feed_dissent(feed, "XAUUSD") is not None


# --- (3) deque / bytes / Counter containers ----------------------
@pytest.mark.parametrize("key,value", [
    ("side", deque(["sell"])), ("side", b"sell"),
    ("side", bytearray(b"sell")),
    ("side", Counter(["sell"])),
    ("eligible", deque([False])),
    ("nested", deque([{"direction": -1}])),
    ("flags", deque(["refused"])),
    ("flags", b"refused"),
    ("environment", deque(["live"])),
    ("symbol", deque(["EURUSD"])),
    ("magic", deque([999999])),
    ("vetoed", deque([True])),
])
def test_candidate_container_dissent_refused(key, value):
    assert _cand(key, value) is not None


def test_candidate_agreeing_containers_stand():
    sig = _live_sig()
    sig.side = deque(["buy"])
    sig.eligible = deque([True])
    sig.environment = deque(["demo"])
    assert _candidate_dissent(
        sig, 1, "XAUUSD", 260101, 2000.0, 1990.0) is None


# --- (4) encoded note dress --------------------------------------
@pytest.mark.parametrize("note", [
    b'{"side":"sell"}'.hex(),
    urllib.parse.quote('{"side":"sell"}'),
    html.escape('{"side":"sell"}').replace('"', "&quot;"),
    '{"side":"sell"}'[::-1],
    "{'side':'sell'}",
    "side: sell",
    "side=sell; eligible=false",
    "side=sell&eligible=false",
    "s i d e = s e l l",
    "side\u200b=sell",
    '{"side":"buy","Side":"sell"}',
    '{"eligible":true,"Eligible":false}',
    codecs.encode('{"side":"sell"}', "rot_13")[::-1],
    base64.b64encode(b"side=sell;vetoed=true").decode(),
])
def test_candidate_encoded_note_dissent_refused(note):
    assert _cand("note", note) is not None


def test_candidate_honest_note_stands():
    assert _cand("note", '{"side":"buy"}') is None
    assert _cand("note", "side: buy") is None


# --- (5) descriptor / dynamic flipping ---------------------------
def test_dynamic_eligible_flip_never_places(tmp_path):
    class Dyn:
        direction = 1
        score = 80.0
        entry_ref = 2000.0
        invalidation = 1990.0
        targets = (2030.0,)
        atr = 10.0
        index = 100

        def __init__(self):
            self._n = 0

        def __getattr__(self, name):
            if name == "eligible":
                self._n += 1
                return self._n == 1
            raise AttributeError(name)

    r, _stats = _place(tmp_path, sig=Dyn())
    assert r.executor.orders == []


def test_descriptor_score_flip_never_places(tmp_path):
    class FlipScore:
        direction = 1
        entry_ref = 2000.0
        invalidation = 1990.0
        targets = (2030.0,)
        atr = 10.0
        index = 100

        def __init__(self):
            self._n = 0

        @property
        def score(self):
            self._n += 1
            return 80.0 if self._n <= 2 else 10.0

    r, _stats = _place(tmp_path, sig=FlipScore())
    assert r.executor.orders == []


def test_descriptor_vetoed_flip_never_places(tmp_path):
    class FlipVeto:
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
        def vetoed(self):
            self._n += 1
            return self._n > 1

    r, _stats = _place(tmp_path, sig=FlipVeto())
    assert r.executor.orders == []


# --- (6) account veto / provenance / Decimal cap hairs -----------
_BASE_ACCT = {"trade_mode": 0, "equity": 67500.0,
              "balance": 67500.0, "free_margin": 67500.0,
              "margin": 0.0}


def _gated(tmp_path, acct):
    r = _gate_runner(tmp_path)
    r.feed = NS(account_state=lambda: acct)
    return r, r._place_order_gated(r.executor, _req())


@pytest.mark.parametrize("extra", [
    {"vetoed": True}, {"blacklisted": True},
    {"provenance": "live"}, {"broker_env": "live"},
    {"can_trade": False}, {"permitted": False},
    {"equity": Decimal(10000000000000000001).scaleb(-7),
     "balance": Decimal(10000000000000000001).scaleb(-7),
     "free_margin": Decimal(10000000000000000001).scaleb(-7)},
    {"free_margin": Decimal("-0.00000000001")},
    {"note": b'{"vetoed":true}'.hex()},
    {"note": '{"vetoed":true}'[::-1]},
])
def test_account_synonym_decimal_dissent_refused(tmp_path, extra):
    r, res = _gated(tmp_path, {**_BASE_ACCT, **extra})
    assert res.ok is False and r.executor.orders == []


def test_account_honest_decimal_stands(tmp_path):
    acct = {**_BASE_ACCT, "equity": Decimal(67500),
            "balance": Decimal(67500),
            "free_margin": Decimal(67500),
            "vetoed": False, "provenance": "demo",
            "currency": "USD", "margin_level": Decimal(100),
            "stop_loss": 1990.0}
    r, res = _gated(tmp_path, acct)
    assert res.ok is True and len(r.executor.orders) == 1


# --- (7) funnel ordered minting beside refusal -------------------
_FILL = {"result": "accepted", "order_result": "filled"}


@pytest.mark.parametrize("extra", [
    {"vetoed": True}, {"kill_switch": True},
    {"blacklisted": True}, {"provenance": "live"},
    {"can_trade": False}, {"permitted": False},
    {"status": deque(["refused"])},
    {"status": b"refused"},
    {"outcome": deque(["rejected"])},
    {"filled_volume": Decimal(0)},
    {"filled_volume": Fraction(0)},
    {"filled_volume": "0"},
    {"note": '{"status":"refused"}'[::-1]},
    {"note": b'{"status":"refused"}'.hex()},
    {"note": "{'status':'refused'}"},
    {"s\u0301tatus": "refused"},
    {"veto_reason": "risk"},
])
def test_funnel_dissent_never_ordered(extra):
    dec = {**_FILL, **extra}
    assert fn.decision_bucket(dec) != "ordered"
    term = fn.terminal_decision(dec)
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


def test_funnel_honest_stands():
    dec = {**_FILL, "session_score": 80, "pin_bar": True,
           "planned_targets": [2030.0], "sweep_index": 90,
           "token_count": 5, "fencing_token": 3,
           "margin_level": 100, "currency_digits": 2,
           "stop_loss": 1990.0, "vetoed": False,
           "kill_switch": False, "provenance": "demo",
           "filled_volume": Decimal(1).scaleb(-2),
           "status": {"refused": False}}
    assert fn.decision_bucket(dec) == "ordered"
    # Honest prose carrying a key=value fragment and a
    # provenance metadata dict are discussion, not dissent.
    dec = {**_FILL, "provenance": {"route": "live"},
           "note": "judgment reason: decision=abstain "
                   "discussed, then filled"}
    assert fn.decision_bucket(dec) == "ordered"


# --- (8) validity -------------------------------------------------
@pytest.mark.parametrize("extra", [
    {"vetoed": True}, {"kill_switch": True},
    {"provenance": "live"}, {"can_trade": False},
    {"side": deque(["sell"])}, {"side": b"sell"},
    {"s\u0131de": "sell"},
    {"note": '{"side":"sell"}'[::-1]},
    {"note": b'{"side":"sell"}'.hex()},
    {"veto_reason": "risk"},
])
def test_validity_dissent_kills(extra):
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
           "planned_targets": [2030.0], "vetoed": False,
           "provenance": "demo", "token_count": 5,
           "fencing_token": 3, "stop_loss": 1990.0}
    ev = validity.gather_evidence(ctx)
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is True


# --- (9) runner signal / dispatch --------------------------------
@pytest.mark.parametrize("key,value", [
    ("vetoed", True), ("kill_switch", True),
    ("can_trade", False), ("provenance", "live"),
    ("side", deque(["sell"])), ("side", b"sell"),
    ("note", '{"side":"sell"}'[::-1]),
    ("note", b'{"side":"sell"}'.hex()),
])
def test_signal_synonym_container_dissent(key, value):
    sig = NS(direction=1, score=80.0, index=100)
    setattr(sig, key, value)
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False


@pytest.mark.parametrize("suffix", [
    " vetoed", " not tradable", " blacklisted",
    " ineligible", " disqualified", " circuit breaker",
    " sandbox", " practice account", " provenance live",
    " banned", " quarantined", " emergency stop",
    " risk halt", " stand down", " not eligible",
    " unauthorized", " not permitted",
])
def test_dispatch_wording_never_placed(suffix):
    msg = "✅ BUY 0.01 lots @ ~2000.0 (ticket 7)" + suffix
    assert _dispatch_ok(NS(handled=True, message=msg)) is False


@pytest.mark.parametrize("key,value", [
    ("vetoed", True), ("kill_switch", True),
    ("can_trade", False), ("provenance", "live"),
    ("filled_volume", Decimal(0)),
])
def test_dispatch_field_dissent_never_placed(key, value):
    res = NS(handled=True,
             message="✅ BUY 0.01 lots @ ~2000.0 (ticket 7)")
    setattr(res, key, value)
    assert _dispatch_ok(res) is False


# --- (10) secret dress + honest pins ------------------------------
@pytest.mark.parametrize("text,needle", [
    ("https://user:secret12345@example.com", "secret12345"),
    ("pass word=secret12345", "secret12345"),
    ("card=4111111111111111", "4111111111111111"),
    ("token alpha bravo charlie delta", "alpha"),
])
def test_secret_dress_redacted(text, needle):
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


# --- (11) composed: strict fake, TAKE, killzone, layer, 139 ------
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
        s.vetoed = False
        s.can_trade = True
        s.provenance = "demo"

    r, stats = _place(tmp_path, mut)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


def test_composed_dissent_never_places_not_taken(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    sig.vetoed = True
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


def test_toctou_account_callback_veto_never_places(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    orig = r.feed.account_state
    done = []

    def acct():
        if not done:
            done.append(True)
            sig.vetoed = True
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
