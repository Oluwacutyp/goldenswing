"""Journal round11 slice B: reporting/recap/funnel/summary.

Beyond round10: plain-English verdict-field synonyms (verdict/
grade/classification/call, plural/reversed/small-caps/double-
encoded dress) beside exact outcome, nested wrappers carrying
the dissent, foreign populations (backtest/sim/replay) pooled
into journal totals, future-dated rows inside the old +1d
allowance, Decimal/Fraction hair rounding across the win
floor, foreign-scale synonym keys, duplicate identity in
punctuation/binary dress, secret punctuation dress, and
funnel generator TOCTOU / duplicate-identity / population /
future minting.  Fail-closed: never mint wins, never hide
losses, never inflate stats; honest reporting unchanged.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.execution import reporting as R
from goldenswing.execution.funnel import (
    evaluation_records,
    summarize_evaluations,
)
from goldenswing.live.market_hours import trading_day

SECRET = "X" + "SECRET" + "VALUE" + "123"
NOW = datetime.now(timezone.utc)
TS = (NOW - timedelta(hours=1)).isoformat()
DAY = trading_day(NOW).isoformat()
ROW = {"alert_id": "a1", "ticket": 9, "playbook": "pb",
       "direction": 1, "entry": 2000.0, "exit": 2010.0,
       "stop": 1990.0, "volume": 0.01, "risk_money": 10.0,
       "hold_bars": 5, "reason": "tp", "opened_ts": TS,
       "closed_ts": TS, "r_net": 2.0, "pnl_money": 20.0,
       "symbol": "XAUUSD"}
CLOSE = {"type": "close", "alert_id": "a1", "ticket": 9,
         "ts": TS, "pnl_money": 100.0, "r_net": 1.0}
BASE = {"day": DAY, "pnl": 100.0, "r_net": 1.0, "trades": 1,
        "wins": 1, "losses": 0, "win_rate": 100.0,
        "open_positions": 0, "equity": 1100.0,
        "balance": 1100.0, "currency": "USD",
        "drawdown_pct": 0.0, "drawdown_limit": 0.15,
        "halted": False, "halt_reason": ""}
EV = {"type": "evaluation", "playbook": "pb",
      "outcome": "candidate_emitted",
      "evaluation_clock": "m5", "ts": TS, "alert_id": "e1",
      "run_id": "run1",
      "decision": {"result": "ordered",
                   "order_result": "filled",
                   "execution_eligible": True,
                   "analytical_verdict":
                       {"verdict": "qualified"}}}


def _unproven(stats):
    return stats.get("needs_review", 0) >= 1 \
        or stats.get("win_rate") is None


# ------------------------------------------------ verdict synonyms

def test_reporting_verdict_synonym_fields_never_mint_win():
    for key, value in (
            ("verdict", "loss"), ("verdicts", "losses"),
            ("grade", "loser"), ("classification", "defeat"),
            ("call", "red"), ("judgement", "losing"),
            ("final_verdict", "failed"),
            ("trade_outcome", "loss"),
            ("result_label", "loss"), ("tcidrev", "loss"),
            ("ᴠᴇʀᴅɪᴄᴛ", "loss"), ("%76erdict", "loss"),
            ("%2576erdict", "loss"), ("verdict", "ssol"),
            ("verdict", "ʟᴏꜱꜱ"), ("verdict", "%6coss"),
            ("verdict", "%256coss")):
        stats = R._stats([dict(ROW, **{key: value})])
        assert _unproven(stats), (key, value, stats)
    # Agreeing verdicts are the same fact, graded normally.
    stats = R._stats([dict(ROW, verdict="win")])
    assert stats["win_rate"] == 100.0
    assert stats["needs_review"] == 0
    loss = dict(ROW, r_net=-2.0, pnl_money=-20.0,
                exit=1990.0, verdict="loss")
    assert R._stats([loss])["win_rate"] == 0.0


def test_reporting_nested_wrappers_carry_dissent():
    for extra in ({"detail": {"verdict": "loss"}},
                  {"meta": {"outcome": "loss"}},
                  {"wrapper": [{"result": "loser"}]},
                  {"detail": {"status": "open"}},
                  {"detail": {"currency": "JPY"}},
                  {"detail": {"source": "backtest"}}):
        stats = R._stats([dict(ROW, **extra)])
        assert _unproven(stats), (extra, stats)


def test_summary_verdict_and_nested_dissent_not_green():
    for extra in ({"verdict": "loss"}, {"grade": "loser"},
                  {"detail": {"verdict": "loss"}},
                  {"verdict": "ssol"}, {"ᴠᴇʀᴅɪᴄᴛ": "loss"}):
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)])
        assert "🟢" not in out, (extra, out)
        assert "Win rate today: 100%" not in out, (extra, out)
    out = build_daily_summary(
        day=DAY, records=[dict(CLOSE, verdict="win")])
    assert "🟢" in out and "Win rate today: 100%" in out


def test_recap_image_verdict_population_foreign_not_healthy():
    for extra in ({"verdict": "loss"}, {"grade": "loser"},
                  {"source": "backtest"},
                  {"population": "replay"},
                  {"denomination": "cents"}, {"ccy": "JPY"},
                  {"detail": {"losses": 5}}):
        clean, _model = _sanitize_recap_stats(
            dict(BASE, **extra))
        assert clean.get("halted") is True, (extra, clean)
    clean, _model = _sanitize_recap_stats(dict(BASE))
    assert clean.get("halted") is False


# ------------------------------------------------ populations

def test_reporting_foreign_populations_not_pooled():
    for key, value in (
            ("source", "backtest"), ("mode", "backtest"),
            ("environment", "simulated"),
            ("population", "replay"),
            ("origin", "hypothetical"),
            ("source", "backtests"), ("source", "back-test"),
            ("source", "tsetkcab"), ("is_backtest", True),
            ("simulated", True)):
        stats = R._stats([dict(ROW, **{key: value})])
        assert _unproven(stats), (key, value, stats)
    # Paper/demo alone is this book's honest population.
    for extra in ({"source": "paper"}, {"mode": "demo"},
                  {"source": "mt5"}, {"mode": "live"}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra


def test_reporting_mixed_populations_named_unproven():
    live = dict(ROW, mode="live")
    paper = dict(ROW, alert_id="a2", ticket=10, mode="paper")
    stats = R._stats([live, paper])
    assert stats["needs_review"] >= 1, stats
    recap = R.render_recap_markdown(
        [live, paper], title="t", window_label="w")
    assert "Needs review" in recap


def test_summary_foreign_population_not_green():
    for extra in ({"source": "backtest"},
                  {"mode": "simulated"},
                  {"population": "replay"}):
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)])
        assert "🟢" not in out, (extra, out)
        assert "Win rate today: 100%" not in out


def test_funnel_foreign_population_and_future_not_ordered():
    for extra in ({"evaluation_source": "backtest"},
                  {"evaluation_source": "simulated"},
                  {"source": "hypothetical"},
                  {"ts": (NOW + timedelta(days=2)).isoformat()}):
        out = summarize_evaluations([dict(EV, **extra)])
        totals = out["totals"]
        assert totals["terminal"]["ordered"] == 0, extra
        assert totals["qualified"] == 0, extra
        assert totals["terminal"]["unresolved"] == 1, extra
    # Warmup census evaluations stay counted as evaluations.
    out = summarize_evaluations(
        [dict(EV, evaluation_source="warmup_scan",
              outcome="no_setup", decision=None)])
    assert out["by_playbook"]["pb"]["evaluations"] == 1


# ------------------------------------------------ future / hair

def test_reporting_future_dated_row_not_history():
    for hours in (0.5, 2, 12, 23):
        row = dict(ROW, closed_ts=(
            NOW + timedelta(hours=hours)).isoformat())
        stats = R._stats([row])
        assert stats["trades"] == 0, (hours, stats)
        recap = R.render_recap_markdown(
            [row], title="t", window_label="w")
        assert "excluded" in recap, hours
        assert "Win%: 100" not in recap


def test_reporting_decimal_fraction_hair_not_a_win():
    hair = Decimal("0.0049999999999999999")
    stats = R._stats([dict(ROW, r_net=hair, pnl_money=20.0)])
    assert stats["win_rate"] == 0.0, stats
    frac = Fraction(49999999999999999, 10 ** 19)
    stats = R._stats([dict(ROW, r_net=frac, pnl_money=20.0)])
    assert stats["win_rate"] == 0.0, stats
    # Exact at/over the floor still wins; exact Decimal
    # economics render as before.
    stats = R._stats([dict(ROW, r_net=Decimal("0.005"),
                           pnl_money=20.0)])
    assert stats["win_rate"] == 100.0
    stats = R._stats([dict(ROW, r_net=Decimal("2.0"))])
    assert stats["total_r"] == 2.0


# ------------------------------------------------ foreign scale

def test_reporting_foreign_scale_synonyms_ungraded():
    for key, value in (
            ("denomination", "cents"), ("quoted_in", "JPY"),
            ("price_currency", "JPY"), ("ccy", "JPY"),
            ("currency_code", "JPY"), ("money", "JPY"),
            ("pnl_multiplier", 100), ("fx_rate", 150),
            ("conversion_rate", 100)):
        stats = R._stats([dict(ROW, **{key: value})])
        assert _unproven(stats), (key, value, stats)
    stats = R._stats([dict(ROW, currency="USD",
                           pnl_multiplier=1)])
    assert stats["win_rate"] == 100.0
    assert stats["needs_review"] == 0


def test_summary_foreign_scale_synonyms_not_green():
    for extra in ({"denomination": "cents"}, {"ccy": "JPY"},
                  {"quoted_in": "JPY"}):
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)])
        assert "🟢" not in out, (extra, out)


# ------------------------------------------------ duplicate identity

def test_reporting_duplicate_identity_punctuation_binary():
    for aid in ("a:1", "a#1", "a@1"):
        stats = R._stats([dict(ROW), dict(ROW, alert_id=aid)])
        assert stats["trades"] == 1, (aid, stats)
    for ticket in ("0b1001", "0o11"):
        stats = R._stats([dict(ROW), dict(ROW, ticket=ticket)])
        assert stats["trades"] == 1, (ticket, stats)


def test_summary_duplicate_identity_punctuation_binary():
    out = build_daily_summary(day=DAY, records=[
        dict(CLOSE), dict(CLOSE, alert_id="a:1", ticket=10)])
    assert "Trades closed: 1 " in out, out
    out = build_daily_summary(day=DAY, records=[
        dict(CLOSE), dict(CLOSE, alert_id="a2",
                          ticket="0b1001")])
    assert "Trades closed: 1 " in out, out


def test_funnel_duplicate_identity_counts_once():
    out = summarize_evaluations([dict(EV), dict(EV)])
    assert out["by_playbook"]["pb"]["evaluations"] == 1
    assert out["totals"]["candidates"] == 1
    assert out["totals"]["terminal"]["ordered"] == 1
    # Identityless identical evaluations are two events
    # (pinned census behaviour), never collapsed.
    bare = {"type": "evaluation", "playbook": "pb",
            "outcome": "no_setup", "evaluation_clock": "h1"}
    out = summarize_evaluations([dict(bare), dict(bare)])
    assert out["by_playbook"]["pb"]["evaluations"] == 2


def test_funnel_outcome_plural_candidate_unresolved():
    out = summarize_evaluations(
        [dict(EV, outcome="candidates_emitted")])
    assert out["totals"]["candidates"] == 1
    assert out["totals"]["terminal"]["ordered"] == 0
    assert out["totals"]["terminal"]["unresolved"] == 1
    assert out["totals"]["qualified"] == 0


# ------------------------------------------------ secret dress

def test_secret_punctuation_dress_never_rides_reports():
    for text in (f"token;{SECRET}", f"token,{SECRET}",
                 f"token.{SECRET}", f"token({SECRET})",
                 f"credential;{SECRET}",
                 f"password;{SECRET}"):
        recap = R.render_recap_markdown(
            [dict(ROW, reason=text)], title="t",
            window_label="w")
        assert SECRET not in recap, text
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE)], halted=True,
            halt_reason=text)
        assert SECRET not in out, text
    # Honest prose mentioning a token stays readable.
    recap = R.render_recap_markdown(
        [dict(ROW, reason="token, expired session")],
        title="t", window_label="w")
    assert "expired" in recap


# ------------------------------------------------ TOCTOU

def test_funnel_generator_toctou_cannot_rewrite_refusal():
    def gen():
        rec = dict(EV)
        rec["decision"] = {"result": "refused",
                           "order_result": "rejected"}
        yield rec
        rec["decision"] = dict(EV["decision"])
        yield {"type": "note"}

    out = summarize_evaluations(gen())
    assert out["totals"]["terminal"]["ordered"] == 0
    assert out["totals"]["qualified"] == 0

    def gen2():
        rec = dict(EV)
        yield rec
        rec["decision"] = {"result": "refused"}

    rows = evaluation_records(gen2())
    assert rows[0]["decision"]["result"] == "ordered"


def test_summary_generator_nested_mutation_cannot_hide():
    def gen():
        rec = dict(CLOSE, detail={"verdict": "loss"})
        yield rec
        rec["detail"]["verdict"] = "win"
        yield {"type": "note", "ts": TS}

    out = build_daily_summary(day=DAY, records=gen())
    assert "🟢" not in out, out


# ------------------------------------------------ composed

def test_composed_journal_to_report_end_to_end():
    class Journal:
        path = "scratch"

        def iter_records(self):
            yield {"type": "open", "alert_id": "a1",
                   "ticket": 9, "playbook": "pb",
                   "direction": 1, "entry": 2000.0,
                   "stop": 1990.0, "volume": 0.01,
                   "risk_money": 10.0, "ts": TS}
            yield {"type": "close", "alert_id": "a1",
                   "ticket": 9, "ts": TS, "exit": 1990.0,
                   "pnl_money": -20.0, "r_net": -2.0,
                   "reason": "sl", "verdict": "win"}

    stats = R.paper_book_stats(Journal())
    # Declared win beside a booked loss: unproven, never a
    # clean 0% either — the divergence is named.
    assert stats["book"]["needs_review"] >= 1, stats
    bundle = R.report_bundle(Journal(), DAY)
    assert bundle["book"]["win_rate"] == 0.0


def test_measured_oos_verdict_dissent_unproven():
    rows = [{"playbook": "pb", "variant": "v",
             "oos_trades": 60, "oos_return_pct": 10.0,
             "oos_total_r": 5.0, "oos_pf": 2.0,
             "status": "pass", "source": "backtest",
             "verdict": "fail"}]
    out = R.render_report_markdown({}, rows)
    assert "status unproven" in out, out
    rows[0]["verdict"] = "pass"
    out = R.render_report_markdown({}, rows)
    assert "— pass [backtest]" in out, out
