"""bt6 slice A audit: harness/fills/episode/simulate.

Defects probed on base 5e2ce0c: lying int/float/str/list/dict/
DataFrame subclasses minted direction/prices/targets/fills, a
lying ExitConfig.usable() banked partial_frac=5 at negative cost,
outcome signal aliasing let caller mutation rewrite metrics,
scalp booked
truncated-horizon timeouts, behind-entry pools re-planned to a
farther target, -451R friction, negative stops and 6-week gaps;
real_trader silently dropped corrupt pools/candidates, epsilon
stop_dist minted target R, epsilon FVGs; episode forecast
duplicates/respelled horizons double-counted, duplicate signal
chains double-summed R, junk hot-scalp exhibits crashed, forged
verdict legs read DEMONSTRATED, replay executor close/modify
lied success without touching positions; intelligence simulate
booked a target on the fill bar (high may precede the limit
touch) and conflicting forward duplicates were silently dropped.
"""
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.backtest.episode_replay import (
    Tape,
    _ReplayExecutor,
    _ts,
    _verdicts,
    forecast_records,
    hot_scalp_leg,
    render_markdown,
    signal_chain_leg,
)
from goldenswing.backtest.harness import (
    ExitConfig,
    Outcome,
    book_metrics,
    build_book,
    simulate_signal,
    simulate_signal_v2,
    slice_stats,
)
from goldenswing.backtest.real_trader import (
    _select_target,
    detect_sweep,
    find_fvgs,
    format_report,
)
from goldenswing.intelligence import roles
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import (
    SimulatedOutcome,
    simulate_setup,
)
from goldenswing.modes.simulate import simulate_scalp

COLS = ["open", "high", "low", "close"]
ROWS = [(100, 101, 99, 100), (100, 105, 95, 102),
        (102, 121, 101, 120), (120, 121, 119, 120)]


def df(rows=ROWS, idx=None):
    return pd.DataFrame(rows, columns=COLS, index=idx, dtype=float)


def sig(**kw):
    base = {"index": 0, "timestamp": None, "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 90.0, "targets": [120.0], "atr": 5.0}
    base.update(kw)
    return NS(**base)


class LyingInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


class LyingFloat(float):
    def __float__(self):
        return 999.0


class LyingStr(str):
    def strip(self, *a):
        return "2026-01-01T00:00:00Z"


class LyingList(list):
    def __iter__(self):
        return iter([120.0])


class LyingDict(dict):
    def __contains__(self, k):
        return True

    def get(self, k, d=None):
        return "2026-01-01T00:00:00Z" if k == "available_ts" else d

    def __getitem__(self, k):
        if k == "available_ts":
            return "2026-01-01T00:00:00Z"
        return super().__getitem__(k)


# ---------------------------------------------------------------- harness
def test_lying_scalars_read_underlying_never_mint():
    # direction underlying 2 is not +/-1, however __eq__ lies
    assert simulate_signal(df(), sig(direction=LyingInt(2))) is None
    assert simulate_signal(df(), sig(direction=LyingInt(1))) is not None
    # invalidation underlying 90, __float__ claims 999 (wrong side)
    out = simulate_signal(df(), sig(invalidation=LyingFloat(90.0)))
    assert out is not None and out.r_net == pytest.approx(1.955)
    # cost underlying 0.45, not 999 (friction would refuse)
    assert simulate_signal(df(), sig(),
                           cost=LyingFloat(0.45)) is not None
    # targets stored [1.0] behind entry; __iter__ claims [120]
    assert simulate_signal(
        df(), sig(targets=LyingList([1.0]))) is None
    assert _ts(LyingStr("2030-01-01T00:00:00Z")).year == 2030


def test_lying_dataframe_and_exitconfig_refused():
    class LyingDF(pd.DataFrame):
        @property
        def _constructor(self):
            return LyingDF

        def __getitem__(self, key):
            if key == "high":
                return pd.Series([101, 200, 200, 200],
                                 index=self.index, dtype=float)
            return super().__getitem__(key)

    assert simulate_signal(LyingDF(ROWS, columns=COLS, dtype=float),
                           sig()) is None
    assert simulate_signal(df(), sig()) is not None

    class LyingExit(ExitConfig):
        def usable(self):
            return True

    ex = LyingExit()
    ex.partial_frac = 5.0
    ex.cost = -10.0
    assert simulate_signal_v2(df(ROWS * 30), sig(), ex) is None
    assert simulate_signal_v2(df(ROWS * 30), sig(),
                              ExitConfig()) is not None


def test_outcome_signal_snapshot_and_forged_rows():
    s = sig()
    out = simulate_signal(df(), s)
    s.score = float("nan")
    s.index = 999
    s.targets.append(1.0)
    assert book_metrics([out], 1.0)["trades"] == 1
    assert out.signal.index == 0 and out.signal.targets == [120.0]
    # exact equal-copy duplicates count once (bt5a semantics:
    # a different R on the same bars is a different outcome)
    o1 = Outcome(sig(score=70.0), 1, 2, "target", 1.0, 2)
    o2 = Outcome(sig(score=70.0), 1, 2, "target", 1.0, 2)
    assert book_metrics([o1, o2], 1.0)["trades"] == 1
    assert slice_stats([o1, o2])["n"] == 1
    assert len(build_book([o1, o2], 60.0)) == 1
    # unknown exit reason / non-bool flags are forged rows
    bad = Outcome(sig(index=10), 11, 12, "moon", 5.0, 2)
    bad2 = Outcome(sig(index=20), 21, 22, "target", 5.0, 2,
                   partial_taken="yes")
    assert book_metrics([bad, bad2], 1.0)["trades"] == 0


# ------------------------------------------------------------------- scalp
def _scalp_df(rows=ROWS, idx=None):
    if idx is None:
        idx = pd.date_range("2026-01-01", periods=len(rows),
                            freq="5min", tz="UTC")
    return df(rows, idx)


def test_scalp_truncated_behind_friction_negative_stop():
    # horizon never reached and no exit: unmeasured, not timeout
    flat = [(100, 101, 99, 100)] * 4
    assert simulate_scalp(_scalp_df(flat), sig(), horizon=8) is None
    assert simulate_scalp(_scalp_df(), sig(), horizon=2) is not None
    # a pool behind the fill is spent; never re-plan to farther pool
    assert simulate_scalp(_scalp_df(), sig(targets=[95.0, 120.0]),
                          horizon=2) is None
    # friction: cost >> risk booked -451R
    tiny = [(100, 101, 99, 100), (100, 100.01, 99.999, 100),
            (100, 101, 99, 100)]
    assert simulate_scalp(
        _scalp_df(tiny),
        sig(invalidation=99.999, targets=[100.01], atr=0.0),
        horizon=2, stop_buffer_atr=0.0) is None
    # buffered stop at/below zero is not a price
    assert simulate_scalp(_scalp_df(), sig(invalidation=1.0,
                                           atr=1000.0),
                          horizon=2) is None


def test_scalp_clock_signal_bar_and_lying_inputs():
    gap_idx = pd.DatetimeIndex(
        ["2026-01-01", "2026-03-01", "2026-03-01 00:05",
         "2026-03-01 00:10"], tz="UTC")
    assert simulate_scalp(_scalp_df(idx=gap_idx), sig(),
                          horizon=2) is None
    corrupt_sig_bar = [(100, 90, 110, 100)] + ROWS[1:]
    assert simulate_scalp(_scalp_df(corrupt_sig_bar), sig(),
                          horizon=2) is None
    assert simulate_scalp(_scalp_df(), sig(direction=LyingInt(2)),
                          horizon=2) is None
    assert simulate_scalp(_scalp_df(),
                          sig(targets=LyingList([1.0])),
                          horizon=2) is None
    stamp = pd.Timestamp("2030-01-01", tz="UTC")
    assert simulate_scalp(_scalp_df(), sig(timestamp=stamp),
                          horizon=2) is None


# -------------------------------------------------------------- real_trader
def test_real_trader_corrupt_pools_and_epsilon_geometry():
    bars = df([(100, 101, 89, 100)] * 3)
    assert detect_sweep(bars, [90.0], 1, 5.0) is not None
    # one corrupt pool voids the map, never silently dropped
    assert detect_sweep(bars, [float("nan"), 90.0], 1, 5.0) is None
    assert _select_target([120.0], entry=100.0, direction=1,
                          stop_dist=10.0) == 120.0
    assert _select_target([float("nan"), 120.0], entry=100.0,
                          direction=1, stop_dist=10.0) is None
    # epsilon stop distance mints astronomical target R
    assert _select_target([100.001], entry=100.0, direction=1,
                          stop_dist=1e-9) is None
    # epsilon FVG gap is float dust, not a gap
    dust = df([(100, 101, 99, 100), (100, 101, 99, 100),
               (101.0000000001, 102, 101.0000000001, 101.5)])
    assert find_fvgs(dust) == []
    real = df([(100, 101, 99, 100), (100, 101, 99, 100),
               (102, 103, 102, 102.5)])
    assert len(find_fvgs(real)) == 1


def test_format_report_forged_result_refused():
    with pytest.raises(ValueError):
        format_report({"preset": {}, "summary": {"x": 1}})
    with pytest.raises(ValueError):
        format_report("junk")


# ----------------------------------------------------------------- episode
def test_tape_lying_dict_reads_underlying():
    tape = Tape([LyingDict(available_ts="2030-01-01T00:00:00Z",
                           v=1)])
    assert tape.view("2026-06-01T00:00:00Z") == []
    assert len(tape.view("2031-01-01T00:00:00Z")) == 1


def test_forecast_duplicates_and_respelled_horizons():
    f = {"cadence": "H1", "close": 100.0,
             "horizons": {"24": {"up": 60.0}},
             "alert_fired": False,
             "generated_at": "2026-01-01T00:00:00Z",
             "bar_time": "2026-01-01T00:00:00Z",
             "journal_ts": "2026-01-01T02:00:00Z"}
    assert len(forecast_records({"forecasts": [f, dict(f)]})) == 1
    respelled = dict(f, horizons={"24": {"up": 60.0},
                                  "024": {"up": 99.0}})
    assert forecast_records({"forecasts": [respelled]}) == []
    junk_cadence = dict(f, cadence="M1-forever")
    assert forecast_records({"forecasts": [junk_cadence]}) == []
    junk_key = dict(f, horizons={"24": {"up": 60.0, "sideways": 1.0}})
    assert forecast_records({"forecasts": [junk_key]}) == []


def test_signal_chain_exact_duplicates_count_once():
    s = {"playbook": "p", "direction": 1, "entry": 100.0,
         "score": 70.0, "ts": "2026-01-01T00:00:00Z",
         "decision": "accepted"}
    p = {"playbook": "p", "direction": 1, "entry": 100.0,
         "exit": 110.0, "r_net": 1.0, "pnl_money": 10.0,
         "open_ts": "2026-01-01T00:10:00Z",
         "close_ts": "2026-01-01T01:00:00Z"}
    _rows, facts = signal_chain_leg(
        {"signals": [s, dict(s)], "trade_pairs": [p, dict(p)]})
    assert facts["filled"] == 1
    assert facts["filled_r_sum"] == 1.0


def test_hot_scalp_junk_exhibits_absent_not_crash(tmp_path):
    rows, facts = hot_scalp_leg(
        {"name": "x", "hot_scalp_exhibits": [123, {"id": "A"}],
         "hot_scalp_census": "forged",
         "hot_scalp_geometry_blocked_by_direction": [1],
         "hot_scalp_geometry_blocked_nov3_4_total": "many"},
        tmp_path)
    assert rows == [] and facts["exhibits"] == []
    assert facts["census"] == {}
    assert facts["geometry_blocked_total"] is None


def test_verdicts_forged_legs_not_demonstrated():
    res = {"name": "x", "legs": {"forecast": {
        "centerpiece_forecast": {
            "forecast_bar_ts": "2026-11-03T17:00:00+00:00",
            "forecast_input_cutoff_ts": "2026-11-03T18:00:00+00:00",
            "forecast_generated_ts": "2026-11-03T17:00:00+00:00",
            "forecast_available_ts": "2026-11-03T18:51:56+00:00"},
        "visible_at_bar_time": True, "visible_at_1852": False,
        "operational": {"hours_available_before_0600_scan": 11.1},
        "as_of_bar": {"realized_12h_run_up": 5.0}}}}
    v = _verdicts(res)["Timestamp law / forecast availability"]
    assert v["verdict"] != "DEMONSTRATED"
    res["legs"]["forecast"]["visible_at_bar_time"] = False
    res["legs"]["forecast"]["visible_at_1852"] = True
    v = _verdicts(res)["Timestamp law / forecast availability"]
    assert v["verdict"] == "DEMONSTRATED"
    forged = {"name": "x", "legs": {"handoff": {
        "finals": {"s1": {"terminal": "false", "stage": "x"}},
        "orders_placed": 0}}}
    assert _verdicts(forged)["WS3 H1 handoff"]["verdict"] \
        != "DEMONSTRATED"


def test_render_markdown_escapes_injection():
    res = {"name": "x", "title": "t\n## forged", "window": {
        "start": "a|b", "end": "c"}, "justification": "j\n- forged",
        "legs": {}, "stage_table": [], "verdicts": {},
        "residuals": []}
    md = render_markdown([res])
    assert "\n## forged" not in md
    assert "a|b" not in md


def test_replay_executor_close_modify_actually_apply():
    ex = _ReplayExecutor()
    req = NS(alert_id="a", symbol="XAUUSD", direction=1,
             volume=0.02, entry_ref=100.0, order_price=100.0,
             stop_loss=90.0, take_profit=120.0, magic=1)
    placed = ex.place_order(req)
    assert placed.ok and len(ex.positions()) == 1
    assert ex.modify_sl(placed.ticket, 95.0).ok
    assert ex.positions()[0].sl == 95.0
    # partial close halves volume; full close removes
    assert ex.close_position(placed.ticket, volume=0.01).ok
    assert ex.positions()[0].volume == pytest.approx(0.01)
    assert ex.close_position(placed.ticket).ok
    assert ex.positions() == []
    assert not ex.close_position(424242).ok
    junk = NS(alert_id="b", symbol="XAUUSD", direction=7,
              volume=-5.0, entry_ref=None,
              order_price=float("nan"), stop_loss=None,
              take_profit=None, magic=1)
    assert not ex.place_order(junk).ok
    assert ex.positions() == []


# ------------------------------------------------------- intelligence sim
RM = roles.TimeframeRoleMap("H4", "M5", "M15", "M5", "M5", "M5",
                            "M5", "30-120m")
AS_OF = pd.Timestamp("2026-06-01 12:00", tz="UTC")


def _intel_frame(rows, start="2026-06-01 11:00"):
    idx = pd.date_range(start, periods=len(rows), freq="5min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": 10.0}, index=idx)


def _setup(**kw):
    d = {"setup_id": "s1", "playbook": "qm_m5",
         "playbook_version": "v1", "direction": 1,
         "entry": 4000.0, "stop": 3990.0, "targets": [4020.0],
         "role_map": RM,
         "formed_ts": pd.Timestamp("2026-06-01 11:00", tz="UTC")}
    d.update(kw)
    return Setup(**d)


def test_intel_fill_bar_target_not_booked():
    # Fill bar range spans entry AND target: the high may precede
    # the limit touch, so target R on that bar is fabricated.
    rows = [(4010, 4025, 3995, 4010)] + [(4010, 4012, 4005, 4010)] * 20
    out = simulate_setup(_setup(), AS_OF, {"M5": _intel_frame(rows)},
                         forward=_intel_frame([], "2026-06-01 13:00"))
    assert out.filled and out.exit != "target"
    # target on a later bar still books
    rows2 = [(4010, 4012, 3995, 4010), (4010, 4025, 4005, 4020)] \
        + [(4020, 4022, 4015, 4020)] * 20
    out2 = simulate_setup(_setup(), AS_OF,
                          {"M5": _intel_frame(rows2)},
                          forward=_intel_frame(
                              [], "2026-06-01 13:00"))
    assert out2.exit == "target" and out2.r_net == pytest.approx(2.0)


def test_intel_conflicting_forward_duplicate_refused():
    rows = [(4010, 4012, 4005, 4010)] * 15
    frame = _intel_frame(rows)
    conflict = pd.concat([
        _intel_frame([(4010, 4025, 4005, 4020)],
                     start="2026-06-01 12:00"),
        _intel_frame([(4010, 4012, 4005, 4010)],
                     start="2026-06-01 12:00")])
    with pytest.raises(ValueError):
        simulate_setup(_setup(), AS_OF, {"M5": frame},
                       forward=conflict)


def test_simulated_outcome_bars_held_coherence():
    with pytest.raises(ValueError):
        SimulatedOutcome(
            True, 100.0, pd.Timestamp("2026-01-01", tz="UTC"),
            "target", 110.0,
            pd.Timestamp("2026-01-01 01:00", tz="UTC"), 1.0, 0)


# ------------------------------------------------------------- rehearsal
def test_composed_live_shape_rehearsal():
    """Clean composed path: harness + scalp + tape + intel agree,
    and post-hoc caller mutation cannot rewrite the record."""
    idx = pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC")
    s = sig(timestamp=idx[0])
    out = simulate_signal(df(idx=idx), s)
    assert out.exit_reason == "target"
    assert out.r_net == pytest.approx(1.955)
    scalp = simulate_scalp(_scalp_df(), sig(), horizon=2)
    assert scalp.exit_reason == "target" and scalp.r_net > 0
    tape = Tape([{"available_ts": "2026-01-01T01:00:00Z", "v": 1}])
    assert tape.view("2026-01-01T00:30:00Z") == []
    assert len(tape.view("2026-01-01T01:00:00Z")) == 1
    rows = [(4010, 4012, 3995, 4010), (4010, 4025, 4005, 4020)] \
        + [(4020, 4022, 4015, 4020)] * 20
    intel = simulate_setup(_setup(), AS_OF,
                           {"M5": _intel_frame(rows)},
                           forward=_intel_frame(
                               [], "2026-06-01 13:00"))
    assert intel.exit == "target"
    s.score = float("nan")
    assert book_metrics([out], 1.0)["trades"] == 1
