"""Census round6 slice C — degenerate/fail-closed acceptance.

Acceptance is the baseline claim: a PASS (or an audit
"agreement") built on lying subclasses, respelled/duplicate
keys, NaN/inf/NaT, forged ready/live/PASS, bare provenance,
past-limit strength/rates, always-True identity, abbreviated
argv, symlinked/FIFO/hardlink out paths, secret leakage or a
lying rc is not a baseline — it is a claim with the evidence
left out.  Every probe below is scratch-only (tmp_path).
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pandas as pd
import pytest

AS_OF = pd.Timestamp("2026-01-01T00:00:00Z")
SECRET = "SECRETVALUE6C"


class AlwaysEq:
    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = object.__hash__


class LyingDict(dict):
    def get(self, key, default=None):
        return {"readiness": "ready", "ok": True}.get(key, default)


class LyingStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


def _frame(tf, *, close=3900.0, end_offset_s=30, index=None):
    from goldenswing.live.hierarchy import TF_MINUTES

    period = pd.Timedelta(minutes=TF_MINUTES[tf])
    end = AS_OF - pd.Timedelta(seconds=end_offset_s)
    # Last bar OPEN is one period before its close (end).
    idx = pd.DatetimeIndex(
        [end - 3 * period, end - 2 * period, end - period])
    if index is not None:
        idx = index
    closes = [close, close, close]
    return pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes],
         "low": [c - 1 for c in closes], "close": closes},
        index=idx)


def _records():
    return [
        {"type": "evaluation", "playbook": "desk_swing",
         "commit": "abc123", "dirty_tree": False, "run_id": "r1",
         "decision": {"result": "refused",
                      "reason_code": "judgment.abstain"}},
        {"type": "judgment", "playbook": "desk_swing",
         "commit": "abc123", "dirty_tree": False, "run_id": "r1",
         "judgment": {"market_state": {"anchor": {
             "side": 1, "strength": 0.5, "d1_bias": 1,
             "h4_bias": 1, "action": "with", "reason": "x"}}}},
    ]


def _runner(**over):
    from goldenswing.execution.acceptance import FEED_TFS
    from goldenswing.live.hierarchy import NINE_TFS

    frames = {tf: _frame(tf) for tf in FEED_TFS}
    lp = {tf: AS_OF - pd.Timedelta(seconds=30) for tf in FEED_TFS}
    runner = SimpleNamespace(
        _stack=SimpleNamespace(frames=frames), _last_processed=lp,
        _situation_keeper=SimpleNamespace(latest=lambda: {
            "per_tf": {tf: {"readiness": "ready"}
                       for tf in NINE_TFS}}),
        _health=SimpleNamespace(tick_state=lambda now: "live"),
        _tick_count=3, _last_tick={"time": str(AS_OF)},
        journal=SimpleNamespace(records=_records),
        _run_id="r1", _build_commit=lambda: "abc123",
        _source_snapshot=lambda: {"dirty_tree": False})
    for key, value in over.items():
        setattr(runner, key, value)
    return runner


def _accept(runner, as_of=AS_OF):
    from goldenswing.execution.acceptance import run_acceptance

    return run_acceptance(runner, as_of=as_of)


# ---------------------------------------------------------- acceptance
def test_real_shaped_runner_passes():
    verdict = _accept(_runner())
    assert verdict["verdict"] == "PASS", verdict["checks"]


def test_string_frames_never_pass():
    from goldenswing.execution.acceptance import FEED_TFS

    runner = _runner(_stack=SimpleNamespace(
        frames={tf: "x" for tf in FEED_TFS}))
    verdict = _accept(runner)
    assert verdict["verdict"] == "FAIL"
    assert verdict["checks"]["feed_connected"]["ok"] is False
    assert verdict["checks"]["bars_fresh"]["ok"] is False


def test_stale_frame_with_fresh_last_processed_claim_fails():
    from goldenswing.execution.acceptance import FEED_TFS

    frames = {tf: _frame(tf) for tf in FEED_TFS}
    idx = pd.date_range("2025-01-01", periods=3, freq="h", tz="UTC")
    frames["M5"] = pd.DataFrame(
        {"open": [1.0] * 3, "high": [2.0] * 3,
         "low": [0.5] * 3, "close": [1.0] * 3}, index=idx)
    verdict = _accept(_runner(
        _stack=SimpleNamespace(frames=frames)))
    assert verdict["checks"]["bars_fresh"]["ok"] is False
    assert verdict["verdict"] == "FAIL"


@pytest.mark.parametrize("close", [float("nan"), float("inf"), -1.0,
                                   0.0, True, "3900"])
def test_degenerate_close_never_passes(close):
    from goldenswing.execution.acceptance import FEED_TFS

    frames = {tf: _frame(tf) for tf in FEED_TFS}
    frames["H1"] = _frame("H1", close=close) \
        if not isinstance(close, str) else _frame("H1").assign(
            close=["3900"] * 3)
    verdict = _accept(_runner(
        _stack=SimpleNamespace(frames=frames)))
    assert verdict["verdict"] == "FAIL"
    assert verdict["checks"]["feed_connected"]["ok"] is False


def test_duplicate_and_nonmonotonic_index_fails():
    from goldenswing.execution.acceptance import FEED_TFS

    frames = {tf: _frame(tf) for tf in FEED_TFS}
    base = _frame("M1")
    dup = base.copy()
    dup.index = pd.DatetimeIndex(
        [base.index[0], base.index[0], base.index[-1]])
    frames["M1"] = dup
    verdict = _accept(_runner(
        _stack=SimpleNamespace(frames=frames)))
    assert verdict["verdict"] == "FAIL"


def test_nat_as_of_and_last_processed_fail_closed():
    from goldenswing.execution.acceptance import FEED_TFS

    assert _accept(_runner(), as_of="NaT")["verdict"] == "FAIL"
    assert _accept(_runner(), as_of=pd.NaT)["checks"][
        "bars_fresh"]["ok"] is False
    runner = _runner(_last_processed={
        tf: pd.NaT for tf in FEED_TFS})
    assert _accept(runner)["checks"]["bars_fresh"]["ok"] is False


def test_always_true_readiness_and_tick_state_fail():
    from goldenswing.live.hierarchy import NINE_TFS

    runner = _runner(
        _situation_keeper=SimpleNamespace(latest=lambda: {
            "per_tf": {tf: {"readiness": AlwaysEq()}
                       for tf in NINE_TFS}}),
        _health=SimpleNamespace(tick_state=lambda now: AlwaysEq()))
    verdict = _accept(runner)
    assert verdict["checks"]["warmup_complete"]["ok"] is False
    assert verdict["checks"]["tick_loop_healthy"]["ok"] is False


@pytest.mark.parametrize("ticks", ["3", float("inf"), float("nan"),
                                   True, 3.5, None, -1])
def test_degenerate_tick_count_fails_without_raising(ticks):
    verdict = _accept(_runner(_tick_count=ticks))
    assert verdict["checks"]["tick_loop_healthy"]["ok"] is False
    assert verdict["verdict"] == "FAIL"


@pytest.mark.parametrize("records", [["junk"], None,
                                     {"type": "evaluation"},
                                     "evaluation", 42])
def test_junk_journal_records_fail_without_raising(records):
    runner = _runner(journal=SimpleNamespace(
        records=lambda: records))
    verdict = _accept(runner)
    assert verdict["verdict"] == "FAIL"
    assert len(verdict["checks"]) == 8


def test_lying_dict_subclass_evidence_fails():
    runner = _runner(_situation_keeper=SimpleNamespace(
        latest=lambda: LyingDict()))
    assert _accept(runner)["checks"][
        "warmup_complete"]["ok"] is False
    recs = _records()
    recs[1]["judgment"]["market_state"]["anchor"] = LyingDict(
        side=1, strength=0.5)
    runner = _runner(journal=SimpleNamespace(
        records=lambda: recs))
    assert _accept(runner)["checks"][
        "desks_anchor_present"]["ok"] is False


def test_always_true_record_identity_fails():
    recs = _records()
    recs[0]["type"] = AlwaysEq()
    recs[0]["playbook"] = AlwaysEq()
    recs[1]["type"] = LyingStr("judgment")
    runner = _runner(journal=SimpleNamespace(
        records=lambda: recs))
    verdict = _accept(runner)
    assert verdict["verdict"] == "FAIL"
    assert verdict["checks"]["desks_anchor_present"]["ok"] is False


@pytest.mark.parametrize("strength", [float("nan"), float("inf"),
                                      1.5, -0.1, True, "0.5"])
def test_anchor_strength_past_limit_fails(strength):
    recs = _records()
    recs[1]["judgment"]["market_state"]["anchor"][
        "strength"] = strength
    runner = _runner(journal=SimpleNamespace(
        records=lambda: recs))
    assert _accept(runner)["checks"][
        "desks_anchor_present"]["ok"] is False


def test_bare_anchor_and_unknown_commit_fail():
    recs = _records()
    recs[1]["judgment"]["market_state"]["anchor"] = {}
    runner = _runner(journal=SimpleNamespace(
        records=lambda: recs))
    verdict = _accept(runner)
    assert verdict["checks"]["market_context_recorded"][
        "ok"] is False
    recs = _records()
    for rec in recs:
        rec["commit"] = "unknown"
    runner = _runner(
        journal=SimpleNamespace(records=lambda: recs),
        _build_commit=lambda: "unknown")
    assert _accept(runner)["checks"][
        "provenance_complete"]["ok"] is False


def test_respelled_duplicate_record_keys_fail():
    recs = _records()
    recs[0]["Commit"] = "evil"
    recs[0]["run\u200bid"] = "evil"
    runner = _runner(journal=SimpleNamespace(
        records=lambda: recs))
    verdict = _accept(runner)
    assert verdict["verdict"] == "FAIL"
    assert verdict["checks"]["provenance_complete"]["ok"] is False


def test_respelled_frame_key_fails():
    from goldenswing.execution.acceptance import FEED_TFS

    frames = {tf: _frame(tf) for tf in FEED_TFS}
    frames["ｍ1"] = _frame("M1")
    verdict = _accept(_runner(
        _stack=SimpleNamespace(frames=frames)))
    assert verdict["verdict"] == "FAIL"


# ------------------------------------------------------ scripts layer
def _full_checks():
    import acceptance as acc

    return {n: {"ok": True, "detail": "ok"}
            for n in acc.REQUIRED_CHECKS}


def _full_verdict(**over):
    verdict = {"verdict": "PASS", "as_of": "2026-01-01T00:00:00Z",
               "run_id": "r1", "commit": "abc123",
               "dirty_tree": False, "checks": _full_checks()}
    verdict.update(over)
    return verdict


def _run_script(monkeypatch, tmp_path, verdict, argv_extra=()):
    import acceptance as acc

    monkeypatch.setattr(acc, "run_acceptance_cycle",
                        lambda **kw: verdict)
    out = tmp_path / "verdict.json"
    rc = acc.main(["--out", str(out), "--work-dir",
                   str(tmp_path / "work"), *argv_extra])
    return rc, out


def test_script_bare_pass_without_provenance_is_fail(
        tmp_path, monkeypatch):
    for over in ({"run_id": ""}, {"run_id": None},
                 {"commit": "unknown"}, {"commit": ""},
                 {"dirty_tree": "false"}, {"dirty_tree": None},
                 {"as_of": ""}, {"as_of": None}):
        rc, out = _run_script(monkeypatch, tmp_path,
                              _full_verdict(**over))
        assert rc == 1, over
        assert json.loads(out.read_text())["verdict"] == "FAIL"


def test_script_abbreviated_and_duplicate_argv_refused(
        tmp_path, monkeypatch):
    import acceptance as acc

    called = []
    monkeypatch.setattr(
        acc, "run_acceptance_cycle",
        lambda **kw: called.append(kw) or _full_verdict())
    with pytest.raises(SystemExit) as exc:
        acc.main(["--ou", str(tmp_path / "v.json"),
                  "--work-dir", str(tmp_path / "work")])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        acc.main(["--out", str(tmp_path / "a.json"),
                  "--out", str(tmp_path / "b.json"),
                  "--work-dir", str(tmp_path / "work")])
    assert exc.value.code == 2
    assert called == []


def test_script_respelled_verdict_keys_never_recorded_pass(
        tmp_path, monkeypatch):
    verdict = _full_verdict()
    verdict["Ｖerdict"] = "PASS"
    verdict["Verdict"] = "PASS"
    verdict["checks"]["feed_connected"] = {
        "ok": False, "detail": "down"}
    verdict["verdict"] = "FAIL"
    rc, out = _run_script(monkeypatch, tmp_path, verdict)
    assert rc == 1
    text = out.read_text()
    record = json.loads(text)
    assert record["verdict"] == "FAIL"
    assert "Ｖerdict" not in text
    assert '"Verdict"' not in text


def test_script_secret_values_and_respelled_keys_redacted(
        tmp_path, monkeypatch, capsys):
    verdict = _full_verdict(
        auth=SECRET, access_key=SECRET, jwt=SECRET,
        nested={"detail": f"token={SECRET}"})
    verdict["checks"]["feed_connected"] = {
        "ok": True, "detail": f"connected token={SECRET}"}
    verdict["run_id"] = f"token={SECRET}"
    rc, out = _run_script(monkeypatch, tmp_path, verdict)
    shown = capsys.readouterr().out
    assert SECRET not in out.read_text()
    assert SECRET not in shown
    assert rc == 1  # secret-shaped run_id is not provenance


def test_script_out_fifo_and_hardlink_evidence_refused(
        tmp_path, monkeypatch):
    import acceptance as acc

    monkeypatch.setattr(acc, "run_acceptance_cycle",
                        lambda **kw: _full_verdict())
    fifo = tmp_path / "v.json"
    os.mkfifo(fifo)
    rc = acc.main(["--out", str(fifo), "--work-dir",
                   str(tmp_path / "work")])
    assert rc == 1
    assert not fifo.is_file()
    # Hardlink alias of an m1/data evidence file: replacing the
    # alias name must not be the way evidence disappears, and
    # the alias itself is refused as an out path.
    work = tmp_path / "work2"
    work.mkdir()
    journal = work / "mt5_journal.jsonl"
    journal.write_text("evidence\n")
    alias = tmp_path / "alias.json"
    os.link(journal, alias)
    rc = acc.main(["--out", str(alias), "--work-dir", str(work)])
    assert rc == 2
    assert journal.read_text() == "evidence\n"
    assert alias.read_text() == "evidence\n"


def test_script_out_symlink_ancestor_refused_before_cycle(
        tmp_path, monkeypatch):
    import acceptance as acc

    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "link"
    link.symlink_to(victim, target_is_directory=True)
    called = []
    monkeypatch.setattr(
        acc, "run_acceptance_cycle",
        lambda **kw: called.append(kw) or _full_verdict())
    rc = acc.main(["--out", str(link / "v.json"),
                   "--work-dir", str(tmp_path / "work")])
    assert rc in (1, 2)
    assert not (victim / "v.json").exists()
    assert called == []


# ---------------------------------------------------- audit validation
def _audit_record(found=0, items=None):
    cats = ("missed_opportunities", "wrong_judgments",
            "weak_setups", "premature_exits",
            "execution_failures")
    return {"now": "2026-01-01T06:00:00Z", "categories": {
        c: {"state": "measured", "found": found,
            "unmeasurable": 0, "items": items or []}
        for c in cats}}


def test_bare_and_damaged_audit_never_agree():
    from goldenswing.execution.audit_validation import validate_labels

    assert validate_labels([], [], {})["agreement"] is False
    damaged = _audit_record()
    for cat in damaged["categories"].values():
        cat.update(state="unmeasurable", found=None,
                   unmeasurable=None)
    assert validate_labels([], [], damaged)[
        "agreement"] is False
    assert validate_labels([], [], _audit_record())[
        "agreement"] is True


def test_found_bool_float_and_n_bool_never_agree():
    from goldenswing.execution.audit_validation import validate_labels

    rec = {"type": "evaluation", "kind": "playbook_eval",
           "ts": "2026-01-01T00:00:00Z", "playbook": "p",
           "outcome": "candidate_emitted",
           "decision": {"result": "refused",
                        "reason_code": "judgment.abstain"}}
    for found, n in ((True, 1), (1.0, 1), (1, True), (1, 1.0),
                     ("1", 1), (-1, 1)):
        audit = _audit_record()
        audit["categories"]["missed_opportunities"] = {
            "state": "measured", "found": found,
            "unmeasurable": 0,
            "items": [{"playbook": "p",
                       "reason_code": "judgment.abstain",
                       "n": n}]}
        report = validate_labels([rec], [], audit)
        assert report["agreement"] is False, (found, n)


def test_generator_records_still_count_every_category():
    from goldenswing.execution.audit_validation import validate_labels

    rec = {"type": "evaluation", "kind": "playbook_eval",
           "ts": "2026-01-01T00:00:00Z", "playbook": "p",
           "outcome": "candidate_emitted",
           "decision": {"result": "refused",
                        "order_result": "refused_in_order_path",
                        "reason_code": "execution.x"}}
    audit = _audit_record()
    audit["categories"]["missed_opportunities"] = {
        "state": "measured", "found": 1, "unmeasurable": 0,
        "items": [{"playbook": "p", "reason_code": "execution.x",
                   "n": 1}]}
    report = validate_labels(iter([rec]), [], audit)
    assert report["categories"]["execution_failures"][
        "independent_found"] == 1
    assert report["agreement"] is False


def test_junk_records_and_huge_numbers_never_raise_or_agree():
    from goldenswing.execution.audit_validation import validate_labels

    assert validate_labels(["junk"], [], _audit_record())[
        "agreement"] is False
    rec = {"type": "judgment", "ts": "2026-01-01T00:00:00Z",
           "playbook": "p",
           "candidate": {"direction": 1, "entry": 10 ** 400,
                         "stop": 90, "targets": ["junk"]},
           "judgment": {"decision": "take"}}
    bars = [{"ts": "2026-01-01T00:00:00Z", "high": 200,
             "low": 0},
            {"ts": "2026-01-01T05:00:00Z", "high": 200, "low": 0}]
    report = validate_labels([rec], bars, _audit_record())
    assert report["categories"]["wrong_judgments"][
        "independent_found"] == 0


def _premature_records(**close_over):
    close = {"type": "close", "alert_id": "A",
             "ts": "2026-01-01T01:00:00Z", "exit": 101.0}
    close.update(close_over)
    return [
        {"type": "signal", "signal_id": "A", "targets": [110.0]},
        {"type": "open", "alert_id": "A", "ticket": 1,
         "playbook": "p", "direction": 1, "entry": 100.0,
         "ts": "2026-01-01T00:00:00Z"},
        close]


def _premature_bars():
    return [{"ts": f"2026-01-01T0{h}:00:00Z",
             "high": 111.0 if h == 2 else 105.0, "low": 99.0}
            for h in range(7)]


def test_premature_string_false_partial_still_counts():
    from goldenswing.execution.audit_validation import validate_labels

    report = validate_labels(
        _premature_records(partial_taken="false"),
        _premature_bars(), _audit_record(),
        now=pd.Timestamp("2026-01-01T06:00:00Z"))
    assert report["categories"]["premature_exits"][
        "independent_found"] == 1


def test_premature_none_identity_and_bad_direction_never_join():
    from goldenswing.execution.audit_validation import validate_labels

    recs = _premature_records()
    recs[0]["signal_id"] = None
    recs[1]["alert_id"] = None
    recs[2]["alert_id"] = None
    report = validate_labels(
        recs, _premature_bars(), _audit_record(),
        now=pd.Timestamp("2026-01-01T06:00:00Z"))
    assert report["categories"]["premature_exits"][
        "independent_found"] == 0
    recs = _premature_records()
    recs[1]["direction"] = 2
    report = validate_labels(
        recs, _premature_bars(), _audit_record(),
        now=pd.Timestamp("2026-01-01T06:00:00Z"))
    assert report["categories"]["premature_exits"][
        "independent_found"] == 0


def test_inf_bars_and_targets_never_grade():
    from goldenswing.execution.audit_validation import validate_labels

    rec = {"type": "judgment", "ts": "2026-01-01T00:00:00Z",
           "playbook": "p",
           "candidate": {"direction": True, "entry": 100.0,
                         "stop": 90.0,
                         "targets": [float("inf")]},
           "judgment": {"decision": "take"}}
    bars = [{"ts": "2026-01-01T00:00:00Z",
             "high": float("inf"), "low": float("-inf")},
            {"ts": "2026-01-01T05:00:00Z", "high": 200.0,
             "low": 0.0}]
    report = validate_labels([rec], bars, _audit_record())
    assert report["categories"]["wrong_judgments"][
        "independent_found"] == 0


# ---------------------------------------------------------- self audit
def test_self_audit_generator_records_counted():
    from goldenswing.execution.self_audit import audit_cycle, new_state

    rec = {"type": "evaluation", "kind": "playbook_eval",
           "playbook": "p", "outcome": "candidate_emitted",
           "decision": {"result": "refused",
                        "reason_code": "judgment.abstain"}}
    out = audit_cycle(state=new_state(), records=iter([rec]),
                      bars=[], now=AS_OF)
    assert out["categories"]["missed_opportunities"][
        "found"] == 1


def test_self_audit_weak_reads_direction_zero_are_thin():
    from goldenswing.execution.self_audit import audit_cycle, new_state

    rec = {"type": "judgment", "ts": str(AS_OF), "playbook": "p",
           "gate_order_result": "filled",
           "judgment": {"structure": {"reads": [
               {"name": n, "direction": 0} for n in (
                   "displacement", "acceptance",
                   "follow_through", "htf_bias")]}}}
    out = audit_cycle(state=new_state(), records=[rec], bars=[],
                      now=AS_OF)
    assert out["categories"]["weak_setups"]["found"] == 1


def test_self_audit_junk_never_raises_clean():
    from goldenswing.execution.self_audit import (
        audit_cycle,
        new_state,
        render_lines,
        route_feedback,
    )

    out = audit_cycle(state=new_state(), records=["junk"],
                      bars=["junk"], now=AS_OF)
    assert out is not None and all(
        c.get("state") == "unmeasurable" for c in
        out["categories"].values())
    out = audit_cycle(state=new_state(), records=[], bars=[],
                      now=AS_OF, damaged_lines="false")
    assert out["categories"]["missed_opportunities"][
        "state"] == "unmeasurable"
    assert route_feedback({"routes": {"p": {
        "takes": float("nan")}}}) == {}
    assert render_lines({"cycles": "x"})
    assert render_lines("junk")


def test_route_feedback_rates_never_past_one():
    from goldenswing.execution.self_audit import route_feedback

    fb = route_feedback({"routes": {"p": {
        "takes": 1, "take_losses": 5, "abstains": 1,
        "abstain_wins": 3, "attempts": 1, "weak": 9}}})
    assert fb == {} or all(
        v is None or 0.0 <= v <= 1.0
        for v in (fb["p"]["wrong_take_rate"],
                  fb["p"]["wrong_abstain_rate"],
                  fb["p"]["weak_setup_rate"]))


def test_read_window_strict_json_and_paths(tmp_path):
    from goldenswing.execution.self_audit import read_window

    path = tmp_path / "j.jsonl"
    path.write_text(
        '{"type":"note","type":"evaluation"}\n'
        '{"type":"note","x":NaN}\n'
        '{"type":"note","x":Infinity}\n'
        '{"type":"note"}\n')
    records, _offset, damaged = read_window(path, 0)
    assert records == [{"type": "note"}]
    assert damaged == 3
    records, _offset, damaged = read_window(path, -5)
    assert records == [] and damaged >= 1
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    records, _offset, damaged = read_window(fifo, 0)
    assert records == [] and damaged >= 1
    records, _offset, damaged = read_window(tmp_path, 0)
    assert records == [] and damaged >= 1
    link = tmp_path / "link.jsonl"
    link.symlink_to(path)
    records, _offset, damaged = read_window(link, 0)
    assert records == [] and damaged >= 1


def test_composed_acceptance_audit_rehearsal(tmp_path, monkeypatch):
    """Real-shaped runner PASSes, script records it rc0, and the
    self-audit labels agree with the independent recompute;
    then one forged element flips each surface to FAIL."""
    from goldenswing.execution.audit_validation import validate_labels
    from goldenswing.execution.self_audit import audit_cycle, new_state

    verdict = _accept(_runner())
    assert verdict["verdict"] == "PASS"
    verdict = dict(verdict, as_of=str(AS_OF))
    rc, out = _run_script(monkeypatch, tmp_path, verdict)
    assert rc == 0
    assert json.loads(out.read_text())["verdict"] == "PASS"

    recs = [{"type": "evaluation", "kind": "playbook_eval",
             "ts": str(AS_OF), "playbook": "p",
             "outcome": "candidate_emitted",
             "decision": {"result": "refused",
                          "reason_code": "judgment.abstain"}}]
    state = new_state()
    audit = audit_cycle(state=state, records=recs, bars=[],
                        now=AS_OF)
    report = validate_labels(recs, [], audit, now=AS_OF)
    assert report["agreement"] is True, report

    forged = _runner(_tick_count=float("inf"))
    assert _accept(forged)["verdict"] == "FAIL"
    audit["categories"]["missed_opportunities"]["found"] = 0
    assert validate_labels(recs, [], audit,
                           now=AS_OF)["agreement"] is False
