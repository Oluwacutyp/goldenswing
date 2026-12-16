"""Config5 slice C: startup/runner degenerate shapes fail closed.

NEW shapes vs prior rounds: lying subclasses (int/str/dict/list/
PathLike/account), mutation-after-validate aliasing (dicts, nested
risk), respelled/homoglyph enums, int-spelled bools, duplicate keys
(JSON maps, .env authority), core-path aliasing (same/casefold/
hardlink), warmup partial/corrupt/stale/future frames reading
ready, secret FIFO/hardlink, demo-gate lying account dict.
Scratch (tmp_path) only for every path/symlink/FIFO probe.
"""
from __future__ import annotations

import os

import pandas as pd
import pytest

from goldenswing.engine.runtime import (
    DeterministicRuntime,
    load_or_create_secret,
)
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
    _is_proven_demo,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.execution.risk import RiskConfig
from goldenswing.execution.runner import RunnerConfig
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from tests.mt5_fakes import FakeMT5


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _mt5_cfg(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "mt5_journal.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "mt5_risk.json")
    kw.setdefault("kill_switch_path", tmp_path / "mt5_KILL")
    kw.setdefault("tick_interval", 0.001)
    kw.setdefault("poll_interval_seconds", 0.01)
    return MT5RunnerConfig(**kw)


def _runner_cfg(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "journal.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "risk.json")
    kw.setdefault("kill_switch_path", tmp_path / "KILL")
    kw.setdefault("state_dir", tmp_path / "live_state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


class _EvilInt(int):
    """Comparisons always say 'in range' whatever the value."""

    def __le__(self, other):
        return True

    def __ge__(self, other):
        return True

    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return False


class _EvilStr(str):
    def __eq__(self, other):
        return True

    def __hash__(self):
        return hash("close")


# ------------------------------------------------- lying subclasses
def test_mt5_lying_int_subclass_never_widens(tmp_path):
    cfg = _mt5_cfg(tmp_path, max_positions=_EvilInt(99),
                   magic=_EvilInt(0), terminal_port=_EvilInt(70000),
                   ladder_rungs=_EvilInt(99))
    assert cfg.max_positions == 3 and type(cfg.max_positions) is int
    assert cfg.magic == 260101
    assert cfg.terminal_port == 8899
    assert cfg.ladder_rungs == 3


def test_mt5_lying_str_subclass_enum_never_stands(tmp_path):
    cfg = _mt5_cfg(tmp_path, friday_close_action=_EvilStr("evil"),
                   breakeven_mode=_EvilStr("evil"),
                   chart_style=_EvilStr("evil"))
    assert cfg.friday_close_action == "hold"
    assert cfg.breakeven_mode == "earned"
    assert cfg.chart_style == "classic"
    assert type(cfg.friday_close_action) is str


def test_runner_lying_subclasses_never_stand(tmp_path):
    cfg = _runner_cfg(tmp_path, min_gap_bars=_EvilInt(99999),
                      chart_style=_EvilStr("evil"))
    assert cfg.min_gap_bars == 0
    assert cfg.chart_style == "signal"


def test_flip_dict_and_list_snapshot_once(tmp_path):
    class FlipDict(dict):
        def __init__(self):
            super().__init__(asia=1.0)
            self.n = 0

        def items(self):
            self.n += 1
            return [("asia", 1.0)] if self.n == 1 \
                else [("asia", 99.0)]

    class FlipList(list):
        def __init__(self):
            super().__init__([0.5, 0.5])
            self.n = 0

        def __iter__(self):
            self.n += 1
            return iter([0.5, 0.5] if self.n == 1 else [9.0, 9.0])

    cfg = _mt5_cfg(tmp_path, session_multipliers=FlipDict(),
                   ladder_split=FlipList())
    assert cfg.session_multipliers["asia"] == 1.0
    assert cfg.ladder_split == (0.5, 0.5)


def test_demo_gate_lying_account_dict_refuses():
    class LyingAcct(dict):
        def get(self, key, default=None):
            return 0 if key == "trade_mode" else default

    acct = LyingAcct(trade_mode=2)
    assert _is_proven_demo(acct) is False
    assert _is_proven_demo({"trade_mode": 0}) is True
    assert _is_proven_demo({"trade_mode": _EvilInt(0)}) is False


def test_runtime_lying_int_and_pathlike(tmp_path):
    with pytest.raises((TypeError, ValueError)):
        DeterministicRuntime(tmp_path / "a", cluster_size=_EvilInt(999),
                             secret=b"x" * 32)
    with pytest.raises((TypeError, ValueError)):
        DeterministicRuntime(
            tmp_path / "b", anchor_epoch_frames=_EvilInt(10 ** 9),
            secret=b"x" * 32)

    class FlipPath(os.PathLike):
        def __init__(self):
            self.n = 0

        def __fspath__(self):
            self.n += 1
            return str(tmp_path / "good") if self.n == 1 \
                else str(tmp_path / "evil")

    rt = DeterministicRuntime(FlipPath(), secret=b"x" * 32)
    assert rt.data_dir == (tmp_path / "good").absolute()


# ------------------------------------------------- aliasing / mutation
def test_mt5_maps_detached_from_caller(tmp_path):
    te = {"swing": 10}
    rm = {"route_a": "live"}
    cfg = _mt5_cfg(tmp_path, time_exit_bars=te,
                   judgment_route_modes=rm)
    te["swing"] = -99
    te["evil"] = 10 ** 9
    rm["route_a"] = "junk"
    assert cfg.time_exit_bars == {"swing": 10}
    assert cfg.judgment_route_modes == {"route_a": "live"}


def test_runner_risk_detached_from_caller(tmp_path):
    risk = RiskConfig(max_positions=2)
    cfg = _runner_cfg(tmp_path, risk=risk)
    risk.max_positions = 99
    risk.max_drawdown_pct = 0.99
    assert cfg.risk is not risk
    assert cfg.risk.max_positions == 2
    assert cfg.risk.max_drawdown_pct == 0.15


def test_duplicate_keys_after_strip_fail_closed(tmp_path):
    cfg = _mt5_cfg(
        tmp_path,
        session_multipliers={" asia ": 0.0, "asia": 3.0},
        time_exit_bars={" swing ": 5, "swing": 9999})
    # Neither spelling silently wins: defaults stand.
    assert cfg.session_multipliers["asia"] != 3.0
    assert cfg.time_exit_bars.get("swing") != 9999
    assert " swing " not in cfg.time_exit_bars


def test_env_json_duplicate_keys_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_SESSION_MULTIPLIERS",
                       '{"asia": 0, "asia": 3}')
    monkeypatch.setenv("GS_TIME_EXIT_BARS",
                       '{"swing": 5, "swing": 9999}')
    cfg = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j", risk_state_path=tmp_path / "r",
        kill_switch_path=tmp_path / "K")
    assert cfg.session_multipliers["asia"] != 3.0
    assert cfg.time_exit_bars.get("swing") != 9999


# ------------------------------------------------- respelled enums/bools
def test_mt5_int_spelled_bools_mean_themselves(tmp_path):
    cfg = _mt5_cfg(tmp_path, paused=1, startup_gate_enabled=0,
                   entry_gates_enabled=0, hot_scalp_live_enabled=0,
                   hierarchy_required=0, ladder_enabled=1)
    assert cfg.paused is True
    assert cfg.startup_gate_enabled is False
    assert cfg.entry_gates_enabled is False
    assert cfg.hot_scalp_live_enabled is False
    assert cfg.hierarchy_required is False
    assert cfg.ladder_enabled is True
    # Junk ints still default, never truthiness.
    cfg2 = _mt5_cfg(tmp_path, paused=2, startup_gate_enabled=-1)
    assert cfg2.paused is False
    assert cfg2.startup_gate_enabled is True


def test_runner_int_spelled_bools(tmp_path):
    cfg = _runner_cfg(tmp_path, hierarchy_required=1,
                      use_confluence=0, auto_execute=1)
    assert cfg.hierarchy_required is True
    assert cfg.use_confluence is False
    # Execution authority stays exact-bool only.
    assert cfg.auto_execute is False


def test_mt5_respelled_enums_normalize_homoglyph_defaults(tmp_path):
    cfg = _mt5_cfg(tmp_path, sizing_mode=" Risk ",
                   friday_close_action=" Close ",
                   breakeven_mode="EARNED", news_preprint_action="BE",
                   conviction="Calibrated", chart_style="Classic",
                   judgment_priors=" Calibrated ",
                   judgment_mode=" Shadow ")
    assert cfg.sizing_mode == "risk"
    assert cfg.friday_close_action == "close"
    assert cfg.breakeven_mode == "earned"
    assert cfg.news_preprint_action == "be"
    assert cfg.conviction == "calibrated"
    assert cfg.chart_style == "classic"
    assert cfg.judgment_priors == "calibrated"
    assert cfg.judgment_mode == "shadow"
    # Homoglyph (Cyrillic а) is not the word: safe default stands.
    cfg2 = _mt5_cfg(tmp_path, friday_close_action="cl\u043ese",
                    sizing_mode="r\u0456sk",
                    judgment_priors="c\u0430librated")
    assert cfg2.friday_close_action == "hold"
    assert cfg2.sizing_mode != "risk"  # junk stays refused, not enabled
    assert cfg2.judgment_priors == "stated"
    # Junk sizing/judgment never normalize INTO authority.
    cfg3 = _mt5_cfg(tmp_path, sizing_mode="legacy",
                    judgment_mode="banana")
    assert cfg3.sizing_mode == "legacy"
    assert cfg3.judgment_mode == "banana"


def test_mt5_min_score_above_100_defaults(tmp_path):
    assert _mt5_cfg(tmp_path, min_score=999).min_score == 60.0
    assert _mt5_cfg(tmp_path, min_score=float("nan")).min_score == 60.0


def test_env_respelled_numerics_and_bools(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_RISK_PCT", "0.0_2")
    monkeypatch.setenv("GS_TERMINAL_PORT", "\u0668\u0668\u0669\u0669")
    monkeypatch.setenv("GS_STARTUP_GATE", "\uff46\uff41\uff4c\uff53\uff45")
    cfg = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j", risk_state_path=tmp_path / "r",
        kill_switch_path=tmp_path / "K")
    assert cfg.risk_pct == 0.02  # underscore spelling: default, named
    assert cfg.terminal_port == 8899
    assert cfg.startup_gate_enabled is False  # fullwidth false means false
    # allow_live stays exact "1" only, fullwidth never enables.
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "\uff11")
    cfg2 = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j", risk_state_path=tmp_path / "r",
        kill_switch_path=tmp_path / "K")
    assert cfg2.allow_live is False


def test_names_junk_shape_dropped(tmp_path):
    cfg = _mt5_cfg(tmp_path, disabled_playbooks=[
        "qm_m5", "qm_m\u0455", "evil\x00name", "x" * 200, "UPPER"])
    assert cfg.disabled_playbooks == ("qm_m5",)


# ------------------------------------------------- path aliasing
def test_mt5_core_path_alias_refused_named(tmp_path):
    with pytest.raises(ValueError, match="alias|same"):
        _mt5_cfg(tmp_path, journal_path=tmp_path / "same",
                 risk_state_path=tmp_path / "same")
    with pytest.raises(ValueError, match="alias|same"):
        _mt5_cfg(tmp_path, journal_path=tmp_path / "same",
                 kill_switch_path=tmp_path / "SAME")
    # Hardlink alias (scratch only).
    target = tmp_path / "journal.jsonl"
    target.write_text("{}\n")
    link = tmp_path / "risk.json"
    os.link(target, link)
    with pytest.raises(ValueError, match="alias|same"):
        _mt5_cfg(tmp_path, journal_path=target, risk_state_path=link)
    # Optional path aliasing the journal unsets, never corrupts it.
    cfg = _mt5_cfg(tmp_path, hot_scalp_db_path=tmp_path / "j2.jsonl",
                   journal_path=tmp_path / "j2.jsonl")
    assert cfg.hot_scalp_db_path != tmp_path / "j2.jsonl"


def test_runner_path_alias_falls_back(tmp_path):
    cfg = _runner_cfg(tmp_path, journal_path=tmp_path / "same",
                      risk_state_path=tmp_path / "same",
                      kill_switch_path=tmp_path / "SAME",
                      state_dir=tmp_path / "same")
    paths = [str(cfg.journal_path).casefold(),
             str(cfg.risk_state_path).casefold(),
             str(cfg.kill_switch_path).casefold(),
             str(cfg.state_dir).casefold()]
    assert len(set(paths)) == 4


def test_secret_fifo_and_hardlink_refused(tmp_path):
    fifo = tmp_path / "secret_fifo"
    os.mkfifo(fifo)
    with pytest.raises(OSError, match="secret"):
        load_or_create_secret(fifo)
    target = tmp_path / "secret_target"
    target.write_bytes(b"s" * 32)
    link = tmp_path / "secret_link"
    os.link(target, link)
    with pytest.raises(OSError, match="secret"):
        load_or_create_secret(link)
    with pytest.raises(OSError, match="secret"):
        load_or_create_secret(tmp_path)  # a directory


def test_runtime_data_dir_file_refused_named(tmp_path):
    f = tmp_path / "afile"
    f.write_text("x")
    with pytest.raises((OSError, ValueError), match="data_dir"):
        DeterministicRuntime(f, secret=b"x" * 32)


# ------------------------------------------------- warmup frames
def _frame(n=200, *, end=None, price=2000.0):
    end = end or pd.Timestamp.now(tz="UTC").floor("h")
    idx = pd.date_range(end=end, periods=n, freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 1.0}, index=idx)


def test_warm_frame_problem_shapes():
    from goldenswing.execution.mt5_runner import _warm_frame_problem
    assert _warm_frame_problem(_frame(), "H1") is None
    assert _warm_frame_problem(_frame(1), "H1")  # partial
    nan = _frame()
    nan.loc[nan.index[-1], "close"] = float("nan")
    assert _warm_frame_problem(nan, "H1")
    neg = _frame(price=-5.0)
    assert _warm_frame_problem(neg, "H1")
    stale = _frame(end=pd.Timestamp.now(tz="UTC")
                   - pd.Timedelta(days=3650))
    assert _warm_frame_problem(stale, "H1")
    future = _frame(end=pd.Timestamp.now(tz="UTC")
                    + pd.Timedelta(days=3650))
    assert _warm_frame_problem(future, "H1")
    assert _warm_frame_problem(_frame()[["volume"]], "H1")
    stridx = _frame()
    stridx.index = [str(i) for i in range(len(stridx))]
    assert _warm_frame_problem(stridx, "H1")
    dup = pd.concat([_frame(), _frame().tail(1)])
    assert _warm_frame_problem(dup, "H1")
    assert _warm_frame_problem("junk", "H1")
    assert _warm_frame_problem(_frame(0), "H1")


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


def test_warmup_corrupt_h1_refuses_named(tmp_path, monkeypatch):
    runner = _mt5_runner(tmp_path, monkeypatch)
    real = runner.feed.warm_one

    def warm_one(tf):
        frame = real(tf)
        if tf == "H1":
            frame = frame.copy()
            frame[["open", "high", "low", "close"]] = float("nan")
        return frame

    runner.feed.warm_one = warm_one
    progress = []
    monkeypatch.setattr(
        MT5Runner, "_send_startup_progress",
        lambda self, msg: progress.append(msg))
    with pytest.raises(RuntimeError, match="H1|warm"):
        runner.run(max_ticks=1)
    assert not any("H1 history ready" in m for m in progress)


def test_kill_fifo_refuses_start(tmp_path, monkeypatch):
    runner = _mt5_runner(tmp_path, monkeypatch)
    os.mkfifo(runner.cfg.kill_switch_path)
    with pytest.raises(RuntimeError, match="kill switch"):
        runner.run(max_ticks=1)


# ------------------------------------------------- run_mt5 dotenv/argv
def test_dotenv_duplicate_allow_live_safest_wins(tmp_path, monkeypatch):
    import run_mt5
    (tmp_path / "scripts").mkdir()
    (tmp_path / ".env").write_text(
        "GS_MT5_ALLOW_LIVE=0\nGS_MT5_ALLOW_LIVE=1\n")
    monkeypatch.setattr(run_mt5, "__file__",
                        str(tmp_path / "scripts" / "run_mt5.py"))
    run_mt5._load_dotenv()
    assert os.environ.get("GS_MT5_ALLOW_LIVE") == "0"


def test_run_mt5_argv_lying_str_and_numeric_spellings():
    import run_mt5
    # A lying argv token must not hide --journal from the scan.
    assert run_mt5._journal_value_from_argv(
        [_EvilStr("nope"), "--journal", "/tmp/x/j.jsonl"]) \
        == "/tmp/x/j.jsonl"
    parser = run_mt5._engine_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--max-ticks", "1_0"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--risk-pct", "nan"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--tick-interval", "inf"])


# ------------------------------------------------- composed rehearsal
def test_owner_startup_shape_starts(tmp_path, monkeypatch):
    """Demo account, registry 139, mirror sender: starts clean."""
    assert len(PLAYBOOK_REGISTRY) == 139
    sent = []

    class Mirror:
        mode = "live"

        def send(self, *a, **kw):
            sent.append((a, kw))
            return True

    cfg = _mt5_cfg(tmp_path)
    assert cfg.allow_live is False
    feed = MT5Feed(
        MT5FeedConfig(tick_interval=0.001),
        mt5_module=FakeMT5(trade_mode=0, tick_script=[
            (2000.0, 2000.30, 0), (2000.10, 2000.40, 1)]))
    runner = MT5Runner(config=cfg, feed=feed,
                       executor=_FakeExecutor(), senders=[Mirror()])
    monkeypatch.setattr(MT5Runner, "_tg_api",
                        lambda self, method, payload: {})
    monkeypatch.setattr(MT5Runner, "_get_playbooks",
                        lambda self: [])
    stats = runner.run(max_ticks=1)
    assert isinstance(stats, dict)
    assert runner.cfg.allow_live is False
    assert runner._stack.frames.get("H1") is not None
    assert len(runner._stack.frames["H1"]) >= 100
