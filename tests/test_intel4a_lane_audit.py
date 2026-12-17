"""Intel4 slice A audit: corrupt/stale/forged intelligence inputs
must fail closed, never read as no-signal / alignment / QA pass."""
import pathlib
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence.bundle import Bundle, Thesis
from goldenswing.intelligence.charts import (
    ChartSpec,
    Overlay,
    build_chart_spec,
    render_bundle_page,
    visual_qa,
)
from goldenswing.intelligence.data import (
    _aggregate,
    _load_oanda,
    exact_int,
    finite_number,
)
from goldenswing.intelligence.playbooks import (
    PlaybookResult,
    evaluate_playbook,
    market_states_for,
    migration_status,
    role_map_for,
)
from goldenswing.intelligence.relationships import explain_relationships
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import SimulatedOutcome, simulate_setup
from goldenswing.intelligence.situation import situation_from_slice
from goldenswing.intelligence.timeframe import TimeframeState, get_timeframe_snapshot

AS_OF = pd.Timestamp("2026-12-01 05:00", tz="UTC")
RM = TimeframeRoleMap("H4", "M5", "M15", "M5", "M5", "M5", "M5", "x")


def frame(n=60, start="2026-12-01", freq="5min", base=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + np.arange(n) * 0.5
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c + 0.2, "volume": 10.0}, index=idx)


def setup(**kw):
    a = {"setup_id": "s", "playbook": "p", "playbook_version": "v",
         "direction": 1, "entry": 4010.0, "stop": 4000.0,
         "targets": [4020.0], "role_map": RM,
         "formed_ts": pd.Timestamp("2026-12-01", tz="UTC")}
    a.update(kw)
    return Setup(**a)


def state(tf="M5", structure="uptrend", as_of=AS_OF, last=None,
          symbol="XAUUSD"):
    if last is None:
        # On-grid last bar (intel9b pin: the old default
        # stamped an H4 at 05:00, off its clock's grid).
        dur = {"D1": 1440, "H4": 240, "H2": 120, "H1": 60,
               "M30": 30, "M15": 15, "M5": 5, "M3": 3,
               "M1": 1}[tf]
        epoch = int(as_of.timestamp()) // (dur * 60) * (dur * 60)
        last = pd.Timestamp(epoch, unit="s", tz="UTC") \
            - pd.Timedelta(minutes=dur)
    return TimeframeState(
        symbol=symbol, timeframe=tf, as_of=as_of,
        last_close_ts=last, last_close=4000.0,
        # Regime the reader could mint for this structure
        # (intel9b pin: range structure carried trend regime).
        structure=structure,
        regime="range" if structure == "range" else "trend",
        atr=2.0, n_bars=60, data_quality="ok")


def kinds(states):
    return [r.kind for r in explain_relationships(states).relationships]


# 1 relationships: coherence, freshness, forged numbers, sequence
def test_relationships_incoherent_states_claim_nothing():
    old = state("H4", as_of=pd.Timestamp("2020-01-01", tz="UTC"),
                last=pd.Timestamp("2020-01-01", tz="UTC"))
    assert set(kinds({"H4": old, "M5": state()})) == {"stale_or_missing"}
    assert set(kinds({"H4": old, "H2": state("H2")})) == {
        "stale_or_missing"}
    fut = state("H4", last=AS_OF + pd.Timedelta(days=30))
    assert "sequence" not in kinds({"H4": fut, "M5": state()})
    assert "alignment" not in kinds({"H4": fut, "H2": state("H2")})
    assert set(kinds({"H4": state("H4", symbol="EURUSD"),
                      "M5": state()})) == {"stale_or_missing"}
    stale_last = state("H4", last=AS_OF - pd.Timedelta(days=2))
    assert set(kinds({"H4": stale_last, "M5": state()})) == {
        "stale_or_missing"}
    bad = state()
    for name, val in (("last_close", float("inf")), ("atr", -5.0),
                      ("n_bars", -1)):
        object.__setattr__(bad, name, val)
    assert set(kinds({"H4": state("H4"), "M5": bad})) == {
        "stale_or_missing"}


def test_sequence_not_fabricated_for_range_or_opposite():
    for hi, lo in (("range", "range"), ("uptrend", "downtrend"),
                   ("downtrend", "uptrend")):
        assert "sequence" not in kinds(
            {"H4": state("H4", hi), "M5": state("M5", lo)})
    # Legit sequence shapes still claim it.
    for hi, lo in (("uptrend", "uptrend"), ("uptrend", "range"),
                   ("range", "uptrend")):
        assert "sequence" in kinds(
            {"H4": state("H4", hi), "M5": state("M5", lo)})


# 2 evaluate_playbook corrupt/empty/future/stale is error
@pytest.mark.parametrize("fr", [
    frame(0), frame().assign(close=np.nan),
    frame(60, start="2027-01-01"), frame(60, start="2020-01-01"),
    frame(60, start="2026-12-01 00:03"),
    frame(300, freq="1min"),
])
def test_evaluate_playbook_bad_formation_frame_is_error(fr):
    r = evaluate_playbook("qm_m5", {"M5": fr}, {}, AS_OF)
    assert r.status == "error" and r.reason


def test_evaluate_playbook_sound_frame_not_error():
    r = evaluate_playbook("qm_m5", {"M5": frame()}, {}, AS_OF)
    assert r.status in ("no_signal", "evaluated")


# 3 simulate lookahead
def test_simulate_formed_after_as_of_refused():
    s = setup(formed_ts=AS_OF + pd.Timedelta(hours=1))
    with pytest.raises(ValueError):
        simulate_setup(s, AS_OF, {"M5": frame()},
                       forward=frame(3, start="2026-12-01 06:00"))


def test_simulate_forward_pre_as_of_gap_bar_ignored():
    closed = frame(60, base=4020.0).drop(frame(60, base=4020.0).index[6])
    gap = frame(1, start="2026-12-01 00:30", base=4010.0)
    gap.iloc[0] = [4010.0, 4025.0, 4005.0, 4020.0, 10.0]
    out = simulate_setup(setup(), AS_OF, {"M5": closed}, forward=gap)
    assert not out.filled and out.exit == "expired"


# 4 visual QA equality + unanchored overlays
def _qa(spec, fr, setup_obj=None):
    return visual_qa(SimpleNamespace(
        as_of=AS_OF, charts={"M5": spec}, frames={"M5": fr},
        setup=setup_obj))


def test_visual_qa_fabricated_candle_prices_fail():
    fr = frame()
    st = get_timeframe_snapshot("X", "M5", AS_OF, {"M5": fr})
    spec = build_chart_spec("X", "M5", AS_OF, fr, st)
    fab = [dict(c, open=3000.0, high=3001.0, low=2999.0,
                close=3000.5, volume=999999.0) for c in spec.candles]
    bad = ChartSpec(timeframe="M5", as_of=AS_OF, candles=fab,
                    overlays=[], title="t")
    assert not _qa(bad, fr).passed
    assert _qa(spec, fr).passed


def test_visual_qa_unanchored_setup_lines_and_level_fail():
    fr = frame()
    st = get_timeframe_snapshot("X", "M5", AS_OF, {"M5": fr})
    spec = build_chart_spec("X", "M5", AS_OF, fr, st)
    ov = [Overlay(k, fr.index[-1], p, k, "x") for k, p in
          (("entry", 4010.0), ("stop", 4000.0), ("target", 4020.0))]
    no_setup = ChartSpec(timeframe="M5", as_of=AS_OF,
                         candles=spec.candles, overlays=ov, title="t")
    assert not _qa(no_setup, fr, None).passed
    ancient = ChartSpec(
        timeframe="M5", as_of=AS_OF, candles=spec.candles, title="t",
        overlays=[Overlay("level", pd.Timestamp("2020-01-01", tz="UTC"),
                          float(fr["high"].iloc[0]), "lvl", "x")])
    assert not _qa(ancient, fr, setup()).passed


# 5 dedupe wild duplicate
def test_dedupe_wild_duplicate_dropped(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text(
        "ts,open,high,low,close,volume\n"
        "2026-12-01 00:00:00+00:00,4000,4001,3999,4000,10\n"
        "2026-12-01 00:00:00+00:00,4000,100000,1,4000.5,10\n"
        "2026-12-01 00:05:00+00:00,4001,4002,4000,4001,10")
    out = _load_oanda(p)
    assert out["high"].max() < 5000 and out["low"].min() > 3000


# 6 off-grid / overlap / partial aggregation
def test_snapshot_offgrid_and_overlap_not_ok():
    off = get_timeframe_snapshot(
        "X", "M5", AS_OF, {"M5": frame(60, start="2026-12-01 00:03")})
    assert off.data_quality != "ok"
    over = get_timeframe_snapshot(
        "X", "M5", AS_OF, {"M5": frame(300, freq="1min")})
    assert over.data_quality != "ok"


def test_aggregate_partial_closed_window_absent():
    one = frame(1, start="2026-12-01 03:00", freq="1h")
    agg = _aggregate(one, "24h", 1440, AS_OF + pd.Timedelta(days=1))
    assert len(agg) == 0
    full = frame(24, freq="1h")
    agg = _aggregate(full, "24h", 1440,
                     pd.Timestamp("2026-12-02", tz="UTC"))
    assert len(agg) == 1


# 7 magnitude cap
def test_magnitude_cap_setup_state_snapshot():
    with pytest.raises(ValueError):
        setup(entry=1e308, stop=5e307, targets=[1.5e308])
    idx = frame().index
    closes = np.linspace(1e308, 1.2e308, 60)
    huge = pd.DataFrame(
        {"open": closes, "high": closes * 1.01, "low": closes * 0.99,
         "close": closes, "volume": 1e308}, index=idx)
    st = get_timeframe_snapshot("X", "M5", AS_OF, {"M5": huge})
    assert st.data_quality == "missing"


# 8 migration forgery + shared role map
def test_migration_forged_result_not_migrated():
    s = setup(playbook="other")
    for stt in ("formed", "refined", "armed", "triggered",
                "candidate", "approved", "order_pending", "filled",
                "managed", "closed"):
        s.transition(stt, "x", s.formed_ts)
    with pytest.raises(ValueError):
        PlaybookResult(name="qm_m5", status="evaluated",
                       role_map=role_map_for("qm_m5"), setup=s,
                       n_candidates=0)
    r = PlaybookResult(name="qm_m5", status="no_signal",
                       role_map=role_map_for("qm_m5"))
    object.__setattr__(r.role_map, "entry_tf", "W1")
    assert migration_status({"qm_m5": r})["n_migrated"] == 0
    # Forging the returned map must not poison the canonical one.
    assert role_map_for("qm_m5").entry_tf == "M5"
    assert role_map_for("qm_m5") is not role_map_for("qm_m5")


def test_result_as_dict_forged_evaluated_is_error():
    r = PlaybookResult(name="qm_m5", status="no_signal",
                       role_map=role_map_for("qm_m5"))
    r.status = "evaluated"
    assert r.as_dict()["status"] == "error"


# 9 aliasing
def test_aliasing_state_setup_bundle():
    sw = [{"ts": AS_OF, "price": 4001.0, "kind": "high"}]
    st = TimeframeState(
        symbol="X", timeframe="M5", as_of=AS_OF, last_close_ts=AS_OF,
        last_close=4000.0, structure="uptrend", regime="trend",
        atr=1.0, swings=sw, n_bars=1)
    sw[0]["price"] = float("inf")
    assert st.swings[0]["price"] == 4001.0
    hist = [{"state": "observed",
             "ts": pd.Timestamp("2026-12-01", tz="UTC").isoformat(),
             "reason": "x"}]
    s = setup(history=hist)
    hist.append({"state": "closed", "ts": hist[0]["ts"],
                 "reason": "y"})
    assert len(s.history) == 1 and s.state == "observed"


def test_market_states_cache_object_aliasing():
    fr = frame(60)
    a = market_states_for("M5", fr)
    orig = a[0].close
    a[0].close = -999999.0
    b = market_states_for("M5", fr)
    assert b[0].close == orig and b[0] is not a[0]


# 10 situation insufficient bars
@pytest.mark.parametrize("n", [1, 2, 5, 15])
def test_situation_few_bars_not_ok(n):
    fr = frame(n, start=str(AS_OF - pd.Timedelta(minutes=5 * n)))
    rec = situation_from_slice({}, {"M5": fr}, AS_OF)["per_tf"]["M5"]
    assert rec["data_quality"] != "ok"
    assert rec["volatility"]["atr_state"] is None


# 11 numpy scalar exactness
def test_np_bool_and_numpy_numbers():
    assert exact_int(np.bool_(True), 0, 10) is None
    assert exact_int(np.int64(3), 0, 10) == 3
    assert finite_number(np.bool_(True)) is None
    assert finite_number(np.int64(4000)) == 4000.0
    assert finite_number(np.float32(4000)) == 4000.0
    with pytest.raises(ValueError):
        setup(direction=np.bool_(True))
    with pytest.raises(ValueError):
        simulate_setup(setup(), AS_OF, {"M5": frame()},
                       forward=frame(0), max_bars=np.bool_(True))


# 12 bundle validation + aliasing
def _bundle(**kw):
    a = {"symbol": "XAUUSD", "as_of": AS_OF,  # intel9b symbol pin
         "feed_snapshot_id": "f",
         "charts": {}, "thesis": Thesis("a", "b", "c", "d"),
         "role_map": RM, "strategy_version": "v", "setup": setup(),
         "relationships": SimpleNamespace(
             as_dict=lambda: {"x": 1}, plain_language="r"),
         "states": {"M5": state()}, "frames": {},
         "outcome": SimulatedOutcome(False, None, None, "expired",
                                     None, None, None),
         "setups": [{"playbook": "p"}]}
    a.update(kw)
    return Bundle(**a)


def test_bundle_junk_refused_and_record_not_aliased():
    with pytest.raises(ValueError):
        Thesis("", "", "", "")
    for kw in ({"symbol": 123}, {"feed_snapshot_id": None},
               {"strategy_version": object()},
               {"thesis": SimpleNamespace(
                   formed="", triggered="", confirms="",
                   invalidates="", as_dict=dict)},
               {"states": {"M5": object()}},
               {"relationships": object()}):
        with pytest.raises(ValueError):
            _bundle(**kw)
    b = _bundle()
    rec = b.run_record()
    rec["setups"][0]["playbook"] = "MUTATED"
    assert b.setups[0]["playbook"] == "p"
    b.symbol = 123  # forged after construction
    with pytest.raises(ValueError):
        b.run_record()


# 13 render sanitizes forged setup/outcome, names empty charts
def test_render_forged_setup_outcome_not_claimed(tmp_path):
    fake = SimpleNamespace(
        charts={}, symbol="<b>X</b>", as_of=AS_OF,
        feed_snapshot_id="f", strategy_version="v",
        setup=SimpleNamespace(playbook="p", setup_id="s",
                              direction=True, entry=float("inf"),
                              stop="x", targets=[True], role_map=RM),
        outcome=SimpleNamespace(filled=True, fill_price=1,
                                exit="target", exit_price=2,
                                r_net=float("inf")),
        thesis=Thesis("a", "b", "c", "d"),
        relationships=SimpleNamespace(plain_language="r"))
    txt = pathlib.Path(render_bundle_page(
        fake, str(tmp_path / "x.html"))).read_text()
    assert "direction LONG" not in txt
    assert "filled at" not in txt
    assert "no charts" in txt.lower()
