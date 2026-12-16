"""Execution isolation: a stamped ineligible signal never submits.

Audit 2026-12-08 (external, f5cd0df2): QM warmup candidates are
stamped ``execution_eligible=False``, but the shared order path
logged "order proceeding despite execution-ineligible stamp —
stamp is evidence only (survey 4.3), not a refusal" and placed
the order anyway.  Historical research must never accidentally
become live execution.  The stamp is now a HARD refusal at the
shared order boundary (``_place_live_order``): the order is
refused, journaled, and never submitted to the executor.

These tests pin that: an ineligible signal places no order, and
an eligible (unstamped) signal still places one.
"""
from types import SimpleNamespace

from mt5_fakes import FakeMT5
from test_mt5_runner import FakeExecutor, _runner

from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.hierarchy import TimeframeStack


def _sig(**over):
    sig = SimpleNamespace(direction=1, score=80.0, entry_ref=2000.0,
                          invalidation=1990.0, targets=[2030.0],
                          atr=10.0, index=100)
    for k, v in over.items():
        setattr(sig, k, v)
    return sig


def _live_runner(tmp_path):
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    runner = _runner(tmp_path, feed=feed, executor=FakeExecutor())
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    # Honest tick under evaluation, as _on_tick sets it: since
    # geo5b selection refuses named on a missing tick instead of
    # fabricating an at-level price from entry_ref.  The
    # ineligible stamp still refuses before selection.
    # Pin the tick clock midweek too: without a time the
    # evaluation clock falls to the wall-anchored stack bars,
    # and a run inside the daily break / weekly close refuses
    # the eligible order as market_closed before placement.
    runner._last_tick = {"time": "2026-10-14T12:00:00+00:00",
                         "mid": 2000.0, "bid": 1999.85,
                         "ask": 2000.15}
    return runner


def test_ineligible_signal_places_no_order(tmp_path):
    runner = _live_runner(tmp_path)
    sig = _sig(execution_eligible=False,
               ineligible_reason_code="path.warmup_ineligible")
    stats: dict = {"executed": 0}
    runner._place_live_order(SimpleNamespace(name="qm_m5"), sig, stats)
    assert runner.executor.orders == []
    assert stats.get("executed", 0) == 0
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "execution-ineligible stamp" in text
    assert "never submitted" in text


def test_eligible_signal_still_places_order(tmp_path):
    runner = _live_runner(tmp_path)
    sig = _sig()  # no stamp: execution_eligible defaults True
    stats: dict = {"executed": 0}
    runner._place_live_order(SimpleNamespace(name="fvg_midline"), sig,
                             stats)
    assert len(runner.executor.orders) == 1
    assert stats["executed"] == 1


def test_warmup_qm_m5_candidate_skips_order_path(tmp_path):
    """Warmup stall fix: an ineligible qm_m5 touch returns before
    the judgment / scoring / sizing machinery — it never pays for
    the order path, and no order is placed.  (The 1068s qm_m5
    warmup on 7932cdc6, WITH the 1000-bar window, was the
    per-touch order path, not the scan.)"""
    import pandas as pd

    runner = _live_runner(tmp_path)
    sig = _sig()
    m5_df = pd.DataFrame(
        {"open": [2000.0] * 30, "high": [2001.0] * 30,
         "low": [1999.0] * 30, "close": [2000.5] * 30,
         "volume": [100] * 30, "real_volume": [0] * 30,
         "spread": [30] * 30},
        index=pd.date_range("2026-10-14 07:30", periods=30,
                            freq="5min", tz="UTC"))
    stats: dict = {"executed": 0}
    code = runner._execute_qm_m5_candidate(
        SimpleNamespace(name="qm_m5"), sig, m5_df, stats,
        freshness_s=1.0, last_bar_ts=m5_df.index[-1],
        provenance={"execution_eligible": False,
                    "eligibility_code": "path.warmup_ineligible",
                    "source": "warmup_scan"})
    assert code == "path.warmup_ineligible"
    assert runner.executor.orders == []
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "observation only, order path skipped" in text


def test_warmup_qm_d1_candidate_skips_order_path(tmp_path):
    """Same early exit on the qm_d1 route (qm_d1 warmup took 252s
    on the same run)."""
    import pandas as pd

    runner = _live_runner(tmp_path)
    sig = _sig()
    d1_df = pd.DataFrame(
        {"open": [2000.0] * 30, "high": [2001.0] * 30,
         "low": [1999.0] * 30, "close": [2000.5] * 30,
         "volume": [100] * 30, "real_volume": [0] * 30,
         "spread": [30] * 30},
        index=pd.date_range("2026-09-14", periods=30, freq="D",
                            tz="UTC"))
    stats: dict = {"executed": 0}
    runner._execute_qm_d1_candidate(
        SimpleNamespace(name="qm_d1"), sig, d1_df, None, stats,
        provenance={"execution_eligible": False,
                    "eligibility_code": "path.warmup_ineligible",
                    "source": "warmup_scan"})
    assert runner.executor.orders == []
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "observation only, order path skipped" in text
