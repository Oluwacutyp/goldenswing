"""WEB round11 slice C audit: adapter/reader/study/evidence
— NEW degenerate shapes rounds 2-10 miss: plural/camelCase/
generic-key/rot13/small-caps/reversed-plural secret keys and
encoded whole-detail secrets, synonym identity/forming attrs
beside the wire record, a generator mutating its own yielded
candle, gold bars under NAS/US30/DAX/JPY-cross names,
compound/underscore claim vocab (enter_now, buy-now,
live_signal, ENTER NOW) in reader/study/bento/verdict text,
reader evidence stale/archived/disabled beside an agree
verdict and a future as_of, fresh study stamp 30d off the
drawn last bar, divergent synonym level twins (entries /
entry_price / stop_loss), ledger truncation hiding dissent,
evidence MEASURED-but-stale/archived/demoted/not-current,
PF=1 with nonzero expectancy and total-R != exp*n, and
secret synonyms in evidence detector text. Composed:
hostile adapter -> feed refuses -> pages secret-free;
honest gold page/feed/evidence renders. Caller frames
(CoW read-only) byte-identical.
"""
import base64
import datetime
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

SECRET = "Zqx" + "Wobble" + "98765"


def _frame(price=4300.0, n=30):
    idx = pd.date_range("2026-12-16", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price * 1.001,
         "low": price * 0.999, "close": price, "volume": 10},
        index=idx)


def _bars(now, n=10, price=4300, age=0):
    return [{"time": now - age - 900 * (n - i), "open": price,
             "high": price + 5, "low": price - 5,
             "close": price + 2, "volume": 10}
            for i in range(n)]


# ---------------------------------------------------------- adapter
_SECRET_MSGS = [
    "passwords=" + SECRET, "tokens=" + SECRET,
    "secrets=" + SECRET, "api_keys=" + SECRET,
    "access_tokens=" + SECRET, "accessToken=" + SECRET,
    "refreshToken=" + SECRET, "clientSecret=" + SECRET,
    "secretKey=" + SECRET, "passwordHash=" + SECRET,
    "authToken=" + SECRET, "botToken=" + SECRET,
    "sessionToken=" + SECRET, "deploy_key=" + SECRET,
    "license_key=" + SECRET, "ssh_key=" + SECRET,
    "service_account_key=" + SECRET, "vault_key=" + SECRET,
    "auth_code=" + SECRET, "login_code=" + SECRET,
    "mfa_code=" + SECRET, "wallet_seed=" + SECRET,
    "recovery_phrase=" + SECRET, "seed_words=" + SECRET,
    "pass phrase=" + SECRET, "secretkey=" + SECRET,
    "authcode=" + SECRET, "connection_uri=" + SECRET,
    "keystore=" + SECRET, "sdrowssap=" + SECRET,
    "yek_ipa=" + SECRET, "nekot_ssecca=" + SECRET,
    "ᴘᴀssᴡᴏʀᴅ=" + SECRET, "cnffjbeq=" + SECRET,
    "password ~ " + SECRET, "password # " + SECRET,
    "password @ " + SECRET, "password / " + SECRET,
    "password.= " + SECRET,
    base64.b64encode(
        ("password=" + SECRET).encode()).decode(),
    ("password=" + SECRET).encode().hex(),
]


def test_adapter_plural_camel_generic_secret_keys_never_leak():
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed

    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    for msg in _SECRET_MSGS:
        client = Client()
        client.msg = msg
        feed = WebTerminalFeed(client, "XAUUSD")
        with pytest.raises(Exception) as exc:
            feed.bars("M15", 10)
        assert SECRET not in str(exc.value), msg
        # Encoded whole-detail forms are absent too, not
        # merely unrecognizable as the plain secret.
        assert msg not in str(exc.value) or msg.startswith(
            "password"), msg


def test_adapter_synonym_identity_attrs_and_foreign_names():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = int(time.time()) // 900 * 900

    def candle(t, price=4300, sym="XAUUSD"):
        return NS(symbol=sym, time=t, open=price,
                  high=price * 1.001, low=price * 0.999,
                  close=price, tick_volume=10, spread=20)

    # A second identity/forming claim beside the wire record
    # was ignored and the canonical record served.
    for attr, val in (("instrumentName", "EURUSD"),
                      ("symbolName", "EURUSD"),
                      ("tickerSymbol", "EURUSD"),
                      ("pairName", "EURUSD"),
                      ("marketSymbol", "EURUSD"),
                      ("underlying", "EURUSD"),
                      ("formingBar", True),
                      ("isForming", True),
                      ("closedBar", False),
                      ("barClosed", False)):
        rec = candle(now)
        setattr(rec, attr, val)
        assert len(candles_to_frame(
            [rec], expected_symbol="XAUUSD")) == 0, attr
        tick = NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                  timestamp=now, spread=20)
        setattr(tick, attr, val)
        with pytest.raises(ValueError):
            tick_to_dict(tick, expected_symbol="XAUUSD")
    # Gold-scale bars under index / JPY-cross names are a
    # foreign series; the honest names at their own scale
    # still serve.
    for sym, foreign, honest in (
            ("NAS100", 4300, 21000), ("US30", 4300, 44000),
            ("DE40", 4300, 24000), ("GBPJPY", 4300, 200),
            ("EURJPY", 4300, 180)):
        assert len(candles_to_frame(
            [candle(now - 900, foreign, sym),
             candle(now, foreign, sym)],
            timeframe="M15", expected_symbol=sym)) == 0, sym
        assert len(candles_to_frame(
            [candle(now - 900, honest, sym),
             candle(now, honest, sym)],
            timeframe="M15", expected_symbol=sym)) == 2, sym
    assert len(candles_to_frame(
        [candle(now - 900), candle(now)], timeframe="M15",
        expected_symbol="XAUUSD")) == 2


def test_adapter_generator_mutating_yielded_candle_snapshot():
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed
    now = int(time.time()) // 900 * 900

    def candle(t):
        return NS(symbol="XAUUSD", time=t, open=4300, high=4305,
                  low=4295, close=4300, tick_volume=10, spread=20)

    class Client:
        def get_candles(self, *a, **k):
            rec = candle(now - 900)
            yield rec
            # Mutating the yielded record mid-stream rewrote
            # the first bar into a foreign print and the feed
            # served the short remainder as history.
            rec.symbol = "EURUSD"
            rec.open = rec.high = rec.low = rec.close = 1.08
            yield candle(now)

        def on_tick(self, cb):
            self.cb = cb

    feed = WebTerminalFeed(Client(), "XAUUSD")
    frame = feed.bars("M15", 2)
    assert len(frame) == 2
    assert list(frame["close"]) == [4300.0, 4300.0]


# --------------------------------------------------------- evidence
def _evidence(code, notes, name="pb", detector="d"):
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )
    return render_evidence_section({"groups": [{
        "code": code, "playbooks": [{
            "name": name, "route": "r", "detector": detector,
            "authority": "a", "notes": notes}]}], "census": []})


def test_evidence_measured_revoked_synonyms_and_impossible():
    for notes in (
            "MEASURED (stale)", "MEASURED (archived)",
            "MEASURED (disabled)", "MEASURED (suspended)",
            "MEASURED (quarantined)", "MEASURED (demoted)",
            "MEASURED (retired)", "MEASURED (killed)",
            "MEASURED (blocked)", "MEASURED (paused)",
            "MEASURED (superseded)",
            "MEASURED but not current",
            "MEASURED (no longer valid)",
            "MEASURED (unverified)", "MEASURED (unconfirmed)",
            "MEASURED (preliminary)", "MEASURED (provisional)",
            "MEASURED (estimated)", "MEASURED (failed)",
            "MEASURED (doesn't hold)",
            "MEASURED PF 1.0 exp +0.5",
            "MEASURED PF 1.0 exp -0.5",
            "MEASURED +5R n=10 exp +0.1",
            "MEASURED +5R exp +0.5 n=20"):
        page = _evidence("measured", notes)
        assert "1 playbooks" not in page, notes
    page = _evidence(
        "measured",
        "MEASURED on export: 22 finished trades, +34.07R, "
        "exp +1.549, PF 4.47. Headline superseded by re-measure.")
    assert "1 playbooks" in page and "Measured" in page


def test_evidence_secret_synonyms_and_claim_vocab_absent():
    for det in ("deploy_key=" + SECRET, "auth_code=" + SECRET,
                "recovery_phrase=" + SECRET,
                "accessToken=" + SECRET,
                "passwords=" + SECRET):
        assert SECRET not in _evidence(
            "plain", "", detector=det), det
    for det in ("RISK FREE", "100% WIN RATE", "WINNER"):
        assert det not in _evidence("plain", "", detector=det), det
    assert "session range" in _evidence(
        "plain", "", detector="session range")


# ----------------------------------------------------- reader/study
_CLAIMS = ("ENTER NOW", "GO LONG", "EXECUTE NOW",
           "LIVE SIGNAL", "CONFIRMED SIGNAL", "enter_now",
           "buy-now", "sell_now", "live_signal",
           "confirmed_signal", "guaranteed_profit", "LANGIS")


def test_reader_study_compound_claim_and_secret_synonyms():
    from goldenswing.charts.reader_page import (
        build_reader_chart_page,
    )
    from goldenswing.charts.study_page import build_chart_page
    now = int(time.time()) // 900 * 900
    bars = _bars(now)
    for label in _CLAIMS + ("recovery_phrase=" + SECRET,
                            "cnffjbeq=" + SECRET):
        with tempfile.TemporaryDirectory() as td:
            out = build_reader_chart_page(
                {"symbol": "XAUUSD", "tf": "M15",
                 "title": label, "note": label, "bars": bars,
                 "reader": None, "fib": [], "trendlines": [],
                 "levels": [], "rsi": [], "markers": []},
                path=Path(td) / "p.html")
            page = out.read_text()
        assert SECRET not in page, label
        assert label not in page, label
        page = build_chart_page({
            "style": "classic",
            "header": {"instrument": "XAUUSD", "title": label,
                       "playbook": label, "score": label,
                       "timestamp": ""},
            "bars": bars, "ledger": [label]})
        assert SECRET not in page, label
        assert label not in page, label
    # Honest analysis words stay.
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD",
                   "title": "session range, long bias",
                   "timestamp": ""},
        "bars": bars, "ledger": ["take-profit planned"]})
    assert "session range" in page and "long bias" in page


def test_reader_evidence_revoked_synonyms_and_future_asof():
    from goldenswing.charts.reader_page import _clean_reader
    reader = {
        "available": True, "verdict_line": "All agree long",
        "confluence_line": "", "entry_line": "",
        "validity_line": "valid now", "as_of": "",
        "rows": [{"tf": "M15", "state": "agree",
                  "bias_word": "long", "phase": "trend",
                  "poc": 4300, "ote_band": None,
                  "reaction": "", "bars_count": 10}]}
    for verdict in ("evidence stale", "evidence archived",
                    "reader disabled", "read suspended",
                    "evidence demoted", "evidence retired",
                    "not current", "no longer valid",
                    "unverified read", "provisional read"):
        clean = _clean_reader(dict(reader, verdict_line=verdict))
        assert clean["available"] is False, verdict
    clean = _clean_reader(dict(reader, as_of="2999-01-01"))
    assert clean["available"] is False
    clean = _clean_reader(reader)
    assert clean["available"] is True
    assert "All agree" in clean["verdict_line"]


def test_reader_divergent_synonym_level_twins_absent():
    from goldenswing.charts.reader_page import (
        build_reader_chart_page,
    )
    now = int(time.time()) // 900 * 900
    bars = _bars(now)
    for labels in (("entry", "entries"),
                   ("entry", "entry_price"),
                   ("entry", "ENTRY."),
                   ("stop", "stop_loss"),
                   ("target 1", "target1"),
                   ("target 1", "tp1")):
        with tempfile.TemporaryDirectory() as td:
            out = build_reader_chart_page(
                {"symbol": "XAUUSD", "tf": "M15", "title": "t",
                 "note": "", "bars": bars, "reader": None,
                 "fib": [], "trendlines": [],
                 "levels": [
                     {"price": 4300, "label": labels[0],
                      "color": "#26a69a"},
                     {"price": 4400, "label": labels[1],
                      "color": "#26a69a"}],
                 "rsi": [], "markers": []},
                path=Path(td) / "p.html")
            page = out.read_text()
        # Price form, not bare digits (battery80): epoch bar
        # times now contain the substring "4400", so the
        # bare check false-fired on honest pages.  Neither
        # divergent twin draws.
        assert '"price":4400' not in page, labels
        assert '"price":4300.0,"label"' not in page, labels
    # One honest entry level still draws.
    with tempfile.TemporaryDirectory() as td:
        out = build_reader_chart_page(
            {"symbol": "XAUUSD", "tf": "M15", "title": "t",
             "note": "", "bars": bars, "reader": None,
             "fib": [], "trendlines": [],
             "levels": [{"price": 4300, "label": "entry",
                         "color": "#26a69a"}],
             "rsi": [], "markers": []},
            path=Path(td) / "p.html")
        assert '"price":4300.0,"label":"entry"' \
            in out.read_text()


def test_study_fresh_stamp_off_drawn_bars_and_ledger_truncation():
    from goldenswing.charts.study_page import build_chart_page
    now = int(time.time()) // 900 * 900
    old = _bars(now, age=86400 * 30)
    stamp = datetime.datetime.fromtimestamp(
        now, datetime.timezone.utc).isoformat()
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD", "title": "t",
                   "timestamp": stamp},
        "bars": old, "ledger": []})
    assert stamp not in page and stamp[:10] not in page
    # Honest stamp naming the drawn last bar stays.
    stamp = datetime.datetime.fromtimestamp(
        old[-1]["time"], datetime.timezone.utc).isoformat()
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD", "title": "t",
                   "timestamp": stamp},
        "bars": old, "ledger": []})
    assert stamp[:10] in page
    # Dissent past the ledger cap is named, never silently
    # dropped beside the agree head.
    ledger = [f"line {i} agree" for i in range(50)] + [
        "DOES NOT REPRODUCE — evidence revoked"]
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD", "title": "t",
                   "timestamp": ""},
        "bars": _bars(now), "ledger": ledger})
    assert "not shown" in page and "dissent" in page


def test_study_bento_verdict_claim_secret_synonyms():
    from goldenswing.charts.study_page import (
        build_bento_model,
        build_bento_page,
        mt5_verdict_lines,
    )
    for tick in ("ENTER NOW", "buy-now", "live signal",
                 "recovery_phrase=" + SECRET,
                 "cnffjbeq=" + SECRET):
        model = build_bento_model(
            {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
            kind="desk", ticker_text=tick)
        assert model.get("ticker_text") is None, tick
        page = build_bento_page(model)
        assert tick not in page and SECRET not in page, tick
    lines = mt5_verdict_lines(
        direction=1, instrument="XAUUSD",
        playbook="recovery_phrase=" + SECRET,
        shown_score="Score 72",
        verdict={"amd_phase": "enter_now",
                 "qm": {"status": "live_signal"},
                 "volume": {"volume_ratio": 1.2}},
        bias_d1=1, bias_h4=1, trigger="enter_now",
        clock="M15", entry=4300, stop=4290, broker_stop=4290,
        fill_price=None, targets=[4320])
    joined = "\n".join(lines)
    assert SECRET not in joined
    assert "enter_now" not in joined
    assert "live_signal" not in joined
    # Forged bento page: all-wins book cannot lose money.
    page = build_bento_page({
        "kind": "desk", "pnl": -100, "trades": 10, "wins": 10,
        "losses": 0, "drawdown": 0.0, "halted": False})
    assert "-100.00" not in page


def test_reader_study_foreign_name_gold_bars_absent():
    from goldenswing.charts.reader_page import (
        build_reader_chart_page,
    )
    from goldenswing.charts.study_page import build_chart_page
    now = int(time.time()) // 900 * 900
    bars = _bars(now)
    for sym in ("NAS100", "US30", "DE40", "GBPJPY"):
        with tempfile.TemporaryDirectory() as td:
            out = build_reader_chart_page(
                {"symbol": sym, "tf": "M15", "title": sym,
                 "note": "", "bars": bars, "reader": None,
                 "fib": [], "trendlines": [], "levels": [],
                 "rsi": [], "markers": []},
                path=Path(td) / "p.html")
            assert "4302" not in out.read_text(), sym
        page = build_chart_page({
            "style": "classic",
            "header": {"instrument": sym, "title": "t",
                       "timestamp": ""},
            "bars": bars, "ledger": []})
        assert "4302" not in page, sym
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD", "title": "t",
                   "timestamp": ""},
        "bars": bars, "ledger": []})
    assert "4302" in page


# --------------------------------------------------------- composed
def test_composed_hostile_adapter_to_pages_and_honest_renders():
    from goldenswing.charts.reader_page import (
        build_reader_chart_page,
    )
    from goldenswing.charts.study_page import build_chart_page
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed
    now = int(time.time()) // 900 * 900

    def candle(t, price=4300, sym="XAUUSD"):
        return NS(symbol=sym, time=t, open=price,
                  high=price * 1.001, low=price * 0.999,
                  close=price, tick_volume=10, spread=20)

    class Hostile:
        def get_candles(self, *a, **k):
            raise RuntimeError("accessToken=" + SECRET)

        def on_tick(self, cb):
            self.cb = cb

    hostile = Hostile()
    feed = WebTerminalFeed(hostile, "XAUUSD")
    hostile.cb(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                  timestamp=now, spread=20,
                  instrumentName="EURUSD"))
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable) as exc:
        feed.bars("M15", 10)
    assert SECRET not in str(exc.value)
    with tempfile.TemporaryDirectory() as td:
        out = build_reader_chart_page(
            {"symbol": "NAS100", "tf": "M15",
             "title": "enter_now recovery_phrase=" + SECRET,
             "note": "", "bars": _bars(now), "reader": {
                 "available": True,
                 "verdict_line": "evidence stale",
                 "confluence_line": "", "entry_line": "",
                 "validity_line": "", "as_of": "2999-01-01",
                 "rows": []},
             "fib": [], "trendlines": [], "levels": [],
             "rsi": [], "markers": []},
            path=Path(td) / "p.html")
        page = out.read_text()
    assert SECRET not in page and "4302" not in page
    assert "evidence stale" not in page
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD",
                   "title": "live_signal", "timestamp": ""},
        "bars": _bars(now, age=86400 * 30),
        "ledger": ["recovery_phrase=" + SECRET]})
    assert SECRET not in page and "live_signal" not in page

    class Honest:
        def get_candles(self, *a, **k):
            return [candle(now - 900), candle(now)]

        def on_tick(self, cb):
            self.cb = cb

    honest = Honest()
    feed = WebTerminalFeed(honest, "XAUUSD")
    honest.cb(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                 timestamp=now, spread=20))
    assert feed.tick()["bid"] == 4300.0
    assert len(feed.bars("M15", 2)) == 2
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD",
                   "title": "session range", "timestamp": ""},
        "bars": _bars(now), "ledger": ["Score 72"]})
    assert "4302" in page and "XAUUSD" in page


def test_caller_frame_cow_readonly_byte_identical():
    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
    )
    from goldenswing.charts.study_page import build_render_model
    frame = _frame()
    before = frame.to_csv(index=True).encode()
    for col in frame.columns:
        frame[col].values.flags.writeable = False
    model = build_reader_chart_model(
        frames={"M15": frame}, reads={}, entry_clock="M15",
        direction=1, entry=4300, stop=4290, targets=[4320],
        symbol="XAUUSD")
    assert len(model["bars"]) == 30
    state = NS(index=29, close=4300, range_high=4310,
               range_low=4290, active_fvgs=[], active_obs=[],
               pools_above=[], pools_below=[],
               recent_swing_highs=[], recent_swing_lows=[],
               features=None, timestamp="2026-12-16")
    model = build_render_model(frame, state, None)
    assert len(model["bars"]) == 30
    assert frame.to_csv(index=True).encode() == before
