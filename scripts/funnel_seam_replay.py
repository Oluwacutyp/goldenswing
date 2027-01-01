"""Funnel seam replay: judgment -> desk -> max_positions -> validity.

Adapted from scripts/refusal_split_replay.py (same production tick
drive, same fire/routing wrappers) with three additions for the
2026-12-12 funnel lane:

- ``--max-steps`` + progress lines, so the window is sized by
  measured throughput and reported honestly;
- journal-wide counters (every signal/evaluation/judgment record,
  not only store fires): desk floor, geometry, friction, judgment
  abstain reasons, wait-for-confirmation, manipulation, validity /
  expiry / cooldown reason codes, layer + max-positions refusals,
  pending placed/filled/cancelled, opens/closes per playbook;
- ``--out`` JSON path outside the tmpdir.

Observation-only: the production path is untouched.  Non-decision
surfaces already shimmed by refusal_split (alerts, charts, forecast
alert, judgment audit/calibration cycles) stay shimmed; tick CSV
logging is disabled (pure I/O, no decision reads it in-process).

Usage (repo root):
    python scripts/funnel_seam_replay.py --days 30 \
        --start 2026-09-01 --tmpdir /tmp/seam --out seam.json
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from family_binding_probe import _FakeExecutor, _load, _resample
from refusal_split_replay import _abstain_bucket, _fire_setup_id
from replay_checkpoint import prepare_tmpdir, wipe_tmpdir
from store_trigger_replay import _ReplayFeed

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.live.hierarchy import TF_MINUTES, TimeframeStack



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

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


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)


def _seed_frames(full, start, fb):
    """Seed stack closed by start (scripts7a): seeding with
    the forming H4/D1 bar both leaked its final close and
    pinned the stack cursor, so the real closed bar was
    later rejected as a duplicate."""
    seed = {}
    for tf, frame in full.items():
        n = int(frame.index.searchsorted(
            start - pd.Timedelta(minutes=TF_MINUTES[tf]),
            side="right"))
        seed[tf] = frame.iloc[max(0, n - fb):n]
    return seed



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional/type
    echo and bare parse_args()/duplicate-only guard
    (hostile20)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv=None) -> int:
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("--days", action=_OnceAction, type=_ascii_int, default=30)
    ap.add_argument("--frame-bars", action=_OnceAction, type=_ascii_int, default=400)
    ap.add_argument("--start", action=_OnceAction, default=None)
    ap.add_argument("--tmpdir", action=_OnceAction, required=True)
    ap.add_argument("--out", action=_OnceAction, required=True)
    ap.add_argument("--max-steps", action=_OnceAction, type=_ascii_int, default=0,
                    help="cap M15 steps (0 = whole window)")
    args = ap.parse_args(_argv_guard(ap, argv))
    if not args.tmpdir.strip() or not args.out.strip() \
            or (args.start is not None and not args.start.strip()):
        print("error: --tmpdir/--out/--start must not be blank",
              flush=True)
        return 2
    if Path(args.out).is_symlink() or (Path(args.out).exists() and not Path(args.out).is_file()):
        print(f"--out {args.out} is a symlink/directory — refusing",
              flush=True)
        return 2
    if args.days <= 0 or args.days > 3660 \
            or args.frame_bars < 200 or args.frame_bars > 20000:
        print("error: --days in (0, 3660] and --frame-bars "
              "in [200, 20000] "
              "(EMA200 warmup floor); refusing before any wipe",
              flush=True)
        return 2
    if args.max_steps < 0 or args.max_steps > 10_000_000:
        print("error: --max-steps in [0, 10000000] "
              "(0 = whole window)",
              flush=True)
        return 2
    start_arg = None
    if getattr(args, "start", None):
        try:
            start_arg = pd.Timestamp(args.start, tz="UTC")
        except (ValueError, TypeError, OverflowError):
            print(f"error: --start {args.start!r} does not parse",
                  flush=True)
            return 2
        if pd.isna(start_arg) or not 2000 <= start_arg.year <= 2100:
            print(f"error: --start {args.start!r} does not parse",
                  flush=True)
            return 2

    h1_all = _load("OANDA_XAU_USD_H1_20241001_20261012.csv")
    m15_all = _load("OANDA_XAU_USD_M15_20241001_20261012.csv")
    m5_all = _load("OANDA_XAU_USD_M5_20260401_20261012.csv")
    h4_all = _resample(h1_all, "4h")
    d1_all = _resample(h1_all, "1d")
    m30_all = _resample(m15_all, "30min")
    end = h1_all.index[-1]
    if args.start:
        start = start_arg
        end = min(start + pd.Timedelta(days=args.days),
                  h1_all.index[-1])
    else:
        start = end - pd.Timedelta(days=args.days)
    fb = args.frame_bars
    seed = _seed_frames(
        {"H1": h1_all, "H4": h4_all, "D1": d1_all,
         "M15": m15_all, "M30": m30_all, "M5": m5_all},
        start, fb)
    steps = m15_all.loc[start:end]
    if args.max_steps:
        steps = steps.iloc[:args.max_steps]
    if not len(steps) or any(not len(f) for f in seed.values()):
        print("error: empty seed frame or step window; refusing "
              "before any wipe", flush=True)
        return 2
    print(f"window {start} .. {steps.index[-1]} "
          f"M15 steps {len(steps)}", flush=True)

    tmp = Path(args.tmpdir)
    try:
        tmp = prepare_tmpdir(tmp)
    except ValueError as exc:
        print(f"error: {exc}", flush=True)
        return 2
    wipe_tmpdir(tmp)
    prepare_tmpdir(tmp)  # re-claim marker for the next run
    cfg = MT5RunnerConfig(
        journal_path=tmp / "mt5_journal.jsonl",
        risk_state_path=tmp / "mt5_risk.json",
        kill_switch_path=tmp / "mt5_KILL",
        news_pause_enabled=False,
        poll_commands=False,
        hot_scalp_live_enabled=False)
    feed = _ReplayFeed({"H1": h1_all, "H4": h4_all, "D1": d1_all,
                        "M15": m15_all, "M30": m30_all,
                        "M5": m5_all})
    runner = MT5Runner(cfg, feed=feed, executor=_FakeExecutor())
    runner._stack = TimeframeStack.from_frames(seed)
    for tf, frame in runner._stack.frames.items():
        runner._last_processed[tf] = (
            frame.index[-1] + pd.Timedelta(minutes=TF_MINUTES[tf]))
    runner._refresh_live_setup()
    # Mirror run() startup: warm playbook streaming cursors over
    # the seed history, discarding past signals.  Without this
    # the first tick emits every historical signal in the seed
    # frame as live (range-family entries ~100pts off market in
    # the 2026-10-05 timing run) — a replay artifact the live
    # engine never produces.
    t_warm = time.time()
    warm_report = runner._warm_playbooks()
    print(f"warmup: {sum(r['warmed'] for r in warm_report)}/"
          f"{len(warm_report)} warmed, "
          f"{sum(r['signals'] for r in warm_report)} past signals "
          f"discarded, {time.time() - t_warm:.0f}s", flush=True)
    for r in warm_report:
        if not r["warmed"]:
            print(f"  not warmed: {r['playbook']}: {r['reason']}",
                  flush=True)

    sent_alerts: list = []
    runner._send_alert = lambda text, *a, **k: sent_alerts.append(
        {"text": str(text)})
    runner._build_chart = lambda *a, **k: (None, None)
    runner._maybe_forecast_alert = lambda: None
    runner._judgment_audit_cycle = lambda: None
    runner._forecast_calibration_cycle = lambda: None
    runner._tick_logger = None
    # Census snapshot is recorded-only (no family votes —
    # _census_for_record docstring, demoted 2026-12-12); shimming
    # it changes no verdict and saves ~7% of replay time.
    runner._census_for_record = lambda **k: None

    slots: list[dict] = []
    orig_apply = runner._apply_lifecycle_routing
    orig_live = runner._run_live_signal

    def _apply_capture(routing, direction):
        if slots:
            slots[-1]["routing"] = copy.deepcopy(routing)
        return orig_apply(routing, direction)

    def _live_capture(pend, tick, stats):
        recs = runner.journal.records()
        pb, sid = "hierarchy", ""
        for r in reversed(recs):
            if r.get("kind") == "trigger_event" \
                    and r.get("trigger_stage") == "fired":
                rc = str(r.get("reason_code") or "")
                if rc.startswith("store:"):
                    pb = rc[len("store:"):]
                    sid = _fire_setup_id(str(r.get("reason") or ""))
                break
        slot = {"playbook": pb, "setup_id": sid,
                "holding_before": len(runner.tick_manager.tickets()),
                "pending_before": len(runner._pending_orders),
                "journal_before": len(recs), "routing": None,
                "exception": None, "journal_after": None,
                "tick_time": str(tick.get("time"))}
        slots.append(slot)
        try:
            return orig_live(pend, tick, stats)
        except Exception as exc:
            slot["exception"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            slot["journal_after"] = len(runner.journal.records())

    runner._apply_lifecycle_routing = _apply_capture
    runner._run_live_signal = _live_capture

    stats: dict = {"ticks": 0, "bars": 0, "signals": 0,
                   "executed": 0, "gated": 0,
                   "hierarchy_blocked": 0, "tick_actions": 0,
                   "reconciled_closed": 0, "triggers": 0,
                   "invalidated": 0, "pending": 0,
                   "pending_filled": 0, "pending_cancelled": 0,
                   "qm_d1_signals": 0, "qm_m5_signals": 0}
    lc_stats: Counter = Counter()
    lc_filled: list = []
    lc_closed: list = []
    armed: dict[str, set] = defaultdict(set)
    holding_hist: Counter = Counter()
    pending_hist: Counter = Counter()
    t0 = time.time()
    handle = runner._on_tick(stats)
    for i, ts in enumerate(steps.index):
        tick_time = ts + pd.Timedelta(minutes=15)
        bar = m15_all.loc[ts]
        tick = {"mid": float(bar["close"]),
                "bid": float(bar["close"]) - 0.1,
                "ask": float(bar["close"]) + 0.1,
                "spread": 0.2, "time": tick_time,
                "tick_volume": 5, "real_volume": 0}
        feed.now = tick_time
        handle(tick)
        filled, closed = runner.executor.broker_step(
            float(bar["high"]), float(bar["low"]))
        lc_filled.extend(filled)
        lc_closed.extend(closed)
        runner._reconcile(float(bar["close"]), lc_stats)
        holding_hist[len(runner.tick_manager.tickets())] += 1
        pending_hist[len(runner._pending_orders)] += 1
        for s in runner._setup_store.active():
            armed[s.playbook].add(s.setup_id)
        if (i + 1) % 20 == 0:
            print(f"  step {i + 1}/{len(steps)} {ts} "
                  f"fires={len(slots)} "
                  f"elapsed={time.time() - t0:.0f}s", flush=True)
    runner._book_cycle(["H1"], str(steps.index[-1]))
    elapsed = time.time() - t0

    records = runner.journal.records()
    # --- fire terminals (refusal_split attribution) ---
    terminal_counts: Counter = Counter()
    terminal_by_pb: dict[str, Counter] = defaultdict(Counter)
    orders_by_pb: Counter = Counter()
    for slot in slots:
        pb, sid = slot["playbook"], slot["setup_id"]
        routing = slot["routing"] or {}
        entry = None
        for res in routing.values():
            if sid and res.get("setup_id") == sid:
                entry = res
                break
        if entry is None and pb in routing:
            entry = routing[pb]
        if slot["exception"] is not None:
            key = ("exception", "path.exception", "not_attempted")
        elif entry is None:
            key = ("unbound", "", "not_attempted")
        elif entry.get("status") in ("skipped_disabled",
                                     "skipped_no_frame"):
            key = ("skipped", entry["status"], "not_attempted")
        elif entry.get("status") == "exception":
            key = ("exception", "path.exception", "not_attempted")
        else:
            terms = entry.get("terminals") or []
            if not terms:
                key = ("no_terminal", "", "not_attempted")
            else:
                term = terms[0]
                key = (str(term.get("result") or ""),
                       str(term.get("reason_code") or ""),
                       str(term.get("order_result") or ""))
        terminal_counts[key] += 1
        terminal_by_pb[pb][key] += 1
        if key[2] in ("filled", "placed_pending", "layer_filled",
                      "layer_pending"):
            orders_by_pb[pb] += 1

    # --- journal-wide seam counters ---
    sig_decision: Counter = Counter()
    sig_decision_by_pb: dict[str, Counter] = defaultdict(Counter)
    eval_outcome: Counter = Counter()
    eval_by_pb: dict[str, Counter] = defaultdict(Counter)
    judgment_decision: Counter = Counter()
    abstain_reasons: Counter = Counter()
    abstain_by_pb: dict[str, Counter] = defaultdict(Counter)
    take_by_pb: Counter = Counter()
    gate_codes: Counter = Counter()
    opens_by_pb: Counter = Counter()
    closes_by_pb: Counter = Counter()
    close_r: dict[str, list] = defaultdict(list)
    note_buckets: Counter = Counter()
    for r in records:
        typ = r.get("type")
        pb = str(r.get("playbook") or "")
        if typ == "signal":
            d = str(r.get("decision") or "")
            sig_decision[d] += 1
            sig_decision_by_pb[pb][d] += 1
        elif typ == "evaluation":
            k = f"{r.get('outcome')}|{r.get('reason_code') or ''}"
            eval_outcome[k] += 1
            eval_by_pb[pb][k] += 1
        elif typ == "judgment":
            j = r.get("judgment") or {}
            dec = str(j.get("decision") or "")
            judgment_decision[dec] += 1
            gate_codes[str(r.get("gate_reason_code") or "")] += 1
            if dec == "abstain":
                b = _abstain_bucket(str(j.get("reason") or ""))
                abstain_reasons[b] += 1
                abstain_by_pb[pb][b] += 1
            elif dec == "take":
                take_by_pb[pb] += 1
        elif typ == "open":
            opens_by_pb[pb] += 1
        elif typ == "close":
            aid = str(r.get("alert_id", ""))
            cpb = aid.split("-")[1] if aid.startswith("MT5-") \
                and len(aid.split("-")) > 1 else "?"
            closes_by_pb[cpb] += 1
            if r.get("r_net") is not None:
                close_r[cpb].append(float(r["r_net"]))
        elif typ == "note":
            text = str(r.get("text") or "")
            for tag in ("cooldown", "expired", "expiry", "validity",
                        "max positions", "pending", "layer",
                        "cancelled", "invalidated"):
                if tag in text.lower():
                    note_buckets[tag] += 1
                    break

    days = (steps.index[-1] - steps.index[0]).total_seconds() / 86400
    out = {
        "window": {"start": str(steps.index[0]),
                   "end": str(steps.index[-1]),
                   "m15_steps": len(steps),
                   "calendar_days": round(days, 3),
                   "elapsed_s": round(elapsed, 1)},
        "fires_total": len(slots),
        "fires_while_holding": sum(
            1 for s in slots if s["holding_before"]),
        "fires_at_max_positions": sum(
            1 for s in slots if s["holding_before"] >= 3),
        "fires_with_pending": sum(
            1 for s in slots if s["pending_before"]),
        "terminal_counts": {f"{r}|{c}|{o}": n for
                            (r, c, o), n in
                            terminal_counts.most_common()},
        "terminal_by_playbook": {
            pb: {f"{r}|{c}|{o}": n for (r, c, o), n in
                 cnt.most_common()}
            for pb, cnt in terminal_by_pb.items() if cnt},
        "signal_decisions": dict(sig_decision.most_common()),
        "signal_decisions_by_playbook": {
            pb: dict(c.most_common()) for pb, c in
            sig_decision_by_pb.items() if c},
        "evaluation_outcomes": dict(eval_outcome.most_common()),
        "judgment_decisions": dict(judgment_decision),
        "judgment_gate_codes": dict(gate_codes.most_common()),
        "abstain_reasons": dict(abstain_reasons.most_common()),
        "abstain_by_playbook": {pb: dict(c.most_common())
                                for pb, c in abstain_by_pb.items()
                                if c},
        "judgment_take_by_playbook": dict(take_by_pb.most_common()),
        "orders_by_playbook": dict(orders_by_pb.most_common()),
        "opens_by_playbook": dict(opens_by_pb.most_common()),
        "opens_total": sum(opens_by_pb.values()),
        "closes_by_playbook": dict(closes_by_pb.most_common()),
        "close_r_by_playbook": {
            pb: {"n": len(v), "mean_r": round(sum(v) / len(v), 4),
                 "total_r": round(sum(v), 4)}
            for pb, v in close_r.items() if v},
        "armed_setups_by_playbook": {
            pb: len(s) for pb, s in sorted(armed.items()) if s},
        "holding_hist_steps": {str(k): v for k, v in
                               sorted(holding_hist.items())},
        "pending_hist_steps": {str(k): v for k, v in
                               sorted(pending_hist.items())},
        "note_buckets": dict(note_buckets.most_common()),
        "stats": stats,
        "lifecycle_stats": dict(lc_stats),
        "broker_fills": len(lc_filled),
        "broker_closes": len(lc_closed),
        "alerts_sent": len(sent_alerts),
        "journal_records": len(records),
        "warmup": warm_report,
    }
    try:
        out = _reg_basis.stamp_nested_basis(
            "funnel_seam_replay.py", out)
    except ValueError as exc:
        print(f"basis stamp refused: {exc}", flush=True)
        return 2
    if not _write_report(args.out, json.dumps(
            out, indent=2, allow_nan=False)):
        print(f"--out {args.out} aliased — refusing",
              flush=True)
        return 2
    print(json.dumps({**{k: out[k] for k in (
        "window", "fires_total", "fires_while_holding",
        "fires_at_max_positions", "terminal_counts",
        "signal_decisions", "judgment_decisions",
        "abstain_reasons", "opens_total", "opens_by_playbook",
        "holding_hist_steps", "pending_hist_steps")},
        "row_basis": out["row_basis"]}, indent=2, allow_nan=False))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
