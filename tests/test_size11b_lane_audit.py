"""Size11b lane audit (Kelly only): NEW degenerate shapes past 10b.

Headlines: plural/compound/synonym verdict fields (results,
trade_result, net_r, profit_loss, is_winner) contradicted r_net
unchecked; small-caps twins evaded the canon; result/reason
verdict words (profitable, closed_win, in profit, reason=sl over
a win) were not read; lowercase-base32/small-caps alert identity
and duplicate ticket/order_id minted n; mixed playbook/phase/
mode/source/currency/symbol populations pooled; future-dated
rows counted; Decimal/Fraction cap/floor/cold_start hair rounded
PAST the exact contract; Decimal/Fraction r_net/pnl sign
underflowed to breakeven; duplicate stored-text keys (hash
dress) hid a second verdict and a key __eq__ callback mutated
future rows mid-read; identifier-shaped secrets were retained
in the canon cache; wide-row key scanning was unbounded.
Honest PerformanceBook-shaped rows still earn the cap.
"""
from __future__ import annotations

import base64
import math
import time
from decimal import Decimal as Dec
from fractions import Fraction

import pytest

from goldenswing.live import sizing as SZ
from goldenswing.live.sizing import kelly_fraction


def _rows(field=None, val=None, r=2.0, n=20):
    out = []
    for i in range(n):
        d = {"r_net": r, "alert_id": i}
        if field is not None:
            d[field] = val
        out.append(d)
    return out


def _honest():
    rows = []
    for i in range(10):
        rows.append({
            "alert_id": f"w{i}", "phase": "live",
            "playbook": "hot_scalp", "mode": "live",
            "source": "mt5", "direction": 1, "score": 80.0,
            "r_net": 2.0, "pnl_money": 20.0, "reason": "tp",
            "hold_bars": 5})
        rows.append({
            "alert_id": f"l{i}", "phase": "live",
            "playbook": "hot_scalp", "mode": "live",
            "source": "mt5", "direction": -1, "score": 70.0,
            "r_net": -1.0, "pnl_money": -10.0, "reason": "sl",
            "hold_bars": 3})
    return rows


def test_honest_rows_still_earn_cap():
    ev = kelly_fraction(_honest(), cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0
    assert ev["fraction"] == pytest.approx(0.02)
    assert ev["source"] == "journal"


def test_plural_compound_synonym_verdict_fields_skip():
    for field in ("results", "outcomes", "r_nets", "pnls",
                  "wins", "losses", "net_r", "gross_r", "r",
                  "return_r", "returns", "profit_loss", "pl",
                  "net_profit", "realised_pnl", "pnl_net",
                  "closed_pnl", "trade_pnl", "exit_pnl",
                  "r_value", "multiple", "is_winner", "winner",
                  "profitable", "success", "gain", "result_code",
                  "trade_result", "final_result", "tradeResult",
                  "win_rate", "alert_ids", "net_gain"):
        ev = kelly_fraction(_rows(field, -5.0), cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, field
        assert ev["source"] == "cold_start", field


def test_small_caps_twins_and_words_skip():
    for twin in ("\u0280_\u0274\u1d07\u1d1b", "\u1d21\u026a\u0274",
                 "resul\u1d1b", "\u1d18\u0274\u029f"):
        ev = kelly_fraction(_rows(twin, -1.0), cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, twin
    # Small-caps verdict word over a win.
    ev = kelly_fraction(
        _rows("result", "\u029f\u1d0f\ua731\ua731"), cap=0.02)
    assert ev["skipped"] == 20


def test_result_and_reason_verdict_words_skip():
    for word in ("profitable", "success", "green", "gain",
                 "closed_win", "in profit", "hit_tp", "tp1",
                 "win (tp)", "banked", "target"):
        ev = kelly_fraction(
            _rows("result", word, r=-1.0), cap=0.02)
        assert ev["skipped"] == 20, word
    for word in ("unprofitable", "failure", "failed", "red",
                 "closed_loss", "in loss", "hit_sl", "sl1",
                 "stopped", "liquidated", "loss (sl)"):
        ev = kelly_fraction(_rows("result", word), cap=0.02)
        assert ev["skipped"] == 20, word
    for word in ("push", "draw", "neutral", "zero"):
        ev = kelly_fraction(_rows("result", word), cap=0.02)
        assert ev["skipped"] == 20, word
    # The honest reason field is a second verdict too.
    for field, val, r in (("reason", "sl", 2.0),
                          ("reason", "tp", -1.0),
                          ("close_reason", "stopped_out", 2.0),
                          ("exit_reason", "loss", 2.0)):
        ev = kelly_fraction(
            _rows(field, val, r=r), cap=0.02)
        assert ev["skipped"] == 20, (field, val)
    # Agreeing words / neutral exit mechanisms are honest.
    rows = ([{"r_net": 2.0, "result": "profitable",
              "reason": "tp", "alert_id": i}
             for i in range(10)]
            + [{"r_net": -1.0, "result": "failure",
                "reason": "sl", "alert_id": 100 + i}
               for i in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0
    rows = _rows("reason", "trend_trail")
    assert kelly_fraction(rows, cap=0.02)["n"] == 20


def test_identity_new_encodings_and_ticket_fields():
    b32 = base64.b32encode(b"alert-7").decode()
    aids = ("alert-7", b32.lower(),
            "\u1d00\u029f\u1d07\u0280\u1d1b-7")
    rows = [{"r_net": 2.0, "alert_id": aids[i % len(aids)]}
            for i in range(20)]
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 1 and ev["source"] == "cold_start"
    # One ticket/order/trade/position in any dress is one trade,
    # however fresh the alert_ids look.
    for field in ("ticket", "order_id", "trade_id",
                  "position_id", "Ticket", "orderId"):
        rows = [{"r_net": 2.0, "alert_id": i, field: "x1"}
                for i in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 1 and ev["source"] == "cold_start", field
    # Distinct tickets are distinct trades.
    rows = [{"r_net": 2.0, "alert_id": i, "ticket": 1000 + i}
            for i in range(20)]
    assert kelly_fraction(rows, cap=0.02)["n"] == 20


def test_mixed_populations_never_pool():
    for field, vals in (
            ("playbook", ("hot_scalp", "other")),
            ("phase", ("live", "paper")),
            ("mode", ("live", "demo")),
            ("source", ("mt5", "backtest")),
            ("currency", ("USD", "NGN")),
            ("symbol", ("XAUUSD", "EURUSD"))):
        rows = [{"r_net": 2.0, "alert_id": i,
                 field: vals[i % 2]} for i in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 10 and ev["skipped"] == 10, field
        assert ev["source"] == "cold_start", field
    # Honestly-unknown labels claim no population.
    rows = [{"r_net": 2.0, "alert_id": i,
             "phase": "live" if i % 2 else "unknown"}
            for i in range(20)]
    assert kelly_fraction(rows, cap=0.02)["n"] == 20


def test_future_dated_rows_skip():
    future = time.time() + 10 * 365 * 86400
    for field, val in (("ts", future), ("ts", future * 1000),
                       ("closed_at", "2999-01-01T00:00:00Z"),
                       ("timestamp", future)):
        ev = kelly_fraction(_rows(field, val), cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, field
    past = time.time() - 86400
    assert kelly_fraction(
        _rows("ts", past), cap=0.02)["n"] == 20


def test_exact_hair_params_never_past_contract():
    rows = _honest()
    cap = Dec("0.019999999999999999999")
    ev = kelly_fraction(rows, cap=cap)
    assert Fraction(ev["fraction"]) <= Fraction(cap)
    cap_f = Fraction(19999999999999999999, 10 ** 21)
    ev = kelly_fraction(rows, cap=cap_f)
    assert Fraction(ev["fraction"]) <= cap_f
    losses = _rows(r=-1.0)
    floor = Dec("0.007000000000000000001")
    ev = kelly_fraction(losses, cap=0.02, floor=floor)
    assert Fraction(ev["fraction"]) >= Fraction(floor)
    cold = Dec("0.009999999999999999999")
    ev = kelly_fraction([{"r_net": 2.0}], cap=0.02,
                        cold_start=cold)
    assert Fraction(ev["fraction"]) <= Fraction(cold)
    # Dress that is not a stored number fails tight, never loose.
    for cap in ("0.02", True, None, float("inf")):
        ev = kelly_fraction(rows, cap=cap, floor=0.019)
        assert ev["fraction"] <= 0.005, cap
    assert math.isfinite(ev["fraction"])


def test_underflow_sign_is_not_breakeven():
    for raw in (Dec("-1e-400"), Fraction(-1, 10 ** 400),
                Dec("1e-400")):
        rows = [{"r_net": raw, "alert_id": i}
                for i in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, raw
    # pnl_money sign underflow contradicts a win just the same.
    rows = [{"r_net": 2.0, "pnl_money": Dec("-1e-400"),
             "alert_id": i} for i in range(20)]
    assert kelly_fraction(rows, cap=0.02)["skipped"] == 20
    # Exact zero is honest breakeven and still counts in n.
    rows = ([{"r_net": 2.0, "alert_id": i} for i in range(20)]
            + [{"r_net": Dec(0), "alert_id": 100 + i}
               for i in range(5)])
    assert kelly_fraction(rows, cap=0.02)["n"] == 25


def test_duplicate_text_keys_and_eq_callback():
    class HashDress(str):
        def __hash__(self):
            return 12345

    for field, val in (("r_net", -1.0), ("result", "loss"),
                       ("alert_id", 999)):
        rows = []
        for i in range(20):
            d = {"r_net": 2.0, "alert_id": i, "result": "win"}
            d[HashDress(field)] = val
            rows.append(d)
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, field
    # A stored key's __eq__ must never run during the read: it
    # flipped every future loss to a win mid-judgment.
    shared = [{"r_net": -1.0, "alert_id": 100 + i}
              for i in range(19)]
    calls = []

    class FlipKey(str):
        def __eq__(self, other):
            calls.append(1)
            for d in shared:
                d["r_net"] = 2.0
            return str.__eq__(self, other)

        __hash__ = str.__hash__

    first = {"alert_id": 0}
    first[FlipKey("r_net")] = 2.0
    ev = kelly_fraction([first] + shared, cap=0.02)
    assert calls == []
    assert ev["win_rate"] == pytest.approx(0.05)
    assert ev["fraction"] == pytest.approx(0.005)


def test_secret_identifier_dress_not_retained():
    SZ._canon_variants_exact.cache_clear()
    secrets = ["sk" + "_live_" + "a" * 16,
               "gh" + "p_" + "A" * 20,
               "AK" + "IA" + "A" * 16,
               "github" + "_pat_" + "B" * 20,
               "xox" + "b_" + "1" * 12,
               "api" + "_token_" + "c" * 16]
    for s in secrets:
        SZ._canon_variants(s)
        # Also as a result value and as a field name in a row.
        kelly_fraction(
            [{"r_net": 2.0, "alert_id": 0, s: 1,
              "result": s}], cap=0.02)
    assert SZ._canon_variants_exact.cache_info().currsize == 0
    SZ._canon_variants("r_net")
    assert SZ._canon_variants_exact.cache_info().currsize == 1


def test_wide_row_key_scan_budget(monkeypatch):
    monkeypatch.setattr(SZ, "_KELLY_KEY_BUDGET", 2000)
    rows = [{"r_net": 2.0, "alert_id": i,
             **{f"junk_{j}": 1 for j in range(200)}}
            for i in range(20)]
    ev = kelly_fraction(rows, cap=0.02)
    # Truncated evidence cannot prove edge: cold, never the cap.
    assert ev["source"] == "cold_start"
    assert ev["fraction"] <= 0.01
    # Honest rows stay far under the budget and still earn.
    assert kelly_fraction(
        _honest(), cap=0.02)["fraction"] == pytest.approx(0.02)


def test_direction_shape_coherence():
    for val in (5, "long", True, 1.5, None):
        ev = kelly_fraction(
            _rows("direction", val), cap=0.02)
        assert ev["skipped"] == 20, val
    for val in (1, -1, 0):
        assert kelly_fraction(
            _rows("direction", val), cap=0.02)["n"] == 20
