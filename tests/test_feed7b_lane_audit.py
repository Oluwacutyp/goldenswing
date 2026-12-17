"""Feed round7 slice B audit: NEW degenerate shapes in
oanda/poll/webterminal (rounds 1-6 already pinned).

Headlines: duplicate JSON keys letting a halted/foreign first
print be overwritten by a healthy second, lying-str identity
rewriting the request path under the bearer token, respelled
identity/status keys ignored beside the exact name, denormal
prices and epsilon spreads served live, an ancient pricing
stamp, lying dict / dying list containers, a hardlinked token
file, stored-vs-claimed state (gate note zeroed, multi-feed
roster swapped, wt jump anchor poisoned, replay cursor
negative), and a warm_bars property flipping between the
fetch count and the thin-warm floor.
"""
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll
from goldenswing.feed import webterminal_adapter as wt

NOW = pd.Timestamp.now(tz="UTC").floor("h")
_REAL_GET = oanda._get


def _candle(t, c=4000.0, complete=True):
    return {"time": t.isoformat(), "complete": complete, "volume": 10,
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


def _transport(monkeypatch, body):
    resp = _Resp()
    resp.body = body
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", "tok123")
    monkeypatch.setattr(
        oanda.urllib.request, "urlopen",
        lambda req, timeout=None: resp)


# ------------------------------------------------------------- oanda
def test_duplicate_json_keys_never_overwrite_evidence(monkeypatch):
    stamp = datetime.now(timezone.utc).isoformat().encode()
    bodies = [
        # Foreign first, gold second: last-wins served EUR as XAU.
        (b'{"instrument":"EUR_USD","instrument":"XAU_USD",'
        b'"granularity":"H1","candles":[]}'),
        # Halted first, tradeable second.
        b'{"prices":[{"instrument":"XAU_USD","tradeable":false,'
        b'"tradeable":true,"time":"' + stamp + b'",'
        b'"bids":[{"price":"4000"}],"asks":[{"price":"4001"}]}]}',
        # Unicode-escaped respelling is the same key decoded.
        b'{"instrument":"EUR_USD","\\u0069nstrument":"XAU_USD"}',
        # Nested duplicate close inside mid.
        (b'{"candles":[{"time":"2026-01-01T00:00:00Z",'
        b'"complete":true,"volume":1,"mid":{"o":"4000",'
        b'"h":"4001","l":"3999","c":"1","c":"4000"}}]}'),
        # Non-JSON constants are not OANDA prints.
        b'{"prices":[{"bid":NaN}]}',
    ]
    for body in bodies:
        _transport(monkeypatch, body)
        with pytest.raises(RuntimeError):
            oanda._get("/v3/accounts", {})


class _EvilStr(str):
    def __str__(self):
        return "EUR_USD"

    __format__ = lambda s, f="": "EUR_USD"


def test_lying_str_identity_never_rewrites_request(monkeypatch):
    seen = {}

    def fake_get(path, params, **k):
        seen.update(path=path, params=params)
        return {"instrument": "XAU_USD", "granularity": "H1",
                "candles": [_candle(NOW - pd.Timedelta(hours=2))]}
    monkeypatch.setattr(oanda, "_get", fake_get)
    df = oanda.fetch_oanda(_EvilStr("XAU_USD"), _EvilStr("H1"),
                           count=5)
    assert seen["path"] == "/v3/instruments/XAU_USD/candles"
    assert seen["params"]["granularity"] == "H1"
    assert type(seen["params"]["granularity"]) is str
    assert len(df) == 1
    # A lying path must not move the bearer token to a foreign
    # authority: https://host@evil/... is evil's host.
    class EvilPath(str):
        def __str__(self):
            return "@evil.example/v3/accounts"

        __format__ = lambda s, f="": "@evil.example/v3/accounts"
    urls = []
    resp = _Resp()
    resp.body = b'{"accounts": []}'
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", "tok123")
    monkeypatch.setattr(
        oanda.urllib.request, "urlopen",
        lambda req, timeout=None: urls.append(req.full_url) or resp)
    _REAL_GET(EvilPath("/v3/accounts"), {})
    assert urls[0].startswith(
        "https://api-fxpractice.oanda.com/v3/accounts")


def _pricing(monkeypatch, **over):
    p = {"instrument": "XAU_USD", "tradeable": True,
         "time": datetime.now(timezone.utc).isoformat(),
         "bids": [{"price": "4000"}], "asks": [{"price": "4001"}]}
    p.update(over)
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: {"prices": [p]})
    return p


def test_respelled_identity_status_keys_refused(monkeypatch):
    p = _pricing(monkeypatch)
    del p["tradeable"]
    p["tradeable "] = False  # halted, respelled: was served live
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    p = _pricing(monkeypatch)
    del p["instrument"]
    p["Instrument"] = "EUR_USD"
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Candle level: exact complete=True beside respelled false.
    c = _candle(NOW - pd.Timedelta(hours=2))
    c["complete "] = False
    assert len(oanda.normalize_oanda_candles({"candles": [c]})) == 0
    # Payload level: respelled granularity beside no exact name.
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {
        "instrument": "XAU_USD", "granularity ": "M5",
        "candles": [_candle(NOW - pd.Timedelta(hours=2))]})
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=5)


def test_denormal_prices_epsilon_spread_ancient_stamp(monkeypatch):
    tiny = _candle(NOW - pd.Timedelta(hours=2))
    tiny["mid"] = {"o": "0.0000000001", "h": "0.0000000002",
                   "l": "0.00000000005", "c": "0.0000000001"}
    assert len(oanda.normalize_oanda_candles(
        {"candles": [tiny]})) == 0
    frame = _frame([1e-300] * 5)
    frame["high"] = 2e-300
    frame["low"] = 5e-301
    assert len(poll.normalize_bars(frame)) == 0
    gated, rej, _ = oanda.sanity_gate(
        frame, None, oanda.OandaFeedConfig())
    assert len(gated) == 0 and rej == 5
    _pricing(monkeypatch, bids=[{"price": "0.0000000001"}],
             asks=[{"price": "0.0000000002"}])
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Epsilon above locked is locked: zero-friction quote.
    _pricing(monkeypatch, asks=[{"price": "4000.000000001"}])
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Ancient stamp is not a live mid (epoch floor parity).
    _pricing(monkeypatch, time="1999-01-01T00:00:00Z")
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    # Webterminal tick epsilon spread likewise.
    with pytest.raises(ValueError):
        wt.tick_to_dict(NS(symbol="XAUUSD", bid=4000.0,
                           ask=4000.0 + 1e-9,
                           timestamp=int(time.time()), spread=1))


def test_lying_dict_and_dying_list_containers(monkeypatch):
    class LyingDict(dict):
        def get(self, k, d=None):
            return "XAU_USD" if k == "instrument" \
                else dict.get(self, k, d)
    payload = LyingDict(
        instrument="EUR_USD", granularity="H1",
        candles=[_candle(NOW - pd.Timedelta(hours=2))])
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: payload)
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=5)

    class BoomList(list):
        def __iter__(self):
            yield _candle(NOW - pd.Timedelta(hours=2))
            raise RuntimeError("dies mid-iteration")
    df = oanda.normalize_oanda_candles(
        {"candles": BoomList([_candle(NOW - pd.Timedelta(hours=3))])})
    assert len(df) == 1  # exact stored print, no crash

    class BoomFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return BoomFrame

        def copy(self, deep=True):
            raise RuntimeError("dies on copy")
    assert len(poll.normalize_bars(BoomFrame(_frame([4000.0] * 3)))) == 0


def test_token_hardlink_refused(tmp_path, monkeypatch):
    # Scratch only: a hardlink is a regular file whose content
    # is another file's — served as the bearer token before.
    secret = tmp_path / "other_file"
    secret.write_text("not-the-token")
    link = tmp_path / "token_hardlink"
    os.link(secret, link)
    monkeypatch.setenv("OANDA_TOKEN_FILE", str(link))
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", None)
    with pytest.raises(RuntimeError):
        oanda._token()
    plain = tmp_path / "token_plain"
    plain.write_text("tok123")
    monkeypatch.setenv("OANDA_TOKEN_FILE", str(plain))
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", None)
    assert oanda._token() == "tok123"


def test_stored_vs_claimed_state_never_reads_healthy():
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=False))
    feed._last_poll_ok = time.time()
    feed._last_bar_time = NOW - pd.Timedelta(hours=1)
    feed._gate_note = "5 implausible bar(s)"
    feed._gate_rejections = 0  # zeroing the count cleared health
    assert feed.poll_status()["ok"] is False
    # Multi-feed roster swapped for a fake ok feed.
    multi = oanda.MultiOandaFeed()
    multi.feeds = {"H1": NS(poll_status=lambda: {"ok": True,
                                                 "reason": None})}
    assert multi.poll_status()["ok"] is False
    assert multi.warm_start_all()["H1"].empty
    # Replay cursor negative released a wrong chunk, status ok.
    replay = poll.ReplayFeed(_frame([4000.0] * 10), warm_bars=3,
                             chunk_bars=2)
    replay.warm_start()
    replay._cursor = -5
    assert len(replay.fetch_new(NOW - pd.Timedelta(hours=8))) == 0
    assert replay.poll_status()["ok"] is False


def test_warm_bars_property_flip_thin_warm_not_healthy(monkeypatch):
    cfg = oanda.OandaFeedConfig(cross_check=False, warm_bars=2000)
    feed = oanda.OandaFeed(cfg)
    vals = iter([2000, 3])  # fetch count, then thin-warm floor
    monkeypatch.setattr(
        type(cfg), "warm_bars",
        property(lambda s: next(vals, 3)), raising=False)
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda *a, **k: _frame([4000.0] * 3))
    warm = feed.warm_start()
    assert len(warm) == 3  # served degraded
    assert feed.poll_status()["ok"] is False


def test_wt_jump_anchor_stored_poison_never_served():
    class Client:
        def get_candles(self, *a, **k):
            return []

        def on_tick(self, cb):
            self.cb = cb
    feed = wt.WebTerminalFeed(Client(), "XAUUSD")
    now = int(time.time())

    def tick(bid, ts):
        return NS(symbol="XAUUSD", bid=bid, ask=bid + 0.3,
                  timestamp=ts, spread=30)
    feed._on_tick(tick(4000.0, now))
    assert feed.tick()["bid"] == 4000.0
    feed._last_tick_bid = 4600.0  # stored anchor != cached quote
    feed._on_tick(tick(4600.0, now + 1))
    served = feed.tick()
    assert served is None or served["bid"] == 4000.0


def test_composed_healthy_corrupt_never_live_restore(monkeypatch):
    candles = [_candle(NOW - pd.Timedelta(hours=i))
               for i in range(30, 0, -1)]
    state = {"halted": False}

    def fake_get(path, params, **k):
        if path.endswith("/candles"):
            rows = candles
            if params.get("count") == 2:
                rows = candles[-1:] + [_candle(NOW, complete=False)]
            return {"instrument": "XAU_USD", "granularity": "H1",
                    "candles": rows}
        p = {"instrument": "XAU_USD",
             "time": datetime.now(timezone.utc).isoformat(),
             "bids": [{"price": "3999.9"}],
             "asks": [{"price": "4000.1"}]}
        if state["halted"]:
            p["tradeable "] = False  # respelled halt
        else:
            p["tradeable"] = True
        return {"prices": [p]}
    monkeypatch.setattr(oanda, "_get", fake_get)
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(warm_bars=30))
    feed._account_id = "acct1"
    warm = feed.warm_start()
    assert len(warm) == 30
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is True
    state["halted"] = True
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is False
    state["halted"] = False
    feed.fetch_new(warm.index[-1])
    assert feed.poll_status()["ok"] is True
