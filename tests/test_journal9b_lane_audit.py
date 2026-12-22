"""Journal round9 slice B: ledger/recap/reporting accounting.

Beyond round8: lying containers and generator TOCTOU mutation,
huge-container truncation hiding late dissent, aliasing minting
samples, duplicate identity in new dress (ticket "9.0", alert
"+001", format chars, Decimal/numpy tickets), type dress
(Decimal/NaN R graded reconciled), extreme-precision boundary
dressing, jointly-impossible forged aggregates, split/compound/
encoded secret shapes, future-dated records graded as today,
open/temporal impossibilities.  Fail-closed: corrupt is named
unknown/withheld, never a fabricated total, never green.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.execution import lifecycle_ledger as LL
from goldenswing.execution import reporting as R
from goldenswing.execution import signal_log as S
from goldenswing.live.market_hours import (
    trading_day,
    trading_day_window,
)

SECRET = "SECRETVAL9BZZZ"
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
BASE = {"alert_id": "a1", "ticket": 9, "playbook": "pb",
        "direction": 1, "closed_ts": "2026-01-01T00:00:00Z"}


def _close(**kw):
    return {"type": "close", "alert_id": "a1", "ts": TS,
            "pnl_money": 100.0, "r_net": 1.0, **kw}


# ------------------------------------------------ containers / TOCTOU

def test_ledger_lying_list_and_torn_generator_named():
    class LyingList(list):
        def __iter__(self):
            return iter([dict(OPEN),
                         {"type": "close", "alert_id": "a1",
                          "r_net": 2.0}])

    stored = [dict(OPEN),
              {"type": "close", "alert_id": "a1", "r_net": -2.0}]
    led = LL.build_ledger(LyingList(stored),
                          registered_names=("pb",))
    assert led["totals"]["total_r"] == -2.0  # stored loss wins

    def torn():
        yield dict(OPEN)
        raise RuntimeError("torn journal")

    led = LL.build_ledger(torn(), registered_names=("pb",))
    assert led["reconciles"] is False
    assert led["corrupt_records"] >= 1


def test_signal_lying_list_torn_and_huge_cap_named(monkeypatch):
    class LyingList(list):
        def __iter__(self):
            return iter([{"type": "signal", "signal_id": "w",
                          "playbook": "pb",
                          "decision": "accepted"}])

    out = S.summarize_signals(LyingList([
        {"type": "signal", "signal_id": "l", "playbook": "pb",
         "decision": "gated", "reason": "x"}]))
    assert out["by_playbook"]["pb"].get("gated") == 1
    assert "accepted" not in out["by_playbook"]["pb"]

    def torn():
        yield {"type": "signal", "signal_id": "a",
               "playbook": "pb", "decision": "accepted"}
        raise RuntimeError("torn")

    out = S.summarize_signals(torn())
    assert out["by_playbook"]["?"]["total"] >= 1

    monkeypatch.setattr(S, "_MAX_SIGNALS", 1_000)

    def huge():
        for i in range(1_001):
            yield {"type": "signal", "signal_id": f"s{i}",
                   "playbook": "pb", "decision": "accepted"}

    out = S.summarize_signals(huge())
    # Cap truncates late records only with named unknown dissent.
    assert out["by_playbook"]["?"]["total"] >= 1


def test_reporting_generator_mutation_cannot_rewrite_loss():
    row = {**BASE, "r_net": -2.0, "pnl_money": -20.0}

    def gen():
        row["r_net"] = -2.0
        row["pnl_money"] = -20.0
        yield row
        row["r_net"] = 2.0       # mutate already-yielded loss
        row["pnl_money"] = 20.0
        yield {**BASE, "alert_id": "b2", "r_net": 1.0,
               "pnl_money": 10.0}

    stats = R._stats(gen())
    assert stats["total_r"] == -1.0
    assert stats["win_rate"] == 50.0
    txt = R.render_recap_markdown(gen(), title="t",
                                  window_label="w")
    assert "Losses: 1" in txt


def test_ledger_render_truncations_named_not_silent():
    row = dict.fromkeys(LL.STAGES, 0)
    row.update(refusals_by_code={})
    tot = {k: 0 for k in LL.STAGES}
    tot.update(total_r=0.0, evaluated_live=0,
               evaluated_analytical=0, candidates_live=0,
               candidates_analytical=0)
    lines = LL.render_lines({
        "by_route": {f"route{i}": dict(row, filled=1)
                     for i in range(250)},
        "totals": dict(tot, filled=250),
        "reconciles": False,
        "reconciliation_gaps": [f"gap{i}" for i in range(60)],
        "not_called": [f"r{i}" for i in range(250)],
        "unattributed_closes": {"count": 30,
                                "tickets": list(range(1, 31))},
        "isolation_violations": [
            {"playbook": "pb", "source": "replay",
             "order_result": "filled"}] * 60,
        "corrupt_records": 0})
    text = "\n".join(lines)
    assert "more" in text            # every cap names its cut
    assert "(250)" in text or "250" in text.splitlines()[1]
    assert len(lines) < 400          # flood is bounded


# ------------------------------------------------ aliasing / identity

def test_aliasing_and_idless_copies_mint_no_sample():
    ev = {"type": "evaluation", "playbook": "pb",
          "outcome": "candidate_emitted",
          "evaluation_source": "live_close",
          "decision": {"result": "accepted",
                       "order_result": "filled"}}
    led = LL.build_ledger([ev, ev, ev],
                          registered_names=("pb",))
    assert led["by_route"]["pb"]["evaluated"] == 1
    assert led["by_route"]["pb"]["submitted"] == 1
    idless = {"playbook": "pb", "direction": 1,
              "closed_ts": "2026-01-01T00:00:00Z",
              "r_net": 1.0, "pnl_money": 10.0}
    assert R._stats([dict(idless) for _ in range(3)])[
        "trades"] == 1
    assert R._stats([dict(idless, alert_id=True)
                     for _ in range(3)])["trades"] == 1
    row = {"type": "close", "ts": TS, "pnl_money": 100.0,
           "r_net": 1.0}
    txt = build_daily_summary(
        day=DAY, records=[dict(row), dict(row), dict(row)])
    assert "Trades closed: 1" in txt


def test_duplicate_identity_new_dress_counts_once():
    # Summary: ticket/alert respellings beyond round8.
    for first, second in (
            (_close(ticket=9), _close(alert_id="a2",
                                      ticket="9.0")),
            (_close(alert_id=1), _close(alert_id="+001")),
            (_close(alert_id=1), _close(alert_id="1.0")),
            (_close(ticket=9), _close(alert_id="a2",
                                      ticket=Decimal(9))),
            (_close(ticket=9), _close(alert_id="a2",
                                      ticket="9\u200b"))):
        txt = build_daily_summary(day=DAY,
                                  records=[first, second])
        assert "Trades closed: 1" in txt, (first, second)
        assert "+200.00" not in txt
    # Ledger: format-char / spaced / Decimal / numpy tickets
    # attribute to the open instead of orphaning the loss.
    import numpy as np
    for ticket in ("9\u200b", "+ 9", "9.", Decimal(9),
                   np.int64(9)):
        led = LL.build_ledger(
            [dict(OPEN),
             {"type": "close", "ticket": ticket, "r_net": -2.0}],
            registered_names=("pb",))
        assert led["totals"]["closed"] == 1, ticket
        assert led["totals"]["total_r"] == -2.0, ticket
        assert led["unattributed_closes"]["count"] == 0, ticket


# ------------------------------------------------ type dress / twins

def test_ledger_junk_r_and_economics_twins_named_corrupt():
    for rec in (
            {"type": "close", "alert_id": "a1",
             "r_net": Decimal(-2)},
            {"type": "close", "alert_id": "a1",
             "r_net": float("nan")},
            {"type": "close", "alert_id": "a1",
             "r_net": float("inf")},
            {"type": "close", "alert_id": "a1", "r_net": "-2"},
            {"type": "close", "alert_id": "a1", "r_net": True},
            {"type": "close", "alert_id": "a1", "r_net": 2.0,
             "pnl_money": -500.0},
            {"type": "close", "alert_id": "a1", "r_net": 2.0,
             "r_multiple": -5.0}):
        led = LL.build_ledger([dict(OPEN), rec],
                              registered_names=("pb",))
        assert led["reconciles"] is False, rec
        assert led["corrupt_records"] >= 1, rec
        assert led["totals"]["total_r"] != 2.0, rec


def test_summary_and_reporting_economics_twins_unproven():
    for extra in ({"pnl": -500.0}, {"r_multiple": -5.0},
                  {"profit": -500.0}):
        txt = build_daily_summary(day=DAY,
                                  records=[_close(**extra)])
        assert "🟢" not in txt, extra
        assert "Win rate" not in txt, extra
    stats = R._stats([{**BASE, "r_net": 2.0, "pnl_money": 10.0,
                       "pnl": -500.0, "r_multiple": -5.0}])
    assert stats["needs_review"] >= 1


def test_ledger_negative_zero_and_subcent_win_dressing():
    led = LL.build_ledger(
        [dict(OPEN),
         {"type": "close", "alert_id": "a1", "r_net": -0.001}],
        registered_names=("pb",))
    text = "\n".join(LL.render_lines(led))
    assert "-0.00R" not in text
    row = dict.fromkeys(LL.STAGES, 0)
    row.update(closed=2, fully_graded=2, total_r=0.001,
               wins=2, losses=0, refusals_by_code={})
    tot = {k: row[k] for k in LL.STAGES}
    tot.update(total_r=0.001, evaluated_live=0,
               evaluated_analytical=0, candidates_live=0,
               candidates_analytical=0)
    text = "\n".join(LL.render_lines(
        {"by_route": {"pb": row}, "totals": tot,
         "reconciles": True, "reconciliation_gaps": []}))
    assert "reconciles: yes" not in text
    assert "inconsistent" in text


# ------------------------------------------------ reporting honesty

def test_reporting_excluded_rows_named_never_hidden():
    rows = [{**BASE, "r_net": 1.0, "pnl_money": 10.0},
            {**BASE, "alert_id": "f", "r_net": -5.0,
             "pnl_money": -50.0,
             "closed_ts": (NOW + timedelta(days=30)).isoformat()},
            {**BASE, "alert_id": "x", "r_net": -5.0,
             "pnl_money": -50.0, "symbol": "EURUSD"},
            {**BASE, "alert_id": "j", "r_net": -5.0,
             "pnl_money": -50.0, "closed_ts": "junk"},
            {**BASE, "alert_id": "t", "r_net": -5.0,
             "pnl_money": -50.0,
             "opened_ts": "2026-01-02T00:00:00Z"}]
    txt = R.render_recap_markdown(rows, title="t",
                                  window_label="w")
    assert "excluded" in txt
    assert "4" in txt.split("excluded")[0].splitlines()[-1]
    stats = R._stats(rows)
    assert stats["trades"] == 1
    # Entry/exit geometry contradicting PnL sign is unproven.
    stats = R._stats([{**BASE, "direction": 1, "entry": 2000.0,
                       "exit": 1900.0, "r_net": 2.0,
                       "pnl_money": 100.0}])
    assert stats["needs_review"] >= 1


def test_reporting_future_day_and_oos_dissent_named(tmp_path):
    class Journal:
        def iter_records(self):
            return iter([])

    txt = R.build_daily_recap(Journal(), date(2999, 1, 1))
    assert "no closed trades" not in txt
    assert "unknown" in txt or "future" in txt
    stats = R.daily_recap_image_stats(Journal(), date(2999, 1, 1))
    assert stats["halted"] is True
    # OOS return/total sign split is unproven, any status label.
    txt = R.render_report_markdown(
        {"per_playbook": {}, "book": {}}, [
            {"playbook": "pb", "variant": "v", "oos_trades": 60,
             "oos_return_pct": 10.0, "oos_total_r": -5.0,
             "oos_pf": 0.5, "status": "FAIL", "source": "x"}])
    assert "unproven" in txt
    # Huge OOS file: late dissent is named, never silently cut.
    rows = [{"playbook": f"pb{i}", "variant": "v",
             "oos_trades": 60, "oos_total_r": 5.0,
             "oos_pf": 1.5, "status": "PASS", "source": "x"}
            for i in range(10_001)]
    rows.append({"playbook": "late", "variant": "v",
                 "oos_trades": 60, "oos_total_r": -5.0,
                 "oos_pf": 0.5, "status": "FAIL", "source": "x",
                 "cookie": SECRET, "session_id": SECRET})
    path = tmp_path / "oos.json"
    path.write_text(json.dumps({"rows": rows}))
    out = R.load_measured_oos(path)
    assert SECRET not in json.dumps(out)
    assert any("truncat" in json.dumps(r).lower()
               or r.get("playbook") == "late" for r in out)


def test_summary_future_dated_records_not_graded_today():
    future = (NOW + timedelta(days=2)).isoformat()
    txt = build_daily_summary(day=DAY, records=[
        _close(),
        _close(alert_id="b", ts=future, pnl_money=-500.0,
               r_net=-5.0)])
    assert "🟢" not in txt
    assert "Win rate" not in txt
    assert "Unresolved" in txt or "future" in txt.lower()


# ------------------------------------------------ secrets

_SECRET_DRESSES = (
    "token  {s}", "token\t{s}", "session {s}", "cookie {s}",
    "chat id {s}", "account_id {s}", "auth-token {s}",
    "token%20{s}", "dG9rZW4= {s}", "session-id {s}")


def test_secret_split_compound_encoded_never_rendered():
    for dress in _SECRET_DRESSES:
        reason = dress.format(s=SECRET)
        txt = build_daily_summary(day=DAY, records=[_close()],
                                  halted=True,
                                  halt_reason=reason)
        assert SECRET not in txt, dress
        clean, model = _sanitize_recap_stats({
            "day": "2026-01-01", "pnl": 100.0, "r_net": 1.0,
            "trades": 1, "wins": 1, "losses": 0,
            "win_rate": 100.0, "halted": True,
            "halt_reason": reason})
        assert SECRET not in json.dumps(clean), dress
        assert SECRET not in json.dumps(model), dress
        txt = R.render_recap_markdown(
            [{**BASE, "r_net": 1.0, "pnl_money": 10.0,
              "reason": reason}], title="t", window_label="w")
        assert SECRET not in txt, dress
        led = LL.build_ledger(
            [{"type": "open", "playbook": reason,
              "alert_id": "a1"}], registered_names=("pb",))
        assert SECRET not in "\n".join(
            LL.render_lines(led)), dress


def test_signal_secret_keys_and_lying_targets():
    class Journal:
        def append(self, record):
            return record

    class LyingTargets(list):
        def __iter__(self):
            return iter([999.0])

    rec = S.log_signal(
        Journal(), signal_id="s", playbook="pb", direction=1,
        score=1.0, decision="gated",
        reason=f"session {SECRET} cookie {SECRET}",
        targets=LyingTargets([1.0, 2.0]),
        factors=LyingTargets(["stored"]),
        study={"cookie": SECRET, "session_id": SECRET,
               "chat_id": SECRET, "account_id": SECRET})
    assert SECRET not in json.dumps(rec)
    assert rec["targets"] == [1.0, 2.0]
    assert rec["factors"] == ["stored"]


# ------------------------------------------------ recap aggregates

def _recap(**kw):
    stats = {"day": "2026-01-01", "pnl": 100.0, "r_net": 1.0,
             "trades": 1, "wins": 1, "losses": 0,
             "win_rate": 100.0, "halted": False}
    stats.update(kw)
    return _sanitize_recap_stats(stats)


def test_recap_huge_key_flood_cannot_hide_halt():
    stats = {f"junk{i}": i for i in range(700)}
    stats.update({"day": "2026-01-01", "pnl": 100.0,
                  "r_net": 1.0, "trades": 1, "wins": 1,
                  "losses": 0, "win_rate": 100.0,
                  "halted": False, "h4lted": True})
    clean, _model = _sanitize_recap_stats(stats)
    assert clean["halted"] is True


def test_recap_extreme_precision_and_joint_impossible():
    _clean, model = _recap(trades=10_000_000, wins=9_999_999,
                           losses=1, win_rate=99.99999,
                           pnl=100.0, r_net=1.0)
    assert not model["win_rate_text"].startswith("100")
    for extra in (
            {"equity": 100.0, "balance": 10_000.0,
             "open_positions": 0},
            {"trades": 0, "wins": 0, "losses": 0,
             "win_rate": None, "pnl": 0.0, "r_net": 5.0},
            {"trades": 10, "wins": 1, "losses": 9,
             "win_rate": 100.0, "pnl": 50.0},
            {"trades": 1.5},
            {"pnl_unknown": 5},
            {"pnl_unknown": True},
            {"monthly_target": 1000.0, "month_pnl": -500.0,
             "month_pct": 500.0},
            {"day": "2999-01-01"},
            {"day": f"token {SECRET}"},
            {"currency": f"token {SECRET}"},
            {"trades": 2, "wins": 2, "losses": 0,
             "r_net": 0.001}):
        clean, model = _recap(**extra)
        assert clean["halted"] is True, extra
        assert SECRET not in json.dumps(clean), extra
        assert SECRET not in json.dumps(model), extra


# ------------------------------------------------ composed honest

def test_composed_honest_ledger_summary_recap_green():
    led = LL.build_ledger(
        [dict(OPEN),
         {"type": "close", "alert_id": "a1", "ticket": 9,
          "r_net": 2.0, "pnl_money": 20.0},
         {"type": "open", "playbook": "pb", "alert_id": "a2",
          "ticket": 10},
         {"type": "close", "alert_id": "a2", "ticket": 10,
          "r_net": -1.0, "pnl_money": -10.0}],
        registered_names=("pb",))
    assert led["reconciles"] is True
    assert led["totals"]["total_r"] == 1.0
    summary = build_daily_summary(day=DAY, records=[
        _close(), _close(alert_id="a2", pnl_money=-50.0,
                         r_net=-1.0)])
    assert "🟢" in summary
    assert "Win rate today: 50%" in summary
    clean, model = _recap(trades=2, wins=1, losses=1,
                          win_rate=50.0, pnl=50.0, r_net=1.0,
                          equity=10_050.0, balance=10_050.0,
                          open_positions=0)
    assert clean["halted"] is False
    assert model["win_rate_text"] == "50%"
