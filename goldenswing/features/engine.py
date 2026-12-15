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


def _aligned(df, states):
    """(df, states) in chronological, duplicate-free order.

    The reader sorts/dedupes its frame and returns states in
    clock order; featurizing the caller's UNSORTED frame
    positionally against those states paired every bar with
    another bar's ATR/structure — supply/demand zones were
    fabricated (or real ones lost) by position, not price.
    Sort both sides by the same clock (stable, duplicates
    keep-last — the feed convention) so bar t, state t and
    FeatureSet t are one instant.  Already-aligned input is
    returned untouched."""
    if not isinstance(df, pd.DataFrame) \
            or not isinstance(df.index, pd.DatetimeIndex) \
            or len(states) != len(df) or df.index.hasnans:
        return df, states
    idx = df.index
    if idx.is_monotonic_increasing and idx.is_unique:
        return df, states
    order = sorted(range(len(df)), key=lambda i: idx[i])
    keep = [i for k, i in enumerate(order)
            if k + 1 == len(order) or idx[order[k + 1]] != idx[i]]
    df = df.iloc[keep]
    # States carry their own timestamp: align by instant, not
    # by the caller's position (reader states are clock-ordered
    # even when the frame handed back is not).  Positional
    # pairing is only the fallback for states without a usable
    # clock matching the frame's instants.
    def _ns(ts):
        t = pd.Timestamp(ts)
        if pd.isna(t):
            return None
        if t.tzinfo is None:
            t = t.tz_localize("UTC")
        return t.tz_convert("UTC").value

    try:
        by_ns = {}
        for st in states:
            ns = _ns(st.timestamp)
            if ns is None:
                raise ValueError("undated state")
            by_ns[ns] = st
        aligned = [by_ns[_ns(ts)] for ts in df.index]
    except Exception:  # noqa: BLE001 — positional fallback
        aligned = [states[i] for i in keep]
    return df, aligned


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
        if len(states) != len(df):
            raise ValueError("states must align 1:1 with df bars")
        df, states = _aligned(df, states)
        n = len(df)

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
        df, states = _aligned(df, states)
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
    if not isinstance(df, pd.DataFrame) \
            or not isinstance(df.index, pd.DatetimeIndex):
        # Undated frame is absent data (reader returns [] for a
        # RangeIndex but raises on a string index) — fail closed.
        return []
    if df.index.hasnans:
        return []
    # Align first: the reader returns states in clock order
    # (sorted, duplicates keep-last); featurizing the raw
    # unsorted/duplicate frame positionally against them
    # fabricated zones from mismatched bars.
    if not df.index.is_monotonic_increasing:
        df = df.sort_index(kind="stable")
    if not df.index.is_unique:
        df = df[~df.index.duplicated(keep="last")]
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
