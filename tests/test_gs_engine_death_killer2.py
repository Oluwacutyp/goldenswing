"""GS engine death, round 2 — the claim has not landed by qm_d1
(2026-12-06).

The 05e2071c killer fix did NOT stop it live: the owner pulled it,
restarted, and the engine STILL died at warmup qm_d1, exit 1, phase
startup, no traceback, ~48-60s in. The claim's "sole-poller:" line
is ABSENT from the screenshot while every surrounding startup line
is present — the poller thread's startup claim had NOT completed by
the death. The claim starts only after the ping (~25-40s in, after
playbook warming) and costs one CIM+wmic enumeration (each
subprocess call up to a 30s timeout) plus a full re-enumeration
per killed pid — 20-120s+. The engine enters qm_d1 with the field
unclear and its killer alive, and the synchronous fallback claim
runs only AFTER all warmup evaluations. Lane 1's F1/F2 never engage
on the killer because the killer runs OLD code (heartbeat-blind);
the fix never reaches it. The fix: start the claim at t≈0 (before
the warm start) and gate the warmup evaluations on the claim
having landed, so warmup runs only on a clear field.

The rig: a real run(max_ticks=1) with a real MT5Feed + FakeMT5,
a fake Windows process table holding a STALE older engine (pid
1111) next to this engine, and a SLOW claim (2s — the CIM+wmic
cost). A hook at _warmup_step("qm_d1") plays the killer: if the
stale engine is still alive when qm_d1 starts, the death fires.

Failing-first: every [FF] test here fails on the 05e2071c base.
GUARD tests pin behaviour the fix must NOT change.
"""
import os
import time
from datetime import datetime, timedelta, timezone

import goldenswing.execution.sole_poller as _sp
from tests.test_gs_oanda_dup import _wmi_ts
from tests.test_gs_race_selfheal import _ENGINE_CMD, FakeRun, _cim_row
from tests.test_mt5_startup_progress import _runner

_STALE_PID = 1111
_CLAIM_SLEEP_S = 2.0  # the CIM+wmic enumeration cost, compressed


def _rows(*, self_pid):
    now = datetime.now(timezone.utc)
    return [
        _cim_row(_STALE_PID,
                 _wmi_ts((now - timedelta(hours=1)).timestamp()),
                 _ENGINE_CMD),
        _cim_row(self_pid, _wmi_ts(now.timestamp()), _ENGINE_CMD),
    ]


def _slow_claim(monkeypatch, fake):
    """Wrap the real claim: sleep (the enumeration cost), then run
    it against the fake process table. The runner imports the claim
    from the sole_poller module at call time, so the patched
    attribute is what the poller thread runs."""
    orig = _sp.claim_sole_poller

    def _wrapped(*args, **kwargs):
        time.sleep(_CLAIM_SLEEP_S)
        kwargs["run"] = fake
        return orig(*args, **kwargs)

    monkeypatch.setattr(_sp, "claim_sole_poller", _wrapped)


def _killer_hook(runner, fake, death):
    """At qm_d1, if the stale engine is still alive the killer
    fires: the field was never cleared before warmup."""
    orig = runner._warmup_step

    def _hooked(name, fn, *args, **kwargs):
        if name == "qm_d1" and _STALE_PID in fake.live:
            death["fired"] = True
        return orig(name, fn, *args, **kwargs)

    runner._warmup_step = _hooked


def test_claim_starts_before_warm_start(tmp_path, monkeypatch):
    """[FF] The command poller (whose thread runs the startup
    claim) must start BEFORE the warm start (history / zones /
    playbooks), not after the ping: on the base the claim starts
    at ~40s and warmup qm_d1 at ~48s, so the claim has no head
    start on the killer. After the fix the claim runs DURING the
    warm start."""
    fake = FakeRun(_rows(self_pid=os.getpid()))
    _slow_claim(monkeypatch, fake)
    runner = _runner(tmp_path)
    order = []

    orig_poller = runner._start_command_poller

    def _record_poller(stats):
        order.append("poller")
        return orig_poller(stats)

    runner._start_command_poller = _record_poller
    orig_warm = runner.feed.warm_start_all

    def _record_warm():
        order.append("warm_start")
        return orig_warm()

    runner.feed.warm_start_all = _record_warm
    runner.run(max_ticks=1)
    assert order.index("poller") < order.index("warm_start")


def test_watchdog_starts_before_warm_start(tmp_path, monkeypatch):
    """[FF] The watchdog thread must start BEFORE the warm start
    too, not only the poller: it is the only thing that can page
    a HUNG claim (the poller thread is stuck inside the claim and
    the pump does not exist yet), and the claim now runs during
    the warm start. On the base the watchdog starts after the
    ping, so a claim hung during the warm start pages nobody
    until the ping — the silence_r2 hung-claim test fails on the
    lane without this. After the fix the watchdog runs during
    the warm start."""
    fake = FakeRun(_rows(self_pid=os.getpid()))
    _slow_claim(monkeypatch, fake)
    runner = _runner(tmp_path)
    order = []

    orig_watchdog = runner._start_watchdog_thread

    def _record_watchdog():
        order.append("watchdog")
        return orig_watchdog()

    runner._start_watchdog_thread = _record_watchdog
    orig_warm = runner.feed.warm_start_all

    def _record_warm():
        order.append("warm_start")
        return orig_warm()

    runner.feed.warm_start_all = _record_warm
    runner.run(max_ticks=1)
    assert order.index("watchdog") < order.index("warm_start")


def test_warmup_qm_d1_waits_for_claim_and_stale_engine_is_dead(
        tmp_path, monkeypatch):
    """[FF] THE DEATH, reproduced: a slow claim (2s) and a stale
    older engine. On the base the claim starts after the ping and
    warmup qm_d1 runs immediately — the stale engine is still
    alive at qm_d1, so the killer fires (exit 1, phase startup,
    no traceback, at the first warmup evaluation). After the fix
    the claim starts before the warm start AND warmup waits for
    it to land, so qm_d1 runs only after the stale engine is
    dead."""
    fake = FakeRun(_rows(self_pid=os.getpid()))
    _slow_claim(monkeypatch, fake)
    runner = _runner(tmp_path)
    death = {"fired": False}
    _killer_hook(runner, fake, death)
    runner.run(max_ticks=1)
    # The claim landed (the poller thread finished it) before the
    # run returned; the stale engine must be gone by then.
    runner._tg_claim_done.wait(timeout=10.0)
    assert death["fired"] is False
    assert _STALE_PID not in fake.live
    assert fake.taskkills == [_STALE_PID]


def test_warmup_still_runs_when_claim_is_fast(tmp_path, monkeypatch):
    """GUARD: with a fast claim (no sleep) the engine still runs
    the full warmup and the pump — the gate must not swallow
    warmup when the claim lands at once. Passes on the base."""
    fake = FakeRun(_rows(self_pid=os.getpid()))
    orig = _sp.claim_sole_poller

    def _fast(*args, **kwargs):
        kwargs["run"] = fake
        return orig(*args, **kwargs)

    monkeypatch.setattr(_sp, "claim_sole_poller", _fast)
    runner = _runner(tmp_path)
    seen = []
    orig_step = runner._warmup_step

    def _record(name, fn, *args, **kwargs):
        seen.append(name)
        return orig_step(name, fn, *args, **kwargs)

    runner._warmup_step = _record
    stats = runner.run(max_ticks=1)
    assert "qm_d1" in seen
    assert stats["ticks"] == 1


def test_gate_times_out_loudly_when_claim_never_lands(tmp_path):
    """The gate is a bound, never a hang: when the poller thread
    is alive but the claim never lands, _wait_for_startup_claim
    returns False after the bound and warmup proceeds — with a
    WARNING on the console, never silence. (Direct unit check of
    the new method; the bound is 0.5s here so the test stays
    fast.)"""
    runner = _runner(tmp_path)
    import threading

    runner._tg_poller_thread = threading.Thread(
        target=lambda: time.sleep(30), daemon=True)
    runner._tg_poller_thread.start()
    assert runner._tg_claim_done.is_set() is False
    t0 = time.monotonic()
    landed = runner._wait_for_startup_claim(timeout_s=0.5)
    assert landed is False
    assert time.monotonic() - t0 < 5.0
