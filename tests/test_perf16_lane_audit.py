"""perf16 parity pins: faster paths, identical verdicts/values.

- frame_content_key digest is byte-identical to the reference
  construction (data11a name fields included: a renamed frame
  is different content, so its key deliberately differs).
- Wilder ATR (EWM form) matches the textbook loop reference,
  including NaN/inf corrupt bars carrying the last honest ATR.
- Reader snapshot materialization: exact plain structures and
  junk/lying shapes keep their verdicts.
- _norm on an already-normalized frame returns an equal,
  isolated copy; junk clocks still refuse.
"""
import hashlib

import numpy as np
import pandas as pd

from goldenswing.frame_identity import frame_content_key
from goldenswing.live.atr import _wilder_from_tr
from goldenswing.playbooks.hierarchy import _norm
from goldenswing.reader.reader import MarketReader, _latest_active
from goldenswing.reader.state import FairValueGap, OrderBlock, SwingPoint


def _ref_key(frame, columns=None):
    def upd(h, label, data):
        h.update(label.encode("utf-8"))
        h.update(len(data).to_bytes(8, "little"))
        h.update(data)

    def series_bytes(series):
        dtype = series.dtype
        if isinstance(dtype, pd.DatetimeTZDtype) or \
                pd.api.types.is_datetime64_any_dtype(dtype):
            return pd.DatetimeIndex(series).as_unit("ns").asi8.tobytes()
        if pd.api.types.is_numeric_dtype(dtype) or \
                pd.api.types.is_bool_dtype(dtype):
            return np.asarray(series.to_numpy()).tobytes()
        return pd.util.hash_pandas_object(
            series, index=False).to_numpy().tobytes()

    wanted = None if columns is None else set(columns)
    h = hashlib.blake2b(digest_size=16)
    upd(h, "shape", repr(frame.shape).encode("utf-8"))
    index = frame.index
    upd(h, "index-type", type(index).__name__.encode("utf-8"))
    upd(h, "index-tz", str(getattr(index, "tz", None)).encode("utf-8"))
    upd(h, "index-dtype", str(index.dtype).encode("utf-8"))
    upd(h, "index-name", repr(index.name).encode("utf-8"))
    upd(h, "columns-name", repr(frame.columns.name).encode("utf-8"))
    if isinstance(index, pd.DatetimeIndex):
        upd(h, "index", index.as_unit("ns").asi8.tobytes())
    else:
        upd(h, "index", pd.util.hash_pandas_object(index).to_numpy().tobytes())
    seen = set()
    for pos, col in enumerate(frame.columns):
        if wanted is not None and col not in wanted:
            continue
        seen.add(col)
        series = frame.iloc[:, pos]
        upd(h, f"col:{col!r}", str(series.dtype).encode("utf-8"))
        upd(h, f"val:{col!r}", series_bytes(series))
    if wanted is not None and not wanted <= seen:
        return None
    return h.hexdigest()


def _frames():
    t = pd.date_range("2026-12-01", periods=50, freq="5min", tz="UTC")
    base = pd.DataFrame({
        "time": t, "open": np.linspace(3700, 3710, 50),
        "high": np.linspace(3701, 3711, 50),
        "low": np.linspace(3699, 3709, 50),
        "close": np.linspace(3700.5, 3710.5, 50),
        "tick_volume": np.arange(50, dtype=np.int64)})
    yield base
    yield base.set_index("time")
    yield base.assign(close=base["close"].astype("float32"))
    yield base.assign(note=["x"] * 50)
    yield base.iloc[::2]  # non-contiguous / stepped RangeIndex
    yield base.set_index(pd.RangeIndex(5, 105, 2))


def test_frame_content_key_digest_identical():
    for frame in _frames():
        assert frame_content_key(frame) == _ref_key(frame)
        cols = ("time", "open", "high", "low", "close")
        if "time" in frame.columns:
            assert frame_content_key(frame, columns=cols) == \
                _ref_key(frame, columns=cols)
    # repeat calls (cache path) still identical
    frame = next(_frames())
    assert frame_content_key(frame) == frame_content_key(frame) \
        == _ref_key(frame)


def _wilder_ref(tr, n):
    out = np.zeros(len(tr), dtype=float)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n < 1 or len(tr) < n:
        return out
    finite = np.isfinite(tr)
    if finite.sum() < n:
        return out
    seed_idx = int(np.flatnonzero(finite)[n - 1])
    seed = float(tr[finite][:n].mean())
    out[seed_idx] = seed
    prev = seed
    for i in range(seed_idx + 1, len(tr)):
        if finite[i]:
            prev = (prev * (n - 1) + float(tr[i])) / n
        out[i] = prev
    return out


def test_wilder_matches_loop_reference():
    rng = np.random.default_rng(16)
    for n in (1, 2, 14, 50):
        for trial in range(6):
            tr = rng.uniform(0.1, 30.0, size=400)
            if trial:
                tr[rng.random(400) < 0.08] = np.nan
                tr[rng.random(400) < 0.03] = np.inf
                tr[:trial] = np.nan
            got, want = _wilder_from_tr(tr, n), _wilder_ref(tr, n)
            assert np.allclose(got, want, rtol=1e-12, atol=1e-12), \
                (n, trial, np.max(np.abs(got - want)))
            # zeros before the seed and the seed itself are exact
            seed = int(np.flatnonzero(np.isfinite(tr))[n - 1]) \
                if np.isfinite(tr).sum() >= n else len(tr)
            assert np.array_equal(got[:seed], want[:seed])
    assert np.array_equal(_wilder_from_tr(np.array([])), np.zeros(0))
    assert np.array_equal(
        _wilder_from_tr(np.full(20, np.nan)), np.zeros(20))


class _EvilFloat(float):
    pass


def test_latest_active_plain_and_junk_verdicts():
    plain = [FairValueGap(3710.0, 3700.0, 1, 10),
             FairValueGap(3720.0, 3715.0, -1, 12)]
    out = _latest_active(plain, 8, 100, "fvg")
    assert [(f.top, f.bottom, f.direction, f.created_at)
            for f in out] == [(3720.0, 3715.0, -1, 12),
                              (3710.0, 3700.0, 1, 10)]
    assert all(type(f) is FairValueGap for f in out)
    # mitigated / future / zero-width / off-scale stay absent
    dead = FairValueGap(3710.0, 3700.0, 1, 10)
    dead.mitigated_at = 20
    junk = [dead, FairValueGap(3710.0, 3700.0, 1, 999),
            FairValueGap(3700.0, 3700.0, 1, 10),
            FairValueGap(1e308, 3700.0, 1, 10),
            FairValueGap(_EvilFloat(3710.0), 3700.0, 1, 10)]
    out = _latest_active(junk, 8, 100, "fvg")
    assert len(out) == 1 and type(out[0].top) is float
    obs = [OrderBlock(3710.0, 3700.0, 1, 10, 9),
           OrderBlock(3710.0, 3700.0, 1, 10, 11)]
    out = _latest_active(obs, 8, 100, "ob")
    assert len(out) == 1 and out[0].candle_index == 9


def test_snapshot_plain_structures_and_junk():
    reader = MarketReader()
    state = reader._snapshot(
        t=100, ts=None, close=3705.0, atr=5.0, trend="up",
        swing_highs=[SwingPoint(3710.0, 90, 92, "high"),
                     SwingPoint(3712.0, 95, 97, "low"),
                     SwingPoint(_EvilFloat(3711.0), 96, 98, "high")],
        swing_lows=[SwingPoint(3690.0, 88, 90, "low")],
        pools=[], fvgs=[FairValueGap(3710.0, 3700.0, 1, 90)],
        obs=[], last_event=None, last_sweep=None, atr_pct=50.0,
        momentum=0.0, body=0.0, bull_disp=0.0, bear_disp=0.0,
        session="london", killzone=False, sess_hi=3712.0,
        sess_lo=3688.0,
        high=np.full(120, 3710.0), low=np.full(120, 3690.0))
    assert [s.price for s in state.recent_swing_highs] == \
        [3710.0, 3711.0]
    assert all(type(s.price) is float
               for s in state.recent_swing_highs)
    assert [s.price for s in state.recent_swing_lows] == [3690.0]
    assert len(state.active_fvgs) == 1


def test_norm_normalized_copy_isolated_and_junk_refuses():
    t = pd.date_range("2026-12-01", periods=30, freq="5min", tz="UTC")
    df = pd.DataFrame({
        "time": t, "open": 3700.0, "high": 3710.0,
        "low": 3690.0, "close": 3705.0})
    out = _norm(df)
    assert out is not None and out.equals(df)
    out.loc[0, "close"] = 1.0
    assert df.loc[0, "close"] == 3705.0  # isolated copy
    dup = df.copy()
    dup.loc[1, "time"] = dup.loc[0, "time"]
    assert _norm(dup) is None
    backwards = df.iloc[::-1].reset_index(drop=True)
    assert _norm(backwards) is None
    nat = df.copy()
    nat.loc[3, "time"] = pd.NaT
    assert _norm(nat) is None
