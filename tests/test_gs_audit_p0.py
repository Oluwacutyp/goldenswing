"""GS audit P0 — trustworthy baseline: provenance, acceptance,
single owner, feed-loss fail-closed.

Failing-first on base c3ba1db4: the new modules
(source_snapshot, acceptance) do not exist, TradeJournal has no
set_provenance, and _place_live_order has no feed gate — every
test below fails on base for a named reason (recorded in
prove/failing_first.log). The two-engine supervisor test pins
existing clear behaviour (it may pass on base — it is a proof
test, not a new-feature test).
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "scripts"))
sys.path.insert(0, str(TREE / "tests"))

from tests.test_gs_supervisor import (
    _FakeSpawn,
    _load_run_mt5,
)
from tests.test_gs_supervisor_field_clear import (
    _CHILD_CMD,
    _NEW,
    _OLD,
    FakeRun,
    _cim_row,
    _clear_records,
    _rows_for_self,
    _supervise_with_run,
)
from tests.test_p3_trader import (
    _drive_one,
    _FakeScore,
    _flat_h1,
    _runner,
    _sig,
    _StubPB,
)

M1_DIR = Path("/home/hatch/workspace/gs-vertical-slice-verify/data")


def _git(*args, cwd, env=None):
    full_env = dict(os.environ)
    full_env.update({
        "GIT_AUTHOR_NAME": "p0-test", "GIT_AUTHOR_EMAIL": "p0@test",
        "GIT_COMMITTER_NAME": "p0-test",
        "GIT_COMMITTER_EMAIL": "p0@test"})
    if env:
        full_env.update(env)
    return subprocess.run(["git", *args], cwd=cwd, env=full_env,
                          capture_output=True, text=True, timeout=30,
                          check=True)


@pytest.fixture
def git_repo(tmp_path):
    """A tiny git repo: one commit, then a dirty working tree."""
    if shutil.which("git") is None:
        pytest.skip("git binary not available")
    repo = tmp_path / "repo"
    repo.mkdir()
    assert _git("-c", "init.defaultBranch=main", "init", "-q",
                cwd=repo).returncode == 0
    (repo / "f.txt").write_text("one\n")
    assert _git("add", "f.txt", cwd=repo).returncode == 0
    assert _git("commit", "-qm", "one", cwd=repo).returncode == 0
    return repo


# ------------------------------------------------------- source snapshot
def test_source_snapshot_names_commit_dirty_and_diff(git_repo):
    from goldenswing.execution.source_snapshot import capture_source_snapshot
    snap = capture_source_snapshot(git_repo)
    head = _git("rev-parse", "--short", "HEAD",
                cwd=git_repo).stdout.strip()
    assert snap["commit"] == head
    assert snap["dirty_tree"] is False
    assert snap["diff"] == ""
    assert snap["diff_hash"] is None
    (git_repo / "f.txt").write_text("one\ntwo\n")
    snap = capture_source_snapshot(git_repo)
    assert snap["dirty_tree"] is True
    assert "two" in snap["diff"]
    import hashlib
    assert snap["diff_hash"] == hashlib.sha256(
        snap["diff"].encode("utf-8")).hexdigest()


def test_source_snapshot_save_writes_diff_copy(git_repo, tmp_path):
    from goldenswing.execution.source_snapshot import (
        capture_source_snapshot,
        save_source_snapshot,
    )
    (git_repo / "f.txt").write_text("one\ntwo\n")
    snap = capture_source_snapshot(git_repo)
    out = save_source_snapshot(snap, tmp_path / "snap",
                               run_id="abc123")
    assert out["json"].exists()
    assert out["diff"].exists()
    assert out["diff"].read_text() == snap["diff"]
    saved = json.loads(out["json"].read_text())
    assert saved["commit"] == snap["commit"]
    assert saved["dirty_tree"] is True
    assert saved["diff_hash"] == snap["diff_hash"]
    assert saved["run_id"] == "abc123"


def test_source_snapshot_unknown_repo_never_raises(tmp_path):
    from goldenswing.execution.source_snapshot import capture_source_snapshot
    snap = capture_source_snapshot(tmp_path / "not-a-repo")
    assert snap["commit"] == "unknown"
    assert snap["dirty_tree"] is None
    assert snap["diff"] == ""
    assert snap["diff_hash"] is None


# ------------------------------------------------------------- provenance
def test_journal_records_carry_provenance(tmp_path):
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    h1 = _flat_h1()
    runner._stack = SimpleNamespace(frames={"H1": h1})
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _drive_one(runner, _StubPB("fvg_midline", _sig()), h1)
    runner.journal.log_open(
        alert_id="prov-open", instrument="XAUUSD", mode="live",
        playbook="fvg_midline", phase="trend", direction=1,
        score=80.0, source="live", ticket=None, entry=2000.0,
        stop=1990.0, volume=0.01, risk_money=10.0)
    runner.journal.log_close(
        alert_id="prov-open", exit_price=2010.0, reason="tp",
        pnl_money=10.0, r_net=1.0)
    runner.journal.log_note("prov-note")
    records = runner.journal.records()
    assert records, "no journal records at all"
    for rec in records:
        assert "commit" in rec, f"no commit on {rec.get('type')}"
        assert "dirty_tree" in rec, (
            f"no dirty_tree on {rec.get('type')}")
        assert "run_id" in rec, f"no run_id on {rec.get('type')}"
        assert rec["run_id"] == runner._run_id
        assert rec["commit"] == runner._build_commit()
        assert isinstance(rec["dirty_tree"], bool)


def test_journal_provenance_never_overwrites_explicit_fields(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    journal = TradeJournal(tmp_path / "j.jsonl")
    journal.set_provenance(commit="aaa1111", dirty_tree=False,
                           run_id="run1")
    rec = journal.append({"type": "note", "text": "x",
                          "run_id": "explicit", "commit": "bbb2222"})
    assert rec["run_id"] == "explicit"
    assert rec["commit"] == "bbb2222"
    assert rec["dirty_tree"] is False


def test_manifest_names_dirty_tree_and_diff_hash(tmp_path):
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    runner._journal_manifest()
    recs = [r for r in runner.journal.records()
            if r.get("type") == "manifest"]
    assert len(recs) == 1
    manifest = recs[0]
    assert manifest["commit"] == runner._build_commit()
    assert manifest["run_id"] == runner._run_id
    assert isinstance(manifest["dirty_tree"], bool)
    if manifest["dirty_tree"]:
        assert isinstance(manifest["diff_hash"], str)
        assert len(manifest["diff_hash"]) == 64
        diff_path = (tmp_path / "source_snapshot_"
                     f"{runner._run_id}.diff")
        assert diff_path.exists(), "dirty tree but no saved diff"
        assert diff_path.read_text()
    else:
        assert manifest["diff_hash"] is None


# ------------------------------------------------------------ single owner
def test_two_engines_exactly_one_owns_the_run(tmp_path):
    """Two engine rows alive when a new supervisor starts: BOTH
    are cleared (the older by age, the newer because its parent
    is not a younger supervisor), exactly one engine spawns, and
    the clear record names both losers with kill method + reason
    — one owner, proven, not assumed."""
    mod = _load_run_mt5()
    rows = _rows_for_self(extra=[
        _cim_row(4444, _OLD, _CHILD_CMD),
        _cim_row(5555, _NEW, _CHILD_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # it SPAWNED
    assert len(spawn.calls) == 1  # exactly one engine
    assert set(fake.taskkills) == {4444, 5555}
    assert 4444 not in fake.live and 5555 not in fake.live
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    rec = recs[0]
    assert sorted(rec["terminated"]) == [4444, 5555]
    assert rec["still_present"] == []
    for pid in ("4444", "5555"):
        assert rec["kill_methods"].get(pid), (
            f"no kill method recorded for {pid}")
        assert pid in rec["targets"], (
            f"loser {pid} not named in clear targets")


# -------------------------------------------------------------- feed loss
def _stale_runner(tmp_path):
    """A runner whose last HEALTH tick is 5 minutes older than its
    last tick (Wednesday 2026-10-14 12:00, market open): the feed
    is stale by the monitor's own vocabulary."""
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    runner._health.note_tick("2026-10-14 11:55:00")
    return runner


def test_feed_loss_refuses_submission(tmp_path):
    runner = _stale_runner(tmp_path)
    h1 = _flat_h1()
    runner._stack = SimpleNamespace(frames={"H1": h1})
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _drive_one(runner, _StubPB("fvg_midline", _sig()), h1)
    assert runner.executor.orders == [], (
        "an order left the engine while the feed was degraded")
    notes = [r for r in runner.journal.records()
             if r.get("type") == "note"
             and "feed.stale" in str(r.get("text", ""))]
    assert notes, "no feed refusal recorded in the journal"
    assert runner._blocked_leg_counts.get("feed", 0) == 1


def test_no_tick_yet_does_not_block_eligible_order(tmp_path):
    """Boundary: 'no tick ever noted' is startup, not a feed loss.

    A runner whose health monitor never saw a tick still places
    an eligible order — the market-open gate is the backstop for
    a feed that never connected, and the live loop cannot reach
    an order attempt before the first tick anyway.  Gating here
    broke test_gs_execution_isolation and test_h1_trigger_handoff.
    """
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    h1 = _flat_h1()
    runner._stack = SimpleNamespace(frames={"H1": h1})
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _drive_one(runner, _StubPB("fvg_midline", _sig()), h1)
    assert len(runner.executor.orders) == 1, runner.executor.orders
    assert runner._blocked_leg_counts.get("feed", 0) == 0


def test_feed_degraded_is_false_on_known_closed_market(tmp_path):
    """A tick pause on a KNOWN closed market is the calendar
    pause, not a feed failure — the gate must not fire there."""
    runner = _runner(tmp_path)
    runner._health.note_market_open(False)
    runner._health.note_tick("2026-10-14 11:55:00")
    assert runner._feed_degraded() == (False, "")


def test_feed_resumes_on_healthy_tick(tmp_path):
    runner = _stale_runner(tmp_path)
    assert runner._feed_degraded()[0] is True
    runner._health.note_tick("2026-10-14 12:00:00")
    assert runner._feed_degraded() == (False, "")
    h1 = _flat_h1()
    runner._stack = SimpleNamespace(frames={"H1": h1})
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _drive_one(runner, _StubPB("fvg_midline", _sig()), h1)
    assert len(runner.executor.orders) == 1, (
        "the gate did not re-open once the feed proved healthy")


# -------------------------------------------------------------- acceptance
def test_acceptance_verdict_passes_on_real_cycle(tmp_path):
    from goldenswing.execution.acceptance import run_acceptance_cycle
    verdict = run_acceptance_cycle(
        data_dir=TREE / "data", m1_dir=M1_DIR,
        work_dir=tmp_path)
    assert verdict["verdict"] == "PASS", (
        "acceptance failed: "
        + json.dumps(verdict["checks"], indent=2))
    for name, check in verdict["checks"].items():
        assert check["ok"], f"check {name} failed: {check['detail']}"


def test_acceptance_still_passes_on_second_run_same_journal(tmp_path):
    """The journal is append-only across runs: a second cycle
    into the same work dir must still PASS — records from the
    first run legitimately carry the first run's id and commit.
    (Caught live: the demo re-run failed provenance on the first
    run's records before this semantic was fixed.)"""
    from goldenswing.execution.acceptance import run_acceptance_cycle
    first = run_acceptance_cycle(
        data_dir=TREE / "data", m1_dir=M1_DIR,
        work_dir=tmp_path)
    assert first["verdict"] == "PASS", (
        "first acceptance failed: "
        + json.dumps(first["checks"], indent=2))
    second = run_acceptance_cycle(
        data_dir=TREE / "data", m1_dir=M1_DIR,
        work_dir=tmp_path)
    assert second["verdict"] == "PASS", (
        "second acceptance failed: "
        + json.dumps(second["checks"], indent=2))
    assert second["checks"]["provenance_complete"]["ok"]


def test_acceptance_fails_without_warmup(tmp_path):
    from goldenswing.execution.acceptance import run_acceptance
    runner = _runner(tmp_path)
    verdict = run_acceptance(runner, as_of="2026-09-09T20:40:00Z")
    assert verdict["verdict"] == "FAIL"
    assert verdict["checks"]["warmup_complete"]["ok"] is False
    assert verdict["checks"]["feed_connected"]["ok"] is False
