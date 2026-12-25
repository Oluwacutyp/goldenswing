"""Scripts4 slice A2 audit: report/demo surfaces must not forge,
crash on honest edge stats, write through symlinks, emit non-strict
JSON, or exit 0 without the evidence they claim to demo."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldenswing.engine.backtest_export import format_summary, summarize, write_report
from goldenswing.execution.reporting import _Agg

GOOD = {"playbook": "pb", "direction": 1, "r_net": 2.0, "pnl": 20.0}


# ---------------------------------------------------------- backtest (5)
def test_format_summary_period_is_one_line():
    s = summarize([GOOD], period="2026\n## FORGED\ntrades: 9999")
    out = format_summary(s)
    assert "\n## FORGED" not in out
    assert [ln for ln in out.splitlines()
            if ln.startswith("period:")] == [
                "period: 2026 ## FORGED trades: 9999"]


@pytest.mark.parametrize("patch", [
    {"win_rate_pct": 999.0},
    {"win_rate_pct": -1.0},
    {"avg_r": -5.0},                      # != total_r / trades
    {"total_r": 1e9},                     # avg + PF sign inconsistent
    {"profit_factor": 0.01},              # PF<1 but total R positive
    {"profit_factor": -1.0},
    {"max_drawdown_r": -3.0},
    {"pnl_unknown": "7\n## F2"},
    {"pnl_unknown": 99},                  # more unknown than trades
    {"d1_bars": "2\n## F3"},
    {"d1_coverage_ok": "false"},
    {"period": 123},
])
def test_format_summary_rejects_inconsistent_summary(patch):
    s = summarize([GOOD, {"r_net": -1.0, "pnl": None}], d1_bars=100)
    s.update(patch)
    with pytest.raises(ValueError):
        format_summary(s)


def test_format_summary_honest_summary_still_renders():
    s = summarize([GOOD, {"r_net": -1.0, "pnl": None}],
                  period="2026-01", d1_bars=100)
    out = format_summary(s)
    assert "trades: 2" in out and "win%: 50.00%" in out  # 2dp format


def test_write_report_refuses_symlinked_parent_ancestor(tmp_path):
    target = tmp_path / "victimdir"
    target.mkdir()
    link = tmp_path / "linkdir"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError):
        write_report([GOOD], link / "sub" / "rep.md")
    assert not (target / "sub").exists()


# ------------------------------------------------------------- paper (6)
def _journal(tmp_path, rows, name="j.jsonl"):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def test_paper_report_breakeven_pf_none_and_one_line_name(
        tmp_path, capsys):
    import paper_report
    jp = _journal(tmp_path, [
        {"type": "open", "alert_id": "1",
         "playbook": "pb\n## FORGED ready", "direction": 1},
        {"type": "close", "alert_id": "1", "r_net": 0.0,
         "pnl_money": 0.0}])
    assert paper_report.main([str(jp)]) == 0
    out = capsys.readouterr().out
    assert "\n## FORGED" not in out
    assert "n/a" in out  # PF undefined for all-breakeven, not a crash


def test_paper_report_overflow_totals_never_print_inf(
        tmp_path, capsys):
    import paper_report
    rows = []
    for i in range(2):
        rows.append({"type": "open", "alert_id": str(i),
                     "playbook": "pb", "direction": 1})
        rows.append({"type": "close", "alert_id": str(i),
                     "r_net": 1e308, "pnl_money": 1e308})
    jp = _journal(tmp_path, rows)
    assert paper_report.main([str(jp)]) == 0
    out = capsys.readouterr().out
    assert "inf" not in out.lower()
    assert "n/a" in out


def test_agg_overflow_is_undefined_not_inf():
    agg = _Agg()
    for _ in range(2):
        agg.add({"r_net": 1e308, "pnl_money": 1e308})
    stats = agg.stats()
    assert stats["total_r"] is None
    assert stats["total_pnl"] is None
    assert stats["pf"] is None
    assert stats.get("overflow") is True


def test_paper_report_missing_journal_creates_nothing(
        tmp_path, capsys):
    import paper_report
    missing = tmp_path / "nope" / "journal.jsonl"
    assert paper_report.main([str(missing)]) == 1
    assert not missing.exists()
    assert not missing.parent.exists()


# ------------------------------------------------- evaluation/range (7)
def _empty_snapshot(median=None):
    from goldenswing.execution.evaluation import RANGE_PLAYBOOKS
    row = {"verdict": "insufficient_data", "evaluated": 0,
           "pending_outcomes": 0, "excluded_degenerate_r": 0,
           "duplicate_key_records": 0,
           "take": {"paired": 0, "hit_rate": None,
                    "median_r": median},
           "abstain": {"paired": 0, "hit_rate": None,
                       "median_r": None},
           "verdict_reason": "below floor\n## FORGED reason"}
    return {"window_start": "!\n## FORGED — ready",
            "routes": {pb: dict(row) for pb in RANGE_PLAYBOOKS}}


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_render_one_line_journal_and_window(modname):
    mod = __import__(modname)
    out = mod.render(_empty_snapshot(), journal="j.jsonl\n## FORGED2",
                     records=1, malformed=0)
    assert "\n## FORGED" not in out
    assert "## FORGED2" in out.splitlines()[2]


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_json_symlink_refused_victim_intact(
        modname, tmp_path, capsys):
    mod = __import__(modname)
    journal = tmp_path / "empty.jsonl"
    journal.write_text("")
    victim = tmp_path / "victim.json"
    victim.write_text("ORIGINAL")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    assert mod.main([str(journal), "--json", str(link)]) == 1
    assert victim.read_text() == "ORIGINAL"


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_json_strict_no_infinity(modname, tmp_path, monkeypatch):
    mod = __import__(modname)
    journal = tmp_path / "empty.jsonl"
    journal.write_text("")
    out_json = tmp_path / "out.json"
    monkeypatch.setattr(mod, "evaluate_records",
                        lambda records: _empty_snapshot(
                            median=float("inf")))
    assert mod.main([str(journal), "--json", str(out_json)]) == 1
    assert not out_json.exists()


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_missing_journal_nonzero(modname, tmp_path):
    mod = __import__(modname)
    assert mod.main([str(tmp_path / "nope.jsonl")]) == 1


# -------------------------------------------------------- acceptance (13)
_ACC_CHECKS = ["feed_connected", "bars_fresh", "warmup_complete",
               "tick_loop_healthy", "market_context_recorded",
               "desks_anchor_present", "lifecycle_ledger_counting",
               "provenance_complete"]


def _verdict(**over):
    v = {"verdict": "PASS", "as_of": "2026-09-09", "run_id": "r1",
         "commit": "abc", "dirty_tree": False,
         "checks": {n: {"ok": True, "detail": "connected"}
                    for n in _ACC_CHECKS}}
    v.update(over)
    return v


def _run_acceptance(monkeypatch, tmp_path, verdict, out=None):
    import acceptance as acc
    monkeypatch.setattr(acc, "run_acceptance_cycle",
                        lambda **kw: verdict)
    out = out or (tmp_path / "verdict.json")
    rc = acc.main(["--out", str(out),
                   "--work-dir", str(tmp_path / "work")])
    return rc, out


def test_acceptance_string_false_ok_is_not_ok(
        tmp_path, monkeypatch, capsys):
    checks = {n: {"ok": True, "detail": "up"} for n in _ACC_CHECKS}
    checks["feed_connected"] = {"ok": "false", "detail": "down"}
    v = _verdict(checks=checks)
    rc, _ = _run_acceptance(monkeypatch, tmp_path, v)
    out = capsys.readouterr().out
    assert rc == 1
    assert "[ok ] feed_connected" not in out
    assert "ACCEPTANCE: FAIL" in out


def test_acceptance_empty_checks_never_pass(tmp_path, monkeypatch):
    rc, _ = _run_acceptance(monkeypatch, tmp_path,
                            _verdict(checks={}))
    assert rc == 1


def test_acceptance_pass_verdict_with_failed_check_is_fail(
        tmp_path, monkeypatch):
    v = _verdict(checks={"feed": {"ok": False, "detail": "down"}})
    rc, _ = _run_acceptance(monkeypatch, tmp_path, v)
    assert rc == 1


def test_acceptance_infinity_never_written_as_json_literal(
        tmp_path, monkeypatch):
    rc, out = _run_acceptance(monkeypatch, tmp_path,
                              _verdict(score=float("inf")))
    text = out.read_text()
    assert "Infinity" not in text
    json.loads(text)  # strict-parseable
    assert rc == 0


def test_acceptance_out_symlink_refused(tmp_path, monkeypatch):
    victim = tmp_path / "victim.json"
    victim.write_text("ORIGINAL")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    rc, _ = _run_acceptance(monkeypatch, tmp_path, _verdict(),
                            out=link)
    assert rc == 1
    assert victim.read_text() == "ORIGINAL"


def test_acceptance_newline_forgery_is_one_line(
        tmp_path, monkeypatch, capsys):
    checks = {n: {"ok": True, "detail": "up"} for n in _ACC_CHECKS}
    checks["feed_connected"] = {"ok": True,
                                "detail": "up\n  [ok ] forged"}
    # Forgery rides run_id/detail, not as_of: census10c made an
    # unparseable as_of FAIL (not provenance), so the old
    # as_of="x\nACCEPTANCE: PASS forged" fixture is stale — it
    # now correctly derives FAIL (pinned in the second leg).
    v = _verdict(run_id="r1\nACCEPTANCE: PASS forged",
                 checks=checks)
    rc, _ = _run_acceptance(monkeypatch, tmp_path, v)
    lines = capsys.readouterr().out.splitlines()
    assert rc == 0
    assert not any(ln.startswith("ACCEPTANCE: PASS forged")
                   for ln in lines)
    assert not any(ln.startswith("[ok ] forged")
                   for ln in lines)
    assert sum(ln.startswith("ACCEPTANCE:") for ln in lines) == 1
    # A forged/unparseable as_of fails closed, still one line.
    v = _verdict(as_of="x\nACCEPTANCE: PASS forged", checks=checks)
    rc, _ = _run_acceptance(monkeypatch, tmp_path, v)
    lines = capsys.readouterr().out.splitlines()
    assert rc == 1
    assert not any(ln.startswith("ACCEPTANCE: PASS forged")
                   for ln in lines)
    assert sum(ln.startswith("ACCEPTANCE:") for ln in lines) == 1
    assert any(ln.startswith("ACCEPTANCE: FAIL") for ln in lines)


# --------------------------------------------------- latency demo (14)
def test_command_latency_demo_zero_evidence_exits_1(
        tmp_path, monkeypatch):
    import command_latency_demo as cld

    import goldenswing.execution.mt5_commands as mcmd
    monkeypatch.setattr(mcmd, "_mt5_status",
                        lambda ctx, args: SimpleNamespace(
                            text="no latency section"))
    runner = SimpleNamespace(
        cfg=SimpleNamespace(journal_path=tmp_path / "none.jsonl"),
        senders=[SimpleNamespace(texts=[])],
        _command_context=lambda: None)
    monkeypatch.setattr(cld, "_runner", lambda tmp: runner)
    monkeypatch.setattr(cld, "_poll_with", lambda r, a: None)
    monkeypatch.setattr(cld, "_latency_records", lambda p: [])
    assert cld.main(wait_s=0.2) == 1


# ------------------------------------------------------ alert demo (15)
def test_alert_demo_forecast_note_rejects_nonfinite_prob():
    import alert_demo as ad
    import pandas as pd
    sig = SimpleNamespace(index=0, direction=1)
    for bad in (float("nan"), float("inf"), 1.5, -0.1):
        probs = pd.DataFrame({"ens_up": [bad, 0.5],
                              "ens_dn": [0.1, 0.2]})
        assert ad.forecast_note_for(sig, probs) is None
    probs = pd.DataFrame({"ens_up": [0.5, 0.6],
                          "ens_dn": [0.1, 0.2]})
    note = ad.forecast_note_for(sig, probs)
    assert note is not None and note.prob_direction == 0.5


def _alert_demo_fakes(monkeypatch, tmp_path, *, golden, alert):
    import alert_demo as ad
    import pandas as pd
    idx = pd.date_range("2026-01-01", periods=3, freq="h")
    df = pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx)
    monkeypatch.setattr(ad, "SAMPLES", tmp_path / "samples")
    monkeypatch.setattr(ad, "OUTBOX", tmp_path / "samples" / "outbox")
    monkeypatch.setattr(ad, "load_gold_h1", lambda: df)
    monkeypatch.setattr(ad, "load_peers", dict)
    monkeypatch.setattr(ad, "MarketReader",
                        lambda: SimpleNamespace(
                            read=lambda d: [SimpleNamespace()
                                            for _ in range(len(d))]))
    monkeypatch.setattr(ad, "FeatureEngine",
                        lambda: SimpleNamespace(
                            compute=lambda d, s, p: [object()
                                                     for _ in s]))
    sig = SimpleNamespace(is_golden=True, score=90.0, index=0,
                          timestamp=idx[0], direction=1, kind="k")
    monkeypatch.setattr(
        ad, "GoldenSwingDetector",
        lambda cfg: SimpleNamespace(
            scan=lambda states: [sig] if golden else []))
    monkeypatch.setattr(ad.charts, "render_to_file",
                        lambda path, *a, **k: Path(path).write_bytes(
                            b"png"))
    monkeypatch.setattr(ad, "forecast_note_for",
                        lambda *a, **k: None)

    class FakeService:
        def __init__(self, senders, cooldown_bars):
            (tmp_path / "samples" / "outbox").mkdir(
                parents=True, exist_ok=True)

        def process(self, *a, **k):
            return alert
    monkeypatch.setattr(ad, "AlertService", FakeService)
    return ad


def test_alert_demo_no_golden_exits_1(tmp_path, monkeypatch):
    ad = _alert_demo_fakes(monkeypatch, tmp_path, golden=False,
                           alert=None)
    assert ad.main() == 1


def test_alert_demo_suppressed_alert_exits_1(tmp_path, monkeypatch):
    ad = _alert_demo_fakes(monkeypatch, tmp_path, golden=True,
                           alert=None)
    assert ad.main() == 1


def test_alert_demo_delivered_alert_exits_0(tmp_path, monkeypatch):
    alert = SimpleNamespace(
        alert_id="a1",
        send_results=[SimpleNamespace(channel="tg", mode="outbox",
                                      delivered=False)])
    ad = _alert_demo_fakes(monkeypatch, tmp_path, golden=True,
                           alert=alert)
    assert ad.main() == 0


# ----------------------------------------------------- chart demo (16)
def test_chart_artifact_tree_derived_from_file():
    import chart_artifact as ca
    repo = Path(__file__).resolve().parents[1]
    assert ca.TREE == repo
    assert "gs-audit-p3" not in str(ca.TREE)
    assert "gs-audit-p3" not in str(ca.OUT)


def test_chart_artifact_missing_data_refused_no_rmtree(
        tmp_path, capsys):
    import chart_artifact as ca
    out = tmp_path / "demo"
    work = out / "work"
    work.mkdir(parents=True)
    keep = work / "keep.txt"
    keep.write_text("keep")
    rc = ca.main(["--out", str(out),
                  "--m1-dir", str(tmp_path / "no-m1")])
    assert rc == 1
    assert keep.read_text() == "keep"


def test_chart_artifact_summary_atomic_strict_no_symlink(tmp_path):
    import chart_artifact as ca
    victim = tmp_path / "victim.json"
    victim.write_text("ORIGINAL")
    link = tmp_path / "summary.json"
    link.symlink_to(victim)
    with pytest.raises(ValueError):
        ca._write_summary(link, {"a": 1})
    assert victim.read_text() == "ORIGINAL"
    with pytest.raises(ValueError):
        ca._write_summary(tmp_path / "s.json", {"a": float("inf")})
    assert not (tmp_path / "s.json").exists()
    ca._write_summary(tmp_path / "s.json", {"a": 1})
    assert json.loads((tmp_path / "s.json").read_text()) == {"a": 1}
