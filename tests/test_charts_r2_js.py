"""CHARTS r2: the matplotlib-only chart outputs move to JS canvas.

Payload truth first: the model builders' JSON must carry the
source frame's exact OHLC, markers at their own bars, and the
caller's exact levels — the page can only draw what the model
says. Then the ladder: JS rung stamped when a browser exists,
matplotlib fallback stamped (never silent) when forced/absent.
"""
import struct

import numpy as np
import pandas as pd
import pytest

from goldenswing import charts
from goldenswing.charts import engine, screenshot, study_page, tv_page
from goldenswing.features.engine import FeatureEngine
from goldenswing.golden.detector import GoldenSignal
from goldenswing.reader import MarketReader

HAS_BROWSER = screenshot.find_browser() is not None


def _series(n=420):
    rng = np.random.default_rng(42)
    steps = rng.normal(0.15, 1.0, n).cumsum()
    wave = 6.0 * np.sin(np.arange(n) / 23.0)
    close = 2000.0 + steps + wave
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    high = np.maximum(open_, close) + rng.uniform(0.2, 1.2, n)
    low = np.minimum(open_, close) - rng.uniform(0.2, 1.2, n)
    idx = pd.date_range("2025-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close,
                         "volume": rng.uniform(500, 3000, n)}, index=idx)


@pytest.fixture(scope="module")
def world():
    df = _series()
    states = MarketReader().read(df)
    fsets = FeatureEngine().compute(df, states)
    for s, fs in zip(states, fsets):
        s.features = fs
    st = states[-1]
    sig = GoldenSignal(
        index=st.index, timestamp=st.timestamp, direction=1, score=78.0,
        kind="continuation", factors=["trend-aligned continuation (up)"],
        entry_zone=(st.close - 2.0, st.close), entry_ref=st.close,
        invalidation=st.close - 9.0,
        targets=[st.close + 12.0, st.close + 25.0],
        atr=max(st.atr, 1.0))
    return df, fsets, st, sig


def _dims(png):
    return struct.unpack(">II", png[16:24])


# ---------------------------------------------------------- model truth
def test_render_model_bars_are_the_frames_exact_ohlc(world):
    df, fsets, st, sig = world
    model = study_page.build_render_model(
        df, st, sig, style="classic", features=fsets)
    view = df.iloc[st.index - 119:st.index + 1]
    assert len(model["bars"]) == 120
    for bar, (ts, row) in zip(model["bars"], view.iterrows()):
        assert bar["time"] == int(ts.timestamp())
        assert bar["open"] == float(row["open"])
        assert bar["high"] == float(row["high"])
        assert bar["low"] == float(row["low"])
        assert bar["close"] == float(row["close"])
    # volume rides the same bars, never invented
    assert [v["time"] for v in model["volume"]] == \
        [b["time"] for b in model["bars"]]


def test_render_model_levels_and_entry_marker(world):
    df, _f, st, sig = world
    model = study_page.build_render_model(df, st, sig, style="classic")
    titles = {ln["title"]: ln["price"] for ln in model["lines"]}
    assert titles[f"ENTRY {sig.entry_ref:,.1f}"] == sig.entry_ref
    assert titles[f"STOP {sig.invalidation:,.1f}"] == sig.invalidation
    entry_markers = [m for m in model["markers"]
                     if m["color"] == "#f7b924"]
    assert len(entry_markers) == 1
    # marker sits on the signal bar itself, not a neighbour
    assert entry_markers[0]["time"] == int(df.index[st.index].timestamp())
    lo, hi = model["priceRange"]
    assert lo < sig.invalidation < sig.entry_ref < hi


def test_far_target_becomes_edge_tag_not_axis_stretch(world):
    df, _f, st, sig = world
    sig.targets = [st.close + 12.0, st.close + 900.0]
    model = study_page.build_render_model(df, st, sig, style="classic")
    _lo, hi = model["priceRange"]
    assert hi < st.close + 900.0
    assert any("T2" in t["text"] and t["edge"] == "top"
               for t in model["edgeTags"])


def test_heikin_ashi_model_matches_engine_math(world):
    df, _f, st, sig = world
    model = study_page.build_render_model(
        df, st, sig, style="heikin_ashi")
    view = df.iloc[st.index - 119:st.index + 1]
    ha = charts.heikin_ashi(view)
    for bar, (_ts, row) in zip(model["bars"], ha.iterrows()):
        assert bar["close"] == pytest.approx(float(row["close"]))
        assert bar["open"] == pytest.approx(float(row["open"]))


def test_line_and_blueprint_model_shapes(world):
    df, _f, st, sig = world
    line = study_page.build_render_model(df, st, sig, style="line")
    assert line["seriesType"] == "area"
    bp = study_page.build_render_model(df, st, sig, style="blueprint")
    assert bp["dark"] is True
    assert "rgba" in bp["candleColors"]["up"]
    signal = study_page.build_render_model(df, st, sig, style="signal")
    assert (signal["width"], signal["height"]) == (1200, 1500)
    assert signal["volume"] is None
    assert len(signal["bars"]) == 64


def test_mt5_study_models_panels_levels_qm_and_unavailable(world):
    df, _f, st, _sig = world
    touch_ts = df.index[-3]
    models = study_page.build_mt5_study_models(
        df, zone={"top": st.close + 5, "bottom": st.close - 5,
                  "kind": "OB"},
        entry=st.close, stop=st.close - 9,
        targets=[st.close + 12], direction=1,
        verdict={"bias_d1": 1, "bias_h4": -1, "trigger": "BOS",
                 "entry_clock": "M15"},
        playbook="qm_m5", decision_score=78.0,
        h4=None, entry_frame=df, style="blueprint",
        qm_pattern={"head": st.close + 8, "neckline": st.close + 2,
                    "level": st.close - 1, "touch_ts": touch_ts})
    assert len(models) == 3
    # missing H4 frame: labeled unavailable, no invented bars
    assert models[0]["bars"] == []
    assert "unavailable" in models[0]["unavailable"]
    # shared trade levels identical on the drawn panels
    for model in models[1:]:
        prices = {ln["title"]: ln["price"] for ln in model["lines"]}
        assert prices[f"ENTRY {st.close:,.1f}"] == st.close
        assert (model["width"], model["height"]) == (1600, 560)
        assert model["dark"] is True
    # bars are the frame's own tail
    assert models[1]["bars"][-1]["close"] == float(df["close"].iloc[-1])
    # QM geometry + touch marker at its own bar, entry panel only
    qm = [ln for ln in models[2]["lines"] if "QM" in ln["title"]]
    assert len(qm) == 3
    touch = [m for m in models[2]["markers"] if m["text"] == "QM TOUCH"]
    assert touch and touch[0]["time"] == int(touch_ts.timestamp())
    # verdict ledger rides exactly one panel
    assert sum(1 for m in models if m["ledger"]) == 1


# --------------------------------------------------------------- bento
_STATS = {"day": "2026-12-11", "pnl": 123.45, "r_net": 1.2,
          "trades": 3, "wins": 2, "losses": 1, "win_rate": 67,
          "open_positions": 1, "equity": 10000.0,
          "balance": 9900.0, "currency": "USD",
          "drawdown_pct": 0.02, "drawdown_limit": 0.15,
          "halted": False, "halt_reason": ""}


def test_bento_model_strings_and_honesty():
    model = study_page.build_bento_model(_STATS, kind="desk")
    assert model["pnl_text"] == "+123.45"
    assert model["pnl_sub"] == "USD · +1.20R · 3 closed · 2W / 1L"
    assert model["win_rate_text"] == "67%"
    assert model["equity_text"] == "10,000.00"
    assert model["equity_sub"] == "bal 9,900.00 USD"
    assert model["drawdown_state"] == "13.0% of room"
    page = study_page.build_bento_page(model)
    for text in ("+123.45", "67%", "10,000.00",
                 "Powered by Peacethefirst", "GOLDENSWING"):
        assert text in page
    # unread values stay a dash + reason, never a fabricated zero
    empty = {**_STATS, "pnl": 0.0, "trades": 0, "wins": 0,
             "losses": 0, "win_rate": None, "equity": None,
             "balance": None, "drawdown_pct": None,
             "open_positions": None}
    m2 = study_page.build_bento_model(empty, kind="recap")
    assert m2["win_rate_text"] is None
    assert m2["equity_text"] is None
    assert m2["open_text"] is None
    assert "no day-start balance" in m2["drawdown_unavailable"]
    page2 = study_page.build_bento_page(m2)
    assert "no closed trades this day" in page2
    assert "account read n/a" in page2


def test_bento_target_and_ticker_strips():
    stats = {**_STATS, "monthly_target": 1000.0,
             "month_pnl": 250.0, "month_pct": 25.0,
             "month_label": "December"}
    model = study_page.build_bento_model(
        stats, kind="desk", ticker_text="XAUUSD 3,702.70 · London")
    assert model["target"]["label"] == "MONTH TARGET — DECEMBER"
    assert model["target"]["pct_text"] == "+25%"
    assert model["target"]["amount_text"] == "+250.00 of 1,000.00 USD"
    assert "XAUUSD 3,702.70" in study_page.build_bento_page(model)


# -------------------------------------------------------------- ladder
def test_forced_matplotlib_fallback_is_stamped(world, monkeypatch):
    monkeypatch.setenv("GS_CHART_RENDERER", "matplotlib")
    df, _f, st, sig = world
    png = charts.render(df, st, sig, style="signal")
    assert _dims(png) == (1200, 1500)
    assert screenshot.read_png_text(png)["Renderer"] == \
        "matplotlib-fallback"
    assert engine.last_render_rung() == "matplotlib-fallback"
    desk = charts.render_desk_card(_STATS)
    assert _dims(desk) == (1200, 627)
    assert screenshot.read_png_text(desk)["Renderer"] == \
        "matplotlib-fallback"
    trio = engine.render_mt5_signal(
        df, zone=None, entry=st.close, stop=st.close - 9,
        direction=1, h4=df, entry_frame=df)
    assert len(trio) == 3
    assert all(screenshot.read_png_text(p)["Renderer"]
               == "matplotlib-fallback" for p in trio)


@pytest.mark.skipif(not HAS_BROWSER, reason="no browser rung here")
def test_js_rung_renders_and_stamps(world, monkeypatch):
    monkeypatch.delenv("GS_CHART_RENDERER", raising=False)
    df, _f, st, sig = world
    png = charts.render(df, st, sig, style="classic")
    assert _dims(png) == (1600, 1000)
    renderer = screenshot.read_png_text(png)["Renderer"]
    assert renderer.startswith("lightweight-charts-5.0.8+")
    desk = charts.render_desk_card(_STATS)
    assert _dims(desk) == (1200, 627)
    assert screenshot.read_png_text(desk)["Renderer"].startswith(
        "lightweight-charts-")


def test_unknown_style_still_rejected(world):
    df, _f, st, sig = world
    with pytest.raises(ValueError):
        charts.render(df, st, sig, style="watercolor")
    with pytest.raises(ValueError):
        engine.render_mt5_signal(df, zone=None, entry=1.0, stop=0.5,
                                 style="watercolor")


def test_gschart_builder_supports_study_styles():
    js = tv_page.CHART_BUILDER_JS
    assert "seriesType" in js and "AreaSeries" in js
    assert "candleColors" in js and "rightOffset" in js


def test_gs_core_dashboard_has_axes_and_crosshair():
    from pathlib import Path
    html = (Path(__file__).parent.parent / "gs-core" / "src"
            / "dashboard.html").read_text(encoding="utf-8")
    for token in ("niceStep", "crosshair", "OHLC", "de-collide",
                  "last-price chip", "mousemove"):
        assert token in html
