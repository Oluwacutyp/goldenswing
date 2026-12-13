"""Battery3 lane regressions (2026-12-13): the full suite's
8 reds traced to three causes — a Saturday stub session
minted from a closed-weekend stamp, trading-day fixtures
still shaped as UTC days, and an async-dispatch race in the
latency pin.  The fixture/race fixes live in their own
files; the stub guard is pinned here."""
import pandas as pd

from goldenswing.charts import structure as st


def _frame(stamps, closes):
    idx = pd.DatetimeIndex(stamps, tz="UTC")
    return pd.DataFrame(
        {"open": closes,
         "high": [c + 0.5 for c in closes],
         "low": [c - 0.5 for c in closes],
         "close": closes,
         "volume": [100.0] * len(closes)},
        index=idx)


def test_weekend_stamp_never_mints_saturday_session():
    # Friday session, a stray Saturday-stamped bar (market
    # closed Fri 17:00 ET to Sun 18:00 ET), then Monday's
    # Sunday-evening open.  The prior completed session is
    # Friday — never a one-bar "Saturday" level/band/target.
    df = _frame(
        ["2026-11-19 23:00", "2026-11-20 20:00",
         "2026-11-21 12:00",
         "2026-11-22 23:00", "2026-11-23 00:00"],
        [10.0, 11.0, 99.0, 12.0, 13.0])
    levels = st.session_levels(df, count=2)
    assert [(lvl["date"], lvl["weekday"]) for lvl in levels] == [
        ("2026-11-20", "Friday")]
    assert levels[0]["high"] == 11.5  # Saturday 99.5 excluded
    band = st.session_range_band(df)
    assert band["prior"]["label"] == "Friday range"
    assert band["prior"]["top"] == 11.5
    assert band["current"]["label"] == "Monday range (forming)"


def test_all_weekend_frame_has_no_session():
    df = _frame(["2026-11-21 12:00", "2026-11-22 12:00"],
                [10.0, 11.0])
    assert st.session_levels(df, count=2) == []
    assert st.session_range_band(df) == {
        "prior": None, "current": None}
    ws = st.measure_workspace(df)
    assert ws["session_levels"] == []
    assert ws["expected_path"] is None
