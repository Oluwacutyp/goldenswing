"""Web3 slice C audit: charts/intel, chart_read, desk bundle,
webterminal adapter, reader_chart JS/TS must fail closed on
stale/fabricated/corrupt input — never draw, serve, or pack it."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.feed.mt5 import MT5Unavailable
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    candles_to_frame,
    tick_to_dict,
)
from goldenswing.intelligence.charts import (
    ChartSpec,
    Overlay,
    build_chart_spec,
    copy_library,
    library_path,
    render_bundle_page,
    render_chart_html,
    visual_qa,
)
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.timeframe import TimeframeState
from goldenswing.live.chart_read import ChartRead, poc_window_bars, read_chart

AS_OF = pd.Timestamp("2026-12-01 05:00", tz="UTC")
TS0 = pd.Timestamp("2026-12-01", tz="UTC")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c6360000200000500017a5eab3f0000000049454e44ae426082")


def frame(n=60, start="2026-12-01", freq="5min", base=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + np.arange(n) * 0.5
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c + 0.2, "volume": 10.0}, index=idx)


def state(tf="M5", quality="ok", swings=(), levels=()):
    return TimeframeState(
        symbol="XAUUSD", timeframe=tf, as_of=AS_OF, last_close_ts=TS0,
        last_close=4000.0, structure="range", regime="range", atr=1.0,
        swings=swings, levels=levels, n_bars=60, data_quality=quality,
        source="t", provenance="t")


def candle(ts=TS0, **kw):
    base = {"ts": ts if isinstance(ts, str) else ts.isoformat(),
            "open": 4000.0, "high": 4001.0,
            "low": 3999.0, "close": 4000.2, "volume": 10.0}
    base.update(kw)
    return base


def ov(kind="entry", **kw):
    base = {"kind": kind, "timestamp": TS0, "price": 4000.5,
            "label": "e", "source": "s", "price_end": None}
    base.update(kw)
    return SimpleNamespace(**base)


def qa(overlays, candles=None, fr=None, setup=None, tf="M5",
       spec_tf=None, spec_as_of=None):
    spec = SimpleNamespace(
        candles=[candle()] if candles is None else candles,
        overlays=overlays, timeframe=tf if spec_tf is None else spec_tf)
    if spec_as_of is not None:
        spec.as_of = spec_as_of
    return visual_qa(SimpleNamespace(
        as_of=AS_OF, setup=setup, charts={tf: spec},
        frames={tf: frame() if fr is None else fr}))


# ---------------------------------------------------------- charts.py
def test_stale_spec_flagged_in_title_and_dict():
    old = frame(start="2026-11-01")
    spec = build_chart_spec("XAUUSD", "M5", AS_OF, old, state())
    assert spec.stale is True
    assert "STALE" in spec.title
    assert spec.as_dict()["stale"] is True
    fresh = build_chart_spec("XAUUSD", "M5", AS_OF, frame(), state())
    assert fresh.stale is False and "STALE" not in fresh.title
    # A stale/missing state read flags the spec even on fresh bars.
    flagged = build_chart_spec("XAUUSD", "M5", AS_OF, frame(),
                               state(quality="stale"))
    assert flagged.stale is True and "STALE" in flagged.title
    # Mutating candles old after construction cannot unflag it.
    fresh.candles = [candle(TS0 - pd.Timedelta(days=30))]
    assert fresh.as_dict()["stale"] is True
    assert "STALE" in fresh.as_dict()["title"]


def test_unsorted_ancient_misaligned_candles_rejected_and_qa_fails():
    c1, c2 = candle(TS0), candle(TS0 + pd.Timedelta(minutes=5))
    with pytest.raises(ValueError):
        ChartSpec(timeframe="M5", as_of=AS_OF, candles=[c2, c1])
    assert not qa([], candles=[c2, c1]).passed
    ancient = candle(pd.Timestamp("1999-12-31", tz="UTC"))
    with pytest.raises(ValueError):
        ChartSpec(timeframe="M5", as_of=AS_OF, candles=[ancient])
    assert not qa([], candles=[ancient]).passed
    misaligned = candle(TS0 + pd.Timedelta(minutes=3))
    with pytest.raises(ValueError):
        ChartSpec(timeframe="M5", as_of=AS_OF, candles=[misaligned])
    assert not qa([], candles=[misaligned]).passed
    # Non-ISO / relative candle clocks are fabricated, never parsed.
    for junk in ("Dec 1 2026 UTC", "2026-12-01", "now"):
        with pytest.raises(ValueError):
            ChartSpec(timeframe="M5", as_of=AS_OF,
                      candles=[candle(ts=junk)])


def test_copy_library_planted_and_symlink_refused(tmp_path):
    dest = tmp_path / "lightweight-charts.standalone.production.js"
    dest.write_text("evil()", encoding="utf-8")
    with pytest.raises(ValueError):
        copy_library(tmp_path)
    assert dest.read_text() == "evil()"  # refused, not silently kept/used
    dest.unlink()
    victim = tmp_path / "victim.js"
    victim.write_text("keep", encoding="utf-8")
    dest.symlink_to(victim)
    with pytest.raises(ValueError):
        copy_library(tmp_path)
    assert victim.read_text() == "keep" and dest.is_symlink()
    dest.unlink()
    out = copy_library(tmp_path)
    assert hashlib.sha256(out.read_bytes()).hexdigest() == \
        hashlib.sha256(library_path().read_bytes()).hexdigest()
    assert copy_library(tmp_path) == out  # verified copy is idempotent
    with pytest.raises(ValueError):
        copy_library(_make_file(tmp_path))


def _make_file(tmp_path):
    p = tmp_path / "a-file"
    p.write_text("x")
    return p


def test_render_standalone_copies_library_named_errors(tmp_path):
    spec = build_chart_spec("XAUUSD", "M5", AS_OF, frame(), state())
    page = tmp_path / "nested" / "deep" / "c.html"
    render_chart_html(spec, str(page), symbol="XAUUSD")
    lib = page.parent / "lightweight-charts.standalone.production.js"
    assert lib.exists()
    assert hashlib.sha256(lib.read_bytes()).hexdigest() == \
        hashlib.sha256(library_path().read_bytes()).hexdigest()
    with pytest.raises(ValueError):
        render_chart_html(spec, str(tmp_path), symbol="XAUUSD")
    victim = tmp_path / "victim.html"
    victim.write_text("keep")
    link = tmp_path / "link.html"
    link.symlink_to(victim)
    with pytest.raises(ValueError):
        render_chart_html(spec, str(link), symbol="XAUUSD")
    assert victim.read_text() == "keep"
    # Planted library beside the page refuses the render.
    planted = tmp_path / "planted"
    planted.mkdir()
    (planted / lib.name).write_text("evil()")
    with pytest.raises(ValueError):
        render_chart_html(spec, str(planted / "c.html"), symbol="XAUUSD")


def test_bundle_tf_mismatch_render_and_qa():
    spec_h1 = ChartSpec(timeframe="H1", as_of=AS_OF, candles=[
        candle(TS0), candle(TS0 + pd.Timedelta(hours=1))])
    bundle = SimpleNamespace(
        symbol="XAUUSD", as_of=AS_OF, feed_snapshot_id="f",
        strategy_version="v", charts={"M5": spec_h1}, setup=None,
        outcome=None, thesis=None, relationships=None)
    with pytest.raises(ValueError):
        render_bundle_page(bundle, "/tmp/never-written-bundle.html")
    bundle.charts = {"W1": spec_h1}
    with pytest.raises(ValueError):
        render_bundle_page(bundle, "/tmp/never-written-bundle.html")
    assert not qa([], spec_tf="H1").passed
    assert not qa([], spec_as_of=AS_OF - pd.Timedelta(days=1)).passed


def test_qa_fabricated_and_invisible_annotations_fail():
    # visual_qa re-validates the setup record: only an exact
    # Setup validates (a SimpleNamespace lookalike is forged).
    setup = Setup(
        setup_id="s1", playbook="qm_m5", playbook_version="v1",
        direction=1, entry=4000.5, stop=3995.0,
        targets=[4020.0],
        role_map=TimeframeRoleMap(
            "H4", "M5", "M15", "M5", "M5", "M5", "M5", "30-120m"),
        formed_ts=TS0)
    assert qa([ov()], setup=setup).passed
    # Fabricated entry/stop/target/touch vs the setup's own geometry.
    assert not qa([ov(price=4006.0)], setup=setup).passed
    assert not qa([ov(kind="stop", price=3990.0)], setup=setup).passed
    assert not qa([ov(kind="target", price=4019.0)], setup=setup).passed
    assert not qa([ov(kind="touch", price=4006.0)], setup=setup).passed
    assert not qa([ov(kind="touch", timestamp=TS0
                      + pd.Timedelta(minutes=5))], setup=setup).passed
    # Duplicate setup lines are fabricated duplicates.
    assert not qa([ov(), ov()], setup=setup).passed
    # A level matching no real bar high/low is fabricated.
    assert not qa([ov(kind="level", price=4007.123)]).passed
    assert qa([ov(kind="level", price=4001.0)]).passed
    # Annotation/swing markers outside the visible candles are invisible.
    assert qa([ov(kind="annotation", label="note")]).passed
    assert not qa([ov(kind="annotation", label="note",
                      timestamp=TS0 - pd.Timedelta(days=1))]).passed
    fr = frame()
    tail = [{"ts": ts.isoformat(), "open": float(r["open"]),
             "high": float(r["high"]), "low": float(r["low"]),
             "close": float(r["close"]), "volume": 1.0}
            for ts, r in fr.tail(5).iterrows()]
    swing_old = ov(kind="swing_high", timestamp=fr.index[0],
                   price=float(fr["high"].iloc[0]))
    assert not qa([swing_old], candles=tail, fr=fr).passed


def test_annotation_is_rendered_not_invisible(tmp_path):
    spec = build_chart_spec(
        "XAUUSD", "M5", AS_OF, frame(), state(),
        overlays=[Overlay(kind="annotation", timestamp=TS0, price=4005.0,
                          label="thesis note here", source="s")])
    page = tmp_path / "c.html"
    render_chart_html(spec, str(page), symbol="XAUUSD")
    html = page.read_text()
    assert "thesis note here" in html and "'NOTE'" in html


def test_magnitude_label_swing_caps_and_as_dict_extras_stripped():
    with pytest.raises(ValueError):
        Overlay(kind="entry", timestamp=TS0, price=1e9, label="e",
                source="s")
    with pytest.raises(ValueError):
        Overlay(kind="entry", timestamp=TS0, price=4000.0,
                label="x" * 1000, source="s")
    with pytest.raises(ValueError):
        ChartSpec(timeframe="M5", as_of=AS_OF,
                  candles=[candle(volume=1e16)])
    with pytest.raises(ValueError):
        ChartSpec(timeframe="M5", as_of=AS_OF, candles=[candle()],
                  title="x" * 5000)
    spec = ChartSpec(timeframe="M5", as_of=AS_OF,
                     candles=[{**candle(), "evil": {"x": 1}}])
    assert set(spec.as_dict()["candles"][0]) == {
        "ts", "open", "high", "low", "close", "volume"}
    spec.candles[0]["evil"] = "y" * 10000  # mutation past construction
    assert "evil" not in spec.as_dict()["candles"][0]
    # Forged swing flood is capped, never an unbounded overlay list.
    st = state()
    object.__setattr__(st, "swings", [
        {"kind": "high", "price": 4001.0, "ts": TS0}] * 500)
    built = build_chart_spec("XAUUSD", "M5", AS_OF, frame(), st)
    assert len([o for o in built.overlays
                if o.kind == "swing_high"]) <= 32
    assert len(built.overlays) <= 200


# ---------------------------------------------------------- chart_read
def read_frame(n=60, index=None):
    idx = pd.date_range("2026-12-01", periods=n, freq="h", tz="UTC") \
        if index is None else index
    c = 4000.0 + np.cumsum(np.sin(np.arange(n) / 3) * 2 + 0.3)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c + 0.2, "volume": 100.0}, index=idx)


def test_chart_read_frame_dtype_index_clock():
    df = read_frame()
    assert read_chart(df, tf="H1") is not None
    for corrupt in ("string", "bool", "complex", "dup_cols",
                    "vol_nan", "vol_negative", "vol_string",
                    "huge_ratio"):
        f = read_frame()
        if corrupt == "string":
            f["open"] = f["open"].astype(str)
        elif corrupt == "bool":
            f["open"] = True
        elif corrupt == "complex":
            f["open"] = f["open"].astype(complex)
        elif corrupt == "dup_cols":
            f = pd.concat([f, f[["open"]]], axis=1)
        elif corrupt == "vol_nan":
            f["volume"] = np.nan
        elif corrupt == "vol_negative":
            f["volume"] = -1.0
        elif corrupt == "vol_string":
            f["volume"] = "100"
        elif corrupt == "huge_ratio":
            f["high"] = f["low"] * 1000
            f["open"] = f["low"] * 500
            f["close"] = f["low"] * 500
        assert read_chart(f, tf="H1") is None, corrupt
    # Naive clocks stay honestly offset-free, never fabricated
    # as UTC; range clocks are absent, never epoch-guessed.
    naive = read_frame(index=pd.date_range("2026-12-01", periods=60,
                                           freq="h"))
    read = read_chart(naive, tf="H1")
    assert read is not None and read.last_bar_time is not None
    assert "+" not in read.last_bar_time \
        and not read.last_bar_time.endswith("Z")
    ranged = read_frame(index=pd.RangeIndex(60))
    read = read_chart(ranged, tf="H1")
    assert read is not None and read.last_bar_time is None
    # Reversed / duplicated / ancient clocks: no read at all.
    assert read_chart(df.iloc[::-1], tf="H1") is None
    dup = pd.concat([df, df.iloc[[0]]])
    assert read_chart(dup, tf="H1") is None
    ancient = read_frame(index=pd.date_range("1999-01-01", periods=60,
                                             freq="h", tz="UTC"))
    assert read_chart(ancient, tf="H1") is None
    aware = read_chart(df, tf="H1")
    assert aware.last_bar_time.startswith("2026-12-03")
    # Junk timeframe / geometry never measures a reaction.
    assert read_chart(df, tf="W1") is None
    assert read_chart(df, tf="h1") is None
    with pytest.raises(ValueError):
        poc_window_bars("W1")
    wrong_side = read_chart(df, tf="H1", direction=1, level=4000.0,
                            stop=4100.0)
    assert wrong_side.displacement == "absent"
    str_level = read_chart(df, tf="H1", direction=1, level="4000",
                           stop=3900.0)
    assert str_level.displacement == "absent"


def test_chart_read_validation_sanitizes():
    with pytest.raises(ValueError):
        ChartRead(tf="W1")
    read = ChartRead(
        tf="H1", bias=True, poc=float("nan"),
        swings_high=[(2, 4000.0), (1, 3999.0), ("x", 1.0), (3, -5.0)],
        trendline_high=((5, 4000.0), (2, 3990.0)),
        fib_levels=[(0.5, 4000.0), (2.0, 1.0), (0.5, 4001.0)],
        zones=[{"kind": "support", "level": 4000.0, "top": 3990.0,
                "bottom": 4010.0, "index": 1}],
        last_bar_time="2026-12-01T00:00:00", bars_count=10,
        displacement="moon", acceptance_closes="x")
    assert read.bias == 0 and read.poc is None
    assert read.swings_high == [(1, 3999.0), (2, 4000.0)]
    assert read.trendline_high is None
    # reader14c: conflicting duplicate frac (0.5 at 4000 and
    # 4001) poisons the level — neither twin is the fib.
    assert read.fib_levels == []
    assert read.zones == []
    assert read.last_bar_time == "2026-12-01T00:00:00"
    assert read.bars_count == 10 and read.displacement == "absent"
    # charts5 cross-field: a junk bars_count sanitizes to 0,
    # and a 0-bar read cannot carry swings/zones/trendlines
    # at bar indices that do not exist — contradictions clear.
    junk = ChartRead(
        tf="H1", swings_high=[(1, 3999.0), (2, 4000.0)],
        trendline_high=((1, 3999.0), (2, 4000.0)),
        zones=[{"kind": "support", "level": 4000.0, "top": 4010.0,
                "bottom": 3990.0, "index": 1}],
        bars_count=-3)
    assert junk.bars_count == 0
    assert junk.swings_high == [] and junk.zones == []
    assert junk.trendline_high is None
    assert read.acceptance_closes == 0
    read.poc = float("inf")  # mutation past construction
    read.swings_high = [("x", None)]
    d = read.to_dict()
    assert d["poc"] is None and d["swings_high"] == []


# ---------------------------------------------------------- desk bundle
def test_desk_bundle_png_magic_day_sanity_size(tmp_path):
    for bad_png in (b"GIF89a" + b"x" * 32, b"<html>not a png</html>",
                    b"\x89PNX\r\n\x1a\n" + b"x" * 32):
        with pytest.raises(ValueError):
            build_desk_bundle(out_dir=tmp_path, day="2026-12-14",
                              png=bad_png, caption="cap")
    with pytest.raises(ValueError):
        build_desk_bundle(out_dir=tmp_path, day="2026-12-14",
                          png=PNG + b"x" * (21 * 1024 * 1024),
                          caption="cap")
    future = (datetime.now(timezone.utc) + timedelta(days=30)).date()
    for bad_day in ("1999-01-01", "9999-12-31", future.isoformat()):
        with pytest.raises(ValueError):
            build_desk_bundle(out_dir=tmp_path, day=bad_day, png=PNG,
                              caption="cap")
    for bad_caption in ("", "   ", "x" * 20000):
        with pytest.raises(ValueError):
            build_desk_bundle(out_dir=tmp_path, day="2026-12-14",
                              png=PNG, caption=bad_caption)
    path, _family = build_desk_bundle(out_dir=tmp_path, day="2026-12-14",
                                      png=PNG, caption="cap")
    assert path.exists()


# ---------------------------------------------------------- webterminal
def wt_candle(ts, close=4000.0, **kw):
    base = {"time": ts, "open": close - 1, "high": close + 2,
            "low": close - 2, "close": close, "tick_volume": 10,
            "spread": 25}
    base.update(kw)
    return SimpleNamespace(**base)


class WTClient:
    def __init__(self, candles):
        self._candles = candles
        self.cb = None

    def get_candles(self, symbol, tf, count=None, from_ts=None,
                    to_ts=None):
        return list(self._candles)

    def on_tick(self, cb):
        self.cb = cb


def test_webterminal_dup_divergent_and_corrupt_volume_spread():
    now = int(time.time())
    t0 = now - 7200
    frame = candles_to_frame([
        wt_candle(t0, 4000.0), wt_candle(t0, 4600.0),
        wt_candle(t0 + 3600, 4001.0)])
    # Divergent duplicate stamp absent whole (feed6b): neither
    # print is trustworthy, whichever arrived first — keeping
    # the first kept the poison when it arrived first.
    assert frame["close"].tolist() == [4001.0]
    # Non-divergent re-send still supersedes (forming bar).
    frame = candles_to_frame([wt_candle(t0, 4000.0),
                              wt_candle(t0, 4001.0)])
    assert frame["close"].tolist() == [4001.0]
    for kw in ({"tick_volume": -1}, {"tick_volume": "10"},
               {"tick_volume": True}, {"tick_volume": 1.5},
               {"spread": -1}, {"spread": "25"}, {"spread": 2.5}):
        assert len(candles_to_frame([wt_candle(t0, **kw)])) == 0, kw
    missing = wt_candle(t0)
    del missing.tick_volume
    assert len(candles_to_frame([missing])) == 0
    # Tiny prices are corrupt prints, not measurements.
    tiny = wt_candle(t0, close=1e-12, open=1e-12, high=2e-12, low=5e-13)
    assert len(candles_to_frame([tiny])) == 0
    with pytest.raises(ValueError):
        tick_to_dict(SimpleNamespace(bid=1e-12, ask=2e-12, timestamp=now))
    with pytest.raises(ValueError):
        tick_to_dict(SimpleNamespace(bid=4000.0, ask=4000.3,
                                     timestamp=now, spread="x"))
    with pytest.raises(ValueError):
        candles_to_frame([wt_candle(t0)], utc_offset_seconds=1)


def test_webterminal_symbol_tick_alias_jump_future():
    now = int(time.time())
    for bad in ("XAU/USD", "XAU USD", "x" * 100, "XAUUSD\n"):
        with pytest.raises(ValueError):
            WebTerminalFeed(WTClient([]), bad)
    client = WTClient([])
    feed = WebTerminalFeed(client, "XAUUSDm")
    tick = SimpleNamespace(symbol="XAUUSDm", bid=4000.0, ask=4000.3,
                           timestamp=now - 60, spread=30)
    client.cb(tick)
    tick.bid = 9999.0  # alias mutation after the push
    tick.ask = 9999.3
    assert feed.tick()["bid"] == 4000.0
    # A 15% jump is not this series until a sustained cluster
    # confirms it (3 prints, the MT5/tick_log shape): elapsed
    # time alone never re-anchors — the old 10s window let a
    # single print 11s later jump 50% into the served quote.
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=4600.0, ask=4600.3,
                              timestamp=now - 59, spread=30))
    assert feed.tick()["bid"] == 4000.0
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=4600.0, ask=4600.3,
                              timestamp=now - 30, spread=30))
    assert feed.tick()["bid"] == 4000.0
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=4600.0, ask=4600.3,
                              timestamp=now - 29, spread=30))
    assert feed.tick()["bid"] == 4600.0
    # Future prints are refused, never served as live.
    with pytest.raises(ValueError):
        tick_to_dict(SimpleNamespace(symbol="XAUUSDm", bid=4000.0,
                                     ask=4000.3, spread=30,
                                     timestamp=now + 3600))
    client2 = WTClient([])
    feed2 = WebTerminalFeed(client2, "XAUUSDm")
    client2.cb(SimpleNamespace(symbol="XAUUSDm", bid=4000.0, ask=4000.3,
                               timestamp=now + 3600, spread=30))
    assert feed2.tick() is None


def test_webterminal_misaligned_and_gap_splice_bars():
    now = int(time.time())
    t0 = (now // 3600) * 3600 - 5 * 3600
    candles = [wt_candle(t0), wt_candle(t0 + 3600),
               wt_candle(t0 + 5400), wt_candle(t0 + 7200)]
    feed = WebTerminalFeed(WTClient(candles), "XAUUSDm")
    frame = feed.bars("H1", 4)
    assert len(frame) == 3  # off-grid bar dropped, grid kept
    assert frame.index[1] - frame.index[0] == pd.Timedelta(hours=1)
    spliced = [wt_candle(now - 30 * 86400), wt_candle(now - 3600),
               wt_candle(now - 60)]
    feed2 = WebTerminalFeed(WTClient(spliced), "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        feed2.bars("H1", 3)


# ---------------------------------------------------------- reader chart
def test_reader_chart_js_model_validation(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node unavailable")
    js_path = Path(__file__).resolve().parents[1] / \
        "goldenswing/charts/reader_chart.js"
    ts_path = js_path.with_suffix(".ts")
    assert "sanitizeReaderModel" in js_path.read_text()
    assert "sanitizeReaderModel" in ts_path.read_text()
    harness = tmp_path / "harness.js"
    harness.write_text(r"""
global.window = global;
const captured = {data: [], lines: [], markers: null, prims: []};
function series() {
  return {
    setData(d) { captured.data.push(d); },
    createPriceLine(o) { captured.lines.push(o); },
    attachPrimitive(p) { captured.prims.push(p._lines); },
    priceScale() { return {applyOptions() {}}; },
  };
}
global.LightweightCharts = {
  CandlestickSeries: {}, HistogramSeries: {}, LineSeries: {},
  createChart() {
    return {
      addSeries: () => series(),
      addPane: () => ({setHeight() {}}),
      priceScale: () => ({applyOptions() {}}),
      timeScale: () => ({fitContent() {}}),
    };
  },
  createSeriesMarkers(s, m) { captured.markers = m; },
};
require(process.argv[2]);
const t = Math.floor(Date.now() / 3600000) * 3600 - 240;
const bar = (time, close) => ({time, open: close - 1, high: close + 2,
  low: close - 2, close, volume: 10});
const many = [];
for (let i = 0; i < 6000; i++) many.push(bar(t + i * 60, 4000));
const model = {
  symbol: "XAUUSD", tf: "H1", title: "x".repeat(500), note: "",
  bars: [bar(t + 120, 4002), bar(t, 4000), bar(t, 4001),
         bar(t + 60, NaN), bar(t + 180, 1e12), bar(t + 240, 4003)],
  fib: [{frac: 0.5, price: 4000}, {frac: 9, price: 1},
        {frac: 0.618, price: Infinity}],
  levels: [{price: 4000, label: "L".repeat(500), color: "red;evil"},
           {price: -1, label: "bad", color: "#ffffff"}],
  trendlines: [
    {p1: {time: t, price: 4000}, p2: {time: t + 240, price: 4003},
     color: "#26a69a", label: "HL"},
    {p1: {time: t + 240, price: 4003}, p2: {time: t, price: 4000},
     color: "#ef5350", label: "reversed"},
    {p1: {time: t, price: NaN}, p2: {time: t + 60, price: 1},
     color: "#fff", label: "nan"}],
  rsi: [{time: t + 60, value: 55}, {time: t, value: 50},
        {time: t + 120, value: 150}],
  markers: [
    {time: t + 120, position: "belowBar", color: "#26a69a",
     shape: "arrowUp", text: "entry"},
    {time: t + 60, position: "belowBar", color: "#26a69a",
     shape: "arrowUp", text: "orphan on a dropped bar"},
    {time: t, position: "moon", color: "evil", shape: "star",
     text: "junk"}],
};
buildReaderChart({}, model);
const first = JSON.parse(JSON.stringify(captured));
captured.data = []; captured.lines = []; captured.prims = [];
buildReaderChart({}, {...model, bars: many, fib: [], levels: [],
  trendlines: [], rsi: [], markers: []});
console.log(JSON.stringify({first, capped: captured.data[0].length, t}));
""")
    out = subprocess.run([node, str(harness), str(js_path)],
                         check=False, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    first = got["first"]
    times = [b["time"] for b in first["data"][0]]
    # Conflicting duplicates at t poison that instant (web7b
    # contradictory twin): neither read is the bar, so only
    # t+120 and t+240 survive the NaN/huge bars too.
    assert times == sorted(set(times)) and len(times) == 2
    # (fixture clock is relative: a fixed 2025 epoch went
    # stale under the 13c overlay-withdrawal rule)
    assert got["t"] not in times
    assert all(math.isfinite(b["close"]) and b["close"] <= 1e7
               for b in first["data"][0])
    fib_lines = [ln for ln in first["lines"]
                 if str(ln.get("title", "")).startswith("fib")]
    assert len(fib_lines) == 1
    level_lines = [ln for ln in first["lines"]
                   if not str(ln.get("title", "")).startswith("fib")
                   and ln.get("title") not in ("70", "30")]
    assert len(level_lines) == 1
    assert len(level_lines[0]["title"]) <= 80
    assert level_lines[0]["color"].startswith("#")
    assert len(first["prims"][0]) == 1
    rsi = first["data"][-1]
    assert [p["time"] for p in rsi] == sorted(p["time"] for p in rsi)
    assert all(0 <= p["value"] <= 100 for p in rsi)
    assert len(first["markers"]) == 1
    assert got["capped"] <= 5000
