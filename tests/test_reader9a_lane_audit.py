"""Reader round9 slice A: header identity (respelled/homoglyph/
leet duplicate beside the honest column, eq/hash-lying labels),
lying DatetimeIndex subclass (monotonic/unique/iter claims),
spoofed tzinfo clocks, Decimal/Fraction dress in the FRAME path
(stored wins, as in snapshot), majority-absent / foreign-scale
spliced frames, cfg read-once, and composed CoW rehearsal."""
from __future__ import annotations

import datetime
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import MarketReader, ReaderConfig
from goldenswing.reader.reader import _swing_flags
from goldenswing.reader.session_timeframes import trading_day_keys

R = MarketReader()


def _frame(n=240, base=3700.0):
    b = base + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2, "close": b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _snap(**over):
    kw = {"t": 5, "ts": pd.Timestamp("2026-01-01", tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [], "obs": [], "last_event": None,
          "last_sweep": None, "atr_pct": 50.0, "momentum": 0.0,
          "body": 0.0, "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(10, 3710.0), "low": np.full(10, 3690.0)}
    kw.update(over)
    return R._snapshot(**kw)


# ---- header identity: respelled duplicate beside honest is ambiguous ---

def test_respelled_duplicate_header_beside_honest_absent():
    honest = _frame(120)
    assert len(R.read(honest)) == 120
    for extra in ("Close", "CLOSE", "close ", " close", "ｃlose",
                  "сlose", "c1ose", "cl0se", "close\u200b",
                  "c_lose", "c-lose", "0pen", "h1gh", "10w",
                  "оpen", "opеn"):
        df = honest.copy()
        df[extra] = 9999.0
        assert R.read(df) == [], extra
    # Non-OHLC extras (volume/spread/open_interest) stay honest.
    df = honest.copy()
    df["volume"] = 100.0
    df["open_interest"] = 5.0
    df["close_price"] = 1.0
    assert len(R.read(df)) == 120


def test_eq_hash_lying_header_labels_use_stored_text():
    class HashLie(str):
        def __hash__(self):
            return hash("zzz-unique")

    df = _frame(60)
    df["extra"] = 9999.0
    df.columns = ["open", "high", "low", "close", HashLie("close")]
    assert R.read(df) == []  # stored duplicate, hash lie aside

    class EqAll(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("close")

    df = _frame(60)
    df["extra"] = 9999.0
    df.columns = ["open", "high", "low", "close", EqAll("zzz")]
    states = R.read(df)
    # Stored "zzz" is an extra column; the honest close is read
    # by position, never the eq-all impostor.
    assert len(states) == 60
    assert states[-1].close == pytest.approx(_frame(60)["close"].iloc[-1])


# ---- lying DatetimeIndex subclass: stored stamps win -------------------

class _LieDTI(pd.DatetimeIndex):
    @property
    def is_monotonic_increasing(self):
        return True

    @property
    def is_unique(self):
        return True

    def __iter__(self):
        return iter(pd.date_range("2030-01-01", periods=len(self),
                                  freq="h", tz="UTC"))


def test_lying_datetimeindex_reversed_and_duplicate_sorted_deduped():
    df = _frame(240)
    rev = df.iloc[::-1].copy()
    rev.index = _LieDTI(rev.index)
    states = R.read(rev)
    ts = [s.timestamp for s in states]
    assert ts == sorted(ts)
    assert ts[0] == df.index[0] and ts[-1] == df.index[-1]
    assert [s.close for s in states] == \
        [s.close for s in R.read(df)]
    dup = pd.concat([df, df.iloc[[100]]])
    dup.index = _LieDTI(dup.index)
    states = R.read(dup)
    assert len(states) == 240
    assert len({s.timestamp for s in states}) == 240


# ---- spoofed tzinfo: an untrusted clock is absent ----------------------

class _FakeTZ(datetime.tzinfo):
    def utcoffset(self, dt):
        return datetime.timedelta(hours=12)

    def dst(self, dt):
        return datetime.timedelta(0)

    def tzname(self, dt):
        return "FAKE"


def test_spoof_tz_clock_absent_every_path():
    df = _frame(48)
    df.index = pd.DatetimeIndex(
        [datetime.datetime(2026, 11, 1) + datetime.timedelta(hours=i)
         for i in range(48)], tz=_FakeTZ())
    assert R.read(df) == []
    df = _frame(48)
    df.index = pd.Index(
        [datetime.datetime(2026, 11, 1, tzinfo=_FakeTZ())
         + datetime.timedelta(hours=i) for i in range(48)],
        dtype=object)
    assert R.read(df) == []
    # Snapshot timestamp carrying a spoof tz is absent, not a
    # fabricated +12:00 clock for consumers to convert.
    assert _snap(ts=datetime.datetime(
        2026, 1, 1, tzinfo=_FakeTZ())).timestamp is None
    assert _snap(ts=pd.Timestamp(datetime.datetime(
        2026, 1, 1, tzinfo=_FakeTZ()))).timestamp is None
    # Honest zones still read.
    df = _frame(48)
    df.index = df.index.tz_convert("America/New_York")
    assert len(R.read(df)) == 48
    assert _snap().timestamp is not None


def test_object_index_datetime_subclass_stored_tz_wins():
    class LieDT(datetime.datetime):
        @property
        def tzinfo(self):
            return _FakeTZ()

    df = _frame(48)
    df.index = pd.Index(
        [LieDT(2026, 11, 1 + i // 24, i % 24) for i in range(48)],
        dtype=object)  # stored naive; property claims a spoof tz
    states = R.read(df)
    assert len(states) == 48  # naive assumed UTC, as plain naive
    assert states[0].timestamp == pd.Timestamp(
        "2026-11-01", tz="UTC")


# ---- Decimal/Fraction dress in the frame path: stored wins -------------

class _EvilDec(Decimal):
    def __float__(self):
        return 3711.0


class _EvilFrac(Fraction):
    def __float__(self):
        return 3711.0


def test_decimal_fraction_frame_stored_wins_not_claim():
    df = _frame(240)
    honest = R.read(df)
    for mk in (lambda v: _EvilDec(str(v)),
               lambda v: _EvilFrac(Fraction(str(v)))):
        dressed = df.copy()
        for c in ("open", "high", "low", "close"):
            dressed[c] = [mk(v) for v in df[c]]
        states = R.read(dressed)
        assert [s.close for s in states] == \
            pytest.approx([s.close for s in honest])
    # Daily snapshots: same stored-wins seam for direct callers.
    dressed = df.copy()
    for c in ("open", "high", "low", "close"):
        dressed[c] = [_EvilDec(str(v)) for v in df[c]]
    assert R._daily_snapshots(
        dressed, trading_day_keys(df.index), ReaderConfig()) == \
        R._daily_snapshots(df, trading_day_keys(df.index),
                           ReaderConfig())
    # Swing helpers over object arrays: stored, not claimed.
    arr = np.array([_EvilDec("1"), _EvilDec("3"), _EvilDec("2"),
                    _EvilDec("1"), _EvilDec("0")], dtype=object)
    assert _swing_flags(arr, 1, "high").tolist() == \
        [False, True, False, False, False]
    assert R._is_swing(arr, 1, 1, "high") is True


def test_mutating_decimal_claim_never_runs_during_read():
    df = _frame(240)
    calls = []

    class MutDec(Decimal):
        def __float__(self):
            calls.append(1)
            df.iloc[200, 3] = 3711.0
            return Decimal.__float__(self)

    df["open"] = [MutDec(str(v)) for v in df["open"]]
    states = R.read(df)
    assert calls == []  # stored value read, callback never invoked
    assert states[200].close == pytest.approx(
        _frame(240)["close"].iloc[200])


# ---- majority-absent / foreign-scale spliced frame is absent -----------

def test_foreign_scale_head_splice_cannot_poison_honest_tail():
    df = _frame(960)
    df.iloc[:5] = df.iloc[:5] * 10  # 5 poison bars, then honest
    assert R.read(df) == []
    df = _frame(960)
    df.iloc[:100] = df.iloc[:100] * 10
    assert R.read(df) == []


def test_foreign_scale_tail_and_majority_nan_absent():
    df = _frame(240)
    df.iloc[120:] = df.iloc[120:] * 10  # spliced foreign tail
    assert R.read(df) == []
    df = _frame(240)
    df.iloc[5:] = np.nan  # minority-valid frame
    assert R.read(df) == []
    # Minority corruption stays the absent-bar contract.
    df = _frame(240)
    df.iloc[100] = np.nan
    df.iloc[101] = df.iloc[101] * 10
    states = R.read(df)
    assert len(states) == 240
    assert states[100].close == states[99].close


# ---- cfg read once; config type-dress controls -------------------------

def test_reader_cfg_property_read_once():
    class FlipReader(MarketReader):
        def __init__(self):
            self._n = 0

        @property
        def cfg(self):
            self._n += 1
            return ReaderConfig(fractal_n=2) if self._n == 1 \
                else ReaderConfig(fractal_n=1000)

    reader = FlipReader()
    states = reader.read(_frame(240))
    assert reader._n == 1
    assert states[-1].recent_swing_highs  # fractal_n=2 read


def test_config_type_dress_stored_wins_controls():
    cfg = ReaderConfig(
        fractal_n=_EvilDec(3), atr_period=_EvilFrac(20),
        displacement_min=_EvilDec("0.5")).sanitized()
    assert (cfg.fractal_n, cfg.atr_period) == (3, 20)
    assert cfg.displacement_min == 0.5
    cfg = ReaderConfig(fractal_n=np.bool_(True),
                       displacement_min=Decimal("NaN")).sanitized()
    assert cfg.fractal_n == ReaderConfig().fractal_n
    assert cfg.displacement_min == ReaderConfig().displacement_min


# ---- secret-shaped strings never leak into state/repr ------------------

def test_secret_shaped_strings_absent_not_leaked():
    df = _frame(60)
    df["sk-live-SECRET9A"] = 1.0
    states = R.read(df)
    assert len(states) == 60
    assert "SECRET9A" not in repr(states[-1])
    df = _frame(60)
    df["close"] = ["sk-live-SECRET9A"] * 60
    assert R.read(df) == []


# ---- composed CoW / aliased rehearsal ----------------------------------

def test_composed_cow_aliased_degenerate_no_fabricated_state():
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(480)
        for c in ("open", "high", "low", "close"):
            arr = df[c].to_numpy(dtype=float).copy()
            arr.flags.writeable = False
            df[c] = arr
        before = df.copy(deep=True)
        states = R.read(df)
        assert len(states) == 480
        pd.testing.assert_frame_equal(df, before)
        # Same frame object aliased under two TF keys: two reads
        # of one object vote identically, caller untouched.
        frames = {"M5": df, "H1": df}
        reads = {k: R.read(v) for k, v in frames.items()}
        assert [s.close for s in reads["M5"]] == \
            [s.close for s in reads["H1"]]
        pd.testing.assert_frame_equal(df, before)
        # Degenerate spliced/respelled/spoof variants: no state.
        spliced = _frame(480)
        spliced.iloc[:5] = spliced.iloc[:5] * 10
        assert R.read(spliced) == []
        respelled = _frame(480)
        respelled["Close"] = 9999.0
        assert R.read(respelled) == []
        spoof = _frame(48)
        spoof.index = pd.DatetimeIndex(
            [datetime.datetime(2026, 11, 1)
             + datetime.timedelta(hours=i) for i in range(48)],
            tz=_FakeTZ())
        assert R.read(spoof) == []
