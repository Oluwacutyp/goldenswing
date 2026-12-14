"""FeatureEngine — orchestrates the ten feature families into one
:class:`FeatureSet` per bar, aligned with the MarketReader's states.

``attach`` writes the FeatureSet onto each MarketState (the
``features`` field Phase 1-2 reserved for this).  States without an
attached FeatureSet — or a detector that hasn't opted in — behave
exactly as Phase 2.
"""
from __future__ import annotations

import dataclasses
import time

import pandas as pd

from ..reader.reader import MarketReader
from ..reader.state import MarketState
from . import (aoc, bollinger, divergence, fibonacci, footprints,
               ichimoku, mtf, patterns, phases, relstrength,
               supply_demand, trendlines, volume)
from .common import cleaned_frame
from .config import FeatureConfig
from .state import (BollingerState, DivergenceState, FeatureSet, FibState,
                    FootprintsState, IchimokuState, MTFState, PatternsState,
                    PhaseState, RSState, Trendline, TrendlineEvent,
                    TrendlinesState, VolumeState, ZonesState)


class FeatureEngine:
    def __init__(self, config: FeatureConfig | None = None):
        self.cfg = config or FeatureConfig()
        # Per-family seconds from the last compute() call, keyed by
        # family name. The startup path prints the slowest families
        # (2026-12-08: the engine sat silent at "zones built" while
        # featurizing 1999 H1 bars — the console must name the slow
        # step, not go dark). Pure bookkeeping, no behavior change.
        self.last_family_seconds: dict[str, float] = {}

    def compute(self, df: pd.DataFrame, states: list[MarketState],
                peers: dict | None = None) -> list[FeatureSet]:
        cfg = self.cfg
        n = len(df)
        if len(states) != n:
            raise ValueError("states must align 1:1 with df bars")

        # Each family is timed into self.last_family_seconds so the
        # startup path can name the slow step (2026-12-08: silent
        # featurization after "zones built" looked like a hang).
        # A disabled family records 0.0, never a missing key.
        timings: dict[str, float] = {}

        # One cleaned frame per featurize (perf5): ichimoku's
        # daily cloud and both MTF resamples each rebuilt it.
        # Lazy — a junk frame raises at the same family that
        # raised before, never earlier.  Callers must not mutate
        # the shared frame (ichimoku copies shallow before
        # re-indexing; mtf only resamples).
        _cleaned_box: list = []

        def _cleaned_fn():
            if not _cleaned_box:
                _cleaned_box.append(cleaned_frame(df))
            return _cleaned_box[0]

        def _timed(name, fn):
            t0 = time.perf_counter()
            out = fn()
            timings[name] = time.perf_counter() - t0
            return out

        bb = _timed("bollinger", lambda: (
            bollinger.compute(df, states, cfg) if cfg.bollinger
            else [BollingerState()] * n))
        fb = _timed("fib", lambda: (
            fibonacci.compute(df, states, cfg) if cfg.fib
            else [FibState()] * n))
        ich = _timed("ichimoku", lambda: (
            ichimoku.compute(df, states, cfg, _cleaned_fn) if cfg.ichimoku
            else [IchimokuState()] * n))
        rs = _timed("relstr", lambda: (
            relstrength.compute(df, states, cfg, peers) if cfg.relstr
            else [RSState()] * n))
        pat = _timed("patterns", lambda: (
            patterns.compute(df, states, cfg) if cfg.patterns
            else [PatternsState()] * n))
        zon = _timed("zones", lambda: (
            supply_demand.compute(df, states, cfg) if cfg.zones
            else [ZonesState()] * n))
        pha = _timed("phases", lambda: (
            phases.compute(df, states, cfg) if cfg.phases
            else [PhaseState()] * n))
        vol = _timed("volume", lambda: (
            volume.compute(df, states, cfg) if cfg.volume
            else [VolumeState()] * n))
        if cfg.footprints:
            rvol, vwap, _avail = volume.volume_arrays(df, cfg)
            fp = _timed("footprints", lambda: footprints.compute(
                df, states, cfg, rvol, vwap))
        else:
            timings["footprints"] = 0.0
            fp = [FootprintsState()] * n
        mt = _timed("mtf", lambda: (
            mtf.compute(df, states, cfg, _cleaned_fn) if cfg.mtf
            else [MTFState()] * n))
        tl = _timed("trendlines", lambda: (
            trendlines.compute(df, states, cfg) if cfg.trendlines
            else [TrendlinesState()] * n))
        dv = _timed("divergence", lambda: (
            divergence.compute(df, states, cfg) if cfg.divergence
            else [DivergenceState()] * n))

        sets = [FeatureSet(index=t, bollinger=bb[t], fib=fb[t],
                           ichimoku=ich[t], relstr=rs[t], patterns=pat[t],
                           zones=zon[t], phase=pha[t], volume=vol[t],
                           footprints=fp[t], mtf=mt[t], trendlines=tl[t],
                           divergence=dv[t])
                for t in range(n)]
        # AOC clusters the levels the other families just produced, so
        # it runs AFTER the partial FeatureSets exist (still causal:
        # aoc.compute is a pure function of bar t's confirmed state).
        if cfg.aoc:
            ao = _timed("aoc", lambda: aoc.compute(df, states, cfg, sets))
            sets = [dataclasses.replace(fs, aoc=a)
                    for fs, a in zip(sets, ao)]
        else:
            timings["aoc"] = 0.0
        self.last_family_seconds = timings
        return sets

    def attach(self, df: pd.DataFrame, states: list[MarketState],
               peers: dict | None = None) -> list[MarketState]:
        """Compute features and write them onto the states in place."""
        for s, fs in zip(states, self.compute(df, states, peers)):
            s.features = fs
        return states


def read_and_featurize(df: pd.DataFrame, peers: dict | None = None,
                       feature_config: FeatureConfig | None = None,
                       timings: dict | None = None,
                       ) -> list[MarketState]:
    """Convenience: MarketReader + FeatureEngine.attach in one call.

    ``timings`` is an optional out-param (a dict the caller passes):
    it is filled with the per-family seconds from the featurization
    (2026-12-08: the startup path prints the slowest families so a
    slow featurization names itself instead of looking like a hang).
    Callers that pass nothing are unaffected."""
    if not isinstance(df.index, pd.DatetimeIndex):
        # Undated frame is absent data (reader returns [] for a
        # RangeIndex but raises on a string index) — fail closed.
        return []
    states = MarketReader().read(df)
    engine = FeatureEngine(feature_config)
    if len(states) != len(df):
        # Reader contract: corrupt/duplicate/undated frames yield
        # fewer states than bars (absent data).  Featurize must
        # fail closed with absent FeatureSets, never crash the
        # live scan on alignment.
        for s in states:
            s.features = FeatureSet(index=s.index)
        if timings is not None:
            timings.update(engine.last_family_seconds)
        return states
    engine.attach(df, states, peers)
    if timings is not None:
        timings.update(engine.last_family_seconds)
    return states
