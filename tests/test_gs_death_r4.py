"""GS live defect ROUND 4 (2026-12-05): the supervisor revived the
engine once, then the second attempt died at the SAME step (warmup
qm_d1, ~36s, exit code 1, hard kill, no death marker) and the
supervisor itself vanished — no attempt 3, no give-up message.

Two defects, both proven from the code (see
~/workspace/gs-engine-death-r4-verify/WORKLOG.md):

1. THE DETERMINISTIC LOOP.  ``_mark_instance_seen(key, "terminal")``
   runs only AFTER ``_execute_qm_d1_candidate`` returns — and that
   call is wrapped in try/except, so a Python exception is caught
   and journaled, but a HARD death inside the order leg (native
   crash / os._exit / external kill: no Python unwinding, no
   ``_warmup_step`` "done" line, no marker) leaves the touch
   UNMARKED.  Every restart re-evaluates the SAME touch and dies
   at the same step.  The fix: mark the touch ``dispatch_attempted``
   (persisted) BEFORE the order leg runs; a restart skips it and
   gets past warmup.  The terminal mark after the execute overwrites
   the sentinel, so a clean run keeps its real disposition.

2. THE VANISHING SUPERVISOR.  ``_supervisor_pid()`` reads ONLY the
   ``GS_MT5_SUPERVISOR_PID`` env var.  Lose that var and the
   supervisor looks exactly like an older duplicate engine (same
   ``run_mt5.py`` cmdline, no ``--supervised-child``, never polls,
   never writes a poll heartbeat) — the claim taskkills it, exit
   code 1, no cleanup, prompt back.  The fix: the supervisor also
   writes a PID file (``mt5_SUPERVISOR`` next to the journal) and
   the claim reads env first, the file second.  The supervise loop
   itself is hardened (a spawn failure or marker/heartbeat error
   must never kill the supervisor silently) and the give-up path
   alerts to Telegram, not just the console.

Failing-first: the new-behaviour tests here fail on the 094482fd
base.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

# ROUND 5 fix (2026-12-05): the driver subprocess used to hardcode
# the R4 lane-tree path (/home/hatch/workspace/gs-engine-death-r4-tree),
# which was deleted when R4 shipped — the three driver tests then
# failed on EVERY checkout (ModuleNotFoundError at import, exit 1,
# which the hardkill test even mistook for the designed death).
# The repo root is resolved from this file instead, so the driver
# always runs against the tree the tests run in.
REPO_ROOT = str(Path(__file__).resolve().parents[1])

from goldenswing.execution.sole_poller import (
    _supervisor_pid,
    claim_sole_poller,
)
from tests.test_gs_death_r3 import (
    _FakeSpawn,
    _heartbeat,
    _load_run_mt5,
    _supervise,
)
from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    FakeRun,
    _cim_row,
)
from tests.test_mt5_startup_progress import RecordingSender, _runner

# ------------------------------------------------------- supervisor PID file


def _write_pid_file(tmp_path, pid, *, run_id="testrun0001"):
    """The mt5_SUPERVISOR file, in the shape the supervisor writes."""
    data = {"pid": pid, "run_id": run_id,
            "started_at": "2026-12-05T20:18:00Z"}
    (tmp_path / "mt5_SUPERVISOR").write_text(json.dumps(data))
    return data


def test_claim_kills_supervisor_when_env_unset_and_no_pid_file(
        tmp_path, monkeypatch):
    """R4-0 (hole, documented): with NO protection at all — env unset,
    no PID file — the supervisor IS an older duplicate engine to the
    claim and gets terminated.  This passes on base and after the
    fix; the protection is the env var or the PID file, never
    nothing."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert 4444 in out["killed"]


def test_claim_never_kills_supervisor_when_pid_file_names_it(
        tmp_path, monkeypatch):
    """R4-1: env LOST, but the supervisor PID file names the
    supervisor — the claim must never list it, yield to it, or kill
    it.  On base the file is ignored and the supervisor is killed."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    _write_pid_file(tmp_path, 4444)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    pids = [c["pid"] for c in out["consumers"]]
    assert 4444 not in pids
    assert 4444 not in out["killed"]
    assert 4444 not in fake.taskkills
    assert 3333 in out["killed"]  # older duplicate still killed
    assert out["checked"] == 2


def test_stale_pid_file_ignored(tmp_path, monkeypatch):
    """R4-2: a PID file naming a pid that is not a live engine
    process must not break the claim or shield anything."""
    rows = [
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    _write_pid_file(tmp_path, 9999)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert 3333 in out["killed"]
    # "checked" counts every engine process in the table including
    # own (R3-10 proves the same count with this shape), not just
    # the others.
    assert out["checked"] == 2


def test_supervisor_pid_prefers_env_over_file(tmp_path, monkeypatch):
    """R4-3: the env var wins when both name a pid (the file is the
    fallback, never the override)."""
    monkeypatch.setenv("GS_MT5_SUPERVISOR_PID", "4444")
    _write_pid_file(tmp_path, 7777)
    assert _supervisor_pid(str(tmp_path)) == 4444
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    assert _supervisor_pid(str(tmp_path)) == 7777
    assert _supervisor_pid() is None


# ------------------------------------------------------- supervisor hardening


def test_supervisor_writes_pid_file(tmp_path):
    """R4-4: the supervisor writes mt5_SUPERVISOR (its own pid) next
    to the journal before spawning, and removes it on a clean stop.
    On base there is no PID file at all."""
    mod = _load_run_mt5()
    seen_at_spawn: list = []

    def _on_spawn(n, argv, env):
        pid_file = tmp_path / "mt5_SUPERVISOR"
        seen_at_spawn.append(
            json.loads(pid_file.read_text(encoding="utf-8"))
            if pid_file.exists() else None)
        (tmp_path / "mt5_STOPPED").write_text(
            "clean stop", encoding="utf-8")

    spawn = _FakeSpawn([0], on_spawn=_on_spawn)
    rc = _supervise(mod, tmp_path, spawn)
    assert rc == 0
    assert len(seen_at_spawn) == 1
    assert seen_at_spawn[0] is not None
    assert seen_at_spawn[0]["pid"] == os.getpid()
    assert seen_at_spawn[0]["run_id"]
    assert seen_at_spawn[0]["started_at"]
    assert not (tmp_path / "mt5_SUPERVISOR").exists()


def test_supervisor_survives_spawn_failure(tmp_path, capsys):
    """R4-5: a spawn that raises must never kill the supervisor
    silently — it counts as a rapid death, is named loudly, and
    after 5 the supervisor GIVES UP loudly instead of vanishing.
    On base the exception propagates out of _supervise."""
    mod = _load_run_mt5()

    def _boom(argv, env=None):
        raise RuntimeError("boom: python binary gone")

    rc = mod._supervise([], spawn=_boom, sleep_fn=lambda s: None,
                        journal_dir=tmp_path)
    assert rc == 1
    out = capsys.readouterr().out
    assert "GIVING UP" in out
    assert "boom" in out
    assert (tmp_path / "mt5_DEATH").exists()


def test_supervisor_give_up_alerts_telegram(tmp_path, monkeypatch):
    """R4-6: the give-up path alerts to Telegram (best-effort), not
    just the console — the owner sees it in chat.  On base there is
    no alert helper at all."""
    mod = _load_run_mt5()
    calls: list = []
    monkeypatch.setattr(
        mod, "_send_supervisor_alert",
        lambda text: calls.append(text))
    spawn = _FakeSpawn([1] * 10)
    rc = _supervise(mod, tmp_path, spawn)
    assert rc == 1
    assert len(calls) == 1
    assert "GIVING UP" in calls[0] or "gave up" in calls[0]


def test_supervisor_alert_posts_to_telegram(tmp_path, monkeypatch):
    """R4-7: the alert helper POSTs to the Telegram Bot API with the
    configured token + chat, and never raises (no token = no-op)."""
    mod = _load_run_mt5()
    posted: list = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def _fake_urlopen(req, timeout=None):
        posted.append((req.full_url, req.data))
        return _Resp()

    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "tok123")
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", "-1001")
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    mod._send_supervisor_alert("MT5 supervisor: GIVING UP")
    assert len(posted) == 1
    url, data = posted[0]
    assert "tok123" in url and "sendMessage" in url
    assert b"GIVING UP" in data
    # No token: silent no-op, never raises.
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    mod._send_supervisor_alert("MT5 supervisor: GIVING UP")


def test_supervisor_survives_real_child_exit_1_deaths(tmp_path, capsys):
    """R4-8 (live E2E, real processes): real child processes dying
    with exit code 1 and no marker are restarted (attempt 3 starts)
    and after 5 rapid deaths the supervisor gives up LOUDLY — it
    never vanishes silently.  Regression guard for the loop
    hardening (R3 proved this shape; the hardening must not break
    it)."""
    mod = _load_run_mt5()

    def _real_spawn(argv, env=None):
        return subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.exit(1)"])

    rc = mod._supervise([], spawn=_real_spawn,
                        sleep_fn=lambda s: None,
                        journal_dir=tmp_path)
    assert rc == 1
    out = capsys.readouterr().out
    assert "starting engine (attempt 3)" in out
    assert "GIVING UP" in out
    assert (tmp_path / "mt5_DEATH").exists()


# ------------------------------------------------------- heartbeat phase survives


def test_previous_death_report_names_heartbeat_phase(tmp_path):
    """R4-9: when the previous run left BOTH a death marker and a
    stale heartbeat, the report names the marker AND the phase the
    engine died in (warmup:qm_d1) — on base the heartbeat is dropped
    silently and the phase is lost."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    (tmp_path / "mt5_DEATH").write_text(
        "2026-12-05T20:18:23Z hard kill: no death marker left, "
        "exit code 1, lived 36s\n", encoding="utf-8")
    _heartbeat(tmp_path, age_s=120, phase="warmup:qm_d1")
    runner._report_previous_death()
    assert any("previous run died —" in t
               and "warmup:qm_d1" in t for t in sender.texts), \
        sender.texts


# ------------------------------------------------------- qm_d1 pre-mark


_DRIVER = r'''
import json
import os
import sys
from pathlib import Path

TREE = "@@TREE@@"  # replaced with REPO_ROOT by _run_driver
sys.path.insert(0, TREE)
sys.path.insert(0, TREE + "/tests")

import numpy as np
import pandas as pd

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.executor import OrderResult, Position
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.hierarchy import TimeframeStack
from goldenswing.playbooks.qm_d1 import QMD1Playbook
from mt5_fakes import FakeMT5


class FakeExecutor:
    def __init__(self):
        self.orders = []
        self._ticket = 9000
        self._positions = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def place_order(self, request):
        self._ticket += 1
        self.orders.append({"ticket": self._ticket})
        self._positions.append(Position(
            ticket=self._ticket, symbol=request.symbol,
            direction=request.direction, volume=request.volume,
            entry_price=request.entry_ref, sl=request.stop_loss,
            tp=request.take_profit, magic=request.magic,
            alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref,
                           volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        self._positions = [p for p in self._positions
                           if p.ticket != ticket]
        return OrderResult(True, ticket=ticket)


def make_d1_frame(n=1999, seed=7):
    rng = np.random.default_rng(seed)
    rets = rng.normal(0, 15.0, size=n)
    close = 3700.0 + np.cumsum(rets)
    open_ = np.empty(n)
    open_[0] = 3700.0
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + rng.uniform(0, 6, size=n)
    low = np.minimum(open_, close) - rng.uniform(0, 6, size=n)
    idx = pd.date_range(end=pd.Timestamp("2026-12-04", tz="UTC"),
                        periods=n, freq="D")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close}, index=idx)


def main():
    out = Path(sys.argv[1])
    mode = sys.argv[2]
    out.mkdir(parents=True, exist_ok=True)
    frame = make_d1_frame()
    cfg = MT5RunnerConfig(
        journal_path=out / "mt5_journal.jsonl",
        risk_state_path=out / "mt5_risk.json",
        kill_switch_path=out / "mt5_KILL",
        news_pause_enabled=False)
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    runner = MT5Runner(cfg, feed=feed, executor=FakeExecutor())
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    calls = {"n": 0}
    orig = MT5Runner._execute_qm_d1_candidate
    if mode == "hardkill":
        def _die(self, *a, **k):
            os._exit(1)
        MT5Runner._execute_qm_d1_candidate = _die
    else:
        def _count(self, *a, **k):
            calls["n"] += 1
            return orig(self, *a, **k)
        MT5Runner._execute_qm_d1_candidate = _count
    stats = {}
    runner._warmup_step("qm_d1", runner._run_qm_d1, frame, stats,
                        source="warmup_scan")
    if mode == "count":
        seen = {}
        p = out / "candidate_instances.json"
        if p.exists():
            seen = json.loads(p.read_text(encoding="utf-8"))
        (out / "result.json").write_text(json.dumps(
            {"calls": calls["n"], "seen": seen}))
    print("DRIVER DONE mode=%s" % mode, flush=True)


if __name__ == "__main__":
    main()
'''


def _run_driver(tmp_path, mode, out_name):
    driver = tmp_path / "driver_qm_d1.py"
    driver.write_text(
        _DRIVER.replace("@@TREE@@", REPO_ROOT), encoding="utf-8")
    out = tmp_path / out_name
    env = dict(os.environ)
    env["PYTHONPATH"] = REPO_ROOT + ":" + REPO_ROOT + "/tests"
    env.pop("PYTHONNOUSERSITE", None)
    proc = subprocess.run(
        [sys.executable, str(driver), str(out), mode],
        capture_output=True, text=True, timeout=300, env=env,
        check=False)  # hardkill mode exits 1 by design
    return proc, out


def _seen(out):
    p = out / "candidate_instances.json"
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def test_qm_d1_touch_marked_before_order_leg(tmp_path):
    """R4-10 (the deterministic loop): a hard death (os._exit) inside
    the qm_d1 order leg leaves the touch marked ``dispatch_attempted``
    in the persisted seen set — on base the touch is unmarked and
    the next restart re-evaluates it and dies again."""
    proc, out = _run_driver(tmp_path, "hardkill", "run1")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    seen = _seen(out)
    assert any(v == "dispatch_attempted" for v in seen.values()), seen


def test_qm_d1_restart_skips_killing_touch(tmp_path):
    """R4-11: after the hard death, the next run SKIPS the killing
    touch (one fewer evaluation) and the other touches still reach
    their terminal disposition."""
    proc, _out = _run_driver(tmp_path, "hardkill", "run1")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    baseline_proc, baseline_out = _run_driver(
        tmp_path, "count", "baseline")
    assert baseline_proc.returncode == 0, \
        baseline_proc.stdout + baseline_proc.stderr
    baseline = json.loads(
        (baseline_out / "result.json").read_text(encoding="utf-8"))
    proc2, out2 = _run_driver(tmp_path, "count", "run1")
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    result = json.loads(
        (out2 / "result.json").read_text(encoding="utf-8"))
    assert result["calls"] == baseline["calls"] - 1, result
    # ROUND 5: the seen set now also carries the eval sentinel
    # (``eval:qm_d1`` -> ``eval_done:<last-bar>``), which is not a
    # touch disposition — scope the disposition assertions to
    # touch keys.
    touches = {k: v for k, v in result["seen"].items()
               if not k.startswith("eval:")}
    assert any(v == "dispatch_attempted"
               for v in touches.values()), result["seen"]
    assert all(v in ("terminal", "dispatch_attempted")
               for v in touches.values()), result["seen"]


def test_qm_d1_clean_run_marks_terminal(tmp_path):
    """R4-12 (guard): on a clean run every evaluated touch ends with
    its real terminal disposition — the attempt mark never leaks
    into a clean run."""
    proc, out = _run_driver(tmp_path, "count", "clean")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(
        (out / "result.json").read_text(encoding="utf-8"))
    assert result["calls"] > 0
    assert result["seen"], result
    # ROUND 5: the seen set now also carries the eval sentinel
    # (``eval:qm_d1`` -> ``eval_done:<last-bar>``), which is not a
    # touch disposition — scope to touch keys.
    touches = {k: v for k, v in result["seen"].items()
               if not k.startswith("eval:")}
    assert touches, result["seen"]
    assert all(v == "terminal" for v in touches.values()), \
        result["seen"]


def test_mark_instance_seen_overwrites_attempt_sentinel(tmp_path):
    """R4-13 (unit): _mark_instance_seen overwrites the
    dispatch_attempted sentinel with the terminal disposition, but
    never overwrites a real disposition."""
    runner = _runner(tmp_path)
    runner._mark_instance_seen("k1", "dispatch_attempted")
    runner._mark_instance_seen("k1", "terminal")
    assert runner._load_seen_instances()["k1"] == "terminal"
    runner._mark_instance_seen("k1", "path.exception")
    assert runner._load_seen_instances()["k1"] == "terminal"
    runner._mark_instance_seen("k2", "terminal")
    runner._mark_instance_seen("k2", "path.exception")
    assert runner._load_seen_instances()["k2"] == "terminal"


def test_unmark_instance_seen(tmp_path):
    """R4-14 (unit): _unmark_instance_seen removes a key from the
    in-memory set AND the persisted file (the qm_m5 friction
    stays-alive path needs it)."""
    runner = _runner(tmp_path)
    runner._mark_instance_seen("k1", "dispatch_attempted")
    assert "k1" in runner._load_seen_instances()
    runner._unmark_instance_seen("k1")
    assert "k1" not in runner._load_seen_instances()
    assert "k1" not in _seen(tmp_path)
    runner._unmark_instance_seen("k1")  # no-op, never raises
