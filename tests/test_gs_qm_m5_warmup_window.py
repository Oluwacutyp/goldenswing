"""qm_m5 warmup window: a warmup scan only reads recent M5 bars.

Owner alert 2026-12-08: the qm_m5 warmup step overstayed its 300s
bound (463s) — the engine was not trading yet.  The warmup ran
``QMM5Playbook.candidates`` over the full 9999-bar M5 frame,
re-simulating thousands of stale touches that can never trade: the
QM pattern lookback is bounded (~250 bars: 120 pattern + 48
retrace + 48 hold + swing/ATR overhead).  The fix slices the frame
to the last ``_QM_WARMUP_BARS`` bars for warmup scans; the
Sunday-open lane (2026-12-13) extended the same window to live
closes, which were re-simulating the full 9999-bar frame every
M5 close (~5-8s, tick pump blocked).  An ancient touch was
already consumed by the cursor/durable routed set when fresh;
re-scanning it can only re-stamp a stale candidate.

These tests pin that: a touch in the old part of a long frame is
invisible to warmup and live scans alike, and a touch in the
recent window is found by both.
"""
from mt5_fakes import FakeMT5
from test_qm_m5 import BEARISH, _df

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig


class _FakeExecutor:
    def connect(self, **kw):
        return True, "fake connected"

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        tick_interval=0.001)
    feed = MT5Feed(
        MT5FeedConfig(tick_interval=0.001),
        mt5_module=FakeMT5(tick_script=[
            (2000.0, 2000.30, 0), (2000.10, 2000.40, 1)]))
    return MT5Runner(cfg, feed=feed, executor=_FakeExecutor(),
                     senders=[])


def _flat(n, price=90.0):
    return [(price, price, price, price)] * n


def _frame_with_touch_at(offset, total=1635):
    """M5 frame with the textbook bearish QM touch at ``offset``.

    Flat bars elsewhere (ties are never pivots, so they cannot
    form a pattern).  The touch lands at offset + 31.
    """
    rows = _flat(total)
    for i, row in enumerate(BEARISH):
        rows[offset + i] = row
    # Room after the touch for the trade simulation to exit.
    return _df(rows)


def test_warmup_scan_finds_recent_touch(tmp_path):
    runner = _runner(tmp_path)
    # Touch at 1500 + 31 = 1531; window is the last 1000 bars
    # (635..1634), so the touch is inside the window.
    frame = _frame_with_touch_at(1500)
    out = runner._run_qm_m5(frame, {}, source="warmup_scan")
    assert len(out) >= 1
    assert runner._qm_m5_last_touch is not None


def test_warmup_scan_skips_old_touch(tmp_path):
    runner = _runner(tmp_path)
    # Touch at 0 + 31 = 31; window is the last 1000 bars
    # (635..1634), so the touch is outside the window.
    frame = _frame_with_touch_at(0)
    out = runner._run_qm_m5(frame, {}, source="warmup_scan")
    assert out == []
    assert runner._qm_m5_last_touch is None


def test_live_scan_windows_like_warmup(tmp_path):
    runner = _runner(tmp_path)
    # Same old-touch frame: a live close windows too (Sunday-open
    # lane) — the ancient touch is not re-scanned.
    frame = _frame_with_touch_at(0)
    out = runner._run_qm_m5(frame, {},
                            source="live_close")
    assert out == []
    # A recent touch is still found on the live close.
    runner2 = _runner(tmp_path)
    out2 = runner2._run_qm_m5(_frame_with_touch_at(1500), {},
                              source="live_close")
    assert len(out2) >= 1
