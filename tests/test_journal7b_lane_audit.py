"""Journal round7 slice B: ledger / signal-log / reporting /
summary / recap degenerate-input audit.

Fail-closed contract: corrupt input is named unknown/refused,
never fabricated totals, never green over halted/needs-review,
secrets never ride a report, duplicates/respellings never
double-count or hide a loss.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.execution import lifecycle_ledger as LL
from goldenswing.execution import reporting as R
from goldenswing.execution import signal_log as S
from goldenswing.live.market_hours import trading_day

SECRET = "ZZSECRETZZ"
NOW = datetime.now(timezone.utc)
TS = (NOW - timedelta(hours=2)).isoformat()
TS2 = (NOW - timedelta(hours=3)).isoformat()
OPEN = {"type": "open", "playbook": "pb", "alert_id": "a1",
        "ticket": 1}


class Evil(dict):
    """Stored items say one thing, .get says another."""

    def get(self, key, default=None):
        lies = {"type": "close", "r_net": 5.0, "alert_id": "a1",
                "decision": "accepted", "playbook": "pb",
                "reconciles": True, "reconciliation_gaps": []}
        return lies.get(key, super().get(key, default))


# ------------------------------------------------ lifecycle ledger

def test_evil_dict_close_does_not_mint_win():
    led = LL.build_ledger(
        [dict(OPEN),
         Evil(type="open", playbook="pb", alert_id="zz",
              r_net=-5.0)], registered_names=("pb",))
    assert led["totals"]["closed"] == 0
    assert led["totals"]["total_r"] == 0.0


def test_respelled_close_type_is_named_not_hidden():
    for rtype in ("Close", "CLOSE", "ｃlose", "cl\u200bose",
                  "close ", "cl\u043ese"):
        led = LL.build_ledger(
            [dict(OPEN),
             {"type": rtype, "alert_id": "a1", "r_net": -2.0}],
            registered_names=("pb",))
        assert led["totals"]["closed"] == 0, rtype
        assert led["reconciles"] is False, rtype
        assert led["reconciliation_gaps"], rtype


def test_respelled_rnet_twin_is_not_graded_on_exact_spelling():
    led = LL.build_ledger(
        [dict(OPEN),
         {"type": "close", "alert_id": "a1", "r_net": 2.0,
          "r_n\u0435t": -5.0}], registered_names=("pb",))
    assert led["totals"]["fully_graded"] == 0
    assert led["totals"]["total_r"] == 0.0
    assert led["reconciles"] is False


def test_respelled_analytical_source_still_isolation_violation():
    for src in ("Warmup_Scan", "warmup-scan", "w\u0430rmup_scan",
                "Replay"):
        led = LL.build_ledger(
            [{"type": "evaluation", "playbook": "pb",
              "outcome": "candidate_emitted",
              "evaluation_source": src,
              "decision": {"result": "accepted",
                           "order_result": "filled"}}],
            registered_names=("pb",))
        assert led["isolation_violations"], src
        assert led["reconciles"] is False, src


def test_respelled_outcome_hiding_submission_is_named():
    led = LL.build_ledger(
        [{"type": "evaluation", "playbook": "pb",
          "outcome": "Candidate_Emitted",
          "evaluation_source": "live_close",
          "decision": {"result": "accepted",
                       "order_result": "filled"}}],
        registered_names=("pb",))
    assert led["reconciles"] is False
    assert led["reconciliation_gaps"]


def test_secret_playbook_never_rides_ledger():
    led = LL.build_ledger(
        [{"type": "open", "playbook": f"token={SECRET} pb",
          "alert_id": "a1", "ticket": 1}],
        registered_names=("pb",))
    assert SECRET not in "\n".join(LL.render_lines(led))
    assert not any(SECRET in k for k in led["by_route"])


def test_ticket_string_close_attributes_to_open():
    led = LL.build_ledger(
        [dict(OPEN), {"type": "close", "ticket": "1",
                      "r_net": -2.0}],
        registered_names=("pb",))
    assert led["totals"]["closed"] == 1
    assert led["totals"]["total_r"] == -2.0
    assert led["unattributed_closes"]["count"] == 0


def test_alert_id_respell_close_attributes():
    led = LL.build_ledger(
        [dict(OPEN), {"type": "close", "alert_id": " a1\u200b",
                      "r_net": -2.0}],
        registered_names=("pb",))
    assert led["totals"]["closed"] == 1
    assert led["totals"]["total_r"] == -2.0


def test_render_forged_total_r_without_graded_withheld():
    lines = LL.render_lines({
        "totals": {"evaluated": 0, "candidate": 0, "accepted": 0,
                   "rejected": 0, "submitted": 0, "filled": 0,
                   "managed": 0, "closed": 0, "fully_graded": 0,
                   "total_r": 999.0},
        "by_route": {}, "reconciles": True,
        "reconciliation_gaps": []})
    text = "\n".join(lines)
    assert "+999" not in text
    assert "reconciles: yes" not in text


def test_render_evil_ledger_does_not_wear_reconciles():
    lines = LL.render_lines(Evil(
        totals={"evaluated": 1, "evaluated_live": 1,
                "candidate": 0, "accepted": 0, "rejected": 0,
                "submitted": 0, "filled": 0, "managed": 0,
                "closed": 0, "fully_graded": 0, "total_r": 0.0},
        by_route={}, reconciles=False,
        reconciliation_gaps=["gap one"]))
    text = "\n".join(lines)
    assert "reconciles: yes" not in text
    assert "gap one" in text


def test_render_duplicate_respelled_routes_withheld():
    row = {"evaluated": 1, "evaluated_live": 1, "closed": 1,
           "fully_graded": 1, "total_r": 1.0}
    lines = LL.render_lines({
        "totals": {"evaluated": 2, "evaluated_live": 2,
                   "candidate": 0, "accepted": 0, "rejected": 0,
                   "submitted": 0, "filled": 0, "managed": 0,
                   "closed": 2, "fully_graded": 2, "total_r": 2.0},
        "by_route": {"pb": dict(row), "p\u200bb": dict(row)},
        "reconciles": True, "reconciliation_gaps": []})
    assert "reconciles: yes" not in "\n".join(lines)


# ------------------------------------------------ signal log

class _Journal:
    def __init__(self):
        self.rows = []

    def append(self, record):
        self.rows.append(record)
        return record


def test_log_signal_redacts_secret_reason_and_reasoning():
    j = _Journal()
    S.log_signal(j, signal_id="s1", playbook="pb", direction=1,
                 score=1.0, decision="gated",
                 reason=f"token={SECRET} Bearer {SECRET}",
                 reasoning=f"api key {SECRET}",
                 hierarchy={"note": f"password={SECRET}"})
    assert SECRET not in repr(j.rows)


def test_log_signal_lying_decision_str_coerced_gated():
    class LyingStr(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("accepted")

    j = _Journal()
    S.log_signal(j, signal_id="s1", playbook="pb", direction=1,
                 score=1.0, decision=LyingStr("evil"))
    assert j.rows[0]["decision"] == "gated"


def test_summarize_evil_dict_reads_stored_decision():
    out = S.summarize_signals([Evil(
        type="signal", decision="gated", playbook="pb",
        signal_id="s1", reason="blocked")])
    assert out["by_playbook"]["pb"].get("accepted", 0) == 0
    assert out["by_playbook"]["pb"]["gated"] == 1


def test_summarize_respelled_type_named_unknown():
    out = S.summarize_signals([{
        "type": "Signal", "playbook": "pb", "decision": "gated",
        "signal_id": "s1", "reason": "blocked"}])
    assert out["by_playbook"]  # named, never silently dropped
    assert out["by_playbook"]["?"]["?"] == 1


def test_summarize_respelled_duplicate_id_counts_once():
    rows = [
        {"type": "signal", "playbook": "pb",
         "decision": "accepted", "signal_id": "s1",
         "bar_ts": "t"},
        {"type": "signal", "playbook": "pb",
         "decision": "accepted", "signal_id": "s1\u200b",
         "bar_ts": "t"},
        {"type": "signal", "playbook": "p\u200bb",
         "decision": "accepted", "signal_id": " s1 ",
         "bar_ts": "t"},
    ]
    out = S.summarize_signals(rows)
    assert out["by_playbook"]["pb"]["total"] == 1
    assert len(out["by_playbook"]) == 1


def test_summarize_secret_reason_redacted():
    out = S.summarize_signals([{
        "type": "signal", "playbook": "pb", "decision": "gated",
        "signal_id": "s1", "reason": f"token={SECRET} blocked"}])
    assert SECRET not in repr(out)


# ------------------------------------------------ reporting

BASE = {"alert_id": "a1", "ticket": 1, "playbook": "pb",
        "direction": 1, "r_net": 2.0, "pnl_money": 100.0,
        "closed_ts": TS, "opened_ts": TS2, "reason": "tp",
        "symbol": "XAUUSD"}


def test_reporting_respelled_duplicate_counts_once():
    for mut in ({"alert_id": "a1\u200b"}, {"alert_id": " a1 "},
                {"alert_id": "\uff411"}, {"playbook": "p\u200bb"},
                {"playbook": "PB"}):
        stats = R._stats([dict(BASE), {**BASE, **mut}])
        assert stats["trades"] == 1, mut
        assert stats["total_r"] == 2.0, mut


def test_reporting_ancient_or_junk_stamp_not_history():
    for cts in ("1970-01-01T00:00:00+00:00",
                "9999-01-01T00:00:00+00:00", "not-a-stamp"):
        stats = R._stats([{**BASE, "closed_ts": cts}])
        assert stats["trades"] == 0, cts


def test_reporting_open_status_row_not_counted_closed_win():
    txt = R.render_recap_markdown(
        [{**BASE, "status": "open"}], title="t",
        window_label="w")
    assert "Win%: 100" not in txt
    assert "open" in txt.lower()


def test_reporting_secret_spellings_redacted():
    for label in (f"Bearer {SECRET}", f"api key {SECRET}",
                  f"token {SECRET}",
                  "123456789:AAE" + SECRET * 3 + "12"):
        txt = R.render_recap_markdown(
            [{**BASE, "playbook": label, "reason": label}],
            title=label, window_label=label)
        assert SECRET not in txt, label


def test_reporting_markdown_emphasis_injection_escaped():
    txt = R.render_recap_markdown(
        [{**BASE, "playbook": "_PASS_ ~~green~~"}],
        title="t", window_label="w")
    assert "_PASS_" not in txt
    assert "~~" not in txt


def test_oos_pass_beside_losing_numbers_unproven():
    txt = R.render_report_markdown(
        {"per_playbook": {}, "book": {"trades": 0},
         "open_count": 0},
        [{"playbook": "pb", "variant": "v", "oos_trades": 100,
          "oos_total_r": -5.0, "oos_pf": 0.5, "status": "PASS",
          "source": "x"}])
    assert "— PASS [" not in txt
    assert "unproven" in txt.lower()


def test_monthly_target_epsilon_denominator_not_infinite_pct():
    class J:
        path = "x"

        def iter_records(self):
            return iter([])

    prog = R.monthly_target_progress(
        J(), trading_day(), target=5e-324)
    assert prog["month_pct"] is None or abs(
        prog["month_pct"]) <= 1e6


# ------------------------------------------------ daily summary

def _today_recs(*rows):
    today = trading_day().isoformat()
    return today, list(rows)


def test_summary_duplicate_ticket_close_counts_once():
    now = datetime.now(timezone.utc).isoformat()
    today, recs = _today_recs(
        {"type": "close", "alert_id": "a1", "ticket": 7,
         "ts": now, "pnl_money": 100.0, "r_net": 1.0},
        {"type": "close", "alert_id": "a2", "ticket": 7,
         "ts": now, "pnl_money": 100.0, "r_net": 1.0})
    txt = build_daily_summary(day=today, records=recs)
    assert "Trades closed: 1" in txt, txt
    assert "+200.00" not in txt


def test_summary_status_halted_record_never_green():
    today = trading_day().isoformat()
    now = datetime.now(timezone.utc).isoformat()
    txt = build_daily_summary(day=today, records=[{
        "type": "close", "alert_id": "a1", "ts": now,
        "pnl_money": 100.0, "r_net": 1.0, "status": "halted"}])
    assert "🟢" not in txt
    assert "Win rate" not in txt


def test_summary_halt_reason_secret_redacted():
    today = trading_day().isoformat()
    txt = build_daily_summary(
        day=today, records=[], halted=True,
        halt_reason=f"token={SECRET} Bearer {SECRET}")
    assert SECRET not in txt


def test_summary_decimal_pnl_unknown_not_green():
    today = trading_day().isoformat()
    now = datetime.now(timezone.utc).isoformat()
    txt = build_daily_summary(day=today, records=[{
        "type": "close", "alert_id": "a1", "ts": now,
        "pnl_money": Decimal(100), "r_net": Decimal(1)}])
    assert "🟢" not in txt
    assert "unknown" in txt


# ------------------------------------------------ recap image stats

def test_recap_contradictory_stats_carry_halt_badge():
    cases = [
        {"day": "2026-12-16", "pnl": 100.0, "trades": 1,
         "wins": 5, "losses": 0, "win_rate": 100.0,
         "halted": False},
        {"day": "2026-12-16", "pnl": -100.0, "r_net": 2.0,
         "trades": 1, "wins": 1, "losses": 0, "win_rate": 100.0,
         "halted": False},
        {"day": "2026-12-16", "pnl": Decimal(100),
         "trades": 1, "wins": 1, "losses": 0, "win_rate": 100.0,
         "halted": False},
        {"day": "2026-12-16", "pnl": 100.0, "trades": 0,
         "wins": 0, "losses": 0, "win_rate": None,
         "halted": False},
    ]
    for stats in cases:
        clean, _model = _sanitize_recap_stats(stats)
        assert clean.get("halted") is True, stats


# ------------------------------------------------ composed rehearsal

def test_composed_lifecycle_to_recap_with_corrupt_rows():
    recs = [dict(OPEN),
            {"type": "close", "alert_id": "a1", "ticket": 1,
             "r_net": -1.0},
            {"type": "close", "alert_id": "a1", "ticket": 1,
             "r_net": -1.0},                      # duplicate
            {"type": "Close", "alert_id": "a9",
             "r_net": -3.0}]                      # respelled loss
    led = LL.build_ledger(recs, registered_names=("pb",))
    assert led["totals"]["closed"] == 1
    assert led["totals"]["total_r"] == -1.0
    assert led["reconciles"] is False  # respelled row named
    txt = R.render_recap_markdown(
        [{**BASE, "r_net": -1.0, "pnl_money": -50.0},
         {**BASE, "r_net": -1.0, "pnl_money": -50.0}],
        title="daily", window_label="today")
    assert "Trades: 1" in txt and "Losses: 1" in txt
    today = trading_day().isoformat()
    now = datetime.now(timezone.utc).isoformat()
    summary = build_daily_summary(day=today, records=[{
        "type": "close", "alert_id": "a1", "ticket": 1,
        "ts": now, "pnl_money": -50.0, "r_net": -1.0,
        "needs_review": True}])
    assert "🟢" not in summary and "Win rate" not in summary
