"""Journal round8 slice B: ledger/recap/reporting accounting.

Beyond round7: leet/encoded respellings, homoglyph identity
collisions, aliasing minting a sample, forged row geometry,
sign/boundary dressing (99.5% -> 100, epsilon R/PF/PnL),
secret-named keys and space/leet secret spellings, halted
wearing green.  Fail-closed: corrupt is named unknown/refused,
never a fabricated total, never green.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.execution import lifecycle_ledger as LL
from goldenswing.execution import reporting as R
from goldenswing.execution import signal_log as S
from goldenswing.live.market_hours import trading_day

SECRET = "SECRETVAL8BZZZ"
# Fixed clock inside one trading day: NOW-1h crossed the
# 18:00 ET trading-day open whenever the suite ran in the
# first hour after it, so TS fell in the PREVIOUS trading
# day and the summary for DAY honestly excluded the close
# (battery58).  The summary filter was right; the fixture
# clock was not.
NOW = datetime(2026, 1, 15, 15, 0, tzinfo=timezone.utc)
TS = (NOW - timedelta(hours=1)).isoformat()
DAY = trading_day(NOW).isoformat()
OPEN = {"type": "open", "playbook": "pb", "alert_id": "a1",
        "ticket": 9}
BASE = {"alert_id": "a1", "ticket": 9, "playbook": "pb",
        "direction": 1, "closed_ts": "2026-01-01T00:00:00Z"}


# ------------------------------------------------ lifecycle ledger

def test_ledger_leet_type_named_corrupt_not_hidden():
    for rtype in ("cl0se", "0pen", "tr4de", "evalu4tion",
                  "management_verd1ct", "c1ose"):
        led = LL.build_ledger(
            [dict(OPEN),
             {"type": rtype, "alert_id": "a1", "r_net": -2.0}],
            registered_names=("pb",))
        assert led["reconciles"] is False, rtype
        assert led["corrupt_records"] >= 1, rtype


def test_ledger_leet_analytical_source_isolation():
    for src in ("w4rmup_scan", "warmup_5can", "rep1ay",
                "b4ckfill"):
        led = LL.build_ledger(
            [{"type": "evaluation", "playbook": "pb",
              "outcome": "candidate_emitted",
              "evaluation_source": src,
              "decision": {"result": "accepted",
                           "order_result": "filled"}}],
            registered_names=("pb",))
        assert led["isolation_violations"], src
        assert led["reconciles"] is False, src
    # A leet LIVE source is never minted live.
    assert LL.source_class(
        {"evaluation_source": "live_c10se"}) == "unknown"


def test_ledger_leet_outcome_and_key_twin_named():
    led = LL.build_ledger(
        [{"type": "evaluation", "playbook": "pb",
          "outcome": "candidate_em1tted",
          "evaluation_source": "live_close",
          "decision": {"result": "accepted",
                       "order_result": "filled"}}],
        registered_names=("pb",))
    assert led["reconciles"] is False
    led = LL.build_ledger(
        [dict(OPEN),
         {"type": "close", "alert_id": "a1", "r_net": 2.0,
          "r_n3t": -5.0}], registered_names=("pb",))
    assert led["totals"]["fully_graded"] == 0
    assert led["reconciles"] is False


def test_ledger_identity_respellings_attribute_and_dedupe():
    for aid in ("A1", "а1", "a 1", " a1 "):
        led = LL.build_ledger(
            [dict(OPEN),
             {"type": "close", "alert_id": aid, "r_net": -2.0}],
            registered_names=("pb",))
        assert led["totals"]["closed"] == 1, aid
        assert led["totals"]["total_r"] == -2.0, aid
        assert led["unattributed_closes"]["count"] == 0, aid
    for ticket in ("+9", "９", "9.0", "09"):
        led = LL.build_ledger(
            [dict(OPEN),
             {"type": "close", "ticket": ticket, "r_net": -2.0}],
            registered_names=("pb",))
        assert led["totals"]["closed"] == 1, ticket
        assert led["unattributed_closes"]["count"] == 0, ticket
    # Numeric alert identity: +001 is alert 1, not a second trade.
    led = LL.build_ledger(
        [{"type": "open", "playbook": "pb", "alert_id": 1},
         {"type": "close", "alert_id": "+001", "r_net": -2.0}],
        registered_names=("pb",))
    assert led["totals"]["closed"] == 1
    # Duplicate close under a respelled identity counts once.
    led = LL.build_ledger(
        [dict(OPEN),
         {"type": "close", "alert_id": "a1", "r_net": -2.0},
         {"type": "close", "alert_id": "A1", "r_net": 5.0}],
        registered_names=("pb",))
    assert led["totals"]["closed"] == 1
    assert led["totals"]["total_r"] == -2.0


def test_ledger_epsilon_r_is_not_a_win_or_loss():
    for r in (0.001, -0.001, 0.0049):
        led = LL.build_ledger(
            [dict(OPEN),
             {"type": "close", "alert_id": "a1", "r_net": r}],
            registered_names=("pb",))
        row = led["by_route"]["pb"]
        assert row["wins"] == 0 and row["losses"] == 0, r


def test_ledger_render_forged_stage_geometry_withheld():
    row = dict.fromkeys(LL.STAGES, 0)
    row.update(evaluated=1000, candidate=1, accepted=999,
               rejected=999, submitted=999, filled=999,
               managed=999, closed=999, fully_graded=999,
               total_r=999.0, evaluated_live=1000,
               evaluated_analytical=0, refusals_by_code={})
    tot = {k: row[k] for k in LL.STAGES}
    tot.update(total_r=999.0, evaluated_live=1000,
               evaluated_analytical=0, candidates_live=1,
               candidates_analytical=0)
    lines = LL.render_lines(
        {"by_route": {"pb": row}, "totals": tot,
         "reconciles": True, "reconciliation_gaps": []})
    text = "\n".join(lines)
    assert "999 accepted" not in text
    assert "reconciles: yes" not in text
    assert "inconsistent" in text


def test_ledger_management_reemit_counts_once():
    verdict = {"type": "management_verdict", "ticket": 9,
               "stall": True, "ts": TS}
    led = LL.build_ledger(
        [dict(OPEN), dict(verdict, note="a"),
         dict(verdict, note="b")], registered_names=("pb",))
    row = led["by_route"]["pb"]
    assert row["management_verdicts"] == 1
    assert row["managed_by_verdict"]["stall"] == 1


# ------------------------------------------------ signal log

class _Journal:
    def append(self, record):
        return record


def test_signal_secret_named_keys_and_spellings_redacted():
    rec = S.log_signal(
        _Journal(), signal_id="s", playbook="pb", direction=1,
        score=1.0, decision="gated",
        reason=(f"tоken {SECRET} p4ssword {SECRET} "
                f"Authorization Basic {SECRET}"),
        study={"token": SECRET,
               "nested": {"p4ssword": SECRET},
               "api_key": SECRET},
        context={"credentials": {"secret": SECRET}})
    assert SECRET not in json.dumps(rec)


def test_signal_auth_scheme_value_never_orphaned():
    # battery62: preflight's generic keyword pattern ate the
    # SCHEME word as the secret value ("Authorization=
    # <redacted> SECRET") in every scheme dress; the scheme
    # pattern must consume scheme + value first, Digest
    # param list whole.
    for reason in (
            f"Authorization Bearer {SECRET}",
            f"Authorization: Basic {SECRET} gated",
            (f"Authorization Digest username=admin, "
             f"response={SECRET}"),
            f"Authorization Negotiate {SECRET}",
            f"auth0rization B4sic {SECRET}",
            f"credentials Basic {SECRET}",
            f'"Authorization": "Basic {SECRET}"'):
        rec = S.log_signal(
            _Journal(), signal_id="s", playbook="pb",
            direction=1, score=1.0, decision="gated",
            reason=reason)
        assert SECRET not in json.dumps(rec), reason


def test_signal_provider_secret_and_evil_float():
    class EvilFloat(float):
        def __float__(self):
            return 999.0

    class ProviderJournal(_Journal):
        def shared_evidence_provider(self, **kw):
            return {"token": SECRET, "note": f"token {SECRET}"}

    rec = S.log_signal(
        ProviderJournal(), signal_id="s", playbook="pb",
        direction=1, score=EvilFloat(1.0), decision="accepted")
    assert rec["score"] == 1.0
    assert SECRET not in json.dumps(rec)

    class RaisingJournal(_Journal):
        def shared_evidence_provider(self, **kw):
            raise RuntimeError(f"token {SECRET}")

    rec = S.log_signal(
        RaisingJournal(), signal_id="s", playbook="pb",
        direction=1, score=1.0, decision="accepted")
    assert SECRET not in json.dumps(rec)


def test_signal_leet_type_and_duplicate_respellings():
    out = S.summarize_signals(
        [{"type": "signa1", "playbook": "pb",
          "decision": "gated"}])
    assert out["by_playbook"]["?"]["total"] == 1
    out = S.summarize_signals([
        {"type": "signal", "signal_id": "a1", "playbook": "pb",
         "decision": "accepted",
         "bar_ts": "2026-01-01T00:00:00Z"},
        {"type": "signal", "signal_id": "а1", "playbook": "pb",
         "decision": "accepted",
         "bar_ts": "2026-01-01T00:00:00+00:00"}])
    assert out["by_playbook"]["pb"]["total"] == 1
    row = {"type": "signal", "playbook": "pb",
           "decision": "accepted", "reason": "x"}
    out = S.summarize_signals([row, row, dict(row)])
    assert out["by_playbook"]["pb"]["total"] == 1
    # Leet respelled decision twin is a second read: unknown.
    out = S.summarize_signals([
        {"type": "signal", "playbook": "pb",
         "decision": "accepted", "d3cision": "gated"}])
    assert "accepted" not in out["by_playbook"].get("pb", {})


# ------------------------------------------------ reporting

def _trades(wins, losses):
    rows = [{**BASE, "alert_id": f"w{i}", "r_net": 1.0,
             "pnl_money": 10.0} for i in range(wins)]
    rows += [{**BASE, "alert_id": f"l{i}", "r_net": -1.0,
              "pnl_money": -10.0} for i in range(losses)]
    return rows


def test_reporting_win_rate_never_rounds_across_boundary():
    txt = R.render_recap_markdown(
        _trades(199, 1), title="t", window_label="w")
    assert "Win%: 100" not in txt
    assert "Win%: 99.5" in txt
    txt = R.render_recap_markdown(
        _trades(1, 199), title="t", window_label="w")
    assert "Win%: 0 ·" not in txt
    assert "Win%: 0.5" in txt


def test_reporting_epsilon_sign_and_pf_dressing():
    txt = R.render_recap_markdown(
        [{**BASE, "r_net": -0.001, "pnl_money": -0.001}],
        title="t", window_label="w")
    assert "-0.00" not in txt
    assert "PF: 0.00" not in txt
    # PF just under 1 must not print 1.00 beside a losing total.
    txt = R.render_recap_markdown(
        [{**BASE, "alert_id": "a", "r_net": 0.9996,
          "pnl_money": 9.996},
         {**BASE, "alert_id": "b", "r_net": -1.0,
          "pnl_money": -10.0}], title="t", window_label="w")
    assert "PF: 1.00 ·" not in txt and "| 1.00 |" not in txt


def test_reporting_respelled_and_leet_state_not_graded():
    for extra in ({"stаtus": "open"}, {"status": "0pen"},
                  {"outcome": "unkn0wn"}, {"b00ked": False},
                  {"st4te": "pending"}):
        stats = R._stats([{**BASE, "r_net": 2.0,
                           "pnl_money": 10.0, **extra}])
        assert stats.get("win_rate") != 100.0, extra
        assert stats.get("total_r") != 2.0, extra


def test_reporting_forged_rows_withheld():
    txt = R.render_report_markdown(
        {"per_playbook": {"pb": {
            "trades": 3, "win_rate": 50, "total_r": -5.0,
            "avg_r": -1.67, "pf": 2.0, "total_pnl": 999.0}},
         "book": {"trades": 3, "win_rate": 50,
                  "total_r": -5.0, "avg_r": -1.67, "pf": 0.5,
                  "total_pnl": 999.0, "r_unknown": 0,
                  "pnl_unknown": 0},
         "open_count": 0}, [])
    assert "| pb | 3 | 50 | -5.00" not in txt
    assert "+999.00" not in txt


def test_reporting_oos_pass_needs_evidence_and_sign_agree():
    txt = R.render_report_markdown(
        {"per_playbook": {}, "book": {}}, [
            {"playbook": "pb", "variant": "v", "oos_trades": 1,
             "oos_return_pct": -10.0, "oos_total_r": 5.0,
             "oos_pf": float("inf"), "status": "PASS",
             "source": "x"}])
    assert "PF ∞" not in txt
    assert "— PASS" not in txt


def test_reporting_duplicate_identity_respellings_once():
    rows = [{**BASE, "alert_id": 1, "r_net": 1.0,
             "pnl_money": 10.0},
            {**BASE, "alert_id": 1.0, "r_net": 1.0,
             "pnl_money": 10.0},
            {**BASE, "alert_id": "а1", "r_net": 1.0,
             "pnl_money": 10.0},
            {**BASE, "alert_id": "a1", "r_net": 1.0,
             "pnl_money": 10.0}]
    assert R._stats(rows)["trades"] == 2  # 1-group + a1-group


def test_reporting_secret_spellings_and_oos_secret_keys(tmp_path):
    txt = R.render_recap_markdown(
        [{**BASE, "r_net": 1.0, "pnl_money": 10.0,
          "reason": f"p4ssword {SECRET} Authorization {SECRET}"}],
        title="t", window_label="w")
    assert SECRET not in txt
    path = tmp_path / "oos.json"
    path.write_text(json.dumps({"rows": [{
        "playbook": "pb", "variant": "v", "oos_trades": 60,
        "oos_total_r": 5.0, "oos_pf": 1.5, "status": "PASS",
        "source": "x", "t0ken": SECRET,
        "nested": {"password": SECRET}}]}))
    rows = R.load_measured_oos(path)
    assert SECRET not in json.dumps(rows)


# ------------------------------------------------ summary

def _close(**kw):
    return {"type": "close", "alert_id": "a1", "ts": TS,
            "pnl_money": 100.0, "r_net": 1.0, **kw}


def test_summary_leet_and_respelled_hiding_loss():
    txt = build_daily_summary(day=DAY, records=[
        _close(),
        {"type": "cl0se", "alert_id": "b", "ts": TS,
         "pnl_money": -500.0, "r_net": -5.0}])
    assert "🟢" not in txt and "Win rate" not in txt
    for extra in ({"0utcome": "unknown"}, {"b00ked": False},
                  {"status": "0pen"}, {"outcome": "unkn0wn"}):
        txt = build_daily_summary(
            day=DAY, records=[_close(**extra)])
        assert "🟢" not in txt, extra
        assert "Win rate" not in txt, extra


def test_summary_aliased_idless_close_counts_once():
    row = {"type": "close", "ts": TS, "pnl_money": 100.0,
           "r_net": 1.0}
    txt = build_daily_summary(day=DAY, records=[row, row])
    assert "Trades closed: 1" in txt
    assert "+100.00" in txt


def test_summary_halt_secret_and_subcent_contradiction():
    txt = build_daily_summary(
        day=DAY, records=[_close()], halted=True,
        halt_reason=f"token {SECRET} p4ssword {SECRET}")
    assert SECRET not in txt
    txt = build_daily_summary(day=DAY, records=[
        _close(pnl_money=0.004, r_net=2.0)])
    assert "+2.00R" not in txt
    txt = build_daily_summary(day=DAY, records=[
        _close(pnl_money=100.0, r_net=0.001)])
    assert "0.00R" not in txt or "unknown" in txt


# ------------------------------------------------ recap image stats

def _recap(**kw):
    stats = {"day": "2026-01-01", "pnl": 100.0, "r_net": 1.0,
             "trades": 1, "wins": 1, "losses": 0,
             "win_rate": 100.0, "halted": False}
    stats.update(kw)
    return _sanitize_recap_stats(stats)


def test_recap_leet_halt_keys_carry_badge():
    for extra in ({"h4lted": True}, {"need5_review": True},
                  {"h4lt_reason": "drawdown"}):
        clean, _model = _recap(**extra)
        assert clean["halted"] is True, extra


def test_recap_jointly_impossible_money_carry_badge():
    for extra in (
            {"pnl": 500.0, "r_net": 5.0, "trades": 10,
             "wins": 0, "losses": 10, "win_rate": 0.0},
            {"pnl": -500.0, "r_net": -5.0, "trades": 10,
             "wins": 10, "losses": 0},
            {"equity": -100.0, "balance": -50.0},
            {"drawdown_pct": -0.5, "drawdown_limit": 99.0},
            {"open_positions": -3},
            {"equity": "junk"}):
        clean, _model = _recap(**extra)
        assert clean["halted"] is True, extra


def test_recap_boundary_dressing_and_halt_secret():
    _clean, model = _recap(
        pnl=-0.001, r_net=-0.001, wins=0, losses=0,
        win_rate=0.0)
    assert model["pnl_text"] != "-0.00"
    _clean, model = _recap(
        trades=200, wins=199, losses=1, win_rate=99.5,
        pnl=1980.0, r_net=198.0)
    assert model["win_rate_text"] != "100%"
    clean, model = _recap(
        halted=True, halt_reason=f"p4ssword {SECRET}")
    assert SECRET not in json.dumps(model)
    assert SECRET not in json.dumps(clean)


# ------------------------------------------------ composed honest

def test_composed_honest_ledger_recap_summary_green():
    led = LL.build_ledger(
        [dict(OPEN),
         {"type": "close", "alert_id": "a1", "ticket": 9,
          "r_net": 2.0},
         {"type": "open", "playbook": "pb", "alert_id": "a2",
          "ticket": 10},
         {"type": "close", "alert_id": "a2", "ticket": 10,
          "r_net": -1.0}], registered_names=("pb",))
    assert led["reconciles"] is True
    assert led["totals"]["closed"] == 2
    assert led["totals"]["total_r"] == 1.0
    txt = R.render_recap_markdown(
        _trades(1, 1), title="daily", window_label="today")
    assert "Win%: 50" in txt and "Losses: 1" in txt
    summary = build_daily_summary(day=DAY, records=[
        _close(), _close(alert_id="a2", pnl_money=-50.0,
                          r_net=-1.0)])
    assert "🟢" in summary and "Win rate today: 50%" in summary
    clean, model = _recap(trades=2, wins=1, losses=1,
                          win_rate=50.0, pnl=50.0, r_net=1.0)
    assert clean["halted"] is False
    assert model["win_rate_text"] == "50%"
