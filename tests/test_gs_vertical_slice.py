"""GoldenSwing vertical slice — failing-first tests.

One complete vertical slice (blueprint §4.1, §6, §7.3, §7.4; brief):
independent H4/H1/M15/M5/M1 intelligence, five synchronized charts,
a typed relationship explanation, one genuine strategy opportunity
with its own immutable timeframe-role map, an explainable signal +
chart bundle, simulated execution, and a reproducible run record —
all on real historical XAUUSD data, end to end.

Each test FAILS on base 4bd5a5dd (the intelligence module does not
exist) and PASSES after the slice lands.  No strategy rule is changed
to make a test pass; no lookahead; no majority vote; no fabricated
bars (M1 is real Dukascopy bid M1; H4 is aggregated from closed H1).
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

AS_OF = pd.Timestamp("2026-09-16 08:15:00", tz="UTC")
SYMBOL = "XAUUSD"

# Tree-relative paths: the tests run in whatever tree they live in.
REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"
# Vendored M1 fixture: real Dukascopy bid M1 for the 10-day lookback
# window ending at AS_OF (2026-09-06..16), so the tests are
# self-contained.  The full M1 history lives outside the repo; the
# driver takes it via --m1-dir / GS_M1_DATA_DIR / data/m1/.
M1_DIR = REPO / "tests" / "fixtures" / "m1"


def _frames():
    from goldenswing.intelligence.data import load_frames
    return load_frames(AS_OF, data_dir=DATA_DIR, m1_dir=M1_DIR)


def test_independent_snapshot_per_timeframe():
    """Each timeframe has its own reader/state — never overwritten by
    another timeframe's read (blueprint §4.1).  Nine timeframes now."""
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    frames = _frames()
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
              for tf in ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
                         "M3", "M1")}
    for tf, st in states.items():
        assert st.timeframe == tf
        assert st.symbol == SYMBOL
        assert st.as_of == AS_OF
        assert st.structure in ("uptrend", "downtrend", "range", "unclear")
        assert st.regime in ("trend", "range", "compression",
                             "transition", "unclear")
        assert st.atr > 0
        assert st.n_bars > 0
        assert st.data_quality == "ok"
    # The nine reads are independent: H4's structure is H4's own, not
    # a copy of H1's, and M1's last close is M1's own bar.
    assert states["M1"].last_close_ts == pd.Timestamp(
        "2026-09-16 08:14:00", tz="UTC")
    assert states["H1"].last_close_ts == pd.Timestamp(
        "2026-09-16 07:00:00", tz="UTC")
    assert states["H4"].last_close_ts == pd.Timestamp(
        "2026-09-16 04:00:00", tz="UTC")
    assert states["D1"].last_close_ts == pd.Timestamp(
        "2026-09-15", tz="UTC")
    assert states["H2"].last_close_ts == pd.Timestamp(
        "2026-09-16 06:00:00", tz="UTC")
    assert states["M30"].last_close_ts == pd.Timestamp(
        "2026-09-16 07:30:00", tz="UTC")
    assert states["M3"].last_close_ts == pd.Timestamp(
        "2026-09-16 08:12:00", tz="UTC")


def test_m1_reader_uses_real_m1_bars():
    """M1 is a first-class reader on real M1 bars — never
    manufactured from M5/M15/H1 (charter §3.3, blueprint §4.2)."""
    frames = _frames()
    m1 = frames["M1"]
    m5 = frames["M5"]
    assert len(m1) > 1000
    # M1 bars are 1-minute bars, not a resample of M5.
    assert (m1.index[1] - m1.index[0]) == pd.Timedelta(minutes=1)
    assert len(m1) > 5 * len(m5)  # ~5x the M5 bars, as real M1 must be
    # M1 source is Dukascopy bid, not OANDA.
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    st = get_timeframe_snapshot(SYMBOL, "M1", AS_OF, frames)
    assert "dukascopy" in st.source.lower()
    assert "m5" not in st.source.lower()


def test_h4_aggregated_from_closed_h1_only():
    """H4 is derived from closed H1 bars only — no lookahead, no
    fabricated bar (blueprint §4.2)."""
    frames = _frames()
    h4 = frames["H4"]
    h1 = frames["H1"]
    assert len(h4) > 0
    # Every H4 bar's open/close is an H1 bar's open/close.
    assert h4.index[0] in h1.index
    # H4 high is the max H1 high inside the 4h window; low the min.
    w = h1.loc["2026-09-16 04:00":"2026-09-16 07:00"]
    bar = h4.loc["2026-09-16 04:00"]
    assert bar["high"] == pytest.approx(w["high"].max())
    assert bar["low"] == pytest.approx(w["low"].min())
    assert bar["open"] == pytest.approx(w["open"].iloc[0])
    assert bar["close"] == pytest.approx(w["close"].iloc[-1])


def test_no_lookahead_in_snapshots():
    """Every snapshot uses only bars closed by its as_of."""
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    frames = _frames()
    for tf, minutes in (("D1", 1440), ("H4", 240), ("H2", 120),
                        ("H1", 60), ("M30", 30), ("M15", 15),
                        ("M5", 5), ("M3", 3), ("M1", 1)):
        st = get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
        assert st.last_close_ts + pd.Timedelta(minutes=minutes) <= AS_OF
        assert st.last_close_ts <= AS_OF


def test_relationships_are_typed_not_a_vote():
    """Relationships are typed edges with evidence — disagreement is
    a relationship, not an auto-reject and not an averaged 'mixed'
    label (blueprint §5)."""
    from goldenswing.intelligence.relationships import explain_relationships
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    frames = _frames()
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
              for tf in ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
                         "M3", "M1")}
    rels = explain_relationships(states)
    assert len(rels.relationships) >= 8
    kinds = {r.kind for r in rels.relationships}
    assert kinds <= {"alignment", "pullback", "conflict",
                     "reversal_attempt", "sweep_confirmation",
                     "stale_or_missing", "sequence", "range_test"}
    assert "mixed" not in kinds and "vote" not in kinds
    for r in rels.relationships:
        assert r.from_tf in states and r.to_tf in states
        assert r.evidence  # every relationship names its evidence
        assert r.timestamp <= AS_OF  # no future evidence
    assert rels.plain_language  # a human-readable explanation exists
    assert len(rels.plain_language) > 100


def test_setup_carries_immutable_role_map():
    """The setup stores the blueprint §6 role map (exact names) and
    it is immutable — later stages consume it, never re-derive it
    from a family default."""
    from goldenswing.intelligence.roles import TimeframeRoleMap
    from goldenswing.intelligence.setup import Setup
    role_map = TimeframeRoleMap(
        context_tf="H4", formation_tf="M5", refinement_tf="M15",
        trigger_tf="M5", entry_tf="M5", management_tf="M5",
        invalidation_tf="M5", expected_horizon="M5 scalp, 30-120 min")
    setup = Setup(
        setup_id="qm_m5-20260916-0810-long", playbook="qm_m5",
        playbook_version="qm_m5 v1 (repo 4bd5a5dd)",
        direction=1, entry=4323.87, stop=4320.64,
        targets=[4330.395], role_map=role_map,
        formed_ts=pd.Timestamp("2026-09-16 08:10:00", tz="UTC"))
    assert setup.role_map.context_tf == "H4"
    assert setup.role_map.trigger_tf == "M5"
    assert setup.role_map.expected_horizon == "M5 scalp, 30-120 min"
    from dataclasses import FrozenInstanceError
    with pytest.raises(FrozenInstanceError):
        setup.role_map.trigger_tf = "H1"  # immutable
    # Lifecycle states are the blueprint §6 states.
    assert setup.state == "observed"
    setup.transition("formed", "QM touch confirmed on M5")
    assert setup.state == "formed"
    assert setup.history[-1]["state"] == "formed"
    assert setup.history[-1]["reason"] == "QM touch confirmed on M5"


def test_chart_bundle_nine_synchronized_charts():
    """One chart per timeframe (nine), one synchronized as-of + feed
    snapshot ID, overlays in data coordinates (time and price),
    thesis annotation, strategy version, role map, provenance
    (blueprint §7.3)."""
    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    assert bundle.as_of == AS_OF
    assert bundle.feed_snapshot_id  # one snapshot ID for the bundle
    assert set(bundle.charts) == {"D1", "H4", "H2", "H1", "M30", "M15",
                                  "M5", "M3", "M1"}
    for tf, spec in bundle.charts.items():
        assert spec.timeframe == tf
        assert spec.as_of == AS_OF
        assert len(spec.candles) > 0
        assert spec.image_path is not None
        assert Path(spec.image_path).exists()
        # Every overlay is in data coordinates (time + price).
        for ov in spec.overlays:
            assert ov.timestamp <= AS_OF  # no lookahead
            assert ov.price > 0
    assert bundle.thesis.formed and bundle.thesis.triggered
    assert bundle.thesis.confirms and bundle.thesis.invalidates
    assert bundle.role_map.trigger_tf == "M5"
    assert bundle.strategy_version


def test_visual_qa_annotations_match_events():
    """Deterministic visual QA (§7.4): annotations match the exact
    event time/price — no lookahead, no misaligned overlay.  A
    vision model is NOT the judge."""
    from goldenswing.intelligence.bundle import build_bundle
    from goldenswing.intelligence.charts import visual_qa
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    report = visual_qa(bundle)
    assert report.passed
    assert report.checked > 0
    assert report.failures == []
    # A deliberately misaligned overlay must fail the same check.
    bad = bundle.charts["M5"].overlays[0]
    bad.price = bad.price + 50.0  # move it off the real event price
    report2 = visual_qa(bundle)
    assert not report2.passed
    assert report2.failures


def test_simulated_execution_records_outcome():
    """The setup is tracked through simulated execution (fill, stop,
    targets, invalidation/expiry) and the outcome is recorded —
    never the live executor (blueprint §14)."""
    from goldenswing.intelligence.bundle import build_bundle
    from goldenswing.intelligence.simulate import simulate_setup
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    # build_bundle already simulated the setup and walked its
    # lifecycle to closed; the recorded outcome is bundle.outcome.
    # Re-simulating a closed setup would fabricate a second
    # execution and is refused (intel5a dead-setup gate).
    assert bundle.setup.state == "closed"
    with pytest.raises(ValueError, match="closed"):
        simulate_setup(bundle.setup, AS_OF, frames)
    outcome = bundle.outcome
    assert outcome.filled
    assert outcome.fill_price == pytest.approx(4323.87, abs=0.5)
    assert outcome.exit in ("target", "stop", "invalidated", "expired")
    assert outcome.r_net is not None
    # The replayed outcome must match the playbook's own simulation.
    assert outcome.exit == "target"
    # The bar opening AT as_of (08:15) is the first forward bar
    # and its high reaches the target: exit at the target level,
    # 2.03R.  (The old 2.64R dropped that bar and exited at the
    # next bar's gap open — a replay that skipped a real bar.)
    assert outcome.r_net == pytest.approx(2.03, abs=0.05)


def test_run_record_is_reproducible():
    """The whole run is recorded so the decision is reproducible:
    data source + as_of, per-timeframe states, relationships, setup
    + role map, signal, simulated execution, outcome."""
    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    b1 = build_bundle(SYMBOL, AS_OF, frames)
    b2 = build_bundle(SYMBOL, AS_OF, frames)
    r1 = b1.run_record()
    r2 = b2.run_record()
    assert r1["as_of"] == "2026-09-16T08:15:00+00:00"
    assert r1["symbol"] == SYMBOL
    assert r1["setup"]["role_map"]["trigger_tf"] == "M5"
    assert r1["simulated_outcome"]["exit"] == "target"
    # Same inputs → same record (deterministic, reproducible).
    assert json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True)
    assert r1["timeframes"]["M1"]["source"] != ""
    assert r1["relationships"]
    assert r1["signal"]["entry"] == pytest.approx(4323.87, abs=0.01)


# --- Charts rebuild (owner verdict 2026-12-08: the matplotlib PNGs
# are POOR).  The renderer is now TradingView Lightweight Charts
# (JS, dark theme, vendored library, no build step); the canonical
# chart spec objects do NOT change, only the renderer. ---


def test_html_bundle_is_produced():
    """The bundle is a self-contained HTML page (one page, five
    charts) plus one HTML file per chart, and the vendored
    Lightweight Charts library sits beside them — no CDN, no build
    step, openable in a browser on the owner's box."""
    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    out_dir = Path(bundle.out_dir)
    page = out_dir / "bundle.html"
    assert page.exists()
    html = page.read_text()
    assert "LightweightCharts" in html
    assert "bundle" in html.lower()
    lib = out_dir / "lightweight-charts.standalone.production.js"
    assert lib.exists()
    assert lib.stat().st_size > 100_000
    lib_text = lib.read_text()
    assert "LightweightCharts" in lib_text  # defines window.LightweightCharts
    assert "5.0.8" in lib_text[:500]  # pinned version in the header
    for tf in ("H4", "H1", "M15", "M5", "M1"):
        f = out_dir / f"chart_{tf.lower()}.html"
        assert f.exists()
        text = f.read_text()
        assert "LightweightCharts" in text
        assert tf in text
        # The chart's own candles are embedded in the page.
        assert f'"timeframe": "{tf}"' in text or f"{tf}" in text
        assert len(bundle.charts[tf].candles) == 60
        # image_path now points at the HTML file, not a PNG.
        assert bundle.charts[tf].image_path == str(f)


def test_setup_zone_on_wide_charts_lines_on_tight_charts():
    """Setup overlays ONLY where they belong: on a chart whose
    visible range is wide against the setup's span, the three M5
    levels are ONE shaded zone (labelled with the range), not three
    lines crammed into a few pixels; on a tight chart they are the
    three separate price lines.  Labels must never collide."""
    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    for tf in ("H4", "H1"):
        kinds = {ov.kind for ov in bundle.charts[tf].overlays}
        assert "zone" in kinds, f"{tf} must carry the setup as a zone"
        assert not ({"entry", "stop", "target"} & kinds), (
            f"{tf} must not carry three crammed setup lines")
        zone = next(ov for ov in bundle.charts[tf].overlays
                    if ov.kind == "zone")
        assert zone.price == pytest.approx(4320.66, abs=0.01)  # Wilder-buffered stop
        assert zone.price_end == pytest.approx(4330.395, abs=0.01)
        assert "4320.66" in zone.label and "4330.40" in zone.label
    for tf in ("M15", "M5"):
        kinds = {ov.kind for ov in bundle.charts[tf].overlays}
        assert {"entry", "stop", "target"} <= kinds, (
            f"{tf} must carry the three separate setup lines")
        assert "zone" not in kinds
    # M1: entry + target are in the 60-bar window, but the stop
    # (4320.64) sits below the window's low (4322.65) — it is
    # genuinely off-chart there, so it is honestly absent, not drawn
    # as a line the price never reached.  No zone on M1 either.
    m1_kinds = {ov.kind for ov in bundle.charts["M1"].overlays}
    assert {"entry", "target"} <= m1_kinds
    assert "stop" not in m1_kinds
    assert "zone" not in m1_kinds
    # On M5 the three lines are far enough apart to label cleanly.
    m5 = {ov.kind: ov.price for ov in bundle.charts["M5"].overlays
          if ov.kind in ("entry", "stop", "target")}
    assert m5["entry"] - m5["stop"] > 3.0
    assert m5["target"] - m5["entry"] > 6.0


def test_html_charts_carry_volume_where_real():
    """Candles carry volume; the volume pane is real where the feed
    has it and honestly absent where it does not (M1 is a bid feed
    with no volume — no invented bars)."""
    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    for tf in ("H4", "H1", "M15", "M5"):
        vols = [c.get("volume", 0) for c in bundle.charts[tf].candles]
        assert len(vols) == 60
        assert sum(vols) > 0, f"{tf} must have real volume"
    m1_vols = [c.get("volume", 0) for c in bundle.charts["M1"].candles]
    assert all(v == 0 for v in m1_vols)
    m1_html = Path(bundle.out_dir, "chart_m1.html").read_text()
    assert "no volume" in m1_html.lower()


def test_html_bundle_no_lookahead():
    """Every candle and overlay embedded in the HTML bundle is at or
    before as_of — the renderer never leaks a future bar."""
    import re

    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    page = Path(bundle.out_dir, "bundle.html").read_text()
    for m in re.finditer(r'"time":\s*(\d+)', page):
        ts = pd.Timestamp(int(m.group(1)), unit="s", tz="UTC")
        assert ts <= AS_OF, f"future candle in bundle: {ts}"


def test_visual_qa_still_passes_with_zones():
    """Deterministic visual QA (§7.4) still passes on the rebuilt
    bundle — and it now also guards the zone: a zone whose bounds
    are moved off the real setup prices must fail."""
    from goldenswing.intelligence.bundle import build_bundle
    from goldenswing.intelligence.charts import visual_qa
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    report = visual_qa(bundle)
    assert report.passed
    assert report.checked > 0
    assert report.failures == []
    zone = next(ov for ov in bundle.charts["H4"].overlays
                if ov.kind == "zone")
    zone.price_end = zone.price_end + 50.0  # move it off the real target
    report2 = visual_qa(bundle)
    assert not report2.passed
    assert report2.failures
