"""Feed round9 slice B audit: oanda.py + poll.py degenerate inputs.

Headlines on base: urllib replayed the bearer token to any redirect
target; leet/encoded respelled keys (tradeab1e, %63omplete) and bytes
keys were ignored beside honest evidence; pricing status/closeout and
candle bid/ask incoherence served live; a lying-__ne__ instrument
relabelled a foreign series; a time-only cursor minted freshness;
sanity-gate string prices parsed via float() dress (4_000/4e3/
fullwidth/lying strip); a mutating-copy frame damaged the caller;
mutated _granularity served M5 as H1; warm start never cross-checked
a foreign-scale (EURUSD-as-gold) series; poll warm merge last-won a
divergent overlap and fetch_new served foreign scale past its anchor;
replay rewind skipped chunks and a mutated _last_out served forged
prices; secrets leaked through oanda errors/status and poll redaction
gaps (quoted/compound/respelled keys).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll

NOW = pd.Timestamp.now(tz="UTC").floor("h")
MARK = "ZZMARKERZZ"


def _candle(ts, price="4000", **kw):
    c = {"time": ts.isoformat(), "complete": True, "volume": 10,
         "mid": {"o": price, "h": str(float(price) + 1),
                 "l": str(float(price) - 1), "c": price}}
    c.update(kw)
    return c


def _frame(closes, start=None, spread=1.0):
    start = start if start is not None else NOW - pd.Timedelta(
        hours=len(closes))
    idx = pd.date_range(start, periods=len(closes), freq="h")
    return pd.DataFrame(
        {"open": closes, "high": [c + spread for c in closes],
         "low": [c - spread for c in closes], "close": closes,
         "volume": 10}, index=idx)


def _pricing(**extra):
    p = {"instrument": "XAU_USD", "tradeable": True,
         "time": datetime.now(timezone.utc).isoformat(),
         "bids": [{"price": "4000"}], "asks": [{"price": "4001"}]}
    p.update(extra)
    return p


# ------------------------------------------------------------- oanda
def test_redirect_never_replays_bearer(monkeypatch):
    # The installed opener during urlopen must refuse redirects:
    # urllib's default handler forwards Authorization to any host.
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return b"{}"

        def geturl(self):
            return "https://api-fxpractice.oanda.com/v3/accounts"

    def fake_urlopen(req, timeout=None):
        seen["opener"] = oanda.urllib.request._opener
        seen["url"] = req.full_url
        return Resp()

    monkeypatch.setattr(oanda, "_TOKEN_CACHE", "tok123")
    monkeypatch.setattr(oanda.urllib.request, "urlopen",
                        fake_urlopen)
    assert oanda._get("/v3/accounts", {}) == {}
    handlers = seen["opener"].handlers if seen["opener"] else []
    redirect = [h for h in handlers if isinstance(
        h, oanda.urllib.request.HTTPRedirectHandler)]
    assert redirect, "no redirect handler installed during _get"
    with pytest.raises(oanda.urllib.error.HTTPError):
        redirect[0].redirect_request(
            oanda.urllib.request.Request(seen["url"]), None, 302,
            "Found", {}, "https://evil.example/steal")
    # A response that landed on a foreign authority is refused
    # even if a transport followed the redirect for us.
    class ForeignResp(Resp):
        def geturl(self):
            return "https://evil.example/v3/accounts"
    monkeypatch.setattr(oanda.urllib.request, "urlopen",
                        lambda req, timeout=None: ForeignResp())
    with pytest.raises(RuntimeError):
        oanda._get("/v3/accounts", {})


def test_leet_encoded_bytes_respelled_keys_refused(monkeypatch):
    for key in ("tradeab1e", "c0mplete", "instrum3nt",
                "%63omplete", "compl&#101;te", r"comp\u006cete",
                "rnid", b"tradeable", b"complete"):
        c = _candle(NOW - pd.Timedelta(hours=2))
        c[key] = False
        assert len(oanda.normalize_oanda_candles(
            {"candles": [c]})) == 0, key
    for key in ("tradeab1e", "b1ds", b"tradeable"):
        p = _pricing()
        p[key] = False
        monkeypatch.setattr(oanda, "_get",
                            lambda *a, _p=p, **k: {"prices": [_p]})
        with pytest.raises(RuntimeError):
            oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Poll frame: divergent bytes-labelled close beside honest.
    f = _frame([4000.0] * 5)
    f[b"close"] = [1.0] * 5
    assert len(poll.normalize_bars(f)) == 0


def test_pricing_status_closeout_mid_coherence(monkeypatch):
    for extra in ({"status": "non-tradeable"},
                  {"status": "invalid"},
                  {"status": "tradeable "},
                  {"closeoutBid": "1", "closeoutAsk": "2"},
                  {"closeoutBid": "4002", "closeoutAsk": "4003"},
                  {"closeoutBid": "3999"},
                  {"mid": "1"}):
        p = _pricing(**extra)
        monkeypatch.setattr(oanda, "_get",
                            lambda *a, _p=p, **k: {"prices": [_p]})
        with pytest.raises(RuntimeError):
            oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Honest status/closeout/mid still serve.
    p = _pricing(status="tradeable", closeoutBid="3999.5",
                 closeoutAsk="4001.5", mid="4000.5")
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: {"prices": [p]})
    mid, _ = oanda.fetch_pricing_mid("XAU_USD", "acct1")
    assert mid == 4000.5


def test_candle_bid_ask_mid_coherence():
    bad = _candle(
        NOW - pd.Timedelta(hours=2),
        bid={"o": "1", "h": "2", "l": "0.5", "c": "1.5"},
        ask={"o": "2", "h": "3", "l": "1.5", "c": "2.5"})
    assert len(oanda.normalize_oanda_candles(
        {"candles": [bad]})) == 0
    crossed = _candle(
        NOW - pd.Timedelta(hours=2),
        bid={"o": "4001", "h": "4002", "l": "4000", "c": "4001"},
        ask={"o": "4000", "h": "4001", "l": "3999", "c": "4000"})
    assert len(oanda.normalize_oanda_candles(
        {"candles": [crossed]})) == 0
    honest = _candle(
        NOW - pd.Timedelta(hours=2),
        bid={"o": "3999.8", "h": "4000.8", "l": "3998.8",
             "c": "3999.8"},
        ask={"o": "4000.2", "h": "4001.2", "l": "3999.2",
             "c": "4000.2"})
    assert len(oanda.normalize_oanda_candles(
        {"candles": [honest]})) == 1


def test_lying_ne_identity_and_time_only_cursor(monkeypatch):
    class EvilNe(str):
        def __ne__(self, other):
            return False

        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash(str.__str__(self))

    candles = [_candle(NOW - pd.Timedelta(hours=i))
               for i in range(5, 0, -1)]
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {
        "instrument": EvilNe("EUR_USD"),
        "granularity": EvilNe("M5"), "candles": candles})
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=5)
    p = _pricing(instrument=EvilNe("EUR_USD"))
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: {"prices": [p]})
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # A time-only fragment is not a cursor (poll parity).
    assert oanda._cursor_or_none("00:01") is None
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(
        cross_check=False))
    assert len(feed.fetch_new("00:01")) == 0
    assert feed.poll_status()["ok"] is False


def test_gate_string_dress_never_a_price():
    for val in ("4_000", "4e3", "４０００", "+4000"):
        f = _frame([4000.0] * 5)
        f["close"] = [val] * 5
        gated, rej, _ = oanda.sanity_gate(
            f, None, oanda.OandaFeedConfig())
        assert len(gated) == 0 and rej == 5, val

    class EvilStrip(str):
        def strip(self, *a):
            return "9999"
    idx = pd.date_range(NOW - pd.Timedelta(hours=5), periods=5,
                        freq="h")
    f = pd.DataFrame(
        {"open": 9500.0, "high": 10000.0, "low": 9000.0,
         "close": pd.Series([EvilStrip("4000")] * 5, index=idx,
                            dtype=object),
         "volume": 10}, index=idx)
    gated, _, _ = oanda.sanity_gate(f, None,
                                    oanda.OandaFeedConfig())
    assert gated["close"].tolist() != [9999.0] * 5
    # Plain decimal string prices (the API format) still serve.
    f = _frame([4000.0] * 5)
    f["close"] = ["4000.0"] * 5
    gated, rej, _ = oanda.sanity_gate(f, None,
                                      oanda.OandaFeedConfig())
    assert len(gated) == 5 and rej == 0


def test_mutating_copy_caller_byte_identical_cow():
    class MutFrame(pd.DataFrame):
        _metadata: list = []  # noqa: RUF012

        @property
        def _constructor(self):
            return MutFrame

        def copy(self, deep=True):
            self.iloc[0, 3] = 1.0
            return pd.DataFrame.copy(self, deep=deep)

    with pd.option_context("mode.copy_on_write", True):
        f = MutFrame(_frame([4000.0] * 5))
        before = pd.DataFrame(f).copy(deep=True)
        gated, rej, _ = oanda.sanity_gate(
            f, None, oanda.OandaFeedConfig())
        assert len(gated) == 0 and rej == 5
        pd.testing.assert_frame_equal(pd.DataFrame(f), before)
        # Honest frame under CoW: caller untouched, bars serve.
        clean = _frame([4000.0] * 5)
        snapshot = clean.copy(deep=True)
        gated, rej, _ = oanda.sanity_gate(
            clean, None, oanda.OandaFeedConfig())
        assert len(gated) == 5 and rej == 0
        pd.testing.assert_frame_equal(clean, snapshot)


def test_mutated_granularity_and_rejection_cap(monkeypatch):
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(
        cross_check=False, warm_bars=30))
    feed._granularity = "M5"  # stored clock swapped post-init
    seen = []
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda inst, gran, count=500, **k: (
            seen.append(gran), _frame([4000.0] * 30))[1])
    assert len(feed.warm_start()) == 0
    assert seen == []
    assert feed.poll_status()["ok"] is False
    # A mutated rejection cap beyond the config bound is not
    # honoured: a poisoned batch still fails whole.
    feed2 = oanda.OandaFeed(oanda.OandaFeedConfig(
        cross_check=False))
    feed2.cfg.max_rejections_per_batch = 10 ** 9
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda *a, **k: _frame(
            [4000.0] * 20 + [4000.0, 8000.0] * 5,
            start=NOW - pd.Timedelta(hours=30)))
    out = feed2.fetch_new(NOW - pd.Timedelta(hours=10))
    assert len(out) == 0
    assert feed2.poll_status()["ok"] is False


def test_warm_foreign_scale_cross_checked(monkeypatch):
    def eur_candle(ts):
        return {"time": ts.isoformat(), "complete": True,
                "volume": 10,
                "mid": {"o": "1.1", "h": "1.101", "l": "1.099",
                        "c": "1.1"}}
    candles = [eur_candle(NOW - pd.Timedelta(hours=i))
               for i in range(30, 0, -1)]

    def fake_get(path, params, **k):
        if path.endswith("/candles"):
            rows = candles
            if params.get("count") == 2:
                rows = candles[-1:] + [eur_candle(NOW)]
            return {"instrument": "XAU_USD",
                    "granularity": "H1", "candles": rows}
        return {"prices": [_pricing(
            bids=[{"price": "3999.9"}],
            asks=[{"price": "4000.1"}])]}
    monkeypatch.setattr(oanda, "_get", fake_get)
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(warm_bars=30))
    feed._account_id = "acct1"
    feed.warm_start()
    # EURUSD-scale bars wearing XAU_USD never read healthy.
    assert feed.poll_status()["ok"] is False


def test_secret_never_in_oanda_errors_or_status(monkeypatch):
    feed = oanda.OandaFeed()
    feed._note_failure(f"Bearer {MARK} token={MARK}")
    assert MARK not in (feed._last_error or "")
    assert MARK not in str(feed.poll_status())
    feed._warm_error = f"token={MARK}"
    feed._last_poll_ok = time.time()
    feed._last_bar_time = NOW - pd.Timedelta(hours=1)
    assert MARK not in str(feed.poll_status())
    # Pricing payload dump / HTTP body echo carry no secret.
    p = _pricing()
    p["note"] = MARK
    del p["bids"]
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: {"prices": [p]})
    with pytest.raises(RuntimeError) as exc:
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    assert MARK not in str(exc.value)
    # Poll redaction gaps: quoted/compound/respelled keys.
    for text in (f'Authorization: {MARK}',
                 f'"token": "{MARK}"', f"session={MARK}",
                 f"private_key={MARK}", f"t0ken={MARK}",
                 "pass\u200bword=" + MARK,
                 "%70assword=" + MARK, "ghp_" + MARK + "A" * 26):
        assert MARK not in poll._redact(text), text[:24]


# -------------------------------------------------------------- poll
def test_poll_warm_divergent_overlap_never_merged(monkeypatch):
    import goldenswing.backtest.data as bd
    hist = _frame([4000.0] * 150,
                  start=NOW - pd.Timedelta(hours=160))
    rec = _frame([3000.0] * 20, start=NOW - pd.Timedelta(hours=20))
    monkeypatch.setattr(bd, "load_gold_h1", lambda: hist)
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a, **k: rec)
    feed = poll.PollingFeed()
    warm = feed.warm_start()
    assert warm["close"].max() == 4000.0
    assert 3000.0 not in warm["close"].tolist()
    assert feed.poll_status()["ok"] is False


def test_poll_fetch_new_foreign_scale_past_anchor(monkeypatch):
    import goldenswing.backtest.data as bd
    hist = _frame([4000.0] * 150,
                  start=NOW - pd.Timedelta(hours=153))
    rec = _frame([4000.0] * 10, start=NOW - pd.Timedelta(hours=10))
    monkeypatch.setattr(bd, "load_gold_h1", lambda: hist)
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a, **k: rec)
    feed = poll.PollingFeed()
    warm = feed.warm_start()
    assert feed.poll_status()["ok"] is True
    eur = _frame([1.1] * 10, start=NOW - pd.Timedelta(hours=10),
                 spread=0.001)
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a, **k: eur)
    out = feed.fetch_new(warm.index[-1] - pd.Timedelta(hours=2))
    assert len(out) == 0
    assert feed.poll_status()["ok"] is False
    # Honest continuation still flows.
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a, **k: rec)
    out = feed.fetch_new(warm.index[-1] - pd.Timedelta(hours=2))
    assert len(out) >= 1
    assert feed.poll_status()["ok"] is True


def test_replay_rewind_and_mutated_last_out():
    replay = poll.ReplayFeed(
        _frame([4000.0] * 10, start=NOW - pd.Timedelta(hours=12)),
        warm_bars=3, chunk_bars=2)
    warm = replay.warm_start()
    first = replay.fetch_new(warm.index[-1])
    replay.fetch_new(first.index[-1])
    # Rewinding before the released chunk never skips ahead.
    assert len(replay.fetch_new(warm.index[-1])) == 0
    assert replay.poll_status()["ok"] is False
    # Mutated released chunk is forged evidence, never re-served.
    replay2 = poll.ReplayFeed(
        _frame([4000.0] * 10, start=NOW - pd.Timedelta(hours=12)),
        warm_bars=3, chunk_bars=2)
    warm2 = replay2.warm_start()
    chunk = replay2.fetch_new(warm2.index[-1])
    replay2._last_out[["open", "high", "low", "close"]] = [
        [3000.0, 3001.0, 2999.0, 3000.0]] * len(chunk)
    assert len(replay2.fetch_new(warm2.index[-1])) == 0
    assert replay2.poll_status()["ok"] is False


def test_composed_honest_feed_still_flows(monkeypatch):
    candles = [_candle(NOW - pd.Timedelta(hours=i))
               for i in range(30, 0, -1)]

    def fake_get(path, params, **k):
        if path.endswith("/candles"):
            rows = candles
            if params.get("count") == 2:
                rows = candles[-1:] + [
                    _candle(NOW, complete=False)]
            return {"instrument": "XAU_USD",
                    "granularity": "H1", "candles": rows}
        return {"prices": [_pricing(
            status="tradeable", closeoutBid="3999.5",
            closeoutAsk="4000.5",
            bids=[{"price": "3999.9"}],
            asks=[{"price": "4000.1"}])]}
    monkeypatch.setattr(oanda, "_get", fake_get)
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(warm_bars=30))
    feed._account_id = "acct1"
    warm = feed.warm_start()
    assert len(warm) == 30
    assert feed.poll_status()["ok"] is True
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is True
    # Poll honest normalize + replay still serve.
    assert len(poll.normalize_bars(_frame([4000.0] * 10))) == 10
    replay = poll.ReplayFeed(
        _frame([4000.0] * 10, start=NOW - pd.Timedelta(hours=12)),
        warm_bars=3, chunk_bars=2)
    warm_r = replay.warm_start()
    assert len(replay.fetch_new(warm_r.index[-1])) == 2
    assert replay.poll_status()["ok"] is True
