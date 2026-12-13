"""Warmup-resume lane: cache validity + restart adoption.

Simulated restarts, failing-first on main d54c191:
- corrupt / future / torn / other-server warmup cache was served
  as truth (feed-lane bar cleaning bypassed by the cache path);
- a stale cache with an empty delta was served silently;
- startup adoption overwrote an already-tracked position's
  management state (in-process restart);
- an adopted pending lost its playbook (entry clock H1 whatever
  clock it fired on).
"""
import json

import numpy as np
import pandas as pd
from mt5_fakes import FakeMT5

from goldenswing.execution.mt5 import PendingOrder, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig


def _feed(cache_dir, **kw):
    return MT5Feed(
        MT5FeedConfig(warmup_cache_dir=str(cache_dir), **kw),
        mt5_module=FakeMT5(tick_script=[(2000.0, 2000.30, 0)]))


def _seeded(tmp_path, **kw):
    feed = _feed(tmp_path, **kw)
    frame = feed.warm_one("H1")
    assert len(frame) > 100
    return feed, frame


def _paths(tmp_path):
    return (tmp_path / "XAUUSD_H1.csv", tmp_path / "XAUUSD_H1.json")


def test_corrupt_cache_bars_never_served(tmp_path):
    _seeded(tmp_path)
    csv, _ = _paths(tmp_path)
    df = pd.read_csv(csv, index_col=0, parse_dates=True)
    df.iloc[-2, df.columns.get_loc("high")] = np.inf
    df.iloc[-3, df.columns.get_loc("low")] = -5.0
    df.iloc[-4, df.columns.get_loc("close")] = np.nan
    df.to_csv(csv)
    loaded = _feed(tmp_path)._load_warmup_cache("H1")
    if loaded is not None:  # cleaned or refused — never corrupt
        assert np.isfinite(loaded[["open", "high", "low",
                                    "close"]].to_numpy()).all()
        assert (loaded[["open", "high", "low", "close"]] > 0).all().all()
    warm = _feed(tmp_path).warm_one("H1")
    assert np.isfinite(warm[["open", "high", "low",
                              "close"]].to_numpy()).all()
    assert (warm[["open", "high", "low", "close"]] > 0).all().all()


def test_missing_column_cache_refused(tmp_path):
    _seeded(tmp_path)
    csv, _ = _paths(tmp_path)
    df = pd.read_csv(csv, index_col=0, parse_dates=True)
    df.drop(columns=["close"]).to_csv(csv)
    assert _feed(tmp_path)._load_warmup_cache("H1") is None


def test_future_cache_refused(tmp_path):
    _seeded(tmp_path)
    csv, side = _paths(tmp_path)
    df = pd.read_csv(csv, index_col=0, parse_dates=True)
    df.index = pd.DatetimeIndex(df.index) + pd.Timedelta(days=30)
    df.to_csv(csv)
    meta = json.loads(side.read_text())
    meta["last_bar"] = str(df.index[-1])
    side.write_text(json.dumps(meta))
    assert _feed(tmp_path)._load_warmup_cache("H1") is None


def test_torn_pair_cache_refused(tmp_path):
    """Crash between the csv and sidecar replaces: sidecar
    describes a different frame than the csv holds."""
    _seeded(tmp_path)
    _, side = _paths(tmp_path)
    meta = json.loads(side.read_text())
    meta["last_bar"] = "1999-01-01 00:00:00+00:00"
    side.write_text(json.dumps(meta))
    assert _feed(tmp_path)._load_warmup_cache("H1") is None


def test_other_server_cache_refused(tmp_path):
    _seeded(tmp_path, server="BrokerA-Live")
    assert _feed(tmp_path,
                 server="BrokerB-Live")._load_warmup_cache("H1") is None
    assert _feed(tmp_path,
                 server="BrokerA-Live")._load_warmup_cache("H1") is not None


def test_stale_cache_empty_delta_full_fetch(tmp_path):
    """Cache last bar 60d old and the delta window returns
    nothing: the stale frame must NOT be served as warmup —
    full fetch instead."""
    _, frame = _seeded(tmp_path)
    csv, side = _paths(tmp_path)
    df = pd.read_csv(csv, index_col=0, parse_dates=True)
    df.index = pd.DatetimeIndex(df.index) - pd.Timedelta(days=60)
    df.to_csv(csv)
    meta = json.loads(side.read_text())
    meta["last_bar"] = str(df.index[-1])
    side.write_text(json.dumps(meta))
    feed = _feed(tmp_path)
    feed.bars_range = lambda tf, a, b: frame.iloc[0:0]
    warm = feed.warm_one("H1")
    age_days = (pd.Timestamp.now(tz="UTC") - warm.index[-1]).days
    assert age_days < 7, f"stale cache served (last bar {age_days}d old)"


def test_fresh_cache_empty_delta_still_served(tmp_path):
    """Weekend shape: cache is fresh, delta empty — resume from
    cache, no full fetch needed."""
    _, frame = _seeded(tmp_path)
    feed = _feed(tmp_path)
    feed.bars_range = lambda tf, a, b: frame.iloc[0:0]
    calls = []
    orig = feed.bars
    feed.bars = lambda *a, **k: calls.append(a) or orig(*a, **k)
    warm = feed.warm_one("H1")
    assert len(warm) == len(frame)
    assert not calls, "fresh cache must not trigger a full fetch"


# ------------------------------------------------------------- adoption

class _Exec:
    def __init__(self, positions=(), pendings=()):
        self._positions = list(positions)
        self._pendings = list(pendings)

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL")
    return MT5Runner(cfg, feed=None, executor=_Exec(), senders=[])


def test_adopt_existing_never_overwrites_tracked(tmp_path):
    """In-process restart: startup adoption runs again over a
    position already under management — its state (partial
    book, layers) must survive, not reset to a bare adoption."""
    runner = _runner(tmp_path)
    pos = runner.tick_manager.adopt(
        ticket=42, symbol="XAUUSD", direction=1, volume=0.02,
        entry_price=2000.0, sl=1990.0, alert_id="MT5-owner_shape-1")
    pos.partial_done = False
    pos.no_partial = False
    runner._adopt_existing(_Exec(positions=[Position(
        ticket=42, symbol="XAUUSD", direction=1, volume=0.02,
        entry_price=2000.0, sl=1995.0, tp=None,
        magic=runner.cfg.magic, alert_id="MT5-owner_shape-1")]))
    after = runner.tick_manager.position(42)
    assert after is pos, "tracked position state was overwritten"
    assert after.no_partial is False


def test_adopted_pending_recovers_playbook_clock(tmp_path):
    """A resting M5-trigger pending adopted at restart keeps its
    playbook (from the alert_id) so validity judges it on its
    own clock, not H1."""
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    runner = _runner(tmp_path)
    # a registered playbook whose trigger clock is not H1
    from goldenswing.execution.mt5_runner import _trigger_tf_of
    pb = next((n for n in PLAYBOOK_NAMES
               if _trigger_tf_of(n) not in (None, "H1")), None)
    assert pb, "no non-H1 trigger playbook registered"
    order = PendingOrder(
        ticket=77, symbol="XAUUSD", kind="limit", direction=1,
        price=1990.0, volume=0.01, sl=1980.0, tp=2010.0,
        magic=runner.cfg.magic,
        alert_id=f"MT5-{pb}-2026-12-12 10:00:00+00:00")
    runner._adopt_existing_pending(_Exec(pendings=[order]))
    state = runner._pending_orders[77]
    assert state.playbook == pb
    assert state.entry_clock == _trigger_tf_of(pb)


def test_adopt_rejects_degenerate_broker_rows(tmp_path):
    """NaN/zero volume or entry from the broker never becomes a
    tracked position managed against phantom geometry."""
    runner = _runner(tmp_path)
    runner._adopt_existing(_Exec(positions=[
        Position(ticket=1, symbol="XAUUSD", direction=1,
                 volume=float("nan"), entry_price=2000.0, sl=1990.0,
                 tp=None, magic=runner.cfg.magic, alert_id=""),
        Position(ticket=2, symbol="XAUUSD", direction=1,
                 volume=0.01, entry_price=0.0, sl=None,
                 tp=None, magic=runner.cfg.magic, alert_id=""),
        Position(ticket=3, symbol="XAUUSD", direction=1,
                 volume=0.01, entry_price=2000.0,
                 sl=float("nan"), tp=None,
                 magic=runner.cfg.magic, alert_id=""),
    ]))
    assert runner.tick_manager.position(1) is None
    assert runner.tick_manager.position(2) is None
    # NaN SL: tracked (broker holds it) with NO stop record,
    # never NaN geometry
    p3 = runner.tick_manager.position(3)
    assert p3 is not None and p3.risk_price == 0.0
