"""QM checklist conviction evidence: sequenced stages, weighted,
no bar-count expiry, rejection is post-fill evidence."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.qm_checklist import (
    checklist_evidence,
    conviction_score_delta,
)
from goldenswing.playbooks.qm_m5 import QMM5Playbook, _Touch


def _touch(**kw):
    base = {"direction": -1, "touch_index": 10, "qm_level": 100.0,
                "head": 104.0, "neckline": 96.0, "break_index": 6,
                "p0_index": 0, "p1_index": 2, "p2_index": 4, "atr": 2.0,
                "tags": ["sweep_head"]}
    base.update(kw)
    return _Touch(**base)


def _arrays(rejection=True):
    o = np.full(12, 99.0)
    h = np.full(12, 99.5)
    low = np.full(12, 98.0)
    c = np.full(12, 98.5)
    if rejection:
        o[10], h[10], c[10] = 99.8, 101.0, 99.0  # wick to 101, close 99
    else:
        o[10], h[10], c[10] = 99.8, 100.2, 100.1  # closes beyond level
    return o, h, low, c


def test_rejection_candle_is_evidence():
    o, h, low, c = _arrays(True)
    ev = checklist_evidence(_touch(), o, h, low, c,
                            timestamp=pd.Timestamp("2026-01-05 03:00",
                                                   tz="UTC"))
    assert ev["rejection"] is True
    assert ev["evidence"]["rejection_candle"] == 1.5
    assert ev["session"] == "asia"
    assert ev["conviction"] > 1.5


def test_no_rejection_no_evidence():
    o, h, low, c = _arrays(False)
    ev = checklist_evidence(_touch(), o, h, low, c)
    assert ev["rejection"] is False
    assert "rejection_candle" not in ev["evidence"]


def test_wait_is_evidence_not_expiry():
    o, h, low, c = _arrays(True)
    fast = checklist_evidence(_touch(break_index=8), o, h, low, c)
    slow = checklist_evidence(_touch(break_index=-30), o, h, low, c)
    assert fast["evidence"]["fast_return"] == 1.5
    assert slow["evidence"]["slow_return"] == -1.0
    # slow still scored, never killed by the clock
    assert slow["conviction"] > -10


def test_score_delta_bounded():
    assert conviction_score_delta(100.0) == 6.0
    assert conviction_score_delta(-100.0) == -6.0
    assert conviction_score_delta(1.5) == 3.0


def test_live_signal_carries_checklist():
    # Synthetic bearish QM: head 104, neckline 96, QM level 100.
    n = 60
    idx = pd.date_range("2026-01-05", periods=n, freq="5min", tz="UTC")
    close = np.full(n, 98.0)
    high = np.full(n, 98.5)
    low = np.full(n, 97.5)
    open_ = np.full(n, 98.0)
    high[10] = 104.0
    low[18] = 96.0
    high[26] = 100.0
    close[30] = 95.0
    low[30] = 94.8
    high[34] = 100.5
    close[34] = 99.0
    open_[34] = 99.8
    df = pd.DataFrame({"open": open_, "high": high, "low": low,
                       "close": close}, index=idx)
    pb = QMM5Playbook()
    sigs = []
    for t in range(n):
        sigs += pb.live_signal([], t, df=df)
    for sig in sigs:
        assert "qm_checklist" in sig.live_context
        assert sig.live_context["qm_checklist"] is not None
