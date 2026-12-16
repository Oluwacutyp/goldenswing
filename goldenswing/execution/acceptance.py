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


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"ok": bool(ok), "detail": str(detail)}


def _to_utc_ts(value) -> pd.Timestamp | None:
    """A value as a tz-aware UTC Timestamp, or None.

    Accepts strings, naive and tz-aware Timestamps/datimes.  (A
    tz-aware Timestamp passed with tz= raises — convert, never
    pass tz alongside a tz-aware value.)
    """
    try:
        ts = pd.Timestamp(value)
    except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
        return None
    try:
        if ts.tzinfo is None:
            return ts.tz_localize("UTC")
        return ts.tz_convert("UTC")
    except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
        return None


def _anchor_of_judgment(record) -> dict | None:
    """The anchor block of a type-"judgment" record, if any.

    The judgment verdict (record["judgment"]) carries
    market_state.anchor — the market context the judgment
    recorded (audit P1).  Evaluation records carry the routing
    decision, not the verdict, so they are not the source.
    """
    verdict = record.get("judgment")
    if not isinstance(verdict, dict):
        return None
    market_state = verdict.get("market_state")
    if not isinstance(market_state, dict):
        return None
    anchor = market_state.get("anchor")
    return anchor if isinstance(anchor, dict) else None


def run_acceptance(runner, as_of, *, now=None) -> dict:
    """Check a driven runner + its journal; return the verdict.

    ``as_of`` is the cycle instant (Timestamp/str); ``now`` is the
    tick-clock instant for the health check (defaults to the
    runner's last tick time, else ``as_of``).  Returns
    {"verdict": "PASS"/"FAIL", "checks": {name: {ok, detail}},
    "run_id", "commit", "dirty_tree"}.  Never raises: a check
    that cannot read its evidence fails with the reason named,
    never with an exception.
    """
    try:
        as_of_ts = _to_utc_ts(as_of)
    except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
        as_of_ts = None
    checks: dict[str, dict] = {}

    # -- feed connected: the warm start served real bars for every
    # feed timeframe.  (len() only — a DataFrame's truth value is
    # ambiguous, so no `or []` on a frame.)
    stack = getattr(runner, "_stack", None)
    frames = getattr(stack, "frames", None) or {}
    def _flen(f):
        try:
            return len(f)
        except Exception:  # noqa: BLE001 junk frame
            return 0
    frames = frames if isinstance(frames, dict) else {}
    missing = [tf for tf in FEED_TFS
               if frames.get(tf) is None or _flen(frames[tf]) == 0]
    checks["feed_connected"] = _check(
        "feed_connected", not missing,
        ("all seven feed TFs served bars"
         if not missing else f"no bars for {missing}"))

    # -- bars fresh: each stack TF's last closed bar's window end
    # is less than one period before as_of (a bar from the future
    # is lookahead, not freshness — it fails too).
    fresh_bad = []
    last_processed = getattr(runner, "_last_processed", None) or {}
    if as_of_ts is None:
        fresh_bad.append("as_of unparseable")
    else:
        for tf, frame in frames.items():
            if tf not in TF_MINUTES or not _flen(frame):
                continue
            end = last_processed.get(tf)
            if end is None:
                try:
                    end = frame.index[-1] + pd.Timedelta(
                        minutes=TF_MINUTES[tf])
                except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
                    fresh_bad.append(f"{tf}: no last bar")
                    continue
            try:
                gap_min = (as_of_ts - pd.Timestamp(end)).total_seconds() / 60.0
            except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
                fresh_bad.append(f"{tf}: bad last_processed")
                continue
            if gap_min < 0 or gap_min >= TF_MINUTES[tf]:
                fresh_bad.append(
                    f"{tf}: last close ended {gap_min:.1f}m before "
                    f"as_of (period {TF_MINUTES[tf]}m)")
    checks["bars_fresh"] = _check(
        "bars_fresh", not fresh_bad,
        ("every stack TF fresh at as_of"
         if not fresh_bad else "; ".join(fresh_bad)))

    # -- warmup complete: the keeper names all nine per-TF states,
    # each ready.
    keeper = getattr(runner, "_situation_keeper", None)
    snap = None
    try:
        snap = keeper.latest() if keeper is not None else None
    except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
        snap = None
    per_tf = (snap or {}).get("per_tf") or {}
    not_ready = [tf for tf in NINE_TFS
                 if (per_tf.get(tf) or {}).get("readiness") != "ready"]
    checks["warmup_complete"] = _check(
        "warmup_complete", not not_ready,
        ("all nine keeper states ready"
         if not not_ready else f"not ready: {not_ready}"))

    # -- tick loop healthy: the health monitor reads live at the
    # tick-clock instant, and ticks were actually processed.
    # ``now`` is normalised to a datetime first — the monitor
    # subtracts datetimes, and a raw tick-time string would raise.
    health = getattr(runner, "_health", None)
    tick_count = getattr(runner, "_tick_count", 0) or 0
    if now is None:
        last_tick = getattr(runner, "_last_tick", None) or {}
        now = (last_tick.get("time") if isinstance(last_tick, dict)
               else None) or as_of
    now_dt = None
    try:
        now_dt = pd.Timestamp(now).to_pydatetime()
    except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
        now_dt = None
    try:
        state = (health.tick_state(now_dt)
                 if health is not None and now_dt is not None else None)
    except Exception:  # noqa: BLE001 - a check that cannot read its evidence fails, named
        state = None
    checks["tick_loop_healthy"] = _check(
        "tick_loop_healthy",
        state == "live" and tick_count > 0,
        (f"tick_state={state}, ticks processed={tick_count}"
         if state is not None else "no health monitor"))

    # -- judgment recording market context: some evaluation record
    # carries a verdict whose market_state has an anchor block.
    try:
        records = runner.journal.records()
    except Exception as exc:  # noqa: BLE001 - check fails, named
        records = []
        checks["market_context_recorded"] = _check(
            "market_context_recorded", False,
            f"journal unreadable: {exc}")
        checks["desks_anchor_present"] = _check(
            "desks_anchor_present", False,
            f"journal unreadable: {exc}")
        checks["lifecycle_ledger_counting"] = _check(
            "lifecycle_ledger_counting", False,
            f"journal unreadable: {exc}")
        checks["provenance_complete"] = _check(
            "provenance_complete", False,
            f"journal unreadable: {exc}")
        return _verdict(runner, checks)
    evals = [r for r in records if r.get("type") == "evaluation"]
    # -- judgment recording market context: some judgment record
    # carries a verdict whose market_state has an anchor block.
    judgments = [r for r in records if r.get("type") == "judgment"]
    with_context = [r for r in judgments
                    if _anchor_of_judgment(r) is not None]
    checks["market_context_recorded"] = _check(
        "market_context_recorded", bool(with_context),
        (f"{len(with_context)} judgment(s) carry market_state.anchor"
         if with_context else "no judgment records market context"))

    # -- desks + anchor present: a desk_swing evaluation exists and
    # a desk_swing judgment's anchor names a side.
    desk_evals = [r for r in evals
                  if r.get("playbook") == "desk_swing"]
    desk_anchor = None
    for rec in judgments:
        if rec.get("playbook") != "desk_swing":
            continue
        anchor = _anchor_of_judgment(rec)
        if anchor is not None and type(anchor.get("side")) is int \
                and anchor.get("side") in (1, -1):
            desk_anchor = anchor
            break
    checks["desks_anchor_present"] = _check(
        "desks_anchor_present",
        bool(desk_evals) and desk_anchor is not None,
        (f"desk_swing evaluations={len(desk_evals)}, judgment anchor "
         f"side={desk_anchor['side']} "
         f"strength={desk_anchor.get('strength')}"
         if desk_anchor is not None
         else f"desk_swing evaluations={len(desk_evals)}, "
              "none with a sided anchor"))

    # -- lifecycle ledger counting: the ledger's evaluated count
    # equals the funnel's own evaluation count (parity — the P2
    # pin), and at least one evaluation was counted.
    try:
        report = lifecycle_report(records)
        ledger = report.get("ledger") or {}
        evaluated = 0
        for row in (ledger.get("by_route") or {}).values():
            evaluated += int(row.get("evaluated", 0) or 0)
        checks["lifecycle_ledger_counting"] = _check(
            "lifecycle_ledger_counting",
            evaluated == len(evals) and evaluated > 0,
            (f"ledger evaluated={evaluated}, "
             f"journal evaluations={len(evals)}"
             if evaluated == len(evals)
             else f"ledger evaluated={evaluated} != journal "
                  f"evaluations={len(evals)}"))
    except Exception as exc:  # noqa: BLE001 - check fails, named
        checks["lifecycle_ledger_counting"] = _check(
            "lifecycle_ledger_counting", False,
            f"ledger build failed: {exc}")

    # -- provenance complete: EVERY record carries commit +
    # dirty_tree + run_id — including records written by EARLIER
    # runs.  The journal is append-only across runs, so a record
    # from a previous run legitimately carries that run's id and
    # that run's commit; "wrong run" is not a failure.  What fails
    # is a record with no provenance at all, a run that wrote no
    # records, or a record stamped with this run's id but a
    # different commit than this run's snapshot.
    run_id = getattr(runner, "_run_id", None)
    try:
        commit = runner._build_commit()
    except Exception:  # noqa: BLE001 - check fails, named
        commit = None
    # Exec5: key-presence only — commit/dirty/run_id=None
    # passed provenance, run_id None matched runner None.
    def _prov_ok(r):
        return isinstance(r, dict) \
            and isinstance(r.get("commit"), str) \
            and bool(r["commit"].strip()) \
            and isinstance(r.get("dirty_tree"), bool) \
            and isinstance(r.get("run_id"), str) \
            and bool(r["run_id"].strip())
    records = [r for r in records if isinstance(r, dict)]
    missing_prov = [r.get("type") for r in records
                    if not _prov_ok(r)]
    this_run = [r for r in records
                if isinstance(run_id, str) and run_id.strip()
                and r.get("run_id") == run_id]
    mismatched = [r.get("type") for r in this_run
                  if r.get("commit") != commit]
    ok = (bool(records) and not missing_prov and bool(this_run)
          and not mismatched)
    if ok:
        detail = (f"{len(records)} records, all carry "
                  f"commit/dirty_tree/run_id; {len(this_run)} "
                  f"from this run {run_id} stamped commit {commit}")
    else:
        detail = (f"{len(records)} records; missing provenance on "
                  f"{missing_prov[:3]}; this run's records: "
                  f"{len(this_run)}; mis-stamped on "
                  f"{mismatched[:3]}")
    checks["provenance_complete"] = _check(
        "provenance_complete", ok, detail)

    return _verdict(runner, checks)


def _verdict(runner, checks: dict) -> dict:
    ok = all(c["ok"] for c in checks.values())
    try:
        commit = runner._build_commit()
    except Exception:  # noqa: BLE001 - verdict still reports
        commit = "unknown"
    snap = None
    try:
        snap = runner._source_snapshot()
    except Exception:  # noqa: BLE001 - verdict still reports
        snap = None
    return {"verdict": "PASS" if ok else "FAIL", "checks": checks,
            "run_id": getattr(runner, "_run_id", None),
            "commit": commit,
            "dirty_tree": (snap or {}).get("dirty_tree")}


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
        return {"equity": 10000.0, "balance": 10000.0,
                "free_margin": 10000.0}

    def order_margin(self, *, volume, price, direction) -> float:
        return float(volume) * 100.0 * float(price) / 500.0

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
    work_dir.mkdir(parents=True, exist_ok=True)
    as_of_ts = pd.Timestamp(as_of, tz="UTC")
    warm = load_frames(as_of_ts, data_dir=data_dir, m1_dir=m1_dir)
    later = load_frames(pd.Timestamp("2026-09-10T04:40:00Z"),
                         data_dir=data_dir, m1_dir=m1_dir)
    feed_tfs = FEED_TFS
    combined = {tf: later[tf] for tf in feed_tfs}
    price = float(warm["M5"]["close"].iloc[-1])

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
