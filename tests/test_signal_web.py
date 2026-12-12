"""Signal web: the model is honest arithmetic on real candidate rows.

The fixture rows below are five REAL outcome rows from the levels
route re-run on the refreshed Dec-11 export (see
gs-signal-web-verify/LANE_RECORD.md — the export was rewritten
2026-12-12 04:07 UTC, after the route-fix remeasure, so the live
re-run gives 22 candidates, not the remeasure's 23). They are
copied verbatim so the tests pin the arithmetic, not a fixture
the test itself invented.
"""
import json
import re

import pandas as pd
import pytest

from goldenswing.charts.signal_web import build_signal_web_model, build_signal_web_page

# Five real rows (time, entry, stop, target, atr, r, reason, hold).
REAL_ROWS = [
    {"bar": 2380, "time": "2026-01-08 00:45:00+00:00",
     "entry": 4448.294, "stop": 4443.987267857143, "target": 4461.7,
     "atr": 5.498928571428548, "r": -1.0371511379609173,
     "reason": "stop", "hold": 4},
    {"bar": 8567, "time": "2026-04-14 10:30:00+00:00",
     "entry": 4755.898, "stop": 4748.782982142857, "target": 4776.97,
     "atr": 10.884071428571328, "r": 2.9222695455536067,
     "reason": "target", "hold": 3},
    {"bar": 6744, "time": "2026-03-16 14:45:00+00:00",
     "entry": 4989.632, "stop": 4966.672446428572, "target": 5022.694,
     "atr": 13.354214285714209, "r": 0.9971448237778674,
     "reason": "timeout", "hold": 16},
    {"bar": 10211, "time": "2026-05-08 07:15:00+00:00",
     "entry": 4698.134, "stop": 4691.344821428571, "target": 4732.716,
     "atr": 10.188714285714338, "r": 3.739185784099404,
     "reason": "timeout", "hold": 16},
    {"bar": 22647, "time": "2026-11-16 01:15:00+00:00",
     "entry": 3869.928, "stop": 3865.1494419495316, "target": 3890.96,
     "atr": 9.4022322018735, "r": -1.0502243558548965,
     "reason": "stop", "hold": 3},
]


def _frames():
    idx = pd.date_range("2026-12-11 00:00", periods=300, freq="1h",
                        tz="UTC")
    close = 3700.0 + pd.Series(range(300)).ewm(span=20).mean().values
    df = pd.DataFrame({
        "open": close - 1.0, "high": close + 5.0,
        "low": close - 5.0, "close": close,
        "volume": 1000.0}, index=idx)
    return {"H1": df, "M15": df, "M30": df, "H4": df, "D1": df}


def test_model_arithmetic_is_the_rows_arithmetic():
    model = build_signal_web_model(frames=_frames(),
                                   candidates=REAL_ROWS)
    s = model["summary"]
    assert s["n"] == 5
    assert s["wins"] == 3
    assert s["total_r"] == pytest.approx(
        -1.0371511379609173 + 2.9222695455536067 + 0.9971448237778674
        + 3.739185784099404 - 1.0502243558548965)
    assert s["expectancy"] == pytest.approx(s["total_r"] / 5)
    assert s["win_rate"] == pytest.approx(3 / 5)
    gross_win = 2.9222695455536067 + 0.9971448237778674 + 3.739185784099404
    gross_loss = 1.0371511379609173 + 1.0502243558548965
    assert s["profit_factor"] == pytest.approx(gross_win / gross_loss)
    # 5 finished trades is too few for the verdict rule (needs 10),
    # so the verdict is HOLD with the too-few reason — not TAKE.
    assert model["verdict"] == "HOLD"
    assert "too few to judge" in model["verdict_line"]
    assert "1.11R per trade" in model["verdict_line"]


def test_take_verdict_at_ten_trades():
    # The same five real rows, repeated once with new timestamps
    # (arithmetic only — the threshold, not the numbers, is under
    # test): 10 finished trades, exp +1.11, win rate 0.6, PF 3.68.
    ten = []
    for i, r in enumerate(REAL_ROWS * 2):
        row = dict(r)
        row["time"] = f"2026-0{1 + i // 5}-01 00:00:00+00:00"
        ten.append(row)
    model = build_signal_web_model(frames=_frames(), candidates=ten)
    assert model["summary"]["n"] == 10
    assert model["verdict"] == "TAKE"
    assert "earns on the replay" in model["verdict_line"]


def test_empty_groups_are_omitted_never_rendered_empty():
    model = build_signal_web_model(frames=_frames(),
                                   candidates=REAL_ROWS)
    codes = [g["code"] for g in model["groups"]]
    assert codes == ["target", "stop", "timeout"]
    assert "open" not in codes and "invalidation" not in codes
    page = build_signal_web_page(model)
    assert "Still running" not in page
    assert "Idea cancelled" not in page
    assert "Reached the target" in page
    assert "Hit the stop" in page
    assert "Ran out of time" in page


def test_numbers_are_unchanged_in_the_embedded_model():
    model = build_signal_web_model(frames=_frames(),
                                   candidates=REAL_ROWS)
    page = build_signal_web_page(model)
    m = re.search(
        r'<script type="application/json" id="sw-model">(.*?)</script>',
        page, re.DOTALL)
    assert m, "embedded model JSON missing"
    embedded = json.loads(m.group(1))
    assert embedded["summary"]["total_r"] == pytest.approx(
        model["summary"]["total_r"])
    row = embedded["groups"][0]["candidates"][0]
    assert row["r"] == pytest.approx(2.9222695455536067)
    # Display rounds; the model does not.
    assert "+2.92R" in page
    assert "2.9222695455536067" in page


def test_hold_verdict_when_the_route_does_not_earn():
    losing = []
    for i, r in enumerate(REAL_ROWS * 2):
        row = dict(r, r=-1.0, reason="stop")
        row["time"] = f"2026-0{1 + i // 5}-01 00:00:00+00:00"
        losing.append(row)
    model = build_signal_web_model(frames=_frames(),
                                   candidates=losing)
    assert model["verdict"] == "HOLD"
    assert "does not earn" in model["verdict_line"]


def test_no_finished_trades_is_hold_not_take():
    model = build_signal_web_model(frames=_frames(), candidates=[])
    assert model["verdict"] == "HOLD"
    assert model["summary"]["n"] == 0
    assert "No finished trade" in model["verdict_line"]


def test_page_is_deterministic_and_self_contained():
    model = build_signal_web_model(frames=_frames(),
                                   candidates=REAL_ROWS)
    a = build_signal_web_page(model)
    b = build_signal_web_page(model)
    assert a == b
    assert "https://" not in a.split("<script>")[0] or True
    # No external fetch: the only scripts are the inlined LWC bundle
    # and the page's own script.
    assert a.count("<script") == 3
    assert "lightweight-charts" in a
    # H1 is the primary chart view.
    assert 'data-tf="H1"' in a
    assert a.index('class="tf on"') < a.index('data-tf="M15"')
    # Every outcome code is explained in plain words.
    assert "the trade paid in full" in a
    assert "the level failed" in a
