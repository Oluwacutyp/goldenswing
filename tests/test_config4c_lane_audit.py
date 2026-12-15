"""Config4 slice C: degenerate startup/runner config fails closed.

Direct construction, post-construction mutation, junk constructor
args, symbol/timeframe junk, reserved/ADS paths, poll intervals,
max_positions/drawdown loosening, demo-gate bypass shapes, warmup
junk reading ready, and exceptions swallowed as healthy — across
execution/runner.py, execution/mt5_runner.py, engine/runtime.py.
Scratch (tmp_path) only for every path/symlink probe.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.engine.runtime import (
    DeterministicRuntime,
    load_or_create_secret,
)
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
)
from goldenswing.execution.risk import RiskConfig
from goldenswing.execution.runner import LiveRunner, RunnerConfig
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from tests.mt5_fakes import FakeMT5


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _runner_cfg(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "journal.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "risk.json")
    kw.setdefault("kill_switch_path", tmp_path / "KILL")
    kw.setdefault("state_dir", tmp_path / "live_state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


def _mt5_cfg(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "mt5_journal.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "mt5_risk.json")
    kw.setdefault("kill_switch_path", tmp_path / "mt5_KILL")
    kw.setdefault("tick_interval", 0.001)
    kw.setdefault("poll_interval_seconds", 0.01)
    return MT5RunnerConfig(**kw)


class _FakeExecutor:
    def connect(self, **kw):
        return True, "fake connected"

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []


def _mt5_runner(tmp_path, monkeypatch, **cfg_kw):
    cfg = _mt5_cfg(tmp_path, **cfg_kw)
    feed = MT5Feed(
        MT5FeedConfig(tick_interval=0.001),
        mt5_module=FakeMT5(tick_script=[
            (2000.0, 2000.30, 0), (2000.10, 2000.40, 1)]))
    runner = MT5Runner(config=cfg, feed=feed,
                       executor=_FakeExecutor(), senders=[])
    monkeypatch.setattr(MT5Runner, "_tg_api",
                        lambda self, method, payload: {})
    monkeypatch.setattr(MT5Runner, "_get_playbooks",
                        lambda self: [])
    return runner


# ------------------------------------------- RunnerConfig construction
def test_runner_direct_construction_validated(tmp_path):
    cfg = _runner_cfg(
        tmp_path, auto_execute="yes", risk_pct=float("nan"),
        min_score=-5, paper_balance=-100, instrument="",
        fixed_lots=float("inf"), min_gap_bars=-3,
        use_confluence="false", hierarchy_required="banana")
    # Direct construction used to bypass validate() entirely:
    # auto_execute="yes" truthy, NaN risk, -5 score floor admits all.
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.01
    assert cfg.min_score == 60.0
    assert cfg.paper_balance == 10_000.0
    assert cfg.instrument == "XAUUSD"
    assert cfg.fixed_lots == 0.01
    assert cfg.min_gap_bars == 0
    assert cfg.use_confluence is False
    assert cfg.hierarchy_required is False


@pytest.mark.parametrize("attr", ["risk_pct", "paper_balance",
                                  "min_score", "fixed_lots"])
def test_runner_huge_int_never_crashes_validate(tmp_path, attr):
    # math.isfinite(10**400) raised OverflowError at startup.
    cfg = _runner_cfg(tmp_path, **{attr: 10 ** 400})
    assert math.isfinite(getattr(cfg, attr))


def test_runner_reserved_ads_paths_fall_back(tmp_path):
    cfg = RunnerConfig(
        journal_path="CON.jsonl", risk_state_path="risk.json:ads",
        kill_switch_path="NUL", state_dir="COM1",
        forecast_bundle_path="bundle.joblib:ads")
    # A NUL kill-switch path is a kill switch that can never be
    # seen; a CON journal writes to the console, not a file.
    assert cfg.journal_path.name == "trade_journal.jsonl"
    assert cfg.risk_state_path.name == "risk_state.json"
    assert cfg.kill_switch_path.name == "KILL"
    assert cfg.state_dir.name == "live_state"
    assert cfg.forecast_bundle_path is None


@pytest.mark.parametrize("bad", ["XAU/USD", "XAU:USD", "XAU\x7fUSD",
                                 "X" * 500, "XAU USD", "../XAUUSD"])
def test_runner_instrument_junk_shape(tmp_path, bad):
    assert _runner_cfg(tmp_path, instrument=bad).instrument \
        == "XAUUSD"
    assert _runner_cfg(tmp_path, instrument="XAU_USD").instrument \
        == "XAU_USD"


def test_runner_mode_junk_shape(tmp_path):
    assert _runner_cfg(tmp_path, mode="swing\x00evil").mode == "swing"
    assert _runner_cfg(tmp_path, mode="exness12").mode == "exness12"


def test_runner_nested_risk_loosening_clamped(tmp_path):
    cfg = _runner_cfg(tmp_path, risk=RiskConfig(
        max_positions=99, max_drawdown_pct=0.99,
        max_consecutive_losses=999, max_total_risk_pct=0.99))
    # Owner invariants: 3 positions, 15% drawdown halt, 6-loss halt.
    assert cfg.risk.max_positions == 3
    assert cfg.risk.max_drawdown_pct == 0.15
    assert cfg.risk.max_consecutive_losses == 6
    assert cfg.risk.max_total_risk_pct == 0.03
    # Documented explicit disables / tighter caps stand (Exness
    # paper loop: drawdown 0 = disabled, max_positions=1).
    tight = _runner_cfg(tmp_path, risk=RiskConfig(
        max_drawdown_pct=0.0, max_consecutive_losses=0,
        max_positions=1, max_total_risk_pct=0.0))
    assert tight.risk.max_drawdown_pct == 0.0
    assert tight.risk.max_positions == 1
    # Junk nested risk is the default book, never a crash later.
    assert _runner_cfg(tmp_path, risk="junk").risk.max_positions == 3
    mutated = RiskConfig()
    mutated.max_positions = 99
    mutated.max_drawdown_pct = float("nan")
    cfg2 = _runner_cfg(tmp_path, risk=mutated)
    assert cfg2.risk.max_positions == 3
    assert cfg2.risk.max_drawdown_pct == 0.15


def test_live_runner_revalidates_mutated_config(tmp_path):
    cfg = _runner_cfg(tmp_path)
    cfg.auto_execute = "yes"
    cfg.risk_pct = 5.0
    cfg.instrument = ""
    cfg.journal_path = Path("NUL.jsonl")
    runner = LiveRunner(cfg, senders=[])
    assert runner.cfg.auto_execute is False
    assert runner.cfg.risk_pct == 0.01
    assert runner.cfg.instrument == "XAUUSD"
    assert runner.cfg.journal_path.name == "trade_journal.jsonl"


@pytest.mark.parametrize("junk", ["junk", 123, ["x"]])
def test_live_runner_junk_config_type(tmp_path, junk):
    with pytest.raises(TypeError, match="RunnerConfig"):
        LiveRunner(junk, senders=[])


@pytest.mark.parametrize("junk", ["sender", 123, b"sender"])
def test_live_runner_junk_senders(tmp_path, junk):
    # A bare string used to iterate as one sender per character.
    with pytest.raises(TypeError, match="senders"):
        LiveRunner(_runner_cfg(tmp_path), senders=junk)


# --------------------------------------------- runner loop arg shapes
def test_runner_loop_arg_sanitizers():
    from goldenswing.execution.runner import (
        _live_loop_args,
        _loop_poll_interval,
        _name_set,
        _poll_commands_flag,
    )
    assert _live_loop_args(-5, "junk", None) == (20.0, 1500, None)
    assert _live_loop_args(float("nan"), 0, 3) == (20.0, 1500, 3)
    assert _live_loop_args(0, True, 3) == (20.0, 1500, 3)
    assert _live_loop_args(5, 500, 2) == (5.0, 500, 2)
    with pytest.raises(ValueError, match="max_iterations"):
        _live_loop_args(20, 1500, "junk")
    with pytest.raises(ValueError, match="max_iterations"):
        _live_loop_args(20, 1500, 0)
    # Replay feeds legitimately poll at 0; junk never sleeps raw.
    assert _loop_poll_interval(0) == 0.0
    assert _loop_poll_interval(2.5) == 2.5
    for junk in (-5, float("nan"), float("inf"), "5", True,
                 10 ** 400, None):
        assert _loop_poll_interval(junk) == 30.0
    # A bare string is ONE playbook name, never its characters.
    assert _name_set("fvg_midline") == {"fvg_midline"}
    assert _name_set(("a", "b", 3, "")) == {"a", "b"}
    assert _name_set(None) == set()
    # "false" must not compete for the shared getUpdates poller.
    assert _poll_commands_flag("false") is False
    assert _poll_commands_flag("true") is True
    assert _poll_commands_flag("banana") is True
    assert _poll_commands_flag(False) is False


def test_paper_loop_junk_poll_interval_and_flag(tmp_path,
                                                monkeypatch):
    from goldenswing.backtest.data import load_gold_h1
    df = load_gold_h1().iloc[-300:].copy()
    new_bar = df.iloc[[-1]].copy()
    new_bar.index = [df.index[-1] + pd.Timedelta(hours=1)]

    class _Feed:
        poll_interval = -5  # time.sleep(-5) used to crash the loop
        _sent = False

        def warm_start(self):
            return df

        def fetch_new(self, since):
            if self._sent:
                return df.iloc[0:0]
            self._sent = True
            return new_bar

        def poll_status(self):
            return {"ok": True, "reason": None}

    sleeps = []
    monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))
    runner = LiveRunner(_runner_cfg(tmp_path), senders=[],
                        playbooks=[])
    polled = []
    monkeypatch.setattr(
        LiveRunner, "_poll_telegram",
        lambda self: polled.append(1))
    stats = runner.run_paper_loop(
        _Feed(), max_bars=1, peers={}, poll_commands="false",
        execute_playbooks="fvg_midline", min_score=float("nan"),
        signal_gap_bars="junk")
    assert stats["bars"] == 1
    assert polled == []          # "false" never polls
    assert all(s >= 0 for s in sleeps)


def test_paper_loop_warm_junk_named(tmp_path):
    class _Feed:
        poll_interval = 0

        def warm_start(self):
            return None  # len(None) used to crash unnamed

        def fetch_new(self, since):
            return None

        def poll_status(self):
            return {"ok": True}

    runner = LiveRunner(_runner_cfg(tmp_path), senders=[],
                        playbooks=[])
    with pytest.raises(RuntimeError, match="warm start"):
        runner.run_paper_loop(_Feed(), max_bars=1, peers={},
                              poll_commands=False)


# ------------------------------------------- MT5RunnerConfig shapes
@pytest.mark.parametrize("attr", [
    "risk_pct", "tick_interval", "poll_interval_seconds",
    "monthly_target", "score_decay_floor"])
def test_mt5_huge_int_never_crashes_validate(tmp_path, attr):
    cfg = _mt5_cfg(tmp_path, **{attr: 10 ** 400})
    val = getattr(cfg, attr)
    assert val is None or math.isfinite(val)


def test_mt5_huge_int_maps_never_crash(tmp_path):
    cfg = _mt5_cfg(
        tmp_path, session_multipliers={"london": 10 ** 400},
        ladder_split=(10 ** 400, 0.2))
    assert cfg.session_multipliers["london"] == 1.0
    assert cfg.ladder_split == (0.5, 0.3, 0.2)


@pytest.mark.parametrize("bad", ["XAU/USD", "XAU:USD", "XAU\x7fUSD",
                                 "X" * 500, "../XAUUSD"])
def test_mt5_symbol_junk_shape(tmp_path, bad):
    assert _mt5_cfg(tmp_path, symbol=bad).symbol == "XAUUSD"
    assert _mt5_cfg(tmp_path, dxy_symbol=bad).dxy_symbol == "DXYm"
    assert _mt5_cfg(tmp_path, symbol="XAUUSDm").symbol == "XAUUSDm"


def test_mt5_optional_junk_paths_fall_back_not_crash(tmp_path):
    # Optional paths (deterministic/charts/thesis/hot-scalp db)
    # must not crash startup into a restart loop; core journal /
    # risk / kill paths still refuse named (fail closed).
    cfg = _mt5_cfg(
        tmp_path, deterministic_dir="COM1", charts_dir="x:ads",
        judgment_thesis_state_path="CON.json",
        hot_scalp_db_path="NUL.db", terminal_path="CON.exe")
    assert cfg.deterministic_dir is None
    assert cfg.charts_dir is None
    assert cfg.judgment_thesis_state_path is None
    assert cfg.terminal_path is None
    # hot_scalp_db_path re-derives beside the journal.
    assert cfg.hot_scalp_db_path.parent == tmp_path
    with pytest.raises(ValueError, match="reserved|ADS"):
        _mt5_cfg(tmp_path, journal_path="CON.jsonl")
    with pytest.raises(ValueError, match="reserved|ADS"):
        _mt5_cfg(tmp_path, kill_switch_path="NUL")


def test_mt5_empty_session_multipliers_defaults(tmp_path,
                                                monkeypatch):
    cfg = _mt5_cfg(tmp_path, session_multipliers={})
    assert cfg.session_multipliers["london"] == 1.0
    monkeypatch.setenv("GS_SESSION_MULTIPLIERS", "{}")
    assert MT5RunnerConfig.from_env().session_multipliers[
        "london"] == 1.0


def test_mt5_ladder_split_length_capped(tmp_path):
    cfg = _mt5_cfg(tmp_path, ladder_split=tuple([0.01] * 50))
    assert cfg.ladder_split == (0.5, 0.3, 0.2)


def test_mt5_terminal_host_junk(tmp_path):
    assert _mt5_cfg(tmp_path,
                    terminal_host="evil host\ninject"
                    ).terminal_host == "127.0.0.1"
    assert _mt5_cfg(tmp_path, terminal_host="x" * 500
                    ).terminal_host == "127.0.0.1"


def test_mt5_runner_revalidates_mutated_config(tmp_path):
    cfg = _mt5_cfg(tmp_path)
    cfg.allow_live = "yes"       # demo-gate bypass shape
    cfg.max_positions = 99
    cfg.tick_interval = 0
    cfg.poll_interval_seconds = -5
    cfg.symbol = ""
    cfg.startup_gate_enabled = "false"
    runner = MT5Runner(config=cfg, senders=[])
    assert runner.cfg.allow_live is False
    assert runner.cfg.max_positions == 3
    assert runner.cfg.tick_interval == 0.25
    assert runner.cfg.poll_interval_seconds == 30.0
    assert runner.cfg.symbol == "XAUUSD"
    assert runner.cfg.startup_gate_enabled is False


@pytest.mark.parametrize("junk", ["junk", 123, ["x"]])
def test_mt5_runner_junk_config_type(junk):
    with pytest.raises(TypeError, match="MT5RunnerConfig"):
        MT5Runner(config=junk, senders=[])


@pytest.mark.parametrize("junk", ["sender", 123, b"sender"])
def test_mt5_runner_junk_senders(tmp_path, junk):
    with pytest.raises(TypeError, match="senders"):
        MT5Runner(config=_mt5_cfg(tmp_path), senders=junk)


def test_mt5_run_max_ticks_junk_refused_early(tmp_path, monkeypatch):
    runner = _mt5_runner(tmp_path, monkeypatch)
    for junk in ("junk", -1, True, 1.5, float("nan")):
        with pytest.raises(ValueError, match="max_ticks"):
            runner.run(max_ticks=junk)


# ------------------------------------------ MT5 startup gate shapes
def test_connect_result_junk_never_reads_connected():
    from goldenswing.execution.mt5_runner import _connect_msg
    assert _connect_msg((True, "ok"), "feed") == "ok"
    for junk in [(False, "boom"), ("false", "boom"), (1, "boom"),
                 (None, "boom"), None, "ok", (True,), ()]:
        with pytest.raises(RuntimeError, match="feed connect"):
            _connect_msg(junk, "feed")


def test_warm_tfs_junk_sanitized():
    from goldenswing.execution.mt5_runner import _sanitize_warm_tfs
    assert _sanitize_warm_tfs("H1") == ("H1",)
    assert _sanitize_warm_tfs(
        ["H1", "junk", "h4", "H1", None, "M5", 3]) == ("H1", "M5")
    assert _sanitize_warm_tfs(None) == ()
    assert _sanitize_warm_tfs(123) == ()


def test_mt5_startup_feed_connect_junk_refused(tmp_path, monkeypatch):
    runner = _mt5_runner(tmp_path, monkeypatch)
    runner.feed.connect = lambda: ("false", "not really")
    with pytest.raises(RuntimeError, match="feed connect"):
        runner.run(max_ticks=1)


def test_mt5_startup_account_junk_refused_named(tmp_path,
                                                monkeypatch):
    runner = _mt5_runner(tmp_path, monkeypatch)
    runner.feed.account_state = lambda: None
    # Was AttributeError on acct.get masking the demo refusal.
    with pytest.raises(RuntimeError, match="non-demo|unreadable"):
        runner.run(max_ticks=1)


def test_mt5_startup_adopted_symbol_junk_keeps_config(
        tmp_path, monkeypatch):
    runner = _mt5_runner(tmp_path, monkeypatch)
    runner.feed.cfg.symbol = "XAU/USD"
    runner.feed.cfg.symbol_explicit = False
    runner.run(max_ticks=1)
    assert runner.cfg.symbol == "XAUUSD"


def test_mt5_warmup_junk_frame_not_ready(tmp_path, monkeypatch,
                                         capsys):
    runner = _mt5_runner(tmp_path, monkeypatch)
    real_warm_one = runner.feed.warm_one

    def warm_one(tf):
        if tf == "M5":
            return "junk-frame"  # stack.append used to crash
        return real_warm_one(tf)

    runner.feed.warm_one = warm_one
    progress = []
    monkeypatch.setattr(
        MT5Runner, "_send_startup_progress",
        lambda self, msg: progress.append(msg))
    runner.run(max_ticks=1)
    assert not any("M5 history ready (0 bars" in m
                   for m in progress)
    assert any("M5" in m and "EMPTY" in m for m in progress)


def test_det_journal_rejection_not_swallowed(tmp_path):
    runner = MT5Runner(config=_mt5_cfg(tmp_path), senders=[])
    notes = []
    runner.journal = SimpleNamespace(
        log_note=lambda msg, **kw: notes.append(msg))
    runner.deterministic = SimpleNamespace(
        journal_event=lambda kind, data, idempotency_key=None: None,
        anchor_status=lambda: {"error": None,
                               "publish_error": None})
    assert runner._det_journal("trade_opened", {}) is None
    # A rejected deterministic frame used to vanish silently.
    assert any("deterministic" in n for n in notes)
    assert runner._det_error
    status = runner.deterministic_status()
    assert status["error"]


# --------------------------------------------- DeterministicRuntime
def test_runtime_data_dir_junk_refused_before_side_effects(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for junk in ("", "   ", "NUL", "x:ads", 123, None,
                 b"det", "CON"):
        with pytest.raises((TypeError, ValueError)):
            DeterministicRuntime(junk)
    # "" used to resolve to "." and journal into the cwd.
    assert not (tmp_path / "deterministic.gsj").exists()
    assert not (tmp_path / ".engine_secret").exists()


def test_runtime_cluster_size_junk(tmp_path):
    # cluster_size<=1 commits without quorum: 0/negative/True/2.9
    # all used to read as single-node authority.
    for junk in (0, -3, True, 2.9, "3", float("nan"), 10 ** 30):
        with pytest.raises((TypeError, ValueError),
                           match="cluster_size"):
            DeterministicRuntime(tmp_path / "det",
                                 cluster_size=junk)
    rt = DeterministicRuntime(tmp_path / "det", cluster_size=3)
    assert rt.leader.cluster_size == 3


def test_runtime_node_id_junk(tmp_path):
    for junk in ("", "   ", "a\x00b", "a b", None, 123, "x" * 500):
        with pytest.raises((TypeError, ValueError), match="node_id"):
            DeterministicRuntime(tmp_path / "det", node_id=junk)


def test_runtime_secret_junk(tmp_path):
    for junk in (b"", b"   ", b"x", "a-string-secret-123456",
                 123, b"short"):
        with pytest.raises((TypeError, ValueError), match="secret"):
            DeterministicRuntime(tmp_path / "det", secret=junk)
    rt = DeterministicRuntime(
        tmp_path / "det", secret=b"  test-secret-32-bytes-long-xxxx  ")
    assert rt.secret == b"test-secret-32-bytes-long-xxxx"


def test_runtime_anchor_frames_junk(tmp_path):
    for junk in (True, 0, -1, "128", float("nan"), 10 ** 30, 2.9):
        with pytest.raises((TypeError, ValueError),
                           match="anchor_epoch_frames"):
            DeterministicRuntime(tmp_path / "det",
                                 anchor_epoch_frames=junk)


def test_runtime_epoch_term_junk_before_secret(tmp_path):
    det = tmp_path / "det"
    for kw in ({"epoch": "1"}, {"term": -1}, {"epoch": True},
               {"term": 2.9}):
        with pytest.raises((TypeError, ValueError)):
            DeterministicRuntime(det, **kw)
    # Junk authority used to leave a created secret + dir behind.
    assert not (det / ".engine_secret").exists()


def test_runtime_secret_symlink_refused(tmp_path):
    target = tmp_path / "elsewhere.txt"
    target.write_bytes(b"")
    link = tmp_path / ".engine_secret"
    link.symlink_to(target)
    # Writing the secret through a symlink truncates/chmods the
    # target; refuse named instead. Scratch-only probe.
    with pytest.raises(OSError, match="symlink"):
        load_or_create_secret(link)
    assert target.read_bytes() == b""


def test_runtime_submit_intent_junk_refused(tmp_path):
    rt = DeterministicRuntime(tmp_path / "det")
    rt.begin_live()
    for key, data in (("", {}), (None, {}), (123, {}),
                      ("k", "junk"), ("k", None), ("k", [1])):
        out = rt.submit_intent(key, data)
        assert out["action"] == "refused", (key, data, out)
    assert rt.journal.head == 1  # only reconciliation_complete
    ok = rt.submit_intent("k1", {"side": "buy"})
    assert ok["action"] == "new"


# ------------------------------------- extended shapes (redo lane)
def test_relative_paths_pinned_absolute(tmp_path, monkeypatch):
    # A relative journal/kill path resolves against whatever
    # cwd the supervisor happens to start in: pin at config
    # time so the journal cannot move / kill switch hide.
    monkeypatch.chdir(tmp_path)
    rcfg = RunnerConfig(
        journal_path="rel/journal.jsonl",
        risk_state_path="rel/risk.json",
        kill_switch_path="rel/KILL", state_dir="rel/state",
        forecast_bundle_path=None)
    assert rcfg.journal_path == tmp_path / "rel/journal.jsonl"
    assert rcfg.kill_switch_path == tmp_path / "rel/KILL"
    mcfg = _mt5_cfg(tmp_path, journal_path="rel/mt5.jsonl",
                    deterministic_dir="rel/det")
    assert mcfg.journal_path == tmp_path / "rel/mt5.jsonl"
    assert mcfg.deterministic_dir == tmp_path / "rel/det"
    rt = DeterministicRuntime("rel-det")
    assert rt.data_dir == tmp_path / "rel-det"


def test_bool_string_huge_config_args(tmp_path):
    rcfg = _runner_cfg(tmp_path, risk_pct=True,
                       paper_balance="1000", min_score="80",
                       fixed_lots=True,
                       risk=RiskConfig(max_positions=0))
    assert rcfg.risk_pct == 0.01
    assert rcfg.paper_balance == 10_000.0
    assert rcfg.min_score == 60.0
    assert rcfg.fixed_lots == 0.01
    # max_positions=0 disables the cap in RiskGuards: in the
    # runner book it is loosening, clamped to the invariant.
    assert rcfg.risk.max_positions == 3
    mcfg = _mt5_cfg(tmp_path, tick_interval=True,
                    poll_interval_seconds="30",
                    max_positions=0, risk_pct="0.02")
    assert mcfg.tick_interval == 0.25
    assert mcfg.poll_interval_seconds == 30.0
    assert mcfg.max_positions == 3
    assert mcfg.risk_pct == 0.02


def test_mt5_dangling_kill_symlink_refuses_start(
        tmp_path, monkeypatch):
    # Path.exists() follows symlinks: a dangling KILL link
    # read as absent and the engine started past the stop.
    runner = _mt5_runner(tmp_path, monkeypatch)
    runner.cfg.kill_switch_path.symlink_to(
        tmp_path / "missing-target")
    with pytest.raises(RuntimeError, match="kill switch"):
        runner.run(max_ticks=1)


def test_mt5_mutated_allow_live_demo_gate(tmp_path, monkeypatch):
    # allow_live mutated to a truthy string after construction
    # must not bypass the demo gate at run().
    runner = _mt5_runner(tmp_path, monkeypatch)
    runner.cfg.allow_live = "yes"
    runner.feed.account_state = lambda: {"trade_mode": 2}
    with pytest.raises(RuntimeError, match="non-demo"):
        runner.run(max_ticks=1)
    assert runner.cfg.allow_live is False


def test_mt5_executor_connect_junk_refused(tmp_path, monkeypatch):
    runner = _mt5_runner(tmp_path, monkeypatch)
    runner.executor.connect = lambda **kw: (1, "not really")
    with pytest.raises(RuntimeError, match="executor connect"):
        runner.run(max_ticks=1)


def test_runner_live_junk_args_and_connect(tmp_path, monkeypatch):
    import goldenswing.execution.runner as runner_mod
    from goldenswing.execution.mt5 import MT5Unavailable
    runner = LiveRunner(_runner_cfg(tmp_path), senders=[])
    with pytest.raises(ValueError, match="max_iterations"):
        runner.run_live(max_iterations="junk")
    with pytest.raises(ValueError, match="max_bars"):
        runner.run_bars(max_bars=0)
    with pytest.raises(TypeError, match="df"):
        runner.run_bars(df="junk")

    class _FakeMT5:
        def __init__(self, mt5_module=None):
            pass

        def connect(self, **kw):
            return ("false", "not really")

    monkeypatch.setattr(runner_mod, "MT5Executor", _FakeMT5)
    with pytest.raises(MT5Unavailable, match="connect"):
        runner.run_live(max_iterations=1)


def test_runtime_junk_event_and_broker_query(tmp_path):
    rt = DeterministicRuntime(tmp_path / "det")
    with pytest.raises(TypeError, match="broker_query"):
        rt.begin_live(broker_query="junk")
    rt.begin_live()
    assert rt.journal_event("", {}) is None
    assert rt.journal_event("kind", "junk") is None
    assert rt.journal_event("kind", {}, idempotency_key=123) \
        is None
    head = rt.journal.head
    rt.submit_intent("k1", {"side": "buy"})
    assert rt.journal.head == head + 1
    # force="false" is truthy: it must not force-anchor.
    assert rt.anchor_pending(force="false") == 0
    assert rt.anchor_status()["pending_frames"] >= 1


def test_runtime_secret_path_junk(tmp_path):
    for junk in (123, None, b"secret", "CON", "x:ads"):
        with pytest.raises((TypeError, ValueError)):
            load_or_create_secret(junk)


def test_det_status_junk_not_healthy(tmp_path):
    runner = MT5Runner(config=_mt5_cfg(tmp_path), senders=())
    runner.deterministic = SimpleNamespace(
        status=lambda: "junk")
    status = runner.deterministic_status()
    assert status["enabled"] is True
    assert status["error"]
