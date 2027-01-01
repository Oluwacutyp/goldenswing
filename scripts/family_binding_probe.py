"""Binding probe (origination §7; coverage derived from the
registry — stale-numbers audit 2026-12-12).

Replays recent real H1/M15/M5 closes through the PRODUCTION
scans + the real trigger-binding path and counts, per playbook:
armed setups, in-direction zone-touch fires, bindings, and the
binding rule that picked each.

What a "fire" is here: an H1 close landing inside an armed
setup's entry zone in the setup's direction — the zone-touch
half of the trigger machine's fire.  The trigger machine's
own POI confirmation is NOT replayed: this probe measures
BINDING given a fire at the touch, not the trigger machine's
fire rate.  The verdict handed to ``_run_signal_path`` is
built from the touching bar + the setup's own geometry
(entry = the close, stop = the setup's invalidation, target
= its first target); the binding selection, the seam, and the
order path are the production code, unmodified.  The roster
close evals run on H1 closes, so roster setups compete for
the one position alongside the families — the binding counts
are measured in the live competition.  The lifecycle is
DRIVEN, not frozen (fill-funnel lane 2026-11-27): every M15
step runs the production tick management + reconcile and
the broker simulation (pendings fill on touch, positions
close on stop/target), so the orders/fills ARE a replay
fill rate — before this, the probe never ran the tick pump,
the first order froze the one-position slot for the rest
of the window, and the probe measured "1 order in 30 days".
Two honest limits stay: the lifecycle resolves on M15 bars
(a wick inside the bar is a touch; the intrabar order of a
stop-vs-target touch in one bar is assumed stop-first) and
the wall-clock cooldowns/caps (entry-gate cooldown, scalp
holding cap) run on wall time, not replay time.

Coverage: EVERY registered playbook, derived from
playbook_registry (never hand-counted — a hand count is how
this probe silently missed the desk natives and the
registered earners).  The trigger-path specs (H1 roster +
range + vol + trend + auction + reversion + session
families) go through the fire / binding loop below.  The
native specs run their own routes on their own clocks
through the runner's own _run_* entry points (qm_m5 on M5
closes, qm_d1 on D1 closes, the M15 desk natives and
earners on M15 closes, double_top on H1 closes) — their
orders are counted from the executor, not the fire loop.
The two connected paths cannot be replayed from these bars
and are reported as such, not faked: hot_scalp needs M1 closes (no M1 CSV on
disk — its live path is proven by tests/test_hot_scalp_*.py
and tests/test_completion02_connections.py) and
arrival_zone is the resting-limit path (its live path is
proven by the arrival-zone tests in
tests/test_completion02_connections.py).  The 26 Nov Hot
Scalp acceptance case is NOT in this probe: the OANDA CSVs
end 2026-10-12 — it is pinned in
tests/test_judgment_core.py::test_26_nov_pullback_sell_reads_buy.

Data: the repo's OANDA XAUUSD H1/M15/M5 CSVs (freshest real
bars on disk; the H1/M15 files end 2026-10-12, M5 starts
2026-04-01).  Window: the last 30 days of H1 closes, with
a 400-bar warmup before them.  No MT5 connection, no live
trading, demo-only (fake executor; orders never leave the
process).

Usage (from the repo root):
    python scripts/family_binding_probe.py [--days N]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.playbook_registry import (
    AUCTION_SPECS,
    NATIVE_SPECS,
    REVERSION_SPECS,
    ROSTER_SPECS,
    SESSION_SPECS,
    TREND_SPECS,
    VOL_SPECS,
    order_route_for,
)
from goldenswing.execution.risk import gold_spec
from goldenswing.live.hierarchy import TimeframeStack

# The trigger-path playbooks: every spec whose trigger is a
# same-direction fire on its own clock, routed through the
# shared signal path.  ROSTER_SPECS is the H1 roster + the
# range specs (which ride the H1 roster's scan cadence) — the
# range specs are NOT added twice.  Counts are derived from
# the registry partitions, never written here.
TRIGGER_PATH = ([s.name for s in ROSTER_SPECS]
                + [s.name for s in VOL_SPECS]
                + [s.name for s in TREND_SPECS]
                + [s.name for s in AUCTION_SPECS]
                + [s.name for s in REVERSION_SPECS]
                + [s.name for s in SESSION_SPECS])
TRIGGER_PATH_SET = set(TRIGGER_PATH)
ROUTE_OF = {s.name: s.route for s in (
    list(ROSTER_SPECS) + list(VOL_SPECS)
    + list(TREND_SPECS) + list(AUCTION_SPECS)
    + list(REVERSION_SPECS) + list(SESSION_SPECS))}
# Natives on their own routes (own clocks, own _run_ methods),
# derived from the registry partition.
NATIVES = tuple(s.name for s in NATIVE_SPECS)
# The two playbooks no real-bars replay on disk can drive.
NOT_REPLAYABLE = {
    "hot_scalp": "needs M1 closes (no M1 CSV on disk)",
    "arrival_zone": "resting-limit path (no resting trigger in replay)",
}
ALL_PLAYBOOKS = TRIGGER_PATH + list(NATIVES) + list(NOT_REPLAYABLE)
# Back-compat names for the old family-only probe.
FAMILY = TRIGGER_PATH
FAMILY_SET = TRIGGER_PATH_SET
FAMILY_OF = ROUTE_OF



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

    bool/str/NaN/inf/lying-subclass are dropped and counted,
    never coerced into expectancy or PF; None is censored,
    counted, never silently vanished.  |R| > 1e6 is corrupt.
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
    """Finite float or None; exact stored types only
    (scripts7a: float() read a lying subclass/__float__/
    Decimal claim as the measurement, and float(10**400)
    crashed with OverflowError)."""
    if type(x) is float:
        v = x
    elif type(x) is int:
        if abs(x) > 10 ** 18:
            return None
        v = float(x)
    elif (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32")):
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d).__module__ == "numpy"
            and type(d).__name__ in ("int64", "int32")
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif (type(i).__module__ == "numpy"
            and type(i).__name__ in ("int64", "int32")):
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n

class _FakeExecutor:
    """A broker simulator (fill-funnel lane 2026-11-27).

    The old fake filled EVERY order the instant it was placed —
    market and pending alike — and never resolved anything
    after, so the first order froze the one-position slot for
    the rest of the replay and the probe measured "1 order in
    30 days".  This one models the broker: market orders fill
    at once; pending LIMIT/STOP orders REST until a replayed
    bar touches their level; positions close when a bar
    touches their stop or target (stop first when both touch
    — the intrabar order is unknown, so the loss is assumed,
    never the win).  The probe drives it once per M15 step
    via broker_step(); the engine's own _manage_tick /
    _reconcile then record the fills and closes.
    """

    def __init__(self):
        self.orders = []
        self._ticket = 9000
        self._positions = []
        self._pending = {}
        self._closed = {}

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        pend = list(self._pending.values())
        if symbol is None:
            return pend
        return [p for p in pend if p.symbol == symbol]

    def closing_deal(self, ticket):
        return self._closed.get(ticket)

    def place_order(self, request):
        from goldenswing.execution.executor import OrderResult, PendingOrder, Position
        price = request.entry_ref or request.order_price
        bad = (
            _fin(request.volume) is None or not float(request.volume) > 0
            or request.order_kind not in ("market", "limit", "stop")
            or not _dir_ok(request.direction)
            or _fin(price) is None or not float(price) > 0
            or (request.stop_loss is not None
                and (_fin(request.stop_loss) is None
                     or not float(request.stop_loss) > 0))
            or (request.take_profit is not None
                and (_fin(request.take_profit) is None
                     or not float(request.take_profit) > 0))
            or any(_fin(t) is None for t in (request.targets or [])))
        if bad:
            return OrderResult(False, message="degenerate order refused")
        self._ticket += 1
        ticket = self._ticket
        self.orders.append({
            "ticket": ticket,
            "volume": request.volume,
            "kind": request.order_kind,
            "alert_id": request.alert_id,
            "targets": list(request.targets or [])})
        if request.order_kind == "market":
            self._positions.append(Position(
                ticket=ticket, symbol=request.symbol,
                direction=request.direction, volume=request.volume,
                entry_price=request.entry_ref or request.order_price,
                sl=request.stop_loss, tp=request.take_profit,
                magic=request.magic, alert_id=request.alert_id))
        else:
            # A pending order RESTS — it is not a position until
            # the market touches its level (broker_step).
            self._pending[ticket] = PendingOrder(
                ticket=ticket, symbol=request.symbol,
                kind=request.order_kind,
                direction=request.direction,
                price=float(request.order_price),
                volume=request.volume,
                sl=request.stop_loss, tp=request.take_profit,
                magic=request.magic, alert_id=request.alert_id)
        return OrderResult(True, ticket=ticket,
                           price=request.entry_ref
                           or request.order_price,
                           volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        from goldenswing.execution.executor import OrderResult
        if (_fin(sl) is None or not float(sl) > 0
                or (tp is not None
                    and (_fin(tp) is None or not float(tp) > 0))):
            return OrderResult(False, ticket=ticket,
                               message="degenerate sl/tp refused")
        for p in self._positions:
            if p.ticket == ticket:
                p.sl = sl
                if tp is not None:
                    p.tp = tp
                return OrderResult(True, ticket=ticket)
        pend = self._pending.get(ticket)
        if pend is not None:
            pend.sl = sl
            if tp is not None:
                pend.tp = tp
            return OrderResult(True, ticket=ticket)
        return OrderResult(False, ticket=ticket,
                           message="unknown ticket")

    def cancel_pending(self, ticket):
        from goldenswing.execution.executor import OrderResult
        if self._pending.pop(ticket, None) is None:
            return OrderResult(False, ticket=ticket,
                               message="unknown ticket")
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        from goldenswing.execution.executor import OrderResult
        if volume is not None and (_fin(volume) is None
                                   or not float(volume) > 0):
            return OrderResult(False, ticket=ticket,
                               message="degenerate close volume refused")
        for p in list(self._positions):
            if p.ticket != ticket:
                continue
            if volume is None or float(volume) >= float(p.volume):
                self._positions.remove(p)
            else:
                p.volume = float(p.volume) - float(volume)
            return OrderResult(True, ticket=ticket)
        return OrderResult(False, ticket=ticket,
                           message="unknown ticket")

    def broker_step(self, high, low):
        """One replayed bar through the broker: fill touched
        pendings, close SL/TP-touched positions.  Returns
        (filled, closed): filled = [(ticket, kind, price)],
        closed = [(ticket, price, reason)]."""
        from goldenswing.execution.executor import Position
        if (_fin(high) is None or _fin(low) is None
                or float(high) < float(low)):
            return [], []
        high, low = float(high), float(low)
        filled = []
        for ticket, pend in list(self._pending.items()):
            touched = (
                (pend.direction > 0 and pend.kind == "limit"
                 and low <= pend.price)
                or (pend.direction > 0 and pend.kind == "stop"
                    and high >= pend.price)
                or (pend.direction < 0 and pend.kind == "limit"
                    and high >= pend.price)
                or (pend.direction < 0 and pend.kind == "stop"
                    and low <= pend.price))
            if not touched:
                continue
            del self._pending[ticket]
            self._positions.append(Position(
                ticket=ticket, symbol=pend.symbol,
                direction=pend.direction, volume=pend.volume,
                entry_price=float(pend.price),
                sl=pend.sl, tp=pend.tp,
                magic=pend.magic, alert_id=pend.alert_id))
            filled.append((ticket, pend.kind, float(pend.price)))
        closed = []
        for p in list(self._positions):
            sl_hit = (p.sl is not None and (
                (p.direction > 0 and low <= float(p.sl))
                or (p.direction < 0 and high >= float(p.sl))))
            tp_hit = (p.tp is not None and (
                (p.direction > 0 and high >= float(p.tp))
                or (p.direction < 0 and low <= float(p.tp))))
            if sl_hit:
                self._positions.remove(p)
                self._closed[p.ticket] = {
                    "price": float(p.sl), "profit": 0.0,
                    "reason": "stop", "time": None}
                closed.append((p.ticket, float(p.sl), "stop"))
            elif tp_hit:
                self._positions.remove(p)
                self._closed[p.ticket] = {
                    "price": float(p.tp), "profit": 0.0,
                    "reason": "target", "time": None}
                closed.append((p.ticket, float(p.tp), "target"))
        return filled, closed


def _feed():
    return SimpleNamespace(
        account_state=lambda: {"equity": 10000.0,
                               "balance": 10000.0,
                               "free_margin": 10000.0},
        order_margin=_order_margin)


def _order_margin(*, volume, price, direction):
    """Margin, or inf (unaffordable) for degenerate inputs --
    never negative/NaN margin that reads as free."""
    volume, price = _fin(volume), _fin(price)
    if (volume is None or not volume > 0
            or price is None or not price > 0
            or not _dir_ok(direction)):
        return float("inf")
    return volume * 100.0 * price / 500.0


def _load(path: str) -> pd.DataFrame:
    """Feed CSV, validated (scripts7a): a symlinked/FIFO feed,
    duplicate/unsorted stamps (sort_index silently hid them),
    non-finite or impossible OHLC and negative volume are not
    bars to replay a verdict from."""
    import stat as _stat
    src = REPO_ROOT / "data" / path
    if src.is_symlink() or not _stat.S_ISREG(
            src.lstat().st_mode):
        raise ValueError(f"{path}: not a regular feed file")
    df = pd.read_csv(src)
    # scripts9b: duplicate header mangled to close.1 — exact
    # columns only, no impostor/twin/secret extra.
    if list(df.columns) != ["ts", "open", "high", "low",
                            "close", "volume"]:
        raise ValueError(f"{path}: missing/duplicate/extra columns")
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df = df.set_index("ts")
    if (not len(df) or df.index.has_duplicates
            or not df.index.is_monotonic_increasing
            or df.index.isna().any()):
        raise ValueError(f"{path}: duplicate/unsorted stamps")
    cols = df[["open", "high", "low", "close", "volume"]]
    vals = cols.to_numpy(dtype=float)
    if (not np.isfinite(vals).all()
            or (vals[:, :4] < 50).any()
            or (vals[:, :4] > 20000).any()
            or (vals[:, 4] < 0).any()
            or (vals[:, 1] < vals[:, [0, 2, 3]].max(axis=1)).any()
            or (vals[:, 2] > vals[:, [0, 1, 3]].min(axis=1)).any()):
        raise ValueError(f"{path}: impossible OHLCV")
    # scripts9b: spacing/forming from the claimed filename TF.
    _tf_min = next((m for tok, m in (("_M5_", 5), ("_M15_", 15),
                                     ("_H1_", 60), ("_H4_", 240))
                    if tok in path), None)
    if _tf_min is None:
        return cols  # generic seam name; main feeds claim a TF
    _steps = sorted(
        v / 60.0 for v in df.index.to_series().diff(
        ).dt.total_seconds().dropna())
    if len(_steps) >= 19 and (_steps[0] < _tf_min or (
            _steps[len(_steps) // 2] if len(_steps) % 2 else
            (_steps[len(_steps) // 2 - 1]
             + _steps[len(_steps) // 2]) / 2) != _tf_min):
        raise ValueError(f"{path}: wrong-spacing bars")
    if df.index.max() + pd.Timedelta(minutes=_tf_min) \
            > pd.Timestamp.now(tz="UTC"):
        raise ValueError(f"{path}: forming/future last bar")
    return cols


def _closed_bars(df, decision, fb, minutes):
    """Last fb bars CLOSED by decision (scripts7a): the stack
    held the forming H4/D1 bar — its final close is future
    data at every M15 step inside it."""
    n = int(df.index.searchsorted(
        decision - pd.Timedelta(minutes=minutes), side="right"))
    return df.iloc[max(0, n - fb):n]


def _resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule, label="left",
                       closed="left").agg({
                           "open": "first", "high": "max",
                           "low": "min", "close": "last",
                           "volume": "sum"}).dropna()


def _situation():
    """Kept for reference only: the probe does NOT stub the
    situation — it drives the production situation refresh
    (``_refresh_situation``) so the detectors read the real
    per-TF states (structure_phase, volatility, pair kinds)
    computed from the replayed frames.  A fixed neutral stub
    would suppress detections whose definition IS the
    situation (trend needs a trend phase, reversion a regime
    read).  The only stubbed context is ``_live_setup``'s bias
    (recorded as context evidence, never consulted as
    permission)."""


def _clean_state(tmp: Path) -> None:
    """Delete the runner's persisted state files (see main).

    Same guard as replay_checkpoint.wipe_tmpdir: a symlinked,
    protected or unmarked dir raises ValueError, nothing deleted.
    """
    import shutil

    from replay_checkpoint import _wipe_refusal

    refusal = _wipe_refusal(tmp)
    if refusal:
        raise ValueError(refusal)
    tmp = Path(tmp).resolve()

    for name in (
            "setup_lifecycle.json", "candidate_instances.json",
            "scenario_book.json", "judgment_audit_state.json",
            "judgment_thesis_state.json", "situations.jsonl",
            "situation_latest.json", "mt5_journal.jsonl",
            "mt5_risk.json", "hot_scalp_setups.db", "zones.db"):
        try:
            (tmp / name).unlink(missing_ok=True)
        except OSError:
            pass
    for name in ("deterministic", "mt5_charts"):
        sub = tmp / name
        if sub.is_symlink():
            sub.unlink()
            continue
        try:
            shutil.rmtree(sub, ignore_errors=True)
        except OSError:
            pass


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
    ap.add_argument("--tmpdir", action=_OnceAction, default=None,
                    help="probe state dir (default: "
                    "tmp/family_binding_probe under the repo root); "
                    "pass a separate dir to run a second replay "
                    "beside a running one — the probe wipes its "
                    "state dir at startup, so two runs MUST NOT "
                    "share one.")
    args = ap.parse_args(_argv_guard(ap, argv))
    if args.tmpdir is not None and not args.tmpdir.strip():
        # Blank --tmpdir silently wiped the DEFAULT state dir.
        print("error: --tmpdir must not be blank", flush=True)
        return 2
    if args.days <= 0 or args.days > 3660 \
            or args.frame_bars < 200 or args.frame_bars > 20000:
        print("error: --days in (0, 3660] and --frame-bars "
              "in [200, 20000] "
              "(EMA200 warmup floor); refusing before any wipe",
              flush=True)
        return 2
    from replay_checkpoint import prepare_tmpdir

    h1_all = _load("OANDA_XAU_USD_H1_20241001_20261012.csv")
    m15_all = _load("OANDA_XAU_USD_M15_20241001_20261012.csv")
    m5_all = _load("OANDA_XAU_USD_M5_20260401_20261012.csv")
    h4_all = _resample(h1_all, "4h")
    d1_all = _resample(h1_all, "1d")
    end = h1_all.index[-1]
    start = end - pd.Timedelta(days=args.days)
    warm = pd.Timedelta(hours=args.frame_bars)
    h1 = h1_all.loc[start - warm:end]
    m15 = m15_all.loc[start - warm:end]
    m5 = m5_all.loc[start - warm:end]
    h4 = h4_all.loc[start - warm:end]
    d1 = d1_all.loc[start - warm:end]
    # Replay steps: the M15 closes inside the window.
    steps = m15.loc[start:end]
    if (not len(steps) or not len(h1) or not len(m15)
            or not len(m5) or not len(h4) or not len(d1)):
        print("error: empty seed frame or step window; refusing "
              "before any wipe", flush=True)
        return 2
    print(f"H1 bars: {len(h1)} (window {start} .. {end}); "
          f"M15 steps: {len(steps)}; M5 bars: {len(m5)}; "
          f"H4: {len(h4)}; D1: {len(d1)}",
          flush=True)

    tmp = (Path(args.tmpdir) if args.tmpdir else
           REPO_ROOT / "tmp" / "family_binding_probe")
    try:
        tmp = prepare_tmpdir(tmp)
    except ValueError as exc:
        print(f"error: {exc}", flush=True)
        return 2
    # Fresh replay every run: the runner restores its persistent
    # state from this dir (setup lifecycle, scenario book,
    # judgment audit/thesis, situations, risk, hot-scalp store,
    # zones) — a second run over the same bars would re-detect
    # the same setup IDs and dedupe them as already-known, so
    # arming collapses (rework 2026-11-27: a reused dir armed
    # 2 setups by close 100 where a fresh dir armed 53).  The
    # output (binding_counts.json) is written at the end and is
    # not among the deleted files.
    _clean_state(tmp)
    cfg = MT5RunnerConfig(
        journal_path=tmp / "mt5_journal.jsonl",
        risk_state_path=tmp / "mt5_risk.json",
        kill_switch_path=tmp / "mt5_KILL",
        news_pause_enabled=False)
    runner = MT5Runner(cfg, feed=_feed(),
                       executor=_FakeExecutor())
    runner._send_alert = lambda *a, **k: None
    runner._build_chart = lambda *a, **k: (None, None)
    runner._live_setup = {"bias_d1": 0, "bias_h4": 0,
                          "regime": "range",
                          "h4_context": "probe (neutral bias)",
                          "size_mult": 1.0}
    # The situation keeper is deliberately NOT stubbed: the
    # first _refresh_situation call builds the real one and it
    # computes per-TF states from the replayed frames.

    armed: dict[str, set] = defaultdict(set)
    fires: Counter = Counter()
    binds: Counter = Counter()
    rules: dict[str, Counter] = defaultdict(Counter)
    orders: Counter = Counter()
    native_orders: Counter = Counter()
    stages: dict[str, Counter] = defaultdict(Counter)
    # FULL FUNNEL (fill-funnel lane 2026-11-27): every refusal
    # counted at the step where it happens, so the funnel
    # armed -> fires -> binds -> orders submitted -> filled is
    # accounted, not asserted.  Merged from the per-fire stats
    # dicts (the signal path's own counters) + the lifecycle
    # terminals + the journal's judgment-abstain reasons.
    funnel: Counter = Counter()
    abstain_reasons: Counter = Counter()
    terminal_outcomes: Counter = Counter()
    first_order: dict = {}
    # Lifecycle accumulators (fill-funnel lane 2026-11-27):
    # the per-step _manage_tick / _reconcile counters, and the
    # broker's own fill/close log.  Kept separate from the
    # fire-loop stats — the lifecycle runs on every M15 step,
    # the fire loop only on H1 closes with a touch.
    lc_stats: Counter = Counter()
    lc_filled: list = []
    lc_closed: list = []
    h1_closes = 0
    t0 = time.time()

    fb = args.frame_bars

    def _count_orders(before: int, counter: Counter) -> None:
        for o in runner.executor.orders[before:]:
            pb = str(o.get("alert_id", "")).split("-")[1] \
                if str(o.get("alert_id", "")).startswith("MT5-") \
                else "?"
            if pb in TRIGGER_PATH_SET or pb in NATIVES:
                counter[pb] += 1

    for i, ts in enumerate(steps.index):
        # Decision instant is the M15 bar's CLOSE; every frame
        # ends at its last bar closed by then (scripts7a: the
        # forming H4/D1 bar leaked its final close).
        decision = ts + pd.Timedelta(minutes=15)
        m15_frame = _closed_bars(m15, decision, fb, 15)
        m5_frame = _closed_bars(m5, decision, fb, 5)
        d1_frame = _closed_bars(d1, decision, fb, 1440)
        runner._stack = TimeframeStack.from_frames({
            "H1": _closed_bars(h1, decision, fb, 60),
            "H4": _closed_bars(h4, decision, fb, 240),
            "D1": d1_frame,
            "M15": m15_frame,
            "M5": m5_frame})
        tick = {"mid": float(m15_frame["close"].iloc[-1]),
                "bid": float(m15_frame["close"].iloc[-1]) - 0.1,
                "ask": float(m15_frame["close"].iloc[-1]) + 0.1,
                "spread": 0.2, "time": ts}
        runner._last_tick = tick
        # Lifecycle (fill-funnel lane 2026-11-27): the broker +
        # the tick manager advance on the replayed bars.  The
        # probe previously never ran them — positions never
        # closed and pendings never filled or expired, so the
        # first order froze the one-position slot for the rest
        # of the window and the probe measured "1 order in 30
        # days".  Order mirrors production per tick: manage on
        # the close first, then the broker on the bar range
        # (wick touches the close missed), then reconcile
        # records what the broker did.
        _bar = m15_frame.iloc[-1]
        runner._manage_tick(float(_bar["close"]), lc_stats,
                            bid=tick["bid"], ask=tick["ask"])
        _filled, _closed = runner.executor.broker_step(
            float(_bar["high"]), float(_bar["low"]))
        lc_filled.extend(_filled)
        lc_closed.extend(_closed)
        runner._reconcile(float(_bar["close"]), lc_stats)
        minute = ts.minute
        is_h1 = minute == 45
        is_h4 = is_h1 and ts.hour % 4 == 3
        is_d1 = is_h1 and ts.hour == 23
        appended = ["M15"]
        if is_d1:
            appended.append("D1")
        if is_h4:
            appended.append("H4")
        if is_h1:
            appended.append("H1")
        # Production situation refresh (real per-TF states
        # from the replayed frames; also runs the book cycle
        # on H1 closes) — BEFORE the scans, as in _refresh_bars.
        runner._situation_on_closes(appended, tick)
        # Production cadence (MT5Runner._refresh_bars Pass 7 +
        # the roster close evals + the native routes).
        runner._run_auction_value_family(
            ("H1",), {}, source="live_close")
        runner._run_mean_reversion_family(
            ("M15",), {}, source="live_close")
        runner._run_session_range_family(
            ("H1",), {}, source="live_close")
        runner._run_vol_expansion_family(
            ("M15",), {}, source="live_close")
        # qm_m5 native route on its own clock (M5 closes; for
        # probe purposes it runs on the M5 closes that land on
        # an H1 close — the route still reads real M5 bars).
        if is_h1:
            _nb = len(runner.executor.orders)
            runner._run_qm_m5(m5_frame, {})
            _count_orders(_nb, native_orders)
        if is_d1:
            # qm_d1 native route on the D1 close.
            _nb = len(runner.executor.orders)
            runner._run_qm_d1(d1_frame, {})
            _count_orders(_nb, native_orders)
        # Desk natives + registered earners on their own clocks
        # (stale-numbers audit 2026-12-12: these registered
        # natives were missing from this probe entirely).  Every
        # step IS an M15 close; double_top's earner clock is H1.
        _nb = len(runner.executor.orders)
        _h4_frame = runner._stack.frames.get("H4")
        runner._run_qm_m15(m15_frame, {})
        runner._run_qm_m15_daily(m15_frame, d1_frame, {})
        runner._run_levels_h4(m15_frame, _h4_frame, {})
        runner._run_fvg_edge_m15(m15_frame, {})
        runner._run_levels_qm(m15_frame, _h4_frame, {})
        runner._run_earners("M15", {})
        if is_h1:
            runner._run_earners("H1", {})
        _count_orders(_nb, native_orders)
        if is_h1:
            h1_closes += 1
            runner._run_roster_close_evals({}, source="live_close")
            runner._run_vol_expansion_family(
                ("H1",), {}, source="live_close")
            runner._run_trend_momentum_family(
                ("H4",), {}, source="live_close")
            runner._run_range_family(
                "h1_refinement", {}, source="live_close")
        if is_h4:
            runner._run_vol_expansion_family(
                ("H4",), {}, source="live_close")
            runner._run_trend_momentum_family(
                ("D1",), {}, source="live_close")
            runner._run_range_family(
                "h4_generation", {}, source="live_close")
        # Armed snapshot (distinct setups ever armed).
        for s in runner._setup_store.active():
            if s.playbook in FAMILY_SET:
                armed[s.playbook].add(s.setup_id)
        if not is_h1:
            continue
        # --- fire check at the H1 close ---
        h1_frame = runner._stack.frames["H1"]
        close = float(h1_frame["close"].iloc[-1])
        runner._last_tick = {"mid": close, "bid": close - 0.1,
                             "ask": close + 0.1, "spread": 0.2,
                             "time": ts}
        for direction in (1, -1):
            touching = [s for s in runner._setup_store.active(
                direction=direction, armed_only=True)
                if s.playbook in FAMILY_SET
                and s.entry_zone and len(s.entry_zone) == 2
                and min(s.entry_zone) <= close
                <= max(s.entry_zone)]
            if not touching:
                continue
            for s in touching:
                fires[s.playbook] += 1
            zone = touching[0].entry_zone
            tgt = (touching[0].targets[0]
                   if touching[0].targets else
                   close + 30.0 * direction)
            verdict = {"allowed": True, "bias_d1": 0,
                       "bias_h4": 0, "regime": "range",
                       "direction": direction,
                       "zone": {"top": float(max(zone)),
                                "bottom": float(min(zone)),
                                "level": close},
                       "trigger": "bos", "entry": close,
                       "stop": float(touching[0].invalidation),
                       "target": float(tgt),
                       "risk": abs(close - float(
                           touching[0].invalidation)),
                       "entry_clock": "M30", "session": {},
                       "amd_phase": "accumulation",
                       "qm": {"status": "none"}, "volume": {}}
            before = len(runner.journal.records())
            orders_before = len(runner.executor.orders)
            stats: dict = {"signals": 0, "gated": 0}
            routing: dict = {}
            # Funnel snapshot: holding / pending state BEFORE
            # this fire — the one-position rule routes a held
            # position to layers only, and a working pending
            # refuses the next one.
            holding_before = len(runner.tick_manager.tickets())
            pending_before = len(runner._pending_orders)
            funnel["signal_path_calls"] += 1
            funnel["fires_while_holding" if holding_before
                   else "fires_while_flat"] += 1
            funnel["fires_with_pending" if pending_before
                   else "fires_without_pending"] += 1
            runner._run_signal_path(
                h1_frame, len(h1_frame) - 1, [], 1.0, verdict,
                stats, lifecycle_routing=routing)
            # Merge this fire's own counters (friction, floor,
            # sizing, gates, ineligible, thesis, duplicate,
            # invalidated, executed, pending, ...).
            for key, val in stats.items():
                if isinstance(val, (int, float)):
                    funnel[f"stats.{key}"] += val
            # Judgment takes/abstains, from the journal's own
            # judgment records (a separate record per evaluation:
            # type "judgment", judgment.decision take/abstain).
            # Abstains bucketed by the verdict's own reason text
            # (the condition that abstained).
            for r in runner.journal.records()[before:]:
                if r.get("type") != "judgment":
                    continue
                j = r.get("judgment") or {}
                if j.get("decision") == "take":
                    funnel["judgment_take_total"] += 1
                elif j.get("decision") == "abstain":
                    funnel["judgment_abstain_total"] += 1
                    reason = str(j.get("reason") or "")
                    if "invalid geometry" in reason:
                        bucket = "invalid_geometry"
                    elif "no reads measured" in reason:
                        bucket = "no_reads"
                    elif "split evenly" in reason:
                        bucket = "conflict_tie"
                    elif "fights the measured direction" in reason:
                        bucket = "fights_market"
                    elif "no reaction read confirms it" in reason:
                        bucket = "no_reaction"
                    else:
                        bucket = "other:" + reason[:60]
                    abstain_reasons[bucket] += 1
            # First order: when it landed, in what state.
            if not first_order and \
                    len(runner.executor.orders) > orders_before:
                first_order.update({
                    "h1_close_index": h1_closes,
                    "ts": str(ts),
                    "holding_before": holding_before,
                    "pending_before": pending_before,
                    "playbook": str(
                        runner.executor.orders[orders_before]
                        .get("alert_id", "")),
                    "kind": str(
                        runner.executor.orders[orders_before]
                        .get("kind", ""))})
            # Binding rules, from the journal's own records
            # (kind=trigger_binding, evidence.binding.bound).
            for r in runner.journal.records()[before:]:
                if r.get("kind") != "trigger_binding":
                    continue
                binding = (r.get("evidence") or {}).get(
                    "binding") or {}
                for cand in binding.get("bound", []) or []:
                    pb = cand.get("playbook")
                    if pb in FAMILY_SET:
                        binds[pb] += 1
                        rules[pb][cand.get("rule", "?")] += 1
            runner._apply_lifecycle_routing(routing, direction)
            for pb, res in routing.items():
                if pb not in FAMILY_SET:
                    continue
                # Terminal outcome accounting: every evaluated
                # setup's (result, reason_code, order_result).
                for term in res.get("terminals") or []:
                    terminal_outcomes[(
                        str(term.get("result") or ""),
                        str(term.get("reason_code") or ""),
                        str(term.get("order_result") or ""))] += 1
                st = runner._setup_store.get(
                    res.get("setup_id") or "")
                stages[pb][st.stage if st is not None
                          else "gone"] += 1
            for o in runner.executor.orders[orders_before:]:
                pb = str(o.get("alert_id", "")).split("-")[1] \
                    if str(o.get("alert_id", "")).startswith(
                        "MT5-") else "?"
                if pb in FAMILY_SET:
                    orders[pb] += 1
        runner._upkeep_setups(h1_frame)
        # (The book cycle rides _refresh_situation on H1
        # closes, as in production — no separate call here.)
        if h1_closes % 100 == 0:
            print(f"  {h1_closes} H1 closes, "
                  f"{sum(map(len, armed.values()))} setups armed, "
                  f"{time.time() - t0:.0f}s elapsed", flush=True)

    # One final book cycle so the last close's fills resolve
    # their tickets onto their scenarios.
    runner._book_cycle(["H1"], str(steps.index[-1]))

    # Fills + closes, from the journal's own open/close records
    # (fill-funnel lane 2026-11-27): an "open" record is a new
    # position (market fill or pending fill — both log_open);
    # layer fills ride the held position and carry no open
    # record, so they are not new trades and are excluded here.
    # The close record carries the alert_id, not the playbook —
    # resolved from its MT5-<playbook>-<index> form.
    fills: Counter = Counter()
    closes: Counter = Counter()
    for r in runner.journal.records():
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
    rows = []
    for name in ALL_PLAYBOOKS:
        if name in TRIGGER_PATH_SET:
            route = ROUTE_OF[name]
            n_orders = orders[name]
            note = ""
        elif name in NATIVES:
            route = order_route_for(name) or f"{name}_native"
            n_orders = native_orders[name]
            note = "native route (own clock)"
        else:
            route = order_route_for(name) or name
            n_orders = 0
            note = NOT_REPLAYABLE[name]
        rows.append({
            "playbook": name,
            "route": route,
            "armed": len(armed[name]),
            "fires": fires[name],
            "bindings": binds[name],
            "rules": dict(rules[name]),
            "orders": n_orders,
            "fills": fills[name],
            "closes": closes[name],
            "stages": dict(stages[name]),
            "note": note,
        })
    print(_reg_basis.basis_line(
        "family_binding_probe.py",
        label="counts_only_no_trade_rows"))
    print(f"{'playbook':38s} {'armed':>5s} {'fires':>5s} "
          f"{'binds':>5s} {'orders':>6s} {'fills':>5s} "
          f"{'closes':>6s}  rules / stages")
    for r in rows:
        print(f"{r['playbook']:38s} {r['armed']:5d} {r['fires']:5d} "
              f"{r['bindings']:5d} {r['orders']:6d} {r['fills']:5d} "
              f"{r['closes']:6d}  "
              f"{r['rules']} {r['stages']}"
              + (f"  [{r['note']}]" if r["note"] else ""))
    rows = [{**r, "row_basis_applies": False}
            for r in rows]
    out = tmp / "binding_counts.json"
    if out.is_symlink():
        raise SystemExit(f"refusing symlinked report path: {out}")
    if not _write_report(out, json.dumps(
            rows, indent=2, allow_nan=False)):
        raise SystemExit(f"refusing aliased report: {out}")
    print(f"wrote {out}")
    # FULL FUNNEL (fill-funnel lane 2026-11-27).
    kind_counts: Counter = Counter()
    for o in runner.executor.orders:
        kind_counts[str(o.get("kind", "?"))] += 1
    funnel_doc = {
        "signal_path_calls": funnel["signal_path_calls"],
        "fires_while_flat": funnel["fires_while_flat"],
        "fires_while_holding": funnel["fires_while_holding"],
        "fires_with_pending": funnel["fires_with_pending"],
        "fires_without_pending": funnel["fires_without_pending"],
        "judgment_take_total": funnel["judgment_take_total"],
        "judgment_abstain_total":
            funnel["judgment_abstain_total"],
        "abstain_reasons": dict(abstain_reasons),
        "stats": {k: v for k, v in sorted(funnel.items())
                  if k.startswith("stats.")},
        "terminal_outcomes": {
            " | ".join(key): val
            for key, val in sorted(terminal_outcomes.items())},
        "executor_orders_by_kind": dict(kind_counts),
        "first_order": first_order,
        "tickets_held_at_end": len(runner.tick_manager.tickets()),
        "pending_active_at_end": len(runner._pending_orders),
        # Lifecycle (fill-funnel lane 2026-11-27): the broker +
        # tick-manager counters from the per-step lifecycle
        # driving, the broker's own fill/close log, and the
        # journal's fills/closes (new positions opened/closed).
        "lifecycle_stats": dict(lc_stats),
        "broker_fills": len(lc_filled),
        "broker_closes": len(lc_closed),
        "broker_close_reasons": dict(Counter(
            r for _, _, r in lc_closed)),
        "fills_total": sum(fills.values()),
        "closes_total": sum(closes.values()),
        "fills_by_playbook": {k: v for k, v in sorted(fills.items())
                              if v},
    }
    try:
        funnel_doc = _reg_basis.stamp_result_basis(
            "family_binding_probe.py", funnel_doc)
    except ValueError as exc:
        print(f"basis stamp refused: {exc}")
        return 2
    print("\nFUNNEL:")
    print(json.dumps(funnel_doc, indent=2, allow_nan=False))
    fout = tmp / "funnel_counts.json"
    if fout.is_symlink():
        raise SystemExit(f"refusing symlinked report path: {fout}")
    if not _write_report(fout, json.dumps(
            funnel_doc, indent=2, allow_nan=False)):
        raise SystemExit(f"refusing aliased report: {fout}")
    print(f"wrote {fout}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
