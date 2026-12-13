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

Every evaluated setup gets its own page in the bundle
(``setup_<playbook>.html`` — nine charts, the same zone-vs-line
rule, the same ENTRY/STOP/TARGET labels, its own simulated
outcome) plus an ``index.html`` listing all of them; the run
record lists every setup with its outcome and R.  The lead page
(``bundle.html``) is still the QM M5 setup, as before.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..charts.safe_json import dumps_strict
from .charts import (
    Overlay,
    build_chart_spec,
    copy_library,
    render_bundle_page,
    render_chart_html,
    visual_qa,
)
from .data import NINE_TFS, TF_MINUTES, feed_snapshot_id, sound_bars, to_utc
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
    # Every evaluated setup's page + outcome (the lead setup is one
    # of them); empty when the bundle was built without results.
    setups: list = field(default_factory=list)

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
            "setups": list(self.setups),
            "n_setups": len(self.setups),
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


def _setup_overlays(setup: Setup) -> list[Overlay]:
    """One setup's overlays (entry/stop/target/touch) in data
    coordinates, sourced from the setup itself.  A setup with no
    targets carries no target overlay (the simulation then exits
    only on stop/expiry — see simulate.py)."""
    source = f"{setup.playbook} setup geometry"
    ts = pd.Timestamp(setup.formed_ts)
    overlays = [
        Overlay(kind="entry", timestamp=ts, price=setup.entry,
                label=f"entry {setup.entry:.2f}", source=source),
        Overlay(kind="stop", timestamp=ts, price=setup.stop,
                label=f"stop {setup.stop:.2f}", source=source),
    ]
    if setup.targets:
        overlays.append(Overlay(
            kind="target", timestamp=ts, price=setup.targets[0],
            label=f"target {setup.targets[0]:.2f}", source=source))
    # The bundle's established touch label is "QM touch" for qm_m5;
    # every other playbook names itself.
    touch_label = ("QM touch" if setup.playbook == "qm_m5"
                   else f"{setup.playbook} touch")
    overlays.append(Overlay(
        kind="touch", timestamp=ts, price=setup.entry,
        label=touch_label,
        source=f"{setup.playbook} candidates scan"))
    return overlays


def _setup_charts(symbol: str, setup: Setup, as_of: pd.Timestamp,
                  frames: dict[str, pd.DataFrame],
                  states: dict) -> dict[str, object]:
    """One setup's nine chart specs, with the zone-vs-line rule:
    three price-axis labels need ~10% of the pane height to sit
    without colliding.  When the setup's span (target - stop) is
    under 10% of a chart's visible price range, the three lines
    would cram into a few pixels — so the setup is drawn as ONE
    shaded zone (stop..target) instead.  On a tight chart the three
    separate lines are the honest view.  Setup overlays are drawn
    only on a chart whose visible range contains them."""
    setup_overlays = _setup_overlays(setup)
    # Span is direction-free: the distance between stop and target.
    setup_span = (abs(setup.targets[0] - setup.stop)
                  if setup.targets else None)
    charts = {}
    for tf in SLICE_TFS:
        view = sound_bars(frames.get(tf)).tail(60)
        lo = float(view["low"].min()) if len(view) else 0.0
        hi = float(view["high"].max()) if len(view) else 0.0
        keep = [ov for ov in setup_overlays
                if lo - 1.0 <= ov.price <= hi + 1.0]
        lines = [ov for ov in keep
                 if ov.kind in ("entry", "stop", "target")]
        if (len(lines) == 3 and setup_span is not None
                and hi > lo and setup_span / (hi - lo) < ZONE_THRESHOLD):
            keep = [ov for ov in keep
                    if ov.kind not in ("entry", "stop", "target",
                                       "touch")]
            # The zone's bounds are ordered low..high: for a long
            # that is stop..target, for a short target..stop.
            z_lo = min(setup.stop, setup.targets[0])
            z_hi = max(setup.stop, setup.targets[0])
            keep.append(Overlay(
                kind="zone", timestamp=pd.Timestamp(setup.formed_ts),
                price=z_lo, price_end=z_hi,
                label=(f"{setup.role_map.entry_tf} setup zone "
                       f"{z_lo:.2f}-{z_hi:.2f}"),
                source=f"{setup.playbook} setup geometry"))
        charts[tf] = build_chart_spec(
            symbol, tf, as_of, frames[tf], states[tf], overlays=keep)
    return charts


def _setup_thesis(setup: Setup, states: dict,
                  thesis_text: str | None = None) -> Thesis:
    """One setup's thesis annotation.  ``thesis_text`` is the
    candidate's own thesis (the playbook's reasoning, verbatim) when
    the evaluation carried one; otherwise the formed line names the
    playbook, its formation clock, and its level from the setup's
    own facts — never invented."""
    d1, h4, h2, h1, m30, m15, m5, m3 = (
        states["D1"], states["H4"], states["H2"], states["H1"],
        states["M30"], states["M15"], states["M5"], states["M3"])
    formed = thesis_text or (
        f"{setup.playbook} pattern formed on "
        f"{setup.role_map.formation_tf}: entry {setup.entry:.2f}, "
        f"touch at {pd.Timestamp(setup.formed_ts).strftime('%H:%M')} UTC")
    return Thesis(
        formed=formed,
        triggered=(f"Price reached the {setup.playbook} level "
                   f"{setup.entry:.2f} on "
                   f"{setup.role_map.entry_tf} at "
                   f"{pd.Timestamp(setup.formed_ts)}"),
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


def _forward_hours(entry_tf: str) -> float:
    """Forward replay window for one setup: 96 entry bars (the
    simulation's max_bars), at least 8 hours.  An 8h window cannot
    observe a D1/H4 setup's exit, so the window scales with the
    entry clock instead of a flat 8h."""
    return max(8.0, TF_MINUTES[entry_tf] * 96 / 60.0)


def _simulate_and_walk(setup: Setup, as_of: pd.Timestamp,
                       frames: dict[str, pd.DataFrame],
                       m1_dir=None) -> SimulatedOutcome:
    """Simulate one setup and walk its lifecycle through the
    outcome.  The forward replay (bars after as_of) is loaded
    separately so the decision never reads it — only the outcome
    tracking does."""
    from .data import load_forward
    forward = load_forward(
        as_of, setup.role_map.entry_tf,
        hours=_forward_hours(setup.role_map.entry_tf), m1_dir=m1_dir)
    outcome = simulate_setup(setup, as_of, frames, forward=forward)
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
    return outcome


def _build_setup_bundle(symbol: str, as_of: pd.Timestamp,
                        frames: dict[str, pd.DataFrame], states: dict,
                        relationships, setup: Setup, thesis: Thesis,
                        feed_id: str, strategy_version: str,
                        m1_dir=None) -> Bundle:
    """One setup's bundle page: nine charts with the setup's own
    overlays, deterministic visual QA (which must pass before the
    page is trusted), then simulated execution + lifecycle."""
    charts = _setup_charts(symbol, setup, as_of, frames, states)
    bundle = Bundle(
        symbol=symbol, as_of=as_of, feed_snapshot_id=feed_id,
        charts=charts, thesis=thesis, role_map=setup.role_map,
        strategy_version=strategy_version, setup=setup,
        relationships=relationships, states=states, frames=frames,
        outcome=SimulatedOutcome(filled=False, fill_price=None,
                                  fill_ts=None, exit="expired",
                                  exit_price=None, exit_ts=None,
                                  r_net=None))
    qa = visual_qa(bundle)
    if not qa.passed:
        raise ValueError(
            f"visual QA failed for {setup.playbook}: {qa.failures}")
    bundle.outcome = _simulate_and_walk(setup, as_of, frames, m1_dir)
    return bundle


def _render_index(out_dir: Path, bundle: Bundle, results: dict,
                  setup_records: list[dict]) -> str:
    """The bundle index: every evaluated setup with its outcome and
    a link to its page, plus the playbooks that found no signal (or
    errored/blocked) with their reasons — the complete migration
    record for this as_of, not just the setups."""
    from .charts import _CSS
    rows = []
    for rec in setup_records:
        out = rec["outcome"]
        r_txt = (f"{out['r_net']:+.2f}R" if out["r_net"] is not None
                 else "—")
        rows.append(
            f'<tr><td><a href="{rec["page"]}">{rec["playbook"]}</a></td>'
            f'<td>{"LONG" if rec["direction"] > 0 else "SHORT"}</td>'
            f'<td>{rec["entry"]:.2f}</td><td>{rec["stop"]:.2f}</td>'
            f'<td>{", ".join(f"{t:.2f}" for t in rec["targets"]) or "—"}</td>'
            f'<td>{rec["formed_ts"]}</td>'
            f'<td>{"filled" if out["filled"] else "not filled"}'
            f' · {out["exit"]} · {r_txt}</td></tr>')
    other = []
    for name in sorted(results):
        r = results[name]
        if r.status == "evaluated":
            continue
        other.append(
            f'<tr><td>{name}</td><td>{r.status}</td>'
            f'<td>{r.reason}</td></tr>')
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing signal bundle — {bundle.symbol} as of {bundle.as_of} — all setups</title>
<style>{_CSS}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #2a2e39; padding: 6px 8px; text-align: left; }}
th {{ background: #1e222d; color: #fff; }}
a {{ color: #2962ff; }}
</style>
</head>
<body>
<div class="page">
<h1>GoldenSwing signal bundle — {bundle.symbol} — all setups</h1>
<p class="sub">Decision instant {bundle.as_of} (UTC) &middot; feed snapshot
<code>{bundle.feed_snapshot_id}</code> &middot; lead setup
<a href="bundle.html">{bundle.setup.playbook}</a> &middot;
{len(setup_records)} evaluated setups charted and simulated</p>
<div class="meta"><b>How the timeframes relate:</b><br>
{bundle.relationships.plain_language}</div>
<h2>Evaluated setups</h2>
<table>
<tr><th>Playbook</th><th>Dir</th><th>Entry</th><th>Stop</th>
<th>Targets</th><th>Formed (UTC)</th><th>Simulated outcome</th></tr>
{''.join(rows)}
</table>
<h2>No signal / blocked / error</h2>
<table>
<tr><th>Playbook</th><th>Status</th><th>Reason</th></tr>
{''.join(other)}
</table>
<p class="note">Every setup page carries the same nine charts with the
same zone-vs-line rule and the same ENTRY/STOP/TARGET labels, and
the same simulated execution. Times in UTC.</p>
</div>
</body>
</html>
"""
    path = out_dir / "index.html"
    path.write_text(html, encoding="utf-8")
    return str(path)


def build_bundle(symbol: str, as_of: pd.Timestamp,
                 frames: dict[str, pd.DataFrame],
                 out_dir: str | Path | None = None,
                 m1_dir: str | Path | None = None,
                 results: dict | None = None) -> Bundle:
    """Build the full slice bundle end to end on the given frames.

    ``results`` is the ``evaluate_all`` record for this as_of: when
    given, every evaluated setup gets its own charted + simulated
    page (``setup_<playbook>.html``) and an ``index.html`` listing
    them; when None, only the lead QM M5 bundle is built, as before.
    """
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

    # Lead charts: the setup's specs, one page per chart (as before).
    charts = _setup_charts(symbol, setup, as_of, frames, states)
    for tf in SLICE_TFS:
        render_chart_html(charts[tf],
                          str(out_dir / f"chart_{tf.lower()}.html"),
                          symbol=symbol)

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
    bundle.outcome = _simulate_and_walk(setup, as_of, frames, m1_dir)

    # Every evaluated setup gets its own charted + simulated page.
    setup_records: list[dict] = []
    if results is not None:
        copy_library(out_dir)
        for name in sorted(results):
            r = results[name]
            if r.status != "evaluated" or r.setup is None:
                continue
            # The page walks its setup's lifecycle (approved ->
            # filled -> closed/...); work on a copy so the caller's
            # results stay pristine and the bundle is rebuildable
            # from the same record.
            s = copy.deepcopy(r.setup)
            sb = _build_setup_bundle(
                symbol, as_of, frames, states, relationships, s,
                _setup_thesis(s, states, r.thesis or None),
                bundle.feed_snapshot_id, s.playbook_version, m1_dir)
            page = f"setup_{name}.html"
            render_bundle_page(sb, str(out_dir / page))
            setup_records.append({
                "playbook": name, "setup_id": s.setup_id,
                "direction": s.direction, "entry": s.entry,
                "stop": s.stop, "targets": list(s.targets),
                "formed_ts": pd.Timestamp(s.formed_ts).isoformat(),
                "role_map": s.role_map.as_dict(),
                "outcome": sb.outcome.as_dict(), "page": page})
        bundle.setups = setup_records
        _render_index(out_dir, bundle, results, setup_records)

    # Persist the run record + the bundle manifest.
    record = bundle.run_record()
    (out_dir / "run_record.json").write_text(
        dumps_strict(record, indent=2, sort_keys=True), encoding="utf-8")
    (out_dir / "bundle.json").write_text(
        dumps_strict({
            "symbol": symbol, "as_of": pd.Timestamp(as_of).isoformat(),
            "feed_snapshot_id": bundle.feed_snapshot_id,
            "strategy_version": PLAYBOOK_VERSION,
            "thesis": thesis.as_dict(),
            "role_map": setup.role_map.as_dict(),
            "charts": {tf: spec.as_dict()
                       for tf, spec in charts.items()},
        }, indent=2, sort_keys=True), encoding="utf-8")
    # Self-contained HTML bundle: the vendored Lightweight Charts
    # library beside the pages (offline, no CDN, no build step),
    # one page with all nine charts, plus one page per chart.
    copy_library(out_dir)
    render_bundle_page(bundle, str(out_dir / "bundle.html"))
    return bundle
