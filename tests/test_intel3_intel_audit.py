"""Intel3 audit: intelligence slice must fail closed, never look
ahead, fabricate, crash on junk, or emit unescaped HTML."""
import dataclasses
import math
import pathlib
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence.bundle import (
    _forward_hours,
    _render_index,
    _setup_charts,
    _setup_thesis,
    build_bundle,
)
from goldenswing.intelligence.charts import (
    Overlay,
    build_chart_spec,
    render_bundle_page,
    render_chart_html,
    visual_qa,
)
from goldenswing.intelligence.data import (
    _aggregate,
    _load_m1,
    _load_oanda,
    feed_snapshot_id,
    load_forward,
    load_frames,
    sound_bars,
    to_utc,
)
from goldenswing.intelligence.playbooks import (
    PlaybookResult,
    _candidate_to_setup,
    _candidate_ts,
    evaluate_playbook,
    market_states_for,
    migration_status,
)
from goldenswing.intelligence.relationships import explain_relationships
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import simulate_setup
from goldenswing.intelligence.situation import situation_from_slice
from goldenswing.intelligence.timeframe import (
    _atr,
    _regime,
    _structure,
    _swings,
    evaluate_timeframe,
    get_timeframe_snapshot,
)

AS_OF = pd.Timestamp("2026-12-01 05:00", tz="UTC")
RM = TimeframeRoleMap("H4", "M5", "M15", "M5", "M5", "M5", "M5", "x")


def frame(n=60, start="2026-12-01", freq="5min", base=4000.0, tz="UTC"):
    idx = pd.date_range(start, periods=n, freq=freq, tz=tz)
    c = base + np.arange(n) * 0.5
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c + 0.2, "volume": 10.0}, index=idx)


def snap(df=None, tf="M5", as_of=AS_OF):
    return get_timeframe_snapshot("X", tf, as_of,
                                  {tf: frame() if df is None else df})


def make_setup(**kw):
    args = {"setup_id": "s", "playbook": "p",
            "playbook_version": "v", "direction": 1,
            "entry": 4010.0, "stop": 4000.0, "targets": [4020.0],
            "role_map": RM,
            "formed_ts": pd.Timestamp("2026-12-01", tz="UTC")}
    args.update(kw)
    return Setup(**args)


# 1/2/7/8 unknown TF, stale, naive, corrupt dtypes
def test_unknown_tf_never_unfiltered():
    st = snap()
    for tf in ("W1", "m5", ["M5"]):
        with pytest.raises(ValueError):
            build_chart_spec("X", tf, AS_OF, frame(500), st)
    r = situation_from_slice({}, {"W1": frame(500), "m5": frame(500)},
                             AS_OF)
    assert r["per_tf"] == {}
    with pytest.raises(ValueError):
        get_timeframe_snapshot("X", ["M5"], AS_OF, {})


def test_stale_snapshot_and_situation():
    old = frame(60, start="2020-01-01")
    st = snap(old)
    assert st.data_quality == "stale"
    r = situation_from_slice({}, {"M5": old}, AS_OF)
    rec = r["per_tf"]["M5"]
    assert rec["volatility"]["atr_state"] is None
    assert rec.get("data_quality") == "stale"
    assert rec["structure_phase"] is None


def test_naive_clock_absent_everywhere():
    naive = frame(tz=None)
    assert len(sound_bars(naive)) == 0
    assert snap(naive).data_quality == "missing"
    spec = build_chart_spec("X", "M5", AS_OF, naive, snap())
    assert spec.candles == []
    r = situation_from_slice({}, {"M5": naive}, AS_OF)
    assert r["per_tf"]["M5"]["volatility"]["atr_state"] is None
    out = simulate_setup(make_setup(), AS_OF, {"M5": naive},
                         forward=naive)
    assert not out.filled


def test_sound_bars_complex_and_nullable():
    f = frame(3)
    f["open"] = f["open"].astype(complex)
    assert len(sound_bars(f)) == 0
    f = frame(3)
    f["volume"] = pd.array([10, None, 10], dtype="Int64")
    out = sound_bars(f)
    assert len(out) == 2  # NA bar absent, no crash
    f["open"] = pd.array([4000, None, 4001], dtype="Int64")
    assert len(sound_bars(f)) == 2  # same NA bar absent


# 3 relationships
def test_relationships_absent_unclear_forged_junk():
    assert explain_relationships(None).relationships == []
    assert explain_relationships([1, 2]).relationships == []
    assert explain_relationships("x").relationships == []
    miss = dataclasses.replace(snap(frame(0)), timeframe="H4")
    miss5 = snap(frame(0))
    rels = explain_relationships({"H4": miss, "M5": miss5}).relationships
    assert all(r.kind == "stale_or_missing" for r in rels)
    assert not any(r.kind == "sequence" for r in rels)
    ok4 = dataclasses.replace(snap(), timeframe="H4")
    for bad in ("unclear", "moon"):
        lo = snap()
        object.__setattr__(lo, "structure", bad)
        rels = explain_relationships({"H4": ok4, "M5": lo}).relationships
        assert not any(r.kind in ("sequence", "conflict") for r in rels)
        ok15 = dataclasses.replace(snap(), timeframe="M15")
        rels = explain_relationships({"M15": ok15, "M5": lo}).relationships
        assert rels and all(r.kind == "stale_or_missing" for r in rels)
    # Junk extra state must not set the timestamp / crash.
    junk = SimpleNamespace(as_of=pd.Timestamp("2030-01-01", tz="UTC"),
                           structure="uptrend")
    rels = explain_relationships(
        {"H4": ok4, "M5": snap(), "XX": junk, "H2": None}).relationships
    assert rels and all(r.timestamp <= AS_OF for r in rels)


# 4/18 playbooks
def test_vol_missing_clocks_is_error():
    r = evaluate_playbook("vol_expansion_escape", {}, {}, AS_OF)
    assert r.status == "error"
    r = evaluate_playbook("vol_failed_expansion",
                          {"H4": frame(), "H1": frame()}, {}, AS_OF)
    assert r.status == "error"


def test_candidate_index_exact():
    for idx in (-1, True, 1.9, 10**9, "3", None):
        sig = SimpleNamespace(timestamp=None, index=idx, direction=1,
                              entry_ref=4010.0, invalidation=4000.0,
                              targets=[4020.0])
        cand = SimpleNamespace(outcome=SimpleNamespace(signal=sig),
                               thesis="")
        assert _candidate_ts(cand, frame()) is None
        with pytest.raises(ValueError):
            _candidate_to_setup("qm_m5", cand, frame(), AS_OF)


def test_market_states_cache_not_poisonable():
    f = frame(200, freq="1h")
    a = market_states_for("H1", f)
    n = len(a)
    a.clear()
    b = market_states_for("H1", f)
    assert b is not a and len(b) == n and n > 0


def test_playbook_result_and_migration_forged():
    with pytest.raises(ValueError):
        PlaybookResult(name="x", status="evaluated", role_map=None)
    r = PlaybookResult(name="x", status="no_signal", role_map=None)
    r.status = "evaluated"  # forged past construction
    r.clocks = {"H4": {"role_map": object(), "setup": object(),
                       "phases": [1, 2], "n_candidates": "z"}}
    d = r.as_dict()  # never crash
    assert d["clocks"]["H4"]["role_map"] is None
    assert d["clocks"]["H4"]["setup"] is None
    m = migration_status({"x": r})
    assert m["n_migrated"] == 0 and "x" in m["remaining"]
    r2 = PlaybookResult(name="y", status="no_signal", role_map=RM)
    # Unregistered names never count as migrated (intel8c).
    assert migration_status({"y": r2})["n_migrated"] == 0


def test_to_utc_and_snapshot_id_no_epoch_guess():
    for bad in (0, 0.0, True, 1767225600, None, pd.NaT, [1]):
        with pytest.raises(ValueError):
            to_utc(bad)
        with pytest.raises(ValueError):
            feed_snapshot_id(bad)


# 5/11 bundle junk + future keep-range
def test_bundle_junk_containers_named(tmp_path):
    with pytest.raises(ValueError):
        build_bundle("X", AS_OF, [], out_dir=tmp_path / "a")
    with pytest.raises(ValueError):
        build_bundle("X", AS_OF, {"H1": frame()}, out_dir=tmp_path / "b")
    with pytest.raises(ValueError):
        _forward_hours("W1")
    with pytest.raises(ValueError):
        _forward_hours(["M5"])
    with pytest.raises(ValueError):
        _setup_charts("X", make_setup(), AS_OF, {}, {})
    with pytest.raises(ValueError):
        _setup_thesis(make_setup(), {})
    with pytest.raises(ValueError):
        TimeframeRoleMap("H4", "M5", None, "M5", ["M5"], "M5", "M5", "x")


def test_bundle_overlay_range_closed_bars_only():
    frames, states = {}, {}
    for tf in ("D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1"):
        closed = frame(60, base=100.0)          # range ~100-131
        future = frame(60, start="2026-12-02", base=4000.0)
        frames[tf] = pd.concat([closed, future])
        states[tf] = get_timeframe_snapshot("X", tf, AS_OF, frames)
    charts = _setup_charts("X", make_setup(), AS_OF, frames, states)
    kinds = {o.kind for o in charts["M5"].overlays}
    assert not (kinds & {"entry", "stop", "target", "zone", "touch"})


def test_loaders_missing_cols_empty(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("ts,open,high\n2026-01-01,1,2\n")
    with pytest.raises(ValueError):
        _load_oanda(p)
    p.write_text("ts,open,high,low,close,volume\n")
    with pytest.raises(ValueError):
        _load_oanda(p)
    d = tmp_path / "m1"
    d.mkdir()
    (d / "xauusd_bid_m1_2026_01.csv").write_text("timestamp,open\n1,2\n")
    with pytest.raises(ValueError):
        _load_m1(d, pd.Timestamp("2026-01-01", tz="UTC"),
                 pd.Timestamp("2026-01-02", tz="UTC"))


# 6 visual QA
def _qa(overlays, candles=None, fr=None, setup=None, tf="M5"):
    if candles is None:
        candles = [{"ts": "2026-12-01T00:00:00+00:00", "open": 4000.0,
                    "high": 4001.0, "low": 3999.0, "close": 4000.2,
                    "volume": 10.0}]
    spec = SimpleNamespace(candles=candles, overlays=overlays,
                           timeframe=tf)
    return visual_qa(SimpleNamespace(
        as_of=AS_OF, setup=setup, charts={tf: spec},
        frames={tf: frame() if fr is None else fr}))


def _ov(**kw):
    base = {"kind": "entry",
            "timestamp": pd.Timestamp("2026-12-01", tz="UTC"),
            "price": 4000.5, "label": "e", "source": "s",
            "price_end": None}
    base.update(kw)
    return SimpleNamespace(**base)


def test_visual_qa_fails_named_never_crashes():
    future_candle = [{"ts": "2027-01-01T00:00:00+00:00", "open": 1.0,
                      "high": 2.0, "low": 0.5, "close": 1.5,
                      "volume": 1.0}]
    assert not _qa([], candles=future_candle).passed
    assert not _qa([_ov(kind="swing_high", price=float("nan"))]).passed
    assert not _qa([_ov(kind="moon")]).passed
    assert not _qa([_ov(kind="zone", price=4000.0, price_end=4010.0)],
                   setup=make_setup(targets=[])).passed
    dup = pd.concat([frame(10), frame(10)])
    assert not _qa([_ov(kind="swing_high", price=4001.0)], fr=dup).passed
    assert not _qa([_ov(timestamp="junk")]).passed
    assert not _qa([_ov(timestamp=pd.NaT)]).passed
    assert not _qa([_ov(price=True)]).passed
    missing_low = [{"ts": "2026-12-01T00:00:00+00:00", "open": 1.0,
                    "high": 2.0, "close": 1.5}]
    assert not _qa([], candles=missing_low).passed
    assert not visual_qa(None).passed
    assert not visual_qa(SimpleNamespace(
        as_of="junk", charts=[], frames=None, setup=None)).passed
    # A sound spec still passes (entry anchored to its setup).
    assert _qa([_ov()], setup=make_setup(entry=4000.5)).passed


# 9 aggregate
def test_aggregate_rule_exact_and_volume_overflow():
    f = frame(120)
    for rule, mins in (("1ns", 1), ("0min", 0), ("4h", 5),
                       ("30min", 10**400), ("30min", 30.0),
                       ("999999h", 59999940), (None, 30), ("30min", True)):
        with pytest.raises(ValueError):
            _aggregate(f, rule, mins, AS_OF)
    agg = _aggregate(f, "30min", 30, AS_OF)
    assert len(agg) and agg.index.max() + pd.Timedelta(minutes=30) <= AS_OF
    big = frame(4, freq="15min")
    big["volume"] = 1e308
    agg = _aggregate(big, "30min", 30,
                     pd.Timestamp("2026-12-01 02:00", tz="UTC"))
    assert all(math.isfinite(v) for v in agg["volume"])


# 10 huge config
def test_huge_config_value_error_or_absent():
    with pytest.raises(ValueError):
        make_setup(entry=10**400)
    with pytest.raises(ValueError):
        make_setup(targets=[10**400])
    with pytest.raises(ValueError):
        simulate_setup(make_setup(), AS_OF, {"M5": frame()},
                       forward=frame(0), max_bars=10**400)
    spec = build_chart_spec("X", "M5", AS_OF, frame(), snap(),
                            n_candles=10**400)
    assert 0 < len(spec.candles) <= 60
    with pytest.raises(ValueError):
        load_forward(AS_OF, "M5", hours=10**400)
    with pytest.raises(ValueError):
        load_forward(AS_OF, "W1", hours=8)
    with pytest.raises(ValueError):
        load_frames(AS_OF, m1_lookback_days=10**400)


# 11/12 situation + timeframe helpers
def test_situation_junk_and_inf_atr():
    assert situation_from_slice(None, [1], AS_OF)["per_tf"] == {}
    f = frame(80)
    f["high"] = 1e308
    f["low"] = 1.0
    f["close"] = 5e307
    f["open"] = 5e307
    r = situation_from_slice({}, {"M5": f}, AS_OF)
    rec = r["per_tf"]["M5"]["volatility"]
    assert rec["atr_state"] is None and math.isfinite(rec["atr"])


def test_timeframe_helpers_junk():
    assert _regime(frame(60), -5.0, "uptrend") == "unclear"
    assert _regime(frame(60), float("inf"), "uptrend") == "unclear"
    nan_swings = [{"kind": "high", "price": float("nan")},
                  {"kind": "high", "price": float("nan")},
                  {"kind": "low", "price": float("nan")},
                  {"kind": "low", "price": float("nan")}]
    assert _structure(frame(5), nan_swings) == "unclear"
    assert _structure(frame(5), [None, {"kind": "x"}]) == "unclear"
    for bad in (True, "3", 1.5, -1, 10**9, None):
        assert _atr(frame(), bad) == 0.0
        assert _swings(frame(), window=bad) == []
        assert _swings(frame(), limit=bad) == []
    for bad in ("structure", 5, ["moon"], [1]):
        with pytest.raises(ValueError):
            evaluate_timeframe("X", "M5", AS_OF, bad, {"M5": frame()})
    flat = frame(30, base=100.0)
    flat[["open", "high", "low", "close"]] = 100.0
    assert _swings(flat) == []


# 13 setup forgeable + atomic transition
def test_setup_forgeable_rejected():
    for kw in ({"formed_ts": None}, {"formed_ts": 0},
               {"state": "filled"}, {"history": "junk"},
               {"history": [{"state": "filled"}]},
               {"role_map": None}, {"role_map": {}},
               {"targets": None}, {"targets": (t for t in [4020.0])},
               {"targets": {4020.0: 1}}, {"direction": 1.0},
               {"direction": Decimal(1)}, {"direction": True},
               {"targets": [4020.0, 4020.0]}):
        with pytest.raises(ValueError):
            make_setup(**kw)


def test_transition_atomic_and_ts_rules():
    s = make_setup()
    before = (s.state, list(s.history))
    for ts in ("junk", pd.NaT, 0, None if False else
               pd.Timestamp("2025-01-01", tz="UTC")):
        with pytest.raises(ValueError):
            s.transition("formed", "x", ts)
        assert (s.state, s.history) == before
    with pytest.raises(ValueError):
        s.transition("formed", "", AS_OF)
    assert (s.state, s.history) == before
    s.transition("formed", "ok", pd.Timestamp("2026-12-01 01:00",
                                              tz="UTC"))
    assert s.state == "formed"


# 14 simulate honesty
def test_simulate_honest_expiry_and_forged():
    # Fill early, frame ends soon after: bars_held is actual, not 96.
    out = simulate_setup(make_setup(entry=4005.0, stop=3990.0,
                                    targets=[4100.0]),
                         AS_OF, {"M5": frame(10)}, forward=frame(0),
                         max_bars=96)
    assert out.filled and out.bars_held <= 10
    assert out.exit_ts is None or out.bars_held < 96
    with pytest.raises(ValueError):
        simulate_setup(None, AS_OF, {"M5": frame()}, forward=frame(0))
    with pytest.raises(ValueError):
        simulate_setup(make_setup(), AS_OF, {"M5": frame()},
                       forward=frame(0), max_bars=0.5)
    s = make_setup()
    s.stop = float("nan")
    with pytest.raises(ValueError):
        simulate_setup(s, AS_OF, {"M5": frame()}, forward=frame(0))
    assert make_setup(targets=[4030.0, 4020.0]).targets == [4020.0, 4030.0]
    s = make_setup(targets=[4020.0, 4030.0])
    s.targets = [4030.0, 4020.0]  # forged order: nearest still wins
    out = simulate_setup(s, AS_OF, {"M5": frame(500)}, forward=frame(0))
    assert out.exit != "target" or out.exit_price == 4020.0
    s = make_setup()
    s.direction = True
    with pytest.raises(ValueError):
        simulate_setup(s, AS_OF, {"M5": frame()}, forward=frame(0))
    s = make_setup()
    s.role_map = SimpleNamespace(entry_tf="W1")
    with pytest.raises(ValueError):
        simulate_setup(s, AS_OF, {"M5": frame()}, forward=frame(0))


def test_simulate_tiny_risk_finite_r_or_absent():
    idx = pd.date_range("2026-12-01", periods=3, freq="5min", tz="UTC")
    f = pd.DataFrame(
        {"open": [2e-300, 1e308, 1e308], "high": [3e-300, 1e308, 1e308],
         "low": [1e-300, 1e307, 1e307], "close": [2e-300, 1e308, 1e308],
         "volume": 1.0}, index=idx)
    s = make_setup(entry=2e-300, stop=1e-300, targets=[3e-300])
    out = simulate_setup(s, AS_OF, {"M5": f}, forward=frame(0))
    assert out.r_net is None or math.isfinite(out.r_net)


# 16 chart spec forged overlays/state
def test_chart_spec_forged_overlays_dropped():
    ts = pd.Timestamp("2026-12-01", tz="UTC")
    forged = [
        SimpleNamespace(kind="entry", timestamp=ts, price=True,
                        label="x", source="s", price_end=None),
        SimpleNamespace(kind="entry",
                        timestamp=pd.Timestamp("2027-01-01", tz="UTC"),
                        price=4005.0, label="x", source="s",
                        price_end=None),
        SimpleNamespace(kind="zone", timestamp=ts, price=4010.0,
                        label="x", source="s", price_end=4000.0),
        SimpleNamespace(kind="moon", timestamp=ts, price=4005.0,
                        label="x", source="s", price_end=None),
        SimpleNamespace(kind="entry", timestamp=ts, price=4005.0,
                        label="<b>x</b>", source="s", price_end=None),
    ]
    spec = build_chart_spec("X", "M5", AS_OF, frame(), snap(),
                            overlays=forged)
    kept = [o for o in spec.overlays if o.kind in ("entry", "zone",
                                                   "moon")]
    assert len(kept) == 1 and kept[0].price == 4005.0
    with pytest.raises(ValueError):
        build_chart_spec("X", "M5", AS_OF, frame(), None)
    st = snap()
    object.__setattr__(st, "swings", [{"kind": "high", "price": "x"},
                                      None, {"kind": "moon",
                                             "price": 1.0, "ts": ts}])
    object.__setattr__(st, "levels", "junk")
    spec = build_chart_spec("X", "M5", AS_OF, frame(), st)
    assert not any(o.kind.startswith("swing") for o in spec.overlays)
    with pytest.raises(ValueError):
        Overlay(kind="moon", timestamp=ts, price=1.0, label="x",
                source="s")


# 17 HTML injection
PAYLOAD = "<img src=x onerror=alert(1)>"


def test_render_chart_html_escapes(tmp_path):
    # Canonical instrument only (intel8): a payload symbol is a
    # named refusal, never an escaped title.  Free-text title /
    # overlay label still escape.
    with pytest.raises(ValueError):
        build_chart_spec(PAYLOAD, "M5", AS_OF, frame(), snap())
    spec = build_chart_spec("XAUUSD", "M5", AS_OF, frame(), snap(),
                            overlays=[Overlay(
                                kind="touch",
                                timestamp=pd.Timestamp("2026-12-01",
                                                       tz="UTC"),
                                price=4005.0, label=PAYLOAD, source="s")])
    spec.title = PAYLOAD
    p = tmp_path / "c.html"
    render_chart_html(spec, str(p), symbol="XAUUSD")
    html = p.read_text()
    assert PAYLOAD not in html and "&lt;img" in html


def test_render_index_and_bundle_escapes(tmp_path):
    bundle = SimpleNamespace(
        symbol=PAYLOAD, as_of=AS_OF, feed_snapshot_id=PAYLOAD,
        setup=SimpleNamespace(playbook=PAYLOAD),
        relationships=SimpleNamespace(plain_language=PAYLOAD))
    rec = {"page": 'x.html" onerror="alert(1)', "playbook": PAYLOAD,
           "direction": 1, "entry": 1.0, "stop": 0.5, "targets": [2.0],
           "formed_ts": PAYLOAD,
           "outcome": {"filled": False, "exit": PAYLOAD,
                       "r_net": None}}
    results = {"bad": SimpleNamespace(status="error", reason=PAYLOAD)}
    path = _render_index(tmp_path, bundle, results, [rec])
    html = pathlib.Path(path).read_text()
    assert PAYLOAD not in html and "&lt;img" in html
    assert 'onerror="alert' not in html

    setup = make_setup()
    setup.playbook = PAYLOAD
    b = SimpleNamespace(
        symbol=PAYLOAD, as_of=AS_OF, feed_snapshot_id=PAYLOAD,
        strategy_version=PAYLOAD, charts={}, setup=setup,
        outcome=SimpleNamespace(filled=False, fill_price=None,
                                exit_price=None, r_net=None,
                                exit="expired"),
        thesis=SimpleNamespace(formed=PAYLOAD, triggered=PAYLOAD,
                               confirms=PAYLOAD, invalidates=PAYLOAD),
        relationships=SimpleNamespace(plain_language=PAYLOAD))
    p = tmp_path / "b.html"
    render_bundle_page(b, str(p))
    html = p.read_text()
    assert PAYLOAD not in html and "&lt;img" in html
