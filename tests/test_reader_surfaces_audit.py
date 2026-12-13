"""Reader surfaces audit (2026-12-12): HTF-aware headline +
time-scaled POC window.

Real-export finding: D1/H2/H4 short/flat while M15-M1 long gave
"Timeframes back the long" — LTF majority outvoting structure in
the headline. And POC profiled a fixed 200 bars on every clock:
D1 POC was a ~10-month-old level (4,072 vs price 3,720) while
M1/M3/M5 POC sat trivially at price, so the confluence POC piece
could only ever fire on LTF noise.
"""
from goldenswing.live.chart_read import poc_window_bars, read_chart
from goldenswing.live.reader_surface import reader_surface_model


def _reads(biases):
    return {tf: {"bias": b, "phase": "trend", "poc": None,
                 "ote_band": None, "displacement": "absent",
                 "acceptance": "absent", "bars_count": 100}
            for tf, b in biases.items()}


def _model(biases, direction=1):
    agree = [tf for tf, b in biases.items() if b == direction]
    conflict = [tf for tf, b in biases.items() if b == -direction]
    neutral = [tf for tf, b in biases.items() if b == 0]
    majority = 1 if len(agree) > len(conflict) else (
        -1 if len(conflict) > len(agree) else 0)
    return reader_surface_model(
        {"chart_reads": _reads(biases),
         "tf_agreement": {"agree": agree, "conflict": conflict,
                          "neutral": neutral, "missing": [],
                          "majority": majority},
         "confluence": {}, "validity": {}, "entry_source": {}},
        direction=direction)


def test_ltf_majority_does_not_headline_over_structure_conflict():
    # Real export 2026-12-11 shape: structure short/flat, LTF long.
    m = _model({"D1": 0, "H4": -1, "H2": -1, "H1": 0, "M30": 0,
                "M15": 1, "M5": 1, "M3": 1, "M1": 1})
    assert not m["verdict_line"].startswith(
        "reader: Timeframes back") and \
        "Timeframes back the long:" not in m["verdict_line"]
    assert "structure" in m["verdict_line"].lower()


def test_structure_backing_still_headlines_back():
    m = _model({"D1": 1, "H4": 1, "H2": 0, "H1": 1, "M30": 0,
                "M15": 1, "M5": 0, "M3": 0, "M1": 0})
    assert "back the long" in m["verdict_line"]


def test_poc_window_is_time_scaled_not_fixed_bars():
    # ~10 trading days on every clock, bounded for cost.
    assert poc_window_bars("D1") < poc_window_bars("H4")
    assert poc_window_bars("H4") < poc_window_bars("H1")
    assert poc_window_bars("H1") < poc_window_bars("M15")
    assert poc_window_bars("M1") <= 3000
    assert poc_window_bars("D1") >= 20


def test_read_chart_poc_uses_scaled_window():
    import pandas as pd
    # 400 D1 bars: old level 4000 for 350 bars, recent 3700.
    n = 400
    closes = [4000.0] * 350 + [3700.0] * 50
    frame = pd.DataFrame({
        "open": closes, "high": [c + 5 for c in closes],
        "low": [c - 5 for c in closes], "close": closes,
        "volume": [100.0] * n})
    read = read_chart(frame, tf="D1")
    assert read is not None and read.poc is not None
    # Scaled D1 window (~50 bars) profiles the recent level,
    # not the 200-bar-old one.
    assert abs(read.poc - 3700.0) < 50.0
