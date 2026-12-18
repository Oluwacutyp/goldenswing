"""Feed round9 slice C: tick_log + webterminal degenerate audit.

New shapes past feed8c: Greek/leet/quadruple-encoded respelled
keys beside the honest claim, Decimal prints refused while
Fraction/numpy served, a lying Fraction epoch re-stamping a
normalize row, divergent spread/mid claims warehoused/exported
beside honest bid/ask, logger symbol relabeled between calls,
tail/floor/expected-size state poisoned between calls (exact
duplicate and inversion appended, external tail bypassed),
prune evicting the currently-open day file, web-terminal
respelled attributes and volume/time/mid alias claims ignored
beside the served quote, feed offset/client swapped between
calls, and leet/double-encoded/new-token secret shapes.
Plus a CoW read-only composed rehearsal.
"""
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.feed import webterminal_adapter as wt
from goldenswing.feed.tick_log import (
    TickLogger,
    export_tick_history,
    normalize_tick_frame,
)

UTC = timezone.utc


def _now():
    return datetime.now(UTC).replace(microsecond=0)


def _tick(t, bid=4000.0, **kw):
    return {"time": t, "bid": bid,
            "ask": kw.pop("ask", bid + 0.3), **kw}


def test_respelled_encoded_keys_and_decimal_type_dress(tmp_path):
    t = _now() - timedelta(minutes=5)
    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")
    # Greek beta / script-g / quadruple-encoded second claims.
    for key, value in [("βid", 1.0), ("symβol", "EURUSD"),
                       ("flaɡs", 1), ("%25252562id", 1.0),
                       ("\\\\u0062id", 1.0)]:
        assert logger.log({**_tick(t), key: value}) is False, key
    # Decimal is an exact measurement like Fraction/numpy;
    # a lying Decimal subclass reads by its underlying value.
    class EvilDec(Decimal):
        def __float__(self):
            return 9999.0

    assert logger.log({"time": t, "bid": EvilDec("4000"),
                       "ask": Decimal("4000.3")}) is True
    logger.close()
    df = pd.DataFrame({
        "time": [t, t + timedelta(seconds=1)],
        "bid": [Decimal(4000), Decimal("4000.5")],
        "ask": [Decimal("4000.3"), Decimal("4000.8")]})
    assert normalize_tick_frame(
        df, symbol="XAUUSD")["bid"].tolist() == [4000.0, 4000.5]
    df = pd.DataFrame({"time": [t], "bid": [4000.0],
                       "ask": [4000.3], "βid": [1.0]})
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 0
    # Lying Fraction epoch: underlying stamp is a year old,
    # __float__ claims now — never re-stamped into the window.
    class LyingFrac(Fraction):
        def __float__(self):
            return float(t.timestamp())

    old = int((t - timedelta(days=365)).timestamp())
    df = pd.DataFrame({"time": [LyingFrac(old)], "bid": [4000.0],
                       "ask": [4000.3]})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert out["time"].tolist() == [
        datetime.fromtimestamp(old, tz=UTC).strftime(
            "%Y-%m-%dT%H:%M:%S.%f+00:00")]
    # Web-terminal Decimal parity.
    served = wt.tick_to_dict(NS(
        symbol="XAUUSD", bid=EvilDec("4000"),
        ask=Decimal("4000.3"), timestamp=int(time.time()),
        spread=30))
    assert served["bid"] == 4000.0


def test_divergent_spread_mid_claims_never_warehoused(tmp_path):
    t = _now() - timedelta(minutes=5)
    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")
    assert logger.log(_tick(t, spread=999.0)) is False
    assert logger.log(_tick(t, mid=1.0)) is False
    assert logger.log(_tick(t, spread="0.3")) is False
    assert logger.log(_tick(t, spread=0.3, mid=4000.15)) is True
    logger.close()
    df = pd.DataFrame({
        "time": [t, t + timedelta(seconds=1),
                 t + timedelta(seconds=2)],
        "bid": [4000.0, 4000.5, 4001.0],
        "ask": [4000.3, 4000.8, 4001.3],
        "spread": [999.0, 0.3, 0.3], "mid": [4000.15, 1.0, 4001.15]})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert out["bid"].tolist() == [4001.0]
    with pytest.raises(ValueError):
        wt.tick_to_dict(NS(symbol="XAUUSD", bid=4000.0,
                           ask=4000.3, timestamp=int(time.time()),
                           spread=30, mid=1.0))


def test_logger_identity_and_state_poison_between_calls(tmp_path):
    t = _now() - timedelta(minutes=5)
    # Symbol relabeled to another valid series between calls.
    logger = TickLogger(tmp_path / "sym", symbol="XAUUSD")
    logger.symbol = "EURUSD"
    assert logger.log(_tick(t, symbol="EURUSD")) is False
    logger.close()
    # Disabled (injected label) logger flipped on + relabeled.
    logger = TickLogger(tmp_path / "dis", symbol="=evil")
    logger._disabled = False
    logger.symbol = "XAUUSD"
    assert logger.log(_tick(t)) is False
    logger.close()
    # Seen-set cleared between calls: exact duplicate refused.
    logger = TickLogger(tmp_path / "seen", symbol="XAUUSD")
    assert logger.log(_tick(t)) is True
    for tail in logger._tails.values():
        tail["seen"] = set()
    assert logger.log(_tick(t)) is False
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5)) \
        is True
    logger.close()
    lines = next((tmp_path / "seen").glob("*.csv")) \
        .read_text().strip().splitlines()
    assert len(lines) == 3
    # Tail/floor cleared between calls: inversion refused,
    # proven state restored from the file.
    logger = TickLogger(tmp_path / "floor", symbol="XAUUSD")
    assert logger.log(_tick(t + timedelta(seconds=10), 4001.0)) \
        is True
    logger._floor_key = None
    for tail in logger._tails.values():
        tail["key"] = None
        tail["bid"] = None
        tail["seen"] = set()
    assert logger.log(_tick(t, 4000.0)) is False
    assert logger.log(_tick(t + timedelta(seconds=11), 4001.1)) \
        is True
    logger.close()
    # External append + expected-size poison: the file's real
    # tail judges, never the poisoned size claim.
    logger = TickLogger(tmp_path / "ext", symbol="XAUUSD")
    assert logger.log(_tick(t)) is True
    path = next((tmp_path / "ext").glob("*.csv"))
    with path.open("a") as fh:
        fh.write(f"XAUUSD,{(t + timedelta(seconds=10)).isoformat()},"
                 "4001.00000,4001.30000,1,0,0.30000\n")
    logger._expected_size = path.stat().st_size
    assert logger.log(_tick(t + timedelta(seconds=5), 4000.5)) \
        is False
    assert logger.log(_tick(t + timedelta(seconds=11), 4001.1)) \
        is True
    logger.close()
    stamps = [ln.split(",")[1] for ln in
              path.read_text().strip().splitlines()[1:]]
    assert stamps == sorted(stamps) and len(stamps) == 3


def test_prune_never_evicts_open_day_file(tmp_path):
    now = _now()
    logger = TickLogger(tmp_path / "wh", symbol="XAUUSD",
                        retain_days=0)
    yesterday = now - timedelta(days=1)
    assert logger.log(_tick(yesterday)) is True
    logger._day = None  # poisoned/cleared open-day claim
    assert logger.prune(today=now.strftime("%Y%m%d")) == []
    files = list((tmp_path / "wh").glob("*.csv"))
    assert len(files) == 1
    assert logger.log(_tick(yesterday + timedelta(seconds=1),
                            4000.5)) is True
    logger.close()
    assert len(files[0].read_text().strip().splitlines()) == 3


class _Client:
    def __init__(self, rows):
        self.rows = rows

    def get_candles(self, *args, **kwargs):
        return self.rows

    def on_tick(self, cb):
        self.cb = cb


def _candles(n=5, step=3600, close=4000.0):
    base = int(time.time()) // step * step
    return [NS(symbol="XAUUSD", time=base - step * i,
               open=close, high=close + 1, low=close - 1,
               close=close, tick_volume=1, spread=30)
            for i in range(n, 0, -1)]


def test_wt_respelled_attrs_and_alias_claims():
    now_s = int(time.time())

    class Rec:
        symbol = "XAUUSD"
        bid = 4000.0
        ask = 4000.3
        timestamp = now_s
        spread = 30

        @property
        def Symbol(self):
            return "EURUSD"

    with pytest.raises(ValueError):
        wt.tick_to_dict(Rec())
    # Volume alias is a claim: used when canonical is absent,
    # refused when the two claims diverge.
    served = wt.tick_to_dict(NS(
        symbol="XAUUSD", bid=4000.0, ask=4000.3,
        timestamp=now_s, spread=30, volume=7))
    assert served["tick_volume"] == 7.0
    with pytest.raises(ValueError):
        wt.tick_to_dict(NS(
            symbol="XAUUSD", bid=4000.0, ask=4000.3,
            timestamp=now_s, spread=30, tick_volume=1,
            volume=999999))
    # Time alias likewise.
    served = wt.tick_to_dict(NS(
        symbol="XAUUSD", bid=4000.0, ask=4000.3,
        time=now_s, spread=30))
    assert served["bid"] == 4000.0
    with pytest.raises(ValueError):
        wt.tick_to_dict(NS(
            symbol="XAUUSD", bid=4000.0, ask=4000.3,
            timestamp=now_s, time=now_s - 3600, spread=30))
    # Candle alias claims: divergent volume absent whole,
    # timestamp-only record is a real candle.
    base = now_s // 3600 * 3600
    rows = [NS(symbol="XAUUSD", time=base, open=4000.0,
               high=4001.0, low=3999.0, close=4000.0,
               tick_volume=1, volume=999999, spread=30)]
    assert len(wt.candles_to_frame(rows, timeframe="H1")) == 0
    rows = [NS(symbol="XAUUSD", timestamp=base, open=4000.0,
               high=4001.0, low=3999.0, close=4000.0,
               volume=7, spread=30)]
    frame = wt.candles_to_frame(rows, timeframe="H1")
    assert frame["volume"].tolist() == [7]


def test_wt_feed_identity_pinned_between_calls():
    feed = wt.WebTerminalFeed(_Client(_candles()), "XAUUSD")
    assert len(feed.bars("H1", 5)) == 5
    # Offset swapped between calls never shifts the series.
    feed._utc_offset_seconds = 3600
    frame = feed.bars("H1", 5)
    assert frame.index[-1].timestamp() == \
        int(time.time()) // 3600 * 3600 - 3600
    # Client callable swapped between calls is refused.
    feed._get_candles = lambda *a, **k: _candles(close=1.1)
    with pytest.raises(wt.MT5Unavailable):
        feed.bars("H1", 5)


def test_wt_secret_leet_encoded_and_new_token_shapes():
    secrets = [
        "passw0rd=hunter2x", "p@ssword=hunter2x",
        "ap1_key=hunter2x", "t0ken=hunter2x",
        "token%253Dhunter2x", "glpat-" + "A" * 20,
        "hf_" + "B" * 34, "npm_" + "C" * 36,
        "pypi-" + "D" * 20, "ASIA" + "E" * 16,
        "Cookie: session=abc123x; other=def456x",
    ]
    for secret in secrets:
        detail = wt._safe_detail(Exception(f"failed {secret}"))
        for leak in ("hunter2x", "AAAA", "BBBB", "CCCC", "DDDD",
                     "EEEE", "abc123x", "def456x"):
            assert leak not in detail, secret[:16]


def test_composed_cow_healthy_corrupt_restore(tmp_path):
    t = _now() - timedelta(minutes=10)
    with pd.option_context("mode.copy_on_write", True):
        bid = np.array([4000.0, 4000.5, 4001.0])
        bid.setflags(write=False)
        ask = np.array([4000.3, 4000.8, 4001.3])
        ask.setflags(write=False)
        df = pd.DataFrame({
            "time": [t, t + timedelta(seconds=1),
                     t + timedelta(seconds=2)],
            "bid": bid, "ask": ask, "volume": [7, 8, 9],
            "spread": [0.3, 999.0, 0.3]})
        before = df.copy(deep=True)
        out = normalize_tick_frame(df, symbol="XAUUSD")
        # Divergent-spread row absent; caller byte-identical.
        assert out["bid"].tolist() == [4000.0, 4001.0]
        assert df.equals(before)
        assert bid.tolist() == [4000.0, 4000.5, 4001.0]

        class Feed:
            symbol = "XAUUSD"

            def ticks_range(self, start, end):
                return df

        path, rows = export_tick_history(
            Feed(), t - timedelta(minutes=1),
            t + timedelta(minutes=1), tmp_path / "export.csv")
        assert rows == 2
        assert pd.read_csv(path)["bid"].tolist() == [4000.0, 4001.0]
    logger = TickLogger(tmp_path / "wh", symbol="XAUUSD")
    assert logger.log(_tick(t, 4000.0, tick_volume=7)) is True
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5,
                            spread=999.0)) is False
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5,
                            tick_volume=8)) is True
    logger.close()
    frame = pd.read_csv(next((tmp_path / "wh").glob("*.csv")))
    out = normalize_tick_frame(frame, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.0, 4000.5]
    assert os.path.exists(path)
