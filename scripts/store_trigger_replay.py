"""Store-trigger replay (origination proof, 2026-11-28).

Drives the PRODUCTION tick path (``_on_tick`` handler ->
``_refresh_bars`` phase 3 -> ``_evaluate_store_setup_triggers``)
over real OANDA bars with a fake feed, and counts, per playbook,
store-setup fires -> seam bindings -> orders -> fills, from the
journal.

Unlike the funnel probe (which BYPASSES the trigger machine and
calls ``_run_signal_path`` directly on H1 closes in armed zones),
this replay proves the trigger machine itself: a store setup fires
ONLY when its own entry-clock bar touches its zone AND the POI
confirmation family confirms — with NO hierarchy pending involved.
A store fire is counted from the journal's "store trigger fired"
note and its ``trigger_event`` record (``reason_code`` is
``store:<playbook>``); its seam outcome is correlated to the
``trigger_binding`` record that follows it (the firing setup's own
``setup_id`` must be among the bound instances).

Acceptance (FAMILY_ORIGINATION_PLAN.md §5): family setups fire on
their own triggers AND reach the seam under their own routes.
auction_lvn_traversal and trend_momentum_acceleration — the two
with proven bind->seam paths — must each fire on their own trigger
in the window.  trend_momentum_acceleration arms ~1x/3 weeks, so
a 7-day window may not contain one: run a longer window (or an
earlier week) until it does, and say which window proved it.

Design (restart survival): the default window is 7 days (~20 min
at probe speed) — a full 30-day run takes ~3h and the box restarts
roughly every 2h.  Progress prints every 100 H1 closes and the
journal is append-only in the tmp dir, so a killed run's partial
journal is still countable (see partial_funnel.py's approach).

Data: the repo's OANDA XAUUSD H1/M15/M5 CSVs (freshest real bars
on disk; they end 2026-10-12).  Window: the last N days of H1
closes, with a 400-bar warmup before them.  No MT5 connection, no
live trading, demo-only (fake executor; orders never leave the
process).  Same honest limits as the funnel probe: the lifecycle
resolves on M15 bars and the wall-clock cooldowns/caps run on wall
time, not replay time.

Usage (from the repo root):
    python scripts/store_trigger_replay.py [--days N]
        [--tmpdir DIR] [--start YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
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
    _clean_state,
    _FakeExecutor,
    _load,
    _resample,
)
from replay_checkpoint import prepare_tmpdir

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.live.hierarchy import TF_MINUTES, TimeframeStack

# The two acceptance playbooks (plan §5): proven bind->seam paths,
# so a fire from each proves the wiring end to end.
ACCEPTANCE = ("auction_lvn_traversal", "trend_momentum_acceleration")



from math import isfinite as _isfinite



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying subclasses are dropped and counted,
    never coerced into expectancy or PF; None (invalid/timeout
    simulate) is censored, counted, never silently vanished
    from the denominator story.  |R|>1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c)."""
    if type(x).__module__ not in ("builtins", "numpy") \
            or type(x).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d).__module__ in ("builtins", "numpy") and type(d).__name__ in ("int", "int64", "int32")) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i).__module__ in ("builtins", "numpy") and type(i).__name__ in ("int", "int64", "int32"))
            and 0 <= int(i) < n)

class _ReplayFeed:
    """Serves the CSV bars to the runner's refresh, as MT5 would.

    ``fetch_new_all(cursors, tfs)`` returns, per TF, the bars with
    index > cursor that had CLOSED by the current tick time
    (``self.now`` — set by the harness before each tick).  A bar
    with open O closes at O + TF_MINUTES[tf]; it is closed by now
    iff O + TF_MINUTES[tf] <= now.  Bars that have not closed yet
    are NEVER served — the closed frame must hold closed bars
    only (the live invariant).
    """

    def __init__(self, frames):
        self.frames = frames
        self.now = None

    def account_state(self):
        return {"equity": 10000.0, "balance": 10000.0,
                "free_margin": 10000.0}

    def order_margin(self, *, volume, price, direction):
        if (_fin(volume) is None or not float(volume) > 0
                or _fin(price) is None or not float(price) > 0
                or not _dir_ok(direction)):
            return float("inf")
        return float(volume) * 100.0 * float(price) / 500.0

    def fetch_new_all(self, cursors, tfs=None):
        out = {}
        for tf, cursor in cursors.items():
            if tfs is not None and tf not in tfs:
                continue
            df = self.frames.get(tf)
            if df is None or not len(df):
                out[tf] = pd.DataFrame(
                    columns=["open", "high", "low", "close",
                             "volume", "real_volume", "spread"])
                continue
            mins = TF_MINUTES[tf]
            new = df[(df.index > cursor)
                     & (df.index + pd.Timedelta(minutes=mins)
                        <= self.now)]
            out[tf] = new
        return out


def _journal_notes(journal):
    """(text, record) for every journal note record."""
    for r in journal.records():
        if r.get("type") == "note":
            yield str(r.get("text") or r.get("message") or ""), r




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
    if _duplicate_flag(argv, ('--days', '--frame-bars', '--start', '--tmpdir')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("--days", type=_ascii_int, default=7)
    ap.add_argument("--frame-bars", type=_ascii_int, default=400)
    ap.add_argument("--start", default=None,
                    help="window start YYYY-MM-DD (default: the last "
                    "--days of data)")
    ap.add_argument("--tmpdir", default=None,
                    help="replay state dir (default: "
                    "tmp/store_trigger_replay under the repo root); "
                    "pass a separate dir to run a second replay "
                    "beside a running one — the replay wipes its "
                    "state dir at startup, so two runs MUST NOT "
                    "share one.")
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
    end = h1_all.index[-1]
    if args.start:
        start = start_arg
        end = start + pd.Timedelta(days=args.days)
        end = min(end, h1_all.index[-1])
    else:
        start = end - pd.Timedelta(days=args.days)
    fb = args.frame_bars
    # Seed frames: the last --frame-bars bars before the window.
    seed = {}
    for tf, full in (("H1", h1_all), ("H4", h4_all),
                     ("D1", d1_all), ("M15", m15_all),
                     ("M5", m5_all)):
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
          f"H4: {len(seed['H4'])}; D1: {len(seed['D1'])}",
          flush=True)

    tmp = (Path(args.tmpdir) if args.tmpdir else
           REPO_ROOT / "tmp" / "store_trigger_replay")
    try:
        tmp = prepare_tmpdir(tmp)
    except ValueError as exc:
        print(f"error: {exc}", flush=True)
        return 2
    _clean_state(tmp)
    cfg = MT5RunnerConfig(
        journal_path=tmp / "mt5_journal.jsonl",
        risk_state_path=tmp / "mt5_risk.json",
        kill_switch_path=tmp / "mt5_KILL",
        news_pause_enabled=False,
        poll_commands=False,
        hot_scalp_live_enabled=False)
    feed = _ReplayFeed({"H1": h1_all, "H4": h4_all, "D1": d1_all,
                        "M15": m15_all, "M5": m5_all})
    runner = MT5Runner(cfg, feed=feed, executor=_FakeExecutor())
    runner._send_alert = lambda *a, **k: None
    runner._build_chart = lambda *a, **k: (None, None)
    # Journal-only / external surfaces: stubbed in the harness
    # (they are never in the order path).
    runner._maybe_forecast_alert = lambda: None
    runner._judgment_audit_cycle = lambda: None
    runner._forecast_calibration_cycle = lambda: None
    runner._stack = TimeframeStack.from_frames(seed)
    for tf, frame in runner._stack.frames.items():
        runner._last_processed[tf] = (
            frame.index[-1] + pd.Timedelta(minutes=TF_MINUTES[tf]))
    runner._refresh_live_setup()

    armed: dict[str, set] = defaultdict(set)
    lc_stats: Counter = Counter()
    lc_filled: list = []
    lc_closed: list = []
    h1_closes = 0
    t0 = time.time()
    # Mirror the production stats dict (mt5_runner._on_tick's
    # caller) exactly: the tick path increments keys like
    # "tick_actions" only when a position is open, so a minimal
    # dict runs fine until the first fill and then KeyErrors.
    stats: dict = {"ticks": 0, "bars": 0, "signals": 0,
                   "executed": 0, "gated": 0,
                   "hierarchy_blocked": 0, "tick_actions": 0,
                   "reconciled_closed": 0, "triggers": 0,
                   "invalidated": 0, "pending": 0,
                   "pending_filled": 0, "pending_cancelled": 0,
                   "qm_d1_signals": 0, "qm_m5_signals": 0}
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
        # Production tick path: manage -> refresh (scans arm
        # setups; phase 3 fires store triggers) -> evaluate.
        handle(tick)
        # Broker + reconcile on the replayed bar (probe order:
        # manage on the close first, then the broker on the bar
        # range, then reconcile records what the broker did).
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
                  f"{stats.get('triggers', 0)} triggers, "
                  f"{time.time() - t0:.0f}s elapsed", flush=True)

    runner._book_cycle(["H1"], str(steps.index[-1]))

    # --- counts from the journal (the runner's own records) ---
    records = runner.journal.records()
    store_fires: Counter = Counter()
    store_fire_setups: dict[str, list] = defaultdict(list)
    hierarchy_fires = 0
    for r in records:
        if r.get("kind") != "trigger_event":
            continue
        if r.get("trigger_stage") != "fired":
            continue
        rc = str(r.get("reason_code") or "")
        if rc.startswith("store:"):
            pb = rc[len("store:"):]
            store_fires[pb] += 1
            reason = str(r.get("reason") or "")
            # "... — <playbook> setup <setup_id> (...)".  The
            # setup_id itself contains a space (its timestamp),
            # so it is everything up to the last " (" — a split
            # on the first space truncates it and the binding
            # correlation below would never match.
            if " setup " in reason:
                store_fire_setups[pb].append(
                    reason.split(" setup ", 1)[1].rsplit(" (", 1)[0])
        else:
            hierarchy_fires += 1
    # Each store fire's seam outcome: the next trigger_binding
    # record after it — the firing setup's own setup_id must be
    # among the bound instances for the fire to have reached the
    # seam under its own route.
    bound_own = 0
    bound_other = 0
    unbound = 0
    fire_idx = [i for i, r in enumerate(records)
                if r.get("kind") == "trigger_event"
                and r.get("trigger_stage") == "fired"
                and str(r.get("reason_code") or "")
                .startswith("store:")]
    for i in fire_idx:
        reason = str(records[i].get("reason") or "")
        sid = (reason.split(" setup ", 1)[1].rsplit(" (", 1)[0]
               if " setup " in reason else "")
        bound_ids = set()
        for r in records[i + 1:]:
            if r.get("kind") == "trigger_binding":
                binding = (r.get("evidence") or {}).get("binding") \
                    or {}
                bound_ids = {str(c.get("setup_id"))
                             for c in binding.get("bound", []) or []}
                break
            if r.get("kind") == "trigger_event" \
                    and r.get("trigger_stage") == "fired":
                break
        if sid and sid in bound_ids:
            bound_own += 1
        elif bound_ids:
            bound_other += 1
        else:
            unbound += 1
    # Orders / fills / closes per playbook (probe's counting).
    orders: Counter = Counter()
    for o in runner.executor.orders:
        pb = str(o.get("alert_id", "")).split("-")[1] \
            if str(o.get("alert_id", "")).startswith("MT5-") else "?"
        if pb in TRIGGER_PATH_SET:
            orders[pb] += 1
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

    print(f"\nDone: {h1_closes} H1 closes in "
          f"{time.time() - t0:.0f}s; data ends {end}")
    print(f"store fires: {sum(store_fires.values())} "
          f"(hierarchy fires: {hierarchy_fires}); "
          f"store fires binding their OWN setup: {bound_own}; "
          f"binding another setup: {bound_other}; "
          f"unbound: {unbound}")
    rows = []
    for name in ALL_PLAYBOOKS:
        rows.append({
            "playbook": name,
            "armed": len(armed[name]),
            "store_fires": store_fires[name],
            "orders": orders[name],
            "fills": fills[name],
            "closes": closes[name],
            "row_basis_applies": False,
        })
    print(f"{'playbook':38s} {'armed':>5s} {'store_fires':>11s} "
          f"{'orders':>6s} {'fills':>5s} {'closes':>6s}")
    for r in rows:
        if r["armed"] or r["store_fires"] or r["orders"] \
                or r["fills"]:
            print(f"{r['playbook']:38s} {r['armed']:5d} "
                  f"{r['store_fires']:11d} {r['orders']:6d} "
                  f"{r['fills']:5d} {r['closes']:6d}")
    out = {
        "window": {"start": str(start), "end": str(end),
                   "days": args.days, "h1_closes": h1_closes},
        "store_fires_total": sum(store_fires.values()),
        "hierarchy_fires": hierarchy_fires,
        "store_fires_by_playbook": dict(store_fires),
        "store_fire_setup_ids": {k: v for k, v in
                                 store_fire_setups.items()},
        "store_fires_binding_own_setup": bound_own,
        "store_fires_binding_other_setup": bound_other,
        "store_fires_unbound": unbound,
        "acceptance": {pb: store_fires[pb] for pb in ACCEPTANCE},
        "orders_by_playbook": {k: v for k, v in orders.items()
                               if v},
        "fills_by_playbook": {k: v for k, v in fills.items()
                              if v},
        "closes_by_playbook": {k: v for k, v in closes.items()
                               if v},
        "fills_total": sum(fills.values()),
        "closes_total": sum(closes.values()),
        "broker_fills": len(lc_filled),
        "broker_closes": len(lc_closed),
        "lifecycle_stats": dict(lc_stats),
        "rows": rows,
    }
    try:
        out = _reg_basis.stamp_result_basis(
            "store_trigger_replay.py", out)
    except ValueError as exc:
        print(f"basis stamp refused: {exc}")
        return 2
    print("\nCOUNTS:")
    print(json.dumps({k: v for k, v in out.items()
                      if k != "rows"}, indent=2, allow_nan=False))
    fout = tmp / "store_trigger_counts.json"
    if fout.is_symlink() or (fout.exists() and (not fout.is_file()
            or fout.stat().st_nlink > 1)):
        raise SystemExit(f"refusing symlinked report path: {fout}")
    fout.write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    print(f"wrote {fout}")
    ok = (sum(store_fires.values()) >= 1
          and all(store_fires[pb] >= 1 for pb in ACCEPTANCE)
          and bound_own >= 1)
    print("ACCEPTANCE: "
          + ("PASS — family setups fire on their own triggers "
             "and reach the seam under their own routes"
             if ok else
             "FAIL — see acceptance counts above "
             f"(need >=1 store fire each for {ACCEPTANCE} "
             "and >=1 binding its own setup)"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
