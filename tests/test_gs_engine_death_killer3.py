"""GS engine death, round 3 — the box is not on the new code
(2026-12-07).

Round 2 (daa2ab01: claim the poller field at t=0, gate warmup on
it) shipped 09:20 UTC and the engine STILL died at warmup qm_d1,
exit 1, attempts 3-5 — and the screenshot shows NONE of the new
code's console markers. Attempt 4 is fully visible from its first
line through "warmup qm_d1…": no "sole-poller:" line, no
"WARNING: sole-poller claim has not landed" line. On daa2ab01 with
polling on that is IMPOSSIBLE (WORKLOG §1): the claim runs before
the warm start, the gate waits up to 120s immediately before
qm_d1, and the claim prints BEFORE the done-event is set — so the
box runs 05e2071c (or older), where absence before qm_d1 is
expected. The only silent path on daa2ab01 is poll_commands=False,
which needs --no-poll-commands on the command line (the env var is
overwritten by the CLI default) — and the owner runs plain
`python scripts\\run_mt5.py`.

The fix: the engine proves its own version. The code version is
the FIRST console line at engine startup (before history, before
the claim, before anything a screenshot could miss), and the
supervisor logs it on every spawn. After this ships, any future
screenshot settles "which code is running" in one glance — nobody
ever asks the owner for `git log -1` again.

Failing-first: every [FF] test here fails on the daa2ab01 base
(the helper / prints do not exist there).
"""
import json
import subprocess
from pathlib import Path

import pytest

import goldenswing.execution.mt5_runner as _mr
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5, _supervise

_REPO = Path(__file__).resolve().parent.parent


def _head() -> str:
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=_REPO,
        capture_output=True, text=True, check=True).stdout.strip()


def test_engine_code_version_agrees_with_git_and_runner():
    """[FF] run_mt5's stdlib-only version helper returns this
    checkout's short HEAD, and agrees with the runner's."""
    mod = _load_run_mt5()
    assert mod._engine_code_version() == _head()
    assert mod._engine_code_version() == _mr._code_version()


def test_engine_child_prints_code_version_first(
        tmp_path, monkeypatch, capsys):
    """[FF] The engine child's FIRST console line is the code
    version — before dotenv, before the lazy engine imports, before
    anything the screenshot could miss."""
    mod = _load_run_mt5()
    monkeypatch.setattr(mod, "_enable_faulthandler",
                        lambda *a, **k: None)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_MT5_LOGIN", raising=False)

    import goldenswing.execution.mt5_isolated as _iso
    pair_calls = []

    def _pair(cfg, **kw):
        pair_calls.append(kw)
        return object(), object()

    monkeypatch.setattr(_iso, "isolated_pair", _pair)

    class _FakeRunner:
        def __init__(self, cfg, feed=None, executor=None,
                     senders=None):
            self.cfg = cfg

    monkeypatch.setattr(_mr, "MT5Runner", _FakeRunner)
    monkeypatch.setattr(mod, "_run_with_restart",
                        lambda runner, max_ticks, **kw: {})
    rc = mod._run_engine([])
    assert rc == 0
    # allow_live is wired through to the worker demo gate;
    # no --allow-live / env here, so it must arrive False.
    assert pair_calls == [{"allow_live": False}], pair_calls
    out = capsys.readouterr().out.splitlines()
    assert out, "engine child printed nothing"
    assert out[0] == f"MT5 startup: code version: {_head()}"


def test_supervisor_spawn_logs_code_version(tmp_path, capsys):
    """[FF] Every supervisor spawn names the engine's code version:
    on the console spawn line, in mt5_SUPERVISOR.log, and as a
    supervisor_spawn journal record."""
    mod = _load_run_mt5()
    spawn = _FakeSpawn([0])
    rc = _supervise(mod, tmp_path, spawn, max_attempts=1)
    assert rc == 1  # attempt 1 spawned, attempt 2 exceeds the bound
    assert len(spawn.calls) == 1
    out = capsys.readouterr().out
    head = _head()
    assert (f"MT5 supervisor: starting engine (attempt 1) — "
            f"code version: {head}") in out
    log = (tmp_path / "mt5_SUPERVISOR.log").read_text(encoding="utf-8")
    assert f"code version: {head}" in log
    records = [
        json.loads(line) for line in
        (tmp_path / "mt5_journal.jsonl").read_text(
            encoding="utf-8").splitlines() if line.strip()]
    spawns = [r for r in records if r.get("type") == "supervisor_spawn"]
    assert spawns, "no supervisor_spawn journal record"
    assert spawns[0]["attempt"] == 1
    assert spawns[0]["code_version"] == head


def test_runner_run_prints_code_version_first(
        tmp_path, monkeypatch, capsys):
    """[FF] MT5Runner.run()'s FIRST console line is the code version
    — so an in-process restart re-proves the version too. The run
    dies fast here (fake feed refuses to connect) — the print is
    run()'s first statement, before any of that."""
    from tests.test_mt5_startup_progress import _runner
    runner = _runner(tmp_path)
    capsys.readouterr()  # drain construction output, if any
    monkeypatch.setattr(runner.feed, "connect",
                        lambda: (False, "fake feed down"))
    with pytest.raises(RuntimeError, match="feed connect failed"):
        runner.run(max_ticks=1)
    out = capsys.readouterr().out.splitlines()
    assert out, "run() printed nothing before dying"
    assert out[0] == f"MT5 startup: code version: {_head()}"
