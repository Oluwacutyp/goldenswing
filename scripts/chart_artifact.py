"""P3 demo: charts as inspectable artifacts, on the real
2026-09-09 cycle (P4 driver shape: warm start 18:00, three
ticks, manual 20:40 re-fire via _run_desks(["H2"])).

Unlike the P0/P4 demos this one does NOT stub _build_chart: the
real chart builder runs with the review gate wired in, so the
role-trio PNGs + artifact records + review verdicts here are
the live path's own output.

Part A: the cycle runs; every chart the desk flow builds is
reviewed, stamped (Chart-Record / Chart-Commit / Chart-Run)
and written with its artifact JSON sidecar next to the PNGs.
Part B: one deliberately defective chart — the same signal with
a target 1400 points below the market — is built through the
same _build_chart and must be REJECTED with the defect named.
"""
import argparse
import json
import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import pandas as pd

# Derived from this file, never a dead hardcoded lane tree: the
# demo must exercise THIS checkout's chart builder.
TREE = Path(__file__).resolve().parents[1]
M1_DIR = Path(os.environ.get("GS_M1_DATA_DIR")
              or TREE / "data" / "m1")
OUT = TREE / "samples" / "chart_artifact_demo"
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "scripts"))
sys.path.insert(0, str(TREE / "tests"))

_MARKER = ".gs-chart-artifact-demo"


def _write_summary(path, summary: dict) -> None:
    """Atomic strict-JSON summary, never through a symlink
    (target or any ancestor); allow_nan=False refuses
    Infinity/NaN instead of writing invalid JSON."""
    path = Path(path)
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"refusing to write through symlink: {path}")
    text = json.dumps(summary, indent=2, default=str,
                      allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(dir=path.parent,
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {path}")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _prepare_work(out: Path) -> Path:
    """The demo's scratch dir under ``out``.  A previous demo
    work dir (marker present) is cleared; anything else that
    already holds files is refused, never rmtree'd blind, and
    a symlinked out/work is refused outright."""
    import shutil

    if out.is_symlink():
        raise ValueError(f"demo out dir is a symlink: {out}")
    work = out / "work"
    if work.is_symlink():
        raise ValueError(f"demo work dir is a symlink: {work}")
    if work.exists() and any(work.iterdir()) \
            and not (work / _MARKER).is_file():
        raise ValueError(
            f"{work} holds files this demo did not write "
            f"(no {_MARKER} marker) — refusing to delete them")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    (work / _MARKER).write_text("chart_artifact demo scratch\n",
                                encoding="utf-8")
    return work


def main(argv: list[str] | None = None) -> int:
    import shutil  # noqa: F401  (kept for the work-dir clear below)
    parser = argparse.ArgumentParser(
        description="P3 chart-artifact demo on the real cycle.")
    parser.add_argument("--out", type=Path, default=OUT,
                        help="demo output dir")
    parser.add_argument("--m1-dir", type=Path, default=M1_DIR,
                        help="real Dukascopy M1 data dir "
                             "(default: $GS_M1_DATA_DIR or "
                             "<tree>/data/m1)")
    args = parser.parse_args(argv)
    out = args.out
    m1_dir = args.m1_dir
    # Refuse missing data BEFORE touching any output: a demo
    # without its real M1/cycle data proves nothing.
    data_dir = TREE / "data"
    if not data_dir.is_dir() or not m1_dir.is_dir() \
            or not any(m1_dir.glob("*.csv")):
        print(f"demo data missing: data_dir={data_dir} "
              f"m1_dir={m1_dir} (pass --m1-dir or set "
              "GS_M1_DATA_DIR to the real Dukascopy M1 dir)")
        return 1

    from goldenswing.charts.artifact import read_chart_stamps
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
    from goldenswing.intelligence.data import load_frames
    from goldenswing.live.derived_frames import derive_owned_new
    from goldenswing.live.hierarchy import NINE_TFS, TF_MINUTES

    try:
        work = _prepare_work(out)
    except ValueError as exc:
        print(f"demo refused: {exc}")
        return 1
    as_of = pd.Timestamp(ACCEPTANCE_AS_OF, tz="UTC")
    warm = load_frames(as_of, data_dir=data_dir, m1_dir=m1_dir)
    later = load_frames(pd.Timestamp("2026-09-10T04:40:00Z"),
                        data_dir=data_dir, m1_dir=m1_dir)
    feed_tfs = ("D1", "H4", "H1", "M30", "M15", "M5", "M1")
    combined = {tf: later[tf] for tf in feed_tfs}
    price = float(warm["M5"]["close"].iloc[-1])
    cfg = MT5RunnerConfig(
        journal_path=work / "mt5_journal.jsonl",
        risk_state_path=work / "mt5_risk.json",
        kill_switch_path=work / "mt5_KILL",
        news_pause_enabled=False,
        charts_dir=work / "mt5_charts")
    runner = MT5Runner(cfg, feed=_ReplayFeed(
        {tf: warm[tf] for tf in feed_tfs}, combined),
        executor=_ReplayExecutor(), news_calendar=None)
    runner._send_alert = lambda *a, **k: None
    runner._score_for = lambda **kw: _ReplayScore(70.0, 25.0, 15.0)
    # Spy, not stub: record the signal + verdict each chart build
    # receives, then run the REAL _build_chart (review gate and
    # all) — the demo's charts are the live path's own output.
    calls: list = []
    _orig_build_chart = runner._build_chart

    def _spy(sig, verdict, **kw):
        calls.append({"sig": sig, "verdict": verdict, "kw": kw})
        return _orig_build_chart(sig, verdict, **kw)

    runner._build_chart = _spy
    feed = runner.feed
    _warm_frames = feed.warm_start_all()
    runner._stack = TimeframeStack.from_frames(_warm_frames)
    derived = derive_owned_new(runner._stack.frames,
                               runner._stack.cursors, as_of=as_of)
    for _tf, _frame in derived.items():
        _accepted, _rejected = runner._stack.append(_tf, _frame)
    for tf, frame in runner._stack.frames.items():
        if len(frame):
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
    assert len(orders) == 1, f"expected one desk order, got {orders}"
    charts_dir = work / "mt5_charts"
    pngs = sorted(charts_dir.glob("*.png"))
    sidecars = sorted(charts_dir.glob("*-artifact.json"))
    assert pngs, "no chart PNGs were written"
    assert sidecars, "no artifact sidecars were written"
    summary: dict = {"part_a": [], "part_b": None}
    for sc in sidecars:
        record = json.loads(sc.read_text())
        chart_pngs = sorted(charts_dir.glob(
            sc.name.replace("-artifact.json", "-*.png")))
        stamps = {}
        if chart_pngs:
            stamps = read_chart_stamps(chart_pngs[0].read_bytes())
        entry = {
            "chart_id": record["chart_id"],
            "renderer": record["renderer"],
            "objects": len(record["objects"]),
            "refused": len(record["refused"]),
            "record_sha": record["record_sha"],
            "commit": record["provenance"].get("commit"),
            "dirty_tree": record["provenance"].get("dirty_tree"),
            "run_id": record["provenance"].get("run_id"),
            "stamps": stamps,
            "pngs": [p.name for p in chart_pngs],
        }
        summary["part_a"].append(entry)
        print(f"CHART {record['chart_id']}: "
              f"{len(record['objects'])} objects, "
              f"{len(record['refused'])} refused, "
              f"renderer {record['renderer']}, "
              f"record {record['record_sha'][:12]}..., "
              f"stamps {stamps}")
    # A sidecar exists only when the review PASSED — the gate
    # writes nothing for a REJECTED chart — so the sidecars
    # themselves are the Part A verdicts; the main journal must
    # carry no REJECTED note before Part B.
    journal = (work / "mt5_journal.jsonl").read_text()
    assert "chart review REJECTED" not in journal, \
        "a real-cycle chart was rejected"

    # ---- Part B: the deliberately defective chart.  The same
    # signal, but with a target 1400 points below the market:
    # the panel never admits it, so the review must REJECT the
    # chart as off-screen and name the target — and _build_chart
    # must return (None, None) without writing anything.
    assert calls, "the cycle never called _build_chart"
    call = next(
        (c for c in calls
         if not c["kw"].get("suffix")
         and c["kw"].get("fill_price") is None),
        calls[0])
    sig, verdict = call["sig"], call["verdict"]
    try:
        bad_sig = replace(sig, targets=(3000.0,))
    except (TypeError, AttributeError):
        import copy

        bad_sig = copy.copy(sig)
        bad_sig.targets = (3000.0,)
    before = {p.name for p in charts_dir.iterdir()}
    result = runner._build_chart(
        bad_sig, verdict, alert_id="DEMO-defect",
        playbook="desk_swing",
        decision_score=call["kw"].get("decision_score"))
    after = {p.name for p in charts_dir.iterdir()}
    assert result == (None, None), \
        f"defective chart was not withheld: {result}"
    assert after == before, \
        f"defective chart wrote files: {sorted(after - before)}"
    journal = (work / "mt5_journal.jsonl").read_text()
    note = next((line for line in journal.splitlines()
                 if "chart review REJECTED DEMO-defect" in line),
                None)
    assert note is not None, \
        "no REJECTED journal note for the defective chart"
    assert "3000.0" in note and "sits outside" in note, \
        f"the note does not name the defect: {note}"
    summary["part_b"] = {
        "rejected": True,
        "note": json.loads(note).get("text", note),
    }
    print("DEFECT REJECTED:", summary["part_b"]["note"])
    _write_summary(out / "demo_chart_artifact.json", summary)
    print(f"demo done: {len(pngs)} PNGs, {len(sidecars)} sidecars, "
          f"1 defective chart rejected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
