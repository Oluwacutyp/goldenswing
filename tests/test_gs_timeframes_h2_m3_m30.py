"""GoldenSwing slice expansion — H2 / M30 / M3 / D1 + nine timeframes.

Blueprint Phase 2 (data plane and independent timeframe engines):
H2 is aggregated from aligned, closed H1 bars only; M3 from aligned,
closed M1 bars only; M30 from aligned, closed M15 bars only; D1 from
aligned, closed H1 bars only.  Never a lower timeframe from a higher
one; never a forward-filled missing bar; never a forming bar passed
off as closed.  The driver now maintains all nine timeframe
intelligences, nine synchronized charts, and relationships across
all nine.

Each test FAILS on base a535b517 (the nine-timeframe loaders do not
exist) and PASSES after the expansion lands.  No strategy rule is
changed to make a test pass; no lookahead.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

AS_OF = pd.Timestamp("2026-09-16 08:15:00", tz="UTC")
SYMBOL = "XAUUSD"

REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"
M1_DIR = REPO / "tests" / "fixtures" / "m1"

NINE_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1")
TF_MINUTES = {"D1": 1440, "H4": 240, "H2": 120, "H1": 60, "M30": 30,
              "M15": 15, "M5": 5, "M3": 3, "M1": 1}


def _frames():
    from goldenswing.intelligence.data import load_frames
    return load_frames(AS_OF, data_dir=DATA_DIR, m1_dir=M1_DIR)


def _check_aggregation(derived, lower, minutes, label):
    """A derived frame's bars are honest aggregations of the lower
    frame's closed bars: every derived OHLC matches the lower bars
    in its window, and no derived bar exists for a window with no
    lower bars (gaps are dropped, never forward-filled)."""
    assert len(derived) > 0, f"no {label} bars"
    # Every derived bar's window holds only lower bars, and the
    # derived OHLC is the window's own aggregation.
    for ts, row in derived.iterrows():
        w = lower.loc[ts:ts + pd.Timedelta(minutes=minutes)
                      - pd.Timedelta(minutes=1)]
        # The window must contain at least one lower bar (a bar
        # from an empty window would be manufactured data).
        assert len(w) > 0, f"{label} bar {ts} from an empty window"
        assert row["open"] == pytest.approx(w["open"].iloc[0])
        assert row["high"] == pytest.approx(w["high"].max())
        assert row["low"] == pytest.approx(w["low"].min())
        assert row["close"] == pytest.approx(w["close"].iloc[-1])
    # No lookahead: every derived bar's window closes by as_of.
    for ts in derived.index:
        assert ts + pd.Timedelta(minutes=minutes) <= AS_OF, (
            f"{label} bar {ts} not closed by {AS_OF}")


def test_h2_aggregated_from_closed_h1_only():
    """H2 is aggregated from aligned, closed H1 bars only (charter
    §3.3, blueprint §4.2).  H2 bars sit on even UTC hours."""
    frames = _frames()
    h2, h1 = frames["H2"], frames["H1"]
    assert all(ts.hour % 2 == 0 and ts.minute == 0 for ts in h2.index)
    _check_aggregation(h2, h1, 120, "H2")
    # Every H2 bar's open/close is an H1 bar's open/close.
    assert h2.index[0] in h1.index
    # A window with no H1 bars produces no H2 bar (the weekend gap
    # is dropped, never forward-filled).
    assert len(h2) < len(h1) // 2 + 1


def test_m3_aggregated_from_closed_m1_only():
    """M3 is aggregated from aligned, closed M1 bars only (real
    Dukascopy bid M1).  M3 bars sit on 3-minute UTC boundaries."""
    frames = _frames()
    m3, m1 = frames["M3"], frames["M1"]
    assert all((ts.hour * 60 + ts.minute) % 3 == 0 for ts in m3.index)
    _check_aggregation(m3, m1, 3, "M3")
    # M3 is a real 3-minute frame, not a resample of M5.
    assert (m3.index[1] - m3.index[0]) == pd.Timedelta(minutes=3)
    # The weekend gap (Sep 11 21:00 → Sep 13 22:00 UTC) produces no
    # M3 bars — the gap is a named absence, never filled.
    assert not ((m3.index >= "2026-09-12") & (m3.index < "2026-09-13 22:00")).any()


def test_m30_aggregated_from_closed_m15_only():
    """M30 is aggregated from aligned, closed M15 bars only (M30 is
    composed of two M15 bars).  M30 bars sit on :00/:30."""
    frames = _frames()
    m30, m15 = frames["M30"], frames["M15"]
    assert all(ts.minute in (0, 30) for ts in m30.index)
    _check_aggregation(m30, m15, 30, "M30")


def test_d1_aggregated_from_closed_h1_only():
    """D1 is aggregated from aligned, closed H1 bars only, one bar
    per UTC calendar day.  The forming day (Sep 16) is NOT in the
    frame — only days whose 24h window closed by as_of."""
    frames = _frames()
    d1, h1 = frames["D1"], frames["H1"]
    assert all(ts.hour == 0 and ts.minute == 0 for ts in d1.index)
    _check_aggregation(d1, h1, 1440, "D1")
    # The last D1 bar is Sep 15, not the forming Sep 16 bar.
    assert d1.index[-1] == pd.Timestamp("2026-09-15", tz="UTC")
    assert len(d1) >= 30  # enough history for structure/ATR reads


def test_nine_snapshots_independent():
    """All nine timeframes have their own reader/state — each with
    its own last close, structure, regime, ATR, and source (blueprint
    §4.1).  No timeframe's read is a copy of another's."""
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    frames = _frames()
    assert set(frames) == set(NINE_TFS)
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
              for tf in NINE_TFS}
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
        assert st.last_close_ts + pd.Timedelta(minutes=TF_MINUTES[tf]) <= AS_OF
    # Each timeframe's last close is its OWN bar, not another's.
    assert states["D1"].last_close_ts == pd.Timestamp(
        "2026-09-15", tz="UTC")
    assert states["H2"].last_close_ts == pd.Timestamp(
        "2026-09-16 06:00:00", tz="UTC")
    assert states["M30"].last_close_ts == pd.Timestamp(
        "2026-09-16 07:30:00", tz="UTC")
    assert states["M3"].last_close_ts == pd.Timestamp(
        "2026-09-16 08:12:00", tz="UTC")
    assert states["M1"].last_close_ts == pd.Timestamp(
        "2026-09-16 08:14:00", tz="UTC")
    # The sources name the right origin for the new timeframes.
    assert "H1" in states["D1"].source and "H1" in states["H2"].source
    assert "M15" in states["M30"].source
    assert "M1" in states["M3"].source


def test_relationships_cover_all_nine():
    """Relationships are typed edges across all nine timeframes —
    adjacent pairs down the ladder plus the H4→M5 sequence
    (blueprint §5).  Disagreement is a relationship, never a vote
    and never an averaged 'mixed' label."""
    from goldenswing.intelligence.relationships import explain_relationships
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    frames = _frames()
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
              for tf in NINE_TFS}
    rels = explain_relationships(states)
    pairs = {(r.from_tf, r.to_tf) for r in rels.relationships}
    expected = {("D1", "H4"), ("H4", "H2"), ("H2", "H1"),
                ("H1", "M30"), ("M30", "M15"), ("M15", "M5"),
                ("M5", "M3"), ("M3", "M1"), ("H4", "M5")}
    assert expected <= pairs
    kinds = {r.kind for r in rels.relationships}
    assert kinds <= {"alignment", "pullback", "conflict",
                     "reversal_attempt", "sweep_confirmation",
                     "stale_or_missing", "sequence", "range_test"}
    assert "mixed" not in kinds and "vote" not in kinds
    for r in rels.relationships:
        assert r.from_tf in states and r.to_tf in states
        assert r.evidence
        assert r.timestamp <= AS_OF
    assert len(rels.plain_language) > 100


def test_range_pairs_are_named_honestly():
    """Two ranges agreeing is alignment, not a conflict; a lower
    timeframe trending inside a higher range is a range test, not
    a conflict.  The old fallthrough labelled both 'conflict',
    which contradicted its own evidence text."""
    from goldenswing.intelligence.relationships import explain_relationships
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    frames = _frames()
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
              for tf in NINE_TFS}
    rels = explain_relationships(states)
    by_pair = {(r.from_tf, r.to_tf): r for r in rels.relationships}
    # H4 and H2 are both ranging at this as_of.
    assert by_pair[("H4", "H2")].kind == "alignment"
    assert "both ranging" in by_pair[("H4", "H2")].description
    # H2 ranges while H1 trends up inside it; M15 ranges while M5
    # trends up inside it.
    assert by_pair[("H2", "H1")].kind == "range_test"
    assert by_pair[("M15", "M5")].kind == "range_test"
    assert "testing the range" in by_pair[("H2", "H1")].description
    assert "testing the range" in by_pair[("M15", "M5")].description


def test_nine_chart_bundle():
    """One chart per timeframe (nine), one synchronized as-of +
    feed snapshot ID, overlays in data coordinates, thesis,
    strategy version, role map, provenance (blueprint §7.3)."""
    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    assert bundle.as_of == AS_OF
    assert bundle.feed_snapshot_id
    assert set(bundle.charts) == set(NINE_TFS)
    for tf, spec in bundle.charts.items():
        assert spec.timeframe == tf
        assert spec.as_of == AS_OF
        assert len(spec.candles) > 0
        assert spec.image_path is not None
        assert Path(spec.image_path).exists()
        for ov in spec.overlays:
            assert ov.timestamp <= AS_OF  # no lookahead
            assert ov.price > 0
    assert bundle.thesis.formed and bundle.thesis.triggered
    assert bundle.thesis.confirms and bundle.thesis.invalidates
    # The thesis names the new timeframes' reads, not just the old five.
    assert "H2" in bundle.thesis.confirms
    assert "M30" in bundle.thesis.confirms
    assert "M3" in bundle.thesis.confirms
    assert bundle.role_map.trigger_tf == "M5"
    assert bundle.strategy_version
    # The run record carries all nine timeframes.
    record = bundle.run_record()
    assert set(record["timeframes"]) == set(NINE_TFS)


def test_nine_chart_bundle_html():
    """The nine-chart HTML bundle is produced: one page with all
    nine charts plus one page per chart, with the vendored library
    beside them (offline, no CDN, no build step)."""
    from goldenswing.intelligence.bundle import build_bundle
    frames = _frames()
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    out_dir = Path(bundle.out_dir)
    assert (out_dir / "bundle.html").exists()
    assert (out_dir / "lightweight-charts.standalone.production.js").exists()
    for tf in NINE_TFS:
        assert (out_dir / f"chart_{tf.lower()}.html").exists()
    page = (out_dir / "bundle.html").read_text()
    for tf in NINE_TFS:
        assert f">{SYMBOL} {tf}<" in page
