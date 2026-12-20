"""Chart round4 slice B: degenerate fail-closed audit.

signal_model / signal_view / signal_web / safe_json: corrupt
geometry, fabricated R/verdict, stale/future times, injection,
invalid JSON and aliasing must degrade to absent, never render
as measured.
"""
import json
import re

import pandas as pd

from goldenswing.charts import safe_json as sj
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw

HUGE = 10 ** 400


# ------------------------------------------------------------ safe_json
def test_dumps_huge_int_is_absent_not_infinity_or_crash():
    out = sj.dumps_strict({"x": HUGE, "y": 10 ** 5000, "z": 5})
    assert json.loads(out) == {"x": None, "y": None, "z": 5}
    out = sj.dumps_for_html({10 ** 5000: 1, "a": "</script>"})
    assert "</script>" not in out
    assert json.loads(out)["a"] == "</script>"


def test_dumps_evil_key_and_allow_nan_kwarg_fail_closed():
    class Evil:
        def __str__(self):
            raise RuntimeError("boom")

    assert json.loads(sj.dumps_strict({Evil(): 1, "ok": 2})) == {"ok": 2}
    assert json.loads(sj.dumps_strict(
        {"x": float("nan")}, allow_nan=True)) == {"x": None}


def test_clean_bars_canonical_instant_dedup_and_order():
    rows = sj.clean_bar_rows([
        ["2024-01-01T02:00:00+02:00", 1, 2, 1, 2],
        ["2024-01-01T01:00:00+00:00", 1, 2, 1, 2],
        ["2024-01-01T00:00:00Z", 3, 4, 3, 4],      # same instant, last
        ["9999-12-31T00:00:00", 1, 2, 1, 2],
        ["0001-01-01T00:00:00", 1, 2, 1, 2],
    ])
    assert [r[4] for r in rows] == [4.0, 2.0]  # 00:00Z then 01:00Z
    dicts = sj.clean_bar_dicts([
        {"time": 1700000000, "open": 1, "high": 2, "low": 1,
         "close": 2},
        {"time": "2020-01-01", "open": 1, "high": 2, "low": 1,
         "close": 2},
        {"time": "9999-12-31", "open": 1, "high": 2, "low": 1,
         "close": 2},
    ])
    assert [b["time"] for b in dicts] == ["2020-01-01", 1700000000]


# ------------------------------------------------------------ signal_model
def test_admit_bounds_junk_values_total():
    assert sm.admit_level_bounds(3600, 3800, 5) == (3600.0, 3800.0)
    assert sm.admit_level_bounds(3600, 3800, object()) == (3600.0, 3800.0)


def test_panel_role_and_clocks_junk_vocabulary():
    assert sm.panel_role("EVIL", playbook="", entry_clock="EVIL") \
        == "context"
    clocks = sm.chart_clocks_for(clocks={"context_tf": "D1"})
    assert clocks.context_tf == "D1"
    assert clocks.source == "scenario_clocks"
    held = sm.chart_clocks_for(playbook="qm_d1", available="M15")
    assert held.context_tf == "D1" and held.context_hold is True
    forged = sm.ChartClocks("H1", "H4", "M15", source="LIVE<script>")
    assert forged.source == "standing_default"


def test_score_absurd_is_unavailable():
    assert sm.score_text(1e14) == "Score unavailable"
    assert sm.score_text(-1e14) == "Score unavailable"
    assert sm.score_text(87.4) == "Score 87"


def test_lifecycle_wrong_side_and_state_truth():
    lc = sm.LifecycleStudy(
        direction=1, entry_ref=3700, structural_stop=3800,
        targets=(3600, 3750), initial_broker_stop=3750,
        state="planned", fill_price=3701)
    assert lc.structural_stop is None       # invalidation wrong side
    assert lc.initial_broker_stop is None   # initial SL wrong side
    assert lc.targets == (3750.0,)          # wrong-side leg dropped
    assert lc.state == "open"               # a fill is not "planned"
    specs = sm.trade_label_specs(lc, fmt=lambda v: f"{v:.0f}")
    texts = [s["text"] for s in specs]
    assert not any("STOP 3800" in t or "T1 3600" in t for t in texts)
    closed = sm.LifecycleStudy(direction=-1, entry_ref=3700,
                                structural_stop=3710, state="open",
                                exit_price=3650)
    assert closed.state == "closed"
    assert closed.structural_stop == 3710.0
    # A profit-lock current stop on the profit side is legitimate.
    locked = sm.LifecycleStudy(
        direction=1, entry_ref=3700, structural_stop=3690,
        fill_price=3700, initial_broker_stop=3690,
        stop_events=(sm.StopEvent(ts=100, level=3720,
                                  reason="profit_lock"),))
    assert locked.current_broker_stop == 3720.0
    assert locked.state == "open"


def test_entry_study_sequence_and_params_aliasing():
    es = sm.EntryStudy(formation_ts=200, first_touch_ts=100)
    assert es.first_touch_ts is None
    params = {"levels": [3700], "nested": {"a": 1}}
    spec = sm.StudySpec(kind="ema_pair", pane="price", params=params)
    params["levels"].append(9999)
    params["nested"]["a"] = 2
    assert spec.params == {"levels": [3700], "nested": {"a": 1}}


def test_label_spec_price_and_color_whitelist():
    assert sm.label_spec(-5, "x", "#fff")["value"] is None
    bad = sm.label_spec(3700, "x", "red}</style><script>alert(1)")
    assert "<" not in bad["color"] and "{" not in bad["color"]
    assert sm.label_spec(3700, "x", "#2e7d32")["color"] == "#2e7d32"
    lc = sm.LifecycleStudy(direction=1, entry_ref=3700,
                            structural_stop=3690)
    specs = sm.trade_label_specs(
        lc, fmt=lambda v: (_ for _ in ()).throw(RuntimeError("x")))
    assert specs and "3,700" in specs[0]["text"]


def test_context_from_state_no_future_or_wrong_side_pool():
    class P:
        def __init__(self, i, p):
            self.index, self.price = i, p

    class Q:
        def __init__(self, p, s):
            self.price, self.strength = p, s

    class State:
        pass

    st = State()
    st.index = 10
    st.recent_swing_highs = [P(999, 3800), P(5, 3750)]
    st.recent_swing_lows = [P(6, 3650)]
    st.last_structure_event = None
    st.active_fvgs = []
    st.active_obs = []
    st.pools_above = [Q(3000, 1), Q(3900, 2)]
    st.pools_below = [Q(4000, 1)]
    ctx = sm.context_study_from_state(st, entry=3700)
    assert all(bar <= 10 for bar, _p, _l in ctx.swings)
    assert ctx.pools == ((3900.0, "above", 2),)
    zone = sm.ContextStudy(zones=(sm.ZoneBand("FVG", 3700, 3700,
                                               1, 1, 1),))
    assert zone.zones == ()


# ------------------------------------------------------------ signal_view
def _frame():
    idx = pd.date_range("2026-12-11", periods=5, freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": [3700.0] * 5, "high": [3710.0] * 5,
         "low": [3690.0] * 5, "close": [3705.0] * 5}, index=idx)


def _page(**kw):
    args = {
        "frames": {"M15": _frame()}, "entry": 3700, "stop": 3800,
        "targets": [3600, 3750], "direction": 1, "playbook": "x",
        "decision_score": 1e14, "broker_stop": 3750,
        "verdict": {"entry_clock": "M15"},
        "zone": None,
        "nearby_zones": [{"level": 3800, "tier": "MAJOR",
                          "side": "support"}],
        "fib_levels": [(0.0, 3600), (0.5, 3900), (1.0, 3700)],
        "fib_range": [3600, 3800], "ote_band": [3900, 3950],
        "fib_info": None, "alert_id": "a",
        "signal_time": "LIVE NOW"}
    args.update(kw)
    page = sv.build_signal_view_html(**args)
    m = re.search(r'id="signal-data"[^>]*>(.*?)</script>', page, re.DOTALL)
    return page, json.loads(m.group(1))


def test_view_wrong_side_levels_not_rendered_valid():
    _page_html, p = _page()
    meta = p["meta"]
    assert meta["stop"] is None            # structural wrong side
    assert meta["broker_stop"] is None     # no fill: wrong side
    assert meta["targets"] == [3750.0]
    assert meta["score"] is None
    assert meta["score_text"] == "Score unavailable"
    assert meta["signal_time"] == ""       # "LIVE NOW" is not a stamp
    assert p["nearby"][0]["side"] == ""    # support above entry
    assert p["fib"]["levels"] == []        # non-monotonic ladder
    assert p["fib"]["ote"] is None         # outside dealing range


def test_view_broker_profit_lock_with_fill_kept():
    _h, p = _page(stop=3690, fill_price=3700)
    assert p["meta"]["broker_stop"] == 3750.0
    assert p["meta"]["stop"] == 3690.0


def test_view_lifecycle_payload_hardened():
    class LC:
        pass

    x = LC()
    x.state = "planned"
    x.ticket = 10 ** 5000
    x.fill_price = 3700
    x.fill_ts = 1e14
    x.initial_broker_stop = 3690
    x.current_broker_stop = 3600  # contradicts the stop events
    x.stop_events = [
        type("E", (), {"ts": 200, "level": 3720, "reason": "lock"})(),
        type("E", (), {"ts": 100, "level": 3705, "reason": ""})(),
    ]
    x.partials = [type("P", (), {"ts": 1e14, "price": 3700,
                                 "volume": -5})()]
    x.exit_price = None
    x.exit_reason = ""
    payload = sv._lifecycle_payload(x)
    assert payload["ticket"] is None
    assert payload["fill_ts"] is None
    assert payload["state"] == "open"
    assert payload["current_broker_stop"] == 3720.0
    assert [e["ts"] for e in payload["stop_events"]] == [100.0, 200.0]
    assert payload["partials"] == []
    lines = sv._lifecycle_lines(x)  # huge ticket must not crash
    assert lines and "ticket" not in lines[0]


def test_view_entry_clock_analysis_not_swallowed_by_tf_branch():
    lines = sv._analysis_for_tf(
        "H1", verdict={}, entry_clock="H1", zone=None, fib_info=None,
        fib_range=None, entry=3700, stop=3690, targets=[3750],
        direction=1)
    joined = " ".join(lines)
    assert "Entry 3,700.0" in joined and "Targets" in joined


# ------------------------------------------------------------ signal_web
def _cands(reason, r, n=12):
    return [{"bar": i, "time": f"2024-02-{i + 1:02d}T00:00:00",
             "entry": 3700 + i, "stop": 3690 + i,
             "target": 3710 + i, "atr": 5, "r": r,
             "reason": reason, "hold": 1} for i in range(n)]


def test_web_r_must_agree_with_geometry():
    # 1R geometry banking 50R / timeout 100R / stop -100R is
    # fabricated, however clean each field looks alone.
    for reason, r in (("target", 50), ("timeout", 100),
                      ("stop", -100), ("invalidation", -100)):
        m = sw.build_signal_web_model(frames={},
                                      candidates=_cands(reason, r))
        assert m["verdict"] == "HOLD", (reason, m["summary"])
        assert m["summary"]["n"] == 0, (reason, m["summary"])
    m = sw.build_signal_web_model(frames={},
                                  candidates=_cands("target", 1.0))
    assert m["summary"]["n"] == 12


def test_web_open_candidate_has_no_result_r():
    m = sw.build_signal_web_model(frames={},
                                  candidates=_cands("open", 100))
    group = m["groups"][0]
    assert group["code"] == "open"
    assert group["total_r"] == 0
    assert all(c["r"] is None for c in group["candidates"])


def test_web_candidate_sort_by_instant_not_string():
    m = sw.build_signal_web_model(frames={}, candidates=[
        {"bar": 1, "time": "2024-01-01T02:00:00+02:00", "entry": 3700,
         "stop": 3690, "target": 3750, "atr": 5, "r": None,
         "reason": "open", "hold": 1},
        # Geometry far from the first: near-identical rows are
        # one jitter-chained trade (chart6b), not two candidates.
        {"bar": 2, "time": "2024-01-01T01:00:00+00:00", "entry": 3800,
         "stop": 3790, "target": 3850, "atr": 5, "r": None,
         "reason": "open", "hold": 1}])
    times = [c["time"] for c in m["groups"][0]["candidates"]]
    # Sorted by instant (00:00Z before 01:00Z) and stamps are
    # UTC-normalized (web7b), never the claimed +02:00 spelling
    # beside the page's UTC labels.
    assert times == ["2024-01-01T00:00:00+00:00",
                     "2024-01-01T01:00:00+00:00"]


def test_web_page_summary_must_agree_with_groups():
    model = {
        "verdict": "TAKE", "verdict_line": "great",
        "summary": {"n": 10, "wins": 10, "expectancy": 2.0,
                    "total_r": 20.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "stop", "count": 10, "total_r": -10.0,
                    "candidates": [
                        {"time": "2024-01-01T00:00:00", "entry": 3700,
                         "stop": 3690, "target": 3750, "atr": 5,
                         "r": -1.0, "reason": "stop", "hold": 1}]}]}
    page = sw.build_signal_web_page(model)
    m = re.search(r'id="sw-model">(.*?)</script>', page, re.DOTALL)
    embedded = json.loads(m.group(1))
    assert embedded["verdict"] == "HOLD"
    assert embedded["summary"]["n"] is None


def test_web_clean_charts_day_time_and_huge_high():
    charts = sw._clean_charts({"charts": {"H1": {"bars": [
        {"time": "2024-01-01", "open": 3700, "high": 3710,
         "low": 3690, "close": 3705},
        {"time": 1700000000, "open": 3700, "high": 9e14,
         "low": 3600, "close": 3700, "volume": 9e14}],
        "rsi": []}}})
    bars = charts["H1"]["bars"]
    assert len(bars) == 1
    assert isinstance(bars[0]["time"], int)


def test_web_coverage_missing_sessions_are_blind_not_omitted():
    # Coverage rides a consistent book (web6b: coverage with no
    # summary/groups beneath it is a claim, not a measurement).
    cands = [{"bar": i, "time": f"2026-01-{i + 1:02d}T00:00:00+00:00",
              "entry": 3700.0 + i, "stop": 3690.0 + i,
              "target": 3720.0 + i, "atr": 5.0, "r": 1.0,
              "reason": "target", "hold": 3} for i in range(5)]
    page = sw.build_signal_web_page({
        "verdict": "HOLD", "as_of": "2026-02-01T00:00:00+00:00",
        "summary": {"n": 5, "wins": 5, "total_r": 5.0,
                    "expectancy": 1.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 5, "total_r": 5.0,
                    "candidates": cands}],
        "r_sequence": [1.0] * 5,
        "coverage": {"sessions": [
            {"session": "asia", "candidates": 5, "finished": 5,
             "total_r": 5.0}]}})
    assert "blind" in page
    assert "across all 1 sessions" not in page
    m = re.search(r'id="sw-model">(.*?)</script>', page, re.DOTALL)
    cov = json.loads(m.group(1))["coverage"]
    assert set(cov["absent_sessions"]) == {
        "london", "overlap", "newyork", "off"}


def test_web_fib_duplicate_frac_deduped():
    # Identical repeat dedupes to one level; the same frac at
    # two prices is dissent, not a first-wins level — that
    # frac is absent (web10b, superseding this test's original
    # conflicting-price first-wins expectation, battery65).
    page = sw.build_signal_web_page({"fib": [
        {"frac": 0.5, "price": 3700}, {"frac": 0.5, "price": 3700},
        {"frac": 0.618, "price": 3750}]})
    m = re.search(r'id="sw-model">(.*?)</script>', page, re.DOTALL)
    fib = json.loads(m.group(1))["fib"]
    assert [f["frac"] for f in fib] == [0.5, 0.618]
    page = sw.build_signal_web_page({"fib": [
        {"frac": 0.5, "price": 3700}, {"frac": 0.5, "price": 3800},
        {"frac": 0.618, "price": 3750}]})
    m = re.search(r'id="sw-model">(.*?)</script>', page, re.DOTALL)
    fib = json.loads(m.group(1))["fib"]
    assert [f["frac"] for f in fib] == [0.618]
