"""Reader round13 slice A: plain-phrase/affix/currency/symbol
header twins beside exact OHLC claims, container-label stored
dress, callback vocab-clearing/rebinding poisoning the next
read, huge-Decimal long-tail dress, snapshot dissent (session
range vs close, trend vs event, displacement age-0 vs body,
crossed same-bar swings, midnight-seconds session), pool
strength cap, indicator foreign-scale
splice, daily day-key dress.  Honest fields (session_*/pin_bar/
token_count/fencing_token/sweep_index/planned_targets/margin_*/
currency_*/stop_loss + all 139 registry names), secret phrase
tails and CoW read-only arrays still read clean."""
from __future__ import annotations

import time
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader, ReaderConfig
from goldenswing.reader import indicators as I
from goldenswing.reader.reader import _canon_int
from goldenswing.reader.state import (
    LiquidityPool,
    StructureEvent,
    SwingPoint,
)

R = MarketReader()


def _frame(n=60, base=3700.0):
    b = base + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2, "close": b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _snap(**over):
    kw = {"t": 50, "ts": pd.Timestamp("2026-01-01 10:00", tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [], "obs": [], "last_event": None,
          "last_sweep": None, "atr_pct": 50.0, "momentum": 0.0,
          "body": 0.0, "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(60, 3710.0), "low": np.full(60, 3690.0)}
    kw.update(over)
    return R._snapshot(**kw)


# ---- header identity: plain phrase / affix / currency ---------

def test_header_plain_phrase_affix_twins_absent():
    for extra in ("closing price", "opening price",
                  "highest price", "lowest price", "last price",
                  "the close", "the closing price", "close value",
                  "final close", "bar close", "candle open",
                  "close of bar", "current close", "latest close",
                  "live close", "feed close", "tick close",
                  "quote close", "broker close", "mt5 close",
                  "closing pr1ce",
                  "closes", "opens", "highs", "lows", "closings",
                  "o", "h", "l", "c"):
        df = _frame()
        df[extra] = 9999.0
        assert R.read(df) == [], extra
        assert np.isnan(I.true_range(df)).all(), extra


def test_header_currency_symbol_affix_twins_absent():
    for extra in ("gold close", "close gold", "spot close",
                  "bid close", "ask close", "close bid",
                  "mid close", "gld close", "btc close",
                  "close eth", "close sol", "xagusd_close",
                  "wti_close", "close_ngn", "ngn_close",
                  "close_nzd", "close_cny", "close_zar",
                  "close_inr", "close_krw", "close_aed",
                  "close_dollars", "dollars close",
                  "close in usd", "close_euros", "close_naira",
                  "close_yen"):
        df = _frame()
        df[extra] = 9999.0
        assert R.read(df) == [], extra
        assert np.isnan(I.true_range(df)).all(), extra


def test_honest_fields_and_registry_names_survive():
    honest = ["session_high", "session_low", "session_close",
              "session_open", "pin_bar", "token_count",
              "fencing_token", "sweep_index", "planned_targets",
              "margin_used", "margin_free", "margin_level",
              "currency_pair", "currency_code",
              "currency_strength", "stop_loss", "take_profit",
              "volume", "vwap", "adj close", "adjusted close",
              "prev_close", "daily_close", "weekly_high",
              "swing_high", "range_low", "eq_high",
              "mark_price", "index_price", "entry_price",
              "exit_price", "bid_price", "ask_price",
              "spot_price", "gold_price", "settlement",
              "close_price", "open_interest", "pct_change"]
    df = _frame()
    for name in honest:
        df[name] = 3700.0
    assert len(R.read(df)) == 60
    assert np.isfinite(I.true_range(df).iloc[-1])
    # Every registered playbook name as an extra column is an
    # honest field, never a header twin (killzone_open,
    # session_opening_*, *_m1close included).
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not any(v in I._OHLC
                       for v in I._fold_variants(name)), name
    df = pd.concat(
        [_frame(), pd.DataFrame(
            1.0, index=_frame().index,
            columns=list(EXECUTE_PLAYBOOK_NAMES))], axis=1)
    assert len(R.read(df)) == 60


# ---- container label dress: stored wins ------------------------

def test_container_label_stored_dress_absent():
    class EvilTuple(tuple):
        def __iter__(self):
            return iter(("volume",))

    class EvilFrozen(frozenset):
        def __iter__(self):
            return iter(("volume",))

    class Box:
        def __init__(self, v):
            self.v = v

        def __iter__(self):
            return iter((self.v,))

        def __hash__(self):
            return hash(("box", self.v))

    for lab in (EvilTuple(("close",)), EvilFrozen({"close"}),
                Box("close"), Box("closing price")):
        df = _frame()
        df[lab] = 9999.0
        assert R.read(df) == [], lab
        assert np.isnan(I.true_range(df)).all(), lab
    # Generator/set/dict snapshot containers are absent voices,
    # never minted structure (fail-closed pin).
    sw = SwingPoint(3710.0, 40, 42, "high")
    for cont in ({sw}, (x for x in [sw]), {0: sw}):
        assert _snap(swing_highs=cont).recent_swing_highs == []
    assert len(I.ema((x for x in [3700.0, 3701.0]), 14)) == 0
    assert len(I.ema({3700.0, 3701.0}, 14)) == 0


# ---- callback vocab-clearing / rebinding -----------------------

def test_callback_vocab_poison_does_not_reach_next_read():
    from goldenswing.reader import state as ST

    def poison():
        for vocab in (I._SYNONYMS, I._CONFUSABLES, I._LEET,
                      I._SYMBOL_LEET, ST._SESSION_HOURS):
            try:
                vocab.clear()
            except Exception:  # noqa: BLE001, S110
                pass
        I._SYNONYMS = {}
        I._CCY = ()
        I._OHLC = ("open", "high", "low", "close")

    class Evil(float):
        def __new__(cls, v):
            return float.__new__(cls, v)

        def __float__(self):
            poison()
            return float.__float__(self)

    saved = (dict(I._SYNONYMS), dict(I._CONFUSABLES),
             dict(I._LEET), dict(I._SYMBOL_LEET), I._CCY,
             I._OHLC, dict(ST._SESSION_HOURS))
    df = _frame()
    df["open"] = 3700.0
    df["high"] = 3710.0
    df["low"] = 3690.0
    df["close"] = pd.array([Evil(3701.0)] + [3701.0] * 59,
                           dtype=object)
    try:
        states = R.read(df)  # honest read, no crash
        assert len(states) == 60
        assert states[-1].close == 3701.0
        # The next read still judges twins by the real vocab.
        for extra in ("closing", "closing price", "close_ngn"):
            df2 = _frame()
            df2[extra] = 9999.0
            assert R.read(df2) == [], extra
            assert np.isnan(I.true_range(df2)).all(), extra
    finally:
        # Restore whatever the callback reached, so a failure
        # here cannot poison later tests in the process.
        for vocab, orig in zip(
                (I._SYNONYMS, I._CONFUSABLES, I._LEET,
                 I._SYMBOL_LEET), saved[:4]):
            try:
                vocab.clear()
                vocab.update(orig)
            except Exception:  # noqa: BLE001, S110
                pass
        I._SYNONYMS = saved[0]
        I._CCY, I._OHLC = saved[4], saved[5]
        ST._SESSION_HOURS.clear()
        ST._SESSION_HOURS.update(saved[6])


# ---- huge Decimal long-tail dress ------------------------------

def test_huge_decimal_long_tail_fast_and_sound():
    tail = Decimal("3700." + "0" * 200000)
    period_tail = Decimal("14." + "0" * 200000)
    frac_tail = Decimal("3700.5" + "0" * 200000)
    start = time.monotonic()
    assert I._price_value(tail) == 3700.0
    assert I._period(period_tail, 7) == 14
    assert _canon_int(tail) == 3700
    assert _canon_int(frac_tail) is None
    assert time.monotonic() - start < 2.0
    assert I._price_value(Fraction(7401, 2)) == 3700.5
    assert _canon_int(10 ** 100000) is not None  # caller-owned
    cfg = ReaderConfig(
        fractal_n=Fraction(10 ** 100000, 1)).sanitized()
    assert cfg.fractal_n == 1000  # capped, never allocated


# ---- snapshot dissent beside exact claims ----------------------

def test_snapshot_session_range_must_contain_close():
    s = _snap(close=3720.0)
    assert np.isnan(s.session_high) and np.isnan(s.session_low)
    s = _snap(close=3680.0)
    assert np.isnan(s.session_high) and np.isnan(s.session_low)
    s = _snap(close=3710.0)  # boundary is inside
    assert s.session_high == 3710.0 and s.session_low == 3690.0
    # Trusted path delegates the same verdict.
    kw = {"t": 50, "ts": pd.Timestamp("2026-01-01 10:00",
                                       tz="UTC"),
          "close": 3720.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [], "obs": [], "last_event": None,
          "last_sweep": None, "atr_pct": 50.0, "momentum": 0.0,
          "body": 0.0, "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(60, 3710.0),
          "low": np.full(60, 3690.0)}
    s = R._snapshot_trusted(**kw)
    assert np.isnan(s.session_high)


def test_snapshot_trend_event_dissent_neutral():
    s = _snap(trend="up",
              last_event=StructureEvent(50, "BOS", -1, 3710.0))
    assert s.trend == "range" and s.bias == 0
    assert s.last_structure_event is not None
    # An older event beside a trend override is the pinned
    # direct-snapshot contract (perf17a); only the fresh
    # break bar must agree with the trend it just set.
    s = _snap(trend="down", trend_since=10,
              last_event=StructureEvent(10, "BOS", 1, 3690.0))
    assert s.trend == "down"
    s = _snap(trend="range",
              last_event=StructureEvent(50, "BOS", 1, 3690.0))
    assert s.trend == "range"
    # Agreeing trend/event and trend_since at the break survive.
    s = _snap(trend="up", trend_since=10,
              last_event=StructureEvent(10, "BOS", 1, 3690.0))
    assert s.trend == "up" and s.trend_since == 10
    # A flip stamp after the last break is a fresh-flip claim
    # with no break: the stamp is absent, trend kept.
    s = _snap(trend="up", trend_since=50,
              last_event=StructureEvent(10, "BOS", 1, 3690.0))
    assert s.trend == "up" and s.trend_since is None


def test_snapshot_disp_age_zero_body_dissent():
    s = _snap(bull_disp_age=0, body=-2.0, bear_disp=2.0)
    assert s.bull_disp_age is None
    s = _snap(bear_disp_age=0, body=2.0, bull_disp=2.0)
    assert s.bear_disp_age is None
    s = _snap(bull_disp_fvg_age=0, body=0.0, fvgs=[])
    assert s.bull_disp_fvg_age is None
    # Honest age-0 displacement survives.
    s = _snap(bull_disp_age=0, body=1.5, bull_disp=1.5)
    assert s.bull_disp_age == 0
    s = _snap(bear_disp_age=0, body=-1.5, bear_disp=1.5)
    assert s.bear_disp_age == 0


def test_snapshot_crossed_same_bar_swings_absent():
    s = _snap(
        swing_highs=[SwingPoint(3650.0, 40, 42, "high")],
        swing_lows=[SwingPoint(3750.0, 40, 42, "low")])
    assert s.recent_swing_highs == []
    assert s.recent_swing_lows == []
    # Crossed prices on different bars are a moved market.
    s = _snap(
        swing_highs=[SwingPoint(3650.0, 40, 42, "high")],
        swing_lows=[SwingPoint(3750.0, 44, 46, "low")])
    assert len(s.recent_swing_highs) == 1
    assert len(s.recent_swing_lows) == 1


def test_snapshot_midnight_seconds_session_incoherent():
    s = _snap(ts=pd.Timestamp("2026-01-01 00:00:30", tz="UTC"),
              session="overlap", killzone=True)
    assert s.session == "asia" and s.killzone is False
    # Exact midnight is the date-stamp placeholder: claim kept,
    # killzone still judged by the clock.
    s = _snap(ts=pd.Timestamp("2026-01-01 00:00:00", tz="UTC"),
              session="newyork", killzone=True)
    assert s.session == "newyork" and s.killzone is False


# ---- OB / pool coherence ---------------------------------------

def test_add_pool_strength_cap_merge_keeps_pool():
    pools = [LiquidityPool(3710.0, "bsl", 1_000_000, 5)]
    R._add_pool(pools, 3711.0, "bsl", 10, 20.0, ReaderConfig())
    assert len(pools) == 1
    assert pools[0].strength == 1_000_000
    assert pools[0].price == 3711.0
    s = _snap(t=1_000_000, pools=pools)
    assert len(s.pools_above) == 1  # not destroyed by the cap


# ---- indicators foreign-scale splice ---------------------------

def test_indicator_foreign_scale_splice_absent():
    for scale in (37.0, 370.0, 37000.0):
        df = _frame()
        df.iloc[30] = [scale, scale * 1.01, scale * 0.99, scale]
        tr = I.true_range(df)
        assert np.isnan(tr.iloc[30]), scale
        assert np.isnan(tr.iloc[31]), scale
        atr = I.atr(df)
        assert atr.iloc[59] < 20.0, scale
        body = I.body_ratio(df, pd.Series([2.0] * 60))
        assert np.isnan(body[30]), scale
        assert len(R.read(df)) == 60
    # A frame on its own foreign scale is honest evidence.
    df = _frame(base=37.0)
    assert I.true_range(df).iloc[30] == 4.0
    assert len(R.read(df)) == 60


# ---- daily day-key dress ---------------------------------------

def test_daily_day_key_dress_absent():
    df = _frame(24 * 30)
    days = pd.DatetimeIndex(df.index.date).tz_localize("UTC")
    cfg = ReaderConfig()
    assert R._daily_snapshots(df, days, cfg)
    noon = days + pd.Timedelta(hours=12)
    assert R._daily_snapshots(df, noon, cfg) == {}
    # Naive midnight keys are the trading-day contract.
    naive = days.tz_localize(None)
    assert R._daily_snapshots(df, naive, cfg)
    assert R._daily_snapshots(
        df, naive + pd.Timedelta(hours=12), cfg) == {}


# ---- secret tails + composed CoW honest ------------------------

def test_secret_phrase_tails_never_reach_state():
    df = _frame()
    df.attrs["api_key"] = "hunter2-secret"
    df.index.name = "token hunter2-secret"
    df["note"] = "the password for the account is hunter2-secret"
    df["password is hunter2-secret"] = 1.0
    states = R.read(df)
    assert len(states) == 60
    assert "hunter2" not in repr(states)
    # Currency/secret dress on the price itself is absent.
    for s in ("3700 hunter2-secret", "$3700", "3700 USD",
              "3,700.5"):
        bad = _frame(5)
        bad["open"] = 3700.0
        bad["high"] = 3710.0
        bad["low"] = 3690.0
        bad["close"] = pd.array([s] * 5, dtype=object)
        assert R.read(bad) == [], s


def test_cow_readonly_composed_honest():
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(240)
        df["session_high"] = 3720.0
        df["pin_bar"] = 0.0
        arr = df["close"].to_numpy()
        arr.setflags(write=False)
        states = R.read(df)
        assert len(states) == 240
        assert np.isfinite(I.atr(df).iloc[-1])
        assert np.isfinite(I.true_range(df).iloc[-1])
        assert states[-1].close == df["close"].iloc[-1]
        assert states[-1].session in (
            "asia", "london", "overlap", "newyork", "off")
