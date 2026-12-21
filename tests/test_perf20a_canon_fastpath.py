"""perf20a — canonical fast paths are byte-identical.

The LedgerFold respelled-key canon rebuilt its known-field
index and re-canonicalised every field name on every record
(battery63: ~15s index build vs ~1.1s bare parse at 20k
records).  The fast paths (ASCII canon, memoised key canons /
vocab / labels, constant known-field squash sets) must never
change a verdict: respelled, leet, encoded and homoglyph
dress still refuse exactly as before, and an evil str
subclass key never rides a cache.
"""
from __future__ import annotations

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.execution.funnel import (
    funnel_fold_record,
    summarize_evaluations,
)
from goldenswing.execution.lifecycle_ledger import build_ledger
from goldenswing.execution.reporting import _dict_rows
from goldenswing.live.preflight import (
    _canon,
    _contradiction_fields,
    _key_canon,
    _key_canons,
    _respelled_keys,
)

KNOWN = ("halted", "r_net", "type", "disabled")


def test_ascii_canon_fast_path_exact():
    assert _canon("Warmup_Scan") == "warmup_scan"
    assert _canon("XAUUSD") == "xauusd"
    assert _canon("100%") == "100%"  # bare % untouched
    assert _key_canon("haIted") == "halted"
    assert _key_canon("ha1ted") == "halted"
    assert _key_canon("r-n3t") == "rnet"
    assert _key_canon("halt_ed.") == "halted"


def test_respelled_dress_still_refused_after_cache_warm():
    # Warm every memo with the honest spellings first.
    for _ in range(3):
        assert _respelled_keys(
            {"halted": False, "r_net": 1.0}, KNOWN) == []
    for dress in ("h4lted", "haIted", "ha1ted", "hаlted",
                  "aGFsdGVk", "68616c746564", "h%61lted",
                  "&#104;alted", "\\x68alted", "HALTED",
                  "halt-ed", "d1sabled"):
        assert _respelled_keys({dress: True}, KNOWN), dress
    assert "halted" in _key_canons("h4lted")


def test_contradiction_verdict_cache_exact():
    assert _contradiction_fields(
        {"halted": False, "trading_halted": True})
    assert _contradiction_fields(
        {"halted": False, "haltLatchActive": True})
    assert not _contradiction_fields(
        {"halted": False, "playbook": "fvg_limit",
         "price": 2650.5, "symbol": "XAUUSD"})
    # Halt-history stamps stay records, not a live latch.
    assert not _contradiction_fields(
        {"halted": False, "halt_timestamp": "2026-12-18"})


def _mixed_records():
    recs = []
    for i in range(200):
        recs.append({
            "type": "evaluation", "playbook": "fvg_limit",
            "outcome": "candidate_emitted",
            "evaluation_clock": "h1_close",
            "evaluation_source": "live_close",
            "decision": {"result": "refused",
                         "reason_code": "gate.friction",
                         "order_result": "not_attempted"},
            "ts": 1700000000 + i, "symbol": "XAUUSD",
            "price": 2650.5, "score": 72.0})
        recs.append({"type": "open", "playbook": "fvg_limit",
                     "alert_id": f"a{i}", "ticket": 1000 + i})
        recs.append({"type": "close", "alert_id": f"a{i}",
                     "ticket": 1000 + i, "r_net": 1.5,
                     "pnl_money": 15.0, "reason": "tp"})
    return recs


def test_ledger_fold_totals_unchanged():
    ledger = build_ledger(_mixed_records())
    assert ledger["totals"]["evaluated"] == 200
    assert ledger["totals"]["candidate"] == 200
    assert ledger["totals"]["filled"] == 200
    assert ledger["totals"]["closed"] == 200
    assert ledger["totals"]["total_r"] == 300.0
    assert ledger["corrupt_records"] == 0
    assert ledger["reconciles"] is True
    # A leet-respelled twin still corrupts, cache warm.
    bad = _mixed_records()[:3]
    bad[2] = {**bad[2], "r_n3t": -5.0}
    assert build_ledger(bad)["corrupt_records"] == 1


def test_funnel_evil_route_key_never_rides_key_cache():
    by_playbook, state = {}, {"frame_mismatches": 0,
                              "trigger_events": {}}
    rec = {"type": "evaluation", "playbook": "fvg_limit",
           "outcome": "no_setup",
           "evaluation_clock": "h1_close"}
    funnel_fold_record(by_playbook, state, dict(rec))
    assert by_playbook["fvg_limit"]["evaluations"] == 1

    class EvilStr(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    # Junk slot under an evil-eq key: the validated-key
    # cache must not wave it through.
    by_playbook[EvilStr("junk!")] = {"evaluations": 999}
    funnel_fold_record(by_playbook, state, dict(rec))
    assert all(type(k) is str and k == "fvg_limit"
               for k in by_playbook)
    assert by_playbook["fvg_limit"]["evaluations"] == 2
    funnel = summarize_evaluations([dict(rec), dict(rec)])
    assert funnel["by_playbook"]["fvg_limit"][
        "evaluations"] == 2


def test_summary_reporting_recap_respelled_still_flagged():
    summary = build_daily_summary(
        day="2026-12-18",
        records=[{"type": "close", "alert_id": "s1",
                  "pnl_money": 10.0, "r_net": 1.0,
                  "ts": "2026-12-18T16:00:00+00:00",
                  "pnl_m0ney": -500.0}])
    assert "unknown" in summary.lower()
    rows = _dict_rows([{"alert_id": "r1", "ticket": 1,
                        "r_net": 1.5, "r_n3t": -5.0}])
    assert rows == [{"needs_review": True}]
    clean, _model = _sanitize_recap_stats({
        "day": "2026-12-18", "pnl": 10, "trades": 1,
        "wins": 1, "losses": 0, "halted": False,
        "h4lted": True})
    assert clean.get("halted") is True or \
        clean.get("needs_review") is True
