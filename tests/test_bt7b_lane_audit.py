"""bt7 slice B audit: episode_replay / real_trader, fresh shapes.

Defects probed on base c3021c2 (beyond bt6): a single forged
thesis_invalidated event / one terminal handoff final / thin
hot-scalp exhibits / junk signal chains each minted DEMONSTRATED
or ACCOUNTED, and a forged forecast leg crashed _verdicts (or
minted DEMONSTRATED for any date); _ts accepted unicode digits,
surrounding whitespace/newlines and a +00:60 offset respelling;
conflicting forecast duplicates (same cadence/bar/avail, different
close/ranks) both admitted and empty horizon entries passed;
respelled signal duplicates double-counted, float direction and
999999R / score 1e9 filled; render_markdown interpolated leg
fields raw (heading/HTML/unicode-separator injection) and crashed
on missing keys; load_episode followed symlinks, accepted NaN
constants and hung on a FIFO; hot-scalp exhibit ids traversed the
workdir and junk exhibits crashed the leg; the replay executor
applied an SL then reported a failed modify, positions() aliased
live state, epsilon SL/TP geometry placed; real_trader filled
through masked arrays and epsilon POI bands, epsilon-ATR sweeps
minted, a TOCTOU preset flipped after validation, and
format_report rendered impossible arithmetic (win% 999, avgR
mismatch, PF/$ sign disagreement, feasible > all) plus raw
markdown injection via engine/rejects.
"""
import copy
import os
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

import goldenswing.backtest.episode_replay as er
from goldenswing.backtest.episode_replay import (
    Tape,
    _ReplayExecutor,
    _ts,
    _verdicts,
    forecast_records,
    hot_scalp_leg,
    load_episode,
    render_markdown,
    run_all,
    signal_chain_leg,
)
from goldenswing.backtest.real_trader import (
    detect_sweep,
    format_report,
    limit_fill_scan,
    run_real_trader_backtest,
)
from goldenswing.live.multitf import TimeframeConfig

# ---------------------------------------------------------- verdicts

def test_forged_thin_verdict_legs_mint_nothing():
    v = _verdicts({"name": "x", "legs": {"thesis": {
        "events": [{"event": "thesis_invalidated",
                    "record_ts": "2026-01-01T00:00:00Z",
                    "reason": "because", "thesis_id": "thesis-1"}],
        "live_events": []}}})
    assert v["WS1 thesis revision"]["verdict"] == "NOT DEMONSTRATED"
    v = _verdicts({"name": "x", "legs": {"handoff": {
        "finals": {"s1": {"terminal": True, "stage": "filled"}},
        "orders_placed": 0}}})
    assert v["WS3 H1 handoff"]["verdict"] != "DEMONSTRATED"
    hs = {"exhibits": [
        {"id": "A", "event": "candidate", "plan_kind": "x",
         "legs": [{"price": 1, "verdict": "selected", "net_rr": 9}]},
        {"id": "B", "event": "candidate_blocked",
         "reason_code": "geometry.below_planned_floor",
         "legs": [{"price": 1, "verdict": "rejected",
                   "net_rr": 1.0}]}],
        "geometry_blocked_by_direction": {},
        "geometry_blocked_total": 0}
    v = _verdicts({"name": "x", "legs": {"hot_scalp": hs}})
    assert v["WS2 Hot Scalp targets"]["verdict"] != "DEMONSTRATED"
    v = _verdicts({"name": "x", "legs": {"signals": {
        "filled": 1, "rejected": 0, "accepted_unfilled": 0,
        "unaccounted": 0, "filled_r_sum": 999, "chains": [{}]}}})
    assert next(iter(v.values()))["verdict"] != "ACCOUNTED"
    # empty signals leg is not ACCOUNTED either
    v = _verdicts({"name": "x", "legs": {"signals": {
        "filled": 0, "rejected": 0, "accepted_unfilled": 0,
        "unaccounted": 0, "filled_r_sum": 0.0, "chains": []}}})
    assert next(iter(v.values()))["verdict"] != "ACCOUNTED"


def test_forged_forecast_verdict_no_crash_no_mint():
    leg = {"centerpiece_forecast": {
        "forecast_bar_ts": "2026-11-03T17:00:00+00:00",
        "forecast_input_cutoff_ts": "2026-11-03T18:00:00+00:00",
        "forecast_generated_ts": "2026-11-03T17:00:00+00:00",
        "forecast_available_ts": "2026-11-03T18:51:56+00:00"},
        "visible_at_bar_time": False, "visible_at_1852": True}
    v = _verdicts({"name": "x", "legs": {"forecast": leg}})
    assert v["Timestamp law / forecast availability"]["verdict"] \
        != "DEMONSTRATED"  # missing operational/as_of_bar: no crash
    any_date = copy.deepcopy(leg)
    any_date["centerpiece_forecast"].update(
        forecast_bar_ts="2020-01-01T00:00:00+00:00",
        forecast_input_cutoff_ts="2020-01-01T01:00:00+00:00",
        forecast_generated_ts="2020-01-01T00:00:00+00:00",
        forecast_available_ts="2020-01-01T02:00:00+00:00")
    any_date.update(operational={
        "hours_available_before_0600_scan": 999},
        as_of_bar={"realized_12h_run_up": 5.0},
        visible_at_scan_0600=True)
    v = _verdicts({"name": "x", "legs": {"forecast": any_date}})
    assert v["Timestamp law / forecast availability"]["verdict"] \
        != "DEMONSTRATED"


# ------------------------------------------------------------ stamps

def test_ts_respellings_refused():
    for bad in ("٢٠٢٦-01-01T00:00:00Z", "\n2026-01-01T00:00:00Z\n",
                " 2026-01-01T00:00:00Z", "2026-01-01T00:00:00+00:60",
                "2026-01-01T00:00:00+15:00", "0001-01-01T00:00:00Z",
                "9999-01-01T00:00:00Z",
                "2026-01-01T00:00:00.1234567Z"):
        with pytest.raises(ValueError):
            _ts(bad)
    assert _ts("2026-11-03 13:00:00+00:00").hour == 13
    assert _ts("2026-11-03T13:00:00Z").hour == 13


def test_forecast_conflicting_duplicate_and_empty_horizon():
    f = {"cadence": "H1", "close": 100.0,
         "horizons": {"24": {"up": 60.0}}, "alert_fired": False,
         "generated_at": "2026-01-01T00:00:00Z",
         "bar_time": "2026-01-01T00:00:00Z",
         "journal_ts": "2026-01-01T02:00:00Z"}
    conflict = dict(f, close=200.0, horizons={"24": {"up": 1.0}})
    assert forecast_records({"forecasts": [f, conflict]}) == []
    empty = dict(f, horizons={"24": {"up": 60.0}, "12": {}})
    assert forecast_records({"forecasts": [empty]}) == []
    assert len(forecast_records({"forecasts": [f]})) == 1


def test_signal_respelled_dup_float_dir_impossible_r():
    s = {"playbook": "p", "direction": 1, "entry": 100.0,
         "score": 70.0, "ts": "2026-01-01T00:00:00Z",
         "decision": "accepted"}
    p = {"playbook": "p", "direction": 1, "entry": 100.0,
         "exit": 110.0, "r_net": 1.0, "pnl_money": 10.0,
         "open_ts": "2026-01-01T00:10:00Z",
         "close_ts": "2026-01-01T01:00:00Z"}
    respelled = dict(s, ts="2026-01-01 00:00:00+00:00", entry=100)
    _r, facts = signal_chain_leg(
        {"signals": [s, respelled], "trade_pairs": [p]})
    assert facts["filled"] == 1 and facts["accepted_unfilled"] == 0
    _r, facts = signal_chain_leg(
        {"signals": [dict(s, direction=1.0)],
         "trade_pairs": [dict(p, direction=1.0)]})
    assert facts["filled"] == 0 and facts["unaccounted"] == 1
    _r, facts = signal_chain_leg(
        {"signals": [s],
         "trade_pairs": [dict(p, r_net=999999.0, pnl_money=1.0)]})
    assert facts["filled"] == 0
    _r, facts = signal_chain_leg(
        {"signals": [dict(s, score=1e9)], "trade_pairs": [p]})
    assert facts["filled"] == 0 and facts["unaccounted"] == 1


# ------------------------------------------------- files / exhibits

def test_load_episode_symlink_nan_fifo_refused(tmp_path,
                                                monkeypatch):
    outside = tmp_path / "outside.json"
    outside.write_text('{"title": "secret"}', encoding="utf-8")
    eps = tmp_path / "eps"
    eps.mkdir()
    (eps / "centerpiece.json").symlink_to(outside)
    monkeypatch.setattr(er, "EPISODES_DIR", eps)
    with pytest.raises(ValueError):
        load_episode("centerpiece")
    (eps / "centerpiece.json").unlink()
    (eps / "centerpiece.json").write_text(
        '{"title": NaN}', encoding="utf-8")
    with pytest.raises(ValueError):
        load_episode("centerpiece")
    (eps / "centerpiece.json").unlink()
    os.mkfifo(eps / "centerpiece.json")
    with pytest.raises(ValueError):
        load_episode("centerpiece")


def _exhibit(ex_id):
    return {"id": ex_id, "setup_id": "s1", "journal_facts": "j",
            "setup": {"direction": 1, "zone_low": 90.0,
                      "zone_high": 110.0, "symbol": "XAUUSD"},
            "frames": {"M1": {"end": "2026-01-01T00:00:00Z",
                              "count": 5, "base": 100.0},
                       "M15": {"end": "2026-01-01T00:00:00Z",
                               "count": 5, "lo": 99.0, "hi": 101.0},
                       "M5_end": "2026-01-01T00:00:00Z"},
            "creation_end": "2026-01-01T00:00:00Z",
            "creation_highs": [101.0, 102.0],
            "touch_highs": [101.0, 102.0], "ticks": []}


def test_hot_scalp_traversal_id_and_junk_absent(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _rows, facts = hot_scalp_leg(
        {"name": "x", "hot_scalp_exhibits": [_exhibit("../escape"),
                                             _exhibit("A")]},
        work)
    assert facts["exhibits"] == []
    assert not (tmp_path / "escape.sqlite").exists()
    assert list(tmp_path.rglob("*.sqlite")) == []


# ---------------------------------------------------------- executor

def test_replay_executor_atomic_modify_aliasing_epsilon():
    ex = _ReplayExecutor()
    req = NS(alert_id="a", symbol="XAUUSD", direction=1,
             volume=0.02, entry_ref=100.0, order_price=100.0,
             stop_loss=90.0, take_profit=120.0, magic=1)
    placed = ex.place_order(req)
    assert placed.ok
    # failed modify must not half-apply the SL
    assert not ex.modify_sl(placed.ticket, 95.0, tp=80.0).ok
    assert ex.positions()[0].sl == 90.0
    # positions() hands out copies, not live state
    ex.positions()[0].volume = 999.0
    ex.positions()[0].sl = 1.0
    assert ex.positions()[0].volume == 0.02
    assert ex.positions()[0].sl == 90.0
    # epsilon geometry / junk symbol / absurd volume refused
    for junk in (NS(alert_id="a", symbol="XAUUSD", direction=1,
                    volume=0.02, entry_ref=100.0, order_price=100.0,
                    stop_loss=100.0 - 1e-12,
                    take_profit=100.0 + 1e-12, magic=1),
                 NS(alert_id="a", symbol="X\n## forged", direction=1,
                    volume=0.02, entry_ref=100.0, order_price=100.0,
                    stop_loss=90.0, take_profit=120.0, magic=1),
                 NS(alert_id="a", symbol="XAUUSD", direction=1,
                    volume=1e308, entry_ref=100.0, order_price=100.0,
                    stop_loss=90.0, take_profit=120.0, magic=1)):
        assert not _ReplayExecutor().place_order(junk).ok


def test_tape_nested_aliasing_snapshot():
    rec = {"available_ts": "2026-01-01T01:00:00Z",
           "nested": {"v": 1}, "lst": [1]}
    tape = Tape([rec])
    rec["nested"]["v"] = 999
    rec["lst"].append(2)
    view = tape.view("2026-01-01T02:00:00Z")
    assert view[0]["nested"]["v"] == 1 and view[0]["lst"] == [1]
    view[0]["nested"]["v"] = 5
    assert tape.view("2026-01-01T02:00:00Z")[0]["nested"]["v"] == 1


# ------------------------------------------------------------ render

def test_render_markdown_leg_injection_and_missing_keys():
    res = {"name": "x",
           "title": "t\u2028## forged <img src=x onerror=alert(1)>",
           "window": {"start": "a", "end": "b"},
           "justification": ["j"],
           "legs": {
               "forecast": {"centerpiece_forecast": {
                   "forecast_bar_ts": "a\n## forged",
                   "forecast_input_cutoff_ts": "b",
                   "forecast_generated_ts": "c",
                   "forecast_available_ts": "d"},
                   "as_of_bar": {"claim": "x\n## y",
                                 "realized_12h_run_up": 1,
                                 "realized_12h_ret_pct": 2},
                   "operational": {
                       "available_from": "e",
                       "hours_available_before_0600_scan": 1}},
               "handoff": {"finals": {"s\n## forged|": {
                   "stage": "x\n## y", "history": ["a\n## z"]}},
                   "orders_placed": 0},
               "hot_scalp": {"exhibits": [{
                   "id": "A\n## forged", "setup_id": "s|1",
                   "journal_facts": "f\n## g", "event": "candidate",
                   "plan_kind": "p", "legs": []}]},
               "thesis": {"events": [{"event": "e\n## forged"}]}},
           "stage_table": [], "verdicts": {}, "residuals": []}
    md = render_markdown([res])
    assert "\n## forged" not in md and "\n## y" not in md
    assert "<img" not in md and "\u2028" not in md
    # missing leg keys render absent, never crash
    md = render_markdown([{
        "name": "x", "title": "t", "window": {},
        "justification": [],
        "legs": {"forecast": {"centerpiece_forecast": {}},
                 "handoff": {"finals": {"s": {}}},
                 "hot_scalp": {"exhibits": [{}]},
                 "thesis": {}},
        "stage_table": [], "verdicts": {}, "residuals": []}])
    assert "Episode" in md


# --------------------------------------------------------- real_trader

def test_limit_fill_masked_and_epsilon_poi_refused():
    o = np.ma.array([100.0, 100.0], mask=[False, True])
    h = np.ma.array([101.0, 101.0], mask=[False, True])
    low = np.ma.array([99.0, 90.0], mask=[False, True])
    v = np.array([True, True])
    assert limit_fill_scan(o, h, low, v, start=0, last=1,
                           direction=1, limit=95.0, poi_top=96.0,
                           poi_bottom=94.0) == (None, True)
    assert limit_fill_scan([100.0], [101.0], [99.0], [True],
                           start=0, last=0, direction=1,
                           limit=100.0, poi_top=100.0 + 1e-12,
                           poi_bottom=100.0 - 1e-12) == (None, True)
    assert limit_fill_scan([100.0], [101.0], [94.0], [True],
                           start=0, last=0, direction=1,
                           limit=95.0, poi_top=96.0,
                           poi_bottom=94.0) == (0, False)


def test_detect_sweep_epsilon_atr_refused():
    idx = pd.date_range("2026-01-01", periods=3, freq="1h",
                        tz="UTC")
    bars = pd.DataFrame(
        {"open": [100.0] * 3, "high": [101.0] * 3,
         "low": [89.9999999999, 100.0, 100.0],
         "close": [100.0] * 3}, index=idx)
    assert detect_sweep(bars, [90.0], 1, 1e-12) is None
    bars2 = bars.copy()
    bars2.loc[idx[0], "low"] = 89.0
    assert detect_sweep(bars2, [90.0], 1, 1.0) is not None


def _slice(**kw):
    d = {"total_trades": 10, "win_rate": 50.0, "total_R": 5.0,
         "avg_R": 0.5, "max_drawdown_R": 1.0, "profit_factor": 2.0,
         "dollar_pnl": 0.6}
    d.update(kw)
    return d


def _zero():
    return _slice(total_trades=0, win_rate=0.0, total_R=0.0,
                  avg_R=0.0, max_drawdown_R=0.0, profit_factor=0.0,
                  dollar_pnl=0.0)


def _report_base():
    return {
        "preset": {"bias_tf": "H4", "zone_tf": "H1",
                   "trigger_tf": "M15", "swing_n": 3},
        "engine": "real_trader_v1", "n_trigger_bars": 100,
        "evaluated_bars": 90, "start_balance": 12.0,
        "risk_pct": 0.01, "risk_money": 0.12, "cost_per_oz": 0.45,
        "slippage_per_oz": 0.0, "summary": _slice(),
        "feasible_1unit": _zero(),
        "by_direction": {"long": _slice(), "short": _zero()},
        "by_killzone": {k: _zero() for k in
                        ("Asia", "London KZ", "NY KZ", "Off-KZ")},
        "by_session": {k: _zero() for k in
                       ("Asia", "London", "Overlap", "NY")},
        "by_regime": {"trend": _slice(), "range": _zero()},
        "by_amd": {"manipulation_to_distribution": _slice()},
        "rejects": {}, "veto_enabled": True, "veto_blocked": 0,
        "veto_blocked_by_direction": {}}


def test_format_report_impossible_arithmetic_refused():
    # killzone/session slices must also sum to ALL in honest base:
    base = _report_base()
    base["by_killzone"]["Asia"] = _slice()
    base["by_session"]["Asia"] = _slice()
    assert "ALL" in format_report(copy.deepcopy(base))
    muts = [
        lambda r: r["summary"].update(win_rate=999.0),
        lambda r: r["summary"].update(win_rate=33.3),
        lambda r: r["summary"].update(avg_R=99.0),
        lambda r: r["summary"].update(profit_factor=0.5),
        lambda r: r["summary"].update(dollar_pnl=-99.0),
        lambda r: r["summary"].update(total_trades=0),
        lambda r: r["summary"].update(max_drawdown_R=-5.0),
        lambda r: r["feasible_1unit"].update(
            total_trades=999, win_rate=50.0, total_R=5.0,
            avg_R=5.0 / 999, dollar_pnl=0.6),
        lambda r: r["by_direction"]["short"].update(
            total_trades=5, win_rate=40.0, total_R=1.0,
            avg_R=0.2, dollar_pnl=0.12),
        lambda r: r.update(engine="x\n## forged | <script>"),
        lambda r: r.update(rejects={"x\n## forged": 3}),
        lambda r: r.update(risk_money=999.0),
        lambda r: r.update(evaluated_bars=10 ** 9),
    ]
    for mut in muts:
        r = copy.deepcopy(base)
        mut(r)
        with pytest.raises(ValueError):
            format_report(r)


def test_preset_toctou_snapshot_and_risk_overflow():
    idx = pd.date_range("2026-01-05", periods=200, freq="15min",
                        tz="UTC")
    flat = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5,
         "close": 100.0}, index=idx)
    frames = {"H4": flat.copy(), "H1": flat.copy(),
              "M15": flat.copy()}
    preset = TimeframeConfig("H4", "H1", "M15", swing_n=3)

    class FlipPreset:
        zone_tf = "H1"
        trigger_tf = "M15"
        swing_n = 3
        veto_tf = None
        veto_tf2 = None

        def __init__(self):
            self.n = 0

        @property
        def bias_tf(self):
            self.n += 1
            return "H4" if self.n == 1 else "M1"

    res = run_real_trader_backtest(frames, FlipPreset())
    assert res["preset"]["bias_tf"] == "H4"
    with pytest.raises(ValueError):
        run_real_trader_backtest(frames, preset,
                                 start_balance=1e308, risk_pct=1.0)


# ----------------------------------------------------------- rehearsal

def test_composed_honest_episode_and_forged_twin(tmp_path):
    results = run_all(tmp_path)
    center = results[0]
    verdicts = {k: v["verdict"]
                for k, v in center["verdicts"].items()}
    assert verdicts["WS1 thesis revision"] == "DEMONSTRATED"
    assert verdicts["WS2 Hot Scalp targets"] == "DEMONSTRATED"
    assert verdicts["Timestamp law / forecast availability"] \
        == "DEMONSTRATED"
    assert verdicts["Signal chains (centerpiece)"] == "ACCOUNTED"
    # honest handoff ends one armed instance: PARTIAL, not dressed
    assert verdicts["WS3 H1 handoff"] == "PARTIAL"
    md = render_markdown(results)
    assert "DEMONSTRATED" in md
    # forged twin: same shape, invented legs -> mints nothing
    twin = {"name": "centerpiece", "legs": {
        "thesis": {"events": [{"event": "thesis_invalidated"}],
                   "live_events": []},
        "handoff": {"finals": {"s": {"terminal": True,
                                     "stage": "filled"}},
                    "orders_placed": 0},
        "signals": {"filled": 3, "rejected": 0,
                    "accepted_unfilled": 0, "unaccounted": 0,
                    "filled_r_sum": 99.0, "chains": [{}, {}, {}]}}}
    forged = _verdicts(twin)
    assert all(v["verdict"] not in ("DEMONSTRATED", "ACCOUNTED")
               for v in forged.values())
    # honest real-trader report still renders end to end
    idx = pd.date_range("2026-01-05", periods=200, freq="15min",
                        tz="UTC")
    flat = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5,
         "close": 100.0}, index=idx)
    frames = {"H4": flat.copy(), "H1": flat.copy(),
              "M15": flat.copy()}
    res = run_real_trader_backtest(
        frames, TimeframeConfig("H4", "H1", "M15", swing_n=3))
    assert "Real-Trader" in format_report(res)
