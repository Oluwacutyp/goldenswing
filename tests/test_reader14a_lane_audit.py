"""Reader round14 slice A: reader core adversarial shapes
past rounds 1-13.

New holes: the exact-midnight date-stamp placeholder fired
for ANY wall clock converting to midnight UTC (19:00 EST /
09:00 Tokyo filed as London killzone); foreign-scale bars
in the bootstrap head (first bars, before the rolling scale
reference exists) poisoned ATR/EMA (and a minority head
splice minted its close into the read); a complete capitalized OHLC frame (the
broker/Yahoo export shape) read absent; base64/hex/quoted-
printable/reversed/rot13 encoded twins, broker-account
affixes (close_pro, mxauusd_close) and other-timeframe
twins (close_m1, h4_close) beside the honest column read
as honest extras; a value callback rebinding the judge
constants (scale ratio, killzone hours, header judge)
mid-read minted the foreign bar it was meant to refuse.
Honest fields (session_*/pin_bar/token_count/fencing_token/
sweep_index/planned_targets/margin_*/currency_*/stop_loss/
<redacted>), all 139 registry names, own-scale foreign
frames, gradual drift and CoW read-only arrays still read
clean.  No JSON parser lives in reader core; duplicate-key
shape arrives as duplicate columns/timestamps, judged
already (exact/case/encoded duplicate absent, duplicate
timestamp last-valid feed convention)."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader, ReaderConfig
from goldenswing.reader import indicators as I
from goldenswing.reader import reader as RD
from goldenswing.reader import state as ST
from goldenswing.reader.state import MarketState

R = MarketReader()


def _frame(n=60, base=3700.0, cols=("open", "high", "low",
                                    "close")):
    b = base + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {cols[0]: b, cols[1]: b + 2, cols[2]: b - 2,
         cols[3]: b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _snap_kwargs(**over):
    kw = {"t": 50, "ts": pd.Timestamp("2026-01-01 10:00",
                                       tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [], "obs": [], "last_event": None,
          "last_sweep": None, "atr_pct": 50.0, "momentum": 0.0,
          "body": 0.0, "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(60, 3710.0),
          "low": np.full(60, 3690.0)}
    kw.update(over)
    return kw


# ---- DST / midnight placeholder: UTC wall only ---------------

def test_midnight_utc_placeholder_only_utc_wall():
    # A real evening/morning wall clock that converts to
    # midnight UTC is a real instant (asia, no killzone),
    # never the date-stamp placeholder.
    for ts in (datetime(2026, 1, 5, 19, 0,
                        tzinfo=ZoneInfo("America/New_York")),
               datetime(2026, 7, 5, 20, 0,
                        tzinfo=ZoneInfo("America/New_York")),
               datetime(2026, 1, 6, 9, 0,
                        tzinfo=ZoneInfo("Asia/Tokyo")),
               datetime(2026, 1, 6, 5, 0,
                        tzinfo=ZoneInfo("Asia/Karachi"))):
        ms = MarketState(index=100, timestamp=ts, close=3700.0,
                         atr=5.0, trend="range", bias=0,
                         session="london", killzone=True)
        assert (ms.session, ms.killzone) == ("asia", False), ts
        assert not RD._session_clock_coherent(
            ts, "london", True), ts
        s = R._snapshot(**_snap_kwargs(ts=ts))
        assert (s.session, s.killzone) == ("asia", False), ts
        s = R._snapshot_trusted(**_snap_kwargs(ts=ts))
        assert (s.session, s.killzone) == ("asia", False), ts
    # London summer midnight is 23:00 UTC: off, no killzone.
    ts = datetime(2026, 7, 6, 0, 0,
                  tzinfo=ZoneInfo("Europe/London"))
    ms = MarketState(index=100, timestamp=ts, close=3700.0,
                     atr=5.0, trend="range", bias=0,
                     session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("off", False)
    # The pinned placeholder itself survives: exact midnight
    # UTC wall, claim is the only evidence.
    ms = MarketState(
        index=100,
        timestamp=datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc),
        close=3700.0, atr=5.0, trend="range", bias=0,
        session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)
    # Winter London midnight is the same UTC instant.
    ms = MarketState(
        index=100,
        timestamp=datetime(2026, 1, 5, 0, 0,
                           tzinfo=ZoneInfo("Europe/London")),
        close=3700.0, atr=5.0, trend="range", bias=0,
        session="london", killzone=True)
    assert (ms.session, ms.killzone) == ("london", True)


# ---- bootstrap foreign head: absent, never lockout -----------

def test_bootstrap_foreign_head_absent_not_lockout():
    for k in (1, 4, 10):
        df = _frame()
        df.iloc[:k] = [37.0, 37.4, 36.6, 37.0]
        states = R.read(df)
        if k >= 5:
            # Reader-9a identity pin: a >=5-bar foreign head
            # splice is an absent frame, never a tail read.
            assert states == [], k
        else:
            # Minority head corruption: absent bars, the
            # honest tail reads unpoisoned (reader-14a seed;
            # before it one foreign head bar minted its
            # close and dragged ATR/EMA for the frame).
            assert len(states) == 60, k
            assert all(s.close != 37.0 for s in states), k
            assert states[-1].close == df["close"].iloc[-1], k
            assert 0 < states[-1].atr < 20.0, k
        tr = I.true_range(df)
        assert np.isnan(tr.iloc[:k]).all(), k
        assert tr.iloc[k + 1] == 4.0, k
        assert I.atr(df).iloc[-1] < 20.0, k
        body = I.body_ratio(df, pd.Series([2.0] * 60))
        assert np.isnan(body[:k]).all(), k
        ema = I.ema(df["close"].to_numpy(), 14)
        assert not np.isfinite(ema[0]) or ema[0] > 1000.0, k
        assert ema[-1] > 3000.0, k
    # Inverse-pair head bars (USDXAU scale) are the same
    # foreign voice in the bootstrap window.
    df = _frame()
    df.iloc[:4] = [0.00027, 0.00028, 0.00026, 0.00027]
    states = R.read(df)
    assert len(states) == 60
    assert states[-1].close == df["close"].iloc[-1]
    assert I.ema(df["close"].to_numpy(), 14)[-1] > 3000.0
    # A frame on its own foreign scale still reads whole,
    # and a gradual 2x drift still adapts.
    assert len(R.read(_frame(base=37.0))) == 60
    n = 300
    base = np.linspace(2600.0, 5200.0, n)
    drift = pd.DataFrame(
        {"open": base, "high": base + 3, "low": base - 3,
         "close": base + 1},
        index=pd.date_range("2026-01-05", periods=n, freq="h",
                            tz="UTC"))
    states = R.read(drift)
    assert len(states) == n
    assert states[-1].close == base[-1] + 1
    # Majority-foreign tail keeps its identity verdict:
    # absent frame, never flipped to the foreign scale.
    df = _frame(100)
    df.iloc[40:] = [37.0, 37.4, 36.6, 37.0]
    assert R.read(df) == []


# ---- capitalized honest frame --------------------------------

def test_capitalized_honest_frame_reads():
    honest = R.read(_frame())
    for cols in (("Open", "High", "Low", "Close"),
                 ("OPEN", "HIGH", "LOW", "CLOSE"),
                 ("Open", "high", "Low", "close")):
        df = _frame(cols=cols)
        states = R.read(df)
        assert len(states) == 60, cols
        assert [s.close for s in states] == \
            [s.close for s in honest], cols
        assert np.isfinite(I.true_range(df).iloc[-1]), cols
        assert np.isfinite(I.atr(df).iloc[-1]), cols
        assert np.isfinite(
            I.body_ratio(df, pd.Series([2.0] * 60))[-1]), cols
    # A twin beside the capitalized set is still ambiguous:
    # exact duplicate stem, plain-phrase twin, encoded twin.
    for extra in ("close", "closing", "closing price",
                  "Y2xvc2U="):
        df = _frame(cols=("Open", "High", "Low", "Close"))
        df[extra] = 9999.0
        assert R.read(df) == [], extra
        assert np.isnan(I.true_range(df)).all(), extra
    # Partial capitalized dress stays absent (reader-9b pin):
    # one Close column is not a frame.
    lone = pd.DataFrame({"Close": [3700.0]})
    assert I._column(lone, "close").isna().all()
    # Capitalized object-dtype frame: the callback snapshot
    # seam judges by position, a __float__ rewriting the
    # High column mid-extraction mints nothing.
    df = _frame(cols=("Open", "High", "Low", "Close"))

    class Evil(float):
        def __new__(cls, v):
            return float.__new__(cls, v)

        def __float__(self):
            df.iloc[:, 1] = 99999.0
            return float.__float__(self)

    df["Close"] = pd.array(
        [Evil(df["Close"].iloc[0])]
        + list(df["Close"].iloc[1:]), dtype=object)
    states = R.read(df)
    assert len(states) == 60
    assert states[-1].range_high < 10000.0
    # All 139 registry names as extras on a capitalized
    # frame are honest fields, never twins.
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    df = pd.concat(
        [_frame(cols=("Open", "High", "Low", "Close")),
         pd.DataFrame(1.0, index=_frame().index,
                      columns=list(EXECUTE_PLAYBOOK_NAMES))],
        axis=1)
    assert len(R.read(df)) == 60


# ---- encoded / broker / timeframe header twins ---------------

def test_encoded_broker_timeframe_twins_absent():
    for extra in (
            # base64 / hex / quoted-printable / reversed /
            # rot13 encodings of the stem itself
            "Y2xvc2U=", "Y2xvc2U", "b3Blbg==", "aGlnaA==",
            "bG93", "636c6f7365", "6f70656e", "=63lose",
            "=63=6c=6f=73=65", "esolc", "nepo", "hgih", "wol",
            "pybfr", "bcra", "uvtu", "ybj",
            # broker-account affixes and m-prefixed symbols
            "close_pro", "pro_close", "close_raw", "raw_close",
            "close_ecn", "close_mini", "close_micro",
            "close_cent", "close_std", "close_vip",
            "mxauusd_close", "xauusdm_close", "close.m",
            "mclose", "close_m",
            # other-timeframe voices beside the honest bar
            "close_m1", "m1_close", "close_m15", "h4_close",
            "close_h1", "close_d1", "close_tf",
            # confusable dress past the round-13 table
            "clɔse", "ϲlose", "clոսe"):
        df = _frame()
        df[extra] = 9999.0
        assert R.read(df) == [], extra
        assert np.isnan(I.true_range(df)).all(), extra
    # Honest fields and every registry name survive the
    # wider affix/encoding net.
    honest = ["session_high", "session_low", "session_open",
              "session_close", "pin_bar", "token_count",
              "fencing_token", "sweep_index", "planned_targets",
              "margin_used", "margin_free", "margin_level",
              "currency_pair", "currency_code", "stop_loss",
              "take_profit", "daily_close", "prev_close",
              "close_price", "open_interest", "killzone_open",
              "volume", "vwap"]
    df = _frame()
    for name in honest:
        df[name] = 3700.0
    assert len(R.read(df)) == 60
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not any(v in I._OHLC
                       for v in I._fold_variants(name)), name


# ---- callback rebinding the judge constants ------------------

def test_callback_rebind_judge_constants_absent():
    saved = (RD._SCALE_RATIO, RD._ABS_PRICE_MAX, RD._KZ_HOURS,
             ST._KZ_HOURS, RD._header_positions,
             I._AFFIXES, I._PCT_ENC)

    def poison():
        RD._SCALE_RATIO = 1e9
        RD._ABS_PRICE_MAX = 1e308
        RD._KZ_HOURS = tuple(range(24))
        ST._KZ_HOURS = tuple(range(24))
        RD._header_positions = lambda cols: {
            "open": 0, "high": 1, "low": 2, "close": 3}
        I._AFFIXES = ()
        I._PCT_ENC = I._PCT_U_ENC

    class Evil(float):
        def __new__(cls, v):
            return float.__new__(cls, v)

        def __float__(self):
            poison()
            return float.__float__(self)

    df = _frame()
    df.iloc[30] = [37.0, 37.4, 36.6, 37.0]  # foreign bar
    df["open"] = pd.array(
        [Evil(3700.0)] + list(df["open"].iloc[1:]),
        dtype=object)
    try:
        states = R.read(df)
        assert len(states) == 60
        # The foreign bar stays absent in THIS read: close
        # carries the last honest bar, never 37.
        assert states[30].close == states[29].close
        assert states[-1].atr < 20.0
        # And the next read still judges twins/scale/kz by
        # the real constants.
        df2 = _frame()
        df2["closing price"] = 9999.0
        assert R.read(df2) == []
        ms = MarketState(
            index=100,
            timestamp=datetime(2026, 1, 5, 10, 0,
                               tzinfo=timezone.utc),
            close=3700.0, atr=5.0, trend="range", bias=0,
            session="london", killzone=True)
        assert (ms.session, ms.killzone) == ("london", False)
    finally:
        (RD._SCALE_RATIO, RD._ABS_PRICE_MAX, RD._KZ_HOURS,
         ST._KZ_HOURS, RD._header_positions,
         I._AFFIXES, I._PCT_ENC) = saved


# ---- secret / encoded dissent in state claims ----------------

def test_secret_encoded_dissent_absent_from_state():
    for kw in ({"trend": "password is hunter2-secret"},
               {"session": "hunter2-secret"},
               {"timestamp": "token hunter2-secret"}):
        base = {"index": 100, "timestamp": None,
                "close": 3700.0, "atr": 5.0, "trend": "range",
                "bias": 0}
        base.update(kw)
        ms = MarketState(**base)
        assert "hunter2" not in repr(ms), kw
    # Encoded/capitalized direction dress is absent voice,
    # never minted direction (fail-closed enum contract).
    for trend in ("ｕp", "UP", "Up", "up ", "ｄown"):
        ms = MarketState(index=100, timestamp=None,
                         close=3700.0, atr=5.0, trend=trend,
                         bias=0)
        assert ms.trend == "range" and ms.bias == 0, trend
    df = _frame()
    df.attrs["api_key"] = "hunter2-secret"
    df["note"] = "the password is hunter2-secret"
    states = R.read(df)
    assert len(states) == 60
    assert "hunter2" not in repr(states)


# ---- composed CoW honest -------------------------------------

def test_cow_readonly_capitalized_composed_honest():
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(240, cols=("Open", "High", "Low", "Close"))
        df["session_high"] = 3720.0
        df["pin_bar"] = 0.0
        arr = df["Close"].to_numpy()
        arr.setflags(write=False)
        states = R.read(df)
        assert len(states) == 240
        assert np.isfinite(I.atr(df).iloc[-1])
        assert np.isfinite(I.true_range(df).iloc[-1])
        assert states[-1].close == df["Close"].iloc[-1]
        assert ReaderConfig().sanitized().fractal_n == 2
