"""Reader journal/export completeness (round-3 lane).

Every measurement the Paul reader makes that the engine acts on
must be in the journal structured, and therefore in the state
bundle export (which packs the journal verbatim).  These tests
prove each newly journaled field round-trips: measurement ->
journal block -> journal file -> export ZIP.
"""
import json
import zipfile

from test_paul_reader import _stack_all_frames, _test_runner

from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.reader_record import (
    reader_absent_block,
    reader_journal_block,
)
from goldenswing.execution.signal_log import log_signal

_ZONE = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
         "status": "active", "touches": 1}


def _measure(runner):
    runner._stack = _stack_all_frames()
    return runner._reader_measure(
        playbook="order_block", direction=1, entry=4260.0,
        stop=4245.0, zone_d=dict(_ZONE),
        alert_id="MT5-order_block-1", birth_tf="H1")


def test_reader_block_carries_every_measurement(tmp_path):
    runner = _test_runner(tmp_path)
    data = _measure(runner)
    block = reader_journal_block(data)
    # JSON round-trip: the journal line parses back identical.
    assert json.loads(json.dumps(block)) == block
    assert block["status"] == "measured"
    # Inputs the entry-source decision was made from.
    inputs = block["inputs"]
    assert inputs["alert_id"] == "MT5-order_block-1"
    assert inputs["zone_source"] == "structural"
    assert inputs["zone"]["top"] == 4270.0
    assert "first_touch_declared" in inputs
    assert "first_touch_validated" in inputs
    assert inputs["session"] and inputs["regime"]
    # Every TF named; a read is a full dict, absent stays None.
    assert set(block["chart_reads"]) == set(data["chart_reads"])
    for tf, read in block["chart_reads"].items():
        if data["chart_reads"][tf] is None:
            assert read is None
        else:
            assert read["bias"] == data["chart_reads"][tf].bias
            assert read["phase"] == data["chart_reads"][tf].phase
            assert "fib_levels" in read and "poc" in read
    assert block["tf_agreement"]["majority"] == 1
    assert block["confluence"]["pieces"]
    # Validity + entry source: previously prose-only / in-memory.
    assert block["validity"]["holds"] is True
    assert block["validity"]["stop_belongs_at"] is not None
    assert block["entry_source"]["decision"] in ("hunt", "setup")
    assert block["entry_source"]["reason"]


def test_reader_absent_block_names_reason(tmp_path):
    assert reader_absent_block("reader off") == {
        "status": "absent", "reason": "reader off"}
    runner = _test_runner(tmp_path, reader_enabled=False)
    runner._stack = _stack_all_frames()
    assert runner._reader_measure(
        playbook="order_block", direction=1, entry=4260.0,
        stop=4245.0, zone_d=dict(_ZONE), alert_id="x",
        birth_tf="H1") is None
    assert "reader off" in runner._last_reader_status


def test_emit_eval_journals_reader_and_census_honesty(tmp_path):
    runner = _test_runner(tmp_path)
    data = _measure(runner)
    block = reader_journal_block(data)
    runner._emit_eval(
        playbook="order_block", evaluation_clock="h1_trigger",
        intended_tf="H1", outcome="candidate_emitted",
        reason_code="path.wait_for_confirmation",
        reason="wait", candidate={"direction": 1, "entry": 4260.0,
                                  "stop": 4245.0},
        decision={"result": "refused",
                  "reason_code": "path.wait_for_confirmation"},
        evidence={}, source="trigger_path", reader_block=block)
    records = runner.journal.records()
    evals = [r for r in records if r.get("type") == "evaluation"]
    assert evals[-1]["reader"]["entry_source"]["decision"]
    assert evals[-1]["reader"]["validity"]["holds"] is True
    judgments = [r for r in records if r.get("type") == "judgment"]
    assert judgments, "tap judgment missing"
    j = judgments[-1]
    assert j["reader"]["status"] == "measured"
    assert j["reader"]["inputs"]["zone_source"] == "structural"
    # Census honesty: snapshot status + whether it voted here.
    assert "snapshot_status" in j["census_record"]
    assert isinstance(j["census_record"]["in_verdict"], bool)


def test_judgment_bundle_reader_block_measured_and_absent(tmp_path):
    runner = _test_runner(tmp_path)
    data = _measure(runner)
    bundle = runner._judgment_evaluate(
        candidate={"direction": 1, "entry": 4260.0,
                   "stop": 4245.0, "targets": [4300.0]},
        decision={}, evidence={}, intended_tf="H1",
        eval_now=runner._evaluation_now(), reader=data,
        playbook="order_block")
    assert bundle["reader"]["status"] == "measured"
    assert bundle["reader"]["validity"]["holds"] is True
    # No reader (the native routes): named absence, not empty.
    runner._last_reader_status = None
    bundle2 = runner._judgment_evaluate(
        candidate={"direction": 1, "entry": 4260.0,
                   "stop": 4245.0, "targets": [4300.0]},
        decision={}, evidence={}, intended_tf="H1",
        eval_now=runner._evaluation_now(), reader=None,
        playbook="order_block")
    assert bundle2["reader"]["status"] == "absent"
    assert "not run on this route" in bundle2["reader"]["reason"]


def test_signal_log_preserves_reader_refusal_decisions(tmp_path):
    journal = TradeJournal(tmp_path / "j.jsonl")
    block = {"status": "measured",
             "entry_source": {"decision": "wait"}}
    for decision in ("wait_for_confirmation", "judgment_refused",
                     "confirmation_blocked"):
        rec = log_signal(
            journal, signal_id="s1", playbook="order_block",
            direction=1, score=80.0, decision=decision,
            reason="the real reason", reader=block)
        # Not coerced to gated; reason verbatim; reader carried.
        assert rec["decision"] == decision
        assert rec["reason"] == "the real reason"
        assert rec["reader"]["entry_source"]["decision"] == "wait"
    on_disk = journal.records()
    assert [r["decision"] for r in on_disk] == [
        "wait_for_confirmation", "judgment_refused",
        "confirmation_blocked"]


def test_journal_write_failure_is_counted_and_named(tmp_path):
    journal = TradeJournal(tmp_path / "j.jsonl")
    # A missing parent directory is no longer a write failure:
    # the state_io seam creates parents on append (state lane).
    # A file where the parent directory must be is a genuine
    # failure the journal must count and name.
    blocker = tmp_path / "nope"
    blocker.write_text("not a directory")
    journal.path = blocker / "j.jsonl"
    try:
        journal.append({"type": "note", "text": "x"})
        raise AssertionError("append should have raised")
    except OSError:
        pass
    assert journal.write_failures == 1
    assert journal.last_write_error


def test_reader_block_round_trips_through_state_bundle(tmp_path):
    from goldenswing.alerts.commands import (
        CommandContext,
        build_state_bundle,
    )
    runner = _test_runner(tmp_path)
    data = _measure(runner)
    runner._emit_eval(
        playbook="order_block", evaluation_clock="h1_trigger",
        intended_tf="H1", outcome="candidate_emitted",
        candidate={"direction": 1, "entry": 4260.0,
                   "stop": 4245.0},
        decision={"result": "refused"},
        evidence={}, source="trigger_path",
        reader_block=reader_journal_block(data))
    ctx = CommandContext(
        journal=runner.journal,
        journal_path=str(runner.journal.path),
        reports_dir=str(tmp_path / "reports"))
    zip_path, manifest = build_state_bundle(ctx)
    assert manifest["journal_records"] >= 2
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        journal_name = next(
            n for n in names if n.endswith("mt5_journal.jsonl"))
        lines = zf.read(journal_name).decode().splitlines()
    records = [json.loads(line) for line in lines if line.strip()]
    readers = [r["reader"] for r in records if r.get("reader")]
    assert readers, "reader block missing from export"
    assert readers[0]["status"] == "measured"
    assert readers[0]["entry_source"]["decision"]
    assert readers[0]["validity"]["holds"] is True
    assert readers[0]["inputs"]["first_touch_validated"] in (
        True, False)
