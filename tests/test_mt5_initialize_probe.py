"""Wedged terminal must never block hello inside initialize.

Live 2026-12-22: attach initialize blocked the full 150s
stage limit (total 294s); terminal itself hung (blank chart,
Bases rename blocked = files locked).  Candidates are probed
in sacrificial parallel subprocesses, hard-killed at a short
bound; only responsive terminals enter connect, and an
all-wedged verdict fails fast with the plain remedy.
"""
import os
import time

from goldenswing.feed import mt5 as mt5mod
from goldenswing.feed.mt5 import MT5Feed
from test_mt5_auth_attach_fallback import AuthFakeMT5, _cfg

FAKE_MT5 = '''
import time
from types import SimpleNamespace

def initialize(path=None, **kw):
    if path and "wedged" in path:
        time.sleep(3600)
    return True

def last_error():
    return (0, "ok")

def account_info():
    return SimpleNamespace(login=123456,
                           server="Exness-MT5Trial10")

def terminal_info():
    return SimpleNamespace(connected=True,
                           server="Exness-MT5Trial10")

def shutdown():
    pass
'''


def test_probe_subprocess_killed_named_second_candidate_ok(
        tmp_path, monkeypatch):
    (tmp_path / "MetaTrader5.py").write_text(FAKE_MT5)
    monkeypatch.setenv(
        "PYTHONPATH",
        str(tmp_path) + os.pathsep
        + os.environ.get("PYTHONPATH", ""))
    started = time.monotonic()
    results = mt5mod._run_initialize_probes(
        ["/tmp/wedged/terminal64.exe",
         "/tmp/good/terminal64.exe"], 2.0)
    elapsed = time.monotonic() - started
    assert elapsed < 10, elapsed
    wedged, good = results
    assert wedged["responsive"] is False
    assert "terminal unresponsive" in wedged["error"]
    assert "killed" in wedged["error"]
    assert good["responsive"] is True and good["ok"] is True
    assert good["login"] == 123456


def _probe_results(mapping):
    def run(paths, timeout_s):
        return [mapping[p] for p in paths]
    return run


def test_connect_skips_wedged_candidate(monkeypatch):
    wedged = "/tmp/wedged/terminal64.exe"
    good = "/tmp/good/terminal64.exe"
    monkeypatch.setenv("GS_MT5_PROBE", "on")
    monkeypatch.setattr(mt5mod, "_terminal_candidates",
                        lambda: [wedged, good])
    monkeypatch.setattr(mt5mod, "_run_initialize_probes",
                        _probe_results({
                            None: {"path": None,
                                   "responsive": False,
                                   "ok": False,
                                   "error": "blocked/killed",
                                   "login": None,
                                   "server": None},
                            wedged: {"path": wedged,
                                     "responsive": False,
                                     "ok": False,
                                     "error": "blocked/killed",
                                     "login": None,
                                     "server": None},
                            good: {"path": good,
                                   "responsive": True,
                                   "ok": True, "error": None,
                                   "login": 123456,
                                   "server":
                                       "Exness-MT5Trial10"},
                        }))
    fake = AuthFakeMT5(acct_login=123456)
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect()
    assert ok, msg
    assert [kw.get("path") for kw in fake.init_kwargs] == [good]


def test_all_wedged_fails_fast_named_never_initialize(
        monkeypatch):
    wedged = "/tmp/wedged/terminal64.exe"
    monkeypatch.setenv("GS_MT5_PROBE", "on")
    monkeypatch.setattr(mt5mod, "_terminal_candidates",
                        lambda: [wedged])

    def run(paths, timeout_s):
        assert timeout_s <= 20.0
        return [{"path": p, "responsive": False, "ok": False,
                 "error": "blocked/killed", "login": None,
                 "server": None} for p in paths]
    monkeypatch.setattr(mt5mod, "_run_initialize_probes", run)
    fake = AuthFakeMT5(acct_login=123456)
    started = time.monotonic()
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect()
    assert time.monotonic() - started < 10
    assert not ok
    assert "terminal unresponsive" in msg
    assert "restart MT5" in msg
    assert "kill terminal64.exe" in msg
    assert "Journal" in msg
    assert fake.initialize_calls == 0
