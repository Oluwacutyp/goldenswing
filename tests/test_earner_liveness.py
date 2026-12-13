"""Earner-liveness systemic guard (2026-12-12 battery).

56 of 69 registered earners were dead live: the runner's
hand-listed cursor attrs covered 13, the rest raised
AttributeError every close into a journal note.  Earlier the
same day a precedence bug made every M15 hierarchy earner
return [] live.  Registration must wire a playbook live by
construction, and every earner must prove it evaluated:

* _EARNERS is DERIVED from the registry's native specs minus
  the bespoke wrappers — class and clock from the spec.
* Every earner + bespoke wrapper gets its cursor/latch attrs
  from the derived maps at __init__.
* The bar-close dispatch fires earners by membership in the
  derived clock set, never a hand-listed clock.
* Every earner, run on shaped frames through the real route,
  accounts in the journal (evaluation record or executed
  candidate) with no route failure — "evaluated, nothing
  there" is distinguishable from "never called".
* Every registered playbook partitions into exactly one live
  route family, derived from the registry itself.
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
from mt5_fakes import FakeMT5

from goldenswing.execution.mt5_runner import (
    BESPOKE_NATIVE_NAMES,
    DESK_NATIVE_STEMS,
    EARNER_CLOCKS,
    EARNER_ROUTES,
    MT5Runner,
    MT5RunnerConfig,
)
from goldenswing.execution.playbook_registry import (
    NATIVE_SPECS,
    PLAYBOOK_REGISTRY,
)
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False, max_daily_trades=0,
        max_hourly_trades=0)
    return MT5Runner(
        cfg, feed=MT5Feed(FakeMT5(),
                          MT5FeedConfig(symbol="XAUUSDm")))


def test_earners_derived_from_registry():
    native = {s.name: s for s in NATIVE_SPECS}
    assert set(BESPOKE_NATIVE_NAMES) <= set(native)
    assert set(EARNER_ROUTES) == set(native) - BESPOKE_NATIVE_NAMES
    assert MT5Runner._EARNERS is EARNER_ROUTES
    for name, (cls, clock) in EARNER_ROUTES.items():
        spec = native[name]
        assert cls is spec.playbook_class, name
        assert clock == spec.native_tf, name
    assert EARNER_CLOCKS == frozenset(
        clock for _cls, clock in EARNER_ROUTES.values())


def test_every_registered_playbook_one_route_family():
    by_route = {}
    for spec in PLAYBOOK_REGISTRY:
        by_route.setdefault(spec.route, set()).add(spec.name)
    native = by_route["native"]
    assert native == set(EARNER_ROUTES) | BESPOKE_NATIVE_NAMES
    assert not set(EARNER_ROUTES) & BESPOKE_NATIVE_NAMES
    # Non-native families partition the rest — no playbook in
    # two families, none unrouted.
    rest = set().union(*(
        names for route, names in by_route.items()
        if route != "native"))
    assert not rest & native
    assert len(rest) + len(native) == len(PLAYBOOK_REGISTRY)


def test_state_attrs_complete_at_init(tmp_path):
    runner = _runner(tmp_path)
    for name in EARNER_ROUTES:
        assert getattr(runner, f"_{name}_last_logged") is None, name  # ts cursor (qmlevels lane)
        assert getattr(
            runner, f"_{name}_disabled_noted") is False, name
    assert set(DESK_NATIVE_STEMS) <= BESPOKE_NATIVE_NAMES
    for stem in DESK_NATIVE_STEMS.values():
        assert getattr(runner, f"_{stem}_last_logged") is None, stem
        assert getattr(
            runner, f"_{stem}_disabled_noted") is False, stem


def _frame(n, freq, seed):
    rng = np.random.default_rng(seed)
    close = 4000.0 + np.cumsum(rng.normal(0, 2.0, n))
    idx = pd.date_range("2026-09-01", periods=n, freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        {"open": close,
         "high": close + np.abs(rng.normal(0, 1, n)),
         "low": close - np.abs(rng.normal(0, 1, n)),
         "close": close, "volume": 100.0,
         "real_volume": 0, "spread": 24}, index=idx)


def test_every_earner_evaluates_and_journals(tmp_path):
    runner = _runner(tmp_path)
    runner._stack = SimpleNamespace(frames={
        "M1": _frame(3000, "1min", 1),
        "M5": _frame(2000, "5min", 2),
        "M15": _frame(1500, "15min", 3),
        "H1": _frame(800, "1h", 4),
        "H4": _frame(400, "4h", 5),
        "D1": _frame(300, "1D", 6)})
    emitted, notes, executed = [], [], []
    runner._emit_eval = (
        lambda **kw: emitted.append(kw["playbook"]) or {})
    runner.journal.log_note = notes.append
    runner._execute_consolidated_candidate = (
        lambda *a, **k: executed.append(k.get("name")))
    runner._check_native_pendings = lambda *a, **k: None
    for clock in sorted(EARNER_CLOCKS):
        runner._run_earners(clock, {}, source="warmup_scan")
    accounted = (set(emitted) | set(executed)) & set(EARNER_ROUTES)
    assert accounted == set(EARNER_ROUTES), sorted(
        set(EARNER_ROUTES) - accounted)
    failures = [n for n in notes
                if "route failed" in n or "crashed" in n
                or "candidates() failed" in n]
    assert failures == []
