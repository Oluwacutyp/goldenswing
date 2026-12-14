"""Web2 lane audit: NaN/inf must never earn a verdict or render."""
import math

import pandas as pd

from goldenswing.charts.signal_view import build_signal_view_html
from goldenswing.charts.signal_web import build_signal_web_model, build_signal_web_page


def _cands(r, n=12):
    return [{"bar": i, "time": f"2026-12-{i + 1:02d}", "entry": 3700,
             "stop": 3690, "target": 3720, "atr": 5, "r": r,
             "reason": "target", "hold": 3} for i in range(n)]


def test_nan_r_never_renders_or_earns():
    m = build_signal_web_model(frames={}, candidates=_cands(float("nan")))
    assert m["verdict"] == "HOLD"
    assert "nan" not in m["verdict_line"].lower()
    page = build_signal_web_page(m)
    assert "+nan" not in page.lower() and "nanr" not in page.lower()


def test_inf_r_never_takes():
    m = build_signal_web_model(frames={}, candidates=_cands(float("inf")))
    assert m["verdict"] == "HOLD"
    assert "inf" not in m["verdict_line"].lower()


def test_missing_r_does_not_crash():
    m = build_signal_web_model(frames={}, candidates=_cands(None))
    assert m["verdict"] == "HOLD"


def test_corrupt_rows_excluded_finite_rows_still_judged():
    rows = _cands(2.0) + _cands(float("nan"), n=3)
    m = build_signal_web_model(frames={}, candidates=rows)
    assert m["verdict"] == "TAKE"
    assert "nan" not in m["verdict_line"].lower()


def test_signal_view_nan_entry_renders_dash_not_nan():
    idx = pd.date_range("2026-12-01", periods=30, freq="1h", tz="UTC")
    frame = pd.DataFrame({"open": 3700., "high": 3710., "low": 3690.,
                          "close": 3705.}, index=idx)
    page = build_signal_view_html(
        frames={"H1": frame}, entry=float("nan"), stop=float("inf"),
        targets=[3720.], direction=1, playbook="qm_m5", verdict={},
        zone=None, nearby_zones=[], fib_levels=[], fib_range=None,
        ote_band=None, fib_info=None, alert_id="a1", score=float("nan"))
    assert "Entry nan" not in page
    assert "Structural stop inf" not in page
    assert math.isfinite(1.0)  # sanity
