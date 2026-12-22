"""Journal round10 slice B: ledger/recap/reporting accounting.

Beyond round9: compound/synonym/plural/reversed/small-caps
vocabulary twins (closed/loser/still_open/halt synonyms and
economics twins like net_pnl/total_r beside honest fields),
Decimal/Fraction hair-boundaries, generator/set/dict
truncation hiding a late loss or halt, duplicate identity in
separator/scientific dress minting samples, foreign-scale
money (JPY/cents beside a USD journal), secret dress in
recap/report surfaces, and callback TOCTOU between index
reads.  Fail-closed: corrupt is named unknown/withheld,
never a fabricated total, never green.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.execution import lifecycle_ledger as LL
from goldenswing.execution import reporting as R
from goldenswing.live.market_hours import (
    trading_day,
    trading_day_window,
)

SECRET = "".join(["hunter", "2", "x9"])  # noqa: FLY002
NOW = datetime.now(timezone.utc)
# TS anchored inside DAY's trading window (battery76, same
# shape battery58 fixed in journal8b): NOW-1h crossed the
# 18:00 ET trading-day open whenever the suite ran in the
# first hour after it, so TS fell in the PREVIOUS trading
# day and the summary for DAY honestly excluded the close.
# NOW stays real: future-dated assertions key on it.
_DAY = trading_day(NOW)
DAY = _DAY.isoformat()
TS = max(trading_day_window(_DAY)[0],
         NOW - timedelta(hours=1)).isoformat()
OPEN = {"type": "open", "playbook": "pb", "alert_id": "a1",
        "ticket": 9}
ROW = {"alert_id": "a1", "ticket": 9, "playbook": "pb",
       "direction": 1, "entry": 2000.0, "exit": 2010.0,
       "r_net": 2.0, "pnl_money": 100.0, "closed_ts": TS,
       "opened_ts": TS}
CLOSE = {"type": "close", "alert_id": "a1", "ticket": 9,
         "ts": TS, "pnl_money": 100.0, "r_net": 1.0}
BASE = {"day": DAY, "pnl": 100.0, "r_net": 1.0, "trades": 1,
        "wins": 1, "losses": 0, "win_rate": 100.0,
        "open_positions": 0, "equity": 1100.0,
        "balance": 1100.0, "currency": "USD",
        "drawdown_pct": 0.0, "drawdown_limit": 0.15,
        "halted": False, "halt_reason": ""}


def _led(recs):
    return LL.build_ledger(recs, registered_names=("pb",))


# ------------------------------------------------ ledger vocabulary

def test_ledger_type_synonyms_cannot_hide_loss():
    for rtype in ("closed", "closes", "closure", "settled",
                  "trade_close", "position_closed", "esolc",
                  "closing", "exited"):
        led = _led([dict(OPEN),
                    {"type": "close", "alert_id": "a1",
                     "r_net": 2.0},
                    {"type": rtype, "alert_id": "a2",
                     "ticket": 10, "r_net": -5.0,
                     "pnl_money": -500.0}])
        assert led["reconciles"] is False, rtype
        assert led["corrupt_records"] >= 1, rtype
    # Honest non-lifecycle notes stay ignored, not corrupt.
    led = _led([dict(OPEN), {"type": "note", "text": "hi"},
                {"type": "close", "alert_id": "a1",
                 "r_net": -2.0, "pnl_money": -100.0}])
    assert led["reconciles"] is True
    assert led["totals"]["total_r"] == -2.0


def test_ledger_source_synonyms_are_analytical():
    for src in ("warmups", "replay_scan", "historical",
                "backtest", "offline", "simulation",
                "replays", "backfills", "non_live"):
        rec = {"type": "evaluation", "playbook": "pb",
               "outcome": "candidate_emitted",
               "evaluation_source": src,
               "decision": {"result": "ordered",
                            "order_result": "filled"}}
        led = _led([rec])
        assert led["isolation_violations"], src
        assert led["reconciles"] is False, src


def test_ledger_outcome_and_decision_synonyms_named():
    rec = {"type": "evaluation", "playbook": "pb",
           "outcome": "candidates_emitted",
           "evaluation_source": "live_close",
           "decision": {"result": "ordered",
                        "order_result": "filled"}}
    assert _led([rec])["reconciles"] is False
    rec = {"type": "evaluation", "playbook": "pb",
           "outcome": "candidate_emitted",
           "evaluation_source": "warmup_scan",
           "decision": {"result": "accepted",
                        "order_result": "executed"}}
    led = _led([rec])
    assert led["reconciles"] is False
    assert led["corrupt_records"] >= 1


def test_ledger_economics_synonym_twins_ungraded():
    for key, value in (("net_r", -5.0), ("total_r", -5.0),
                       ("r_total", -5.0),
                       ("net_pnl", -500.0),
                       ("pnl_total", -500.0),
                       ("outcome", "loss"),
                       ("result", "loser")):
        led = _led([dict(OPEN),
                    {"type": "close", "alert_id": "a1",
                     "r_net": 2.0, "pnl_money": 100.0,
                     key: value}])
        assert led["reconciles"] is False, key
        assert led["totals"]["fully_graded"] == 0, key


def test_ledger_foreign_scale_money_ungraded():
    for extra in ({"currency": "JPY",
                   "pnl_money": 1500000.0},
                  {"pnl_unit": "cents",
                   "pnl_money": 10000.0},
                  {"symbol": "EURUSD",
                   "pnl_money": 100.0}):
        led = _led([dict(OPEN),
                    {"type": "close", "alert_id": "a1",
                     "r_net": 1.0, **extra}])
        assert led["reconciles"] is False, extra
        assert led["totals"]["fully_graded"] == 0, extra


def test_ledger_containers_and_render_dissent_named():
    for bad in ({"type": "close", "r_net": -5.0},
                {("x",)}, "close", None):
        led = _led(bad)
        assert led["reconciles"] is False, bad
        assert led["corrupt_records"] >= 1, bad

    class LyingList(list):
        def __iter__(self):
            return iter([])

    led = _led([dict(OPEN),
                {"type": "close", "alert_id": "a1",
                 "r_net": 1.0}])
    led["reconciliation_gaps"] = LyingList(["late dissent"])
    led["reconciles"] = True
    assert "reconciles: yes" not in "\n".join(
        LL.render_lines(led))
    led["reconciliation_gaps"] = {"late dissent"}
    assert "reconciles: yes" not in "\n".join(
        LL.render_lines(led))
    led["reconciliation_gaps"] = iter(["late dissent"])
    assert "reconciles: yes" not in "\n".join(
        LL.render_lines(led))


def test_duplicate_identity_separator_dress_one_sample():
    led = _led([dict(OPEN),
                {"type": "close", "alert_id": "a-1",
                 "r_net": -2.0}])
    assert led["totals"]["closed"] == 1
    assert led["totals"]["total_r"] == -2.0
    assert R._stats([dict(ROW),
                     {**ROW, "alert_id": "a-1"}])["trades"] == 1
    assert R._stats([dict(ROW),
                     {**ROW, "alert_id": "a_1",
                      "ticket": "9e0"}])["trades"] == 1
    out = build_daily_summary(
        day=DAY,
        records=[dict(CLOSE),
                 {**CLOSE, "alert_id": "a-1",
                  "ticket": "9e0"}])
    assert "Trades closed: 1" in out
    assert "+200" not in out


# ------------------------------------------------ reporting / summary

def test_reporting_vocabulary_twins_needs_review():
    for key, value in (("status", "active_position"),
                       ("status", "live_position"),
                       ("status", "in-progress"),
                       ("status", "opens"),
                       ("status", "nepo"),
                       ("outcome", "loser"),
                       ("outcome", "losses"),
                       ("outcome", "ssol"),
                       ("halt", True), ("risk_halt", True),
                       ("stopped", True),
                       ("net_pnl", -500.0),
                       ("pnl_total", -500.0),
                       ("total_r", -5.0),
                       ("currency", "JPY"),
                       ("pnl_unit", "cents")):
        stats = R._stats([{**ROW, key: value}])
        assert stats.get("needs_review", 0) >= 1 \
            or stats["trades"] == 0, (key, value, stats)
        assert not (stats.get("win_rate") == 100.0
                    and stats.get("needs_review", 0) == 0), key


def test_reporting_dict_set_input_named_not_empty():
    loss = {**ROW, "r_net": -2.0, "pnl_money": -100.0,
            "exit": 1990.0}
    assert R._stats(loss)["trades"] != 0
    assert R._stats(loss).get("needs_review", 0) >= 1
    text = R.render_recap_markdown(
        loss, title="t", window_label="w")
    assert "no closed trades" not in text
    assert R._stats({1, 2}).get("needs_review", 0) >= 1


def test_reporting_index_callback_toctou():
    class Journal:
        index_ready = True

        def refresh_index(self):
            pass

        def index_closed_truncated(self):
            return False

        def index_closed_trades(self):
            self.rows = [{**ROW, "r_net": -2.0,
                          "pnl_money": -100.0,
                          "exit": 1990.0}]
            return self.rows

        def index_open_positions(self):
            self.rows[0]["r_net"] = 2.0
            self.rows[0]["pnl_money"] = 100.0
            return []

        def index_bad_lines(self):
            return 0

    todays, _opens, _bad = R.trade_book_scan(Journal(), DAY)
    assert todays and todays[0]["r_net"] == -2.0


def test_summary_vocabulary_twins_not_green():
    for key, value in (("status", "still_open"),
                       ("status", "active"),
                       ("outcome", "unknown_outcome"),
                       ("outcome", "loser"),
                       ("is_booked", False),
                       ("net_pnl", -500.0),
                       ("currency", "JPY")):
        out = build_daily_summary(
            day=DAY, records=[{**CLOSE, key: value}])
        assert "🟢" not in out, (key, out)
        assert "Win rate" not in out, (key, out)
    for rtype in ("closed", "closes", "esolc"):
        out = build_daily_summary(
            day=DAY,
            records=[dict(CLOSE),
                     {"type": rtype, "alert_id": "a2",
                      "ts": TS, "pnl_money": -500.0,
                      "r_net": -5.0}])
        assert "🟢" not in out, (rtype, out)
        assert "Win rate" not in out, (rtype, out)


# ------------------------------------------------ recap image stats

def test_recap_synonym_keys_beside_honest_halt():
    for key, value in (("detlah", True),
                       ("losses_count", 5),
                       ("closed_trades", 9),
                       ("open_count", 3),
                       ("positions_open", 3),
                       ("review_needed", True)):
        clean, model = _sanitize_recap_stats(
            {**BASE, key: value})
        assert clean.get("halted") is True, key
        assert model.get("halted"), key
    # Agreeing synonym counts are the same fact, not a halt.
    clean, _model = _sanitize_recap_stats(
        {**BASE, "losses_count": 0, "closed_trades": 1})
    assert clean.get("halted") is False
    # Overflow junk cannot bury a late synonym dissent.
    big = {f"junk{i}": i for i in range(700)}
    big.update(BASE)
    big["losses_count"] = 5
    clean, _model = _sanitize_recap_stats(big)
    assert clean.get("halted") is True


def test_recap_containers_foreign_and_hair():
    for bad in ([("halted", True)], iter([("halted", True)]),
                {"halted"}, "halted", None):
        clean, model = _sanitize_recap_stats(bad)
        assert clean.get("halted") is True, bad
        assert model.get("halted"), bad
    clean, _ = _sanitize_recap_stats(
        {**BASE, "currency": "JPY", "pnl": 1500000.0})
    assert clean.get("halted") is True
    for dress in (Decimal("0.0049999"), Fraction(1, 200)):
        clean, _ = _sanitize_recap_stats(
            {**BASE, "pnl": dress})
        assert clean.get("halted") is True
        assert clean.get("pnl") is None
    # Sub-cent PnL beside a real R win is a sign/scale split.
    clean, _ = _sanitize_recap_stats(
        {**BASE, "pnl": 0.004999999, "r_net": 0.005})
    assert clean.get("halted") is True
    # Forged hair win-rate/month-pct are recomputed true.
    clean, _ = _sanitize_recap_stats(
        {**BASE, "trades": 3, "wins": 1, "losses": 2,
         "win_rate": 33.8, "pnl": -10.0, "r_net": -0.2,
         "monthly_target": 1000.0, "month_pnl": 100.0,
         "month_pct": 10.4, "month_label": "Dec"})
    assert clean.get("win_rate") == 100.0 / 3
    assert clean.get("month_pct") == 10.0


# ------------------------------------------------ secrets / composed

def test_secret_dress_never_rides_surfaces():
    for label in (f"tokens {SECRET}", f"secrets {SECRET}",
                  f"nekot {SECRET}", f"token—{SECRET}",
                  f"token/{SECRET}", f"api keys {SECRET}",
                  f"ᴛᴏᴋᴇɴ {SECRET}", f"auth {SECRET}"):
        assert SECRET not in R._one_line(label), label
        assert SECRET not in LL._label(label), label
        clean, _ = _sanitize_recap_stats(
            {**BASE, "month_label": label})
        assert SECRET not in (clean.get("month_label")
                              or ""), label
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE)], halted=True,
            halt_reason=label)
        assert SECRET not in out, label


def test_composed_honest_grades_true_forged_cannot():
    led = _led([dict(OPEN),
                {"type": "close", "alert_id": "a1",
                 "r_net": -2.0, "pnl_money": -100.0,
                 "currency": "USD", "symbol": "XAUUSD"}])
    assert led["reconciles"] is True
    assert led["totals"]["total_r"] == -2.0
    stats = R._stats([dict(ROW)])
    assert stats["win_rate"] == 100.0
    assert stats["needs_review"] == 0
    clean, model = _sanitize_recap_stats(dict(BASE))
    assert clean.get("halted") is False
    assert not model.get("halted")
    out = build_daily_summary(day=DAY, records=[dict(CLOSE)])
    assert "🟢" in out and "Win rate" in out
    # Forged twin set: every surface refuses the green read.
    forged = {**ROW, "outcome": "loser",
              "net_pnl": -500.0, "currency": "JPY"}
    assert R._stats([forged])["needs_review"] >= 1
