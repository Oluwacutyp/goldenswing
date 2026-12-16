"""Feed round6 slice B audit: NEW degenerate shapes in
oanda/poll/webterminal (prior rounds feed2-6b already pinned).

Headlines: a lying ``complete=True`` forming bar served as closed
(lookahead), halted pricing in non-bool shapes + crossed deeper
book served as live mid, the pricing cross-check swallowing
identity/corrupt evidence and reading healthy, divergent duplicate
prints that agree on close but diverge on high, a 40%-per-bar ramp
walking through the 50% continuity band from bar one, mutated
identity (cfg granularity / INSTRUMENT / API_HOST / wt symbol)
relabelling a foreign series, token symlink/FIFO/huge file, junk
cfg crashing status, lying int counts, fractional poll volume,
non-UTC frame tz, thin poll warm, tick-cache mid != midpoint.
"""
import os
import sys
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll
from goldenswing.feed import webterminal_adapter as wt

NOW = pd.Timestamp.now(tz="UTC").floor("h")


def _candle(t, c=4000.0, complete=True, h=None):
    return {"time": t.isoformat(), "complete": complete, "volume": 10,
            "mid": {"o": str(c), "h": str(h if h is not None else c + 1),
                    "l": str(c - 1), "c": str(c)}}


def _frame(closes, start=None, freq="h"):
    start = start if start is not None else NOW - pd.Timedelta(
        hours=len(closes))
    idx = pd.date_range(start, periods=len(closes), freq=freq)
    return pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes],
         "low": [c - 1 for c in closes], "close": closes,
         "volume": 10}, index=idx)


# ------------------------------------------------------------- oanda
def test_lying_complete_forming_bar_not_served_closed(monkeypatch):
    candles = [_candle(NOW - pd.Timedelta(hours=i))
               for i in range(5, 0, -1)] + [_candle(NOW)]
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {
        "instrument": "XAU_USD", "granularity": "H1",
        "candles": candles})
    df = oanda.fetch_oanda("XAU_USD", "H1", count=10)
    assert len(df) == 5 and df.index[-1] == NOW - pd.Timedelta(hours=1)
    # complete_only=False (cross-check) still sees the forming bar.
    df2 = oanda.fetch_oanda("XAU_USD", "H1", count=10,
                            complete_only=False)
    assert len(df2) == 6
    # Naive / space stamps are not RFC3339 instants: absent, and a
    # naive pricing stamp is not a live quote.
    bad = _candle(NOW - pd.Timedelta(hours=1))
    bad["time"] = (NOW - pd.Timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%S")
    assert len(oanda.normalize_oanda_candles({"candles": [bad]})) == 0


def _pricing(monkeypatch, **over):
    p = {"instrument": "XAU_USD", "tradeable": True,
         "time": datetime.now(timezone.utc).isoformat(),
         "bids": [{"price": "4000"}], "asks": [{"price": "4001"}]}
    p.update(over)
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: {"prices": [p]})


def test_pricing_halted_shapes_crossed_book_naive_stamp(monkeypatch):
    for tr in ("false", 0, None, "no", []):
        _pricing(monkeypatch, tradeable=tr)
        with pytest.raises(RuntimeError):
            oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Crossed deeper book: best bid above the ask is not a quote.
    _pricing(monkeypatch, bids=[{"price": "4000"},
                                {"price": "4010"}])
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Unsorted levels: mid comes from the best bid/ask.
    _pricing(monkeypatch, bids=[{"price": "3999"},
                                {"price": "4000"}],
             asks=[{"price": "4002"}, {"price": "4001"}])
    mid, _ = oanda.fetch_pricing_mid("XAU_USD", "acct1")
    assert mid == 4000.5
    _pricing(monkeypatch,
             time=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"))
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")


def test_cross_check_corrupt_evidence_not_swallowed(monkeypatch):
    feed = oanda.OandaFeed(oanda.OandaFeedConfig())
    feed._account_id = "acct1"
    for msg in ("OANDA pricing instrument mismatch: EUR_USD",
                "OANDA pricing instrument not tradeable",
                "corrupt pricing response: bid=1 ask=2"):
        def boom(*a, _m=msg, **k):
            raise RuntimeError(_m)
        monkeypatch.setattr(oanda, "fetch_pricing_mid", boom)
        feed._cross_check()
        assert feed._xcheck_note is not None, msg
    # A plain transport outage still abstains (documented design).
    def down(*a, **k):
        raise RuntimeError("OANDA request failed: timed out")
    monkeypatch.setattr(oanda, "fetch_pricing_mid", down)
    feed._cross_check()
    assert feed._xcheck_note is None


def test_divergent_duplicate_ohlc_wide_absent_everywhere():
    # Same close, divergent high: neither print is trustworthy.
    candles = [_candle(NOW - pd.Timedelta(hours=i))
               for i in range(5, 0, -1)]
    candles.append(_candle(NOW - pd.Timedelta(hours=1), h=4600.0))
    df = oanda.normalize_oanda_candles({"candles": candles})
    assert df["high"].max() == 4001.0 and len(df) == 4
    frame = _frame([4000.0] * 5)
    dup = pd.concat([frame, frame.iloc[[-1]].assign(high=4600.0)])
    assert poll.normalize_bars(dup)["high"].max() == 4001.0
    assert len(poll.normalize_bars(dup)) == 4
    gated, rej, _ = oanda.sanity_gate(
        dup, None, oanda.OandaFeedConfig())
    assert gated["high"].max() == 4001.0 and rej >= 2

    def wc(t, h=4001.0):
        return NS(time=int(t.timestamp()), open=4000.0, high=h,
                  low=3999.0, close=4000.0, tick_volume=10,
                  spread=30, symbol="XAUUSD")
    idx = pd.date_range(NOW - pd.Timedelta(hours=5), periods=5,
                        freq="h")
    recs = [wc(t) for t in idx] + [wc(idx[-1], h=4600.0)]
    out = wt.candles_to_frame(recs, timeframe="H1",
                              expected_symbol="XAUUSD")
    assert out["high"].max() == 4001.0 and len(out) == 4


def test_ramp_walks_continuity_band_rejected_cluster_kept():
    closes = [4000.0 * 1.4 ** i for i in range(14)]
    ramp = _frame(closes)
    ramp["high"] = [c * 1.01 for c in closes]
    ramp["low"] = [c * 0.99 for c in closes]
    gated, rej, _ = oanda.sanity_gate(
        ramp, None, oanda.OandaFeedConfig())
    assert gated["close"].max() == 4000.0 and rej >= 13
    assert poll.normalize_bars(ramp)["close"].max() == 4000.0

    def wc(t, c):
        return NS(time=int(t.timestamp()), open=c, high=c * 1.01,
                  low=c * 0.99, close=c, tick_volume=10, spread=30,
                  symbol="XAUUSD")
    idx = pd.date_range(NOW - pd.Timedelta(hours=13), periods=14,
                        freq="h")
    out = wt.candles_to_frame(
        [wc(t, c) for t, c in zip(idx, closes)], timeframe="H1",
        expected_symbol="XAUUSD")
    assert out["close"].max() == 4000.0
    # Honest sustained re-anchor cluster still kept whole.
    frame = _frame([4000.0] * 3 + [7000.0, 7001.0, 7002.0])
    assert poll.normalize_bars(frame)["close"].tolist()[-1] == 7002.0
    gated, _, _ = oanda.sanity_gate(
        frame, None, oanda.OandaFeedConfig())
    assert gated["close"].tolist()[-1] == 7002.0


def test_mutated_identity_never_relabels_series(monkeypatch):
    # cfg granularity mutated after construction.
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(
        cross_check=False, warm_bars=3))
    feed.cfg.granularity = "M5"
    seen = {}

    def fake_fetch(inst, gran, count=500, **k):
        seen.update(inst=inst, gran=gran)
        return _frame([4000.0] * 3)
    monkeypatch.setattr(oanda, "fetch_oanda", fake_fetch)
    monkeypatch.setattr(oanda, "INSTRUMENT", "EUR_USD")
    feed.warm_start()
    assert seen == {"inst": "XAU_USD", "gran": "H1"}
    assert feed.poll_status()["ok"] is True
    # API_HOST mutated: the bearer token never leaves for it.
    monkeypatch.setattr(oanda, "API_HOST", "evil.example")
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", "tok123")
    urls = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return b'{"accounts": []}'
    monkeypatch.setattr(
        oanda.urllib.request, "urlopen",
        lambda req, timeout=None: urls.append(req.full_url) or Resp())
    oanda._get("/v3/accounts", {})
    assert urls[0].startswith(
        "https://api-fxpractice.oanda.com/v3/accounts")
    # Webterminal symbol mutated after construction.
    class Client:
        def get_candles(self, symbol, tf, count=None, **k):
            seen["wt"] = symbol
            base = int(time.time()) // 3600 * 3600
            return [NS(time=base - 3600 * (2 - i), open=4000.0,
                       high=4001.0, low=3999.0, close=4000.0,
                       tick_volume=10, spread=30, symbol="XAUUSD")
                    for i in range(3)]

        def on_tick(self, cb):
            self.cb = cb
    wf = wt.WebTerminalFeed(Client(), "XAUUSD")
    wf.symbol = "EURUSD"
    wf.bars("H1", 3)
    assert seen["wt"] == "XAUUSD"


def test_token_symlink_fifo_huge_refused(tmp_path, monkeypatch):
    target = tmp_path / "real_token"
    target.write_text("tok123")
    link = tmp_path / "link_token"
    link.symlink_to(target)
    fifo = tmp_path / "fifo_token"
    os.mkfifo(fifo)
    huge = tmp_path / "huge_token"
    huge.write_text("x" * 100000)
    for path in (link, fifo, huge):
        monkeypatch.setenv("OANDA_TOKEN_FILE", str(path))
        monkeypatch.setattr(oanda, "_TOKEN_CACHE", None)
        box = {}

        def run(box=box, path=path):
            try:
                box["tok"] = oanda._token()
            except Exception as exc:  # noqa: BLE001
                box["err"] = exc
        th = threading.Thread(target=run, daemon=True)
        th.start()
        th.join(timeout=3)
        assert not th.is_alive(), f"{path} blocked the token read"
        assert "err" in box, f"{path} served {box.get('tok')!r}"
    # A plain regular token file still works.
    monkeypatch.setenv("OANDA_TOKEN_FILE", str(target))
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", None)
    assert oanda._token() == "tok123"


def test_junk_cfg_status_and_interval_never_crash():
    for feed in (oanda.OandaFeed(), poll.PollingFeed()):
        feed._last_poll_ok = time.time()
        feed._last_bar_time = NOW - pd.Timedelta(hours=1)
        feed.cfg = None
        assert feed.poll_status()["ok"] is False
        assert feed.poll_interval > 0
        feed.cfg = NS()  # attribute-less junk
        assert feed.poll_status()["ok"] is False
        assert feed.poll_interval > 0


class _LyingInt(int):
    def __str__(self):
        return "5000"

    __repr__ = __str__


def test_lying_int_counts_use_underlying_value(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        oanda, "_get",
        lambda path, params, **k: seen.update(params) or {
            "instrument": "XAU_USD", "granularity": "H1",
            "candles": []})
    oanda.fetch_oanda("XAU_USD", "H1", count=_LyingInt(5))
    assert seen["count"] == 5 and type(seen["count"]) is int
    fake_yf = NS(download=lambda symbol, period=None, **k:
                 seen.update(period=period) or pd.DataFrame())
    monkeypatch.setitem(sys.modules, "yfinance", fake_yf)
    poll.fetch_recent("GC=F", days=_LyingInt(5))
    assert seen["period"] == "5d"
    replay = poll.ReplayFeed(_frame([4000.0] * 10),
                             warm_bars=_LyingInt(3),
                             chunk_bars=_LyingInt(2))
    assert len(replay.warm_start()) == 3


def test_poll_fractional_volume_and_nonutc_tz():
    frame = _frame([4000.0] * 5)
    frame["volume"] = 1.9
    out = poll.normalize_bars(frame)
    assert out["volume"].tolist() == [0.0] * 5
    frame = _frame([4000.0] * 5)
    frame.index = frame.index.tz_convert("Asia/Kolkata")
    out = poll.normalize_bars(frame)
    assert str(out.index.tz) == "UTC"
    assert out.index[0] == NOW - pd.Timedelta(hours=5)
    gated, _, _ = oanda.sanity_gate(
        frame, None, oanda.OandaFeedConfig())
    assert str(gated.index.tz) == "UTC"


def test_poll_thin_warm_not_healthy(monkeypatch):
    import goldenswing.backtest.data as bd
    monkeypatch.setattr(
        bd, "load_gold_h1",
        lambda: _frame([4000.0] * 10, NOW - pd.Timedelta(hours=30)))
    monkeypatch.setattr(
        poll, "fetch_recent",
        lambda *a, **k: _frame([4000.0] * 14,
                               NOW - pd.Timedelta(hours=14)))
    feed = poll.PollingFeed()
    warm = feed.warm_start()
    assert len(warm) >= 20  # served, degraded
    assert feed.poll_status()["ok"] is False


def test_wt_tick_cache_mid_must_be_midpoint():
    class Client:
        def get_candles(self, *a, **k):
            return []

        def on_tick(self, cb):
            self.cb = cb
    feed = wt.WebTerminalFeed(Client(), "XAUUSD")
    now = datetime.now(timezone.utc)
    feed._last_tick = {"bid": 4000.0, "ask": 4001.0, "mid": 4000.0,
                       "spread": 1.0, "time": now,
                       "tick_volume": 0.0, "real_volume": 0.0}
    feed._last_tick_ts = now
    feed._last_tick_received = time.monotonic()
    assert feed.tick() is None


def test_composed_healthy_warm_live_mid_corrupt_never(monkeypatch):
    # Healthy: warm -> fetch_new with agreeing live mid -> ok.
    candles = [_candle(NOW - pd.Timedelta(hours=i))
               for i in range(30, 0, -1)]

    def fake_get(path, params, **k):
        if path.endswith("/candles"):
            rows = candles
            if params.get("count") == 2:  # forming-bar fetch
                rows = candles[-1:] + [_candle(NOW, complete=False)]
            return {"instrument": "XAU_USD", "granularity": "H1",
                    "candles": rows}
        return {"prices": [{
            "instrument": "XAU_USD", "tradeable": True,
            "time": datetime.now(timezone.utc).isoformat(),
            "bids": [{"price": "3999.9"}],
            "asks": [{"price": "4000.1"}]}]}
    monkeypatch.setattr(oanda, "_get", fake_get)
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(warm_bars=30))
    feed._account_id = "acct1"
    warm = feed.warm_start()
    assert len(warm) == 30
    out = feed.fetch_new(warm.index[-1])
    assert len(out) == 0
    assert feed.poll_status()["ok"] is True
    # Corrupt: halted pricing in junk shape must not read healthy.
    def halted_get(path, params, **k):
        if path.endswith("/candles"):
            rows = candles
            if params.get("count") == 2:
                rows = candles[-1:] + [_candle(NOW, complete=False)]
            return {"instrument": "XAU_USD", "granularity": "H1",
                    "candles": rows}
        return {"prices": [{
            "instrument": "XAU_USD", "tradeable": "false",
            "time": datetime.now(timezone.utc).isoformat(),
            "bids": [{"price": "3999.9"}],
            "asks": [{"price": "4000.1"}]}]}
    monkeypatch.setattr(oanda, "_get", halted_get)
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is False
