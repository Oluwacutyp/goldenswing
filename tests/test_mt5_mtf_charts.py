"""Multi-timeframe MT5 charts: H4 structure / H1 trigger / entry-TF entry.

The old chart was H1-only — the single-timeframe mistake in chart form.
These tests prove the chart shows the whole hierarchy stack, that a
missing timeframe renders a labeled panel (never invented bars), and
that the runner passes H4 + entry-TF frames into the builder.
"""
import io
from types import SimpleNamespace

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from goldenswing.charts.engine import render_mt5_signal  # noqa: E402
from goldenswing.execution.mt5_runner import (  # noqa: E402
    MT5Runner, MT5RunnerConfig)
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig  # noqa: E402
from goldenswing.live.hierarchy import TimeframeStack  # noqa: E402
from mt5_fakes import FakeMT5  # noqa: E402


def _frame(n, freq, base, step=0.5):
    idx = pd.date_range("2026-10-14", periods=n, freq=freq, tz="UTC")
    close = [base + (i % 9) * step for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 0.4 for c in close],
         "low": [c - 0.4 for c in close], "close": close,
         "volume": [100] * n, "real_volume": [0] * n,
         "spread": [30] * n},
        index=idx)


def _verdict(**over):
    v = {"bias_d1": 1, "bias_h4": 1, "trigger": "BOS",
         "entry_clock": "M15", "amd_phase": "distribution",
         "qm": {"status": "qm_absent"}, "volume": {"volume_ratio": 1.2},
         "zone": {"kind": "support", "level": 4150.0, "top": 4152.0,
                  "bottom": 4148.0, "index": 100}}
    v.update(over)
    return v


def _sig(**over):
    s = dict(direction=1, score=72.0, entry_ref=4155.0,
             invalidation=4145.0, targets=[4175.0], atr=10.0, index=100)
    s.update(over)
    return SimpleNamespace(**s)


def _full_chart(**kw):
    args = dict(h1=_frame(150, "h", 4160.0),
                h4=_frame(80, "4h", 4160.0),
                entry_frame=_frame(200, "15min", 4160.0),
                zone=_verdict()["zone"], entry=4155.0, stop=4145.0,
                targets=[4175.0], direction=1,
                verdict=_verdict(), playbook="fvg_midline", score=72)
    args.update(kw)
    return render_mt5_signal(**args)


def test_full_stack_chart_is_three_pngs():
    # Owner order 2026-10-31: "It should be 3 PNG" — one full-size
    # image per timeframe panel, never one tall stacked figure.
    pngs = _full_chart()
    assert len(pngs) == 3
    for png in pngs:
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(png) > 10_000  # a real chart, not an empty canvas
        arr = plt.imread(io.BytesIO(png))
        # 1600 wide, single-panel height, non-blank.
        assert arr.shape[1] == 1600 and 400 <= arr.shape[0] <= 700
        assert float(arr.std()) > 0.01


def test_levels_flow_into_stack_render():
    png_a = _full_chart()
    png_b = _full_chart(entry=4165.0)
    assert png_a != png_b
    png_fill = _full_chart(fill_price=4155.5)
    assert png_fill != png_a
    # A different H4 frame changes the render (H4 panel is real).
    png_h4 = _full_chart(h4=_frame(80, "4h", 4200.0))
    assert png_h4 != png_a
    # A different entry-TF frame changes the render.
    png_e = _full_chart(entry_frame=_frame(200, "15min", 4200.0))
    assert png_e != png_a


def test_missing_h4_panel_labeled_not_faked():
    png_full = _full_chart()
    png_no_h4 = _full_chart(h4=None)
    assert png_no_h4[0][:8] == b"\x89PNG\r\n\x1a\n"
    assert sum(len(p) for p in png_no_h4) > 10_000
    # Missing H4 changes the render (labeled panel) but never crashes.
    assert png_no_h4 != png_full
    # An empty H4 frame behaves like a missing one — no invented bars.
    empty_h4 = _frame(80, "4h", 4160.0).iloc[:0]
    png_empty = _full_chart(h4=empty_h4)
    assert png_empty[0][:8] == b"\x89PNG\r\n\x1a\n"
    assert png_empty != png_full


def test_missing_entry_frame_labeled_not_faked():
    png_full = _full_chart()
    png_no_entry = _full_chart(entry_frame=None)
    assert png_no_entry[2][:8] == b"\x89PNG\r\n\x1a\n"
    assert png_no_entry != png_full


def test_entry_clock_m30_panel():
    pngs = _full_chart(
        entry_frame=_frame(120, "30min", 4160.0),
        verdict=_verdict(entry_clock="M30"))
    assert all(p[:8] == b"\x89PNG\r\n\x1a\n" for p in pngs)
    assert sum(len(p) for p in pngs) > 10_000


def test_blueprint_style_and_bad_style():
    png_classic = _full_chart()
    png_blue = _full_chart(style="blueprint")
    assert all(p[:8] == b"\x89PNG\r\n\x1a\n" for p in png_blue)
    assert png_blue != png_classic
    with pytest.raises(ValueError):
        _full_chart(style="line")


def test_empty_h1_raises():
    with pytest.raises(ValueError):
        _full_chart(h1=_frame(150, "h", 4160.0).iloc[:0])


class _FakeExecutor:
    def connect(self, **kw):
        return True, "fake connected"

    def positions(self, symbol=None):
        return []


def _runner(tmp_path, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk_state.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        charts_dir=tmp_path / "mt5_charts", **cfg_kw)
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5(base_price=3950.0))
    feed.connect()
    runner = MT5Runner(cfg, feed=feed, executor=_FakeExecutor())
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    # Align panel prices at the signal's level: FakeMT5 drifts
    # +0.1/bar, so TFs with different bar counts end hundreds
    # apart and chart review (audit P3) rejects every level as
    # outside some panel's ylim.  Real TFs share one price.
    frames = dict(runner._stack.frames)
    for tf, n, freq in (("D1", 90, "D"), ("H4", 220, "4h"),
                        ("H1", 220, "h"), ("M30", 220, "30min"),
                        ("M15", 220, "15min"), ("M5", 220, "5min"),
                        ("M1", 300, "min")):
        if tf in frames:
            frames[tf] = _frame(n, freq, 4142.0, step=4.0)
    runner._stack = TimeframeStack.from_frames(frames)
    # Situation snapshot: chart review sources pool overlays
    # from it (audit P3); live, closes refresh it before any
    # signal chart is built.
    runner._situation_on_closes(
        set(frames), {"time": "2026-10-14T12:00:00+00:00",
                      "mid": 4155.0})
    return runner


def test_runner_passes_h4_and_entry_frames(tmp_path, monkeypatch):
    runner = _runner(tmp_path)
    seen = {}

    def recorder(*args, **kwargs):
        seen.update(kwargs)
        from goldenswing.charts.engine import render_mt5_roles as real
        return real(*args, **kwargs)

    # 2026-11-05: the alert default renders through the role trio;
    # the invariant this test guards is unchanged — the runner
    # hands the chart layer the WHOLE stack, not just H1. The
    # legacy render_mt5_signal seam is exercised by the blueprint
    # style test below.
    monkeypatch.setattr(
        "goldenswing.execution.mt5_runner.render_mt5_roles", recorder)
    pngs, paths = runner._build_chart(
        _sig(), _verdict(), alert_id="MT5-test-100",
        playbook="fvg_midline")
    assert pngs is not None and len(pngs) == 3
    assert all(p[:8] == b"\x89PNG\r\n\x1a\n" for p in pngs)
    assert paths is not None and len(paths) == 3
    assert all(p.exists() for p in paths)
    # The runner passed the whole stack, not just H1.
    frames = seen["frames"]
    assert frames["H4"] is not None and len(frames["H4"]) > 0
    assert frames["M15"] is not None and len(frames["M15"]) > 0
    assert seen["entry_clock"] == "M15"


def test_runner_chart_without_h4_still_builds(tmp_path):
    runner = _runner(tmp_path)
    frames = dict(runner._stack.frames)
    frames.pop("H4", None)
    runner._stack = TimeframeStack.from_frames(frames)
    pngs, paths = runner._build_chart(
        _sig(), _verdict(), alert_id="MT5-test-noh4",
        playbook="fvg_midline")
    assert pngs is not None and len(pngs) == 3
    assert all(p[:8] == b"\x89PNG\r\n\x1a\n" for p in pngs)
    assert paths is not None and all(p.exists() for p in paths)


def test_runner_chart_blueprint_style(tmp_path):
    runner = _runner(tmp_path, chart_style="blueprint")
    pngs, paths = runner._build_chart(
        _sig(), _verdict(), alert_id="MT5-test-blue",
        playbook="fvg_midline")
    assert pngs is not None and len(pngs) == 3
    assert all(p[:8] == b"\x89PNG\r\n\x1a\n" for p in pngs)
    pngs_classic, _ = _runner(tmp_path)._build_chart(
        _sig(), _verdict(), alert_id="MT5-test-cl",
        playbook="fvg_midline")
    assert pngs != pngs_classic
