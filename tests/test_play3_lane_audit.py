"""Playbooks degenerate round 3: shape/config/state seams.

Reproduced on base 6917fb9 before the fix:

- Duplicate OHLC columns crashed ``EngineContext`` construction
  (``df[col]`` is a DataFrame, no ``.dtype``) for all 125
  playbooks; complex prices passed the numeric check and
  fabricated candidates with the imaginary part discarded.
- Impossible bars (high<low, close/open outside [low, high],
  trailing NaN/inf) crashed the FVG-tracker playbooks and
  fabricated candidates in others.
- ``candidates(junk_ctx)`` and ``set_frames(junk)`` raised
  across the roster.
- Corrupt persisted state (``{"pending": [{"x": 1}]}``,
  ``{"pending": "abc"}``, non-dict state) crashed
  ``import_state`` — uncontained in the warm-resume path, so a
  corrupt state file bricked startup.
- ``live_signal`` raised on junk states / t / df.
- 88 playbooks accepted spread=-1/NaN/inf/"0.24"/True via
  ``float(spread)``: negative spread fabricates R profit in the
  fallback sim, NaN spread passes every friction comparison.
"""
from __future__ import annotations

import inspect
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks.base import EngineContext, sound_ohlc_frame

NAN = float("nan")
INF = float("inf")


def _frame(kind="sound", n=350):
    idx = pd.date_range("2026-11-01", periods=n, freq="15min",
                        tz="UTC")
    t = np.arange(n)
    base = 3700 + np.cumsum(np.sin(t / 9.0) * 3
                             + np.cos(t / 23.0) * 2)
    df = pd.DataFrame(
        {"open": base, "high": base + 4, "low": base - 4,
         "close": base + 1.5, "tick_volume": 100.0}, index=idx)
    if kind == "sound":
        return df
    if kind == "dup_col":
        return pd.concat([df, df[["close"]]], axis=1)
    if kind == "complex":
        return df.assign(close=df.close.astype(complex) + 2j)
    if kind == "high_lt_low":
        return df.assign(high=base - 4, low=base + 4)
    if kind == "close_outside":
        return df.assign(close=base + 50)
    if kind == "open_outside":
        return df.assign(open=base - 50)
    if kind == "last_nan":
        out = df.copy()
        out.iloc[-1] = np.nan
        return out
    if kind == "last_inf":
        out = df.copy()
        out.iloc[-1] = np.inf
        return out
    raise ValueError(kind)


def _setup(pb, frame):
    if hasattr(pb, "set_frames"):
        try:
            pb.set_frames(frame, frame, frame, frame,
                          m15_df=frame, m1_df=frame)
        except TypeError:
            try:
                pb.set_frames(frame, frame, frame)
            except TypeError:
                pb.set_frames()
    if hasattr(pb, "set_situation"):
        pb.set_situation(None)


@pytest.mark.parametrize(
    "kind", ["dup_col", "complex", "high_lt_low",
             "close_outside", "open_outside", "last_nan",
             "last_inf"])
def test_degenerate_frames_no_crash_no_candidates(kind):
    frame = _frame(kind)
    assert sound_ohlc_frame(frame) is False
    ctx = EngineContext(df=frame, states=[], years=1.0,
                        instrument="XAUUSD")
    assert len(ctx.df) == 0
    for spec in PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        _setup(pb, frame)
        assert pb.candidates(ctx) == [], (spec.name, kind)


def test_sound_frame_still_sound():
    assert sound_ohlc_frame(_frame()) is True
    # float32 rounding must not read as impossible bars.
    f32 = _frame().astype(
        {c: "float32" for c in ("open", "high", "low", "close")})
    assert sound_ohlc_frame(f32) is True


def test_candidates_junk_ctx_total():
    for spec in PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        for junk in (None, "x", 123, object()):
            assert pb.candidates(junk) == [], spec.name


def test_set_frames_junk_total():
    for spec in PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        if not hasattr(pb, "set_frames"):
            continue
        for junk in (None, "x", 123, [], object()):
            try:
                pb.set_frames(junk, junk, junk, junk,
                              m15_df=junk, m1_df=junk)
            except TypeError:
                pb.set_frames(junk, junk, junk)


def test_import_state_corrupt_total():
    junk_states = [
        None, "x", 123, [], {"pending": [{"x": 1}]},
        {"pending": "abc"}, {"processed": "x"},
        {"processed": NAN}, {"processed": INF},
        {"processed": True}, {"processed": 10 ** 9},
        {"engine": "junk"}, {"tracker": "junk"},
        {"pivots": [{"x": 1}]}, {"broken": "abc"},
    ]
    for spec in PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        for junk in junk_states:
            pb.import_state(junk)  # never raises
        processed = getattr(pb, "_processed", -1)
        assert isinstance(processed, int) \
            and not isinstance(processed, bool) \
            and -1 <= processed <= 10 ** 6, spec.name
        # Reset still works after corrupt imports.
        pb.import_state({})
        assert isinstance(pb.export_state(), dict)


def test_live_signal_junk_total():
    df = _frame()
    cases = [
        (None, 0, df), ("abc", 0, df), ([None] * 10, 5, df),
        ([object()] * 10, 5, df), ([], -1, df), ([], 10 ** 9, df),
        ([], NAN, df), ([], "5", df), ([], True, df),
        ([], 5, "junk"), ([], 5, df.assign(close="x")),
        ([], 5, _frame("dup_col")),
    ]
    for spec in PLAYBOOK_REGISTRY:
        for states, t, frame in cases:
            pb = spec.playbook_class()
            result = pb.live_signal(states, t, df=frame)
            assert result == [], (spec.name, t)


def test_spread_config_sanitized():
    checked = 0
    for spec in PLAYBOOK_REGISTRY:
        params = inspect.signature(
            spec.playbook_class.__init__).parameters
        if "spread" not in params:
            continue
        checked += 1
        for junk in (-1.0, NAN, INF, "0.24", True, None, 1e308):
            pb = spec.playbook_class(spread=junk)
            assert math.isfinite(pb.spread) and pb.spread >= 0, \
                (spec.name, junk)
            assert pb.spread == 0.24, (spec.name, junk)
        pb = spec.playbook_class(spread=0.5)
        assert pb.spread == 0.5
        pb = spec.playbook_class(spread=0.0)
        assert pb.spread == 0.0
    assert checked >= 80
