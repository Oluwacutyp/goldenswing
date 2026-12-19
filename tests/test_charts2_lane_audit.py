"""Charts lane 2 audit: corrupt render inputs are absent, never
fabricated — an inf swing, a "+nan" P&L, a halted="false" badge,
an empty artifact record PASSing review, a string target list
minting per-character targets, an unsorted as-of clock reading
a future bar."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import artifact, desk, engine, studies, study_page
from goldenswing.charts import signal_model as sm
from goldenswing.charts import structure as st
from goldenswing.charts.recap import render_daily_recap

NAN, INF = float("nan"), float("inf")


def _frame(n=80, base=4200.0):
    idx = pd.date_range("2026-12-01", periods=n, freq="15min",
                        tz="UTC")
    c = base + np.arange(n) * 0.5
    return pd.DataFrame(
        {"open": c - 0.2, "high": c + 1.0, "low": c - 1.0,
         "close": c, "volume": np.full(n, 100.0)}, index=idx)


def test_structure_corrupt_bar_never_mints_evidence():
    g = _frame()
    g.iloc[40, g.columns.get_loc("high")] = INF
    assert st.swing_points(g) == []
    ws = st.measure_workspace(g)
    json.dumps(ws, allow_nan=False)  # payload is JSON-safe
    assert ws["bars"] == 79
    with pytest.raises(ValueError):
        st.measure_workspace(_frame().reset_index(drop=True))
    with pytest.raises(ValueError):
        st.measure_workspace(_frame().assign(close="x"))
    dup = st.measure_workspace(pd.concat([_frame(),
                                          _frame().iloc[-5:]]))
    assert dup["bars"] == 80


def test_structure_config_and_junk_swings_total():
    f = _frame()
    assert st.swing_points(f, left=NAN, right="x") is not None
    assert st.session_levels(f, count=NAN) == []
    assert st.session_levels(f, count=0) == []
    junk = [None, "x", {}, st.SwingPoint(-1, f.index[0], 4200, "high"),
            st.SwingPoint(10, f.index[10], INF, "high"),
            st.SwingPoint(10, f.index[10], 4200, "junk")]
    assert st.detect_breaks(f, junk, fail_bars=NAN) == []
    assert st.detect_liquidity(f, junk) == []
    assert st.label_swings(junk) == []
    vol = st.volatility_regime(f, period=0, window=0,
                               expand=NAN, contract=NAN)
    assert vol["regime"] == "normal" and vol["ratio"] == 1.0
    flat = _frame().assign(open=4200.0, high=4200.0, low=4200.0,
                           close=4200.0)
    vol = st.volatility_regime(flat)
    assert vol["regime"] == "unknown" and vol["ratio"] is None


def test_expected_path_validates_level_and_cap():
    f = _frame()
    lvl = [{"high": 4300.0, "low": 4100.0, "label_high": "H",
            "label_low": "L", "end_bar": 10}]
    assert st.expected_path(f, lvl, target="junk") is None
    assert st.expected_path(
        f, [dict(lvl[0], low=NAN)]) is None
    assert st.expected_path(f, "junk") is None
    assert st.expected_path(f, [None]) is None
    # A hand-written level the frame never printed is fabricated:
    # only a session this frame completed can be the target.
    assert st.expected_path(f, lvl, swing_cap=-1) is None
    big = _frame(400)
    real = st.session_levels(big, count=2)
    assert real
    path = st.expected_path(big, real, swing_cap=-1)
    assert path["target_price"] == real[-1]["low"]


def test_studies_params_and_corrupt_bars():
    f = _frame()
    for kind, params in (("bollinger", {"period": 0}),
                         ("bollinger", {"period": "x"}),
                         ("bollinger", {"mult": NAN}),
                         ("atr_band", {"period": -1}),
                         ("ema_pair", {"fast": 0}),
                         ("bollinger", "junk")):
        out = studies.study_series(f, kind, params)
        assert out is not None
        for arr in out.values():
            assert np.isfinite(arr[30:]).all()
    # All-NaN study is absent (None = not computable), never
    # NaN geometry dressed as a drawn VWAP (battery59).
    assert studies.study_series(
        f.assign(volume=-100.0), "vwap") is None
    assert studies.study_series(
        pd.concat([f, f[["close"]]], axis=1), "ema_pair") is None


def test_asof_align_sorted_deduped_nat_absent():
    idx = pd.DatetimeIndex(
        ["2026-01-02", "2026-01-01"], tz="UTC")
    panel = pd.DatetimeIndex(["2026-01-03"], tz="UTC")
    # Unsorted source: latest at-or-before Jan 3 is Jan 2's 1.0,
    # never Jan 1's 2.0 read through a broken searchsorted.
    assert studies.asof_align(idx, [1.0, 2.0], panel)[0] == 1.0
    nat = pd.DatetimeIndex([pd.NaT, panel[0]])
    out = studies.asof_align(nat, [111.0, 222.0],
                             pd.DatetimeIndex(["2026-01-01"],
                                              tz="UTC"))
    assert math.isnan(out[0])
    assert np.isnan(studies.asof_align(
        idx, [1.0], panel)).all()  # length mismatch = absent


def test_signal_model_score_targets_bounds():
    assert sm.score_text(NAN) == "Score unavailable"
    assert sm.score_text(INF, fallback=80.0) == "Score 80"
    assert sm.score_text(True) == "Score unavailable"
    assert sm.score_text("x") == "Score unavailable"
    assert sm.effective_r(entry=NAN, broker_stop=99,
                          targets=[102]) is None
    assert sm.effective_r(entry=100, broker_stop=99,
                          targets="102") is None
    assert sm.admit_level_bounds(90, 110, ["x", NAN, 100]) == \
        (90.0, 110.0)
    assert sm.admit_level_bounds(NAN, INF, [100]) == (0.0, 1.0)
    assert sm.chart_targets("123", entry=100, direction=1) == \
        ([], 0)
    assert sm.chart_targets([101, INF], entry=100,
                            direction=1) == ([(1, 101.0)], 1)
    assert sm.chart_targets([101], entry=100, direction=0) == \
        ([], 0)
    assert sm.chart_targets([101], entry=NAN, direction=1) == \
        ([], 0)


def test_signal_model_lifecycle_and_clocks_total():
    lc = sm.lifecycle_from_events(
        direction=1.9, entry_ref=NAN, structural_stop="x",
        targets="123",
        events=[{"kind": "sl", "ts": "x", "level": INF}],
        partials=[{"price": "x", "volume": -1}])
    assert lc.direction == 0 and lc.targets == ()
    assert lc.stop_events == () and lc.partials == ()
    clocks = sm.chart_clocks_for(playbook=42, route=None,
                                 entry_clock=NAN,
                                 clocks={"management_tf": 42})
    assert clocks.management_tf == "H1"
    specs = sm.resolve_study_specs("ema_pair", clocks)
    assert [s.kind for s in specs] == ["ema_pair"]
    assert sm.EntryStudy(overlays="ema_pair").overlays == \
        ("ema_pair",)
    assert sm.decollide_label_ys([NAN, 10.0], min_gap=NAN) == \
        [0.0, 10.0]
    ctx = sm.context_study_from_state(object(), entry=NAN,
                                      bias_d1=1.9, max_zones=-1)
    assert ctx.bias_d1 == 0 and ctx.zones == ()


def test_bento_corrupt_stats_unavailable_never_fabricated():
    m = study_page.build_bento_model(
        {"pnl": NAN, "halted": "false", "win_rate": 150,
         "trades": 2, "wins": 5, "losses": -1,
         "drawdown_pct": NAN, "drawdown_limit": NAN,
         "monthly_target": -100, "month_pct": INF,
         "equity": INF, "open_positions": -2},
        kind="recap")
    assert m["pnl"] is None and m["pnl_text"] == "—"
    assert m["halted"] is False and m["halt_badge"] is None
    assert m["win_rate_text"] is None
    assert m["drawdown"] is None and m["target"] is None
    assert m["equity_text"] is None and m["open_text"] is None
    json.dumps(m, allow_nan=False)
    page = study_page.build_bento_page(m)
    assert "nan" not in page.lower().split("bento-model")[0]
    png = render_daily_recap({"pnl": NAN, "halted": "false"})
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert render_daily_recap("junk")[:8] == b"\x89PNG\r\n\x1a\n"


def test_ticker_corrupt_is_dash_not_nan():
    line = desk.ticker_line(
        {"price": NAN, "tick_state": "stale",
         "tick_age_s": INF, "dxy": NAN})
    assert "nan" not in line and "inf" not in line
    assert desk.ticker_line("junk").startswith("symbol —")  # junk symbol not invented
    assert desk._age_words(-5) == "age unknown"
    assert desk._age_words("x") == "age unknown"


def test_artifact_review_rejects_empty_and_corrupt():
    assert artifact.review_chart(
        {}, frames={}, signal=None)["verdict"] == "REJECT"
    rec = {"objects": [{"panel": "trade", "role": "entry",
                        "price": NAN, "source_obs_id": "x"}],
           "panels": [{"role": "trade", "ylim": [90, 110],
                       "height_px": 100}]}
    assert artifact.review_chart(
        rec, frames={}, signal={"entry": 100})["verdict"] == \
        "REJECT"
    rec["objects"][0]["price"] = 100.0
    rec["panels"][0]["ylim"] = [90, INF]
    assert artifact.review_chart(
        rec, frames={}, signal=None)["verdict"] == "REJECT"
    assert artifact.event_obs_id("fill", NAN) == ""
    assert artifact.bar_obs_id("H1", None) == ""
    panel = artifact.panel_record("trade", "H1", (NAN, INF), NAN,
                                  _frame())
    assert panel["ylim"] == [0.0, 1.0]
    with pytest.raises(ValueError):
        artifact.png_pixel_diff(b"junk", b"junk2")


def test_engine_forecast_zones_ylim_total():
    note = engine.ForecastNote(prob_direction=NAN, rank_pct=INF)
    assert note.line() is None
    note = engine.ForecastNote(prob_direction=1.5, rank_pct=150)
    assert note.line() is None
    zones = engine.zones_to_study_dicts(
        [type("Z", (), {"level": INF})(),
         type("Z", (), {"level": -5})()], entry=NAN,
        signal_zone={"top": "x"}, cap=NAN)
    assert zones == []
    view = _frame().assign(low=np.nan, high=np.nan)
    assert engine._mt5_panel_ylim(
        view, entry=NAN, stop=INF, targets="123",
        fill_price=None, zone={"top": "x"}) == (0.0, 1.0)
