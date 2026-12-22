"""Clean acceptance run (audit P0).

One command, one verdict: the engine on real data must prove
feed connected, bars fresh, warmup complete, tick loop healthy,
judgment recording market context, desks + anchor present,
lifecycle ledger counting, and provenance on every record.  A run
that cannot prove all of it is not a baseline — it is a claim.

:func:`run_acceptance` is the pure checks over a runner + its
journal (no driving, no I/O beyond the journal read).
:func:`run_acceptance_cycle` drives the real 2026-09-09 cycle
through the runner's own paths (replay broker + replay feed
serving real bars — the live box is the only real broker) and
returns the verdict.  ``scripts/acceptance.py`` is the single
command that runs the cycle and prints the verdict.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from ..intelligence.data import load_frames
from ..live.derived_frames import derive_owned_new
from ..live.hierarchy import NINE_TFS, TF_MINUTES
from .executor import OrderResult, Position
from .lifecycle_ledger import lifecycle_report
from .mt5_runner import MT5Runner, MT5RunnerConfig, TimeframeStack
from .risk import gold_spec

#: Timeframes the live feed serves at warm start.
FEED_TFS = ("D1", "H4", "H1", "M30", "M15", "M5", "M1")


#: The eight checks a PASS must prove — no more, no fewer.
REQUIRED_CHECKS = (
    "feed_connected", "bars_fresh", "warmup_complete",
    "tick_loop_healthy", "market_context_recorded",
    "desks_anchor_present", "lifecycle_ledger_counting",
    "provenance_complete")


def _check(name: str, ok: bool, detail: str) -> dict:
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(detail))
    return {"ok": ok is True, "detail": " ".join(text.split())[:500]}


def _exact_str(value, allowed=None) -> bool:
    return type(value) is str and bool(value.strip()) and (
        allowed is None or value in allowed)


def _norm_key(key) -> str:
    text = unicodedata.normalize("NFKC", str(key)).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _dup_keys(mapping) -> bool:
    """Respelled/duplicate keys (Commit vs commit, zero-width
    run_id) make identity ambiguous — evidence, not a name."""
    if type(mapping) is not dict:
        return True
    seen = set()
    for key in mapping:
        if type(key) is not str:
            return True
        norm = _norm_key(key)
        if norm in seen:
            return True
        seen.add(norm)
    return False


def _to_utc_ts(value) -> pd.Timestamp | None:
    """A value as a tz-aware UTC Timestamp, or None.

    Exact shapes only: an ISO string, a Timestamp or a datetime.
    NaT, epoch numbers, bools and always-equal objects are not
    instants (NaT comparisons are all False, so a NaT as_of once
    read as "fresh")."""
    if type(value) is str:
        if not re.match(r"^\d{4}-\d{2}-\d{2}", value.strip()):
            return None
    elif not isinstance(value, (pd.Timestamp, datetime)) \
            or type(value) is bool:
        return None
    try:
        ts = pd.Timestamp(value)
    except Exception:  # noqa: BLE001 - unreadable evidence fails, named
        return None
    if ts is pd.NaT or pd.isna(ts):
        return None
    try:
        if ts.tzinfo is None:
            return ts.tz_localize("UTC")
        return ts.tz_convert("UTC")
    except Exception:  # noqa: BLE001 - unreadable evidence fails, named
        return None


def _frame_end(frame, tf) -> pd.Timestamp | None:
    """Validate a real OHLC frame; return its last close instant.

    A string "x" once served as bars for every feed TF, and a
    stale NaN frame passed freshness on a fresh last_processed
    claim.  Exact DataFrame, unique monotonic DatetimeIndex, no
    NaT, finite positive OHLC with high/low bracketing."""
    if type(frame) is not pd.DataFrame or not len(frame):
        return None
    try:
        if frame.columns.duplicated().any():
            return None
        cols = [c for c in frame.columns if type(c) is str]
        if len(cols) != len(frame.columns) or not {
                "open", "high", "low", "close"} <= set(cols):
            return None
        index = frame.index
        if type(index) is not pd.DatetimeIndex \
                or index.hasnans or not index.is_monotonic_increasing \
                or not index.is_unique:
            return None
        ohlc = {}
        for name in ("open", "high", "low", "close"):
            series = frame[name]
            if series.dtype.kind not in "fi":
                return None
            values = series.to_numpy(dtype=float)
            if not all(math.isfinite(v) and v > 0 for v in values):
                return None
            ohlc[name] = values
        for o, h, lo, c in zip(ohlc["open"], ohlc["high"],
                               ohlc["low"], ohlc["close"]):
            if h < max(o, c, lo) or lo > min(o, c, h):
                return None
        return _to_utc_ts(index[-1]) + pd.Timedelta(
            minutes=TF_MINUTES[tf])
    except Exception:  # noqa: BLE001 - junk frame is not bars
        return None


def _anchor_of_judgment(record) -> dict | None:
    """The anchor block of a type-"judgment" record, if it is a
    real anchor: exact dicts, side in (-1, 0, 1), strength None
    or a finite fraction — a bare {} or NaN/past-limit strength
    is not market context."""
    if type(record) is not dict or _dup_keys(record):
        return None
    verdict = record.get("judgment")
    if type(verdict) is not dict or _dup_keys(verdict):
        return None
    market_state = verdict.get("market_state")
    if type(market_state) is not dict or _dup_keys(market_state):
        return None
    anchor = market_state.get("anchor")
    if type(anchor) is not dict or _dup_keys(anchor):
        return None
    if type(anchor.get("side")) is not int \
            or anchor["side"] not in (-1, 0, 1) \
            or "strength" not in anchor:
        return None
    strength = anchor["strength"]
    if strength is not None and (
            type(strength) not in (int, float)
            or not math.isfinite(float(strength))
            or not 0.0 <= float(strength) <= 1.0):
        return None
    for bias in ("d1_bias", "h4_bias"):
        if bias in anchor and anchor[bias] is not None and (
                type(anchor[bias]) is not int
                or anchor[bias] not in (-1, 1)):
            return None
    return anchor


def run_acceptance(runner, as_of, *, now=None) -> dict:
    """Check a driven runner + its journal; return the verdict.

    Never raises: a check that cannot read its evidence fails
    with the reason named.  Evidence is exact-typed — lying
    subclasses, always-True identity, NaN/inf/NaT and respelled
    duplicate keys fail closed, never forge a PASS."""
    as_of_ts = _to_utc_ts(as_of)
    checks: dict[str, dict] = {}
    # Callback TOCTOU (census10c): keeper/health/journal/
    # commit callbacks run between the checks; evidence a
    # later callback destroys or swaps was checked in a
    # state that no longer exists at verdict time.  The
    # identity/state first read is re-verified before any
    # verdict is derived.
    _evidence: dict = {"run_id": getattr(runner, "_run_id", None)}

    def _evidence_intact() -> bool:
        if getattr(runner, "_run_id", None) != _evidence["run_id"]:
            return False
        if "tick_count" in _evidence and getattr(
                runner, "_tick_count", None) != _evidence[
                    "tick_count"]:
            return False
        if "frames" in _evidence:
            stack_now = getattr(runner, "_stack", None)
            frames_now = getattr(stack_now, "frames", None)
            if frames_now is not _evidence["frames"]:
                return False
            if type(frames_now) is not dict or any(
                    tf not in frames_now
                    or _frame_end(frames_now.get(tf), tf)
                    != _evidence["frame_ends"].get(tf)
                    for tf in _evidence["frame_ends"]):
                return False
        if "last_processed" in _evidence:
            lp_now = getattr(runner, "_last_processed", None)
            if lp_now is not _evidence["last_processed_obj"] \
                    or lp_now != _evidence["last_processed"]:
                return False
        return True

    def _fail_if_mutated() -> None:
        if not _evidence_intact():
            detail = ("evidence mutated during acceptance "
                      "(callback TOCTOU) — checked state no "
                      "longer exists")
            checks["feed_connected"] = _check(
                "feed_connected", False, detail)
            if "provenance_complete" in checks:
                checks["provenance_complete"] = _check(
                    "provenance_complete", False, detail)

    stack = getattr(runner, "_stack", None)
    frames = getattr(stack, "frames", None)
    frames_ok = type(frames) is dict and not _dup_keys(frames) \
        and all(type(tf) is str and tf in TF_MINUTES
                for tf in frames)
    if not frames_ok:
        frames = {}
    frame_ends = {}
    missing = []
    for tf in FEED_TFS:
        end = _frame_end(frames.get(tf), tf) if frames_ok else None
        if end is None:
            missing.append(tf)
        else:
            frame_ends[tf] = end
    if frames_ok:
        _evidence["frames"] = frames
        _evidence["frame_ends"] = dict(frame_ends)
    checks["feed_connected"] = _check(
        "feed_connected", frames_ok and not missing,
        ("all seven feed TFs served real OHLC bars"
         if frames_ok and not missing
         else f"no real bars for {missing or 'respelled/lying frames'}"))

    # -- bars fresh: the FRAME's own last close and any
    # last_processed claim must each be fresh at as_of; neither
    # may vouch for the other, and NaT is never fresh.
    fresh_bad = []
    last_processed = getattr(runner, "_last_processed", None)
    if last_processed is None:
        last_processed = {}
    if type(last_processed) is not dict or _dup_keys(last_processed):
        fresh_bad.append("last_processed is not an exact dict")
        last_processed = {}
    _evidence["last_processed_obj"] = last_processed
    _evidence["last_processed"] = dict(last_processed)
    if as_of_ts is None:
        fresh_bad.append("as_of unparseable")
    else:
        for tf in sorted(set(frames) | set(last_processed),
                         key=str):
            if type(tf) is not str or tf not in TF_MINUTES:
                fresh_bad.append(f"{tf!r}: unknown timeframe")
                continue
            if tf not in frames:
                fresh_bad.append(f"{tf}: processed claim, no frame")
                continue
            end = frame_ends.get(tf) or _frame_end(frames[tf], tf)
            if end is None:
                fresh_bad.append(f"{tf}: frame is not real bars")
                continue
            frame_ends[tf] = end
            for label, instant in (("frame", end),):
                gap = (as_of_ts - instant).total_seconds() / 60.0
                if not math.isfinite(gap) or gap < 0 \
                        or gap >= TF_MINUTES[tf]:
                    fresh_bad.append(
                        f"{tf}: {label} last close ended "
                        f"{gap:.1f}m before as_of "
                        f"(period {TF_MINUTES[tf]}m)")
            if tf in last_processed:
                claimed = _to_utc_ts(last_processed[tf])
                if claimed is None:
                    fresh_bad.append(f"{tf}: bad last_processed")
                else:
                    gap = (as_of_ts - claimed).total_seconds() / 60.0
                    if not math.isfinite(gap) or gap < 0 \
                            or gap >= TF_MINUTES[tf]:
                        fresh_bad.append(
                            f"{tf}: last_processed ended {gap:.1f}m "
                            f"before as_of (period {TF_MINUTES[tf]}m)")
        for tf in FEED_TFS:
            if tf not in frames:
                fresh_bad.append(f"{tf}: no frame to be fresh")
    checks["bars_fresh"] = _check(
        "bars_fresh", not fresh_bad,
        ("every stack TF fresh at as_of"
         if not fresh_bad else "; ".join(fresh_bad)))

    keeper = getattr(runner, "_situation_keeper", None)
    snap = None
    try:
        snap = keeper.latest() if keeper is not None else None
    except Exception:  # noqa: BLE001 - unreadable evidence fails
        snap = None
    per_tf = snap.get("per_tf") if type(snap) is dict \
        and not _dup_keys(snap) else None
    if type(per_tf) is not dict or _dup_keys(per_tf):
        per_tf = {}
    not_ready = [tf for tf in NINE_TFS
                 if type(per_tf.get(tf)) is not dict
                 or _dup_keys(per_tf[tf])
                 or not _exact_str(per_tf[tf].get("readiness"),
                                   ("ready",))]
    extra_tf = [tf for tf in per_tf if tf not in NINE_TFS]
    checks["warmup_complete"] = _check(
        "warmup_complete", not not_ready and not extra_tf,
        ("all nine keeper states ready"
         if not not_ready and not extra_tf
         else f"not ready: {not_ready} extra: {extra_tf}"))

    health = getattr(runner, "_health", None)
    tick_count = getattr(runner, "_tick_count", None)
    _evidence["tick_count"] = tick_count
    if now is None:
        last_tick = getattr(runner, "_last_tick", None)
        now = (last_tick.get("time")
               if type(last_tick) is dict else None) or as_of
    now_ts = _to_utc_ts(now)
    try:
        state = (health.tick_state(now_ts.to_pydatetime())
                 if health is not None and now_ts is not None
                 else None)
    except Exception:  # noqa: BLE001 - unreadable evidence fails
        state = None
    ticks_ok = type(tick_count) is int and 0 < tick_count <= 10 ** 9
    checks["tick_loop_healthy"] = _check(
        "tick_loop_healthy",
        _exact_str(state, ("live",)) and ticks_ok,
        (f"tick_state={state if type(state) is str else type(state).__name__}, "
         f"ticks processed={tick_count if type(tick_count) is int else type(tick_count).__name__}"
         if state is not None else "no health monitor"))

    try:
        raw_records = runner.journal.records()
    except Exception as exc:  # noqa: BLE001 - check fails, named
        raw_records = None
        journal_error = f"journal unreadable: {type(exc).__name__}"
    else:
        journal_error = None
    if type(raw_records) is not list:
        journal_error = journal_error or "journal records not a list"
        records = []
    else:
        records = raw_records
    exact_records = [r for r in records
                     if type(r) is dict and not _dup_keys(r)]
    junk_records = len(records) - len(exact_records)
    if journal_error:
        for name in ("market_context_recorded",
                     "desks_anchor_present",
                     "lifecycle_ledger_counting",
                     "provenance_complete"):
            checks[name] = _check(name, False, journal_error)
        _fail_if_mutated()
        return _verdict(runner, checks,
                        run_id=_evidence["run_id"])

    def _is(rec, type_name, playbook=None):
        return _exact_str(rec.get("type"), (type_name,)) and (
            playbook is None
            or _exact_str(rec.get("playbook"), (playbook,)))

    evals = [r for r in exact_records if _is(r, "evaluation")]
    judgments = [r for r in exact_records if _is(r, "judgment")]
    with_context = [r for r in judgments
                    if _anchor_of_judgment(r) is not None]
    checks["market_context_recorded"] = _check(
        "market_context_recorded", bool(with_context),
        (f"{len(with_context)} judgment(s) carry market_state.anchor"
         if with_context else "no judgment records market context"))

    desk_evals = [r for r in evals if _is(r, "evaluation",
                                          "desk_swing")]
    desk_anchor = None
    for rec in judgments:
        if not _is(rec, "judgment", "desk_swing"):
            continue
        anchor = _anchor_of_judgment(rec)
        if anchor is not None and anchor["side"] in (1, -1):
            desk_anchor = anchor
            break
    checks["desks_anchor_present"] = _check(
        "desks_anchor_present",
        bool(desk_evals) and desk_anchor is not None,
        (f"desk_swing evaluations={len(desk_evals)}, judgment "
         f"anchor side={desk_anchor['side']} "
         f"strength={desk_anchor.get('strength')}"
         if desk_anchor is not None
         else f"desk_swing evaluations={len(desk_evals)}, "
              "none with a sided anchor"))

    try:
        report = lifecycle_report(exact_records)
        ledger = report.get("ledger") if type(report) is dict \
            else None
        by_route = ledger.get("by_route") \
            if type(ledger) is dict else None
        if type(by_route) is not dict or _dup_keys(by_route):
            raise ValueError("ledger by_route is not an exact dict")
        evaluated = 0
        for row in by_route.values():
            if type(row) is not dict:
                raise ValueError("ledger row is not an exact dict")
            count = row.get("evaluated", 0)
            if type(count) is not int or count < 0:
                raise ValueError("ledger evaluated is not a count")
            evaluated += count
        checks["lifecycle_ledger_counting"] = _check(
            "lifecycle_ledger_counting",
            evaluated == len(evals) and evaluated > 0
            and not junk_records,
            f"ledger evaluated={evaluated}, journal "
            f"evaluations={len(evals)}, junk records={junk_records}")
    except Exception as exc:  # noqa: BLE001 - check fails, named
        checks["lifecycle_ledger_counting"] = _check(
            "lifecycle_ledger_counting", False,
            f"ledger build failed: {type(exc).__name__}: {exc}")

    run_id = getattr(runner, "_run_id", None)
    try:
        commit = runner._build_commit()
    except Exception:  # noqa: BLE001 - check fails, named
        commit = None

    def _prov_ok(r):
        return _exact_str(r.get("commit")) \
            and r["commit"].strip().casefold() != "unknown" \
            and type(r.get("dirty_tree")) is bool \
            and _exact_str(r.get("run_id"))

    missing_prov = [r.get("type") for r in exact_records
                    if not _prov_ok(r)]
    this_run = [r for r in exact_records
                if _exact_str(run_id)
                and type(r.get("run_id")) is str
                and r["run_id"] == run_id]
    mismatched = [r.get("type") for r in this_run
                  if type(r.get("commit")) is not str
                  or r["commit"] != commit]
    # Dirty is a per-run fact (battery77): a prior run on a
    # clean tree and this run after a runtime cache landed
    # (data/news_cache.json) legitimately differ, exactly as
    # run_id/commit already may.  A flip WITHIN one run_id is
    # still forged provenance.
    dirty_by_run: dict = {}
    for r in exact_records:
        if type(r.get("dirty_tree")) is bool \
                and type(r.get("run_id")) is str:
            dirty_by_run.setdefault(r["run_id"], set()).add(
                r["dirty_tree"])
    dirty_consistent = all(
        len(v) <= 1 for v in dirty_by_run.values())
    this_dirty_values = dirty_by_run.get(run_id, set()) \
        if type(run_id) is str else set()
    ok = (bool(records) and not junk_records and not missing_prov
          and bool(this_run) and not mismatched
          and dirty_consistent
          and _exact_str(commit)
          and commit.strip().casefold() != "unknown")
    detail = (f"{len(records)} records; missing provenance on "
              f"{missing_prov[:3]}; junk records={junk_records}; "
              f"this run's records: {len(this_run)}; "
              f"mis-stamped on {mismatched[:3]}")
    checks["provenance_complete"] = _check(
        "provenance_complete", ok, detail)
    _fail_if_mutated()
    # Commit/run_id are the values provenance checked —
    # never re-read through a callback at verdict time
    # (census10c commit-swap PASS).
    return _verdict(
        runner, checks, commit=commit, run_id=run_id,
        expected_dirty=(next(iter(this_dirty_values))
                        if len(this_dirty_values) == 1 else None))


_UNSET = object()


def _verdict(runner, checks: dict, commit=_UNSET,
             run_id=_UNSET, expected_dirty=None) -> dict:
    """PASS is derived: exactly the eight required checks, each
    ok exactly True with a named detail, plus real provenance.
    An empty/truthy check set is a bare PASS — never one.
    Commit/run_id, when the caller already checked them, are
    used as checked — a second callback read swapped the
    commit after provenance passed (census10c)."""
    if commit is _UNSET:
        try:
            commit = runner._build_commit()
        except Exception:  # noqa: BLE001 - verdict reports
            commit = "unknown"
    try:
        snap = runner._source_snapshot()
    except Exception:  # noqa: BLE001 - verdict still reports
        snap = None
    dirty = snap.get("dirty_tree") if type(snap) is dict else None
    if run_id is _UNSET:
        run_id = getattr(runner, "_run_id", None)
    ok = (type(checks) is dict
          and set(checks) == set(REQUIRED_CHECKS)
          and all(type(c) is dict and c.get("ok") is True
                  and _exact_str(c.get("detail"))
                  for c in checks.values())
          and _exact_str(commit)
          and commit.strip().casefold() != "unknown"
          and _exact_str(run_id)
          and type(dirty) is bool
          and (expected_dirty is None
               or dirty is expected_dirty))
    return {"verdict": "PASS" if ok else "FAIL", "checks": checks,
            "run_id": run_id if type(run_id) is str else None,
            "commit": commit if type(commit) is str else "unknown",
            "dirty_tree": dirty if type(dirty) is bool else None}


# ------------------------------------------------------------ cycle driver
# The acceptance run drives the REAL 2026-09-09 cycle (the P4
# proven TAKE setup: D1+H4 anchor -1, swing desk SHORT off the
# [18:00,20:00) H2 bar) through the runner's own paths, with a
# replay broker (the live box is the only real broker) and a
# replay feed that serves REAL bars (OANDA H1/M15/M5 + Dukascopy
# M1, closed bars only).  The stubs below are the replay
# stand-ins, named as such — they exist only so the acceptance
# run can drive the cycle in this cell; nothing in the live path
# uses them.

#: The acceptance cycle instant + the ticks that drive it (the P4
#: cycle: warm start 18:00, the [18:00,20:00) H2 bar lands on the
#: 20:01 tick, the manual re-fire at 20:40 is the P2 instant).
ACCEPTANCE_AS_OF = "2026-09-09T18:00:00Z"
ACCEPTANCE_REFIRE = "2026-09-09T20:40:00Z"
ACCEPTANCE_TICKS = ("2026-09-09T18:01:00Z", "2026-09-09T19:00:00Z",
                    "2026-09-09T20:01:00Z")
ACCEPTANCE_SPREAD = 0.2  # stated replay assumption; the live
# runner reads the real bid/ask.


class _ReplayScore:
    """The acceptance run's scoring stub: a flat passing score.

    The cycle's claim is the baseline (feed, bars, warmup, tick
    loop, market context, desks, ledger, provenance) — not the
    scorer's judgment, which the P4 cycle already proves
    elsewhere.  The stub scores 70/25/15, the same shape the P4
    demo uses.
    """
    flipped = False

    def __init__(self, total=70.0, structure=25.0, efficiency=15.0):
        self.total = total
        self._c = {"structure": structure, "efficiency": efficiency,
                   "location": 15.0, "pullback": 10.0, "session": 5.0,
                   "macro": 0.0}

    def component(self, name):
        return self._c.get(name, 0.0)

    def breakdown(self):
        return {"total": self.total}


class _ReplayExecutor:
    """The acceptance run's broker stand-in: records orders, fills
    them at the aimed price.  No broker is contacted."""

    def __init__(self):
        self.orders: list = []
        self.sls: list = []
        self.closes: list = []
        self._ticket = 9000
        self._positions: list = []

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def place_order(self, request):
        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "volume": request.volume,
                            "kind": request.order_kind,
                            "alert_id": request.alert_id,
                            "targets": list(request.targets or [])})
        self._positions.append(Position(
            ticket=self._ticket, symbol=request.symbol,
            direction=request.direction, volume=request.volume,
            entry_price=request.entry_ref or request.order_price,
            sl=request.stop_loss, tp=request.take_profit,
            magic=request.magic, alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                            price=request.entry_ref
                            or request.order_price,
                            volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        self.sls.append((ticket, sl))
        return OrderResult(True, ticket=ticket)

    def cancel_pending(self, ticket):
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        self.closes.append((ticket, volume))
        return OrderResult(True, ticket=ticket)


class _ReplayFeed:
    """A feed that serves REAL bars from the replay files.

    warm_start_all returns the real closed frames at the cycle
    instant; fetch_new_all returns the real bars that closed by
    the feed's ``now``.  No bar is invented.
    """

    def __init__(self, warm: dict, combined: dict):
        self.cfg = SimpleNamespace(
            auxiliary_tfs=("M1",), granularities=(),
            macro_tfs=(), symbol="XAUUSD", symbol_explicit=False,
            terminal_path=None)
        self._warm = warm
        self._combined = combined
        self.now: pd.Timestamp | None = None

    def warm_start_all(self) -> dict:
        return dict(self._warm)

    def account_state(self) -> dict:
        # Honest demo identity (exec8c): the broker-send demo
        # gate refuses an account read that does not prove
        # demo — a mode-less replay account placed nothing.
        return {"equity": 10000.0, "balance": 10000.0,
                "free_margin": 10000.0, "trade_mode": 0,
                "login": 123456, "connected": True}

    def order_margin(self, *, volume, price, direction):
        # Strict replay margin (size7b): float() coercion
        # priced "0.01"/True/negative/NaN volume and ignored
        # direction entirely — a negative or NaN margin
        # passed the runner's solvency comparison shape.
        # Junk is None, the same refusal every feed gives.
        def _plain(v):
            if isinstance(v, bool) \
                    or not isinstance(v, (int, float)):
                return None
            try:
                out = float.__float__(v) \
                    if isinstance(v, float) \
                    else float(int.__int__(v))
            except OverflowError:
                return None
            return out if math.isfinite(out) else None
        vol, px = _plain(volume), _plain(price)
        if vol is None or not 1e-8 <= vol <= 100 \
                or px is None or not 1e-4 <= px <= 1e7 \
                or type(direction) is not int \
                or direction not in (1, -1):
            return None
        margin = vol * 100.0 * px / 500.0
        return margin if math.isfinite(margin) \
            and 0.01 <= margin <= 1e15 else None

    def fetch_new_all(self, since_by_tf=None, *, tfs=None):
        since_by_tf = since_by_tf or {}
        assert self.now is not None, "acceptance: set feed.now per tick"
        requested = (tuple(tfs) if tfs is not None
                     else tuple(since_by_tf))
        out = {}
        for tf in requested:
            frame = self._combined[tf]
            since = since_by_tf.get(tf)
            if since is not None:
                frame = frame[frame.index > since]
            frame = frame[frame.index
                          + pd.Timedelta(minutes=TF_MINUTES[tf])
                          <= self.now]
            out[tf] = frame
        return out


def _acceptance_tick(price: float, when: pd.Timestamp) -> dict:
    return {"mid": price, "bid": price - ACCEPTANCE_SPREAD / 2,
            "ask": price + ACCEPTANCE_SPREAD / 2,
            "spread": ACCEPTANCE_SPREAD, "time": str(when)}


def run_acceptance_cycle(*, data_dir, m1_dir, work_dir,
                         as_of: str = ACCEPTANCE_AS_OF) -> dict:
    """Drive the real acceptance cycle and return its verdict.

    Warm start at ``as_of`` (18:00), the three ticks, the 20:40
    re-fire — the P4 cycle, through the runner's own warm-start
    sequence and ``_refresh_bars`` — then :func:`run_acceptance`
    at the re-fire instant.  The verdict dict carries the runner
    under "runner" (tests read the journal from it); the script
    strips it before printing.
    """
    data_dir = Path(data_dir)
    m1_dir = Path(m1_dir)
    work_dir = Path(work_dir)
    for label, directory in (("data", data_dir), ("m1", m1_dir)):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError(
                f"acceptance {label} dir is not a real directory: "
                f"{directory}")
    absolute_work = work_dir if work_dir.is_absolute() \
        else Path.cwd() / work_dir
    if work_dir.is_symlink() or any(
            a.is_symlink() for a in absolute_work.parents) or (
            work_dir.exists() and not work_dir.is_dir()):
        raise ValueError(
            f"acceptance work dir refused (symlink or not a "
            f"directory): {work_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    if work_dir.is_symlink() or not work_dir.is_dir():
        raise ValueError(
            f"acceptance work dir refused: {work_dir}")
    as_of_ts = pd.Timestamp(as_of, tz="UTC")
    warm = load_frames(as_of_ts, data_dir=data_dir, m1_dir=m1_dir)
    later = load_frames(pd.Timestamp("2026-09-10T04:40:00Z"),
                         data_dir=data_dir, m1_dir=m1_dir)
    feed_tfs = FEED_TFS
    combined = {tf: later[tf] for tf in feed_tfs}
    price = float(warm["M5"]["close"].iloc[-1])
    if not math.isfinite(price) or price <= 0:
        raise ValueError(f"acceptance warm M5 close is not a "
                         f"real price: {price}")

    cfg = MT5RunnerConfig(
        journal_path=work_dir / "mt5_journal.jsonl",
        risk_state_path=work_dir / "mt5_risk.json",
        kill_switch_path=work_dir / "mt5_KILL",
        news_pause_enabled=False)
    runner = MT5Runner(cfg, feed=_ReplayFeed(
        {tf: warm[tf] for tf in feed_tfs}, combined),
        executor=_ReplayExecutor(), news_calendar=None)
    runner._send_alert = lambda *a, **k: None
    runner._build_chart = lambda *a, **k: (None, None)
    runner._score_for = lambda **kw: _ReplayScore(70.0, 25.0, 15.0)
    feed = runner.feed

    # Warm start: the runner's own sequence, function by function.
    _warm_frames = feed.warm_start_all()
    runner._stack = TimeframeStack.from_frames(_warm_frames)
    derived = derive_owned_new(runner._stack.frames,
                               runner._stack.cursors, as_of=as_of_ts)
    for _tf, _frame in derived.items():
        _accepted, _rejected = runner._stack.append(_tf, _frame)
        if _accepted:
            runner.journal.log_note(
                f"mt5 warm start: derived owned {_tf} "
                f"({_accepted} bars from "
                f"{'H1' if _tf == 'H2' else 'M1'})")
    for tf, frame in runner._stack.frames.items():
        if len(frame):
            runner._last_processed[tf] = (
                frame.index[-1]
                + pd.Timedelta(minutes=TF_MINUTES[tf]))
    runner._situation_on_closes(
        list(NINE_TFS), _acceptance_tick(price, as_of_ts))

    # The three ticks through the runner's own _refresh_bars.
    # Each tick is noted on the health monitor — the live _on_tick
    # does the same, so the tick loop the acceptance checks is the
    # live one, not a side channel.
    stats: dict = {}
    for when_s in ACCEPTANCE_TICKS:
        when = pd.Timestamp(when_s, tz="UTC")
        feed.now = when
        m5_closed = combined["M5"][
            combined["M5"].index
            + pd.Timedelta(minutes=TF_MINUTES["M5"]) <= when]
        tick_price = float(m5_closed["close"].iloc[-1])
        tick = _acceptance_tick(tick_price, when)
        runner._last_tick = tick
        runner._health.note_tick(tick["time"])
        runner._tick_count += 1
        runner._refresh_bars(tick, stats)

    # Manual re-fire at 20:40 (the P2 instant): the desk fires
    # once per H2 close, and it already fired at 20:01 — this
    # re-runs the same candidate against the fuller stack so the
    # order path runs end to end once the M5 confirmation formed.
    when40 = pd.Timestamp(ACCEPTANCE_REFIRE, tz="UTC")
    feed.now = when40
    m5_40 = combined["M5"][
        combined["M5"].index
        + pd.Timedelta(minutes=TF_MINUTES["M5"]) <= when40]
    tick40 = _acceptance_tick(float(m5_40["close"].iloc[-1]), when40)
    runner._last_tick = tick40
    runner._health.note_tick(tick40["time"])
    runner._tick_count += 1
    runner._refresh_bars(tick40, stats)
    runner._run_desks(["H2"], stats, tick40)

    verdict = run_acceptance(runner, as_of=when40)
    verdict["runner"] = runner
    verdict["as_of"] = str(when40)
    return verdict
