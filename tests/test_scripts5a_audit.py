"""Scripts5 slice A audit: export/report/tools CLIs fail closed.

Degenerate argv, empty/corrupt inputs, zero-sample verdicts,
symlink/FIFO write-through, path aliasing, label injection and
lying exit codes must never fabricate PASS/success/0.0.
Destructive probes use tmp_path scratch only.
"""
from __future__ import annotations

import json
import math
import os
import signal
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

NAN = float("nan")
INF = float("inf")
HUGE = 10 ** 400


class _Hang(Exception):
    pass


@contextmanager
def _alarm(seconds=3):
    def handler(signum, frame):
        raise _Hang("blocked (FIFO/hang probe)")
    old = signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def _journal(tmp_path, rows, name="j.jsonl"):
    p = tmp_path / name
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return p


# ------------------------------------------------------- compact_journal
def test_compact_future_cutoff_and_conflicting_flags_refused(tmp_path):
    import compact_journal as cj
    src = _journal(tmp_path, [{"type": "open", "ts": "2026-01-01"}])
    dst = tmp_path / "out.jsonl"
    assert cj.main([str(src), str(dst), "--cutoff", "9999-12-31"]) == 2
    assert not dst.exists()
    assert cj.main([str(src), str(dst), "--cutoff", "2020-01-01",
                    "--keep-days", "3"]) == 2
    assert not dst.exists()


def test_compact_blank_only_source_is_not_success(tmp_path):
    import compact_journal as cj
    src = tmp_path / "src.jsonl"
    src.write_bytes(b"\n\n  \n")
    dst = tmp_path / "out.jsonl"
    assert cj.main([str(src), str(dst)]) == 2
    assert not dst.exists()


def test_compact_invalid_time_bulky_record_kept_and_dst_private(tmp_path):
    import compact_journal as cj
    rows = [
        {"type": "book_judgment", "ts": "2020-01-01T99:99:99"},
        {"type": "book_judgment", "ts": "2020-01-01garbage"},
        {"type": "book_judgment", "ts": "2020-01-01T00:00:00Z"},
        {"type": "open", "ts": "2020-01-01T00:00:00Z"},
    ]
    src = _journal(tmp_path, rows)
    dst = tmp_path / "out.jsonl"
    assert cj.main([str(src), str(dst), "--cutoff", "2021-01-01"]) == 0
    kept = [json.loads(x) for x in dst.read_text().splitlines()]
    # Only the strictly-dated bulky row dropped, replaced
    # in-position by a compaction_pad (journal7c always-pad:
    # seq derives from line count).
    assert [r["type"] for r in kept] == [
        "book_judgment", "book_judgment",
        "compaction_pad", "open"]
    assert kept[2]["dropped_type"] == "book_judgment"
    assert os.stat(dst).st_mode & 0o077 == 0


# -------------------------------------------------------- chart_artifact
def test_chart_prepare_work_symlinked_ancestor_and_file_refused(tmp_path):
    import chart_artifact as ca
    victim = tmp_path / "victim"
    (victim / "work").mkdir(parents=True)
    (victim / "work" / ".gs-chart-artifact-demo").write_text("x")
    (victim / "work" / "keep.txt").write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(victim, target_is_directory=True)
    with pytest.raises(ValueError):
        ca._prepare_work(link / "sub")
    assert (victim / "work" / "keep.txt").read_text() == "keep"
    out = tmp_path / "demo"
    out.mkdir()
    (out / "work").write_text("a file, not a dir")
    with pytest.raises(ValueError):
        ca._prepare_work(out)
    with pytest.raises(SystemExit) as exc:
        ca.main(["--out", "", "--m1-dir", str(tmp_path)])
    assert exc.value.code == 2


# ------------------------------------------- evaluation / range reports
@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_zero_sample_is_inconclusive_rc3(modname, tmp_path, capsys):
    mod = __import__(modname)
    journal = tmp_path / "empty.jsonl"
    journal.write_text("")
    assert mod.main([str(journal)]) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_fifo_journal_does_not_hang(modname, tmp_path):
    mod = __import__(modname)
    fifo = tmp_path / "j.jsonl"
    os.mkfifo(fifo)
    with _alarm():
        assert mod.main([str(fifo)]) == 1


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_json_must_not_overwrite_journal(modname, tmp_path):
    mod = __import__(modname)
    journal = _journal(tmp_path, [{"type": "note"}])
    before = journal.read_text()
    assert mod.main([str(journal), "--json", str(journal)]) == 1
    assert journal.read_text() == before


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_stream_strict_json(modname, tmp_path):
    mod = __import__(modname)
    p = tmp_path / "j.jsonl"
    p.write_text(
        '{"type": "a", "type": "b"}\n'          # duplicate keys
        '{"x": NaN}\n'                          # non-strict constant
        '{"x": ' + "9" * 5000 + '}\n'           # absurd int
        '{"x": ' + "[" * 500 + "]" * 500 + '}\n'  # deep nesting
        '{"type": "ok"}\n')
    records, malformed = mod._read_journal_stream(p)
    assert records == [{"type": "ok"}]
    assert malformed == 4


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_render_forged_ready_below_floor_downgraded(modname):
    mod = __import__(modname)
    from goldenswing.execution.evaluation import RANGE_PLAYBOOKS
    row = {"verdict": "ready", "evaluated": 1, "pending_outcomes": 0,
           "excluded_degenerate_r": 0, "duplicate_key_records": 0,
           "take": {"paired": 0, "hit_rate": None, "median_r": None},
           "abstain": {"paired": 0, "hit_rate": None, "median_r": None},
           "verdict_reason": "trust me"}
    snap = {"window_start": "2026-01-01",
            "routes": {pb: dict(row) for pb in RANGE_PLAYBOOKS}}
    out = mod.render(snap, journal="j", records=1, malformed=0)
    assert "— ready" not in out
    assert "unknown" in out


# ------------------------------------------------------------ paper_report
def test_paper_report_extra_and_blank_args_refused(tmp_path):
    import paper_report as pr
    journal = _journal(tmp_path, [{"type": "note"}])
    with pytest.raises(SystemExit) as exc:
        pr.main([str(journal), "junk"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        pr.main([""])
    assert exc.value.code == 2


# --------------------------------------------------------------- acceptance
_FULL_CHECKS = ["feed_connected", "bars_fresh", "warmup_complete",
                "tick_loop_healthy", "market_context_recorded",
                "desks_anchor_present", "lifecycle_ledger_counting",
                "provenance_complete"]


def _full_verdict(**over):
    v = {"verdict": "PASS", "as_of": "2026-09-09", "run_id": "r1",
         "commit": "abc", "dirty_tree": False,
         "checks": {n: {"ok": True, "detail": "ok"}
                    for n in _FULL_CHECKS}}
    v.update(over)
    return v


def _run_acc(monkeypatch, tmp_path, verdict, extra=()):
    import acceptance as acc
    if isinstance(verdict, Exception):
        def boom(**kw):
            raise verdict
        monkeypatch.setattr(acc, "run_acceptance_cycle", boom)
    else:
        monkeypatch.setattr(acc, "run_acceptance_cycle",
                            lambda **kw: verdict)
    out = tmp_path / "verdict.json"
    rc = acc.main(["--out", str(out), "--work-dir",
                   str(tmp_path / "work"), *extra])
    return rc, out


def test_acceptance_missing_required_checks_never_pass(
        tmp_path, monkeypatch):
    v = _full_verdict(checks={"feed_connected":
                              {"ok": True, "detail": "up"}})
    rc, out = _run_acc(monkeypatch, tmp_path, v)
    assert rc == 1
    assert json.loads(out.read_text())["verdict"] == "FAIL"


def test_acceptance_full_checks_pass_and_secrets_redacted(
        tmp_path, monkeypatch):
    # Census11c identity gate: a nested extra field beside the
    # canonical verdict is a second identity -- FAIL, never a
    # PASS with the secret merely redacted.  The record still
    # never carries the secret value.
    secret = "SECRET" + "-VALUE-456"
    v = _full_verdict(telegram_token="SECRET" + "-VALUE-123",
                      nested={"api_key": secret})
    rc, out = _run_acc(monkeypatch, tmp_path, v)
    assert rc == 1
    text = out.read_text()
    assert json.loads(text)["verdict"] == "FAIL"
    assert secret not in text
    # The honest full-checks verdict still PASSes, and a
    # secret-shaped value inside a check detail is redacted
    # from the record rather than leaked or failing the run.
    v = _full_verdict()
    v["checks"]["feed_connected"] = {
        "ok": True, "detail": f"ok token={secret}"}
    rc, out = _run_acc(monkeypatch, tmp_path, v)
    assert rc == 0
    text = out.read_text()
    assert json.loads(text)["verdict"] == "PASS"
    assert secret not in text


def test_acceptance_cycle_crash_writes_fail_record(tmp_path, monkeypatch):
    rc, out = _run_acc(monkeypatch, tmp_path, RuntimeError("boom"))
    assert rc == 1
    assert json.loads(out.read_text())["verdict"] == "FAIL"


def test_acceptance_symlinked_work_dir_and_blank_args_refused(
        tmp_path, monkeypatch):
    import acceptance as acc
    called = []
    monkeypatch.setattr(acc, "run_acceptance_cycle",
                        lambda **kw: called.append(kw) or _full_verdict())
    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "worklink"
    link.symlink_to(victim, target_is_directory=True)
    assert acc.main(["--work-dir", str(link),
                     "--out", str(tmp_path / "v.json")]) == 2
    with pytest.raises(SystemExit) as exc:
        acc.main(["--work-dir", ""])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        acc.main(["--m1-dir", ""])
    assert exc.value.code == 2
    assert called == []


# ------------------------------------------------------------ anchor/risk
@pytest.mark.parametrize("modname", ["anchor_autopsy", "risk_calibration",
                                     "alert_demo", "risk_sizing_sim"])
def test_no_arg_demos_refuse_junk_argv(modname):
    mod = __import__(modname)
    if modname == "risk_sizing_sim":
        # rc contract (size9c): junk argv is return code 2,
        # never a SystemExit escaping main(); __main__ wraps it.
        assert mod.main(["--bogus-junk"]) == 2
        return
    with pytest.raises(SystemExit) as exc:
        mod.main(["--bogus-junk"])
    assert exc.value.code == 2


def test_anchor_helpers_huge_int_and_empty_means():
    import anchor_autopsy as aa
    assert aa._fin(HUGE) is None
    clean, nonfinite, censored = aa._finite_rs([HUGE, 1.0, None])
    assert clean == [1.0] and nonfinite == 1 and censored == 1
    assert "nan" not in aa._avg([]).lower()
    assert aa._cell("a|b\n## FORGED") == "a\\|b ## FORGED"


def test_anchor_zero_book_inconclusive_out_untouched(
        tmp_path, monkeypatch):
    import anchor_autopsy as aa
    idx = pd.date_range("2026-01-01", periods=10, freq="h", tz="UTC")
    df = pd.DataFrame({"open": [1.0] * 10, "high": [1.0] * 10,
                       "low": [1.0] * 10, "close": [1.0] * 10}, index=idx)
    monkeypatch.setattr(aa, "load_gold_h1", lambda: df)
    monkeypatch.setattr(aa, "load_peers", dict)
    monkeypatch.setattr(aa, "read_and_featurize", lambda d, p: [])
    out = tmp_path / "ANCHOR.md"
    out.write_text("PREVIOUS")
    monkeypatch.setattr(aa, "OUT", out)
    assert aa.main([]) == 3
    assert out.read_text() == "PREVIOUS"


def test_risk_calibration_zero_book_no_recommendation(
        tmp_path, monkeypatch, capsys):
    import risk_calibration as rc_mod
    idx = pd.date_range("2026-01-01", periods=10, freq="h", tz="UTC")
    df = pd.DataFrame({"open": [1.0] * 10, "high": [1.0] * 10,
                       "low": [1.0] * 10, "close": [1.0] * 10}, index=idx)
    monkeypatch.setattr(rc_mod, "load_gold_h1", lambda: df)
    monkeypatch.setattr(rc_mod, "load_peers", dict)
    monkeypatch.setattr(rc_mod, "read_and_featurize", lambda d, p: [])
    assert rc_mod.main([]) == 3
    assert "Recommended" not in capsys.readouterr().out


# --------------------------------------------------------------- risk_reset
def _risk_state(tmp_path, halted=True):
    from goldenswing.execution.risk import RiskConfig, RiskGuards
    state = tmp_path / "state.json"
    guards = RiskGuards(state, RiskConfig())
    if halted:
        guards._state.update(halted=True, halt_reason="test halt",
                             halt_causes=["consecutive_losses"])
    guards._save()
    return state


def test_risk_reset_path_aliasing_refused(tmp_path):
    import risk_reset as rr
    state = _risk_state(tmp_path)
    before = state.read_text()
    # journal == state would append a note into the state file
    assert rr.main(["--reason", "x", "--state", str(state),
                    "--journal", str(state)]) == 2
    # kill path == state would unlink the state file
    assert rr.main(["--reason", "x", "--state", str(state),
                    "--journal", str(tmp_path / "j.jsonl"),
                    "--kill-switch", "--kill-path", str(state)]) == 2
    assert state.read_text() == before
    assert json.loads(before)["halted"] is True


def test_risk_reset_symlink_state_and_fifo_journal_refused(tmp_path):
    import risk_reset as rr
    state = _risk_state(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(state)
    assert rr.main(["--reason", "x", "--state", str(link),
                    "--journal", str(tmp_path / "j.jsonl")]) == 2
    fifo = tmp_path / "j.jsonl"
    os.mkfifo(fifo)
    with _alarm():
        assert rr.main(["--reason", "x", "--state", str(state),
                        "--journal", str(fifo)]) == 2
    assert json.loads(state.read_text())["halted"] is True


def test_risk_reset_reason_capped_and_dangling_kill_removed(tmp_path):
    import risk_reset as rr
    state = _risk_state(tmp_path, halted=False)
    journal = tmp_path / "j.jsonl"
    assert rr.main(["--reason", "x" * 5000, "--state", str(state),
                    "--journal", str(journal)]) == 2
    kill = tmp_path / "KILL"
    kill.symlink_to(tmp_path / "gone")
    assert rr.main(["--reason", "clear", "--state", str(state),
                    "--journal", str(journal), "--kill-switch",
                    "--kill-path", str(kill)]) == 0
    assert not os.path.lexists(kill)


def test_risk_reset_composed_halt_cleared_and_journaled(tmp_path):
    import risk_reset as rr
    state = _risk_state(tmp_path)
    journal = tmp_path / "j.jsonl"
    assert rr.main(["--reason", "regime intact", "--state", str(state),
                    "--journal", str(journal)]) == 0
    assert json.loads(state.read_text())["halted"] is False
    note = json.loads(journal.read_text().splitlines()[-1])
    assert "regime intact" in note["text"]


# ---------------------------------------------------------- risk_sizing_sim
def test_sizing_stream_degenerate_csv_refused(tmp_path):
    import risk_sizing_sim as rs
    bad = tmp_path / "bad.csv"
    bad.write_text("time,open,high,low,close\n"
                   "2026-01-01,1,1,1,nan\n")
    with pytest.raises(ValueError):
        rs.r_stream(bad)
    empty = tmp_path / "empty.csv"
    empty.write_text("time,open,high,low,close\n")
    with pytest.raises(ValueError):
        rs.r_stream(empty)
    assert rs._fin(HUGE) is None
    with pytest.raises(ValueError):
        rs.frac("flat_nan", [], 1000, 1000, 0)
    with pytest.raises(ValueError):
        rs.frac("flat_ 1", [], 1000, 1000, 0)


def test_sizing_main_missing_export_rc2(tmp_path):
    import risk_sizing_sim as rs
    assert rs.main(["--export", str(tmp_path / "nope.csv")]) == 2


# ------------------------------------------------------- command_latency
def test_latency_wait_junk_never_hangs():
    import command_latency_demo as cld
    with _alarm():
        assert cld._wait_for(lambda: False, NAN) is False
        assert cld._wait_for(lambda: False, INF) is False
    assert cld.main(wait_s=NAN) == 2
    assert cld.main(wait_s=-1) == 2
    assert cld.main(wait_s=10 ** 9) == 2


def test_latency_records_junk_and_huge_latency_skipped(tmp_path):
    import command_latency_demo as cld
    p = tmp_path / "j.jsonl"
    p.write_text('[1,2]\n{"type":"command_latency","command":"/status",'
                 '"outcome":"answered","latency_s":1e308}\n')
    recs = cld._latency_records(p)
    assert cld._record_for(recs, "/status", "answered") is None


def test_latency_existing_p6demo_command_restored(tmp_path, monkeypatch):
    import command_latency_demo as cld

    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    sentinel = ("pre-existing", lambda ctx, args: None)
    monkeypatch.setitem(MT5_COMMANDS, "/p6demo", sentinel)
    runner = NS(cfg=NS(journal_path=tmp_path / "none.jsonl"),
                senders=[NS(texts=[])],
                _command_context=lambda: None,
                _command_router=None)
    monkeypatch.setattr(cld, "_runner", lambda tmp: runner)
    monkeypatch.setattr(cld, "_poll_with", lambda r, a: None)
    monkeypatch.setattr(cld, "_latency_records", lambda p: [])
    import goldenswing.execution.mt5_commands as mcmd
    monkeypatch.setattr(mcmd, "_mt5_status",
                        lambda ctx, args: NS(text="commands: x"))
    assert cld.main(wait_s=0.05) == 1
    assert MT5_COMMANDS["/p6demo"] is sentinel


# --------------------------------------------------------------- alert_demo
def test_alert_forecast_note_junk_direction_and_bool_prob():
    import alert_demo as ad
    probs = pd.DataFrame({"ens_up": [True, 0.5], "ens_dn": [0.1, 0.2]})
    assert ad.forecast_note_for(NS(index=0, direction=1), probs) is None
    probs = pd.DataFrame({"ens_up": [0.5, 0.6], "ens_dn": [0.1, 0.2]})
    assert ad.forecast_note_for(NS(index=0, direction=0), probs) is None
    assert ad.forecast_note_for(NS(index=0, direction=True), probs) is None


def test_alert_demo_import_does_not_strip_env(monkeypatch):
    # Importing the module must not mutate the process environment;
    # stripping happens inside main() for the demo run only.
    import importlib

    import alert_demo as ad
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "tok-keep")
    importlib.reload(ad)
    assert os.environ.get("GS_TELEGRAM_BOT_TOKEN") == "tok-keep"


def test_alert_demo_symlinked_samples_refused(tmp_path, monkeypatch):
    import alert_demo as ad
    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "samples"
    link.symlink_to(victim, target_is_directory=True)
    monkeypatch.setattr(ad, "SAMPLES", link)
    monkeypatch.setattr(ad, "OUTBOX", link / "outbox")
    assert ad.main([]) == 1
    assert list(victim.iterdir()) == []


# ------------------------------------------------------------ vertical_slice
def test_vertical_blank_and_missing_dirs_refused(tmp_path):
    import vertical_slice as vs
    assert vs.main(["--out-dir", ""]) == 2
    assert vs.main(["--m1-dir", ""]) == 2
    assert vs.main(["--m1-dir", str(tmp_path / "nope")]) == 2
    assert vs.main(["--as-of", "now"]) == 2
    assert vs.main(["--as-of", "2026"]) == 2
    out_file = tmp_path / "file"
    out_file.write_text("x")
    assert vs.main(["--out-dir", str(out_file)]) == 2


def test_vertical_future_frame_is_lookahead_refused(tmp_path, monkeypatch):
    import vertical_slice as vs
    idx = pd.date_range("2026-09-17", periods=3, freq="h", tz="UTC")
    frame = pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx)
    monkeypatch.setattr(vs, "load_frames", lambda as_of, m1_dir=None:
                        {"H1": frame})
    rc = vs.main(["--as-of", "2026-09-16T08:15:00Z",
                  "--out-dir", str(tmp_path / "bundle")])
    assert rc == 1
    assert not (tmp_path / "bundle").exists()


def test_vertical_incomplete_playbooks_not_success(tmp_path, monkeypatch):
    import vertical_slice as vs
    idx = pd.date_range("2026-09-16", periods=3, freq="h", tz="UTC")
    frame = pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx)
    monkeypatch.setattr(vs, "load_frames", lambda as_of, m1_dir=None:
                        {"H1": frame})
    monkeypatch.setattr(vs, "evaluate_all",
                        lambda frames, states, as_of: {})
    monkeypatch.setattr(vs, "migration_status",
                        lambda results: {"evaluated": [],
                                         "no_signal": [],
                                         "n_remaining": 0})
    import goldenswing.intelligence.timeframe as tf_mod
    monkeypatch.setattr(tf_mod, "get_timeframe_snapshot",
                        lambda *a: NS())
    # vertical_slice imports get_timeframe_snapshot inside main from
    # the module, so patching the module attribute is the seam.
    rc = vs.main(["--as-of", "2026-09-16T08:15:00Z",
                  "--out-dir", str(tmp_path / "bundle")])
    assert rc == 1


# --------------------------------------------------- research_harness_proof
def test_research_proof_zero_population_inconclusive(tmp_path, monkeypatch):
    import research_harness_proof as rhp
    idx = pd.date_range("2026-01-01", periods=1500, freq="15min",
                        tz="UTC")
    m15 = pd.DataFrame(
        {"open": [100.0] * 1500, "high": [101.0] * 1500,
         "low": [99.0] * 1500, "close": [100.0] * 1500,
         "spread_usd": [0.24] * 1500}, index=idx)
    h4 = m15.iloc[::8].copy()
    monkeypatch.setattr(rhp, "load_mt5_export",
                        lambda d, tf: m15 if tf == "M15" else h4)
    monkeypatch.setattr(rhp, "samples_from_candidates",
                        lambda cands, frame: ([], 0))
    export = tmp_path / "export"
    export.mkdir()
    assert rhp.main([str(export)]) == 3


def test_research_proof_nan_spread_refused(tmp_path, monkeypatch):
    import research_harness_proof as rhp
    idx = pd.date_range("2026-01-01", periods=1500, freq="15min",
                        tz="UTC")
    m15 = pd.DataFrame(
        {"open": [100.0] * 1500, "high": [101.0] * 1500,
         "low": [99.0] * 1500, "close": [100.0] * 1500,
         "spread_usd": [NAN] * 1500}, index=idx)
    monkeypatch.setattr(rhp, "load_mt5_export",
                        lambda d, tf: m15)
    export = tmp_path / "export"
    export.mkdir()
    assert rhp.main([str(export)]) == 3


# ---------------------------------------------------- playbook_quality_audit
def test_playbook_audit_out_symlink_and_blank_refused(tmp_path, monkeypatch):
    import playbook_quality_audit as pqa
    victim = tmp_path / "victim.json"
    victim.write_text("ORIGINAL")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    with pytest.raises(ValueError):
        pqa._write_out(link, {"a": 1})
    assert victim.read_text() == "ORIGINAL"
    assert pqa.main(["--out", ""]) == 2


def test_playbook_audit_summ_overflow_and_huge():
    import playbook_quality_audit as pqa
    assert pqa._fin(HUGE) is None
    s = pqa._summ([1e308, 1e308])
    assert s["exp_r"] is None and s["total_r"] is None
    assert json.dumps(s, allow_nan=False)


def test_playbook_audit_all_errors_not_success(tmp_path, monkeypatch):
    import playbook_quality_audit as pqa
    idx = pd.date_range("2026-01-01", periods=100, freq="15min",
                        tz="UTC")
    frame = pd.DataFrame(
        {"time": idx, "open": [100.0] * 100, "high": [101.0] * 100,
         "low": [99.0] * 100, "close": [100.0] * 100}, index=idx)
    monkeypatch.setattr(pqa.obd, "load", lambda tf: frame.copy())
    spec = NS(name="boom_pb", playbook_class=lambda: (_ for _ in ()).throw(
        RuntimeError("ctor boom")), native_tf="M15", trigger_tf=None)
    monkeypatch.setattr(pqa, "PLAYBOOK_REGISTRY", [spec])
    monkeypatch.setattr(pqa.MarketReader, "read", lambda self, df: [])
    out = tmp_path / "out.json"
    assert pqa.main(["--out", str(out)]) == 1
    row = json.loads(out.read_text())["playbooks"]["boom_pb"]
    assert "error" in row


def test_playbook_audit_empty_registry_inconclusive(tmp_path, monkeypatch):
    import playbook_quality_audit as pqa
    idx = pd.date_range("2026-01-01", periods=100, freq="15min",
                        tz="UTC")
    frame = pd.DataFrame(
        {"time": idx, "open": [100.0] * 100, "high": [101.0] * 100,
         "low": [99.0] * 100, "close": [100.0] * 100}, index=idx)
    monkeypatch.setattr(pqa.obd, "load", lambda tf: frame.copy())
    monkeypatch.setattr(pqa, "PLAYBOOK_REGISTRY", [])
    monkeypatch.setattr(pqa.MarketReader, "read", lambda self, df: [])
    assert pqa.main([]) == 3


# ------------------------------------------------------- composed rehearsal
def test_composed_compact_then_evaluation_reads(tmp_path):
    import compact_journal as cj
    import evaluation_report as ev
    rows = [{"type": "book_judgment", "ts": "2020-01-01T00:00:00Z"},
            {"type": "note", "ts": "2026-01-01T00:00:00Z"}]
    src = _journal(tmp_path, rows)
    dst = tmp_path / "compact.jsonl"
    assert cj.main([str(src), str(dst), "--cutoff", "2021-01-01"]) == 0
    records, malformed = ev._read_journal_stream(dst)
    # Dropped bulky slot rides as a compaction_pad (journal7c
    # always-pad); evaluation reads it as a well-formed record.
    assert malformed == 0
    assert [r["type"] for r in records] == [
        "compaction_pad", "note"]
    assert math.isfinite(len(records))


def test_sizing_stream_valid_csv_bounded_r(tmp_path):
    import csv as _csv

    import risk_sizing_sim as rs
    path = tmp_path / "m15.csv"
    with open(path, "w", newline="") as fh:
        w = _csv.writer(fh)
        w.writerow(["time", "open", "high", "low", "close"])
        price = 4000.0
        for i in range(400):
            price += 1.5 if i % 3 else -1.0
            stamp = (f"2026-01-{(i // 96) + 1:02d}T"
                     f"{(i // 4) % 24:02d}:{(i % 4) * 15:02d}:00")
            w.writerow([stamp, price, price + 2.0,
                        price - 2.0, price])
    stream = rs.r_stream(path)
    assert len(stream) > 100
    assert all(-2.0 < r < 1.5 for r in stream)


def test_paper_report_composed_real_journal(tmp_path, capsys):
    import paper_report as pr
    rows = []
    for i in range(3):
        rows.append({"type": "open", "alert_id": str(i),
                     "playbook": "pb_x", "direction": 1,
                     "entry": 100.0, "stop": 99.0,
                     "ts": "2026-12-12T01:00:00+00:00"})
        rows.append({"type": "close", "alert_id": str(i),
                     "playbook": "pb_x", "direction": 1,
                     "r_net": 1.5, "pnl_money": 15.0,
                     "ts": "2026-12-12T02:00:00+00:00",
                     "reason": "tp", "exit": 101.5})
    journal = _journal(tmp_path, rows, name="paper.jsonl")
    assert pr.main([str(journal)]) == 0
    out = capsys.readouterr().out
    assert "pb_x" in out and "total closed paper trades: 3" in out
