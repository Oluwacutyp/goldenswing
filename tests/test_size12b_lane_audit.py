"""Size12b lane audit (Kelly only): plain-English / nested /
wrapper dissent past 11b, honest names surviving.

Headlines: plain-English verdict fields (was_profitable=False,
made_money=False, amount_lost=5, balance_change=-5 beside a +2R
win) and word fields (status/notes/comment="loss") contradicted
r_net unchecked; negated verdict words read backwards ("not
profitable" minted over a win and skipped over a loss, "not a
loss" the reverse); nested dissent (meta={"result": "loss"},
tags=["loss"], meta={"alert_id": "same"} replaying one trade,
meta={"phase": ...} pooling populations, meta={"ts": future})
and wrapper dissent (status=["loss"], status={"value": "loss"})
minted the cap; plain-English population labels (account_type /
environment / instrument / account ...) pooled demo+live and
plain timestamp names (closed_on / close_date / when) carried
future-dated rows.  Honest names survive: the joined-row price
fields exit/stop_loss/take_profit and did_win=True were killed
by name alone, and agreeing plain-English fields, neutral
status/notes/tags/meta, uniform labels and past timestamps
still earn the cap.
"""
from __future__ import annotations

import time

import pytest

from goldenswing.live.sizing import kelly_fraction


def _rows(extra=None, r=2.0, n=20):
    out = []
    for i in range(n):
        d = {"r_net": r, "alert_id": f"a-{i}"}
        if extra is not None:
            d.update(extra(i) if callable(extra) else extra)
        out.append(d)
    return out


def _cold(extra=None, r=2.0, n=20):
    ev = kelly_fraction(_rows(extra, r=r, n=n), cap=0.02)
    assert ev["n"] == 0 and ev["skipped"] == n, extra
    assert ev["source"] == "cold_start", extra
    return ev


def _earn(extra=None, r=2.0, n=20):
    ev = kelly_fraction(_rows(extra, r=r, n=n), cap=0.02)
    assert ev["n"] == n and ev["skipped"] == 0, extra
    assert ev["fraction"] == pytest.approx(0.02), extra
    return ev


def test_honest_joined_rows_earn_cap():
    # The reporting joined shape: price fields, ticket, ts pair.
    _earn(lambda i: {
        "ticket": 100 + i, "exit": 2650.0, "entry": 2600.0,
        "stop": 2590.0, "stop_loss": 2590.0, "take_profit": 2700.0,
        "sl": 2590.0, "tp": 2700.0, "target": 2700.0,
        "volume": 0.01, "risk_money": 10.0, "score": 80.0,
        "opened_ts": 1700000000, "closed_ts": 1700003600,
        "playbook": "hot_scalp", "phase": "live", "mode": "live",
        "source": "mt5", "direction": 1, "reason": "tp",
        "pnl_money": 20.0, "hold_bars": 5, "partial_taken": False,
        "type": "close", "instrument": "XAUUSD",
        "account_type": "live", "environment": "live",
        "status": "closed", "did_win": True, "was_profitable": True,
        "made_money": True, "lost_money": False, "hit_target": True,
        "hit_stop": False, "amount_won": 20.0, "amount_lost": 0.0,
        "balance_change": 20.0, "earnings": 20.0,
        "notes": "clean breakout", "tags": ["trend", "breakout"],
        "meta": {"score": 80, "session": "london"}})


def test_plain_english_bool_fields_dissent_skip():
    for field, val in (
            ("was_profitable", False), ("made_money", False),
            ("winning_trade", False), ("trade_won", False),
            ("did_win", False), ("hit_target", False),
            ("target_hit", False), ("was_a_win", False),
            ("lost_money", True), ("was_a_loss", True),
            ("is_loser", True), ("losing_trade", True),
            ("trade_lost", True), ("did_lose", True),
            ("hit_stop", True), ("stopped_out", True),
            ("stop_hit", True), ("ended_in_loss", True),
            ("closed_in_loss", True)):
        _cold({field: val})
    # Agreeing plain-English bools survive; junk types skip.
    _earn({"was_profitable": True, "lost_money": False,
           "did_win": True, "did_lose": False})
    _cold({"was_profitable": "yes"})
    _cold({"did_win": 1})


def test_plain_english_money_fields_dissent_skip():
    for field, val in (
            ("amount_lost", 5.0), ("money_lost", 5.0),
            ("dollars_lost", 5.0), ("cash_lost", 5.0),
            ("points_lost", 5.0), ("pips_lost", 5.0),
            ("balance_change", -5.0), ("equity_change", -5.0),
            ("change_in_balance", -5.0), ("balance_delta", -5.0),
            ("net_amount", -5.0), ("net_usd", -5.0),
            ("earnings", -5.0), ("earned_amount", -5.0),
            ("money_made", -5.0), ("amount_won", -5.0),
            ("p_and_l", -5.0), ("pandl", -5.0),
            ("was_profitable", -1.0), ("made_money", "loss")):
        _cold({field: val})
    _earn({"amount_won": 20.0, "balance_change": 20.0,
           "earnings": 20.0, "amount_lost": 0.0})


def test_word_fields_dissent_skip_neutral_survive():
    for field in ("status", "state", "trade_status", "closed_status",
                  "position_status", "disposition", "exit_type",
                  "close_type", "exit_kind", "how_it_ended", "kind",
                  "category", "classification", "label", "summary",
                  "notes", "comment", "description", "text", "meta"):
        _cold({field: "loss"})
        _cold({field: "closed at a loss"})
    _cold({"status": False})
    _cold({"status": -1})
    _earn({"status": "closed", "state": "closed", "kind": "scalp",
           "label": "hot_scalp", "notes": "clean breakout",
           "comment": "followed plan", "type": "close"})


def test_negated_and_plain_verdict_words():
    for word in ("not profitable", "non-profitable", "not a win",
                 "no profit", "never won", "not successful",
                 "unsuccessful", "winless", "profitless",
                 "gainless", "losing trade", "bad trade", "down",
                 "underwater", "stop was hit", "hit the stop",
                 "closed by stop", "exit at stop", "stop",
                 "knocked out", "wiped", "rekt", "blown",
                 "margin called", "liquidation", "minus", "debit",
                 "gave back", "surrendered", "forfeited",
                 "take-profit missed", "not a loss".replace(
                     "loss", "win")):
        _cold({"reason": word})
        ev = kelly_fraction(_rows({"result": word}), cap=0.02)
        assert ev["n"] == 0, word
    # Negated loss words agree with a win and dissent over a loss.
    for word in ("not a loss", "no loss", "never lost", "lossless"):
        _earn({"reason": word})
        ev = kelly_fraction(_rows({"reason": word}, r=-1.0),
                            cap=0.02)
        assert ev["n"] == 0, word
    # Neutral mechanisms survive both ways.
    for word in ("trailing_stop", "trail_stop", "time_stop",
                 "breakeven_stop", "manual", "expired", "timeout",
                 "closed manually", "session close", "rollover"):
        _earn({"reason": word})


def test_nested_dissent_skips():
    for extra in (
            {"meta": {"result": "loss"}},
            {"meta": {"r_net": -1.0}},
            {"detail": {"win": False}},
            {"info": {"pnl": -5.0}},
            {"meta": {"outcome": "loss"}},
            {"nested": {"nested": {"result": "loss"}}},
            {"audit": [{"result": "loss"}]},
            {"trade": {"r_net": -1.0, "result": "loss"}},
            {"extra": ["loss"]}, {"tags": ["loss"]},
            {"tags": ["win", "loss"]}, {"notes": ["loss"]},
            {"meta": {"status": "loss"}},
            {"meta": {"was_profitable": False}},
            {"meta": {"amount_lost": 5.0}},
            {"comment": {"text": "loss"}}):
        _cold(extra)
    _earn({"meta": {"score": 80, "entry": 2600.0, "exit": 2650.0},
           "tags": ["trend"], "detail": {"session": "london"}})


def test_wrapper_dissent_skips():
    for extra in (
            {"status": ["loss"]}, {"status": {"value": "loss"}},
            {"status": ("loss",)}, {"status": {"loss"}},
            {"notes": [b"loss"]}, {"status": b"loss"},
            {"meta": ["loss"]}, {"label": {"value": "loss"}}):
        _cold(extra)
    _earn({"status": ["closed"], "meta": {"value": "closed"}})


def test_nested_identity_label_ts():
    # One trade replayed through a nested identity mints nothing.
    _cold({"meta": {"alert_id": "same"}})
    _cold(lambda i: {"meta": {"ticket": 7}})
    rows = _rows()
    rows[1]["meta"] = {"alert_id": "a-0"}
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 19 and ev["skipped"] == 1
    # Nested population labels pool like top-level ones.
    ev = kelly_fraction(
        _rows(lambda i: {"meta": {
            "phase": "paper" if i % 2 else "live"}}), cap=0.02)
    assert ev["n"] == 10 and ev["skipped"] == 10
    _earn({"meta": {"phase": "live", "instrument": "XAUUSD"}})
    # Nested future timestamps are forged evidence.
    _cold({"meta": {"ts": time.time() + 86400 * 365}})


def test_plain_population_labels_pool():
    for field, a, b in (
            ("account_type", "demo", "live"),
            ("account_mode", "demo", "live"),
            ("environment", "backtest", "live"),
            ("env", "demo", "prod"),
            ("book", "paper", "live"),
            ("sleeve", "desk_a", "desk_b"),
            ("instrument", "EURUSD", "XAUUSD"),
            ("ticker", "EURUSD", "XAUUSD"),
            ("market", "forex", "gold"),
            ("broker", "broker_a", "broker_b"),
            ("exchange", "ex_a", "ex_b"),
            ("account", "demo1", "live1")):
        ev = kelly_fraction(
            _rows(lambda i, f=field, a=a, b=b:
                  {f: a if i % 2 else b}), cap=0.02)
        assert ev["n"] == 10 and ev["skipped"] == 10, field
        _earn({field: b})
    # Honest variation inside one playbook survives.
    _earn(lambda i: {"setup": "bos" if i % 2 else "fvg",
                     "timeframe": "M1" if i % 2 else "H4",
                     "strategy": "hot_scalp"})


def test_plain_timestamp_names_future_skip():
    future = time.time() + 86400 * 365
    for extra in ({"closed_on": "2099-01-01"},
                  {"close_date": "2099-01-01"},
                  {"exit_date": "2099-01-01"},
                  {"opened_on": "2099-01-01"},
                  {"when": future}, {"time": future},
                  {"at": future}, {"datetime": "2099-01-01"}):
        _cold(extra)
    _earn({"closed_on": "2020-01-01", "time": "09:30",
           "when": 1700000000})


def test_nested_bounds_fail_closed():
    deep = cur = {}
    for _ in range(50):
        cur["meta"] = {}
        cur = cur["meta"]
    cur["result"] = "loss"
    _cold({"meta": deep["meta"]})
    cyc = {"result": "loss"}
    cyc["self"] = cyc
    _cold({"meta": cyc})
    _cold({"tags": ["trend"] * 100000})
    _cold({"meta": {f"k{i}": i for i in range(100000)}})


def test_price_names_judged_by_value():
    _earn({"exit": 2650.0, "stop_loss": 2590.0,
           "take_profit": 2700.0})
    _cold({"exit": "sl"})
    _cold({"exit": -5.0})
    _cold({"stop_loss": "loss"})
    _cold({"take_profit": False})
    _earn({"exit": None, "stop_loss": None})


def test_composed_rehearsal():
    # 19 honest joined wins + 1 row dissenting three ways at
    # once (plain field + nested + wrapper): evidence is 19,
    # below min_n decided, so cold start — never the cap.
    rows = _rows(lambda i: {
        "ticket": 100 + i, "exit": 2650.0, "reason": "tp",
        "pnl_money": 20.0, "status": "closed",
        "meta": {"phase": "live"}}, n=19)
    bad = {"r_net": 2.0, "alert_id": "bad", "was_profitable": False,
           "meta": {"result": "loss"}, "status": ["loss"]}
    ev = kelly_fraction(rows + [bad], cap=0.02)
    assert ev["n"] == 19 and ev["skipped"] == 1
    assert ev["source"] == "cold_start"
    assert ev["fraction"] == pytest.approx(0.01)
    # The same population honestly completed earns the cap.
    good = {"r_net": 2.0, "alert_id": "good", "exit": 2650.0,
            "reason": "tp", "pnl_money": 20.0, "status": "closed",
            "was_profitable": True, "meta": {"phase": "live"}}
    ev = kelly_fraction(rows + [good], cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0
    assert ev["fraction"] == pytest.approx(0.02)
