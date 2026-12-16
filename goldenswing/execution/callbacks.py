"""ExecutionCallbackHandler — the alerts CallbackHandler, implemented.

A Telegram button tap flows:

    alert -> tap -> this handler -> risk pipeline -> result text

- EXECUTE -> size (never-round-up sizer) -> guard check (kill
  switch, latched halts, loss limits, exposure) -> place via the
  live executor (MT5Executor on the Windows host) -> journal "open".
- PAPER   -> the same sizing, placed on the PaperExecutor (no guard
  gate: it is simulation, and its record is labelled source="paper"
  so live and paper statistics never mix).
- SKIP    -> journal "skip" (the setup, judged and declined — data
  for the learning loop).

Every refusal is returned as the reply text with its reason: a guard
saying no is a result, not an error, and it is journalled as a note.
Context the Alert object does not carry (market phase at entry,
playbook, forecaster probability/rank) is supplied by whoever built
the alert via :meth:`register_context` — the live runner does this
for every alert it sends.
"""
from __future__ import annotations

import math
import threading

from ..alerts.callbacks import AlertAction
from .executor import Executor, OrderRequest
from .learning import TradeJournal
from .risk import RiskGuards, SizingResult, SymbolSpec, size_position
from ..live.sizing import size_for_risk

#: alert.kind -> playbook when no richer context was registered.
_KIND_TO_PLAYBOOK = {
    "sweep_reversal": "sweep_reversal",
    "continuation": "trend_continuation",
}

DEFAULT_MAGIC = 260101


class ExecutionCallbackHandler:
    def __init__(self, *, executor: Executor, paper_executor: Executor,
                 guards: RiskGuards, spec: SymbolSpec,
                 journal: TradeJournal, risk_pct: float = 0.01,
                 magic: int = DEFAULT_MAGIC,
                 fixed_lots: float | None = None):
        self.executor = executor
        self.paper_executor = paper_executor
        self.guards = guards
        self.spec = spec
        self.journal = journal
        # Degenerate config refuses at construction, loudly —
        # NaN risk_pct / junk magic once reached sizing/order.
        try:
            self.risk_pct = float(risk_pct)
        except (TypeError, ValueError):
            raise ValueError(f"risk_pct not a number: {risk_pct!r}") \
                from None
        if not math.isfinite(self.risk_pct) \
                or not 0 < self.risk_pct <= 0.10:
            raise ValueError(
                f"risk_pct out of sane range: {risk_pct!r}")
        if isinstance(magic, bool):
            raise ValueError(  # noqa: TRY004 — config refusal, one type
                f"magic not an int: {magic!r}")
        try:
            self.magic = int(magic)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"magic not an int: {magic!r}") from None
        if float(magic) != self.magic or self.magic < 0:
            raise ValueError(f"magic not a non-negative int: {magic!r}")
        # Fixed-size mode (Exness $12 paper loop): every paper trade
        # at exactly ``fixed_lots`` (0.01), ignoring risk_pct.
        # PAPER SIMULATION ONLY: _place ignores fixed lots for live
        # (execute) orders (journal-noted) and sizes them with the
        # dynamic rule. The executor underneath still enforces margin
        # (Exness) / its own rules.
        if fixed_lots is None:
            self.fixed_lots = None
        else:
            try:
                self.fixed_lots = float(fixed_lots)
            except (TypeError, ValueError):
                raise ValueError(
                    f"fixed_lots not a number: {fixed_lots!r}") from None
            if not math.isfinite(self.fixed_lots) \
                    or self.fixed_lots <= 0:
                raise ValueError(
                    f"fixed_lots must be positive finite: {fixed_lots!r}")
        self._context: dict[str, dict] = {}
        # Conc4b duplicate-tap claim: (alert_id, action) ->
        # inflight|done.  A double tap / redelivered
        # callback placed a second order; the claim is
        # taken before placing, rolled back on refusal
        # (a retry after a guard refusal still trades),
        # kept on success.  Bounded, oldest done evicted.
        self._acted: dict[tuple[str, str], str] = {}
        self._acted_lock = threading.Lock()
        # win5b: the per-alert claim does not serialise DIFFERENT
        # alerts — two Execute taps both passed check_new_trade
        # against the same stale open_count (and a halt latching
        # mid-dispatch was invisible to the second) and both
        # placed.  One placement pipeline at a time: the second
        # tap re-reads guards/positions after the first fill.
        self._place_lock = threading.Lock()
        self._place_owner: int | None = None
        self._context_lock = threading.Lock()

    # ------------------------------------------------------------- context
    def register_context(self, alert_id: str, *, phase: str | None = None,
                         playbook: str | None = None,
                         forecaster_prob: float | None = None,
                         forecaster_rank: float | None = None) -> None:
        def _fin(v):
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None
            return f if math.isfinite(f) else None

        # Junk id (unhashable / unbounded) registers nothing —
        # it once crashed the alert path / pinned a huge key.
        if not isinstance(alert_id, str) or not alert_id \
                or len(alert_id) > 256:
            return
        with self._context_lock:
            self._context[alert_id] = {
                "phase": phase if isinstance(phase, str) else None,
                "playbook": playbook
                if isinstance(playbook, str) else None,
                "forecaster_prob": _fin(forecaster_prob),
                "forecaster_rank": _fin(forecaster_rank),
            }
            # Bounded: contexts for alerts never tapped evict
            # oldest.  Under the lock: the eviction pop raced a
            # concurrent register/_context_for (win5b).
            while len(self._context) > 256:
                self._context.pop(next(iter(self._context)))

    def _context_for(self, alert) -> dict:
        with self._context_lock:
            ctx = dict(self._context.get(
                getattr(alert, "alert_id", None), {}))
        return {
            "phase": ctx.get("phase") or "unknown",
            "playbook": ctx.get("playbook")
                        or _KIND_TO_PLAYBOOK.get(alert.kind, "unknown"),
            "forecaster_prob": ctx.get("forecaster_prob"),
            "forecaster_rank": ctx.get("forecaster_rank"),
        }

    # ------------------------------------------------------ CallbackHandler
    def _claim_action(self, action, alert):
        """Claim (alert, action) or return a refusal string."""
        key = (str(getattr(alert, "alert_id", ""))[:128],
               action.value)
        with self._acted_lock:
            # win6b: claims were per (alert, action) — a Skip tap
            # landing while Execute was at the broker logged a
            # skip for a trade that then filled, and a Paper tap
            # queued behind it placed a second book entry.  Any
            # action in flight for this alert blocks the others;
            # a DONE action still only blocks itself (Paper then
            # Skip remains the owner's choice).
            for (old_id, old_action), old_state \
                    in list(self._acted.items()):
                if old_id == key[0] and old_state == "inflight" \
                        and old_action != action.value:
                    return key, (
                        f"⏭ {action.value} already in progress "
                        f"for this alert ({old_action} is acting) "
                        "— duplicate tap ignored, nothing acted "
                        "twice.")
            state = self._acted.get(key)
            if state is not None:
                return key, (
                    f"⏭ {action.value} already "
                    f"{'in progress' if state == 'inflight' else 'done'} "
                    f"for this alert — duplicate tap ignored, "
                    "nothing acted twice.")
            if len(self._acted) >= 1024:
                for old_key, old_state in list(self._acted.items()):
                    if old_state == "done":
                        del self._acted[old_key]
                        break
                else:
                    return key, (
                        f"⛔ {action.value} refused — too many "
                        "actions in flight; nothing acted.")
            self._acted[key] = "inflight"
            return key, None

    def _finish_action(self, key, *, success: bool) -> None:
        with self._acted_lock:
            if success:
                self._acted[key] = "done"
            elif self._acted.get(key) == "inflight":
                del self._acted[key]

    def handle(self, action: AlertAction, alert) -> str:
        try:
            action = AlertAction(action)
        except (TypeError, ValueError):
            return f"unknown action {action!r} — nothing acted"
        if alert is None or not hasattr(alert, "alert_id"):
            return "unknown alert — nothing acted"
        key, refusal = self._claim_action(action, alert)
        if refusal is not None:
            return refusal
        try:
            if action is AlertAction.SKIP:
                ctx = self._context_for(alert)
                try:
                    self.journal.log_skip(
                        alert_id=alert.alert_id,
                        instrument=alert.instrument,
                        mode=alert.mode, direction=alert.direction,
                        score=alert.score, phase=ctx["phase"],
                        playbook=ctx["playbook"])
                except BaseException:  # noqa: BLE001 — claim kept
                    # The skip may have landed before the journal
                    # died (win6b: SystemExit included — it
                    # propagated and released the claim); keep
                    # the claim, never log it twice.
                    self._finish_action(key, success=True)
                    return ("⏭ Skipped — journal write failed; "
                            "duplicate tap blocked.")
                _score = alert.score
                _score_txt = (f"{float(_score):.0f}"
                              if isinstance(_score, (int, float))
                              and not isinstance(_score, bool)
                              and math.isfinite(float(_score))
                              else "unknown")
                text = (f"⏭ Skipped {alert.direction_label} "
                        f"{alert.instrument} "
                        f"(score {_score_txt}) — logged for "
                        "learning.")
                self._finish_action(key, success=True)
                return text
            if action in (AlertAction.EXECUTE, AlertAction.PAPER):
                if self._place_owner == threading.get_ident():
                    # Re-entrant placement from inside place_order:
                    # the outer fill is not on the book yet, so
                    # guards would judge a stale book.
                    self._finish_action(key, success=False)
                    return (f"⛔ {action.value} refused — a "
                            "placement is already in flight on "
                            "this thread; nothing acted twice.")
                with self._place_lock:
                    self._place_owner = threading.get_ident()
                    try:
                        if action is AlertAction.EXECUTE:
                            ok, text, keep = self._place_outcome(
                                self.executor, alert,
                                source="execute", check_guards=True)
                        else:
                            ok, text, keep = self._place_outcome(
                                self.paper_executor, alert,
                                source="paper", check_guards=False)
                    finally:
                        self._place_owner = None
                self._finish_action(key, success=ok or keep)
                return text
            else:  # pragma: no cover - AlertAction is closed
                self._finish_action(key, success=False)
                return f"unknown action {action!r}"
        except BaseException:
            # A failed action releases the claim: the owner can
            # tap again; only a placed order is single-use.
            self._finish_action(key, success=False)
            raise

    # ------------------------------------------------------------- pipeline
    def _place(self, executor: Executor, alert, *, source: str,
               check_guards: bool) -> str:
        return self._place_outcome(
            executor, alert, source=source,
            check_guards=check_guards)[1]

    def _place_outcome(self, executor: Executor, alert, *,
                       source: str,
                       check_guards: bool) -> tuple[bool, str, bool]:
        label = "EXECUTE" if source == "execute" else "PAPER"
        # Geometry/direction validation BEFORE any sizing: a
        # direction-0 alert once placed as SHORT, an inf stop
        # placed at minimum lots with "risk inf", a wrong-side
        # stop/target rode straight to the executor.
        def _fin(v):
            if isinstance(v, bool):
                return None
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None
            return f if math.isfinite(f) else None

        direction = alert.direction
        entry, stop = _fin(alert.entry_ref), _fin(alert.invalidation)
        if direction not in (1, -1) or isinstance(direction, bool):
            return self._refuse(alert, label,
                                "alert direction is not exactly +/-1")
        if not isinstance(alert.instrument, str) \
                or not alert.instrument.strip():
            return self._refuse(alert, label,
                                "alert carries no instrument")
        if entry is None or stop is None or entry <= 0 or stop <= 0:
            return self._refuse(alert, label,
                                "alert entry/stop not finite positive")
        if (direction == 1 and stop >= entry) or \
                (direction == -1 and stop <= entry):
            return self._refuse(alert, label,
                                "alert stop is on the wrong side "
                                "(no valid stop distance)")
        targets = alert.targets
        if not isinstance(targets, (list, tuple)):
            return self._refuse(alert, label,
                                "alert targets are not a list")
        clean_targets = []
        for t in targets:
            ft = _fin(t)
            if ft is None or ft <= 0 or (direction == 1 and ft <= entry) \
                    or (direction == -1 and ft >= entry):
                return self._refuse(
                    alert, label,
                    "alert target corrupt or on the wrong side")
            clean_targets.append(ft)
        risk_distance = abs(entry - stop)
        acct = executor.account_state()
        balance = _fin(getattr(acct, "balance", None))
        if balance is None or balance <= 0:
            return self._refuse(alert, label,
                                "account balance not finite positive")
        ctx = self._context_for(alert)
        # Config re-validated at use (size5a): risk_pct/fixed_lots
        # mutated after construction (5, "0.01", True, 10**400)
        # sized at 500% of balance or crashed the order path.
        # Construction range is the contract; junk refuses named.
        def _sane_pct(v):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return None
            try:
                f = float(v)
            except (OverflowError, ValueError):
                return None
            return f if math.isfinite(f) and 0 < f <= 0.10 else None
        risk_pct = _sane_pct(self.risk_pct)
        if source == "execute":
            # ENFORCEMENT (owner rulings): a live order NEVER uses
            # fixed lots or the retired legacy sizer — only the
            # live dynamic rule, which floors below-minimum sizes
            # at the broker minimum instead of abandoning. A stale
            # fixed-lots knob is IGNORED (journal-noted), never
            # applied and never a reason to miss the trade. Paper
            # simulation keeps its own models in the branches below.
            # Sizing is the risk rule alone (survey 1.7-remainder):
            # the 1.25x forecast_size_mult dial is removed — horizon
            # agreement is evidence, never a sizing multiplier.
            if self.fixed_lots is not None:
                try:
                    self.journal.log_note(
                        f"EXECUTE: fixed lots {self.fixed_lots} "
                        "ignored — live orders use dynamic sizing",
                        alert_id=alert.alert_id,
                        instrument=alert.instrument,
                        action="execute")
                except Exception:  # noqa: BLE001,S110 — advisory
                    pass
            if risk_pct is None:
                return self._refuse(
                    alert, label,
                    "risk_pct config unreadable/out of range "
                    f"({self.risk_pct!r}) — sizing refused")
            result = size_for_risk(
                balance * risk_pct,
                float(risk_distance), self.spec)
            if not result.ok:
                return self._refuse(alert, label, result.verdict)
            sizing = SizingResult(float(result.lots),
                                  float(result.realized_risk), "")
        elif self.fixed_lots is not None:
            # Fixed-size mode: no risk_pct math. Floor to the volume
            # step (never round up); the broker minimum still applies.
            # Mutated fixed_lots/spec re-validated (size5a): inf
            # crashed int(), a huge value emitted past VOLUME_MAX,
            # a NaN step compared False into nonsense lots.
            fixed = self.fixed_lots
            spec_vals = [
                _fin(v) if isinstance(v, (int, float))
                and not isinstance(v, bool) else None
                for v in (getattr(self.spec, f, None) for f in
                          ("volume_min", "volume_max", "volume_step"))]
            if isinstance(fixed, bool) \
                    or not isinstance(fixed, (int, float)) \
                    or _fin(fixed) is None or float(fixed) <= 0 \
                    or any(v is None or v <= 0 for v in spec_vals) \
                    or spec_vals[1] < spec_vals[0]:
                return self._refuse(
                    alert, label,
                    "fixed lots / volume spec unreadable "
                    f"({fixed!r}) — sizing refused")
            vol_min, vol_max, step = spec_vals
            from decimal import ROUND_FLOOR, Decimal
            def _floor_steps(value):
                steps = (Decimal(str(value))
                         / Decimal(str(step))).to_integral_value(
                             rounding=ROUND_FLOOR)
                return float(steps * Decimal(str(step)))
            lots = round(min(_floor_steps(float(fixed)),
                             _floor_steps(vol_max)), 10)
            if lots < vol_min:
                return self._refuse(
                    alert, label,
                    f"fixed lots {fixed} floors below the "
                    f"broker minimum {vol_min}")
            sizing = SizingResult(
                lots, self.spec.money_for_move(risk_distance, lots), "")
        else:
            # Sizing is the risk rule alone (survey 1.7-remainder):
            # horizon agreement is evidence, never a multiplier.
            if risk_pct is None:
                return self._refuse(
                    alert, label,
                    "risk_pct config unreadable/out of range "
                    f"({self.risk_pct!r}) — sizing refused")
            sizing = size_position(balance=balance,
                                   risk_pct=risk_pct,
                                   entry=alert.entry_ref, stop=alert.invalidation,
                                   spec=self.spec)
            if not sizing.ok:
                return self._refuse(alert, label, sizing.reason)
        if check_guards:
            open_risk, unstopped = executor.open_risk(self.spec)
            decision = self.guards.check_new_trade(
                balance=balance, open_risk_money=open_risk,
                new_risk_money=sizing.risk_money,
                open_count=len(executor.positions()),
                unstopped_positions=unstopped)
            if not decision.allowed:
                return self._refuse(alert, label, decision.reason)
        request = OrderRequest(
            symbol=alert.instrument, direction=alert.direction,
            volume=sizing.lots, stop_loss=stop,
            entry_ref=entry, targets=clean_targets,
            atr=alert.atr if _fin(alert.atr) is not None else 0.0, risk_money=sizing.risk_money,
            alert_id=alert.alert_id, bar_index=alert.bar_index,
            magic=self.magic,
            comment=f"GS {alert.alert_id} ({source})")
        # win5b: once place_order is invoked the outcome can be
        # AMBIGUOUS (filled, then the pipe/journal died).  Only an
        # explicit ok=False releases the claim for a retry; every
        # other shape keeps it, so a re-tap can never place a
        # second order on top of a fill nobody recorded.
        try:
            result = executor.place_order(request)
        except BaseException as exc:  # noqa: BLE001 — ambiguous outcome
            # win6b: KeyboardInterrupt included — re-raising it
            # released the claim in handle(), so a re-tap placed
            # a second order on top of a possible fill.
            return False, (
                f"⛔ {label} {alert.instrument} outcome unknown "
                f"({type(exc).__name__}: {exc}) — the order may "
                "have filled; duplicate tap blocked, reconcile "
                "the book before re-tapping."), True
        ok = getattr(result, "ok", None)
        if ok is False:
            return self._refuse(
                alert, label,
                f"executor refused: {getattr(result, 'message', '')}")
        if ok is not True:
            return False, (
                f"⛔ {label} {alert.instrument} outcome unknown "
                "(executor returned no explicit verdict) — "
                "duplicate tap blocked, reconcile the book "
                "before re-tapping."), True
        icon = "✅" if source == "execute" else "📄"
        try:
            text = (f"{icon} {label} {alert.direction_label} "
                    f"{alert.instrument}: {sizing.lots:.2f} lots @ "
                    f"~{entry:,.1f}, stop {stop:,.1f}, risk "
                    f"{sizing.risk_money:,.0f} {acct.currency} "
                    f"(ticket {result.ticket}).")
        except BaseException:  # noqa: BLE001 — fill stands
            # The fill stands whatever reporting does (win6b: a
            # raise here propagated and released the claim).
            return True, (
                f"{icon} {label} {alert.instrument} placed "
                f"(ticket {getattr(result, 'ticket', '?')}) — "
                "report rendering failed; duplicate tap "
                "blocked."), True
        try:
            self.journal.log_open(
                alert_id=alert.alert_id, instrument=alert.instrument,
                mode=alert.mode, playbook=ctx["playbook"],
                phase=ctx["phase"], direction=alert.direction,
                score=alert.score, source=source,
                ticket=result.ticket, entry=entry, stop=stop,
                volume=sizing.lots, risk_money=sizing.risk_money,
                factors=alert.factors,
                forecaster_prob=ctx["forecaster_prob"],
                forecaster_rank=ctx["forecaster_rank"],
                risk_atr=(risk_distance / _fin(alert.atr))
                if _fin(alert.atr) else None)
        except BaseException as exc:  # noqa: BLE001 — fill stands
            # win6b: SystemExit from the journal propagated and
            # released the claim on a placed order.
            text += (f" ⚠️ journal log_open failed "
                     f"({type(exc).__name__}) — order IS placed; "
                     "duplicate tap blocked.")
        return True, text, True

    def _refuse(self, alert, label: str, reason: str):
        """(ok, text, keep_claim): a refusal before any broker
        send releases the claim — a retry may still trade."""
        try:
            self.journal.log_note(
                f"{label} refused: {reason}",
                alert_id=alert.alert_id,
                instrument=alert.instrument, action=label.lower())
        except Exception:  # noqa: BLE001,S110 — refusal returns
            pass
        return False, (f"⛔ {label} {alert.instrument} refused "
                       f"— {reason}"), False
