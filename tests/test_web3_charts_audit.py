"""Web3 slice B audit: corrupt chart inputs never fabricate a trade."""
import json
import math
import struct
import zlib
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import artifact, desk, engine, screenshot, studies, tiles
from goldenswing.charts import signal_model as sm
from goldenswing.charts import structure as st
from goldenswing.charts.signal_view import build_signal_view_html

NAN, INF = float("nan"), float("inf")
HUGE = 10 ** 400


def frame(n=60, base=3700.0, freq="1h"):
    idx = pd.date_range("2026-12-01", periods=n, freq=freq, tz="UTC")
    c = base + np.arange(n) * 0.5
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2, "close": c + 0.5,
         "volume": np.full(n, 100.0)}, index=idx)


def view_html(**over):
    kw = dict(frames={"H1": frame()}, entry=3700.0, stop=3690.0,  # noqa: C408
              targets=[3720.0], direction=1, playbook="qm_m5",
              verdict={}, zone=None, nearby_zones=[], fib_levels=[],
              fib_range=None, ote_band=None, fib_info=None,
              alert_id="a1")
    kw.update(over)
    return build_signal_view_html(**kw)


def payload(html):
    raw = html.split('id="signal-data" type="application/json">')[1]
    return json.loads(raw.split("</script>")[0])


# ---------------------------------------------------------- targets / R
def test_wrong_side_targets_are_not_planned_and_cap0_shows_none():
    assert sm.chart_targets([3690, 3680], entry=3700, direction=1) == ([], 0)
    assert sm.chart_targets([3710, 3720], entry=3700, direction=-1) == ([], 0)
    assert sm.chart_targets([3700], entry=3700, direction=1) == ([], 0)
    shown, total = sm.chart_targets([3710, 3720, 3730, 3740],
                                    entry=3700, direction=1, cap=0)
    assert shown == [] and total == 4
    # mixed ladder: only the trade side counts, nearest first
    shown, total = sm.chart_targets([3690, 3730, 3710],
                                    entry=3700, direction=1)
    assert shown == [(1, 3710.0), (2, 3730.0)] and total == 2


def test_effective_r_direction_aware_and_bounded():
    # long: stop below, target must be above
    assert sm.effective_r(entry=100, broker_stop=99,
                          targets=[90]) is None
    assert sm.effective_r(entry=100, broker_stop=101,
                          targets=[110], direction=1) is None
    assert sm.effective_r(entry=100, broker_stop=101,
                          targets=[90], direction=-1) == 10.0
    assert sm.effective_r(entry=100, broker_stop=99,
                          targets=[110], direction=-1) is None
    # absurd R from a near-zero risk distance is not stated
    assert sm.effective_r(entry=100, broker_stop=100 - 1e-9,
                          targets=[200]) is None
    assert sm.effective_r(entry="100", broker_stop=99,
                          targets=[110]) is None
    assert sm.effective_r(entry=HUGE, broker_stop=99,
                          targets=[110]) is None


def test_corrupt_entry_stop_not_zero_drawn():
    lc = sm.LifecycleStudy(direction=1, entry_ref=NAN,
                           structural_stop="3690", targets=[3720])
    assert lc.entry_ref is None and lc.structural_stop is None
    specs = sm.trade_label_specs(lc, fmt=lambda v: f"{v:.1f}")
    assert all(s["value"] not in (0.0, None) for s in specs)
    assert not any("ENTRY" in s["text"] or "STOP" in s["text"]
                   for s in specs)
    lc2 = sm.LifecycleStudy(direction=0, entry_ref=3700,
                            structural_stop=3690, targets=[3720])
    specs2 = sm.trade_label_specs(lc2, fmt=lambda v: f"{v:.1f}")
    assert not any("(planned)" in s["text"] and "T1" in s["text"]
                   for s in specs2)


def test_direction0_no_2r_at_entry_mt5_levels():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    specs = engine._mt5_trade_levels(
        ax, 10, entry=3700, stop=3690, broker_stop=None,
        targets=[3720], direction=0, risk=10, fill_price=None,
        theme=engine._THEMES["classic"])
    plt.close(fig)
    texts = [s["text"] for s in specs]
    assert not any("2R" in t for t in texts)
    assert not any("T1" in t for t in texts)


# ---------------------------------------------------------- _fin family
def test_fin_rejects_huge_string_bool_everywhere():
    for mod in (sm, engine, artifact, st, studies):
        assert mod._fin(HUGE) is None
        assert mod._fin("3700") is None
        assert mod._fin(True) is None
        assert mod._fin(1e308) is None
        assert mod._fin(3700.5) == 3700.5
    assert sm.score_text("80") == "Score unavailable"
    assert sm.chart_targets(["3710", True, HUGE], entry=3700,
                            direction=1) == ([], 0)


def test_model_junk_validation_sorted_events_fill_ts():
    lc = sm.LifecycleStudy(
        direction=1, entry_ref=3700, structural_stop=3690,
        fill_price=3701, fill_ts=2000, exit_price=3710, exit_ts=1000,
        stop_events=(sm.StopEvent(3000, 3705), sm.StopEvent(1000, 3695),
                     sm.StopEvent(NAN, 3700), sm.StopEvent(2000, -1)),
        partials=(sm.PartialExit(3000, 3710, 0.1),
                  sm.PartialExit(1000, 3705, 0.0),
                  sm.PartialExit(2000, 3708, 0.1)))
    assert [e.ts for e in lc.stop_events] == [1000.0, 3000.0]
    assert lc.current_broker_stop == 3705.0
    assert [p.ts for p in lc.partials] == [2000.0, 3000.0]
    assert lc.exit_ts is None  # before the fill: corrupt, absent
    bad = sm.LifecycleStudy(direction="1", entry_ref=True,
                            structural_stop=HUGE, ticket=HUGE,
                            volume="1", fill_ts=HUGE)
    assert bad.direction == 0 and bad.ticket is None
    assert bad.volume is None and bad.fill_ts is None
    es = sm.EntryStudy(overlays=("junk_kind", "ema_pair"),
                       reason_lines=["x"] * 5000)
    assert es.overlays == ("ema_pair",)
    assert len(es.reason_lines) <= 50
    ctx = sm.ContextStudy(
        zones=(sm.ZoneBand("JUNK", 3710, 3700, 1, 3, -5),
               sm.ZoneBand("FVG", 3710, 3700, 1, 3, "x")),
        pools=((3710, "above", -3), (3720, "above", HUGE)))
    assert ctx.zones == () and ctx.pools == ()


def test_decollide_nan_does_not_push_real_labels():
    out = sm.decollide_label_ys([NAN, 10.0, 11.0], min_gap=18)
    assert out[0] == 0.0
    assert out[1] == 10.0 and out[2] == 28.0
    assert sm.decollide_label_ys(["10", True], min_gap="x") == [0.0, 0.0]
    spec = sm.label_spec(NAN, "x", "#fff")
    assert spec["value"] is None


# ---------------------------------------------------------- frames
def test_impossible_bars_rejected_structure_studies_view_engine():
    f = frame()
    f.loc[f.index[10], "high"] = f.loc[f.index[10], "close"] - 5
    f.loc[f.index[20], "low"] = f.loc[f.index[20], "close"] + 5
    clean = st._frame(f)
    assert len(clean) == len(f) - 2
    s = studies.study_series(f, "ema_pair")
    assert math.isnan(s["fast"][10]) and math.isnan(s["fast"][20])
    p = payload(view_html(frames={"H1": f}))
    assert len(p["tfs"]["H1"]["bars"]) == len(f) - 2
    # engine candles skip impossible bars (no patch at that x)
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    engine._mt5_candles(ax, f, np.arange(len(f), dtype=float),
                        engine._THEMES["classic"])
    plt.close(fig)
    assert len(ax.patches) == len(f) - 2


def test_all_nan_inf_frame_unavailable_dup_cols():
    f = frame().assign(open=np.nan, high=np.inf, low=np.nan,
                       close=np.nan)
    with pytest.raises(ValueError):
        view_html(frames={"H1": f})
    lc = sm.LifecycleStudy(direction=1, entry_ref=3700,
                           structural_stop=3690, targets=[3720])
    pngs = engine._render_mt5_roles_mpl(
        frames={"M15": f, "H1": f}, lifecycle=lc)
    assert all(p[:8] == b"\x89PNG\r\n\x1a\n" for p in pngs)
    dup = pd.concat([frame(), frame()[["close"]]], axis=1)
    with pytest.raises(ValueError):
        view_html(frames={"H1": dup})
    assert studies.study_series(dup, "ema_pair") is None
    with pytest.raises(ValueError):
        st.measure_workspace(dup)


def test_volume_inf_window0_state_index():
    f = frame().assign(volume=np.inf)
    # Inf volume: VWAP absent (None), never all-NaN geometry.
    assert studies.study_series(f, "vwap") is None
    p = payload(view_html(frames={"H1": f}))
    assert all(b[5] is None for b in p["tfs"]["H1"]["bars"])
    # window=0 must not mean "whole frame"
    pngs = engine._render_mt5_signal_mpl(
        frame(), zone=None, entry=3700, stop=3690, targets=[3720],
        direction=1, window=0, h4_window=-3, entry_window="x")
    assert len(pngs) == 3
    state = SimpleNamespace(index=HUGE)
    with pytest.raises(ValueError):
        engine._render_mpl(frame(), state, None)
    state = SimpleNamespace(index=-1)
    with pytest.raises(ValueError):
        engine._render_mpl(frame(), state, None)


def test_structure_frame_cap_and_quadratic_bound():
    big = frame(60000, freq="1min")
    # 60000 1min bars from the helper's 2026-12-01 start end
    # 2027-01-11 — a future clock the structure seam refuses
    # (chart8a).  Same bar count/geometry on a past clock
    # (battery52 date-rot).
    big.index = pd.date_range("2026-09-01", periods=len(big),
                              freq="1min", tz="UTC")
    ws = st.measure_workspace(big)
    assert ws["bars"] <= 50000
    swings = [st.SwingPoint(i, big.index[i], 3700.0, "high")
              for i in range(0, 20000, 2)]
    events = st.detect_liquidity(frame(2000, freq="1min"), swings)
    assert len(events) <= 20
    assert st.swing_points(frame(), left=10 ** 9, right=HUGE) is not None
    assert len(st.detect_fvgs(big)) <= 12


# ---------------------------------------------------------- signal view
def test_signal_view_exact_direction_prices_fib_zone_order_spans():
    p = payload(view_html(direction=1.9, entry="3700", stop=True,
                          broker_stop=-5, fill_price=INF))
    assert p["meta"]["direction"] == 0
    assert p["meta"]["entry"] is None and p["meta"]["stop"] is None
    assert p["meta"]["broker_stop"] is None
    assert p["meta"]["fill"] is None
    p = payload(view_html(
        fib_range=[3800, 3600], ote_band=[3750, 3720],
        fib_levels=[[0.786, 3740], [0.5, 3700], [0.5, 3701],
                    ["x", 1], [2.5, 3900], [0.618, -1]],
        zone={"top": 3680, "bottom": 3720, "kind": "OB"},
        nearby_zones=[{"level": -1}, {"level": "3710"},
                      {"level": 3710, "side": "support"}]))
    assert p["fib"]["range"] == [3600.0, 3800.0]
    assert p["fib"]["ote"] == [3720.0, 3750.0]
    # 0.5 claimed at two prices: dissent poisons the level,
    # first-wins would hide the twin (chart10b)
    assert p["fib"]["levels"] == [[0.786, 3740.0]]
    assert p["zone"]["top"] == 3720.0 and p["zone"]["bottom"] == 3680.0
    assert [z["level"] for z in p["nearby"]] == [3710.0]
    # honest reversed ladder still sorts by fraction
    p = payload(view_html(
        fib_levels=[[0.786, 3740], [0.5, 3700]]))
    assert p["fib"]["levels"] == [[0.5, 3700.0], [0.786, 3740.0]]
    # spans align to cleaned bars: corrupt first bars dropped
    f = frame()
    f.loc[f.index[:5], "close"] = np.nan
    p = payload(view_html(frames={"H1": f}))
    bars = p["tfs"]["H1"]["bars"]
    for a, b in p["tfs"]["H1"]["sessions"]:
        assert 0 <= a <= b <= len(bars)


def test_signal_view_junk_scalars_lifecycle_verdict():
    html = view_html(
        verdict={"bias_d1": "1", "trigger": {"x": 1},
                 "entry_clock": ["H1"], "volume": {"volume_ratio": INF}},
        lifecycle=SimpleNamespace(
            state="open", ticket="x", fill_price="3701", fill_ts=HUGE,
            initial_broker_stop=None, current_broker_stop=None,
            stop_events=[SimpleNamespace(ts=HUGE, level="x", reason=1)],
            partials="junk", exit_price=None, exit_reason=5))
    assert "inf" not in payload(html)["meta"].__repr__().lower()


# ---------------------------------------------------------- engine junk
def test_mt5_junk_scalars_context_entry_studies():
    pngs = engine._render_mt5_signal_mpl(
        frame(), zone={"top": "x", "bottom": INF}, entry="3700",
        stop=True, targets="3720", direction=1.9,
        verdict={"bias_d1": "x", "bias_h4": NAN, "trigger": {"a": 1},
                 "entry_clock": 42},
        broker_stop=-1, fill_price=HUGE,
        fib_levels=[("x", 1), (0.5, "3700")], fib_range=("x",),
        ote_band=[INF, 1], qm_pattern={"head": "x", "neckline": INF,
                                       "level": -1, "touch_ts": "x"},
        nearby_zones=[{"level": "3710"}, "junk"])
    assert len(pngs) == 3
    assert engine.build_context_study(
        frame(), entry="x", verdict="junk",
        nearby_zones=[{"level": "x"}, "junk", {"level": 3710}]) is not None
    sig = SimpleNamespace(entry_zone="junk", factors="EMA",
                          live_context={"hypothesis": "impulse_pullback",
                                        "impulse": {"origin_price": "x"}})
    es = engine.build_entry_study(sig=sig, verdict={"zone": "junk"})
    assert es.entry_zone is None
    assert engine._trend_geometry_levels(
        {"hypothesis": "impulse_pullback",
         "impulse": {"origin_price": -5, "extreme_price": "9"}}) == {}


# ---------------------------------------------------------- artifact
def _record(objects, panels=None, **over):
    kw = dict(chart_id="c1", instrument="XAUUSD", playbook="p",  # noqa: C408
              tf="H1", as_of="2026-12-01T00:00:00+00:00",
              objects=objects, refused=[],
              provenance={"commit": "x", "run_id": "r"},
              renderer="mpl",
              panels=panels or [{"role": "trade", "tf": "H1",
                                 "ylim": [3600.0, 3800.0],
                                 "height_px": 1000.0,
                                 "frame_start": "", "frame_end": ""}])
    kw.update(over)
    return artifact.build_artifact_record(**kw)


def _obj(**over):
    kw = dict(kind="trade-level", role="entry", panel="trade", tf="H1",  # noqa: C408
              ts="2026-12-01T00:00:00+00:00", price=3700.0,
              label=" ENTRY 3700.0 ",
              source_obs_id="signal:a1:2026-12-01T00:00:00+00:00",
              source_kind="signal", edge_label=True)
    kw.update(over)
    return kw


SIGNAL = {"entry": 3700.0, "stop": 3690.0, "targets": [3720.0],
          "direction": 1}
CLEAN = [_obj(), _obj(role="stop", price=3690.0,
                      label=" STOP 3690.0 "),
         _obj(role="target-1", price=3720.0,
              label=" T1 3720.0 ")]


def test_artifact_review_clean_passes():
    v = artifact.review_chart(_record(CLEAN), frames={"H1": frame()},
                              signal=SIGNAL)
    assert v == {"verdict": "PASS", "defects": []}


def test_artifact_review_extra_fabricated_dup_source_price_fill():
    frames = {"H1": frame()}
    cases = [
        CLEAN + [_obj(role="target-99", price=3750.0, label=" T99 ")],
        CLEAN + [_obj(role="entry", price=3710.0, label=" ENTRY 3710 ")],
        CLEAN + [dict(CLEAN[0])],
        CLEAN + [_obj(kind="mystery", role="mystery", price=3710.0)],
        CLEAN + [_obj(role="fill", price=3650.0, label=" FILL ",
                      source_obs_id="event:fill:1000.000",
                      source_kind="event")],
        [_obj(price=-3700.0)] + CLEAN[1:],
        [_obj(source_obs_id="situation:made-up",
              source_kind="situation")] + CLEAN[1:],
        [_obj(source_obs_id="signal:other:2026-12-01T00:00:00+00:00")] + CLEAN[1:],
        CLEAN + [_obj(kind="zone-level", role="support", price=3710.0,
                      source_obs_id="bar:H1:2026-12-01T00:30:00+00:00",
                      source_kind="bar")],
    ]
    for objs in cases:
        v = artifact.review_chart(_record(objs), frames=frames,
                                  signal=SIGNAL)
        assert v["verdict"] == "REJECT", objs
    # duplicate / fabricated panels
    dup = _record(CLEAN, panels=[_record(CLEAN)["panels"][0]] * 2)
    assert artifact.review_chart(dup, frames=frames,
                                 signal=SIGNAL)["verdict"] == "REJECT"
    wide = _record(CLEAN, panels=[{"role": "trade", "tf": "H1",
                                   "ylim": [-1e9, 1e9],
                                   "height_px": 1e9,
                                   "frame_start": "", "frame_end": ""}])
    assert artifact.review_chart(wide, frames=frames,
                                 signal=SIGNAL)["verdict"] == "REJECT"
    # tampered record hash
    rec = _record(CLEAN)
    rec["objects"][0]["price"] = 3710.0
    assert artifact.review_chart(rec, frames=frames,
                                 signal=SIGNAL)["verdict"] == "REJECT"
    # junk signal fields cannot skip the checks into a PASS
    assert artifact.review_chart(
        _record(CLEAN), frames=frames,
        signal={"entry": "3700", "stop": NAN, "targets": "3720",
                "direction": 1.9})["verdict"] == "REJECT"


def test_artifact_review_ladder_cap():
    targets = [3710.0 + 10 * i for i in range(24)]
    objs = [_obj(), _obj(role="stop", price=3690.0,
                         label=" STOP 3690.0 ")]
    for rank in (1, 2, 3, 24):
        objs.append(_obj(role=f"target-{rank}",
                         price=targets[rank - 1],
                         label=f" T{rank} {targets[rank - 1]} "))
    sig = {"entry": 3700.0, "stop": 3690.0, "targets": targets,
           "direction": 1}
    wide = [{"role": "trade", "tf": "H1", "ylim": [3600.0, 4000.0],
             "height_px": 1000.0, "frame_start": "",
             "frame_end": ""}]
    v = artifact.review_chart(_record(objs, panels=wide),
                              frames={"H1": frame()}, signal=sig)
    assert v["verdict"] == "PASS", v
    objs.append(_obj(role="target-4", price=targets[3], label=" T4 "))
    v = artifact.review_chart(_record(objs, panels=wide),
                              frames={"H1": frame()}, signal=sig)
    assert v["verdict"] == "REJECT"


def test_artifact_collector_junk_inf_negative():
    lc = sm.LifecycleStudy(direction=1, entry_ref=3700,
                           structural_stop=3690, targets=[3720])
    objects, refused = artifact.collect_chart_objects(
        lifecycle=lc, context=None, entry_study=None,
        studies={"nearby": [{"level": "x"}, {"level": INF},
                            {"level": -5, "swing_ts": "2026-12-01"}],
                 "fib_levels": [("x", 1), (0.5, INF), (0.618, 3710)],
                 "ote_band": [INF, -1], "fib_range": ("x", 1)},
        frames={"H1": frame()}, alert_id="a1",
        as_of="2026-12-01T00:00:00+00:00", situation_id="s1",
        style="blueprint", zone={"top": INF, "bottom": -1},
        qm_pattern={"head": "x", "neckline": INF, "level": -5,
                    "touch_ts": "x"})
    assert all(o.price is None or (math.isfinite(o.price)
                                   and o.price > 0) for o in objects)
    json.dumps([o.as_dict() for o in objects], allow_nan=False)
    json.dumps(refused, allow_nan=False)
    # direction 0 blueprint: no 2R object at entry
    lc0 = sm.LifecycleStudy(direction=0, entry_ref=3700,
                            structural_stop=3690, targets=[3720])
    objects, _ = artifact.collect_chart_objects(
        lifecycle=lc0, frames={"H1": frame()}, alert_id="a1",
        as_of="2026-12-01T00:00:00+00:00", style="blueprint")
    assert not any(o.role == "2r" for o in objects)
    assert not any(o.role.startswith("target") for o in objects)


# ---------------------------------------------------------- screenshot
def _png():
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    chunk = struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + struct.pack(
        ">I", zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF)
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(
        ">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return screenshot.PNG_SIGNATURE + chunk + iend


def test_screenshot_dims_types_png_stamp_nul_size_crc():
    for w, h in [(0, 100), (-1, 100), ("100", 100), (True, 100),
                 (10 ** 9, 100), (100.5, 100)]:
        assert screenshot.screenshot_html("<p>x</p>", width=w,
                                          height=h) is None
    assert screenshot.screenshot_html(b"<p>x</p>", width=100,
                                      height=100) is None
    assert screenshot.screenshot_html("<p>x</p>", width=100, height=100,
                                      timeout="x") is None
    png = _png()
    out = screenshot.stamp_png_text(png, {"K\x00ey": "v\x00x",
                                          "": "empty", "Big": "x" * 100000})
    text = screenshot.read_png_text(out)
    assert all("\x00" not in k and "\x00" not in v
               for k, v in text.items())
    assert all(len(v) <= 4096 for v in text.values())
    assert screenshot.stamp_png_text(b"junk", {"a": "b"}) == b"junk"
    assert screenshot.stamp_png_text(png, "junk") == png
    assert screenshot.read_png_text("junk") == {}
    # corrupt IHDR crc / length: untouched
    bad = bytearray(png)
    bad[29] ^= 0xFF
    assert screenshot.stamp_png_text(bytes(bad), {"a": "b"}) == bytes(bad)
    # tEXt with bad CRC is not read back as provenance
    data = b"K\x00V"
    chunk = struct.pack(">I", len(data)) + b"tEXt" + data + b"\x00\x00\x00\x00"
    forged = png[:33] + chunk + png[33:]
    assert screenshot.read_png_text(forged) == {}


# ---------------------------------------------------------- desk / tiles
def test_desk_cache_fingerprint_no_collisions():
    class Obj:
        def __init__(self, v):
            self.v = v

        def __str__(self):
            return "same" + "x" * 300

    # Exact-builtin-only fingerprint (web5b): a non-builtin
    # object is uncacheable — None for both, and the caller
    # renders fresh, so no cache entry can collide/serve stale.
    a = desk._fingerprint({"x": Obj(1), "n": 1})
    b = desk._fingerprint({"x": Obj(2), "n": 1})
    assert a is None and b is None
    assert desk._fingerprint({"n": 1}) != desk._fingerprint({"n": True})
    assert desk._fingerprint({"n": 1}) != desk._fingerprint({"n": "1"})
    assert desk._fingerprint({"n": [1, 2]}) != \
        desk._fingerprint({"n": (1, 2)})
    assert desk._fingerprint({1: "a"}) != desk._fingerprint({"1": "a"})
    assert desk._fingerprint({"n": NAN}) != desk._fingerprint({"n": None})


def test_tiles_bool_str_huge_and_desk_ticker_junk():
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    tiles.drawdown_bar(ax, x0=0, x1=1, y=0, h=0.1, drawdown=True,
                       limit="0.15", halted="false")
    tiles.drawdown_bar(ax, x0=0, x1=1, y=0, h=0.1, drawdown=HUGE,
                       limit=HUGE, halted=1)
    tiles.target_bar(ax, x0=0, x1=1, y=0, h=0.1, pct="50")
    tiles.target_bar(ax, x0=0, x1=1, y=0, h=0.1, pct=HUGE)
    plt.close(fig)
    line = desk.ticker_line({"symbol": ["x"], "price": "3700",
                             "session": ["london"],
                             "tick_state": ["live"]})
    assert "3700" not in line
