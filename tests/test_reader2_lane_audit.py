"""Reader-2 lane audit: degenerate inputs, stale claims, headline.

Probe findings (2026-12-12): corrupt bars still produced a bias
read; NaN zone + fresh_zone voted confluence; index/stale
agreement lists headlined counts the reads contradicted; surface
model crashed on journal-degenerate shapes (ote_band length 1,
majority NaN, agree as string); refresh({}) kept stale frames;
descent hunted with direction 0 and claimed absent frames for an
unknown birth TF; reader page crashed / drew NaN levels despite
its never-raises claim.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from goldenswing.charts.reader_page import (
    build_reader_chart_model,
    build_reader_chart_page,
)
from goldenswing.execution.reader_record import reader_journal_block
from goldenswing.live.chart_read import ChartRead, atr_of, read_chart
from goldenswing.live.reader_surface import (
    measure_reader_on_frames,
    reader_surface_model,
    render_reader_text,
)
from goldenswing.live.tf_reader import TFReader


def _frame(n=60, corrupt=None):
    idx = pd.date_range("2026-12-01", periods=n, freq="h", tz="UTC")
    c = 3700.0 + np.cumsum(np.sin(np.arange(n) / 3) * 2 + 0.3)
    df = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                       "close": c + 0.2, "volume": 100.0}, index=idx)
    if corrupt == "nan_close":
        df.iloc[-5:, df.columns.get_loc("close")] = np.nan
    if corrupt == "inf_high":
        df.iloc[-1, df.columns.get_loc("high")] = np.inf
    if corrupt == "negative":
        df.iloc[:] = -df.values
    if corrupt == "inverted":
        df.iloc[-1, df.columns.get_loc("high")] = c[-1] - 5
    return df


def test_corrupt_bars_yield_no_read_not_a_bias():
    for corrupt in ("nan_close", "inf_high", "negative", "inverted"):
        assert read_chart(_frame(corrupt=corrupt), tf="H1") is None, corrupt
    assert read_chart(_frame().drop(columns=["close"]), tf="H1") is None
    assert atr_of(_frame(corrupt="inf_high")) is None


def test_nan_geometry_measures_no_reaction():
    read = read_chart(_frame(), tf="H1", direction=1,
                      level=float("nan"), stop=float("nan"))
    assert read is not None
    assert read.displacement == "absent"
    assert ChartRead(tf="H1", poc=float("nan")).to_dict()["poc"] is None


def test_surface_survives_journal_degenerate_shapes():
    data = {
        "chart_reads": {"H1": {"bias": 2, "phase": "trend",
                               "poc": float("nan"), "ote_band": [1],
                               "bars_count": "x"}},
        "tf_agreement": {"majority": float("nan"), "agree": "H1",
                         "conflict": [], "neutral": [], "missing": []},
        "confluence": {"pieces": "fresh_zone",
                       "zone": {"top": float("inf"), "bottom": "x",
                                "tf": "H1"},
                       "direction": -1},
        "validity": {"holds": True, "zone_intact": True,
                     "thesis_intact": True,
                     "stop_belongs_at": float("nan")},
        "entry_source": {"decision": "hunt", "reason": "r"},
    }
    model = reader_surface_model(data, direction=1)
    assert model["available"] is True
    row = {r["tf"]: r for r in model["rows"]}["H1"]
    assert row["poc"] is None and row["ote_band"] is None
    assert "nan" not in render_reader_text(model).lower()
    assert reader_surface_model([1], direction=1)["available"] is False
    assert "not enough to vote" in model["confluence_line"]


def test_headline_counts_come_from_reads_not_stale_lists():
    # Agreement lists claim 3 agree; the only read fights it.
    model = reader_surface_model(
        {"chart_reads": {"H1": {"bias": -1}},
         "tf_agreement": {"majority": 1, "agree": ["H1", "H4", "D1"],
                          "conflict": [], "neutral": [],
                          "missing": []},
         "confluence": {}, "validity": {}, "entry_source": {}},
        direction=1)
    assert "0 agree" in model["verdict_line"]
    assert "1 fight it (H1)" in model["verdict_line"]
    assert "Timeframes back the long" not in model["verdict_line"]


def test_summary_headline_names_structure_split():
    frames = {tf: _frame() for tf in ("M15", "M5", "M3", "M1")}
    falling = _frame()
    falling.iloc[:] = falling.values[::-1].copy()
    # Structure clocks falling, fast clocks rising: split, named.
    for tf in ("D1", "H4", "H1"):
        frames[tf] = falling
    line = TFReader(frames).summary()["line"]
    assert "split" in line.lower() and "structure" in line.lower()


def test_refresh_empty_clears_stale_frames():
    reader = TFReader({"H1": _frame()})
    assert reader.summary()["available"] is True
    reader.refresh({})
    assert reader.summary()["available"] is False


def test_agreement_no_candidate_no_conflict():
    agr = TFReader().tf_agreement({"H1": ChartRead(tf="H1", bias=1)}, 0)
    assert agr["conflict"] == [] and agr["majority"] == 1
    # Journal-dict reads classify the same as objects.
    agr2 = TFReader().tf_agreement({"H1": {"bias": 1}}, 1)
    assert agr2["agree"] == ["H1"]


def test_confluence_nan_or_inverted_zone_never_votes():
    reads = {"H1": ChartRead(tf="H1",
                             trendline_low=((0, 1.0), (1, 2.0)))}
    for zone in ({"top": float("nan"), "bottom": float("nan"),
                  "tf": "H1", "touches": 0},
                 {"top": 3600.0, "bottom": 3700.0, "tf": "H1",
                  "touches": -3}):
        conf = TFReader().confluence_read(reads, direction=1, zone=zone)
        assert conf["direction"] == 0
        assert "fresh_zone" not in conf["pieces"]
        assert "nan" not in conf["note"].lower()


def test_descent_no_direction_no_hunt_unknown_birth_named():
    read = ChartRead(tf="M15", bias=0, displacement="strong",
                     displacement_direction=0, acceptance="accepted")
    _tf, decision, _r = TFReader().descent_route(
        "H1", {"M15": read}, direction=0, confluence={})
    assert decision == "wait"
    _tf, decision, reason = TFReader().descent_route(
        "W1", {}, direction=1, confluence={})
    assert decision == "wait" and "W1" in reason


def test_validity_degenerate_geometry_not_intact_or_nan():
    validity = TFReader({"H1": _frame()}).validity_for(
        {"setup_id": "s"}, {"H1": ChartRead(tf="H1")}, direction=1,
        entry=float("nan"), stop=float("inf"),
        zone={"top": float("nan"), "bottom": float("nan"),
              "tf": "H1"},
        reentry_attempts=-2)
    d = validity.to_dict()
    assert d["entry_level"] is None and d["stop_level"] is None
    assert d["zone"]["top"] is None and d["zone_intact"] is False
    assert d["stop_belongs_at"] is None
    assert 0 <= d["reentry_left"] <= 2
    assert all(not (isinstance(v, float) and not math.isfinite(v))
               for v in d.values())


def test_measure_and_record_degenerate_inputs():
    data = measure_reader_on_frames(None, direction=float("nan"))
    assert data["tf_agreement"]["majority"] == 0
    assert reader_journal_block([1])["status"] == "absent"
    block = reader_journal_block({"chart_reads": [1, 2]})
    assert block["chart_reads"] == {}


def test_reader_page_degenerate_never_crashes_or_draws_nan(tmp_path):
    model = build_reader_chart_model(
        frames={"H1": _frame(corrupt="nan_close")},
        reads={"H1": {"fib_levels": [(0.5, float("nan"))]}},
        entry_clock="H1",
        zone={"top": float("nan"), "bottom": 3600.0},
        entry="x", stop=float("inf"), targets="3700", direction=0)
    assert all(math.isfinite(lvl["price"]) for lvl in model["levels"])
    assert "-1" not in model["title"]
    assert build_reader_chart_page(None, path=tmp_path / "p.html") is None
    page = build_reader_chart_page(
        {**model, "reader": {"available": True, "rows": [{"tf": "H1"}],
                             "verdict_line": "v"}},
        path=tmp_path / "p2.html")
    assert page is not None and page.exists()
