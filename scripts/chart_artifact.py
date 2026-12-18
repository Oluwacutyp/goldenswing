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
import math
import os
import re
import stat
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
    if type(path) is str:
        path = Path(str.__str__(path))
    elif type(path).__name__ in ("PosixPath", "WindowsPath"):
        path = Path(os.fspath(path))
    else:
        raise ValueError("summary path must be a plain path")
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"refusing to write through symlink: {path}")
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not stat.S_ISREG(mode):
        raise ValueError(f"refusing to replace non-regular {path}")
    # Strict summary: secret-shaped keys/values, huge ints
    # (digit-limit crash), non-finite and unbounded nesting
    # never ride the artifact record (chart7c).
    if not isinstance(summary, dict):
        raise ValueError("summary must be a dict")  # noqa: TRY004
    from goldenswing.charts.safe_json import is_secret_key, redact_secret_text
    _budget = [10000]

    def _clean(value, depth=0):
        if _budget[0] <= 0 or depth > 8:
            raise ValueError("summary exceeds bounds")
        _budget[0] -= 1
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, int):
            plain = int.__int__(value)
            if abs(plain) > 2 ** 53:
                raise ValueError("summary integer out of range")
            return plain
        if isinstance(value, float):
            plain = float.__float__(value)
            if not math.isfinite(plain) or abs(plain) >= 1e15:
                raise ValueError("summary number out of range")
            return plain
        if isinstance(value, str):
            text = str.__str__(value)
            if len(text) > 4096 or redact_secret_text(text) != text:
                raise ValueError("summary text is secret-shaped")
            return text
        if isinstance(value, dict):
            out = {}
            if len(value) > 256:
                # Silent truncation dropped summary entries
                # while claiming a complete record (9c).
                raise ValueError("summary exceeds bounds")
            for k, v in list(dict.items(value)):
                if not isinstance(k, str):
                    raise ValueError(  # noqa: TRY004
                        "summary key must be text")
                key = str.__str__(k)
                if len(key) > 128 or is_secret_key(key) \
                        or key in out:
                    raise ValueError("summary key is secret-shaped")
                out[key] = _clean(v, depth + 1)
            return out
        if isinstance(value, (list, tuple)):
            if len(value) > 1000:
                raise ValueError("summary exceeds bounds")
            items = list.__getitem__(value, slice(None)) \
                if isinstance(value, list) else list(
                    tuple.__getitem__(value, slice(None)))
            return [_clean(v, depth + 1) for v in items]
        raise ValueError("summary value is not strict JSON")

    summary = _clean(summary)
    text = json.dumps(summary, indent=2, allow_nan=False)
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
    a symlinked out/work (or any ancestor of out) is refused
    outright — the clear must never delete through a link."""
    import shutil

    out = Path(out)
    absolute = out if out.is_absolute() else Path.cwd() / out
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"demo out dir under symlinked ancestor {ancestor}")
    if out.is_symlink():
        raise ValueError(f"demo out dir is a symlink: {out}")
    if out.exists() and not out.is_dir():
        raise ValueError(f"demo out path is not a directory: {out}")
    work = out / "work"
    if work.is_symlink():
        raise ValueError(f"demo work dir is a symlink: {work}")
    if work.exists() and not work.is_dir():
        raise ValueError(f"demo work path is not a directory: {work}")
    marker = work / _MARKER
    if marker.is_symlink():
        raise ValueError(f"demo work marker is a symlink: {marker}")
    try:
        if work.exists() and any(work.iterdir()):
            # Presence of the marker NAME is not proof this demo
            # wrote the dir: an empty/forged marker beside victim
            # files cleared them.  Exact marker content only.
            try:
                marker_text = marker.read_text(
                    encoding="utf-8") if marker.is_file() else None
            except OSError:
                marker_text = None
            if marker_text != "chart_artifact demo scratch\n":
                raise ValueError(
                    f"{work} holds files this demo did not write "
                    f"(no valid {_MARKER} marker) — refusing to "
                    "delete them")
        shutil.rmtree(work, ignore_errors=True)
        if work.exists():
            raise ValueError(f"could not clear demo work dir {work}")
        work.mkdir(parents=True, exist_ok=True)
        marker.write_text("chart_artifact demo scratch\n",
                          encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"demo work dir unusable: {exc}") from exc
    return work


def _path_arg(value: str) -> Path:
    value = str.__str__(value) if isinstance(value, str) else ""
    if not value.strip() or "\x00" in value \
            or value.strip() in ("-", "--"):
        raise argparse.ArgumentTypeError(
            "path must not be blank (blank once meant the cwd, "
            "whose ./work the demo would clear)")
    return Path(value)


def _fail(message: str) -> int:
    print(f"demo FAILED: {message}")
    return 1


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def main(argv: list[str] | None = None) -> int:
    import shutil  # noqa: F401  (kept for the work-dir clear below)
    # allow_abbrev=False: --o/--m dispatched to --out/--m1-dir
    # by prefix, so a truncated/typo'd flag silently chose a
    # different output/data dir than the one written (chart6c).
    if argv is not None:
        argv = [str.__str__(a) if isinstance(a, str) else a
                for a in (list.__getitem__(argv, slice(None))
                          if isinstance(argv, list) else argv)]
    parser = argparse.ArgumentParser(
        description="P3 chart-artifact demo on the real cycle.",
        allow_abbrev=False)
    parser.add_argument("--out", action=_OnceAction, type=_path_arg, default=OUT,
                        help="demo output dir")
    parser.add_argument("--m1-dir", action=_OnceAction, type=_path_arg, default=M1_DIR,
                        help="real Dukascopy M1 data dir "
                             "(default: $GS_M1_DATA_DIR or "
                             "<tree>/data/m1)")
    args = parser.parse_args(argv)
    out = args.out
    m1_dir = args.m1_dir
    try:
        out_resolved = out.resolve()
        m1_resolved = m1_dir.resolve()
        overlap = (out_resolved == m1_resolved
                   or m1_resolved in out_resolved.parents
                   or out_resolved in m1_resolved.parents)
    except OSError:
        overlap = False
    if overlap:
        # --out overlapping the data dir clears/writes inside
        # the very bars the demo claims to measure.
        print(f"demo out dir overlaps m1 data dir: {out}")
        return 1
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
    for label, frames in (("warm", warm), ("later", later)):
        for tf in feed_tfs:
            frame = frames.get(tf) if isinstance(frames, dict) else None
            if frame is None or len(frame) == 0:
                return _fail(f"{label} frame {tf} is empty — "
                             "the cycle has nothing to chart")
    combined = {tf: later[tf] for tf in feed_tfs}
    price = float(warm["M5"]["close"].iloc[-1])
    if not math.isfinite(price) or price <= 0:
        return _fail(f"warm M5 close is not a real price: {price}")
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
        if len(m5_closed) == 0:
            return _fail(f"no closed M5 bar by {when}")
        tick_price = float(m5_closed["close"].iloc[-1])
        if not math.isfinite(tick_price) or tick_price <= 0:
            return _fail(f"M5 close at {when} is not a real "
                         f"price: {tick_price}")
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
    if len(m5_40) == 0:
        return _fail(f"no closed M5 bar by {when40}")
    price40 = float(m5_40["close"].iloc[-1])
    if not math.isfinite(price40) or price40 <= 0:
        return _fail(f"M5 close at {when40} is not a real "
                     f"price: {price40}")
    tick40 = _acceptance_tick(price40, when40)
    runner._last_tick = tick40
    runner._health.note_tick(tick40["time"])
    runner._tick_count += 1
    runner._refresh_bars(tick40, stats)
    runner._run_desks(["H2"], stats, tick40)

    orders = list(runner.executor.orders)
    if len(orders) != 1:
        return _fail(f"expected one desk order, got {orders}")
    charts_dir = work / "mt5_charts"
    pngs = sorted(charts_dir.glob("*.png"))
    sidecars = sorted(charts_dir.glob("*-artifact.json"))
    if not pngs or any(p.stat().st_size == 0 for p in pngs):
        return _fail("no (non-empty) chart PNGs were written")
    if not sidecars:
        return _fail("no artifact sidecars were written")
    summary: dict = {"part_a": [], "part_b": None}
    for sc in sidecars:
        def _reject(token):
            raise ValueError(token)

        def _no_dup(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError(key)
                obj[key] = value
            return obj

        def _bounded_float(token):
            value = float(token)
            if not math.isfinite(value):
                raise ValueError(token)
            return value

        if sc.is_symlink() or sc.stat().st_size > 5_000_000:
            return _fail(f"sidecar {sc.name} is not a bounded "
                         "regular file")
        try:
            record = json.loads(sc.read_text(encoding="utf-8-sig"),
                                parse_constant=_reject,
                                object_pairs_hook=_no_dup,
                                parse_float=_bounded_float)
        except ValueError as exc:
            return _fail(f"sidecar {sc.name} is not strict "
                         f"JSON: {exc}")
        if not isinstance(record, dict) or not all(
                isinstance(record.get(k), str)
                for k in ("chart_id", "renderer", "record_sha")) \
                or not isinstance(record.get("objects"), list) \
                or not isinstance(record.get("refused"), list) \
                or not isinstance(record.get("provenance"), dict):
            return _fail(f"sidecar {sc.name} record is malformed")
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
    journal_path = work / "mt5_journal.jsonl"
    if not journal_path.is_file():
        return _fail("the cycle wrote no journal")
    journal = journal_path.read_text(encoding="utf-8-sig")
    if "chart review REJECTED" in journal:
        return _fail("a real-cycle chart was rejected")

    # ---- Part B: the deliberately defective chart.  The same
    # signal, but with a target 1400 points below the market:
    # the panel never admits it, so the review must REJECT the
    # chart as off-screen and name the target — and _build_chart
    # must return (None, None) without writing anything.
    if not calls:
        return _fail("the cycle never called _build_chart")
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
    if result != (None, None):
        return _fail(f"defective chart was not withheld: {result}")
    if after != before:
        return _fail("defective chart wrote files: "
                     f"{sorted(after - before)}")
    journal = journal_path.read_text(encoding="utf-8-sig")
    note = next((line for line in journal.splitlines()
                 if "chart review REJECTED DEMO-defect" in line),
                None)
    if note is None:
        return _fail("no REJECTED journal note for the "
                     "defective chart")
    if "3000.0" not in note or "sits outside" not in note:
        return _fail(f"the note does not name the defect: {note}")
    summary["part_b"] = {
        "rejected": True,
        "note": json.loads(note).get("text", note),
    }
    print("DEFECT REJECTED:", summary["part_b"]["note"])
    try:
        _write_summary(out / "demo_chart_artifact.json", summary)
    except (ValueError, OSError) as exc:
        return _fail(f"summary not written: {exc}")
    print(f"demo done: {len(pngs)} PNGs, {len(sidecars)} sidecars, "
          f"1 defective chart rejected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
