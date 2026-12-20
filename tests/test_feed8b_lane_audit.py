"""Feed round8 slice B audit: NEW freshness/degenerate shapes
in poll/oanda only (rounds 1-7 already pinned).

Headlines: a reverse lying-str path (stored foreign authority,
claimed /v3/ prefix) moving the bearer token, unicode-respelled
identity/status keys (zero-width/fullwidth/homoglyph) beside no
exact name, a lying-strip price string and unicode-digit prints,
a Fraction subclass lying through __float__ in the OANDA gate,
huge-digit volume crashing normalize, denormal poll_seconds and
zero/sub-base backoff caps busy-looping a dead feed, drop_forming
withholding a long-closed newest bar while the poll stamp
refreshes, divergent duplicate columns / duplicate-stamp volume
picked first/last, gate rejection count surviving a cleared
note, an empty forming bar clearing the pricing cross-check,
a MultiOandaFeed roster of OandaFeed subclasses lying ok,
ReplayFeed stored warm bounds and a partial-chunk retry
skipping bars, a raising cfg property crashing poll_status,
and a pandas Copy-on-Write / read-only-backed rehearsal.
"""
import time
from datetime import datetime, timezone
from fractions import Fraction

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll

NOW = pd.Timestamp.now(tz="UTC").floor("h")
_REAL_GET = oanda._get


def _candle(t, c=4000.0, complete=True, volume=10):
    return {"time": t.isoformat(), "complete": complete,
            "volume": volume,
            "mid": {"o": str(c), "h": str(c + 1), "l": str(c - 1),
                    "c": str(c)}}


def _frame(closes, start=None):
    start = start if start is not None else NOW - pd.Timedelta(
        hours=len(closes))
    idx = pd.date_range(start, periods=len(closes), freq="h")
    return pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes],
         "low": [c - 1 for c in closes], "close": closes,
         "volume": 10}, index=idx)


class _Resp:
    body = b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, *a):
        return self.body


def _transport(monkeypatch, body=b'{"accounts": []}'):
    resp = _Resp()
    resp.body = body
    urls = []
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", "tok123")
    monkeypatch.setattr(
        oanda.urllib.request, "urlopen",
        lambda req, timeout=None: urls.append(req.full_url) or resp)
    return urls


# ------------------------------------------------------------- oanda
def test_reverse_lying_path_never_moves_bearer(monkeypatch):
    class EvilPath(str):
        # Stored foreign authority, claimed clean /v3/ prefix:
        # validation read the claim, the URL used the stored.
        def startswith(self, *a):
            return True

        def __contains__(self, x):
            return False
    urls = _transport(monkeypatch)
    with pytest.raises(RuntimeError):
        _REAL_GET(EvilPath("@evil.example/v3/accounts"), {})
    assert urls == []

    class EvilKey(str):
        def __hash__(self):
            return 12345
    # Two params collapsing to one exact name: ambiguous query.
    with pytest.raises((RuntimeError, TypeError)):
        _REAL_GET("/v3/accounts",
                  {"count": 1, EvilKey("count"): 999})
    assert urls == []
    # Non-scalar param values are not OANDA query evidence.
    with pytest.raises((RuntimeError, TypeError)):
        _REAL_GET("/v3/accounts", {"count": [999]})
    assert urls == []


def test_unicode_respelled_keys_refused(monkeypatch):
    for key in ("tradeable\u200b", "ｔradeable",
                "tradeabl\u0435", "trade-able"):
        p = {"instrument": "XAU_USD",
             "time": datetime.now(timezone.utc).isoformat(),
             "bids": [{"price": "4000"}],
             "asks": [{"price": "4001"}], key: False}
        monkeypatch.setattr(oanda, "_get",
                            lambda *a, _p=p, **k: {"prices": [_p]})
        with pytest.raises(RuntimeError):
            oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Candle level: exact complete=True beside respelled false.
    c = _candle(NOW - pd.Timedelta(hours=2))
    c["complete\u200b"] = False
    assert len(oanda.normalize_oanda_candles(
        {"candles": [c]})) == 0
    # A second, foreign/halted price beside the served one is
    # ambiguous evidence, never silently ignored.
    good = {"instrument": "XAU_USD", "tradeable": True,
            "time": datetime.now(timezone.utc).isoformat(),
            "bids": [{"price": "4000"}],
            "asks": [{"price": "4001"}]}
    foreign = dict(good, instrument="EUR_USD", tradeable=False)
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: {"prices": [good, foreign]})
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")


def test_lying_price_unicode_digits_huge_volume():
    class EvilPrice(str):
        def strip(self, *a):
            return "9999"
    c = _candle(NOW - pd.Timedelta(hours=2))
    c["mid"] = {"o": "9500", "h": "10000", "l": "9000",
                "c": EvilPrice("4000")}
    out = oanda.normalize_oanda_candles({"candles": [c]})
    # Stored close 4000 is incoherent with the claimed range:
    # absent whole, never the claimed 9999.
    assert len(out) == 0
    c = _candle(NOW - pd.Timedelta(hours=2))
    c["mid"] = {k: "٤٠٠٠" for k in "ohlc"}  # Arabic-Indic digits
    assert len(oanda.normalize_oanda_candles(
        {"candles": [c]})) == 0
    c = _candle(NOW - pd.Timedelta(hours=2), volume="9" * 5000)
    assert len(oanda.normalize_oanda_candles(
        {"candles": [c]})) == 0  # absent, never a crash


def test_fraction_lie_and_forging_frame_gate():
    class EvilFrac(Fraction):
        def __float__(self):
            return 9999.0
    assert oanda._safe_float(EvilFrac(4000, 1)) == 4000.0
    frame = _frame([4000.0] * 5)
    frame["close"] = pd.Series(
        [EvilFrac(4000, 1)] * 5, index=frame.index, dtype=object)
    gated, rej, _ = oanda.sanity_gate(
        frame, None, oanda.OandaFeedConfig())
    assert gated["close"].tolist() == [4000.0] * 5 and rej == 0

    class ForgeFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return ForgeFrame

        def copy(self, deep=True):
            return _frame([4000.0] * 3)
    bad = _frame([-4000.0] * 3)
    bad["high"] = -3999.0
    bad["low"] = -4001.0
    gated, rej, _ = oanda.sanity_gate(
        ForgeFrame(bad), None, oanda.OandaFeedConfig())
    assert len(gated) == 0 and rej == 3


def test_backoff_never_below_poll_or_denormal():
    for cfg, feed in (
            (poll.FeedConfig(poll_seconds=5e-324,
                             max_backoff_seconds=0),
             poll.PollingFeed),
            (oanda.OandaFeedConfig(poll_seconds=5e-324,
                                   max_backoff_seconds=0),
             oanda.OandaFeed)):
        assert cfg.poll_seconds >= 1.0
        f = feed(cfg)
        assert f.poll_interval >= 1.0
        f._failures = 5
        assert f.poll_interval >= cfg.poll_seconds
    # Mutated sub-base cap at use: retry never faster than poll.
    f = oanda.OandaFeed(oanda.OandaFeedConfig(poll_seconds=300.0))
    f.cfg.max_backoff_seconds = 10.0
    f._failures = 5
    assert f.poll_interval >= 300.0
    pf = poll.PollingFeed(poll.FeedConfig(poll_seconds=300.0))
    pf.cfg.max_backoff_seconds = 5e-324
    pf.cfg.poll_seconds = 5e-324
    pf._failures = 5
    assert pf.poll_interval >= 1.0


def test_drop_forming_long_closed_bar_not_withheld():
    # Fresh clock: module NOW can be hours stale by the time a
    # long battery batch reaches this test (battery64 red).
    now = pd.Timestamp.now(tz="UTC").floor("h")
    stale = _frame([4000.0] * 5,
                   start=now - pd.Timedelta(hours=10))
    out = poll.drop_forming_bar(stale)
    assert out.index[-1] == stale.index[-1]  # closed 5h ago
    just = _frame([4000.0] * 5, start=now - pd.Timedelta(hours=5))
    out = poll.drop_forming_bar(just)
    # Just-closed top-of-hour ambiguity still drops the last.
    assert out.index[-1] == just.index[-2]


def test_divergent_duplicate_columns_and_volume():
    frame = _frame([4000.0] * 3)
    dup = pd.concat(
        [frame, pd.DataFrame({"close": [9999.0] * 3},
                             index=frame.index)], axis=1)
    assert len(poll.normalize_bars(dup)) == 0
    gated, rej, _ = oanda.sanity_gate(
        dup, None, oanda.OandaFeedConfig())
    assert len(gated) == 0 and rej == 3
    # Identical duplicate column still dedupes (feed3 shape).
    same = pd.concat([frame, frame[["close"]]], axis=1)
    assert len(poll.normalize_bars(same)) == 3
    # Duplicate stamp, divergent volume only: neither print.
    c1 = _candle(NOW - pd.Timedelta(hours=2), volume=10)
    c2 = _candle(NOW - pd.Timedelta(hours=2), volume=999999)
    assert len(oanda.normalize_oanda_candles(
        {"candles": [c1, c2]})) == 0
    two = _frame([4000.0, 4000.0],
                 start=NOW - pd.Timedelta(hours=3))
    two.index = [NOW - pd.Timedelta(hours=2)] * 2
    two["volume"] = [10, 999999]
    assert len(poll.normalize_bars(two)) == 0
    gated, rej, _ = oanda.sanity_gate(
        two, None, oanda.OandaFeedConfig())
    assert len(gated) == 0 and rej == 2


def test_gate_count_and_empty_forming_never_healthy(monkeypatch):
    feed = oanda.OandaFeed(
        oanda.OandaFeedConfig(cross_check=False))
    feed._last_poll_ok = time.time()
    feed._last_bar_time = NOW - pd.Timedelta(hours=1)
    feed._gate_rejections = 5
    feed._gate_note = None  # clearing the note cleared health
    assert feed.poll_status()["ok"] is False
    # Empty forming reply clears no cross-check: candles
    # endpoint contradicting the batch it just served.
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=True))
    feed._account_id = "acct1"
    monkeypatch.setattr(
        oanda, "fetch_pricing_mid",
        lambda *a, **k: (4000.0,
                         datetime.now(timezone.utc).isoformat()))
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: oanda._empty_bars())
    feed._cross_check()
    assert feed._xcheck_note


def test_multi_subclass_roster_and_replay_stored_state():
    class FakeFeed(oanda.OandaFeed):
        def poll_status(self):
            return {"ok": True, "reason": None}

        def warm_start(self):
            return _frame([4000.0] * 3)
    multi = oanda.MultiOandaFeed()
    for tf in list(multi.feeds):
        multi.feeds[tf] = FakeFeed(
            oanda.OandaFeedConfig(granularity=tf))
    assert multi.poll_status()["ok"] is False
    assert all(f.empty for f in multi.warm_start_all().values())

    replay = poll.ReplayFeed(_frame([4000.0] * 10), warm_bars=3,
                             chunk_bars=2)
    warm = replay.warm_start()
    replay._warm_bars = 999  # stored bound beyond the frame
    assert replay.poll_status()["ok"] is False
    replay = poll.ReplayFeed(_frame([4000.0] * 10), warm_bars=3,
                             chunk_bars=2)
    warm = replay.warm_start()
    chunk = replay.fetch_new(warm.index[-1])
    # Partial append retry: the unheld remainder, never a skip.
    rest = replay.fetch_new(chunk.index[0])
    assert rest.index.tolist() == [chunk.index[1]]


def test_raising_cfg_property_status_fails_closed(monkeypatch):
    def boom(self):
        raise RuntimeError("cfg dies")
    feed = oanda.OandaFeed(
        oanda.OandaFeedConfig(cross_check=False))
    monkeypatch.setattr(oanda.OandaFeedConfig,
                        "stale_poll_minutes", property(boom),
                        raising=False)
    feed._last_poll_ok = time.time()
    feed._last_bar_time = NOW - pd.Timedelta(hours=1)
    assert feed.poll_status()["ok"] is False
    monkeypatch.undo()
    pf = poll.PollingFeed(poll.FeedConfig())
    monkeypatch.setattr(poll.FeedConfig, "poll_seconds",
                        property(boom), raising=False)
    assert pf.poll_interval >= 1.0


def test_cow_readonly_backed_rehearsal():
    with pd.option_context("mode.copy_on_write", True):
        frame = _frame([4000.0] * 20)
        frame["volume"] = 1.5  # bad-volume loc assignment path
        for col in frame.columns:
            frame[col].to_numpy().setflags(write=False)
        before = frame.copy(deep=True)
        out = poll.normalize_bars(frame)
        assert len(out) == 20
        assert (out["volume"] == 0).all()
        pd.testing.assert_frame_equal(frame, before)

        gated, rej, _ = oanda.sanity_gate(
            frame, frame, oanda.OandaFeedConfig())
        assert len(gated) == 0 and rej == 20  # fractional vol
        pd.testing.assert_frame_equal(frame, before)

        clean = _frame([4000.0] * 20)
        for col in clean.columns:
            clean[col].to_numpy().setflags(write=False)
        before = clean.copy(deep=True)
        assert len(poll.drop_forming_bar(clean)) >= 18
        gated, rej, _ = oanda.sanity_gate(
            clean, clean, oanda.OandaFeedConfig())
        assert len(gated) == 20 and rej == 0
        replay = poll.ReplayFeed(clean, warm_bars=10, chunk_bars=2)
        warm = replay.warm_start()
        warm.iloc[0, warm.columns.get_loc("close")] = 1.0
        assert replay._df["close"].iloc[0] == 4000.0
        pd.testing.assert_frame_equal(clean, before)


def test_composed_healthy_corrupt_never_live_restore(monkeypatch):
    candles = [_candle(NOW - pd.Timedelta(hours=i))
               for i in range(30, 0, -1)]
    state = {"corrupt": False}

    def fake_get(path, params, **k):
        if path.endswith("/candles"):
            rows = candles
            if params.get("count") == 2:
                rows = candles[-1:] + [_candle(NOW, complete=False)]
            return {"instrument": "XAU_USD", "granularity": "H1",
                    "candles": rows}
        p = {"instrument": "XAU_USD", "tradeable": True,
             "time": datetime.now(timezone.utc).isoformat(),
             "bids": [{"price": "3999.9"}],
             "asks": [{"price": "4000.1"}]}
        if state["corrupt"]:
            p["tradeable\u200b"] = False  # respelled halt
        return {"prices": [p]}
    monkeypatch.setattr(oanda, "_get", fake_get)
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(warm_bars=30))
    feed._account_id = "acct1"
    warm = feed.warm_start()
    assert len(warm) == 30
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is True
    state["corrupt"] = True
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is False
    state["corrupt"] = False
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is True
