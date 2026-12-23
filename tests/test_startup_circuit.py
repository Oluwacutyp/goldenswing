"""Startup circuit breaker + doctor (2026-12-22 systemic fix).

The restart loop used to back off 5->60s FOREVER on identical
human-action startup failures (auth -6, wedged terminal,
terminal missing, symbol unresolved), burning a full hello per
cycle and re-paging FAILED notices.  These tests are synthetic:
no MT5, no credentials, no network.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

from goldenswing.startup_circuit import (
    CIRCUIT_EXIT_CODE, HUMAN_ACTION, TRANSIENT, CircuitBreaker,
    CircuitOpen, ParkSnapshot, build_doctor_report,
    classify_failure, park_resume_reason)

AUTH = ("MT5 connect failed after 1 attempts at stage initialize "
        "(budget 150s, 12.3s elapsed): initialize failed: "
        "(-6, 'Terminal: Authorization failed') — authorization "
        "failed: the configured login/password/server were "
        "rejected (credentials off or wrong for this terminal "
        "account). Not retrying the same credentials.")
WEDGED = ("MT5 connect failed at stage initialize_probe: "
          "terminal unresponsive — initialize blocked past the "
          "20s probe bound on every candidate and the probe was "
          "killed. The terminal itself is wedged.")


def _load_run_mt5():
    path = Path(__file__).resolve().parent.parent / "scripts" \
        / "run_mt5.py"
    spec = importlib.util.spec_from_file_location("run_mt5", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _Journal:
    def __init__(self):
        self.notes = []

    def log_note(self, text):
        self.notes.append(text)


class _Runner:
    """Scripted runner: raises each scripted exception, then
    returns stats."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self.journal = _Journal()
        self._last_death = None

    def run(self, max_ticks=None):
        self.calls += 1
        if self.script:
            raise self.script.pop(0)
        return {"ticks": 1}


# ---------------------------------------------------------------
# Classification + fingerprint
# ---------------------------------------------------------------

@pytest.mark.parametrize("text,kind", [
    (AUTH, "auth_rejected"),
    (WEDGED, "terminal_wedged"),
    ("initialize failed: (-10004, 'No IPC') — No IPC: no MT5 "
     "terminal is answering", "terminal_missing"),
    ("terminal_path 'C:/MT5/terminal64.exe' does not exist; "
     "installed candidates: none found", "terminal_missing"),
    ("symbol XAUUSD not found; gold candidates absent",
     "symbol_unresolved"),
    ("symbol_select(XAUUSD) failed — explicit symbol",
     "symbol_unresolved"),
    ("terminal not connected to a broker server",
     "terminal_not_connected"),
    ("the MetaTrader5 Python package is not importable here",
     "terminal_missing"),
])
def test_human_action_classification(text, kind):
    failure = classify_failure(RuntimeError(text))
    assert failure.classification == HUMAN_ACTION
    assert failure.kind == kind
    assert failure.remedy  # exact remedy, never empty


@pytest.mark.parametrize("text", [
    "boom",
    "hello timed out after 180s",
    "MemoryError: out of memory",
    "connection reset by peer",
    "warmup MN1 copy_rates stalled",
])
def test_transient_classification(text):
    failure = classify_failure(RuntimeError(text))
    assert failure.classification == TRANSIENT
    assert failure.remedy == ""


def test_fingerprint_ignores_pid_timestamp_elapsed_attempt_login():
    a = classify_failure(RuntimeError(
        AUTH + " pid 1234 at 2026-12-22T01:02:03Z attempt 3/5 "
        "login 123456789 waited 4.0s"))
    b = classify_failure(RuntimeError(
        AUTH.replace("12.3s elapsed", "99.9s elapsed")
        + " pid 98765 at 2026-12-23T04:05:06Z attempt 1/5 "
        "login 987654321 waited 30.0s"))
    assert a.fingerprint == b.fingerprint
    # A different symbol is a different failure.
    c = classify_failure(RuntimeError(
        "symbol XAUUSD not found"))
    d = classify_failure(RuntimeError(
        "symbol XAUUSDm not found"))
    assert c.fingerprint != d.fingerprint


def test_breaker_opens_on_third_identical_and_resets():
    breaker = CircuitBreaker(threshold=3)
    auth = classify_failure(RuntimeError(AUTH))
    assert breaker.observe(auth) is False
    assert breaker.observe(auth) is False
    # Transient resets the streak.
    assert breaker.observe(
        classify_failure(RuntimeError("boom"))) is False
    assert breaker.count == 0
    assert breaker.observe(auth) is False
    # A different human fingerprint restarts the streak.
    wedged = classify_failure(RuntimeError(WEDGED))
    assert breaker.observe(wedged) is False
    assert breaker.count == 1
    assert breaker.observe(wedged) is False
    assert breaker.observe(wedged) is True


# ---------------------------------------------------------------
# Restart loop integration
# ---------------------------------------------------------------

def test_identical_auth_opens_circuit_after_3_no_4th_restart():
    mod = _load_run_mt5()
    runner = _Runner([RuntimeError(AUTH)] * 10)
    pages, sleeps = [], []
    with pytest.raises(CircuitOpen) as caught:
        mod._run_with_restart(
            runner, None, sleep_fn=sleeps.append,
            page_fn=pages.append, circuit_env={})
    assert runner.calls == 3  # no 4th restart
    assert caught.value.exit_code == CIRCUIT_EXIT_CODE == 78
    assert len(pages) == 1  # page ONCE
    assert "GS_MT5_PASSWORD" in pages[0]  # exact remedy
    assert "PARKED" in pages[0]
    assert sleeps == [5.0, 10.0]  # backoff only between 1-2, 2-3
    assert any("circuit open" in n for n in runner.journal.notes)


def test_transient_keeps_backoff_and_never_pages():
    mod = _load_run_mt5()
    runner = _Runner([RuntimeError("boom")] * 5)
    pages, sleeps = [], []
    stats = mod._run_with_restart(
        runner, None, sleep_fn=sleeps.append,
        page_fn=pages.append, circuit_env={})
    assert stats == {"ticks": 1}
    assert runner.calls == 6
    assert pages == []
    assert sleeps == [5.0, 10.0, 20.0, 40.0, 60.0]


def test_transient_between_human_failures_resets_streak():
    mod = _load_run_mt5()
    runner = _Runner([
        RuntimeError(AUTH), RuntimeError(AUTH),
        RuntimeError("boom"),
        RuntimeError(AUTH), RuntimeError(AUTH)])
    pages = []
    stats = mod._run_with_restart(
        runner, None, sleep_fn=lambda s: None,
        page_fn=pages.append, circuit_env={})
    assert stats == {"ticks": 1}
    assert pages == []


def test_owner_force_restart_disables_circuit():
    mod = _load_run_mt5()
    runner = _Runner([RuntimeError(AUTH)] * 4)
    pages = []
    stats = mod._run_with_restart(
        runner, None, sleep_fn=lambda s: None,
        page_fn=pages.append,
        circuit_env={"GS_STARTUP_FORCE_RESTART": "1"})
    assert stats == {"ticks": 1}
    assert runner.calls == 5
    assert pages == []


def test_circuit_settings_junk_is_defaults():
    mod = _load_run_mt5()
    settings = mod._circuit_settings({
        "GS_STARTUP_CIRCUIT": "banana",
        "GS_STARTUP_CIRCUIT_THRESHOLD": "nan",
        "GS_STARTUP_PARK_PROBE_S": "-5"})
    assert settings["mode"] == "park"
    assert settings["threshold"] == 3
    assert settings["park_probe_s"] == 5.0  # clamped, not crash
    assert mod._circuit_settings(
        {"GS_STARTUP_CIRCUIT": "exit"})["mode"] == "exit"


# ---------------------------------------------------------------
# Park + probe resume
# ---------------------------------------------------------------

def test_park_resume_reasons():
    base = ParkSnapshot(config_stamp=((".env", 1, 10),),
                        probe_sig=(("t", False, False),))
    assert park_resume_reason(base, base) is None
    assert park_resume_reason(base, ParkSnapshot(
        config_stamp=((".env", 2, 10),),
        probe_sig=base.probe_sig)) == "config changed"
    assert park_resume_reason(base, ParkSnapshot(
        config_stamp=base.config_stamp,
        probe_sig=(("t", True, True),))) == \
        "terminal probe changed"
    assert park_resume_reason(base, ParkSnapshot(
        config_stamp=base.config_stamp,
        probe_sig=base.probe_sig,
        forced=True)) == "owner force signal"


class _FakeProc:
    def __init__(self, returncode):
        self._rc = returncode

    def poll(self):
        return self._rc

    def terminate(self):
        pass

    def kill(self):
        pass

    def wait(self, timeout=None):
        return self._rc


def test_supervisor_parks_on_circuit_exit_and_resumes(
        tmp_path, monkeypatch):
    """Child exits 78 -> supervisor parks (no rapid give-up, no
    re-page), probe change respawns a fresh child."""
    monkeypatch.delenv("GS_STARTUP_CIRCUIT", raising=False)
    monkeypatch.delenv("GS_STARTUP_FORCE_RESTART", raising=False)
    mod = _load_run_mt5()
    spawns, alerts = [], []

    def spawn(argv, env=None, log_path=None):
        spawns.append(list(argv))
        return _FakeProc(CIRCUIT_EXIT_CODE)

    snapshots = iter([
        ParkSnapshot(probe_sig=(("t", False, False),)),
        ParkSnapshot(probe_sig=(("t", True, True),)),
        ParkSnapshot(probe_sig=(("t", False, False),)),
        ParkSnapshot(probe_sig=(("t", True, True),)),
    ])
    rc = mod._supervise(
        [], spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, alert_fn=alerts.append,
        max_attempts=2,
        park_snapshot_fn=lambda: next(snapshots))
    assert rc == 1  # max_attempts bound after 2 parked cycles
    assert len(spawns) == 2
    assert alerts == []  # child paged once; supervisor never
    assert not (tmp_path / "mt5_CIRCUIT_PARKED").exists()


def test_supervisor_circuit_exit_mode_returns_78(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_STARTUP_CIRCUIT", "exit")
    mod = _load_run_mt5()
    spawns = []

    def spawn(argv, env=None, log_path=None):
        spawns.append(list(argv))
        return _FakeProc(CIRCUIT_EXIT_CODE)

    rc = mod._supervise(
        [], spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, alert_fn=lambda text: None,
        max_attempts=5,
        park_snapshot_fn=lambda: ParkSnapshot())
    assert rc == CIRCUIT_EXIT_CODE
    assert len(spawns) == 1  # no restart loop


# ---------------------------------------------------------------
# Doctor verdict
# ---------------------------------------------------------------

def test_doctor_wedged_vs_healthy():
    wedged = build_doctor_report(
        probes=[{"path": "C:/MT5/terminal64.exe",
                 "responsive": False, "ok": False,
                 "error": "initialize probe blocked 20s and "
                          "was killed — terminal unresponsive"}],
        configured_symbol="XAUUSD", symbol_explicit=False,
        cache_state={"dir": "data/warmup_cache", "exists": True,
                     "files": 3, "newest_age_s": 3600})
    assert wedged.verdict == HUMAN_ACTION
    assert wedged.exit_code == CIRCUIT_EXIT_CODE
    assert "WEDGED" in wedged.render()
    assert "kill terminal64.exe" in wedged.render()

    healthy = build_doctor_report(
        probes=[{"path": "C:/MT5/terminal64.exe",
                 "responsive": True, "ok": True,
                 "login": 123456789,
                 "server": "Exness-MT5Trial10",
                 "connected": True,
                 "resolved_symbol": "XAUUSDm",
                 "symbols_present": ["XAUUSDm"],
                 "history_bars": 5}],
        configured_symbol="XAUUSD", symbol_explicit=False,
        configured_server="Exness-MT5Trial10",
        cache_state={"dir": "data/warmup_cache", "exists": True,
                     "files": 3, "newest_age_s": 3600,
                     "symbol_map":
                         "Exness-MT5Trial10: XAUUSD->XAUUSDm"})
    text = healthy.render()
    assert healthy.verdict == "healthy"
    assert healthy.exit_code == 0
    assert "resolved XAUUSDm" in text
    assert "history:" in text and "cache:" in text
    assert "123456789" not in text  # login masked, no creds


def test_doctor_unresolved_symbol_and_mismatch_are_human():
    report = build_doctor_report(
        probes=[{"path": None, "responsive": True, "ok": True,
                 "login": 111, "server": "Other-Server",
                 "connected": True, "resolved_symbol": None,
                 "symbols_present": [], "history_bars": None}],
        configured_symbol="XAUUSD", symbol_explicit=False,
        configured_server="Exness-MT5Trial10",
        cache_state={"dir": None})
    assert report.verdict == HUMAN_ACTION
    assert report.exit_code == CIRCUIT_EXIT_CODE
    assert "UNRESOLVED" in report.render()
    assert "MISMATCH" in report.render()


def test_feed_doctor_reuses_probes_with_synthetic_fake(tmp_path):
    from goldenswing.feed.mt5 import run_startup_doctor

    seen = {}

    def probe_fn(paths, bound, symbol_candidates=()):
        seen["candidates"] = list(symbol_candidates)
        return [{"path": paths[-1], "responsive": True,
                 "ok": True, "login": 123456789,
                 "server": "Exness-MT5Trial10",
                 "connected": True,
                 "resolved_symbol": symbol_candidates[0],
                 "symbols_present": [symbol_candidates[0]],
                 "history_bars": 5}]

    report = run_startup_doctor(
        symbol="XAUUSD", symbol_explicit=False,
        server="Exness-MT5Trial10", probe_fn=probe_fn,
        candidates_fn=lambda: ["C:/MT5/terminal64.exe"],
        cache_dir=str(tmp_path))
    # Exness profile candidate outranks bare XAUUSD.
    assert seen["candidates"][0] == "XAUUSDm"
    assert report.verdict == "healthy"
    assert "resolved XAUUSDm" in report.render()
