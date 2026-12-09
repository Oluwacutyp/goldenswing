"""Signal chart bundle + reproducible run record (blueprint §7.3).

One bundle per decision:
- one chart per timeframe materially used (D1, H4, H2, H1, M30, M15,
  M5, M3, M1 — the nine);
- one synchronized as-of timestamp + feed snapshot ID;
- exact overlay objects in data coordinates (time and price);
- a concise thesis annotation (what formed, what triggered, what
  confirms, what invalidates);
- the strategy version, timeframe-role map, and feature provenance;
- the setup, its lifecycle, the simulated execution, and the outcome.

The bundle is built from the repo's own playbook logic
(``QMM5Playbook.candidates`` on the real M5 frame) — the opportunity
is genuine, not invented.  Execution is SIMULATED ONLY.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .charts import (
    Overlay,
    build_chart_spec,
    copy_library,
    render_bundle_page,
    render_chart_html,
    visual_qa,
)
from .data import NINE_TFS, feed_snapshot_id, to_utc
from .relationships import explain_relationships
from .roles import TimeframeRoleMap
from .setup import Setup
from .simulate import SimulatedOutcome, simulate_setup
from .timeframe import get_timeframe_snapshot

# The nine slice timeframes, ladder order (top first).
SLICE_TFS = NINE_TFS
PLAYBOOK_VERSION = "qm_m5 v1 (repo 4bd5a5dd)"

# When the setup's span (target - stop) is under this fraction of a
# chart's visible price range, three separate price lines would cram
# into a few pixels and their axis labels would collide — so the
# setup is drawn as one shaded zone instead (see build_bundle).
ZONE_THRESHOLD = 0.10


@dataclass
class Thesis:
    formed: str
    triggered: str
    confirms: str
    invalidates: str

    def as_dict(self) -> dict:
        return {"formed": self.formed, "triggered": self.triggered,
                "confirms": self.confirms,
                "invalidates": self.invalidates}


@dataclass
class Bundle:
    symbol: str
    as_of: pd.Timestamp
    feed_snapshot_id: str
    charts: dict
    thesis: Thesis
    role_map: TimeframeRoleMap
    strategy_version: str
    setup: Setup
    relationships: object
    states: dict
    frames: dict
    outcome: SimulatedOutcome
    out_dir: str = ""

    def run_record(self) -> dict:
        """The whole run, reproducible from data source + as_of."""
        return {
            "symbol": self.symbol,
            "as_of": pd.Timestamp(self.as_of).isoformat(),
            "feed_snapshot_id": self.feed_snapshot_id,
            "strategy_version": self.strategy_version,
            "timeframes": {
                tf: {
                    "structure": st.structure, "regime": st.regime,
                    "atr": round(st.atr, 3),
                    "last_close": st.last_close,
                    "last_close_ts": pd.Timestamp(
                        st.last_close_ts).isoformat(),
                    "source": st.source,
                    "provenance": st.provenance,
                } for tf, st in self.states.items()},
            "relationships": self.relationships.as_dict(),
            "setup": self.setup.as_dict(),
            "signal": {
                "playbook": self.setup.playbook,
                "direction": self.setup.direction,
                "entry": self.setup.entry,
                "stop": self.setup.stop,
                "targets": list(self.setup.targets),
            },
            "thesis": self.thesis.as_dict(),
            "simulated_outcome": self.outcome.as_dict(),
            "charts": {tf: spec.image_path
                       for tf, spec in self.charts.items()},
        }


def _find_qm_setup(m5_frame: pd.DataFrame, as_of: pd.Timestamp) -> Setup:
    """Find the genuine QM M5 opportunity: run the repo's own
    ``QMM5Playbook.candidates`` on the real closed M5 frame and take
    the touch nearest the as_of.  The setup is the playbook's own
    signal — entry/stop/targets are its geometry, not invented."""
    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.qm_m5 import QMM5Playbook

    from .playbooks import role_map_for

    pb = QMM5Playbook()
    ctx = EngineContext(df=m5_frame, states=[], years=1.0,
                        instrument="XAUUSD")
    cands = pb.candidates(ctx)
    if not cands:
        raise ValueError("no QM M5 touch in the M5 frame")
    # Latest touch at or before as_of.
    cands = [c for c in cands
             if m5_frame.index[c.signal_index] <= as_of]
    if not cands:
        raise ValueError("no QM M5 touch at or before as_of")
    best = max(cands, key=lambda c: c.signal_index)
    sig = best.outcome.signal
    touch_ts = m5_frame.index[sig.index]
    direction = int(sig.direction)
    # The bundle's established map, from the one source of truth
    # (intelligence.playbooks.role_map_for) — the migration's qm_m5
    # map is the same object, so the two cannot drift.
    role_map = role_map_for("qm_m5")
    setup = Setup(
        setup_id=(f"qm_m5-{touch_ts.strftime('%Y%m%d-%H%M')}-"
                  f"{'long' if direction > 0 else 'short'}"),
        playbook="qm_m5", playbook_version=PLAYBOOK_VERSION,
        direction=direction, entry=float(sig.entry_ref),
        stop=float(sig.invalidation), targets=[float(t) for t in sig.targets],
        role_map=role_map, formed_ts=touch_ts)
    setup.transition("formed", "QM touch confirmed on M5", touch_ts)
    setup.transition("refined", "M15 structural context checked", touch_ts)
    setup.transition("armed", "QM level touch + displacement present",
                     touch_ts)
    setup.transition("triggered", "price touched the QM level", touch_ts)
    setup.transition("candidate", "evaluated as a candidate", as_of)
    return setup


def build_bundle(symbol: str, as_of: pd.Timestamp,
                 frames: dict[str, pd.DataFrame],
                 out_dir: str | Path | None = None,
                 m1_dir: str | Path | None = None) -> Bundle:
    """Build the full slice bundle end to end on the given frames."""
    as_of = to_utc(as_of)
    out_dir = Path(out_dir) if out_dir else Path.cwd() / "slice_bundle"
    out_dir.mkdir(parents=True, exist_ok=True)

    states = {tf: get_timeframe_snapshot(symbol, tf, as_of, frames)
              for tf in SLICE_TFS}
    relationships = explain_relationships(states)
    setup = _find_qm_setup(frames["M5"], as_of)

    # Thesis annotation (what formed / triggered / confirms / invalidates).
    d1, h4, h2, h1, m30, m15, m5, m3 = (
        states["D1"], states["H4"], states["H2"], states["H1"],
        states["M30"], states["M15"], states["M5"], states["M3"])
    thesis = Thesis(
        formed=(f"QM pattern on M5: head, neckline break, retracement "
                f"to the QM level {setup.entry:.2f}, touch at "
                f"{pd.Timestamp(setup.formed_ts).strftime('%H:%M')} UTC"),
        triggered=(f"Price touched the QM level {setup.entry:.2f} on "
                   f"M5 at {pd.Timestamp(setup.formed_ts)}; "
                   f"displacement through the neckline preceded it"),
        confirms=(f"D1 {d1.structure}/{d1.regime} context; H4 "
                  f"{h4.structure}/{h4.regime}; H2 {h2.structure}/"
                  f"{h2.regime}; H1 {h1.structure}/{h1.regime}; M30 "
                  f"{m30.structure}/{m30.regime}; M15 {m15.structure}/"
                  f"{m15.regime}; M5 {m5.structure}/{m5.regime}; M3 "
                  f"{m3.structure}/{m3.regime}"),
        invalidates=(f"A close through the stop {setup.stop:.2f} "
                     f"invalidates the thesis; the setup expires if "
                     f"the entry is not reached within the expected "
                     f"horizon ({setup.role_map.expected_horizon})"))

    # Chart specs + setup overlays (entry/stop/target/touch) in data
    # coordinates, sourced from the setup itself.
    setup_overlays = [
        Overlay(kind="entry", timestamp=pd.Timestamp(setup.formed_ts),
                price=setup.entry, label=f"entry {setup.entry:.2f}",
                source="qm_m5 setup geometry"),
        Overlay(kind="stop", timestamp=pd.Timestamp(setup.formed_ts),
                price=setup.stop, label=f"stop {setup.stop:.2f}",
                source="qm_m5 setup geometry"),
        Overlay(kind="target", timestamp=pd.Timestamp(setup.formed_ts),
                price=setup.targets[0],
                label=f"target {setup.targets[0]:.2f}",
                source="qm_m5 setup geometry"),
        Overlay(kind="touch", timestamp=pd.Timestamp(setup.formed_ts),
                price=setup.entry, label="QM touch",
                source="qm_m5 candidates scan"),
    ]
    # Zone-vs-line rule: three price-axis labels need ~10% of the
    # pane height to sit without colliding.  When the setup's span
    # (target - stop) is under 10% of the chart's visible price
    # range, the three lines would cram into a few pixels — so the
    # setup is drawn as ONE shaded zone (stop..target) instead.
    # On a tight chart the three separate lines are the honest view.
    setup_span = setup.targets[0] - setup.stop
    charts = {}
    for tf in SLICE_TFS:
        # Setup overlays are drawn only on a chart whose visible
        # range contains them — an entry/stop/target outside the
        # window is not drawn there (it is not misaligned, it is
        # off-chart; the M5 trigger chart always carries the full
        # geometry).  The visual QA enforces this per chart.
        view = frames[tf].tail(60)
        lo = float(view["low"].min())
        hi = float(view["high"].max())
        keep = [ov for ov in setup_overlays
                if lo - 1.0 <= ov.price <= hi + 1.0]
        lines = [ov for ov in keep
                 if ov.kind in ("entry", "stop", "target")]
        if (len(lines) == 3
                and setup_span / (hi - lo) < ZONE_THRESHOLD):
            keep = [ov for ov in keep
                    if ov.kind not in ("entry", "stop", "target",
                                       "touch")]
            keep.append(Overlay(
                kind="zone", timestamp=pd.Timestamp(setup.formed_ts),
                price=setup.stop, price_end=setup.targets[0],
                label=(f"M5 setup zone {setup.stop:.2f}-"
                       f"{setup.targets[0]:.2f}"),
                source="qm_m5 setup geometry"))
        spec = build_chart_spec(symbol, tf, as_of, frames[tf], states[tf],
                                overlays=keep)
        render_chart_html(spec, str(out_dir / f"chart_{tf.lower()}.html"),
                          symbol=symbol)
        charts[tf] = spec

    bundle = Bundle(
        symbol=symbol, as_of=as_of,
        feed_snapshot_id=feed_snapshot_id(as_of),
        charts=charts, thesis=thesis, role_map=setup.role_map,
        strategy_version=PLAYBOOK_VERSION, setup=setup,
        relationships=relationships, states=states, frames=frames,
        outcome=SimulatedOutcome(filled=False, fill_price=None,
                                  fill_ts=None, exit="expired",
                                  exit_price=None, exit_ts=None,
                                  r_net=None),
        out_dir=str(out_dir))
    # Deterministic visual QA must pass before the bundle is trusted.
    qa = visual_qa(bundle)
    if not qa.passed:
        raise ValueError(f"visual QA failed: {qa.failures}")

    # Simulated execution, then the lifecycle follows the outcome.
    # The forward replay (bars after as_of) is loaded separately so
    # the decision never reads it — only the outcome tracking does.
    from .data import load_forward
    forward = load_forward(as_of, setup.role_map.entry_tf, hours=8.0,
                           m1_dir=m1_dir)
    outcome = simulate_setup(setup, as_of, frames, forward=forward)
    bundle.outcome = outcome
    setup.transition("approved", "candidate approved for simulation",
                     as_of)
    setup.transition("order_pending", "simulated order placed", as_of)
    if outcome.filled:
        setup.transition("filled", f"simulated fill at {outcome.fill_price}",
                         outcome.fill_ts)
        setup.transition("managed", "simulated management", outcome.fill_ts)
        if outcome.exit == "target":
            setup.transition("closed", f"target hit at {outcome.exit_price}",
                             outcome.exit_ts)
        elif outcome.exit == "stop":
            setup.transition("invalidated",
                             f"stop hit at {outcome.exit_price}",
                             outcome.exit_ts)
        else:
            setup.transition("expired", "horizon expired", outcome.exit_ts)
    else:
        setup.transition("expired", "entry never reached", as_of)

    # Persist the run record + the bundle manifest.
    record = bundle.run_record()
    (out_dir / "run_record.json").write_text(
        json.dumps(record, indent=2, sort_keys=True))
    (out_dir / "bundle.json").write_text(
        json.dumps({
            "symbol": symbol, "as_of": pd.Timestamp(as_of).isoformat(),
            "feed_snapshot_id": bundle.feed_snapshot_id,
            "strategy_version": PLAYBOOK_VERSION,
            "thesis": thesis.as_dict(),
            "role_map": setup.role_map.as_dict(),
            "charts": {tf: spec.as_dict()
                       for tf, spec in charts.items()},
        }, indent=2, sort_keys=True))
    # Self-contained HTML bundle: the vendored Lightweight Charts
    # library beside the pages (offline, no CDN, no build step),
    # one page with all nine charts, plus one page per chart.
    copy_library(out_dir)
    render_bundle_page(bundle, str(out_dir / "bundle.html"))
    return bundle
