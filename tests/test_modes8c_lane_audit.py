"""Modes round8 slice C audit: transitions / startup / shutdown.

Mode must never drift silently across a start boundary:
duplicate or contradictory start flags refuse at the console,
an explicit demo override beats a live env, autostart can
never arm live, a persisted mode/paper/risk shape in the live
config pauses, a paper store from another mode/instrument (or
a corrupt one) refuses resume instead of importing/resetting
the book, and the composed startup path survives pandas
Copy-on-Write (owner live 2026-12-17 read-only assignment).
"""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def _load_run_mt5():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_modes8c", ROOT / "scripts" / "run_mt5.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


run_mt5 = _load_run_mt5()


# ------------------------------------------- start-flag transitions
@pytest.mark.parametrize("argv", [
    ["--journal", "a.jsonl", "--journal", "b.jsonl"],
    ["--symbol", "XAUUSD", "--symbol", "EURUSD"],
    ["--poll-commands", "--no-poll-commands"],
    ["--no-poll-commands", "--poll-commands"],
    ["--allow-live", "--no-allow-live"],
    ["--no-allow-live", "--allow-live"],
    ["--allow-live", "--allow-live"],
    ["--max-ticks", "5", "--max-ticks", "0"],
    ["--risk-pct", "0.01", "--risk-pct", "0.05"],
    ["--terminal-path", "a.exe", "--terminal-path", "b.exe"],
    ["--detach", "--detach"],
    ["--help", "--allow-live"],
    ["--allow-live", "--help"],
    ["-h", "--journal", "a.jsonl"],
])
def test_duplicate_or_contradictory_start_flags_refuse(
        argv, monkeypatch):
    started = []
    monkeypatch.setattr(run_mt5, "_supervise",
                        lambda a: started.append(a) or 0)
    monkeypatch.setattr(run_mt5, "_self_install_autostart",
                        lambda d: None)
    monkeypatch.setattr(run_mt5, "_default_spawn",
                        lambda *a, **k: started.append(a))
    monkeypatch.delenv("GS_MT5_DETACHED", raising=False)
    with pytest.raises(SystemExit) as exc:
        run_mt5.main(argv)
    assert exc.value.code == 2
    assert started == []


def test_engine_child_duplicate_flags_refuse(monkeypatch):
    started = []
    monkeypatch.setattr(run_mt5, "_run_engine",
                        lambda a: started.append(a) or 0)
    with pytest.raises(SystemExit) as exc:
        run_mt5.main(["--engine-child", "--journal", "a.jsonl",
                      "--journal", "b.jsonl"])
    assert exc.value.code == 2
    assert started == []


def test_help_alone_still_helps(capsys):
    with pytest.raises(SystemExit) as exc:
        run_mt5.main(["--help"])
    assert exc.value.code == 0
    assert "--allow-live" in capsys.readouterr().out


def test_no_allow_live_is_explicit_demo_override():
    ap = run_mt5._engine_arg_parser()
    assert ap.parse_args([]).allow_live is None
    assert ap.parse_args(["--allow-live"]).allow_live is True
    assert ap.parse_args(["--no-allow-live"]).allow_live is False
    # Env armed live; the explicit demo flag must win, the
    # absent flag leaves the env decision standing.
    cfg = SimpleNamespace(allow_live=True)
    run_mt5._apply_allow_live(cfg, False)
    assert cfg.allow_live is False
    cfg = SimpleNamespace(allow_live=True)
    run_mt5._apply_allow_live(cfg, None)
    assert cfg.allow_live is True
    cfg = SimpleNamespace(allow_live=False)
    run_mt5._apply_allow_live(cfg, True)
    assert cfg.allow_live is True


def test_legacy_token_flag_never_eats_a_mode_flag(
        tmp_path, monkeypatch):
    # A stale autostart line whose token value is missing:
    # the stripper consumed --journal as the token value, so
    # supervisor and engine journaled to different places.
    journal = str(tmp_path / "j.jsonl")
    assert run_mt5._strip_legacy_supervisor_flags(
        ["--supervisor-token", "--journal", journal]) == [
            "--journal", journal]
    assert run_mt5._strip_legacy_supervisor_flags(
        ["--supervisor-token", "abc123", "--allow-live"]) == [
            "--allow-live"]
    seen = {}
    monkeypatch.setattr(
        run_mt5, "_supervise",
        lambda a: seen.update(argv=a) or 0)
    monkeypatch.setattr(run_mt5, "_self_install_autostart",
                        lambda d: None)
    assert run_mt5.main(
        ["--supervisor-token", "--journal", journal]) == 0
    # _supervise strips legacy flags before spawning the child;
    # the journal survives that strip, so supervisor and engine
    # agree on the journal dir.
    assert run_mt5._strip_legacy_supervisor_flags(
        seen["argv"]) == ["--journal", journal]
    assert run_mt5._journal_value_from_argv(seen["argv"]) == journal


# ------------------------------------------------------- autostart
def test_autostart_start_is_never_live(monkeypatch):
    import autostart_watchdog as wd
    seen = {}

    def fake_check(name, alive, argv, cwd, journal_dir):
        seen.update(name=name, argv=list(argv))
        return "started"

    monkeypatch.setattr(wd, "check_and_start", fake_check)
    assert wd.main(["--gs"]) == 0
    assert "--no-allow-live" in seen["argv"]
    assert "--allow-live" not in seen["argv"]


def test_watchdog_refuses_allow_live_spawn(tmp_path):
    import autostart_watchdog as wd
    spawned = []
    result = wd.check_and_start(
        "GoldenSwing", False,
        [sys.executable, "run_mt5.py", "--detach",
         "--allow-live"],
        tmp_path, tmp_path,
        spawner=lambda *a, **k: spawned.append(a) or 4242)
    assert result in ("stopped", "unknown")
    assert spawned == []


# ------------------------------------- persisted mode in live config
@pytest.mark.parametrize("values", [
    {"mode": "live"}, {"mode": "real"}, {"mode": "production"},
    {"trading_mode": "live"}, {"account_mode": "real"},
    {"trade_mode": 2}, {"trade_mode": 1},
    {"environment": "production"}, {"environment": "live"},
    {"paper": False}, {"demo": False}, {"is_demo": False},
    {"is_paper": False}, {"paper_trading": False},
    {"demo_mode": False}, {"paper_mode": False},
    {"mode": "live", "paused": False},
    {"nested": {"mode": "live"}},
    {"M0DE": "live"}, {"mode_live": True},
    # Paper/risk state file dropped into the live config:
    {"balance": 12.0, "tracked": {}, "next_ticket": 5},
    {"pending_orders": []}, {"pending_closes": []},
    {"halted": True}, {"halt_causes": ["drawdown"]},
    {"consecutive_losses": 6}, {"day_start_balance": 100.0},
])
def test_persisted_mode_or_foreign_state_pauses(values):
    from goldenswing.execution.mt5_config import _clean, config_problems
    assert _clean(values)["paused"] is True, values
    assert config_problems(values), values


@pytest.mark.parametrize("values", [
    {"mode": "demo"}, {"mode": "paper"}, {"trade_mode": 0},
    {"environment": "demo"}, {"paper": True}, {"demo": True},
    {"is_demo": True}, {"demo_mode": True}, {"halted": False},
    {"paused": False, "max_layers": 2},
])
def test_safe_mode_assertions_stay_inert(values):
    from goldenswing.execution.mt5_config import _clean
    assert _clean(values)["paused"] is False, values


# ------------------------------------------------ paper resume mode
class _FakeFeed:
    def __init__(self, df, warm_bars):
        self._df = df
        self._warm_bars = warm_bars

    def warm_start(self):
        return self._df.iloc[:self._warm_bars].copy()

    def fetch_new(self, since):
        return self._df[self._df.index > since].copy()

    def poll_status(self):
        return {"ok": True, "reason": None}


def _paper_runner(tmp_path, monkeypatch, mode="swing"):
    from goldenswing.execution.runner import LiveRunner, RunnerConfig
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("GS_COLD_START", raising=False)
    cfg = RunnerConfig(
        mode=mode,
        journal_path=tmp_path / "journal.jsonl",
        risk_state_path=tmp_path / "risk.json",
        kill_switch_path=tmp_path / "KILL",
        state_dir=tmp_path / "live_state",
        forecast_bundle_path=None)
    return LiveRunner(cfg, senders=[])


def _paper_store(tmp_path, monkeypatch):
    from goldenswing.backtest.data import load_gold_h1
    full = load_gold_h1().iloc[-600:].copy()
    feed = _FakeFeed(full, warm_bars=590)
    store_dir = tmp_path / "paper_state"
    _paper_runner(tmp_path, monkeypatch).run_paper_once(
        feed, state_store_path=store_dir, peers={},
        poll_commands=False)
    return feed, store_dir


def test_paper_meta_stamps_mode(tmp_path, monkeypatch):
    _feed, store_dir = _paper_store(tmp_path, monkeypatch)
    meta = json.loads((store_dir / "meta.json").read_text())
    assert meta["mode"] == "swing"
    assert meta["instrument"] == "XAUUSD"


def test_paper_resume_mode_mismatch_refuses(tmp_path, monkeypatch):
    feed, store_dir = _paper_store(tmp_path, monkeypatch)
    paper_before = (store_dir / "paper.json").read_bytes()
    with pytest.raises(RuntimeError, match="mode"):
        _paper_runner(tmp_path, monkeypatch,
                      mode="exness12").run_paper_once(
            feed, state_store_path=store_dir, peers={},
            poll_commands=False)
    assert (store_dir / "paper.json").read_bytes() == paper_before


def test_paper_resume_instrument_mismatch_refuses(
        tmp_path, monkeypatch):
    feed, store_dir = _paper_store(tmp_path, monkeypatch)
    meta = json.loads((store_dir / "meta.json").read_text())
    meta["instrument"] = "EURUSD"
    (store_dir / "meta.json").write_text(json.dumps(meta))
    with pytest.raises(RuntimeError, match="instrument"):
        _paper_runner(tmp_path, monkeypatch).run_paper_once(
            feed, state_store_path=store_dir, peers={},
            poll_commands=False)


@pytest.mark.parametrize("victim", ["paper.json", "meta.json"])
def test_paper_resume_corrupt_state_refuses_not_resets(
        victim, tmp_path, monkeypatch):
    feed, store_dir = _paper_store(tmp_path, monkeypatch)
    (store_dir / victim).write_text("{corrupt")
    with pytest.raises(RuntimeError, match="corrupt|unreadable"):
        _paper_runner(tmp_path, monkeypatch).run_paper_once(
            feed, state_store_path=store_dir, peers={},
            poll_commands=False)
    # Evidence preserved: the corrupt file was not overwritten
    # by a silently reset book.
    assert (store_dir / victim).read_text() == "{corrupt"


# ------------------------------------------------------------ CoW
def test_composed_startup_survives_copy_on_write():
    with pd.option_context("mode.copy_on_write", True):
        n = 3000
        idx = pd.date_range("2026-01-01", periods=n, freq="h",
                            tz="UTC")
        base = 3700 + np.sin(np.arange(n) / 50.0) * 20
        df = pd.DataFrame(
            {"open": base, "high": base + 2, "low": base - 2,
             "close": base + 1, "volume": 100.0,
             "real_volume": 0.0, "spread": 24.0}, index=idx)
        df.loc[df.index[5], "volume"] = -3
        before = df.copy(deep=True)
        from goldenswing.feed.mt5 import MT5Feed
        clean = MT5Feed._clean_bars(df)
        assert (clean["volume"] >= 0).all()
        from goldenswing.live.derived_frames import derive_owned_new
        m1 = df.copy(deep=True)
        m1.index = pd.date_range("2026-01-01", periods=n,
                                 freq="min", tz="UTC")
        derived = derive_owned_new(
            {"H1": clean, "M1": m1}, {"H2": None, "M3": None})
        assert derived["H2"].shape[0] > 1000
        assert derived["M3"].shape[0] > 500
        from goldenswing.features.engine import read_and_featurize
        from goldenswing.reader.reader import MarketReader
        assert len(MarketReader().read(clean)) == len(clean)
        assert len(read_and_featurize(clean, {})) == len(clean)
        pd.testing.assert_frame_equal(df, before)


def test_composed_autostart_env_live_falls_to_demo(monkeypatch):
    # .env armed GS_MT5_ALLOW_LIVE=1; the autostart argv's
    # explicit demo flag is the safest transition and wins.
    import autostart_watchdog as wd
    seen = {}
    monkeypatch.setattr(
        wd, "check_and_start",
        lambda name, alive, argv, cwd, jd: seen.update(
            argv=list(argv)) or "started")
    assert wd.main(["--gs"]) == 0
    args = run_mt5._engine_arg_parser().parse_args(
        [a for a in seen["argv"]
         if a.startswith("--") and a != "--detach"])
    cfg = SimpleNamespace(allow_live=True)  # env said live
    run_mt5._apply_allow_live(cfg, args.allow_live)
    assert cfg.allow_live is False
