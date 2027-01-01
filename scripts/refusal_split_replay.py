"""Refusal-split replay (2026-11-28).

Drives the PRODUCTION tick path over real OANDA bars exactly like
scripts/store_trigger_replay.py, and counts, per playbook and
globally, every own-bound store fire's SEAM verdict — which of
floor.total / floor.component / judgment.abstain / layer_no_order /
gate.friction / gate.solvency / refused_in_order_path refused it,
and which passed through to an order.

Attribution (observation-only, the production path is untouched):
``_run_live_signal`` is wrapped to tag each fire (playbook +
setup_id from the most recent "fired" trigger_event in the
journal, holding/pending snapshot at fire time) and
``_apply_lifecycle_routing`` is wrapped to capture the routing
dict for that fire.  The firing setup's terminal — (result,
reason_code, order_result) from its routing entry — IS the seam
verdict for that setup.  Judgment records (type "judgment") in
the fire's journal window give the abstain reason per attempt.

A fire whose own setup never appears in the routing is "unbound"
(the origination harness's bucket); a fire whose setup binds but
another playbook's fresh signal orders is counted under the
firing setup's terminal AND under the fire's any-order flag, so
an order from another playbook is never misread as the firing
setup's success.

Usage (from the repo root):
    python scripts/refusal_split_replay.py [--days N]
        [--tmpdir DIR] [--start YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from family_binding_probe import (
    ALL_PLAYBOOKS,
    TRIGGER_PATH_SET,
    _FakeExecutor,
    _load,
    _resample,
)
from replay_checkpoint import (
    CheckpointError,
    journal_line_count,
    prepare_tmpdir,
    resume_checkpoint,
    snapshot_bundle,
    wipe_tmpdir,
    write_checkpoint,
)
from store_trigger_replay import _ReplayFeed

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.live.hierarchy import TF_MINUTES, TimeframeStack

# Row basis stamping (counts/hot-scalp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)


def _abstain_bucket(reason: str) -> str:
    """Same buckets as family_binding_probe's funnel count."""
    if "invalid geometry" in reason:
        return "invalid_geometry"
    if "no reads measured" in reason:
        return "no_reads"
    if "split evenly" in reason:
        return "conflict_tie"
    if "fights the measured direction" in reason:
        return "fights_market"
    if "no reaction read confirms it" in reason:
        return "no_reaction"
    return "other:" + reason[:60]


def _fire_setup_id(reason: str) -> str:
    """Setup id from a fire's reason text ("... setup <id> (...)").

    The id contains a space in its timestamp, so it is everything
    up to the last " (" — the same rsplit the origination harness
    uses.
    """
    if " setup " not in reason:
        return ""
    return reason.split(" setup ", 1)[1].rsplit(" (", 1)[0]




def _ascii_int(text):
    """CLI int, ASCII spelling only: int() also accepts unicode
    digits and underscores (scripts7c)."""
    body = text[1:] if text[:1] in ("+", "-") else text
    if not body or len(body) > 18 or not all(
            "0" <= c <= "9" for c in body):
        raise argparse.ArgumentTypeError(
            f"not an ASCII integer: {text!r}")
    return int(text)


def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile19)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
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
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--days', '--frame-bars', '--start', '--tmpdir', '--no-reader')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("--days", type=_ascii_int, default=10)
    ap.add_argument("--frame-bars", type=_ascii_int, default=400)
    ap.add_argument("--start", default=None,
                    help="window start YYYY-MM-DD (default: the last "
                    "--days of data)")
    ap.add_argument("--tmpdir", default=None,
                    help="replay state dir (default: "
                    "tmp/refusal_split_replay under the repo root)")
    ap.add_argument("--no-reader", action="store_true",
                    help="Paul reader off: the control run — lane "
                    "code, reader disabled (the M30 seed stays, so "
                    "the seed's own effect is separated from the "
                    "reader's)")
    args = ap.parse_args(_argv_guard(ap, argv))
    for _flag, _val in (("--start", args.start),
                        ("--tmpdir", args.tmpdir)):
        if _val is not None and not _val.strip():
            # Blank fell back to the default window /
            # default state dir (which the replay wipes).
            print(f"{_flag} must not be blank",
                  file=sys.stderr)
            return 2
    if args.days <= 0 or args.days > 3660 \
            or args.frame_bars < 200 or args.frame_bars > 20000:
        print("error: --days in (0, 3660] and --frame-bars "
              "in [200, 20000] "
              "(EMA200 warmup floor); refusing before any wipe",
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
    # Paul reader (slice 1): the M30 frame is held in the live
    # stack, so the replay seeds it — resampled from M15, the
    # same pattern as H4 from H1.  The reader's M30 read then
    # measures on real bars, never on an empty frame.
    m30_all = _resample(m15_all, "30min")
    end = h1_all.index[-1]
    if args.start:
        start = start_arg
        end = start + pd.Timedelta(days=args.days)
        end = min(end, h1_all.index[-1])
    else:
        start = end - pd.Timedelta(days=args.days)
    fb = args.frame_bars
    seed = {}
    for tf, full in (("H1", h1_all), ("H4", h4_all),
                     ("D1", d1_all), ("M15", m15_all),
                     ("M30", m30_all), ("M5", m5_all)):
        n = int(full.index.searchsorted(start, side="left"))
        seed[tf] = full.iloc[max(0, n - fb):n]
    steps = m15_all.loc[start:end]
    if not len(steps) or any(not len(f) for f in seed.values()):
        print("error: empty seed frame or step window; refusing "
              "before any wipe", flush=True)
        return 2
    print(f"H1 seed: {len(seed['H1'])} bars ending "
          f"{seed['H1'].index[-1]}; M15 steps: {len(steps)} "
          f"({start} .. {end}); M5 seed: {len(seed['M5'])}; "
          f"H4: {len(seed['H4'])}; D1: {len(seed['D1'])}; "
          f"M30: {len(seed['M30'])}",
          flush=True)

    tmp = (Path(args.tmpdir) if args.tmpdir else
           REPO_ROOT / "tmp" / "refusal_split_replay")
    try:
        tmp = prepare_tmpdir(tmp)
    except ValueError as exc:
        print(f"error: {exc}", flush=True)
        return 2
    cfg = MT5RunnerConfig(
        journal_path=tmp / "mt5_journal.jsonl",
        risk_state_path=tmp / "mt5_risk.json",
        kill_switch_path=tmp / "mt5_KILL",
        news_pause_enabled=False,
        poll_commands=False,
        hot_scalp_live_enabled=False,
        reader_enabled=not args.no_reader)
    feed = _ReplayFeed({"H1": h1_all, "H4": h4_all, "D1": d1_all,
                        "M15": m15_all, "M30": m30_all,
                        "M5": m5_all})
    # --- checkpoint: resume or fresh ------------------------------
    # The checkpoint params are the COMPUTED window (not the raw args),
    # so a resume run with the same --start/--days matches exactly and
    # a different window is treated as no checkpoint.
    params = {"start": str(start.date()), "days": args.days,
              "frame_bars": fb, "no_reader": bool(args.no_reader)}
    resumed = None
    try:
        resumed = resume_checkpoint(
            tmp, params, cfg=cfg, feed=feed,
            journal_path=tmp / "mt5_journal.jsonl")
    except CheckpointError as exc:
        # A manifest validated but the restore itself failed: wipe
        # and start fresh rather than die or resume half-built.
        print(f"[ckpt] resume failed ({exc}); wiping and starting fresh",
              flush=True)
        resumed = None
    if resumed is not None:
        runner, restored, start_i = resumed
        slots = restored["slots"]
        sent_alerts = restored["sent_alerts"]
        armed = restored["armed"]
        lc_stats = restored["lc_stats"]
        lc_filled = restored["lc_filled"]
        lc_closed = restored["lc_closed"]
        h1_closes = restored["h1_closes"]
        stats = restored["stats"]
    else:
        # Fresh start: the script owns tmpdir hygiene now (the driver
        # no longer wipes).  wipe_tmpdir removes EVERYTHING -- the
        # runner's state files are not a fixed list (_clean_state
        # misses the tick CSVs and regime_state.json, and a stale
        # tick CSV from a previous window contaminates a fresh run).
        wipe_tmpdir(tmp)
        prepare_tmpdir(tmp)  # re-claim marker
        runner = MT5Runner(cfg, feed=feed, executor=_FakeExecutor())
        sent_alerts: list = []
        slots: list[dict] = []
        armed: dict[str, set] = defaultdict(set)
        lc_stats: Counter = Counter()
        lc_filled: list = []
        lc_closed: list = []
        h1_closes = 0
        stats: dict = {"ticks": 0, "bars": 0, "signals": 0,
                       "executed": 0, "gated": 0,
                       "hierarchy_blocked": 0, "tick_actions": 0,
                       "reconciled_closed": 0, "triggers": 0,
                       "invalidated": 0, "pending": 0,
                       "pending_filled": 0, "pending_cancelled": 0,
                       "qm_d1_signals": 0, "qm_m5_signals": 0}
        start_i = 0
        runner._stack = TimeframeStack.from_frames(seed)
        for tf, frame in runner._stack.frames.items():
            runner._last_processed[tf] = (
                frame.index[-1] + pd.Timedelta(minutes=TF_MINUTES[tf]))
        runner._refresh_live_setup()

    # --- script shims (re-installed fresh on a resumed runner) -----
    def _capture_alert(text, *a, **k):
        sent_alerts.append({"text": str(text)})

    runner._send_alert = _capture_alert
    runner._build_chart = lambda *a, **k: (None, None)
    runner._maybe_forecast_alert = lambda: None
    runner._judgment_audit_cycle = lambda: None
    runner._forecast_calibration_cycle = lambda: None

    # --- observation wrappers (record only; the originals run) ---
    orig_apply = runner._apply_lifecycle_routing
    orig_live = runner._run_live_signal

    def _apply_capture(routing, direction):
        if slots:
            # The routing dict is consumed by the original
            # below; capture a copy BEFORE it runs.
            slots[-1]["routing"] = copy.deepcopy(routing)
        return orig_apply(routing, direction)

    def _live_capture(pend, tick, stats):
        recs = runner.journal.records()
        pb, sid = "hierarchy", ""
        for r in reversed(recs):
            if r.get("kind") == "trigger_event" \
                    and r.get("trigger_stage") == "fired":
                rc = str(r.get("reason_code") or "")
                reason = str(r.get("reason") or "")
                if rc.startswith("store:"):
                    pb = rc[len("store:"):]
                    sid = _fire_setup_id(reason)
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
        except Exception as exc:  # recorded, re-raised
            slot["exception"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            slot["journal_after"] = len(runner.journal.records())

    runner._apply_lifecycle_routing = _apply_capture
    runner._run_live_signal = _live_capture

    t0 = time.time()
    handle = runner._on_tick(stats)

    def _checkpoint_day(next_index: int, next_day: str) -> None:
        """Write the day-boundary checkpoint; never kills the run."""
        try:
            bundle = snapshot_bundle(
                runner,
                {"slots": slots, "sent_alerts": sent_alerts,
                 "armed": armed, "lc_stats": lc_stats,
                 "lc_filled": lc_filled, "lc_closed": lc_closed,
                 "h1_closes": h1_closes, "stats": stats},
                params=params, next_index=next_index, next_day=next_day,
                journal_lines=journal_line_count(
                    tmp / "mt5_journal.jsonl"),
                feed_now=feed.now,
            )
            manifest = write_checkpoint(tmp, bundle)
            print(f"[ckpt] checkpoint {next_day} committed "
                  f"(next_index={next_index}, "
                  f"journal {manifest['journal_lines']} lines)",
                  flush=True)
        except Exception as exc:  # noqa: BLE001 -- checkpoint is best-effort
            print(f"[ckpt] CHECKPOINT FAILED for {next_day}: {exc!r} "
                  "-- continuing without a checkpoint for this day",
                  flush=True)

    # The loop starts at start_i (0 fresh, the checkpoint's next_index
    # on resume).  At each UTC day boundary -- top of the first bar of
    # the new day, after the previous day fully processed -- checkpoint.
    current_day = steps.index[start_i].date()
    for i in range(start_i, len(steps.index)):
        ts = steps.index[i]
        if ts.date() != current_day:
            _checkpoint_day(i, str(ts.date()))
            current_day = ts.date()
        tick_time = ts + pd.Timedelta(minutes=15)
        bar = m15_all.loc[ts]
        tick = {"mid": float(bar["close"]),
                "bid": float(bar["close"]) - 0.1,
                "ask": float(bar["close"]) + 0.1,
                "spread": 0.2, "time": tick_time,
                "tick_volume": 5, "real_volume": 0}
        feed.now = tick_time
        handle(tick)
        _filled, _closed = runner.executor.broker_step(
            float(bar["high"]), float(bar["low"]))
        lc_filled.extend(_filled)
        lc_closed.extend(_closed)
        runner._reconcile(float(bar["close"]), lc_stats)
        if ts.minute == 45:
            h1_closes += 1
        for s in runner._setup_store.active():
            armed[s.playbook].add(s.setup_id)
        if h1_closes and h1_closes % 100 == 0 and ts.minute == 45:
            print(f"  {h1_closes} H1 closes, "
                  f"{sum(map(len, armed.values()))} setups armed, "
                  f"{len(slots)} fires, "
                  f"{time.time() - t0:.0f}s elapsed", flush=True)

    runner._book_cycle(["H1"], str(steps.index[-1]))

    # --- counts from the journal + captured routings ---
    records = runner.journal.records()
    store_fires: Counter = Counter()
    hierarchy_fires = 0
    for slot in slots:
        if slot["playbook"] == "hierarchy":
            hierarchy_fires += 1
        else:
            store_fires[slot["playbook"]] += 1

    # Per-fire seam verdict for the FIRING setup.
    terminal_counts: Counter = Counter()  # (result, reason, order)
    terminal_by_pb: dict[str, Counter] = defaultdict(Counter)
    judgment_take = 0
    judgment_abstain = 0
    abstain_reasons: Counter = Counter()
    abstain_by_pb: dict[str, Counter] = defaultdict(Counter)
    exemplars: dict[str, list] = defaultdict(list)
    orders_by_pb: Counter = Counter()
    fires_while_holding = 0
    fires_with_pending = 0
    any_order_fires = 0
    for slot in slots:
        if slot["holding_before"]:
            fires_while_holding += 1
        if slot["pending_before"]:
            fires_with_pending += 1
        pb = slot["playbook"]
        sid = slot["setup_id"]
        routing = slot["routing"] or {}
        entry = None
        for res in routing.values():
            if sid and res.get("setup_id") == sid:
                entry = res
                break
        if entry is None and pb in routing:
            entry = routing[pb]
        # Judgment records inside this fire's journal window.
        jb, ja = slot["journal_before"], slot["journal_after"]
        window = records[jb:ja] if ja is not None else []
        fire_judgments = []
        for r in window:
            if r.get("type") != "judgment":
                continue
            j = r.get("judgment") or {}
            dec = str(j.get("decision") or "")
            fire_judgments.append((str(r.get("playbook") or ""),
                                   dec, str(j.get("reason") or "")))
        for _jpb, dec, reason in fire_judgments:
            if dec == "take":
                judgment_take += 1
            elif dec == "abstain":
                judgment_abstain += 1
                abstain_reasons[_abstain_bucket(reason)] += 1
                abstain_by_pb[pb][_abstain_bucket(reason)] += 1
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
            any_order_fires += 1
        if len(exemplars[str(key)]) < 3:
            exemplars[str(key)].append({
                "playbook": pb, "setup_id": sid,
                "tick_time": slot["tick_time"],
                "holding_before": slot["holding_before"],
                "pending_before": slot["pending_before"],
                "judgments": fire_judgments,
                "routing_status":
                    (entry or {}).get("status") if entry else None,
                "exception": slot["exception"],
            })

    fills: Counter = Counter()
    closes: Counter = Counter()
    for r in records:
        if r.get("type") == "open":
            _pb = str(r.get("playbook") or "")
            if _pb in ALL_PLAYBOOKS:
                fills[_pb] += 1
        elif r.get("type") == "close":
            _aid = str(r.get("alert_id", ""))
            if _aid.startswith("MT5-"):
                _pb = _aid.split("-")[1]
                if _pb in ALL_PLAYBOOKS:
                    closes[_pb] += 1
    orders_exec: Counter = Counter()
    for o in runner.executor.orders:
        _pb = str(o.get("alert_id", "")).split("-")[1] \
            if str(o.get("alert_id", "")).startswith("MT5-") else "?"
        if _pb in TRIGGER_PATH_SET:
            orders_exec[_pb] += 1

    print(f"\nDone: {h1_closes} H1 closes in "
          f"{time.time() - t0:.0f}s; data ends {end}")
    print(f"fires: {len(slots)} (store "
          f"{sum(store_fires.values())}, hierarchy "
          f"{hierarchy_fires}); fires while holding: "
          f"{fires_while_holding}; with pending: "
          f"{fires_with_pending}")
    print(f"fires producing an order for the firing setup: "
          f"{any_order_fires}")
    print("\nTerminal verdicts for the FIRING setup "
          "(result, reason_code, order_result):")
    for (res, code, ores), n in terminal_counts.most_common():
        print(f"  {n:4d}  {res} / {code or '-'} / {ores}")
    print(f"\nJudgment: take {judgment_take}, "
          f"abstain {judgment_abstain}")
    for b, n in abstain_reasons.most_common():
        print(f"  abstain {b}: {n}")
    print("\nPer firing playbook (fires / own-terminal / orders / "
          "fills):")
    for name in ALL_PLAYBOOKS:
        if store_fires[name] or orders_exec[name] or fills[name]:
            own = sum(n for (res, _c, _o), n
                      in terminal_by_pb[name].items()
                      if res not in ("unbound",))
            print(f"  {name:38s} {store_fires[name]:4d} "
                  f"{own:4d} {orders_by_pb[name]:4d} "
                  f"{fills[name]:4d}  "
                  f"{dict(terminal_by_pb[name])}")

    out = {
        "window": {"start": str(start), "end": str(end),
                   "days": args.days, "h1_closes": h1_closes},
        "fires_total": len(slots),
        "store_fires_total": sum(store_fires.values()),
        "hierarchy_fires": hierarchy_fires,
        "fires_while_holding": fires_while_holding,
        "fires_with_pending": fires_with_pending,
        "fires_producing_order_for_firing_setup": any_order_fires,
        "store_fires_by_playbook": dict(store_fires),
        "terminal_counts": {f"{r}|{c}|{o}": n for
                            (r, c, o), n in terminal_counts.items()},
        "terminal_by_playbook": {
            pb: {f"{r}|{c}|{o}": n for (r, c, o), n
                 in cnt.items()}
            for pb, cnt in terminal_by_pb.items() if cnt},
        "judgment_take": judgment_take,
        "judgment_abstain": judgment_abstain,
        "abstain_reasons": dict(abstain_reasons),
        "abstain_by_playbook": {pb: dict(cnt) for pb, cnt
                                in abstain_by_pb.items() if cnt},
        "orders_by_playbook": {k: v for k, v in
                               orders_by_pb.items() if v},
        "orders_executor_by_playbook": {
            k: v for k, v in orders_exec.items() if v},
        "fills_by_playbook": {k: v for k, v in fills.items()
                              if v},
        "closes_by_playbook": {k: v for k, v in closes.items()
                               if v},
        "alerts_sent": len(sent_alerts),
        "fills_total": sum(fills.values()),
        "closes_total": sum(closes.values()),
        "broker_fills": len(lc_filled),
        "broker_closes": len(lc_closed),
        "lifecycle_stats": dict(lc_stats),
        "exemplars": {k: v for k, v in exemplars.items()},
    }
    # Counts policy: count maps unstamped per-row; the
    # document, exemplar rows and alert rows stamp the
    # registered journal/engine basis. Stamp refusal is
    # a named rc, not a traceback.
    try:
        # Counts policy uniform: document basis + line
        # only; extracted count/alert/exemplar rows are
        # basis-inapplicable, never trade-dressed.
        out["exemplars"] = {
            k: [{**r, "row_basis_applies": False}
                for r in v]
            for k, v in out["exemplars"].items()}
        out = _reg_basis.stamp_result_basis(
            "refusal_split_replay.py", out)
        sent_alerts = [{**a, "row_basis_applies": False}
                       for a in sent_alerts]
    except ValueError as exc:
        print(f"basis stamp refused: {exc}",
              file=sys.stderr)
        return 2
    print(_reg_basis.basis_line(
        "refusal_split_replay.py", label="counts_alerts"))
    print("\nCOUNTS:")
    print(json.dumps({k: v for k, v in out.items()
                      if k != "exemplars"}, indent=2, allow_nan=False))
    fout = tmp / "refusal_split_counts.json"
    if fout.is_symlink() or (fout.exists() and (not fout.is_file()
            or fout.stat().st_nlink > 1)):
        raise SystemExit(f"refusing symlinked report path: {fout}")
    fout.write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    print(f"wrote {fout}")
    # Alert discipline (slice 6): every alert the engine sent,
    # in order — the prove step cross-checks them against the
    # journal's takes (one alert per take, naming TAKE; none
    # for an abstain / refusal).
    afout = tmp / "alerts.json"
    if afout.is_symlink() or (afout.exists() and (not afout.is_file()
            or afout.stat().st_nlink > 1)):
        raise SystemExit(f"refusing symlinked report path: {afout}")
    afout.write_text(json.dumps(sent_alerts, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    print(f"wrote {afout} ({len(sent_alerts)} alerts)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
