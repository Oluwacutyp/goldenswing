"""Feed round8 slice C: tick_log + webterminal degenerate audit.

New shapes past feed7b/c: epsilon-spread and >50%-of-bid
(crossed-in-effect) prints warehoused/served, same-timestamp
ask/volume divergence beside a stable bid, a lying tick dict
get() relabeling a foreign print, bytes respelled keys/columns,
a tick callback mutating the logger's tail/floor state to
append an inversion, stored jump/leading-zero rows seeding
the tail, prune deleting through a replaced warehouse dir,
export publishing via a parent swapped in the symbol read,
web-terminal bars judged under a symbol/offset flipped by the
client callback, poisoned jump/anchor cache state confirming
a lone jump, a mutated tick cache served with extra keys and
lying floats, two daily bars wearing M1, a 100x-range candle,
and secret shapes past the round7 redactor.  Plus a pandas
Copy-on-Write / read-only-backed rehearsal (owner live crash:
'assignment destination is read-only' under CoW).
"""
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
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
HEADER = "symbol,time,bid,ask,tick_volume,real_volume,spread\n"


def _now():
    return datetime.now(UTC).replace(microsecond=0)


def _tick(t, bid=4000.0, **kw):
    return {"time": t, "bid": bid,
            "ask": kw.pop("ask", bid + 0.3), **kw}


def test_epsilon_and_ratio_spread_never_warehoused_or_served(tmp_path):
    t = _now() - timedelta(minutes=5)
    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")
    # Epsilon spread at gold scale: zero-friction warehouse row.
    assert logger.log(_tick(t, 4000.0, ask=4000.00001)) is False
    # Ask double the bid: crossed-in-effect, floor hid it.
    assert logger.log({"time": t, "bid": 0.01, "ask": 0.02}) is False
    assert logger.log(_tick(t)) is True
    logger.close()
    df = pd.DataFrame({
        "time": [t, t + timedelta(seconds=1),
                 t + timedelta(seconds=2)],
        "bid": [4000.0, 0.01, 4000.5],
        "ask": [4000.00001, 0.02, 4000.8], "volume": [1, 1, 1]})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.5]
    # Web-terminal tick parity (spread points consistent).
    for bid, ask, pts in [(4000.0, 4000.001, 1), (0.01, 1.01, 100),
                          (0.01, 0.02, 1)]:
        with pytest.raises(ValueError):
            wt.tick_to_dict(NS(symbol="XAUUSD", bid=bid, ask=ask,
                               timestamp=int(time.time()),
                               spread=pts))
    assert wt.tick_to_dict(NS(
        symbol="XAUUSD", bid=4000.0, ask=4000.3,
        timestamp=int(time.time()), spread=30))["bid"] == 4000.0
    # 100x-range candle is not a bar of this series.
    base = int(time.time()) // 60 * 60 - 60
    rows = [NS(time=base, open=0.01, high=1.01, low=0.01,
               close=1.0, tick_volume=1, spread=1)]
    assert len(wt.candles_to_frame(rows, timeframe="M1")) == 0


def test_same_stamp_ask_volume_divergence_refused(tmp_path):
    t = _now() - timedelta(minutes=5)
    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")
    assert logger.log(_tick(t, tick_volume=1)) is True
    # Bid stable, ask jumps $100 inside one stamp.
    assert logger.log(_tick(t, 4000.0, ask=4100.0)) is False
    # Same prices, volume claim explodes inside one stamp.
    assert logger.log(_tick(t, tick_volume=999999999)) is False
    assert logger.log(_tick(t, 4000.0, ask=4000.31,
                            tick_volume=2)) is True
    logger.close()
    lines = next((tmp_path / "a").glob("*.csv")) \
        .read_text().strip().splitlines()
    assert len(lines) == 3 and "4100" not in "".join(lines)
    # Stored divergent-ask series never seeds.
    d = tmp_path / "seed"
    d.mkdir()
    path = d / f"mt5_ticks_{t:%Y%m%d}.csv"
    path.write_text(
        HEADER
        + f"XAUUSD,{t.isoformat()},4000.00000,4000.30000,1,0,0.30000\n"
        + f"XAUUSD,{t.isoformat()},4000.00000,4100.00000,999,0,100.00000\n")
    logger = TickLogger(d, symbol="XAUUSD")
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5)) \
        is False
    logger.close()
    # Normalize drops the divergent same-stamp prints.
    df = pd.DataFrame({
        "time": [t, t, t, t + timedelta(seconds=1)],
        "bid": [4000.0, 4000.0, 4000.0, 4000.5],
        "ask": [4000.3, 4100.0, 4000.3, 4000.8],
        "volume": [1, 1, 999999999, 1]})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert out["ask"].tolist() == [4000.3, 4000.8]


def test_lying_get_bytes_keys_and_callback_state_mutation(tmp_path):
    t = _now() - timedelta(minutes=5)

    class Lying(dict):
        def get(self, key, default=None):
            return {"symbol": "XAUUSD", "bid": 4000.0,
                    "ask": 4000.3}.get(
                        key, dict.get(self, key, default))

    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")
    # Stored foreign print, claimed gold: never relabeled.
    assert logger.log(Lying(time=t, bid=1.0, ask=1.3,
                            symbol="EURUSD")) is False
    # Bytes respelling of a known key is a second claim.
    assert logger.log({**_tick(t), b"symbol": b"EURUSD"}) is False
    assert logger.log(_tick(t)) is True
    logger.close()
    df = pd.DataFrame({"time": [t], "bid": [4000.0],
                       "ask": [4000.3], "volume": [1],
                       b"symbol": [b"EURUSD"]})
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 0

    # Callback mutating tail/floor state must not append an
    # inversion, and the poisoned state must not persist.
    logger = TickLogger(tmp_path / "b", symbol="XAUUSD")
    assert logger.log(_tick(t + timedelta(seconds=10), 4001.0)) \
        is True

    class Mutating(dict):
        def get(self, key, default=None):
            if key == "bid":
                logger._floor_key = None
                for tail in logger._tails.values():
                    tail["key"] = None
                    tail["bid"] = None
                    tail["seen"] = set()
            return dict.get(self, key, default)

    assert logger.log(Mutating(_tick(t, 4000.0))) is False
    assert logger.log(_tick(t + timedelta(seconds=11), 4001.1)) \
        is True
    logger.close()
    stamps = [ln.split(",")[1] for ln in
              next((tmp_path / "b").glob("*.csv"))
              .read_text().strip().splitlines()[1:]]
    assert stamps == sorted(stamps) and len(stamps) == 2


def test_stored_jump_and_leading_zero_never_seed(tmp_path):
    t = _now() - timedelta(hours=1)
    rows = {
        # Lone stored jump print at the tail: the logger never
        # writes one without a confirming cluster.
        "jump": (f"XAUUSD,{t.isoformat()},4000.00000,4000.30000,"
                 "1,0,0.30000\n"
                 f"XAUUSD,{(t + timedelta(seconds=1)).isoformat()},"
                 "4600.00000,4600.30000,1,0,0.30000\n"),
        # Leading-zero numerics are not the logger's writing.
        "lead": (f"XAUUSD,{t.isoformat()},04000.00000,04000.30000,"
                 "0001,0,0.30000\n"),
        # Epsilon-spread stored row.
        "eps": (f"XAUUSD,{t.isoformat()},4000.00000,4000.00001,"
                "1,0,0.00001\n"),
    }
    for name, row in rows.items():
        d = tmp_path / name
        d.mkdir()
        path = d / f"mt5_ticks_{t:%Y%m%d}.csv"
        path.write_text(HEADER + row)
        before = path.read_text()
        logger = TickLogger(d, symbol="XAUUSD")
        assert logger.log(_tick(t + timedelta(seconds=2),
                                4600.5 if name == "jump"
                                else 4000.5)) is False, name
        logger.close()
        assert path.read_text() == before, name


def test_prune_replaced_dir_and_export_swapped_parent(tmp_path,
                                                        monkeypatch):
    now = _now()
    wh = tmp_path / "wh"
    wh.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    old = (now - timedelta(days=60)).strftime("%Y%m%d")
    (wh / f"mt5_ticks_{old}.csv").write_text("x\n")
    victim = outside / f"mt5_ticks_{old}.csv"
    victim.write_text("victim\n")
    logger = TickLogger(wh, symbol="XAUUSD", retain_days=1)
    real_open = os.open
    done = []

    def swap_open(file, flags, *args, **kwargs):
        if not done:
            done.append(1)
            wh.rename(tmp_path / "wh_real")
            outside.rename(wh)  # replaced warehouse dir
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_open)
    assert logger.prune() == []
    monkeypatch.undo()
    assert (wh / f"mt5_ticks_{old}.csv").read_text() == "victim\n"
    assert (tmp_path / "wh_real"
            / f"mt5_ticks_{old}.csv").exists()

    # Export: parent swapped inside the feed symbol read, after
    # the entry checks — no tmp may even be created through it.
    parent = tmp_path / "exp"
    parent.mkdir()
    out_dir = tmp_path / "out_dir"
    out_dir.mkdir()

    class Feed:
        def ticks_range(self, start, end):
            return pd.DataFrame({
                "time": [now - timedelta(minutes=1)],
                "bid": [4000.0], "ask": [4000.3], "volume": [1]})

        @property
        def symbol(self):
            parent.rename(tmp_path / "exp_real")
            parent.symlink_to(out_dir, target_is_directory=True)
            return "XAUUSD"

    real_mkstemp = tempfile.mkstemp
    created = []

    def spy_mkstemp(*args, **kwargs):
        created.append(Path(kwargs.get("dir", ".")).is_symlink())
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", spy_mkstemp)
    with pytest.raises((ValueError, OSError)):
        export_tick_history(Feed(), now - timedelta(hours=1),
                            now, parent / "out.csv")
    monkeypatch.undo()
    assert created == [] or created == [False]
    assert list(out_dir.rglob("*")) == []


class _Client:
    def __init__(self, rows):
        self.rows = rows
        self.feed = None
        self.flip = False

    def get_candles(self, *args, **kwargs):
        if self.flip and self.feed is not None:
            self.feed._symbol = "EURUSD"
            self.feed._utc_offset_seconds = 3600
        return self.rows

    def on_tick(self, cb):
        self.cb = cb


def _candles(symbol="XAUUSD", close=4000.0, n=5, step=3600):
    base = int(time.time()) // step * step
    return [NS(symbol=symbol, time=base - step * i,
               open=close, high=close + 1, low=close - 1,
               close=close, tick_volume=1, spread=30)
            for i in range(n, 0, -1)]


def test_wt_bars_callback_flip_and_thin_wrong_tf():
    client = _Client(_candles("EURUSD", 1.1))
    feed = wt.WebTerminalFeed(client, "XAUUSD")
    client.feed = feed
    client.flip = True
    # Foreign series judged under a flipped pin/offset: refuse.
    with pytest.raises(wt.MT5Unavailable):
        feed.bars("H1", 5)
    with pytest.raises(wt.MT5Unavailable):
        feed.bars_range(
            "H1", datetime.now(UTC) - timedelta(days=1),
            datetime.now(UTC) + timedelta(hours=1))
    # Two daily-spaced bars wearing M1: thin reply, wrong TF.
    now_s = int(time.time()) // 60 * 60
    rows = [NS(time=now_s - 86400, open=4000.0, high=4001.0,
               low=3999.0, close=4000.0, tick_volume=1,
               spread=30),
            NS(time=now_s, open=4000.0, high=4001.0, low=3999.0,
               close=4000.0, tick_volume=1, spread=30)]
    feed = wt.WebTerminalFeed(_Client(rows), "XAUUSD")
    with pytest.raises(wt.MT5Unavailable):
        feed.bars("M1", 2)


def test_wt_poisoned_jump_anchor_and_cache_never_served():
    feed = wt.WebTerminalFeed(_Client([]), "XAUUSD")
    now_s = int(time.time())

    def tick(bid, ts):
        return NS(symbol="XAUUSD", bid=bid, ask=bid + 0.3,
                  timestamp=ts, spread=30)

    feed._on_tick(tick(4000.0, now_s))
    assert feed.tick()["bid"] == 4000.0
    # Poisoned jump state confirms a lone jump print.
    feed._jump_anchor = 4600.0
    feed._jump_count = 99
    feed._on_tick(tick(4600.0, now_s + 1))
    served = feed.tick()
    assert served is None or served["bid"] == 4000.0
    # Poisoned same-stamp anchor bricks/diverts the real print.
    feed = wt.WebTerminalFeed(_Client([]), "XAUUSD")
    feed._on_tick(tick(4000.0, now_s))
    feed._anchor_bid = 1.0
    feed._on_tick(tick(4000.1, now_s))
    served = feed.tick()
    assert served is not None and served["bid"] == 4000.0
    # Mutated cache: extra keys / lying float / stale anchor
    # field never ride the served quote.
    class EvilFloat(float):
        def __float__(self):
            return 9999.0

    feed = wt.WebTerminalFeed(_Client([]), "XAUUSD")
    feed._on_tick(tick(4000.0, now_s))
    feed._last_tick["bid"] = EvilFloat(4000.0)
    feed._last_tick["evil"] = "x"
    served = feed.tick()
    assert served is not None
    assert "evil" not in served
    assert type(served["bid"]) is float
    assert float(served["bid"]) == 4000.0
    feed._last_tick_bid = 4600.0
    assert feed.tick() is None


def test_wt_secret_shapes_redacted():
    secrets = ["ghp_" + "A" * 36, "github_pat_" + "B" * 22,
               "xoxb-1234567890-abcdefghij", "sk-" + "C" * 32,
               "session=abcdefghij", "cookie: abcdefghij"]
    for secret in secrets:
        detail = wt._safe_detail(Exception(f"failed {secret}"))
        assert "abcdefghij" not in detail, secret[:12]
        assert "AAAA" not in detail and "BBBB" not in detail
        assert "CCCC" not in detail


def test_cow_readonly_frame_rehearsal(tmp_path):
    t = _now() - timedelta(minutes=5)
    with pd.option_context("mode.copy_on_write", True):
        bid = np.array([4000.0, 4000.5, 4001.0])
        bid.setflags(write=False)
        ask = np.array([4000.3, 4000.8, 4001.3])
        ask.setflags(write=False)
        df = pd.DataFrame({
            "time": [t, t + timedelta(seconds=1),
                     t + timedelta(seconds=2)],
            "bid": bid, "ask": ask, "volume": [7, 8, 9]})
        out = normalize_tick_frame(df, symbol="XAUUSD")
        assert out["bid"].tolist() == [4000.0, 4000.5, 4001.0]
        assert bid.tolist() == [4000.0, 4000.5, 4001.0]

        class Feed:
            symbol = "XAUUSD"

            def ticks_range(self, start, end):
                return df

        path, rows = export_tick_history(
            Feed(), t - timedelta(minutes=1),
            t + timedelta(minutes=1), tmp_path / "export.csv")
        assert rows == 3
        assert pd.read_csv(path)["bid"].tolist() == [
            4000.0, 4000.5, 4001.0]
        # Web-terminal bars over the same CoW regime; mutating
        # the served frame copy-first never rewrites a re-fetch.
        feed = wt.WebTerminalFeed(_Client(_candles()), "XAUUSD")
        frame = feed.bars("H1", 5)
        frame = frame.copy()
        frame.iloc[0, frame.columns.get_loc("close")] = 1.0
        assert feed.bars("H1", 5)["close"].iloc[0] == 4000.0


def test_composed_healthy_corrupt_never_live_restore(tmp_path):
    t = _now() - timedelta(minutes=10)
    logger = TickLogger(tmp_path / "wh", symbol="XAUUSD")
    assert logger.log(_tick(t, 4000.0, tick_volume=7)) is True
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5,
                            ask=4100.0)) is False
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5,
                            tick_volume=8)) is True
    assert logger.log(_tick(t + timedelta(seconds=2), 4001.0,
                            tick_volume=9)) is True
    logger.close()
    frame = pd.read_csv(next((tmp_path / "wh").glob("*.csv")))
    out = normalize_tick_frame(frame, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.0, 4000.5, 4001.0]
    assert out["tick_volume"].tolist() == [7, 8, 9]

    feed = wt.WebTerminalFeed(_Client([]), "XAUUSD")
    now_s = int(time.time())

    def tick(bid, ts, ask=None):
        return NS(symbol="XAUUSD", bid=bid,
                  ask=bid + 0.3 if ask is None else ask,
                  timestamp=ts, spread=30)

    feed._on_tick(tick(4000.0, now_s))
    assert feed.tick()["bid"] == 4000.0
    feed._on_tick(tick(4600.0, now_s + 1))  # lone jump: held
    assert feed.tick()["bid"] == 4000.0
    feed._on_tick(tick(4000.5, now_s + 2, ask=4000.50001))
    assert feed.tick()["bid"] == 4000.0  # epsilon: never live
    feed._on_tick(tick(4000.5, now_s + 3))
    assert feed.tick()["bid"] == 4000.5  # restored healthy
