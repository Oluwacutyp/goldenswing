"""GS startup visibility — the console must not go dark after "zones
built" (2026-12-08).

The engine sat silent at "zones built (283 zones)" while featurizing
1999 H1 bars and journaling the manifest, then went dark again after
the warmup passes — a slow-but-healthy start looked exactly like a
dead engine, and the owner (rightly) called it stuck.

THE FIX: the startup path prints + times the featurize step (with its
slowest families) and the manifest step, and prints a loud "warmup
complete — engine LIVE" line after the last warmup pass.

Failing-first: on base b5fdf914 the timings dict stays empty, the
runner prints nothing about featurizing, and there is no LIVE line.
"""
import numpy as np
from conftest import make_df

from goldenswing.features.engine import FeatureEngine, read_and_featurize

_FAMILIES = {"bollinger", "fib", "ichimoku", "relstr", "patterns",
             "zones", "phases", "volume", "footprints", "mtf",
             "trendlines", "divergence", "aoc"}


def _df(n=120):
    rng = np.random.default_rng(7)
    closes = 2000.0 + np.cumsum(rng.normal(0, 2.0, n))
    rows = []
    prev = closes[0]
    for c in closes:
        rows.append((prev, max(prev, c) + 0.5, min(prev, c) - 0.5, c))
        prev = c
    return make_df(rows)


def test_compute_records_family_timings():
    """FeatureEngine.compute fills last_family_seconds with one entry
    per family (0.0 for a disabled one), all non-negative."""
    from goldenswing.reader.reader import MarketReader
    df = _df()
    states = MarketReader().read(df)
    engine = FeatureEngine()
    engine.compute(df, states)
    assert set(engine.last_family_seconds) == _FAMILIES, (
        "every family must be timed, none missing")
    assert all(v >= 0.0 for v in engine.last_family_seconds.values())


def test_read_and_featurize_fills_timings_out_param():
    """read_and_featurize(timings=...) fills the dict; callers that
    pass nothing are unaffected (same states as before)."""
    df = _df()
    timings: dict = {}
    states = read_and_featurize(df, None, timings=timings)
    assert len(states) == len(df)
    assert set(timings) == _FAMILIES
    assert all(v >= 0.0 for v in timings.values())
    # No out-param: identical states, no error.
    states2 = read_and_featurize(df, None)
    assert len(states2) == len(states)


def test_runner_startup_prints_featurize_and_live(tmp_path, capsys):
    """Full startup with fakes: the console must show the featurize
    step (with its seconds and slowest families), the manifest step,
    and the loud warmup-complete LIVE line — never a blank stretch
    after "zones built"."""
    from mt5_fakes import FakeMT5

    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
    from tests.test_mt5_runner import FakeExecutor, _runner

    feed = MT5Feed(MT5FeedConfig(tick_interval=0.001),
                   mt5_module=FakeMT5())
    runner = _runner(tmp_path, feed=feed, executor=FakeExecutor())
    runner.run(max_ticks=1)
    out = capsys.readouterr().out
    assert "featurizing H1 history" in out, (
        "the featurize step must announce itself")
    assert "featurized H1 history in" in out, (
        "the featurize step must report its seconds")
    assert "slowest:" in out, (
        "the slowest families must be named")
    assert "manifest journaled in" in out, (
        "the manifest step must report its seconds")
    assert "warmup complete — engine LIVE" in out, (
        "warmup must end with a loud LIVE line")
