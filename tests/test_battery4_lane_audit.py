"""Battery4 lane audit (2026-12-13): full suite on main 91bb6ae,
6,733 passed / 1 failed / 24 skipped.

The one red: the Sunday-open QM scan window (1,000 bars) made the
exported ``touch_index`` window-relative instead of full-frame —
the qm_m15_daily desk route reported touch_index 999 for the touch
at full-frame bar 7519 (touch_ts correct).  Every consumer of the
route output reads touch_index against the frame it handed in, so
the window offset is added back at both window sites (qm_m5 route
and the generic desk-native route).
"""
import numpy as np
import pandas as pd


def _qm_frame(n, seed, freq):
    rng = np.random.default_rng(seed)
    closes = 4300 + np.cumsum(rng.normal(0, 1.2, n))
    opens = np.concatenate([[closes[0]], closes[:-1]])
    hi = np.maximum(opens, closes) + np.abs(rng.normal(0, 0.5, n))
    lo = np.minimum(opens, closes) - np.abs(rng.normal(0, 0.5, n))
    idx = pd.date_range("2026-11-01", periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": opens, "high": hi, "low": lo, "close": closes,
         "volume": 100.0}, index=idx)


def _assert_full_frame_indices(frame, out):
    assert out, "no touches routed — window never exercised"
    assert any(o["touch_index"] >= 1000 for o in out), (
        "all touches inside the first 1,000 bars — the scan "
        "window offset is not exercised")
    for o in out:
        assert frame.index[o["touch_index"]] == o["touch_ts"], o


def test_qm_m5_touch_index_is_full_frame(tmp_path):
    from test_p3_trader import _FakeScore, _runner

    frame = _qm_frame(4000, 1, "5min")
    runner = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    out = runner._run_qm_m5(frame, {})
    _assert_full_frame_indices(frame, out)
    last = runner._qm_m5_last_touch
    assert last is not None
    assert frame.index[last["touch_index"]] == last["touch_ts"]


def test_qm_m15_touch_index_is_full_frame(tmp_path):
    from test_p3_trader import _FakeScore, _runner

    frame = _qm_frame(4000, 1, "15min")
    runner = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    out = runner._run_qm_m15(frame, {})
    _assert_full_frame_indices(frame, out)
