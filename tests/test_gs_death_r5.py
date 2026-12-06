"""GS live defect ROUND 5 (2026-12-05): R4 did not hold — the owner
reports the engine STILL dies at warmup qm_d1 after pulling 19a71897.

Three holes, all proven from the code (see
~/workspace/gs-death-r5-verify/WORKLOG.md):

1. THE SILENT PERSIST.  ``_persist_seen_instances`` swallows ALL
   failures (``except Exception: pass``) and ``_mark_instance_seen``
   returns None and never verifies.  If the sidecar write fails (this
   box hits disk quota constantly), R4's whole mechanism silently
   does not exist and every restart re-dies at the same touch with
   zero evidence.  The fix: the persist is VERIFIED by re-reading
   the sidecar, the mark returns bool, and a failure is LOUD
   (journal + console + death marker) with the cache rolled back.

2. THE NATIVE CANCEL BEFORE ANY MARK.  ``_pending_orders`` IS
   restored at startup (``_adopt_existing_pending`` adopts live
   broker pendings with our magic before warmup), and ``_run_qm_d1``
   calls ``_check_native_pendings("D1")`` FIRST — native
   ``executor.cancel_pending`` before any pre-mark exists.  An adopted
   pending whose invalidation was already breached dies the engine in
   the cancel with nothing marked.  The fix: the evaluation is marked
   at ENTRY (before the pending guards), and the cancel itself is
   pre-marked (``pending:cancel:<ticket>``) before the native call,
   so a restart skips the killing cancel.

3. THE EVAL-LEVEL LOOP.  Even with the per-touch mark, a death in
   the pending guards or the book mirror — both before the first
   touch's mark — leaves nothing marked.  The fix: one eval key per
   route (``eval:qm_d1`` / ``eval:qm_m5``) carrying
   ``eval_started:<last-bar-ts>`` / ``eval_done:<last-bar-ts>``; a
   restart finding ``eval_started:`` for the same last bar skips the
   whole evaluation.

Failing-first: the new-behaviour tests here fail on the 19a71897 base.
"""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    PendingOrderState,
)
from goldenswing.execution.sole_poller import claim_sole_poller
from tests.test_gs_death_r4 import _write_pid_file
from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    FakeRun,
    _cim_row,
)
from tests.test_mt5_startup_progress import _runner

# ROUND 5 fix (2026-12-05): same disease as the R4 tests — the
# lane-tree path was hardcoded.  The repo root is resolved from
# this file, so the driver always runs against the tree the tests
# run in (a hardcoded path breaks the moment the lane tree is
# deleted after the ship).
TREE = str(Path(__file__).resolve().parents[1])


def _journal_text(tmp_path):
    p = tmp_path / "mt5_journal.jsonl"
    return p.read_text(encoding="utf-8", errors="replace") \
        if p.exists() else ""


def _seen_file(tmp_path):
    p = tmp_path / "candidate_instances.json"
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _unwritable_sidecar(tmp_path):
    """Point the runner's seen sidecar at a path whose parent is a
    FILE, so every persist raises (mkdir fails)."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    return tmp_path / "blocker" / "candidate_instances.json"


# ------------------------------------------------------- R5-1: loud persist


def test_mark_instance_seen_returns_false_and_loud_on_persist_failure(
        tmp_path, capsys):
    """R5-1: a failed persist must return False and be LOUD (journal
    + console + death marker), and the cache must NOT claim the mark.
    On base the mark returns None and fails silently."""
    runner = _runner(tmp_path)
    runner._seen_instances_path = _unwritable_sidecar(tmp_path)
    assert runner._mark_instance_seen("k1", "terminal") is False
    assert "k1" not in runner._load_seen_instances()
    assert "SEEN PERSIST FAILED" in _journal_text(tmp_path)
    assert "SEEN PERSIST FAILED" in capsys.readouterr().out
    marker = tmp_path / "mt5_DEATH"
    assert marker.exists()
    assert "SEEN PERSIST FAILED" in marker.read_text(
        encoding="utf-8", errors="replace")


def test_persist_verifies_by_reread(tmp_path, monkeypatch):
    """R5-2: a write that lands torn (garbage in the tmp file) must
    be caught by the re-read verify — the mark returns False and is
    loud.  On base there is no verify step at all."""
    runner = _runner(tmp_path)
    orig_write = Path.write_text

    def _torn(self, data, *args, **kwargs):
        if self.name == "candidate_instances.tmp":
            return orig_write(self, "{torn", *args, **kwargs)
        return orig_write(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", _torn)
    assert runner._mark_instance_seen("k1", "terminal") is False
    assert "k1" not in runner._load_seen_instances()
    assert "SEEN PERSIST FAILED" in _journal_text(tmp_path)


# ------------------------------------------------------- R5-3: eval entry mark


def _d1_frame(n=1999, seed=7, end="2026-12-04"):
    rng = np.random.default_rng(seed)
    rets = rng.normal(0, 15.0, size=n)
    close = 3700.0 + np.cumsum(rets)
    open_ = np.empty(n)
    open_[0] = 3700.0
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + rng.uniform(0, 6, size=n)
    low = np.minimum(open_, close) - rng.uniform(0, 6, size=n)
    idx = pd.date_range(end=pd.Timestamp(end, tz="UTC"),
                        periods=n, freq="D")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close}, index=idx)


class _ExplodingExecutor:
    """Any native call is a test failure."""

    def __init__(self):
        self.cancel_calls: list = []

    def cancel_pending(self, ticket):
        self.cancel_calls.append(ticket)
        raise AssertionError("native cancel ran — eval was not skipped")

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []


def test_qm_d1_eval_skipped_when_previous_attempt_died_inside_it(
        tmp_path, monkeypatch):
    """R5-3: a sidecar carrying eval_started for THIS frame's last
    bar means the previous attempt died inside the evaluation — the
    restart must skip the whole evaluation (no pending guards, no
    order leg) and return [].  On base there is no entry mark and
    the route proceeds into the order leg."""
    frame = _d1_frame()
    executor = _ExplodingExecutor()
    runner = _runner(tmp_path, executor=executor)
    runner._stack = SimpleNamespace(frames={"D1": frame})
    eval_key = runner._eval_key("qm_d1", frame)
    (tmp_path / "candidate_instances.json").write_text(
        json.dumps({eval_key: "eval_started:" + str(frame.index[-1])}),
        encoding="utf-8")
    calls = {"n": 0}

    def _boom(self, *a, **k):
        calls["n"] += 1
        raise AssertionError("order leg ran — eval was not skipped")

    monkeypatch.setattr(MT5Runner, "_execute_qm_d1_candidate", _boom)
    out = runner._run_qm_d1(frame, {}, source="warmup_scan")
    assert out == []
    assert calls["n"] == 0
    assert executor.cancel_calls == []
    assert "eval skipped" in _journal_text(tmp_path).lower() \
        or "eval_started" in _journal_text(tmp_path)


def test_qm_d1_eval_reruns_when_a_touch_is_already_marked(
        tmp_path, monkeypatch):
    """R5-3c: eval_started for this last bar PLUS a marked touch
    means the previous attempt died INSIDE the touch loop — the
    per-touch skip already handles the killer, so the evaluation
    re-runs for the other touches instead of being skipped whole
    (R4-11's shape: 16 of 17 touches still evaluate on the
    restart).  On the pre-refinement code the eval is skipped
    whole and the other touches never evaluate."""
    frame = _d1_frame()
    executor = _ExplodingExecutor()
    runner = _runner(tmp_path, executor=executor)
    runner._stack = SimpleNamespace(frames={"D1": frame})
    eval_key = runner._eval_key("qm_d1", frame)
    (tmp_path / "candidate_instances.json").write_text(
        json.dumps({eval_key: "eval_started:" + str(frame.index[-1]),
                    "qm_d1:2022-01-01 00:00:00+00:00:-1:3700.00":
                        "dispatch_attempted"}),
        encoding="utf-8")
    runner._run_qm_d1(frame, {}, source="warmup_scan")
    # The eval re-ran to completion: its entry mark was
    # overwritten with eval_done, and the journal says so.
    seen = _seen_file(tmp_path)
    assert seen[eval_key] == "eval_done:" + str(frame.index[-1])
    assert "eval re-run" in _journal_text(tmp_path).lower()
    assert executor.cancel_calls == []


def test_qm_d1_eval_mark_blocks_when_persist_fails(tmp_path, capsys):
    """R5-3b: when the entry mark itself cannot be verified on disk,
    the evaluation is BLOCKED (returns [], no native calls) instead
    of entering the order leg unprotected.  On base the route
    proceeds with no mark at all."""
    frame = _d1_frame()
    executor = _ExplodingExecutor()
    runner = _runner(tmp_path, executor=executor)
    runner._stack = SimpleNamespace(frames={"D1": frame})
    runner._seen_instances_path = _unwritable_sidecar(tmp_path)
    out = runner._run_qm_d1(frame, {}, source="warmup_scan")
    assert out == []
    assert executor.cancel_calls == []
    assert "BLOCKED" in _journal_text(tmp_path) \
        or "BLOCKED" in capsys.readouterr().out


# ------------------------------------------------------- R5-4/5: cancel mark


def _breached_pending(ticket=12345):
    return PendingOrderState(
        ticket=ticket, kind="limit", direction=1, level=3700.0,
        volume=0.01, sl=3600.0, tp=None, alert_id="TEST",
        playbook="", zone=None, invalidation=5000.0,
        placed_bar=0, expiry_bar=10 ** 9, premise="h1",
        entry_clock="D1", entry_placed_bar=0,
        entry_expiry_bar=10 ** 9)


class _RecordingExecutor:
    def __init__(self, sidecar=None):
        self.cancel_calls: list = []
        self.sidecar = sidecar
        self.observed = None

    def cancel_pending(self, ticket):
        self.cancel_calls.append(ticket)
        if self.sidecar is not None and self.sidecar.exists():
            raw = json.loads(self.sidecar.read_text(
                encoding="utf-8"))
            self.observed = raw.get(f"pending:cancel:{ticket}")
        return OrderResult(True, ticket=ticket)

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []


def _small_d1_frame():
    idx = pd.date_range(end=pd.Timestamp("2026-12-04", tz="UTC"),
                        periods=10, freq="D")
    return pd.DataFrame({
        "open": [3700.0] * 10, "high": [3710.0] * 10,
        "low": [3690.0] * 10, "close": [3700.0] * 10}, index=idx)


def test_cancel_skipped_when_previous_attempt_marked(tmp_path):
    """R5-4: a sidecar carrying pending:cancel:<ticket> means the
    previous cancel attempt died before it could report — the native
    cancel must NOT run again, and the pending stays tracked, loudly.
    On base there is no cancel mark and the native call fires."""
    executor = _RecordingExecutor()
    runner = _runner(tmp_path, executor=executor)
    runner._stack = SimpleNamespace(frames={"D1": _small_d1_frame()})
    runner._pending_orders[12345] = _breached_pending()
    (tmp_path / "candidate_instances.json").write_text(
        json.dumps({"pending:cancel:12345": "cancel_attempted"}),
        encoding="utf-8")
    runner._check_native_pendings("D1", {})
    assert executor.cancel_calls == []
    assert 12345 in runner._pending_orders
    assert "cancel" in _journal_text(tmp_path).lower()
    assert "12345" in _journal_text(tmp_path)


def test_cancel_mark_present_on_disk_before_native_call(tmp_path):
    """R5-5: the cancel-attempt mark must be VERIFIED on disk BEFORE
    the native cancel_pending call runs — the executor observes it
    mid-call.  On base no mark is ever written."""
    sidecar = tmp_path / "candidate_instances.json"
    executor = _RecordingExecutor(sidecar=sidecar)
    runner = _runner(tmp_path, executor=executor)
    runner._stack = SimpleNamespace(frames={"D1": _small_d1_frame()})
    runner._pending_orders[12345] = _breached_pending()
    runner._check_native_pendings("D1", {})
    assert executor.cancel_calls == [12345]
    assert executor.observed == "cancel_attempted"
    # Clean resolution removes the mark again.
    assert "pending:cancel:12345" not in _seen_file(tmp_path)
    assert 12345 not in runner._pending_orders


def test_cancel_blocked_when_mark_cannot_be_verified(tmp_path, capsys):
    """R5-5b: when the cancel mark cannot be verified on disk, the
    native cancel must NOT run — the pending is left alone, loudly.
    On base the native call fires with no mark at all."""
    executor = _RecordingExecutor()
    runner = _runner(tmp_path, executor=executor)
    runner._stack = SimpleNamespace(frames={"D1": _small_d1_frame()})
    runner._pending_orders[12345] = _breached_pending()
    runner._seen_instances_path = _unwritable_sidecar(tmp_path)
    runner._check_native_pendings("D1", {})
    assert executor.cancel_calls == []
    assert 12345 in runner._pending_orders
    assert "SEEN PERSIST FAILED" in _journal_text(tmp_path)
    assert (tmp_path / "mt5_DEATH").exists()


# ------------------------------------------------------- R5-6: supervisor


def test_supervisor_pid_file_used_when_env_empty(tmp_path, monkeypatch):
    """R5-6 (regression guard): an EMPTY env var must fall through
    to the PID file — the supervisor is never mistaken for a
    duplicate.  Passes on base too (R4-1 covers env-unset); this
    pins the empty-string edge through the real claim path."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.setenv("GS_MT5_SUPERVISOR_PID", "")
    _write_pid_file(tmp_path, 4444)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert 4444 not in [c["pid"] for c in out["consumers"]]
    assert 4444 not in out["killed"]
    assert 4444 not in fake.taskkills
    assert 3333 in out["killed"]


# ------------------------------------------------------- R5-7/8: hard-kill E2E


_DRIVER = r'''
import json
import os
import sys
from pathlib import Path

TREE = "@@TREE@@"  # replaced with TREE by _run_driver
sys.path.insert(0, TREE)
sys.path.insert(0, TREE + "/tests")

import numpy as np
import pandas as pd

from goldenswing.execution.mt5_runner import (
    MT5Runner, MT5RunnerConfig, PendingOrderState)
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.executor import OrderResult, Position
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.hierarchy import TimeframeStack
from mt5_fakes import FakeMT5


class FakeExecutor:
    def __init__(self, mode):
        self.mode = mode
        self.orders = []
        self._ticket = 9000
        self._positions = []
        self.cancel_calls = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return []

    def cancel_pending(self, ticket):
        self.cancel_calls.append(ticket)
        if self.mode == "hardkill-cancel":
            os._exit(1)
        return OrderResult(True, ticket=ticket)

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


def make_d1_frame(n=1999, seed=7, end="2026-12-04"):
    rng = np.random.default_rng(seed)
    rets = rng.normal(0, 15.0, size=n)
    close = 3700.0 + np.cumsum(rets)
    open_ = np.empty(n)
    open_[0] = 3700.0
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + rng.uniform(0, 6, size=n)
    low = np.minimum(open_, close) - rng.uniform(0, 6, size=n)
    idx = pd.date_range(end=pd.Timestamp(end, tz="UTC"),
                        periods=n, freq="D")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close}, index=idx)


def main():
    out = Path(sys.argv[1])
    mode = sys.argv[2]
    end = sys.argv[3] if len(sys.argv) > 3 else "2026-12-04"
    out.mkdir(parents=True, exist_ok=True)
    frame = make_d1_frame(end=end)
    cfg = MT5RunnerConfig(
        journal_path=out / "mt5_journal.jsonl",
        risk_state_path=out / "mt5_risk.json",
        kill_switch_path=out / "mt5_KILL",
        news_pause_enabled=False)
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    executor = FakeExecutor(mode)
    runner = MT5Runner(cfg, feed=feed, executor=executor)
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    runner._stack.frames["D1"] = frame
    # An adopted resting pending whose invalidation (broker SL) was
    # already breached by the last closed bar: the warmup pending
    # guard fires the native cancel before any touch is evaluated.
    runner._pending_orders[12345] = PendingOrderState(
        ticket=12345, kind="limit", direction=1, level=3700.0,
        volume=0.01, sl=3600.0, tp=None, alert_id="TEST",
        playbook="", zone=None, invalidation=5000.0,
        placed_bar=0, expiry_bar=10 ** 9, premise="h1",
        entry_clock="D1", entry_placed_bar=0,
        entry_expiry_bar=10 ** 9)
    calls = {"n": 0}
    orig = MT5Runner._execute_qm_d1_candidate

    def _count(self, *a, **k):
        calls["n"] += 1
        return orig(self, *a, **k)

    MT5Runner._execute_qm_d1_candidate = _count
    stats = {}
    runner._warmup_step("qm_d1", runner._run_qm_d1, frame, stats,
                        source="warmup_scan")
    if mode != "hardkill-cancel":
        seen = {}
        p = out / "candidate_instances.json"
        if p.exists():
            seen = json.loads(p.read_text(encoding="utf-8"))
        (out / "result.json").write_text(json.dumps(
            {"cancel_calls": executor.cancel_calls,
             "execute_calls": calls["n"], "seen": seen}))
    print("DRIVER DONE mode=%s" % mode, flush=True)


if __name__ == "__main__":
    main()
'''


def _run_driver(tmp_path, mode, out_name, end="2026-12-04"):
    driver = tmp_path / "driver_qm_d1_r5.py"
    driver.write_text(
        _DRIVER.replace("@@TREE@@", TREE), encoding="utf-8")
    out = tmp_path / out_name
    env = dict(os.environ)
    env["PYTHONPATH"] = (TREE + ":" + TREE + "/tests")
    env.pop("PYTHONNOUSERSITE", None)
    proc = subprocess.run(
        [sys.executable, str(driver), str(out), mode, end],
        capture_output=True, text=True, timeout=300, env=env,
        check=False)  # hardkill mode exits 1 by design
    return proc, out


def test_qm_d1_hardkill_in_cancel_leaves_marks(tmp_path):
    """R5-7 (E2E): a hard death (os._exit) inside the native cancel
    at warmup leaves BOTH marks on disk — the eval entry mark and
    the cancel-attempt mark.  On base neither mark exists and the
    next restart re-enters the same killing cancel."""
    proc, out = _run_driver(tmp_path, "hardkill-cancel", "run1")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    seen = _seen_file(out)
    assert any(k.startswith("eval:qm_d1") and
               v.startswith("eval_started:")
               for k, v in seen.items()), seen
    assert seen.get("pending:cancel:12345") == "cancel_attempted", \
        seen


def test_qm_d1_restart_skips_killing_cancel_and_proceeds(tmp_path):
    """R5-8 (E2E): after the hard death in the cancel, the next
    restart — with a new D1 bar, so the eval mark does not fire —
    SKIPS the native cancel (0 calls) while the evaluation proceeds
    into the order leg (execute calls > 0).  On base the restart
    re-enters the cancel and dies again."""
    proc, _out = _run_driver(tmp_path, "hardkill-cancel", "run1")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    proc2, out2 = _run_driver(tmp_path, "count", "run1",
                              end="2026-12-05")
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    result = json.loads(
        (out2 / "result.json").read_text(encoding="utf-8"))
    assert result["cancel_calls"] == [], result
    assert result["execute_calls"] > 0, result


def test_qm_d1_restart_skips_whole_eval_on_same_bar(tmp_path):
    """R5-9 (E2E): after the hard death in the cancel, a restart
    with NO new D1 bar skips the whole qm_d1 evaluation (0 cancel
    calls, 0 execute calls) and exits cleanly — the engine gets
    past warmup instead of dying at the same step.  On base the
    restart re-enters the cancel and dies again."""
    proc, _out = _run_driver(tmp_path, "hardkill-cancel", "run1")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    proc2, out2 = _run_driver(tmp_path, "count", "run1",
                              end="2026-12-04")
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    result = json.loads(
        (out2 / "result.json").read_text(encoding="utf-8"))
    assert result["cancel_calls"] == [], result
    assert result["execute_calls"] == 0, result
