"""backtest round9 slice A audit: simulation-loop causality/fills/costs.

Fresh shapes beyond bt8a: non-datetime indexes claiming a reversed /
duplicated / NaN order the positional walk reads as chronology,
epsilon round-trip cost accepted by v1/v2 while the ladder refuses
it as corrupt quote precision, a clock hole AFTER the exit voiding a
trade already determined (future selection), a flipping timestamp
getter rewriting the outcome clock after it was judged, absurd
invalidation/target geometry outside the bar price band, target /
factor / context floods riding the snapshot, secret-shaped snapshot
strings, unbounded horizon / R-multiple config overflowing the trail,
a 10000x gap fill minting five-figure R, and Decimal/Fraction type
dress on every simulator input.  Destructive probes: none needed;
all fixtures are in-memory.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import harness as H

COLS = ["open", "high", "low", "close"]
ROWS = [(100, 101, 99, 100), (100, 105, 95, 102),
        (102, 121, 101, 120), (120, 121, 119, 120)] \
    + [(120, 121, 119, 120)] * 80


def df(rows=ROWS, idx=None):
    return pd.DataFrame(rows, columns=COLS, index=idx, dtype=float)


def sig(**kw):
    base = {"index": 0, "timestamp": None, "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 90.0, "targets": [120.0], "atr": 5.0}
    base.update(kw)
    return NS(**base)


def test_non_datetime_index_order_lies_refused():
    n = len(ROWS)
    lies = [
        list(range(n - 1, -1, -1)),                    # reversed ints
        [0, 0] + list(range(1, n - 1)),                # duplicated bar
        np.arange(float(n), 0.0, -1.0),                # descending floats
        [np.nan] * n,                                  # NaN clock
        [True, False] * (n // 2),                      # bool labels
        pd.to_timedelta(np.arange(n, 0, -1), unit="h"),
        pd.period_range("2026-01-01", periods=n, freq="h")[::-1],
        pd.Categorical(["b", "a"] * (n // 2)),
        [f"2026-02-{d:02d}" for d in range(28, 0, -1)]
        + ["2026-01-01"] * (n - 28),                   # reversed date strs
    ]
    for idx in lies:
        assert H.simulate_signal(df(idx=idx), sig()) is None, idx
        assert H.simulate_signal_v2(df(idx=idx), sig()) is None, idx
    # honest positional shapes still simulate: default RangeIndex and
    # a monotonic offset index left by iloc slicing
    assert H.simulate_signal(df(), sig()) is not None
    assert H.simulate_signal(
        df(idx=list(range(500, 500 + n))), sig()) is not None


def test_epsilon_cost_refused_like_ladder():
    for cost in (5e-324, 1e-12, 9e-5):
        assert H.simulate_signal(df(), sig(), cost=cost) is None
        ex = H.ExitConfig(cost=0.45)
        ex.cost = cost  # mutated past construction
        assert not ex.usable()
        assert H.simulate_signal_v2(df(), sig(), ex) is None
        # construction sanitizes epsilon cost to the standing default,
        # never to a near-free fill
        assert H.ExitConfig(cost=cost).cost == H.COST_PER_OZ
    # declared zero and honest measured costs still trade, all arms
    for cost in (0.0, 1e-4, 0.24, 0.45):
        assert H.simulate_signal(df(), sig(), cost=cost) is not None
        assert H.simulate_signal_v2(
            df(), sig(), H.ExitConfig(cost=cost)) is not None


def test_epsilon_or_absurd_atr_refused():
    for atr in (5e-324, 1e-12, 9e-5, 1e308):
        assert H.simulate_signal_v2(df(), sig(atr=atr)) is None, atr
    assert H.simulate_signal_v2(df(), sig(atr=0.0)) is not None
    assert H.simulate_signal_v2(df(), sig(atr=0.04)) is not None
    # buffer disabled by declaration: ATR is never read
    assert H.simulate_signal_v2(
        df(), sig(atr=1e-12),
        H.ExitConfig(stop_buffer_atr=0.0)) is not None


def test_clock_hole_after_exit_does_not_void_trade():
    idx = list(pd.date_range("2026-01-01", periods=10, freq="1h",
                             tz="UTC")) \
        + list(pd.date_range("2026-03-01", periods=74, freq="1h",
                             tz="UTC"))
    frame = df(idx=pd.DatetimeIndex(idx))
    o = H.simulate_signal(frame, sig(timestamp=idx[0]))
    assert o is not None and o.exit_reason == "target"
    assert o.exit_index == 2
    o2 = H.simulate_signal_v2(
        frame, sig(timestamp=idx[0]),
        H.ExitConfig(partial_frac=1.0, stop_buffer_atr=0.0,
                     trail_trigger_r=99.0))
    assert o2 is not None and o2.exit_reason == "partial"
    # a hole the walk must cross before any exit still refuses:
    # entry itself is six weeks after the signal bar
    idx2 = list(pd.date_range("2026-01-01", periods=2, freq="1h",
                              tz="UTC")) \
        + list(pd.date_range("2026-03-01", periods=82, freq="1h",
                             tz="UTC"))
    assert H.simulate_signal(
        df(idx=pd.DatetimeIndex(idx2)),
        sig(timestamp=idx2[0])) is None
    assert H.simulate_signal_v2(
        df(idx=pd.DatetimeIndex(idx2)),
        sig(timestamp=idx2[0])) is None


def test_flipping_timestamp_getter_cannot_rewrite_outcome_clock():
    idx = pd.date_range("2026-01-01", periods=len(ROWS), freq="1h",
                        tz="UTC")

    class Flip(NS):
        @property
        def timestamp(self):
            self._n = getattr(self, "_n", 0) + 1
            return idx[0] if self._n == 1 else idx[50]

    for sim in (lambda s: H.simulate_signal(df(idx=idx), s),
                lambda s: H.simulate_signal_v2(df(idx=idx), s)):
        s = Flip(index=0, direction=1, score=70.0, kind="continuation",
                 invalidation=90.0, targets=[120.0], atr=5.0)
        o = sim(s)
        assert o is not None
        assert o.signal.timestamp == idx[0]


def test_absurd_geometry_outside_price_band_refused():
    # short stop at 1e308 booked ~0R on a 100 entry; long stop at
    # epsilon booked a trade whose risk was the whole price
    assert H.simulate_signal(
        df(), sig(direction=-1, invalidation=1e308,
                  targets=[80.0])) is None
    assert H.simulate_signal(df(), sig(invalidation=1e-300)) is None
    assert H.simulate_signal(df(), sig(targets=[1e308])) is None
    assert H.simulate_signal_v2(df(), sig(targets=[2e7])) is None
    assert H.simulate_signal_v2(
        df(), sig(direction=-1, invalidation=2e7,
                  targets=[80.0])) is None
    # snapshot-only geometry outside the band reads absent
    s = sig()
    s.entry_zone = (1e308, 1e308)
    s.broker_stop = 1e308
    s.entry_ref = 1e308
    o = H.simulate_signal(df(), s)
    assert o is not None
    assert o.signal.entry_zone == (0.0, 0.0)
    assert o.signal.broker_stop == 0.0
    assert o.signal.entry_ref == 0.0


def test_target_factor_context_floods_bounded():
    assert H.simulate_signal(
        df(), sig(targets=[120.0] * 100_000)) is None
    assert H.simulate_signal_v2(
        df(), sig(targets=[120.0] * 65)) is None
    s = sig()
    s.factors = ["honest factor"] * 100_000
    s.live_context = {"k": ["v"] * 100_000}
    o = H.simulate_signal(df(), s)
    assert o is not None
    assert len(o.signal.factors) <= 64
    assert len(o.signal.live_context.get("k", [])) <= 512


def test_secret_shaped_snapshot_strings_do_not_ride_outcome():
    secret = "sk-live-" + "a" * 32
    s = sig(kind=secret)
    s.factors = [f"api_key={secret}", "honest factor"]
    s.live_context = {"note": secret, "fact": "coil"}
    o = H.simulate_signal(df(), s)
    assert o is not None
    assert secret not in repr(o.signal)
    assert o.signal.kind == ""
    assert o.signal.factors == ["honest factor"]
    assert o.signal.live_context == {"fact": "coil"}
    # respelled / overlong kind vocabulary reads absent, not as a
    # second spelling of a declared kind
    for kind in ("ｃontinuation", "continuation ", "x" * 500):
        o = H.simulate_signal(df(), sig(kind=kind))
        assert o is not None and o.signal.kind == "", kind


def test_unbounded_horizon_and_r_multiples_refused():
    assert H.simulate_signal(df(), sig(), horizon=10 ** 30) is None
    assert H.simulate_signal(df(), sig(), horizon=1_000_001) is None
    assert H.simulate_signal(df(), sig(), horizon=72) is not None
    for kw in ({"horizon": 10 ** 30}, {"trail_dist_r": 1e308},
               {"trail_trigger_r": 1e308},
               {"partial_min_r": 1e308},
               {"stop_buffer_atr": 1e308}):
        ex = H.ExitConfig()
        for k, v in kw.items():
            setattr(ex, k, v)
        assert not ex.usable(), kw
        assert H.simulate_signal_v2(df(), sig(), ex) is None, kw
    # honest large-but-bounded config still simulates
    assert H.simulate_signal_v2(
        df(), sig(), H.ExitConfig(trail_trigger_r=99.0)) is not None


def test_discontinuity_gap_fill_is_unmeasured():
    # 100 -> 1,000,000 overnight: a redenominated/corrupt tape, not
    # a 99989R target fill
    rows = [(100, 101, 99, 100), (100, 105, 95, 102),
            (1_000_000, 1_000_001, 999_999, 1_000_000)] \
        + [(1_000_000, 1_000_001, 999_999, 1_000_000)] * 80
    assert H.simulate_signal(df(rows), sig()) is None
    assert H.simulate_signal_v2(df(rows), sig()) is None
    assert H.simulate_signal_v2(
        df(rows), sig(), H.ExitConfig(nina_ladder=True)) is None
    # within-bar 10000x range on the entry bar is likewise corrupt
    rows2 = [(100, 101, 99, 100), (100, 1_000_000, 95, 102)] \
        + [(120, 121, 119, 120)] * 82
    assert H.simulate_signal(df(rows2), sig()) is None
    # an honest gap through the target still fills at the open
    rows3 = [(100, 101, 99, 100), (100, 105, 95, 102),
             (130, 131, 129, 130)] + [(130, 131, 129, 130)] * 80
    o = H.simulate_signal(df(rows3), sig())
    assert o is not None and o.exit_reason == "target"
    assert o.r_net == pytest.approx(3.0 - 0.045)


def test_decimal_fraction_type_dress_refused_everywhere():
    assert H.simulate_signal(df(), sig(), cost=Decimal("0.45")) is None
    assert H.simulate_signal(
        df(), sig(), cost=Fraction(45, 100)) is None
    assert H.simulate_signal(df(), sig(), horizon=Decimal(72)) is None
    assert H.simulate_signal(
        df(), sig(direction=Decimal(1))) is None
    assert H.simulate_signal(
        df(), sig(invalidation=Fraction(90))) is None
    assert H.simulate_signal(
        df(), sig(targets=[Decimal(120)])) is None
    assert H.simulate_signal_v2(df(), sig(atr=Decimal(5))) is None
    ex = H.ExitConfig()
    ex.cost = Decimal("0.45")
    assert H.simulate_signal_v2(df(), sig(), ex) is None
    # numpy scalar dress carries its stored value honestly
    assert H.simulate_signal(
        df(), sig(), cost=np.float64(0.45)) is not None
    assert H.simulate_signal(
        df(), sig(invalidation=np.float64(90.0))) is not None


def test_respelled_stamp_string_refused():
    idx = pd.date_range("2026-01-01", periods=len(ROWS), freq="1h",
                        tz="UTC")
    fullwidth = "２０２６-０１-０１ ００:００:００+００:００"
    assert H.simulate_signal(
        df(idx=idx), sig(timestamp=fullwidth)) is None
    assert H.simulate_signal(
        df(idx=idx),
        sig(timestamp="2026-01-01T00:00:00Z")) is not None


def test_composed_honest_rehearsal_all_arms():
    idx = pd.date_range("2026-01-01", periods=len(ROWS), freq="1h",
                        tz="UTC")
    frame = df(idx=idx)
    s = sig(timestamp=idx[0])
    s.factors = ["order block retest"]
    s.live_context = {"coil": True, "atr_pct": 42.0}
    v1 = H.simulate_signal(frame, s)
    assert v1 is not None and v1.exit_reason == "target"
    assert v1.r_net == pytest.approx(1.955)
    assert v1.signal.timestamp == idx[0]
    assert v1.signal.factors == ["order block retest"]
    assert v1.signal.live_context == {"coil": True, "atr_pct": 42.0}
    v2 = H.simulate_signal_v2(frame, sig(timestamp=idx[0]))
    assert v2 is not None and v2.partial_taken
    ladder = H.simulate_signal_v2(
        frame, sig(timestamp=idx[0]),
        H.ExitConfig(nina_ladder=True))
    assert ladder is not None and ladder.ladder and ladder.tp1_taken
    # short mirror
    rows = [(100, 101, 99, 100), (100, 105, 79, 80)] \
        + [(80, 81, 79, 80)] * 80
    short = H.simulate_signal(
        df(rows), sig(direction=-1, invalidation=110.0,
                      targets=[80.0]))
    assert short is not None and short.exit_reason == "target"
    assert short.r_net == pytest.approx(1.955)
