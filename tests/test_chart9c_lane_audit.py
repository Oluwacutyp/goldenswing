"""Charts round9 slice C: pages/intelligence degenerate audit.

New shapes after round8: soft-hyphen-split and two-token
(Authorization/Cookie) secrets, provider-token shapes, score/GOLDEN
dressing in free text, separator-spelled instruments escaping the
scale family, BTC/JPY-scale bars as gold, direct page models
bypassing the builder seams (foreign scale, aliased clock, future
bars, wrong-side/FLAT plans, far reader POC), conflicting
trendlines/markers/swings, and the reader JS sanitizer trusting
future/far/secret-labelled models.
"""
import json
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

NOW = datetime.now(timezone.utc)
LEAK = "LEAKME12345"
ROOT = Path(__file__).resolve().parents[1]


def _frame(n=60, freq="1h", base=3700.0, start=None):
    if start is None:
        start = (NOW - timedelta(hours=n + 2)).replace(
            minute=0, second=0, microsecond=0)
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    step = 0.001 if base < 10 else 1.0
    pad = 0.001 if base < 10 else 5.0
    close = [base + i * step for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + pad for c in close],
         "low": [c - pad for c in close], "close": close,
         "volume": [10.0] * n}, index=idx)


def _bars(base=3700.0, n=60, step=3600, end=None):
    end = end or int(time.time()) - 3600
    return [{"time": end - (n - 1 - i) * step, "open": base,
             "high": base + 5, "low": base - 5, "close": base,
             "volume": 1} for i in range(n)]


# --- two-token / provider / soft-hyphen secrets -------------------
def test_scrub_two_token_provider_and_soft_hyphen_secrets():
    from goldenswing.charts import reader_page, study_page, tv_page
    from goldenswing.intelligence.charts import _esc
    from goldenswing.live.chart_read import ChartRead
    junk = [
        f"Authorization: Basic {LEAK}", f"Authorization Basic {LEAK}",
        f"Cookie: session={LEAK}", f"Set-Cookie: sid={LEAK}",
        f"my token is {LEAK}", f"the secret: {LEAK}",
        f"ghp_{LEAK}", f"github_pat_{LEAK}", f"sk-{LEAK}",
        f"sk-ant-{LEAK}", f"xoxb-{LEAK}", f"123456789:AA{LEAK}xyz",
        f"pin={LEAK}", f"seed phrase {LEAK}",
        f"pass\u00adword={LEAK}", f"tok\u00aden={LEAK}",
        "GOLDEN score 9999", "score: 150", "Score 100.5",
    ]
    for s in junk:
        for out in (reader_page._text(s), tv_page._text_cap(s),
                    study_page._text(s), tv_page._clean_ledger([s])[0],
                    ChartRead(tf="H1", bias_detail=s).bias_detail,
                    _esc(s)):
            assert LEAK not in out, (s, out)
            assert "9999" not in out and "150" not in out, (s, out)
            assert "GOLDEN" not in out.upper(), (s, out)
    # Honest score / identifiers still render.
    assert "79" in tv_page._text_cap("Score 79 hot_scalp")
    assert "live_scalp" in reader_page._text("live_scalp H1")


def test_terminal_sec_scrubs_same_shapes():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page(instrument="XAUUSD")
    m = re.search(r"function sec\(x\)\{.*?\}\n", page)
    assert m, "sec() not found"
    script = m.group(0) + (
        "const junk=['Authorization: Basic %s','Cookie: session=%s',"
        "'token is %s','ghp_%s','sk-%s','pin=%s','seed phrase %s'];"
        "console.log(junk.map(sec).join('|'));"
        % ((LEAK,) * 7))
    out = subprocess.run(["node", "-e", script], capture_output=True, check=False,
                         text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert LEAK not in out.stdout, out.stdout


# --- separator instruments + tightened scale families -------------
def test_separator_symbol_and_foreign_scale_bars_absent():
    from goldenswing.charts.reader_page import build_reader_chart_model
    for sym, base in (("XAU/USD", 1.08), ("EUR/USD", 3700.0),
                      ("XAU-USD", 1.08), ("XAUUSD", 67000.0),
                      ("XAUUSD", 155.0), ("XAGUSD", 3700.0)):
        m = build_reader_chart_model(
            frames={"H1": _frame(base=base)}, reads={},
            entry_clock="H1", symbol=sym)
        assert m["bars"] == [], (sym, base)
    honest = build_reader_chart_model(
        frames={"H1": _frame()}, reads={}, entry_clock="H1",
        symbol="XAU/USD")
    assert len(honest["bars"]) == 60
    assert honest["symbol"] == "XAUUSD"


# --- reader direct page: far POC / conflicting overlays -----------
def test_reader_page_far_poc_and_conflicting_overlays(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    bars = _bars()
    t0 = bars[0]["time"]
    model = {
        "symbol": "XAUUSD", "tf": "H1", "title": "XAUUSD H1",
        "bars": bars,
        "reader": {"available": True, "verdict_line": "bias long",
                   "rows": [{"tf": "H1", "state": "agree",
                             "bias_word": "long", "phase": "trend",
                             "poc": 1.08, "ote_band": [1.0, 2.0],
                             "reaction": "ok", "bars_count": 60}]},
        "levels": [{"price": 3700, "label": "entry"}],
        "fib": [{"frac": 0.382, "price": 3800},
                {"frac": 0.5, "price": 3700},
                {"frac": 0.618, "price": 3900}],
        "trendlines": [
            {"p1": {"time": t0, "price": 3600},
             "p2": {"time": t0 + 3600, "price": 3610},
             "label": "H1 support"},
            {"p1": {"time": t0, "price": 3800},
             "p2": {"time": t0 + 3600, "price": 3790},
             "label": "H1 support"}],
        "rsi": [], "markers": [
            {"time": t0, "position": "belowBar", "shape": "arrowUp",
             "text": "entry"},
            {"time": t0, "position": "aboveBar", "shape": "arrowDown",
             "text": "entry"}]}
    out = build_reader_chart_page(model, path=tmp_path / "r.html")
    page = Path(out).read_text()
    assert '"poc":1.08' not in page and '"ote_band":[1.0,2.0]' not in page
    # Non-monotonic fib ladder and conflicting twin trendline/marker:
    # at most one of each conflicting pair survives.
    assert page.count('"frac":') <= 2, page[page.find('"fib"'):]
    assert page.count("H1 support") <= 1
    assert page.count('"text":"entry"') <= 1


# --- tv direct role page bypass -----------------------------------
def test_tv_role_page_direct_foreign_alias_future_flat():
    from goldenswing.charts.tv_page import role_page
    cfg = {"bars": _bars(), "header": {"role": "A", "arrow": "▲ LONG",
                                       "fresh": ""},
           "lines": [{"price": 3700, "title": "entry"},
                     {"price": 3800, "title": "stop"},
                     {"price": 3600, "title": "target"}],
           "ledger": []}
    page = role_page(cfg, instrument="EURUSD", playbook="hot_scalp",
                     score_line="Score 79", tf_label="H1")
    assert "chart-cfg" not in page or '"close": 3700.0' not in page
    page = role_page(cfg, instrument="XAUUSD", playbook="hot_scalp",
                     score_line="Score 79", tf_label="M1")
    assert "chart-cfg" not in page or '"close": 3700.0' not in page
    future = {"bars": _bars(end=int(time.time()) + 47 * 3600),
              "header": {"role": "A", "arrow": "FLAT", "fresh": ""},
              "lines": [{"price": 3700, "title": "entry"},
                        {"price": 3690, "title": "stop"}],
              "ledger": []}
    page = role_page(future, instrument="XAUUSD", playbook="x",
                     score_line="", tf_label="H1")
    assert str(int(time.time()) + 47 * 3600) not in page
    assert '"title": "stop"' not in page  # FLAT draws no plan
    honest = role_page(
        {"bars": _bars(), "header": {"role": "A", "arrow": "▲ LONG",
                                     "fresh": ""},
         "lines": [{"price": 3700, "title": "entry"},
                   {"price": 3690, "title": "stop"},
                   {"price": 3720, "title": "target"}],
         "ledger": []},
        instrument="XAUUSD", playbook="hot_scalp",
        score_line="Score 79", tf_label="H1")
    assert '"close": 3700.0' in honest and '"title": "stop"' in honest


# --- study direct page bypass --------------------------------------
def test_study_page_direct_foreign_wrong_side_score_rounding():
    from goldenswing.charts.study_page import build_chart_page
    page = build_chart_page({
        "style": "signal", "bars": _bars(), "ledger": [],
        "header": {"direction": 1, "instrument": "EURUSD",
                   "timeframe": "M1", "is_golden": True,
                   "score_value": 59.6, "entry": 3700, "stop": 3800,
                   "targets": [3600, f"token={LEAK}"],
                   "zone": [9999, 1], "atr": 0.001,
                   "kind": "hot_scalp", "timestamp": ""}})
    assert LEAK not in page
    assert "score 60" not in page and "59.6" in page
    assert "GOLDEN" not in page
    assert "3,800" not in page and "T1 3,600" not in page
    assert "9,999" not in page
    assert '"close": 3700.0' not in page  # gold bars under EURUSD
    classic = build_chart_page({
        "style": "classic", "bars": _bars(), "ledger": [],
        "header": {"instrument": "XAUUSD", "timeframe": "M1",
                   "playbook": "GOLDEN", "score": "Score 9999",
                   "title": "M1 panel"}})
    assert "Score 9999" not in classic and "GOLDEN" not in classic
    assert '"close": 3700.0' not in classic  # hourly bars as M1
    honest = build_chart_page({
        "style": "signal", "bars": _bars(), "ledger": [],
        "header": {"direction": 1, "instrument": "XAUUSD",
                   "timeframe": "H1", "is_golden": True,
                   "score_value": 85, "entry": 3700, "stop": 3690,
                   "targets": [3720], "zone": [3695, 3705],
                   "atr": 10, "kind": "hot_scalp", "timestamp": ""}})
    assert "GOLDEN" in honest and "score 85" in honest
    assert '"close": 3700.0' in honest


# --- chart_read far trendline/fib vs swing anchor ------------------
def test_chart_read_far_trendline_and_fib_range():
    from goldenswing.live.chart_read import ChartRead
    read = ChartRead(
        tf="H1", bias=1, phase="trend",
        swings_high=[(3, 3710.0), (5, 3720.0)],
        swings_low=[(2, 3680.0), (4, 3690.0)],
        trendline_high=((1, 9999.0), (4, 9998.0)),
        trendline_low=((1, 3600.0), (4, 3610.0)),
        fib_range=(9999.0, 1.0), fib_levels=[(0.5, 5000.0)],
        ote_band=(4000.0, 3000.0), bars_count=40)
    out = read.to_dict()
    assert out["trendline_high"] is None
    assert out["fib_range"] is None and out["fib_levels"] == []
    assert out["ote_band"] is None
    honest = ChartRead(
        tf="H1", bias=1, phase="trend",
        swings_high=[(3, 3710.0), (5, 3720.0)],
        swings_low=[(2, 3680.0), (4, 3690.0)],
        trendline_high=((3, 3710.0), (5, 3720.0)),
        fib_range=(3720.0, 3680.0), fib_levels=[(0.5, 3700.0)],
        ote_band=(3695.0, 3689.0), bars_count=40)
    assert honest.to_dict()["fib_range"] == [3720.0, 3680.0]


# --- intelligence: future as_of / fabricated swing -----------------
def test_intelligence_future_spec_and_fabricated_swing():
    import pytest

    from goldenswing.intelligence.charts import ChartSpec, Overlay
    now = pd.Timestamp.now(tz="UTC").floor("h")
    candles = [{"ts": (now - pd.Timedelta(hours=60 - i)).isoformat(),
                "open": 3700.0, "high": 3705.0, "low": 3695.0,
                "close": 3700.0, "volume": 1.0} for i in range(60)]
    spec = ChartSpec(timeframe="H1", as_of=now, candles=candles,
                     title="XAUUSD H1")
    assert spec.candles
    future_asof = now + pd.Timedelta(days=30)
    future_candles = [
        {**c, "ts": (future_asof - pd.Timedelta(hours=60 - i)).isoformat()}
        for i, c in enumerate(candles)]
    with pytest.raises(ValueError):
        ChartSpec(timeframe="H1", as_of=future_asof,
                  candles=future_candles, title="XAUUSD H1")
    swing_ts = now - pd.Timedelta(hours=30, minutes=30)
    with pytest.raises(ValueError):
        ChartSpec(timeframe="H1", as_of=now, candles=candles,
                  overlays=[Overlay(kind="swing_high",
                                    timestamp=swing_ts, price=3705.0,
                                    label="swing", source="reader")],
                  title="XAUUSD H1")
    bar_ts = now - pd.Timedelta(hours=30)
    with pytest.raises(ValueError):
        ChartSpec(timeframe="H1", as_of=now, candles=candles,
                  overlays=[
                      Overlay(kind="swing_high", timestamp=bar_ts,
                              price=3705.0, label="a", source="r"),
                      Overlay(kind="swing_high", timestamp=bar_ts,
                              price=3699.0, label="b", source="r")],
                  title="XAUUSD H1")


# --- reader JS sanitizer -------------------------------------------
def test_reader_js_sanitizer_future_far_secret_alias():
    js = (ROOT / "goldenswing/charts/reader_chart.js").read_text()
    ts = (ROOT / "goldenswing/charts/reader_chart.ts").read_text()
    now = int(time.time())
    bars = _bars(end=now - 3600)
    model = {"symbol": "EURUSD", "tf": "M1", "title": f"token={LEAK}",
             "note": "TAKE NOW", "bars": bars,
             "fib": [{"frac": 0.5, "price": 1.08}],
             "levels": [{"price": 99999, "label": f"token={LEAK}",
                         "color": "#fff"}],
             "trendlines": [], "rsi": [], "markers": []}
    future = {"symbol": "XAUUSD", "tf": "H1", "title": "x", "note": "",
              "bars": _bars(end=now + 47 * 3600), "fib": [],
              "levels": [], "trendlines": [], "rsi": [], "markers": []}
    honest = {"symbol": "XAUUSD", "tf": "H1", "title": "XAUUSD H1",
              "note": "swing", "bars": bars,
              "fib": [{"frac": 0.5, "price": 3700}],
              "levels": [{"price": 3690, "label": "stop",
                          "color": "#f00"}],
              "trendlines": [], "rsi": [], "markers": []}
    script = (
        "global.window={};\n" + js + "\n"
        f"const models={json.dumps([model, future, honest])};\n"
        "console.log(JSON.stringify(models.map(sanitizeReaderModel)));")
    out = subprocess.run(["node", "-e", script], capture_output=True, check=False,
                         text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    forged, fut, ok = json.loads(out.stdout)
    assert LEAK not in json.dumps(forged)
    assert "TAKE" not in json.dumps(forged).upper()
    assert forged["bars"] == [] or forged["fib"] == []
    assert forged["levels"] == []
    assert all(b["time"] <= now + 120 for b in fut["bars"])
    assert len(ok["bars"]) == 60 and ok["levels"]
    # TS source carries the same guards (no drifting copy).
    for needle in ("120", "sanitizeReaderModel"):
        assert needle in ts


# --- composed hostile -> secret-free, honest renders ---------------
def test_composed_hostile_pages_secret_free_honest_renders(tmp_path):
    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
        build_reader_chart_page,
    )
    hostile = build_reader_chart_model(
        frames={"M1": _frame(freq="1h", base=1.08)}, reads={},
        entry_clock="M1", symbol="XAU/USD", direction=1,
        entry=3700, stop=3690, targets=[3720],
        playbook=f"GOLDEN token={LEAK}", alert_id="Score 9999",
        confluence_note=f"Authorization: Basic {LEAK} TAKE NOW")
    assert hostile["bars"] == [] and hostile["levels"] == []
    out = build_reader_chart_page(hostile, path=tmp_path / "h.html")
    page = Path(out).read_text()
    assert LEAK not in page and "Score 9999" not in page
    honest = build_reader_chart_model(
        frames={"H1": _frame()}, reads={}, entry_clock="H1",
        symbol="XAUUSD", direction=1, entry=3755, stop=3745,
        targets=[3775], playbook="hot_scalp")
    assert len(honest["bars"]) == 60 and honest["levels"]
