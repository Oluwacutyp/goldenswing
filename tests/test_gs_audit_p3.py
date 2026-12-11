"""Audit P3: charts as inspectable analytical artifacts.

Every plotted object carries its source observation; the
artifact record rides the chart; the review check REJECTS
overlapping labels, stale levels, off-screen annotations and
signal mismatches; the golden pins the real-cycle render.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd
import pytest

TREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "scripts"))
sys.path.insert(0, str(TREE / "tests"))

from goldenswing.charts.artifact import (
    GOLDEN_CHANGED_FRAC_TOL,
    GOLDEN_MEAN_TOL,
    ChartObject,
    build_artifact_record,
    collect_chart_objects,
    png_pixel_diff,
    record_sha,
    review_chart,
)
from goldenswing.charts.engine import (
    _render_mt5_roles_mpl,
)
from goldenswing.charts.signal_model import (
    lifecycle_from_events,
)

M1_DIR = Path("/home/hatch/workspace/gs-vertical-slice-verify/data")
GOLDEN_DIR = TREE / "tests" / "fixtures" / "chart_golden_p3"

# The P4 proven TAKE cycle: D1+H4 anchor -1, swing desk SHORT.
AS_OF = "2026-09-09T20:40:00Z"
ALERT_ID = "MT5-desk_swing-783"
SIGNAL = {"entry": 4399.57, "stop": 4448.23,
          "targets": [4282.62], "direction": -1}


# ------------------------------------------------------------- fixtures
def _frame(n, freq, t0, base=4400.0, drift=-0.3):
    idx = pd.date_range(t0, periods=n, freq=freq, tz="UTC")
    close = base + np.cumsum(np.full(n, drift)) \
        + np.sin(np.arange(n) * 0.7) * 1.2
    open_ = np.roll(close, 1)
    open_[0] = close[0] - 0.2
    return pd.DataFrame(
        {"open": open_, "high": np.maximum(open_, close) + 0.5,
         "low": np.minimum(open_, close) - 0.5, "close": close,
         "volume": np.full(n, 150.0), "real_volume": 0,
         "spread": 30},
        index=idx)


def _frames():
    """Small owned frames: H4 150 bars, H1 300 bars, M5 200 bars,
    H2 derived."""
    h4 = _frame(150, "4h", "2026-08-20 00:00", base=4450.0)
    h1 = _frame(300, "h", "2026-08-28 00:00", base=4450.0)
    m5 = _frame(200, "5min", "2026-09-09 04:00", base=4400.0)
    return {"H4": h4, "H1": h1, "M5": m5, "H2": h1.iloc[::2].copy()}


def _obj(**over):
    kw = {"kind": "trade-level", "role": "entry", "panel": "trade",
          "tf": "H2", "ts": "2026-09-09T20:40:00+00:00",
          "price": 4399.57, "label": " ENTRY 4399.6 ",
          "source_obs_id": "signal:MT5-desk_swing-783:"
                           "2026-09-09T20:40:00+00:00",
          "source_kind": "signal", "edge_label": True}
    kw.update(over)
    return ChartObject(**kw)


def _panel(**over):
    kw = {"role": "trade", "tf": "H2", "ylim": [4250.0, 4500.0],
          "height_px": 1000.0,
          "frame_start": "2026-09-09T00:00:00+00:00",
          "frame_end": "2026-09-09T20:40:00+00:00"}
    kw.update(over)
    return kw


def _record(objects, **over):
    kw = {"chart_id": "MT5-desk_swing-783-trade",
          "instrument": "XAUUSD", "playbook": "desk_swing",
          "tf": "H2", "as_of": "2026-09-09T20:40:00+00:00",
          "objects": list(objects), "refused": [],
          "provenance": {"commit": "a25345c1", "dirty_tree": False,
                         "run_id": "test-run"},
          "renderer": "matplotlib-fallback",
          "panels": [_panel()]}
    kw.update(over)
    return build_artifact_record(**kw)


# ------------------------------------------------- refusal: no source
def test_object_without_source_is_refused_and_named():
    # The record builder is a serializer — it stores what it is
    # given.  The REVIEW is what refuses an object with no source:
    # the chart plots the stop but nothing attests it.
    good = _obj()
    bad = _obj(role="stop", price=4448.23, source_obs_id="",
               label=" STOP 4448.2 ")
    record = _record([good, bad])
    assert len(record["objects"]) == 2
    verdict = review_chart(record, frames=_frames(),
                           signal=SIGNAL)
    assert verdict["verdict"] == "REJECT"
    missing = [d for d in verdict["defects"]
               if d["kind"] == "missing-source"]
    assert len(missing) == 1
    assert "stop" in missing[0]["detail"]


# ------------------------------------------------- review: clean chart
def test_review_passes_a_clean_chart():
    objs = [
        _obj(),
        _obj(role="stop", price=4448.23, label=" STOP 4448.2 "),
        _obj(role="target-1", price=4282.62,
             label=" T1 4282.6 "),
    ]
    record = _record(objs)
    verdict = review_chart(record, frames=_frames(),
                           signal=SIGNAL)
    assert verdict == {"verdict": "PASS", "defects": []}


# ------------------------------------------------- review: overlap
def test_review_rejects_overlapping_labels():
    # Eight edge labels on a 100px-tall panel: 8 x 18px = 144px
    # of labels cannot fit in 92px of axis, however the engine's
    # own de-collision shifts them — the replay overflows the axis
    # top and the labels it cannot place must be named.
    prices = [4285.0, 4290.0, 4295.0, 4300.0, 4305.0, 4310.0,
              4400.0, 4402.0]
    objs = [_obj(price=prices[0], label=" ENTRY 4285.0 "),
            _obj(role="stop", price=prices[7],
                 label=" STOP 4402.0 ")]
    for rank, price in enumerate(prices[1:7], start=1):
        objs.append(_obj(role=f"target-{rank}", price=price,
                         label=f" T{rank} {price:.1f} "))
    record = _record(objs, panels=[_panel(height_px=100.0)])
    verdict = review_chart(
        record, frames=_frames(),
        signal={"entry": 4285.0, "stop": 4402.0,
                "targets": prices[1:7], "direction": -1})
    assert verdict["verdict"] == "REJECT"
    over = [d for d in verdict["defects"]
            if d["kind"] == "overlapping-labels"]
    assert len(over) == 1
    assert "4402.0" in over[0]["detail"]


def test_review_passes_labels_the_gap_can_separate():
    # 30 points apart on the same panel: ~120px — separable.
    objs = [
        _obj(price=4400.0, label=" ENTRY 4400.0 "),
        _obj(role="stop", price=4430.0, label=" STOP 4430.0 "),
        _obj(role="target-1", price=4282.62,
             label=" T1 4282.6 "),
    ]
    record = _record(objs)
    verdict = review_chart(record, frames=_frames(),
                           signal={**SIGNAL, "entry": 4400.0,
                                   "stop": 4430.0})
    assert verdict["verdict"] == "PASS"


# ------------------------------------------------- review: stale level
def test_review_rejects_a_stale_level():
    # A bar-sourced zone whose source bar predates the H1
    # owned frame (first bar 2026-08-28) — aged out, stale.
    frames = _frames()
    zone = _obj(kind="zone-level", role="support", panel="context",
                tf="H1", ts="2026-08-01T00:00:00+00:00",
                price=4400.0, label=" H1 MAJOR 4400.0 ",
                source_obs_id="bar:H1:2026-08-01T00:00:00+00:00",
                source_kind="bar")
    record = _record(
        [_obj(), _obj(role="stop", price=4448.23,
                      label=" STOP 4448.2 "),
         _obj(role="target-1", price=4282.62,
              label=" T1 4282.6 "), zone],
        panels=[_panel(), _panel(role="context", tf="H1",
                                 ylim=[4250.0, 4500.0])])
    verdict = review_chart(record, frames=frames, signal=SIGNAL)
    assert verdict["verdict"] == "REJECT"
    stale = [d for d in verdict["defects"]
             if d["kind"] == "stale-level"]
    assert len(stale) == 1
    assert "2026-08-01" in stale[0]["detail"]
    assert stale[0]["object"] == zone.source_obs_id


def test_review_passes_a_bar_sourced_level_inside_its_frame():
    frames = _frames()
    first = frames["H1"].index[0]
    zone = _obj(kind="zone-level", role="support", panel="context",
                tf="H1", ts=str(first), price=4400.0,
                label=" H1 MAJOR 4400.0 ",
                source_obs_id=f"bar:H1:{first.isoformat()}",
                source_kind="bar")
    record = _record(
        [_obj(), _obj(role="stop", price=4448.23,
                      label=" STOP 4448.2 "),
         _obj(role="target-1", price=4282.62,
              label=" T1 4282.6 "), zone],
        panels=[_panel(), _panel(role="context", tf="H1",
                                 ylim=[4250.0, 4500.0])])
    verdict = review_chart(record, frames=frames, signal=SIGNAL)
    assert verdict["verdict"] == "PASS"


# ------------------------------------------------- review: off-screen
def test_review_rejects_an_off_screen_annotation():
    # A target far above the panel ylim (4250–4500): drawn,
    # clipped, never admitted — off-screen.
    objs = [
        _obj(),
        _obj(role="stop", price=4448.23, label=" STOP 4448.2 "),
        _obj(role="target-1", price=4282.62,
             label=" T1 4282.6 "),
        _obj(kind="fib-level", role="fib", panel="trade",
             tf="H1", ts="2026-09-09T18:00:00+00:00",
             price=5000.0, label=" 0.786 ",
             source_obs_id="bar:H1:2026-09-09T18:00:00+00:00",
             source_kind="bar"),
    ]
    record = _record(objs)
    verdict = review_chart(record, frames=_frames(),
                           signal=SIGNAL)
    assert verdict["verdict"] == "REJECT"
    off = [d for d in verdict["defects"]
           if d["kind"] == "off-screen"]
    assert len(off) == 1
    assert "5000.0" in off[0]["detail"]


# ------------------------------------------------- review: signal mismatch
def test_review_rejects_a_signal_mismatch():
    # The chart's entry object says 4410; the signal says
    # 4399.57 — the chart does not show the signal it claims.
    objs = [
        _obj(price=4410.0, label=" ENTRY 4410.0 "),
        _obj(role="stop", price=4448.23, label=" STOP 4448.2 "),
        _obj(role="target-1", price=4282.62,
             label=" T1 4282.6 "),
    ]
    record = _record(objs)
    verdict = review_chart(record, frames=_frames(),
                           signal=SIGNAL)
    assert verdict["verdict"] == "REJECT"
    mis = [d for d in verdict["defects"]
           if d["kind"] == "signal-mismatch"]
    assert len(mis) == 1
    assert "entry" in mis[0]["detail"]
    assert "4410.0" in mis[0]["detail"]


def test_review_rejects_a_missing_signal_target():
    objs = [
        _obj(),
        _obj(role="stop", price=4448.23, label=" STOP 4448.2 "),
    ]
    record = _record(objs)
    verdict = review_chart(record, frames=_frames(),
                           signal=SIGNAL)
    assert verdict["verdict"] == "REJECT"
    mis = [d for d in verdict["defects"]
           if d["kind"] == "signal-mismatch"]
    assert any("target-1" in d["detail"] for d in mis)


def test_review_tolerates_a_one_tick_rounding():
    objs = [
        _obj(price=4399.58, label=" ENTRY 4399.6 "),
        _obj(role="stop", price=4448.23, label=" STOP 4448.2 "),
        _obj(role="target-1", price=4282.62,
             label=" T1 4282.6 "),
    ]
    record = _record(objs)
    verdict = review_chart(record, frames=_frames(),
                           signal=SIGNAL)
    assert verdict["verdict"] == "PASS"


# ------------------------------------------------- record + provenance
def test_artifact_record_carries_p0_provenance_and_hash():
    record = _record([_obj()])
    assert record["provenance"]["commit"] == "a25345c1"
    assert record["provenance"]["run_id"] == "test-run"
    assert record["provenance"]["dirty_tree"] is False
    sha = record_sha(record)
    assert len(sha) == 64
    assert record["record_sha"] == sha
    # The hash is over the record content, not the hash field.
    assert record_sha({k: v for k, v in record.items()
                       if k != "record_sha"}) == sha


def test_collect_chart_objects_sources_trade_levels_from_signal():
    lc = lifecycle_from_events(
        direction=-1, entry_ref=4399.57,
        structural_stop=4448.23, targets=(4282.62,),
        state="planned")
    objects, refused = collect_chart_objects(
        lifecycle=lc, context=None, entry_study=None,
        studies={"nearby": [], "fib_levels": None,
                 "ote_band": None, "fib_range": None},
        frames=_frames(), alert_id=ALERT_ID, as_of=AS_OF,
        situation_id="sit-2026-09-09T20:40", clocks=None)
    assert refused == []
    by_role = {o.role: o for o in objects}
    assert by_role["entry"].price == 4399.57
    assert by_role["entry"].source_obs_id == (
        f"signal:{ALERT_ID}:{AS_OF}")
    assert by_role["stop"].price == 4448.23
    assert by_role["target-1"].price == 4282.62
    assert all(o.source_kind == "signal" for o in objects)


def test_collect_chart_objects_refuses_an_unsourceable_zone():
    # A nearby zone dict with no swing_ts: the level reaches the
    # context panel through htf_levels, but the collector cannot
    # name its source bar, so it refuses it by name.
    from goldenswing.charts.signal_model import ContextStudy

    lc = lifecycle_from_events(
        direction=-1, entry_ref=4399.57,
        structural_stop=4448.23, targets=(4282.62,),
        state="planned")
    ctx = ContextStudy(htf_levels=((4410.0, "H1", "MAJOR"),))
    objects, refused = collect_chart_objects(
        lifecycle=lc, context=ctx, entry_study=None,
        studies={"nearby": [{"level": 4410.0, "tier": "MAJOR",
                             "side": "resistance", "tf": "H1",
                             "swing_ts": ""}],
                 "fib_levels": None, "ote_band": None,
                 "fib_range": None},
        frames=_frames(), alert_id=ALERT_ID, as_of=AS_OF,
        situation_id="sit-2026-09-09T20:40", clocks=None)
    assert len(refused) == 1
    assert refused[0]["role"] == "resistance"
    assert "swing_ts" in refused[0]["reason"]
    assert all(o.role != "resistance" for o in objects)


# ------------------------------------------------- blueprint
def _blueprint_inputs():
    from goldenswing.charts.signal_model import ChartClocks

    frames = _frames()
    h1 = frames["H1"]
    hi = float(h1["high"].max())
    lo = float(h1["low"].min())
    lc = lifecycle_from_events(
        direction=-1, entry_ref=4399.57,
        structural_stop=4420.0, targets=(4370.0,),
        state="planned")
    studies = {
        "nearby": [{"level": float(h1["close"].iloc[-60]),
                    "tier": "MAJOR", "side": "resistance",
                    "tf": "H1",
                    "swing_ts": str(h1.index[250])}],
        "fib_levels": [(0.618, lo + 0.618 * (hi - lo))],
        "ote_band": (lo + 0.618 * (hi - lo),
                     lo + 0.786 * (hi - lo)),
        "fib_range": (lo, hi)}
    clocks = ChartClocks(management_tf="H1", context_tf="H4",
                         entry_tf="M5", source="test")
    qm = {"head": 4415.0, "neckline": 4405.0, "level": 4395.0,
          "direction": -1, "touch_ts": None}
    zone = {"top": 4410.0, "bottom": 4390.0, "kind": "OB"}
    return frames, lc, studies, clocks, qm, zone


def test_blueprint_collection_places_objects_per_panel():
    frames, lc, studies, clocks, qm, zone = _blueprint_inputs()
    objects, refused = collect_chart_objects(
        lifecycle=lc, context=None, entry_study=None,
        studies=studies, frames=frames, alert_id=ALERT_ID,
        as_of=AS_OF, situation_id="sit-2026-09-09T20:40",
        clocks=clocks, style="blueprint", zone=zone,
        qm_pattern=qm)
    assert refused == []
    by_panel: dict = {}
    for o in objects:
        by_panel.setdefault(o.panel, []).append(o)
    # Trade levels + the nearby zone ride every panel.
    for panel in ("trade", "context", "entry"):
        roles = {o.role for o in by_panel[panel]}
        assert {"entry", "stop", "target-1", "2r"} <= roles
        assert "resistance" in roles
    # Fib rides whichever panel IS H1 — here the trade panel
    # (management H1); the OTE label sits at the band high.
    assert {o.role for o in by_panel["trade"]} >= {"fib", "ote"}
    assert "fib" not in {o.role for o in by_panel["context"]}
    assert "fib" not in {o.role for o in by_panel["entry"]}
    fib = next(o for o in by_panel["trade"] if o.role == "fib")
    assert fib.source_kind == "bar"
    assert fib.source_obs_id.startswith("bar:H1:")
    # QM rides the entry panel only; the zone band the context
    # panel only (and its label is in-chart, not an edge label).
    assert {"qm-head", "qm-neckline", "qm-level"} <= {
        o.role for o in by_panel["entry"]}
    assert "qm-head" not in {o.role for o in by_panel["trade"]}
    band = next(o for o in by_panel["context"]
                if o.kind == "zone-band")
    assert band.panel == "context"
    assert band.edge_label is False
    assert band.source_kind == "signal"


def test_blueprint_review_flags_off_screen_levels_per_panel():
    from goldenswing.charts.artifact import panels_for_blueprint

    frames, lc, studies, clocks, qm, zone = _blueprint_inputs()
    objects, refused = collect_chart_objects(
        lifecycle=lc, context=None, entry_study=None,
        studies=studies, frames=frames, alert_id=ALERT_ID,
        as_of=AS_OF, situation_id="sit-2026-09-09T20:40",
        clocks=clocks, style="blueprint", zone=zone,
        qm_pattern=qm)
    panels = panels_for_blueprint(
        frames=frames, entry=4399.57, stop=4420.0,
        broker_stop=None, targets=[4370.0], fill_price=None,
        zone=zone, qm_pattern=qm, clocks=clocks)
    record = build_artifact_record(
        chart_id="bp-test", instrument="XAUUSD",
        playbook="desk_swing", tf="H1", as_of=AS_OF,
        objects=objects, refused=refused,
        provenance={"commit": "a25345c1", "dirty_tree": False,
                    "run_id": "test-run"},
        renderer="blueprint", panels=panels)
    verdict = review_chart(
        record, frames=frames,
        signal={"entry": 4399.57, "stop": 4420.0,
                "targets": [4370.0], "direction": -1})
    # The blueprint admits only the trade levels to each panel's
    # axis, so levels that belong to another panel's range sit
    # off-screen there — the review names each one on its own
    # panel, and never on a panel that admits it.
    assert verdict["verdict"] == "REJECT"
    off = [d for d in verdict["defects"]
           if d["kind"] == "off-screen"]
    assert len(off) == 10
    flagged = {(d["detail"].split(" at ")[0],
                d["detail"].split(" panel ylim")[0].rsplit(" ", 1)[-1])
               for d in off}
    # target-1: admitted on trade + entry, off-screen on context.
    assert ("trade-level target-1", "context") in flagged
    assert ("trade-level target-1", "trade") not in flagged
    assert ("trade-level target-1", "entry") not in flagged
    # QM geometry: drawn on the entry panel only, and its prices
    # sit above that panel's range.
    assert ("qm-head qm-head", "entry") in flagged
    assert ("qm-head qm-head", "trade") not in flagged
    # The OTE label sits at the band high — above the trade
    # panel's admitted range.
    assert ("ote-band ote", "trade") in flagged


# ------------------------------------------------- golden (real cycle)
def _drive_p3_cycle():
    """The real 2026-09-09 cycle, P4 driver shape: warm start
    at 18:00, three ticks, manual re-fire at 20:40. Returns
    (frames, lifecycle, context, entry_study, clocks, order)."""
    import tempfile

    from goldenswing.execution.acceptance import (
        ACCEPTANCE_AS_OF,
        ACCEPTANCE_REFIRE,
        ACCEPTANCE_TICKS,
        _acceptance_tick,
        _ReplayExecutor,
        _ReplayFeed,
        _ReplayScore,
    )
    from goldenswing.execution.mt5_runner import (
        MT5Runner,
        MT5RunnerConfig,
        TimeframeStack,
    )
    from goldenswing.intelligence.data import (
        load_frames,
    )
    from goldenswing.live.derived_frames import (
        derive_owned_new,
    )
    from goldenswing.live.hierarchy import NINE_TFS

    as_of = pd.Timestamp(ACCEPTANCE_AS_OF, tz="UTC")
    warm = load_frames(as_of, data_dir=TREE / "data",
                       m1_dir=M1_DIR)
    later = load_frames(pd.Timestamp("2026-09-10T04:40:00Z"),
                        data_dir=TREE / "data", m1_dir=M1_DIR)
    feed_tfs = ("D1", "H4", "H1", "M30", "M15", "M5", "M1")
    combined = {tf: later[tf] for tf in feed_tfs}
    price = float(warm["M5"]["close"].iloc[-1])
    work_dir = Path(tempfile.mkdtemp(prefix="p3-golden-"))
    cfg = MT5RunnerConfig(
        journal_path=work_dir / "mt5_journal.jsonl",
        risk_state_path=work_dir / "mt5_risk.json",
        kill_switch_path=work_dir / "mt5_KILL",
        news_pause_enabled=False)
    runner = MT5Runner(cfg, feed=_ReplayFeed(
        {tf: warm[tf] for tf in feed_tfs}, combined),
        executor=_ReplayExecutor(), news_calendar=None)
    runner._send_alert = lambda *a, **k: None
    # Capture-only: record the signal + verdict the live alert
    # path hands the chart builder, without rendering (the
    # golden renders deterministically below, from the runner's
    # own builders, mirroring _build_chart's trio path).
    captured: list = []

    def _capture(sig, verdict, **kw):
        captured.append({"sig": sig, "verdict": verdict,
                         "kw": kw})
        return None, None

    runner._build_chart = _capture
    runner._score_for = lambda **kw: _ReplayScore(70.0, 25.0, 15.0)
    feed = runner.feed
    _warm_frames = feed.warm_start_all()
    runner._stack = TimeframeStack.from_frames(_warm_frames)
    derived = derive_owned_new(runner._stack.frames,
                               runner._stack.cursors, as_of=as_of)
    for _tf, _frame in derived.items():
        _accepted, _rejected = runner._stack.append(_tf, _frame)
    for tf, frame in runner._stack.frames.items():
        if len(frame):
            from goldenswing.live.hierarchy import TF_MINUTES
            runner._last_processed[tf] = (
                frame.index[-1]
                + pd.Timedelta(minutes=TF_MINUTES[tf]))
    runner._situation_on_closes(
        list(NINE_TFS), _acceptance_tick(price, as_of))
    stats: dict = {}
    for when_s in ACCEPTANCE_TICKS:
        when = pd.Timestamp(when_s, tz="UTC")
        feed.now = when
        m5_closed = combined["M5"][
            combined["M5"].index
            + pd.Timedelta(minutes=5) <= when]
        tick_price = float(m5_closed["close"].iloc[-1])
        tick = _acceptance_tick(tick_price, when)
        runner._last_tick = tick
        runner._health.note_tick(tick["time"])
        runner._tick_count += 1
        runner._refresh_bars(tick, stats)
    when40 = pd.Timestamp(ACCEPTANCE_REFIRE, tz="UTC")
    feed.now = when40
    m5_40 = combined["M5"][
        combined["M5"].index
        + pd.Timedelta(minutes=5) <= when40]
    tick40 = _acceptance_tick(float(m5_40["close"].iloc[-1]),
                              when40)
    runner._last_tick = tick40
    runner._health.note_tick(tick40["time"])
    runner._tick_count += 1
    runner._refresh_bars(tick40, stats)
    runner._run_desks(["H2"], stats, tick40)
    orders = list(runner.executor.orders)
    # The cycle now legitimately places a second order: the
    # consolidated-desk Levels H4 SUP Buy route (live since the
    # desk lane) fires on an M15 close inside the cycle and its
    # market order fills.  The golden is about the desk_swing
    # order, so select it by alert id.
    swing = [o for o in orders
             if str(o.get("alert_id") or "").startswith(
                 "MT5-desk_swing")]
    assert len(swing) == 1, (
        f"expected one desk_swing order, got {orders}")
    order = swing[0]
    # The SIGNAL chart call: no suffix, no fill — the planned
    # lifecycle the alert path builds the chart from.  Select it
    # by the desk_swing order's alert id: the cycle now also
    # carries the consolidated-desk Levels fill chart (its own
    # alert id), and the bare first-match / captured[0] fallback
    # would pick the Levels signal instead of the desk_swing one.
    assert captured, "the cycle never called _build_chart"
    call = next(
        (c for c in captured
         if (c["kw"].get("alert_id") or "") == order["alert_id"]
         and not c["kw"].get("suffix")
         and c["kw"].get("fill_price") is None),
        next(
            (c for c in captured
             if (c["kw"].get("alert_id") or "")
             == order["alert_id"]),
            captured[0]))
    sig, verdict = call["sig"], call["verdict"]
    # Mirror _build_chart's trio path exactly, through the
    # runner's own builders — no hand-built studies.
    from goldenswing.charts.engine import (
        build_context_study,
        build_entry_study,
    )
    from goldenswing.charts.signal_model import (
        score_text,
    )
    from goldenswing.execution.playbook_registry import (
        spec_for,
    )

    frames = dict(runner._stack.frames)
    h1 = frames["H1"]
    entry = float(sig.entry_ref)
    atr = float(getattr(sig, "atr", 0.0) or 0.0)
    zone = (verdict or {}).get("zone")
    entry_clock = (verdict or {}).get("entry_clock") or "M15"
    clocks = runner._chart_clocks_for(
        sig, verdict, "desk_swing", entry_clock, frames)
    freshness = runner._chart_freshness(frames, clocks)
    st = runner._studies_for_chart(h1, entry, atr, zone)
    lc = runner._lifecycle_for_chart(
        sig, ticket=order["ticket"])
    ctx = build_context_study(
        frames.get(clocks.context_tf), entry=entry,
        verdict=verdict, nearby_zones=st["nearby"])
    spec = spec_for("desk_swing")
    es = build_entry_study(
        sig=sig, verdict=verdict,
        qm_pattern=runner._qm_pattern_for_chart(
            sig, verdict, "desk_swing"),
        playbook="desk_swing",
        declared_studies=tuple(spec.chart_studies or ())
        if spec is not None else (),
        clocks=clocks)
    return {"frames": frames, "lifecycle": lc, "context": ctx,
            "entry_study": es, "clocks": clocks,
            "freshness": freshness,
            "score_line": score_text(
                call["kw"].get("decision_score")),
            "entry_clock": entry_clock, "order": order,
            "runner": runner, "studies": st,
            "situation_id": runner._current_situation_id(),
            "alert_id": call["kw"].get("alert_id") or ALERT_ID,
            "sig": sig, "verdict": verdict}


@pytest.fixture(scope="module")
def real_cycle():
    return _drive_p3_cycle()


def _golden_pngs(cycle, **over):
    kw = {"frames": cycle["frames"],
          "lifecycle": cycle["lifecycle"],
          "context": cycle["context"],
          "entry_study": cycle["entry_study"],
          "instrument": "XAUUSD", "playbook": "desk_swing",
          "score_line": cycle["score_line"],
          "entry_clock": cycle["entry_clock"],
          "clocks": cycle["clocks"],
          "freshness": cycle["freshness"]}
    kw.update(over)
    return _render_mt5_roles_mpl(**kw)


def test_golden_matches_the_real_cycle(real_cycle):
    assert GOLDEN_DIR.is_dir(), "golden dir missing — generate it"
    pngs = _golden_pngs(real_cycle)
    assert len(pngs) == 3
    for i, png in enumerate(pngs):
        golden = (GOLDEN_DIR / f"role-{i}.png").read_bytes()
        diff = png_pixel_diff(png, golden)
        assert diff["mean_abs"] <= GOLDEN_MEAN_TOL, (
            f"role {i} render drifted past tolerance "
            f"{GOLDEN_MEAN_TOL}: mean_abs={diff['mean_abs']:.3f} "
            f"max_abs={diff['max_abs']:.1f}")
        assert diff["changed_frac"] <= GOLDEN_CHANGED_FRAC_TOL, (
            f"role {i} render drifted: "
            f"changed_frac={diff['changed_frac']:.6f}")
    # The golden record pins the object list the render drew.
    record = json.loads(
        (GOLDEN_DIR / "golden_record.json").read_text())
    assert record["playbook"] == "desk_swing"
    assert record["objects"], "golden record carries no objects"


def test_golden_catches_a_deliberate_render_change(real_cycle):
    from dataclasses import replace

    pngs = _golden_pngs(real_cycle)
    lc = real_cycle["lifecycle"]
    moved = replace(lc, structural_stop=lc.structural_stop + 10.0)
    changed = _golden_pngs(real_cycle, lifecycle=moved)
    # Mean_abs is too blunt for one moved line (role 1 moves
    # only 0.25); the changed-pixel share is the discriminator —
    # measured 0.0043–0.040 across the trio for a +10 stop move,
    # 0.0000 for an identical re-render.
    for i, (a, b) in enumerate(zip(pngs, changed)):
        diff = png_pixel_diff(a, b)
        assert diff["changed_frac"] > GOLDEN_CHANGED_FRAC_TOL, (
            f"role {i}: moving the stop +10 must change the "
            f"render past tolerance, got "
            f"changed_frac={diff['changed_frac']:.6f}")
        assert diff["max_abs"] > 50.0, (
            f"role {i}: the moved stop must change some pixels "
            f"strongly, got max_abs={diff['max_abs']:.1f}")
