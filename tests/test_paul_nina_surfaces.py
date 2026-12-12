"""Paul/Nina surfaces: POC is a current read, documents mirror."""
import numpy as np
import pandas as pd

from goldenswing.live.volume_profile import volume_profile


def _frame(n=2000):
    # Old regime around 3000 (heavy volume), recent around 4000.
    closes = np.concatenate([np.full(n - 200, 3000.0),
                             np.full(200, 4000.0)])
    return pd.DataFrame({
        "open": closes, "high": closes + 1, "low": closes - 1,
        "close": closes, "volume": np.full(n, 100.0)})


def test_poc_window_reads_recent_regime():
    prof = volume_profile(_frame(), window=200)
    assert prof["poc"] is not None and prof["poc"] > 3900


def test_chart_read_poc_is_recent():
    from goldenswing.live.chart_read import read_chart
    read = read_chart(_frame(), tf="H1")
    assert read is not None and read.poc is not None
    assert read.poc > 3900


def test_signal_documents_mirror_to_recipients():
    import inspect

    from goldenswing.execution import mt5_runner
    src = inspect.getsource(mt5_runner.MT5Runner._send_alert)
    assert "send_document(\n                            html_path" in src \
        or "mirror=_mirror" in src.split("html_path")[1]
    src2 = inspect.getsource(
        mt5_runner.MT5Runner._send_reader_chart_page)
    assert "mirror=True" in src2
