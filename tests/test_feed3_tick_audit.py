"""Feed degenerate round 3, slice D: tick log / web-terminal /
data-health / intelligence-data audit.

Every defect probe-proven on bf8c6ba: 10**400 OverflowErrors,
seed-tail trust, torn-tail UTF-8 truncation, epoch-seconds read as
ns, export destroying the prior file, stale/divergent cached
ticks, silent-empty bars, magnitude/symbol/log_many junk, gap
heat frozen at start, to_utc guessing instants, epoch OANDA bars,
non-UTC sound_bars shifting D1 aggregation, inf extras.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.feed.mt5 import MT5Unavailable
from goldenswing.feed.tick_log import (
    TickLogger,
    export_tick_history,
    normalize_tick_frame,
)
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    candles_to_frame,
    tick_to_dict,
)
from goldenswing.intelligence.data import (
    _aggregate,
    _load_oanda,
    is_stale,
    load_forward,
    load_frames,
    sound_bars,
    to_utc,
)
from goldenswing.live.data_health import DataHealth, GapTracker, check_data_health

UTC = timezone.utc
HUGE = 10 ** 400
BASE = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)  # Monday


def _now():
    return datetime.now(UTC)


# ---------------------------------------------------------------- tick log

def test_ticklog_overflow_counted_not_swallowed(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": _now(), "bid": HUGE,
                       "ask": HUGE}) is False
    assert logger.dropped_corrupt == 1
    # Overflow volume is absent (0), the tick itself is real.
    assert logger.log({"time": _now(), "bid": 4000.0, "ask": 4000.3,
                       "tick_volume": HUGE}) is True
    logger.close()
    text = next(tmp_path.glob("mt5_ticks_*.csv")).read_text()
    assert ",0," in text


def _seed_file(tmp_path, day, rows):
    path = tmp_path / f"mt5_ticks_{day}.csv"
    path.write_text(
        "symbol,time,bid,ask,tick_volume,real_volume,spread\n"
        + "".join(rows))
    return path


def test_seed_junk_last_line_scans_back(tmp_path):
    t1 = _now() - timedelta(hours=2)
    day = t1.strftime("%Y%m%d")
    _seed_file(tmp_path, day, [
        f"XAUUSD,{t1.isoformat()},4000.00000,4000.30000,1,0,0.30000\n",
        "garbage,line,not,a,tick\n",
    ])
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    # Earlier than the last VALID row: inversion refused even
    # though the junk tail line seeded no key.
    assert logger.log({"time": t1 - timedelta(minutes=30),
                       "bid": 3999.0, "ask": 3999.3}) is False
    assert logger.dropped_out_of_order == 1
    assert logger.log({"time": t1 + timedelta(minutes=30),
                       "bid": 4001.0, "ask": 4001.3}) is True
    logger.close()


def test_seed_forged_future_tail_does_not_brick(tmp_path):
    t1 = _now() - timedelta(hours=2)
    day = t1.strftime("%Y%m%d")
    future = _now() + timedelta(hours=3)
    _seed_file(tmp_path, day, [
        f"XAUUSD,{t1.isoformat()},4000.00000,4000.30000,1,0,0.30000\n",
        f"XAUUSD,{future.isoformat()},4000.00000,4000.30000,1,0,0.30000\n",
    ])
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": _now() - timedelta(hours=1),
                       "bid": 4001.0, "ask": 4001.3}) is True
    assert logger.log({"time": t1 - timedelta(minutes=30),
                       "bid": 3999.0, "ask": 3999.3}) is False
    logger.close()


def test_seed_bid_junk_tail_keeps_divergence(tmp_path):
    t1 = _now() - timedelta(hours=2)
    t2 = t1 + timedelta(minutes=10)
    _seed_file(tmp_path, t1.strftime("%Y%m%d"), [
        f"XAUUSD,{t1.isoformat()},4000.00000,4000.30000,1,0,0.30000\n",
        f"XAUUSD,{t2.isoformat()},junk,4000.30000,1,0,0.30000\n",
    ])
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": t1, "bid": 4600.0,
                       "ask": 4600.3}) is False
    assert logger.dropped_divergent == 1
    logger.close()


def test_torn_tail_invalid_utf8_byte_truncation(tmp_path):
    t1 = _now() - timedelta(hours=2)
    path = tmp_path / f"mt5_ticks_{t1:%Y%m%d}.csv"
    valid = (b"symbol,time,bid,ask,tick_volume,real_volume,spread\n"
             + f"XAUUSD,{t1.isoformat()},4000.00000,4000.30000,1,0,"
               "0.30000\n".encode())
    path.write_bytes(valid + b"\xff\xfe\x80torn-partial-row")
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": t1 + timedelta(minutes=5),
                       "bid": 4001.0, "ask": 4001.3}) is True
    logger.close()
    raw = path.read_bytes()
    text = raw.decode("utf-8")  # strict: no replacement corruption
    assert "4000.00000" in text and "4001.00000" in text
    assert "torn" not in text
    lines = text.strip().splitlines()
    assert len(lines) == 3
    # The valid row survives byte-intact, not truncated into.
    assert lines[1].endswith(",1,0,0.30000")


def test_normalize_epoch_seconds_and_junk_numerics():
    now = int(time.time())
    df = pd.DataFrame({
        "time": [now - 3600, now - 1800, now - 900],
        "bid": [4000.0, 4001.0, 4002.0],
        "ask": [4000.3, 4001.3, 4002.3], "volume": [1, 2, 3]})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert len(out) == 3
    assert out["time"].iloc[0].startswith(
        datetime.fromtimestamp(now - 3600, UTC).strftime("%Y-%m-%dT"))
    junk = pd.DataFrame({
        "time": [now - 3600] * 3,
        "bid": [True, "4000", 4000.0],
        "ask": [4000.3, 4000.3, 4000.3], "volume": [1, 1, 1]})
    out = normalize_tick_frame(junk, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.0]  # bool/str absent


def test_normalize_divergent_dup_future_ancient_dropped():
    now = _now()
    df = pd.DataFrame({
        "time": [now - timedelta(hours=1)] * 3
        + [now + timedelta(hours=2), datetime(1970, 1, 1, tzinfo=UTC)],
        "bid": [4000.0, 4600.0, 4001.0, 4000.0, 4000.0],
        "ask": [4000.3, 4600.3, 4001.3, 4000.3, 4000.3],
        "volume": [1] * 5})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.0, 4001.0]


class _Feed:
    symbol = "XAUUSD"

    def __init__(self, df):
        self._df = df

    def ticks_range(self, start, end):
        return self._df


def test_export_preserves_prior_on_empty_and_junk(tmp_path):
    out = tmp_path / "ticks.csv"
    out.write_text("PRIOR\n")
    end = _now() - timedelta(hours=1)
    start = end - timedelta(hours=2)
    for df in (pd.DataFrame(columns=["time", "bid", "ask"]), None,
               "junk", {"time": []}):
        _path, rows = export_tick_history(_Feed(df), start, end, out)
        assert rows == 0 and out.read_text() == "PRIOR\n"
    with pytest.raises(ValueError):
        export_tick_history(None, start, end, out)
    assert out.read_text() == "PRIOR\n"


def test_export_filters_window_and_mixed_tz(tmp_path):
    end = _now() - timedelta(hours=1)
    start = end - timedelta(hours=2)
    times = [start - timedelta(minutes=1), start,
             start + timedelta(minutes=30), end,
             end + timedelta(minutes=1)]
    df = pd.DataFrame({"time": times, "bid": [4000.0] * 5,
                       "ask": [4000.3] * 5, "volume": [1] * 5})
    # Aware start, naive end: clean, not TypeError.
    _path, rows = export_tick_history(
        _Feed(df), start, end.replace(tzinfo=None),
        tmp_path / "ticks.csv")
    assert rows == 2  # [start, end)


def test_ticklogger_ancient_date_magnitude_symbol(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": datetime(1970, 1, 1, tzinfo=UTC),
                       "bid": 1.0, "ask": 1.1}) is False
    assert logger.log({"time": date(2026, 12, 14),
                       "bid": 4000.0, "ask": 4000.3}) is False
    assert list(tmp_path.glob("mt5_ticks_1970*.csv")) == []
    assert logger.log({"time": _now(), "bid": 1.0,
                       "ask": 1e308}) is False
    assert logger.log({"time": _now(), "bid": 4000.0, "ask": 4000.3,
                       "tick_volume": 1e308}) is True
    for sym in (False, 0):
        assert logger.log({"time": _now(), "bid": 4000.0,
                           "ask": 4000.3, "symbol": sym}) is False
    assert logger.dropped_foreign == 2
    logger.close()
    text = next(tmp_path.glob("mt5_ticks_*.csv")).read_text()
    assert "0" * 50 not in text  # no 309-digit volume


def test_log_many_generator_raising_and_string(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")

    def gen():
        yield {"time": _now(), "bid": 4000.0, "ask": 4000.3}
        raise RuntimeError("stream died")

    assert logger.log_many(gen()) == 1
    assert logger.log_many("abc") == 0
    assert logger.log_many(None) == 0
    logger.close()


# ------------------------------------------------------------- web terminal

def _candle(ts, close=4000.0, **kw):
    base = {"time": ts, "open": close - 1.0, "high": close + 2.0,
            "low": close - 2.0, "close": close,
            "tick_volume": 10, "spread": 25}
    return SimpleNamespace(**{**base, **kw})


class _Client:
    def __init__(self, candles):
        self._candles = candles
        self.cb = None

    def get_candles(self, symbol, tf, count=None, from_ts=None,
                    to_ts=None):
        return self._candles

    def on_tick(self, cb):
        self.cb = cb


def test_webterminal_overflow_and_giant_volume():
    now = int(time.time())
    frame = candles_to_frame([
        _candle(now - 7200, open=HUGE),
        _candle(now - 3600, tick_volume=1e308, spread=HUGE),
    ])
    assert len(frame) == 1
    assert frame["volume"].iloc[0] == 0
    assert frame["spread"].iloc[0] == 0
    with pytest.raises(ValueError):
        tick_to_dict(SimpleNamespace(bid=HUGE, ask=HUGE,
                                     timestamp=now))


def test_webterminal_tick_expiry_divergence_floor_mid():
    now = int(time.time())
    client = _Client([])
    feed = WebTerminalFeed(client, "XAUUSDm")
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=4000.0,
                              ask=4000.3, timestamp=now - 5 * 3600))
    assert feed.tick() is None  # 5h-old stamp never served live
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=4000.0,
                              ask=4000.3, timestamp=now))
    assert feed.tick()["bid"] == 4000.0
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=4600.0,
                              ask=4600.3, timestamp=now))
    assert feed.tick()["bid"] == 4000.0  # divergent same-ts refused
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=4001.0,
                              ask=4001.3, timestamp=now))
    assert feed.tick()["bid"] == 4001.0
    feed._last_tick_received -= 5 * 3600
    assert feed.tick() is None  # receipt expiry: stream died
    with pytest.raises(ValueError):
        tick_to_dict(SimpleNamespace(bid=4000.0, ask=4000.3,
                                     timestamp=1000))  # 1970 floor
    with pytest.raises(ValueError):
        tick_to_dict(SimpleNamespace(bid=1.7e308, ask=1.7e308,
                                     timestamp=now))  # mid overflow


def test_webterminal_bars_contract():
    now = int(time.time())
    candles = [_candle(now - (50 - i) * 3600, 4000.0 + i)
               for i in range(50)]
    feed = WebTerminalFeed(_Client(candles), "XAUUSDm")
    frame = feed.bars("H1", 5)
    assert len(frame) == 5  # truncated to count, latest kept
    assert frame["close"].iloc[-1] == 4049.0
    for tf in (None, 12345, "X9", ""):
        with pytest.raises(MT5Unavailable):
            feed.bars(tf, 5)
    corrupt = WebTerminalFeed(
        _Client([_candle(now - 3600, close=-5.0)]), "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        corrupt.bars("H1", 5)  # all-corrupt never silently empty
    gen_feed = WebTerminalFeed(
        # Latest bars: candles[:3] ends ~48h ago, a stale
        # latest bar bars() now refuses (web4c).
        _Client(iter(candles[-3:])), "XAUUSDm")
    assert len(gen_feed.bars("H1", 3)) == 3
    df_feed = WebTerminalFeed(_Client(pd.DataFrame({"a": [1]})),
                              "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        df_feed.bars("H1", 3)


def test_webterminal_offset_junk_refused():
    now = int(time.time())
    for bad in ("7200", True, 999999, 1.5, None):
        with pytest.raises(ValueError):
            WebTerminalFeed(_Client([]), "XAUUSDm",
                            utc_offset_seconds=bad)
        with pytest.raises(ValueError):
            candles_to_frame([_candle(now - 3600)],
                             utc_offset_seconds=bad)


def test_webterminal_bars_range_and_property_and_np_time():
    now = int(time.time())
    candles = [_candle(np.int64(now - 7200)),
               _candle(now - 3600)]
    feed = WebTerminalFeed(_Client(candles), "XAUUSDm")
    start = datetime.fromtimestamp(now - 3 * 3600, UTC)
    end = datetime.fromtimestamp(now, UTC).replace(tzinfo=None)
    frame = feed.bars_range("H1", start, end)  # aware/naive clean
    assert len(frame) == 2  # np.int64 time kept
    for reply in ({"a": 1}, "junk"):
        bad = WebTerminalFeed(_Client(reply), "XAUUSDm")
        with pytest.raises(MT5Unavailable):
            bad.bars_range("H1", start,
                           datetime.fromtimestamp(now, UTC))

    class Evil:
        time = now - 1800

        @property
        def open(self):
            raise RuntimeError("boom")

    frame = candles_to_frame([Evil(), _candle(now - 3600)])
    assert len(frame) == 1  # raising property = absent record


# -------------------------------------------------------------- data health

def test_gap_overflow_state_and_heat(tmp_path):
    g = GapTracker(str(tmp_path))
    event = g.update(DataHealth(False, "gap", HUGE), BASE, HUGE)
    assert event is not None and event.kind == "started"
    assert 0 <= event.h4_gap_bars <= 100000
    assert event.heat_at_start_pct == 1.0  # unknown heat = holding

    d2 = tmp_path / "forged"
    d2.mkdir()
    (d2 / "gap_state.json").write_text(json.dumps({"open_gap": {
        "started_at": BASE.isoformat(), "h4_gap_bars": HUGE,
        "heat_at_start_pct": HUGE, "alerted": False}}))
    g2 = GapTracker(str(d2))  # never crashes init
    assert g2.update(DataHealth(True, "ok"), BASE, 0.0) is not None


def test_gap_ongoing_uses_current_heat(tmp_path):
    g = GapTracker(str(tmp_path))
    assert g.update(DataHealth(False, "gap", 1), BASE,
                    0.0).kind == "started"
    event = g.update(DataHealth(False, "gap", 2),
                     BASE + timedelta(hours=25), 2.0)
    assert event is not None and event.kind == "escalated"
    assert "open positions" in event.reason

    g2 = GapTracker(str(tmp_path / "b"))
    g2.update(DataHealth(False, "gap", 1), BASE, 0.0)
    event = g2.update(DataHealth(False, "gap", 9),
                      BASE + timedelta(hours=49), 3.0)
    assert event is not None and event.kind == "escalated"
    assert "while flat" not in event.reason


def test_gap_persisted_ancient_start_quarantined(tmp_path):
    (tmp_path / "gap_state.json").write_text(json.dumps({"open_gap": {
        "started_at": "0001-01-01T00:00:00+00:00",
        "h4_gap_bars": 1, "heat_at_start_pct": 1.0,
        "alerted": False}}))
    g = GapTracker(str(tmp_path))
    assert g.update(DataHealth(True, "ok"), BASE, 0.0) is None
    state = json.loads((tmp_path / "gap_state.json").read_text())
    assert state["open_gap"] is None


def test_gap_state_dir_is_file_clean(tmp_path):
    f = tmp_path / "afile"
    f.write_text("x")
    g = GapTracker(str(f))
    assert g.disabled is True
    event = g.update(DataHealth(False, "gap", 1), BASE, 1.0)
    assert event is not None and event.kind == "started"


def test_gap_health_property_raises_contained(tmp_path):
    class Bad:
        healthy = False

        @property
        def reason(self):
            raise RuntimeError("boom")

        @property
        def h4_gap_bars(self):
            raise RuntimeError("boom")

    g = GapTracker(str(tmp_path))
    event = g.update(Bad(), BASE, 1.0)
    assert event is not None and event.kind == "started"
    assert "unknown" in event.reason


def test_check_health_now_9999_unknown():
    far = datetime(9999, 1, 1, tzinfo=UTC)
    out = check_data_health(far, far, far)
    assert not out.healthy and "unknown" in out.reason
    out = check_data_health(None, None, 9999)
    assert not out.healthy and "unknown" in out.reason
    out = check_data_health(None, None, "garbage")
    assert not out.healthy and "unknown" in out.reason


# --------------------------------------------------------- intelligence data

def test_to_utc_never_guesses_instant():
    for bad in ("now", "today", "2026", "2026-12-14",
                date(2026, 12, 14)):
        with pytest.raises(ValueError):
            to_utc(bad)
    assert to_utc("2026-12-14T12:00:00Z") == pd.Timestamp(
        "2026-12-14 12:00", tz="UTC")
    assert to_utc(datetime(2026, 12, 14, 12, 0)) == pd.Timestamp(
        "2026-12-14 12:00", tz="UTC")


def test_is_stale_future_is_stale():
    assert is_stale(BASE + timedelta(hours=2), "H1", BASE) is True
    # Inside the forming H1 window (11:30 stamp, 12:00 as_of) is
    # an unclosed read claimed fresh — stale (intel8b).  The
    # just-closed H1 bar opened 11:00: that one is fresh.
    assert is_stale(BASE - timedelta(minutes=30), "H1", BASE) is True
    assert is_stale(BASE - timedelta(minutes=60), "H1", BASE) is False


def test_load_dirs_junk_refused_not_default():
    for bad in (0, False, ""):
        with pytest.raises(ValueError):
            load_frames(BASE, data_dir=bad)
        with pytest.raises(ValueError):
            load_forward(BASE, "H1", data_dir=bad)
    with pytest.raises(ValueError):
        load_forward(BASE, "H1", m1_dir=0)


def test_oanda_epoch_seconds_and_divergent_dup(tmp_path):
    now = int(time.time())
    t0 = now - 3 * 3600
    path = tmp_path / "oanda.csv"
    path.write_text(
        "ts,open,high,low,close,volume\n"
        f"{t0},3999,4002,3998,4000,10\n"
        f"{t0},4599,4602,4598,4600,10\n"  # divergent dup: refused
        f"{t0 + 3600},4000,4003,3999,4001,10\n")
    frame = _load_oanda(path)
    assert len(frame) == 2
    assert frame.index[0].year >= 2020  # seconds, not ns -> 1970
    assert frame["close"].tolist() == [4000.0, 4001.0]


def test_sound_bars_non_utc_converted_and_extras_dropped():
    idx = pd.date_range("2026-12-13 19:00", periods=24, freq="h",
                        tz="America/New_York")
    frame = pd.DataFrame(
        {"open": 4000.0, "high": 4002.0, "low": 3998.0,
         "close": 4001.0, "volume": 10.0,
         "spread": float("inf"), "junk": "x"}, index=idx)
    out = sound_bars(frame)
    assert str(out.index.tz) == "UTC"
    assert out.index[0] == pd.Timestamp("2026-12-14 00:00", tz="UTC")
    assert "spread" not in out.columns
    assert "junk" not in out.columns
    assert len(out) == 24
    d1 = _aggregate(frame, "24h", 1440,
                    pd.Timestamp("2026-12-16", tz="UTC"))
    # UTC-midnight D1, not NY-midnight shifted.
    assert d1.index[0] == pd.Timestamp("2026-12-14 00:00", tz="UTC")
