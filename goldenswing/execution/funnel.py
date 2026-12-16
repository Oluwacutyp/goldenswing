"""Decision-funnel records: every evaluation leaves a trace.

Before this module, a playbook that evaluated and found nothing —
or was never called at all, or was called on the WRONG timeframe's
bars — left no candidate-level record.  The journal could say what
happened to the five signals that reached a decision in eight days;
it could not say whether the other playbooks evaluated, starved,
or were miswired.  (The qm_m5 defect — an M5 playbook fed H1 bars
for its entire live life — was invisible precisely because of
this.)

One record per playbook per evaluation event, INCLUDING no-signal
outcomes, written to the journal as ``type == "evaluation"``:

- identity: run_id, commit, config_fingerprint, playbook;
- clock/data: intended_tf (the playbook's native clock),
  actual_input_tf (the frame actually passed — the invariant
  ``intended == actual`` is checkable from the records alone),
  last_bar_ts, data_freshness_s, evaluation_clock;
- outcome: not_eligible / no_setup / candidate_emitted /
  exception (trigger-lifecycle records use kind="trigger_event"
  with a trigger_stage instead);
- candidate (when emitted): direction, entry, stop, targets,
  score + score_components, features;
- decision (when a candidate reached one): result, reason_code,
  floor_result, execution_eligible, order_result — plus, on the
  judgment-shaped routes, the full evidence vector that was
  weighed, so a decision reads as a judgment with its evidence,
  not a bare gate name.

Reason codes are NAMESPACED so the classes can never be conflated
in a census (the Oct 22 journal census was flipped in retelling —
3 gated / 2 below-floor became 2 / 3 — because the classes were
indistinguishable in prose):

- ``gate.*``    binary trade-existence FACTS only (the
  gates-vs-scores law): location (no valid geometry), friction
  (spread/cost blowout), solvency (margin / RiskGuard),
  instrument (symbol/tripwire fact mismatch), data
  (stale/missing bars).
- ``floor.*``   score-floor outcomes: floor.total, floor.component.
- ``regime.*``  regime/scope READINGS (recorded with their values;
  readings, not facts — the judgment-core work can re-weight them
  as evidence later without a journal migration).
- ``direction.*`` directional evidence outcomes (bias conflict,
  score flip — the weighed structure funds the other side).
- ``path.*``    funnel mechanics: trigger not fired, kill switch,
  execute-list narrowing, exceptions, parked watches.
- ``mgmt.*``    post-entry dispositions.

Instrumentation is OBSERVATION-ONLY: emitting a record never
changes a decision (pinned by test: decisions are identical with
the funnel on and off over the same drive).
"""
from __future__ import annotations

#: Evaluation outcomes (playbook_eval records).
OUTCOMES = ("not_eligible", "no_setup", "candidate_emitted",
            "exception", "stamp_proceeding")

#: Trigger lifecycle stages (trigger_event records).
TRIGGER_STAGES = ("armed", "fired", "expired", "invalidated")


# ------------------------------------------------------------------
# Directive §3 reason taxonomy: the TEN decision categories every
# funnel refusal/decision also carries (as ``reason_category``),
# so a census can be stated in the directive's classes without
# losing the finer namespaced code.  Never a generic "rejected".
CATEGORY_NOT_EVALUATED = 1        # not evaluated or not eligible
CATEGORY_NO_SETUP = 2             # no setup recognized
CATEGORY_INVALID_GEOMETRY = 3     # invalid trade geometry
CATEGORY_QUALITY = 4              # contextual evidence / quality
CATEGORY_DIRECTION = 5            # directional disagreement
CATEGORY_REGIME = 6               # regime assessment
CATEGORY_FLOOR = 7                # score / component-floor failure
CATEGORY_HARD_RISK = 8            # hard risk veto
CATEGORY_EXECUTION = 9            # execution / broker failure
CATEGORY_ACCEPTED = 10            # accepted / submitted / filled

_CODE_TO_CATEGORY = {
    # Judgment Core abstention under active authority (promotion,
    # owner decision 2026-11-05): the generic bucket is QUALITY —
    # the core's own reason_category for THIS abstention (quality /
    # direction / regime / invalid geometry) rides the decision
    # record itself and wins over this fallback wherever the route
    # stamps it (the emitter only fills an absent category).
    "judgment.abstain": CATEGORY_QUALITY,
    "gate.location": CATEGORY_INVALID_GEOMETRY,
    "gate.instrument": CATEGORY_INVALID_GEOMETRY,
    # Geometry floor (execution/geometry_floor.py): a setup whose
    # invalidation or target fits inside normal bar noise — invalid
    # trade geometry, refused at decision time before it can
    # become a TAKE.
    "risk.geometry": CATEGORY_INVALID_GEOMETRY,
    "gate.data": CATEGORY_NOT_EVALUATED,
    "gate.friction": CATEGORY_HARD_RISK,
    "risk.friction": CATEGORY_HARD_RISK,
    "gate.solvency": CATEGORY_HARD_RISK,
    "path.cooldown": CATEGORY_HARD_RISK,
    "path.trade_cap": CATEGORY_HARD_RISK,
    "order.duplicate_trigger": CATEGORY_EXECUTION,
    "risk.r_floor": CATEGORY_HARD_RISK,
    "floor.total": CATEGORY_FLOOR,
    "floor.component": CATEGORY_FLOOR,
    "regime.scope": CATEGORY_REGIME,
    "regime.session": CATEGORY_REGIME,
    "regime.news": CATEGORY_REGIME,
    "direction.bias_conflict": CATEGORY_DIRECTION,
    "direction.verdict_conflict": CATEGORY_DIRECTION,
    "direction.flip": CATEGORY_DIRECTION,
    "path.kill_switch": CATEGORY_NOT_EVALUATED,
    "path.paused": CATEGORY_NOT_EVALUATED,
    "path.market_closed": CATEGORY_NOT_EVALUATED,
    "path.execute_list": CATEGORY_NOT_EVALUATED,
    # Phase 2 provenance/scheduler classes: the candidate or the
    # evaluation never legitimately reached a decision (warmup /
    # catch-up / replay provenance, duplicate instance, shadow
    # route, trigger-gated roster scan) — category 1, never a
    # fabricated quality/risk class.
    "path.warmup_ineligible": CATEGORY_NOT_EVALUATED,
    "path.duplicate_instance": CATEGORY_NOT_EVALUATED,
    "path.trigger_not_fired": CATEGORY_NOT_EVALUATED,
    # WS3 (2026-11-04): the scan candidate was registered as a
    # persistent setup instance and armed for trigger routing —
    # still not evaluated for execution by the scan itself.
    "path.setup_registered": CATEGORY_NOT_EVALUATED,
    "path.shadow_route": CATEGORY_NOT_EVALUATED,
    "path.trigger_not_fired": CATEGORY_NOT_EVALUATED,
    "path.manipulation_blocked": CATEGORY_QUALITY,
    "path.pullback_watch": CATEGORY_QUALITY,
    "path.exception": CATEGORY_EXECUTION,
    "path.invalidated": CATEGORY_NOT_EVALUATED,
    "path.binding_no_armed_instances": CATEGORY_NOT_EVALUATED,
    "path.binding_direction_mismatch": CATEGORY_NOT_EVALUATED,
    "path.binding_all_expired": CATEGORY_NOT_EVALUATED,
    "path.binding_shadow_only": CATEGORY_NOT_EVALUATED,
    "path.invalidated_close_rule": CATEGORY_NOT_EVALUATED,
    "path.bias_flip": CATEGORY_NOT_EVALUATED,
    "order.broker_rejected": CATEGORY_EXECUTION,
    "order.invalid_geometry": CATEGORY_INVALID_GEOMETRY,
    # Lane 29 — every order-path refusal carries a code.  Broker
    # retcodes (MQL5 table, mapped in execution/mt5.py) and the
    # runner's own order-path refusals all land in EXECUTION (9),
    # except the sizing-mode veto, which is a hard-risk veto (8):
    # a non-risk sizing mode may evaluate but never places.
    "order.requote": CATEGORY_EXECUTION,
    "order.request_cancelled": CATEGORY_EXECUTION,
    "order.broker_error": CATEGORY_EXECUTION,
    "order.timeout": CATEGORY_EXECUTION,
    "order.invalid_request": CATEGORY_EXECUTION,
    "order.invalid_volume": CATEGORY_EXECUTION,
    "order.invalid_price": CATEGORY_EXECUTION,
    "order.invalid_stops": CATEGORY_EXECUTION,
    "order.trade_disabled": CATEGORY_EXECUTION,
    "order.no_money": CATEGORY_EXECUTION,
    "order.price_changed": CATEGORY_EXECUTION,
    "order.price_off": CATEGORY_EXECUTION,
    "order.invalid_expiration": CATEGORY_EXECUTION,
    "order.order_changed": CATEGORY_EXECUTION,
    "order.too_many_requests": CATEGORY_EXECUTION,
    "order.no_changes": CATEGORY_EXECUTION,
    "order.autotrading_disabled": CATEGORY_EXECUTION,
    "order.client_disabled": CATEGORY_EXECUTION,
    "order.locked": CATEGORY_EXECUTION,
    "order.frozen": CATEGORY_EXECUTION,
    "order.invalid_fill": CATEGORY_EXECUTION,
    "order.no_connection": CATEGORY_EXECUTION,
    "order.only_real": CATEGORY_EXECUTION,
    "order.limit_orders": CATEGORY_EXECUTION,
    "order.limit_volume": CATEGORY_EXECUTION,
    "order.invalid_order": CATEGORY_EXECUTION,
    "order.position_closed": CATEGORY_EXECUTION,
    "order.invalid_close_volume": CATEGORY_EXECUTION,
    "order.close_order_exist": CATEGORY_EXECUTION,
    "order.limit_positions": CATEGORY_EXECUTION,
    "order.reject_cancel": CATEGORY_EXECUTION,
    "order.long_only": CATEGORY_EXECUTION,
    "order.short_only": CATEGORY_EXECUTION,
    "order.close_only": CATEGORY_EXECUTION,
    "order.fifo_close": CATEGORY_EXECUTION,
    "order.hedge_prohibited": CATEGORY_EXECUTION,
    "order.unknown_broker": CATEGORY_EXECUTION,
    "order.no_filling_mode": CATEGORY_EXECUTION,
    "order.symbol_unavailable": CATEGORY_EXECUTION,
    "order.no_tick": CATEGORY_EXECUTION,
    "order.wrong_sided_price": CATEGORY_EXECUTION,
    "order.duplicate_working": CATEGORY_EXECUTION,
    "order.unclassified": CATEGORY_EXECUTION,
    "order.sizing_mode": CATEGORY_HARD_RISK,
    # Audit P0: the degraded-feed refusal at the shared order
    # boundary — the order never left the engine, so it is an
    # execution-stage refusal (category 9), like a broker
    # no-connection refusal.
    "feed.stale": CATEGORY_EXECUTION,
    # Layer lane 2026-12-14: every layer skip carries its exact
    # code — a bare layer_no_order sat the owner out unnamed
    # while hot_scalp filled through a bypass.
    "layer.max_positions": CATEGORY_HARD_RISK,
    "layer.position_gone": CATEGORY_EXECUTION,
    "layer.opposite_direction": CATEGORY_DIRECTION,
    "layer.ceiling": CATEGORY_HARD_RISK,
    "layer.broker_state": CATEGORY_EXECUTION,
    "layer.profit_gate": CATEGORY_HARD_RISK,
    "layer.spec_unreadable": CATEGORY_EXECUTION,
    "layer.sizing_mode": CATEGORY_HARD_RISK,
    "layer.no_pool": CATEGORY_HARD_RISK,
    "layer.headroom": CATEGORY_HARD_RISK,
    "layer.headroom_min_lots": CATEGORY_HARD_RISK,
    "layer.sizing_decline": CATEGORY_HARD_RISK,
    "layer.policy_gate": CATEGORY_HARD_RISK,
    "layer.unclassified": CATEGORY_EXECUTION,
}


#: Order-path results that are TERMINAL REFUSALS: the candidate
#: was analytically accepted at its decision stage but the shared
#: order path refused it (hard-risk veto, margin, sizing, broker
#: geometry).  A record carrying one of these is a REFUSAL in
#: every census, whatever the decision-stage label says.
TERMINAL_ORDER_REFUSALS = ("refused_in_order_path", "rejected")

#: Order-path results that mean an order exists at the broker.
ORDERED_RESULTS = ("filled", "placed_pending", "layer_filled",
                   "layer_pending")


def terminal_decision(decision: dict | None) -> dict | None:
    """Normalize a decision block to TERMINAL semantics.

    Phase 1 records could carry ``result="accepted"`` (the
    decision stage's analytical verdict) together with
    ``order_result="refused_in_order_path"`` — /status counted
    only ``result``, so order-path refusals rendered as
    unaccounted candidates and signal rows read "accepted" for
    trades that were never placed (EC2 run cb9b3fb522b7: 23 of
    32 candidates).  The terminal truth wins: when the order
    path refused, ``result`` becomes ``"refused"`` and the
    analytical verdict is preserved verbatim in
    ``analytical_result`` — the judgment is not erased, it is
    just no longer mistaken for the outcome.  ``reason_code``
    already carries the order-path code at those call sites
    (the stage where the trade actually died, per the §3 exit
    criterion in :func:`category_for_code`); a stale
    ``reason_category`` is dropped so the emitter recomputes it
    from the terminal code.

    Observation-only in the Phase 1 sense: this normalizes the
    RECORD, never the trading decision itself.
    """
    if not isinstance(decision, dict) or not decision:
        return decision if isinstance(decision, dict) else None
    ores = decision.get("order_result")
    if ores in TERMINAL_ORDER_REFUSALS \
            and decision.get("result") != "refused":
        out = dict(decision)
        out["analytical_result"] = decision.get("result")
        out["result"] = "refused"
        out.pop("reason_category", None)
        return out
    return decision


def decision_bucket(decision: dict | None) -> str:
    """The ONE terminal bucket a candidate's decision falls in.

    Every candidate ever emitted lands in exactly one bucket, so
    a census reconciles by construction:
    ``candidates == ordered + refused + ineligible + no_order
    + unresolved + shelf`` — and a nonzero ``unresolved`` is itself
    a reported defect, never a silent gap.

    Rebuild 2026-11-28: the SHELF — a registered setup awaiting
    its trigger (path.setup_registered) or a PullbackWatch park
    (path.pullback_watch) — is a waiting state, not a rejection:
    it must never read as 'ineligible' again.
    """
    dec = decision if isinstance(decision, dict) else {}
    ores = dec.get("order_result")
    # Exec5: refused+filled contradictory record bucketed
    # ordered, refusal erased.  Refusal is terminal.
    if dec.get("result") == "refused" \
            or ores in TERMINAL_ORDER_REFUSALS:
        return "refused"
    if ores in ORDERED_RESULTS:
        return "ordered"
    if dec.get("result") in ("registered", "watch") \
            or dec.get("reason_code") in (
                "path.setup_registered", "path.pullback_watch"):
        return "shelf"
    if dec.get("execution_eligible") is False:
        return "ineligible"
    if ores == "layer_no_order":
        return "no_order"
    return "unresolved"


def verdict_blocks(*, analytical: str,
                     analytical_code: str | None = None,
                     eligible: bool,
                     execution_code: str | None = None,
                     outcome: str = "not_attempted") -> dict:
    """The two-layer verdict every decision record carries
    (owner ruling, 2026-10-23): ANALYTICAL VERDICT and
    EXECUTION ELIGIBILITY are separate layers and must be
    readable at a glance, distinctly.

    - ``analytical_verdict``: the STRATEGY layer's judgment —
      "qualified" (the setup qualified on its own evidence:
      score, components, floor, scenarios), "not_qualified"
      (the strategy layer itself refused it, with its code),
      or "not_evaluated" (provenance/scheduling meant the
      strategy layer never ran — warmup, expired, scan-only).
    - ``execution``: the RISK layer's answer — whether the
      candidate was eligible to reach the broker, the outcome,
      and the risk-layer reason code when refused (solvency,
      friction, margin, lifecycle ineligibility...).

    A correct refusal at a small balance is the risk layer
    doing its job: analytical "qualified" + execution refused
    gate.solvency says exactly that, and must never be readable
    as a strategy failure.  A verdict difference across
    balances would be a defect; an eligibility difference
    without a risk-layer code would be a defect.  Both are
    test-pinned (tests/test_phase2_fixes.py).
    """
    return {
        "analytical_verdict": {
            "verdict": analytical,
            "reason_code": analytical_code},
        "execution": {
            # is-True identity (geo4b): eligible="false" is a
            # truthy string and recorded an ineligible candidate
            # as execution-eligible.
            "eligible": eligible is True,
            "outcome": outcome,
            "reason_code": execution_code},
    }


#: Capability markers stamped on every assessment (Amendment 3,
#: owner clarification 2026-10-23): capabilities the census
#: classifies as NOT live must be marked on the record itself —
#: absent / stale / not-integrated — never silently omitted.
#: Values are census facts (capability-census.md), not opinions.
#:
#: Census-wiring pass (2026-10-23): the unwired families are
#: now consumed on the live MT5 path as RECORDED EVIDENCE via
#: live/census_evidence.py, so the static texts below state the
#: post-wiring fact for a record that carries no census
#: snapshot of its own; when a snapshot IS on the record,
#: :func:`_census_markers` replaces these with the per-record
#: recorded reads.  No family currently carries a judgment
#: read (premium/discount + named-candle taxonomy demoted
#: 2026-12-12, failed confirmation on the full inversion
#: population — execution/census_reads.py); every family is
#: recorded evidence only, and their markers say so with the
#: measured reason.
ASSESSMENT_CAPABILITY_MARKERS = {
    "named_candlestick_taxonomy":
        "integrated — live/candle_taxonomy.py named patterns "
        "are recorded as candle evidence on live-path "
        "evaluation records (no decision weight — failed "
        "confirmation on the full inversion population: levels "
        "+0.44R, inversions -0.05R); no census snapshot "
        "on this record",
    "premium_discount":
        "integrated — live/patterns.py premium_discount() is "
        "consumed on the live path as recorded evidence (no "
        "decision weight — failed confirmation on the full "
        "inversion population: levels +0.35R, inversions "
        "-0.06R); no census snapshot on this record",
    "legacy_smc_block":
        "partially_integrated — live/patterns.py breaker/"
        "mitigation helpers are consumed on the live path as "
        "recorded evidence (no decision weight — re-measured "
        "2026-12-12 with the corrected breaker definition: "
        "breaker below the 0.10R bar on levels, mitigation "
        "failed confirmation); the structure/order-block/FVG "
        "helpers remain unconsumed legacy duplicates (the live "
        "SMC evidence comes from the playbooks and "
        "live/zones.py); no census snapshot on this record",
    "chart_patterns":
        "integrated — features/patterns.py double top/bottom "
        "+ head-and-shoulders are recorded on live-path "
        "evaluation records (no decision weight — active "
        "patterns do not move expectancy); no census snapshot "
        "on this record",
    "relative_strength":
        "integrated — features/relstrength.py vs the DXY "
        "tracker frame is recorded on live-path evaluation "
        "records (no decision weight — unmeasured, no DXY peer "
        "in the replay population); no census snapshot on this "
        "record",
    "engulfing":
        "integrated — the revival/experiments engulfing read "
        "is recorded on live-path evaluation records (no "
        "decision weight — too rare to measure); no census "
        "snapshot on this record",
}


def _census_markers(census: dict) -> dict:
    """Per-record capability markers when the record carries a
    census-evidence snapshot (live/census_evidence.py): each
    wired capability reports what THIS record recorded — the
    flipped, truthful counterpart of the pre-wiring census
    facts.  A snapshot that is present but not recorded
    (warmup/replay, no frame in scope) marks every wired
    capability not_recorded WITH its reason."""
    keys = ("named_candlestick_taxonomy", "premium_discount",
            "legacy_smc_block", "chart_patterns",
            "relative_strength", "engulfing")
    if census.get("status") != "recorded":
        reason = census.get("reason") or "census unavailable"
        return {k: f"not_recorded — {reason}" for k in keys}
    out: dict[str, str] = {}
    candles = census.get("candles") or {}
    tax = candles.get("taxonomy") or []
    names = ", ".join(
        f"{p.get('name')} ({p.get('bars_ago')} bar(s) ago)"
        for p in tax) or "none in the last 10 bars"
    out["named_candlestick_taxonomy"] = (
        "recorded — named candlestick patterns on this record: "
        f"{names}; recorded only, no decision weight (failed "
        "confirmation on the full inversion population)")
    pd_read = census.get("premium_discount") or {}
    if pd_read.get("status") == "recorded":
        out["premium_discount"] = (
            "recorded — premium/discount on this record: "
            f"{pd_read.get('zone')} (EQ {pd_read.get('eq')}); "
            "recorded only, no decision weight (failed "
            "confirmation on the full inversion population)")
    else:
        out["premium_discount"] = (
            "recorded as unavailable — "
            f"{pd_read.get('reason') or 'no read'}")
    brk = census.get("breaker_blocks") or {}
    mit = census.get("mitigation_blocks") or {}
    out["legacy_smc_block"] = (
        "partially_integrated — breaker "
        f"({brk.get('count', 0)}) + mitigation "
        f"({mit.get('count', 0)}) blocks recorded on this "
        "record from live/patterns.py helpers; the structure/"
        "order-block/FVG helpers remain unconsumed legacy "
        "duplicates (live SMC evidence comes from the "
        "playbooks and live/zones.py); recorded only, no "
        "decision weight (re-measured 2026-12-12, corrected "
        "breaker definition: breaker below the 0.10R bar on "
        "levels, mitigation failed confirmation)")
    cp = census.get("chart_patterns") or {}
    active = cp.get("active") or []
    kinds = ", ".join(
        f"{p.get('kind')} ({p.get('status') or 'active'})"
        for p in active) or "none active"
    out["chart_patterns"] = (
        "recorded — classical chart patterns on this record: "
        f"{kinds}; recorded only, no decision weight (active "
        "patterns do not move expectancy)")
    rs = census.get("relative_strength") or {}
    if rs.get("status") == "recorded":
        dol = rs.get("dollar") or {}
        out["relative_strength"] = (
            "recorded — relative strength vs DXY (H1) on this "
            f"record: trend {dol.get('trend')}, percentile "
            f"{dol.get('percentile')}; recorded only, no "
            "decision weight (unmeasured — no DXY peer in the "
            "replay population)")
    else:
        out["relative_strength"] = (
            "recorded as unavailable — "
            f"{rs.get('reason') or 'no peer read'}")
    eng = candles.get("engulfing") or {}
    out["engulfing"] = (
        "recorded — engulfing direction "
        f"{eng.get('direction')} on the last two bars of this "
        "record's frame; recorded only, no decision weight "
        "(too rare to measure)")
    return out

#: The owner's assessment verdict vocabulary (Amendment 3).
ASSESSMENT_VERDICTS = ("signal", "watch", "no-setup", "rejected",
                       "expired")


def assessment_block(*, outcome: str,
                     decision: dict | None = None,
                     evidence: dict | None = None,
                     candidate: dict | None = None,
                     reason: str = "",
                     reason_code: str | None = None,
                     last_bar_ts=None,
                     data_freshness_s=None,
                     overlay: dict | None = None) -> dict:
    """Shape ONE evaluation record's MARKET ASSESSMENT block
    (Amendment 3, owner clarification 2026-10-23).

    The owner reads "signals" as a structured market assessment,
    not a bare BUY/SELL: structure read, HTF context, detected
    evidence with detector + source-bar timestamps, supporting
    vs contradictory evidence as SEPARATE lists (correlated items
    grouped — they are one event, not stacked confirmations),
    competing scenarios, a verdict in the owner's vocabulary
    (signal / watch / no-setup / rejected / expired) and a
    plain-language reason.  Where a route genuinely produces no
    structure read, no scenarios or no evidence, the field says
    so EXPLICITLY (``status: absent / not_produced``) — a missing
    field is a silent gap; a marked field is a fact.  Nothing
    here invents a score or a read: every value is derived from
    the record's own evidence/decision blocks, or marked absent.
    """
    # Exec5: junk evidence/reason shapes crashed assessment.
    ev = evidence if isinstance(evidence, dict) else {}
    dec = decision if isinstance(decision, dict) else {}
    if not isinstance(reason, str):
        reason = ""
    if not isinstance(reason_code, str):
        reason_code = None
    bucket = decision_bucket(dec) if dec else None
    code = reason_code or dec.get("reason_code")
    # --- verdict, in the owner's vocabulary -------------------
    if outcome == "candidate_emitted":
        if bucket == "ordered":
            verdict = "signal"
        elif code in ("path.trigger_not_fired",
                      "path.setup_registered",
                      "path.shadow_route"):
            # Observed-only records (roster sweep / §G shadow):
            # a setup was seen and deliberately not acted on.
            # WS3: a registered setup is still a watch from the
            # scan's seat — its chain unfolds on the lifecycle
            # records, not on this one.
            verdict = "watch"
        elif bucket == "ineligible":
            verdict = ("expired" if code in (
                "gate.data", "path.warmup_ineligible")
                else "rejected")
        elif bucket == "refused":
            verdict = ("expired" if code == "gate.data"
                       else "rejected")
        else:  # no_order / unresolved: observed, not acted on
            verdict = "watch"
    elif outcome == "not_eligible":
        # Stale/warmup provenance reads as expired; a disabled,
        # paused or market-closed evaluation produced no setup —
        # the precise cause rides in reason_text either way.
        verdict = ("expired" if code in (
            "gate.data", "path.warmup_ineligible")
            else "no-setup")
    elif outcome == "stamp_proceeding":
        # Survey 4.3-remainder: the route read the candidate's
        # eligibility stamp and handed it to the executor as
        # evidence — observed-only from this record's seat, the
        # action is on the executor's terminal record.
        verdict = "watch"
    else:  # no_setup / exception / skipped shapes
        verdict = "no-setup"
    # --- plain-language reason --------------------------------
    _rt = dec.get("reason")
    reason_text = (_rt if isinstance(_rt, str) else reason).strip()
    if not reason_text:
        reason_text = {
            "signal": "setup qualified and the order was placed",
            "watch": "candidate observed; no order resulted",
            "no-setup": "evaluation completed; no setup present",
            "rejected": f"refused ({code})" if code
                        else "refused",
            "expired": "candidate expired or warmup-sourced — "
                       "never execution-eligible",
        }[verdict]
    # --- structure read + HTF context --------------------------
    inferred = ev.get("inferred") or {}
    observed = ev.get("observed") or {}
    structure_read: dict = {}
    for key in ("regime", "posture", "journey_state", "alignment"):
        if inferred.get(key) is not None:
            structure_read[key] = inferred[key]
    if ev.get("structure") is not None:
        structure_read["structure"] = ev["structure"]
    if not structure_read:
        structure_read = {
            "status": "absent",
            "note": "this route produces no structure read"}
    htf_context: dict = {}
    if ev.get("d1_bias_context") is not None:
        htf_context["d1_bias_context"] = ev["d1_bias_context"]
    if ev.get("hierarchy") is not None:
        htf_context["hierarchy"] = ev["hierarchy"]
    for key in ("bias_d1", "bias_h4"):
        if observed.get(key) is not None:
            htf_context[key] = observed[key]
    if observed.get("session_bucket") is not None:
        htf_context["session_bucket"] = observed["session_bucket"]
    if not htf_context:
        htf_context = {
            "status": "absent",
            "note": "this route records no HTF context snapshot"}
    # --- detected evidence, itemized ---------------------------
    # Correlation groups: evidence["evidence_groups"] maps a
    # group name to the item texts that are ONE event; invert it
    # so each item carries its group (correlated items must not
    # read as independent confirmations).
    group_of: dict[str, str] = {}
    groups = ev.get("evidence_groups")
    if isinstance(groups, dict):
        for gname, items in groups.items():
            if not isinstance(items, (list, tuple)):
                continue
            for text in items:
                group_of[str(text)] = str(gname)
    prov = ev.get("provenance") or {}
    src_ts = (prov.get("evaluated_bar_ts") or prov.get("touch_ts")
              or (str(last_bar_ts) if last_bar_ts is not None
                  else None))
    detector = ev.get("route") or "route_not_recorded"

    def _items(texts, stance):
        return [{"item": str(t), "stance": stance,
                 "detector": detector,
                 "source_bar_ts": src_ts,
                 "evidence_group": group_of.get(str(t))}
                for t in (texts or [])]

    supporting = list(ev.get("supporting")) \
        if isinstance(ev.get("supporting"), (list, tuple)) else []
    contradictory = list(ev.get("contradictory")) \
        if isinstance(ev.get("contradictory"), (list, tuple)) else []
    evidence_items = (_items(supporting, "supporting")
                      + _items(contradictory, "contradictory"))
    # --- competing scenarios ------------------------------------
    scenarios = dec.get("competing_scenarios")
    if scenarios is None:
        scenarios = {
            "status": "not_produced",
            "note": "this route produces no competing scenarios"}
    # --- capability / freshness markers --------------------------
    markers = dict(ASSESSMENT_CAPABILITY_MARKERS)
    census = ev.get("census")
    if isinstance(census, dict):
        # Census-wiring pass: the record carries the wired
        # detectors' snapshot — markers report THIS record's
        # reads, flipped truthfully from the pre-wiring facts.
        markers.update(_census_markers(census))
    if not ev:
        markers["evidence"] = ("absent — this evaluation produced "
                               "no evidence block")
    elif not {k: v for k, v in ev.items() if k != "census"}:
        # Census-wiring pass: a record whose evidence block is
        # ONLY the census snapshot still produced no ROUTE
        # evidence — this marker speaks about the route's own
        # evidence; the census reads carry their own markers.
        markers["evidence"] = ("absent — this evaluation produced "
                               "no route evidence block (census "
                               "snapshot only)")
    if data_freshness_s is None:
        markers["data_freshness"] = ("not_recorded — no freshness "
                                     "measurement on this record")
    elif code == "gate.data":
        markers["data_freshness"] = (
            f"stale — freshness {data_freshness_s}s was refused "
            "as gate.data")
    block = {
        "verdict": verdict,
        "reason_text": reason_text,
        # The below-floor / hard-line verdict, when the record
        # carries one (decision or candidate): code, plain line
        # and the numbers vs their floors, on the assessment
        # itself.  Absent otherwise — never fabricated.
        **({"floor_verdict": _fv}
           if (_fv := (dec.get("floor_verdict")
                       or (candidate or {}).get(
                           "floor_verdict"))) else {}),
        "structure_read": structure_read,
        "htf_context": htf_context,
        "evidence_items": evidence_items,
        "supporting_evidence": supporting,
        "contradictory_evidence": contradictory,
        "independent_evidence_groups": (
            ev.get("independent_evidence_groups")
            if isinstance(ev.get("independent_evidence_groups"),
                          list) else sorted(group_of)),
        "competing_scenarios": scenarios,
        "capability_markers": markers,
    }
    if overlay:
        for key, value in overlay.items():
            if value is not None:
                block[key] = value
    return block


def category_for_code(code: str | None,
                      result: str | None = None) -> int | None:
    """The directive §3 category (1–10) for a namespaced reason
    code.  A MAPPED code wins over the result label: a decision
    step may accept a candidate whose ORDER is then refused by a
    hard-risk veto (friction, margin) or an order-path gate — the
    category must name the stage where the trade actually died
    (the §3 exit criterion), not the earlier stage it passed.
    With no mapped code, an accepted/ordered result is category
    10; an unmapped refusal returns None (the code itself still
    carries the exact reason — a category is never invented)."""
    if code:
        mapped = _CODE_TO_CATEGORY.get(str(code))
        if mapped is not None:
            return mapped
    if result in ("accepted", "ordered", "layered"):
        return CATEGORY_ACCEPTED
    return None


def classify_reason(reason: str) -> str:
    """Map a legacy free-text refusal reason to its namespaced
    reason code.  Used where the refusal text is produced by a
    shared helper (hard lines, posture, journey); the primary call
    sites pass explicit codes, this is the fallback classifier —
    namespaced conservatively so a mis-map lands in the right
    CLASS even when the exact code is generic."""
    r = str(reason or "")
    low = r.lower()
    # Geometry floor (geo4b): its detail text classified as
    # gate.location, conflating invalid geometry with the
    # location class in every census built on this fallback.
    if "geometry floor" in low or "risk.geometry" in low \
            or "invalid geometry" in low \
            or ("invalidation" in low and "noise" in low):
        return "risk.geometry"
    if r.startswith("asymmetry_floor") or "asymmetry_floor" in low \
            or low.startswith("min_score"):
        return "floor.total"
    if "cost_gate" in low or "friction" in low:
        return "gate.friction"
    if "margin_shield" in low or low.startswith("margin") \
            or "risk_guard" in low or "sizing_decline" in low:
        return "gate.solvency"
    if "session_scope" in low or "session scope" in low:
        return "regime.session"
    if "tripwire" in low:
        # The required-context tripwire class: the XAUUSD vs
        # XAUUSDm symbol mismatch is its canonical member.
        return "gate.instrument"
    if "hunting" in low or "zone_used_up" in low \
            or "zone" in low and "used_up" in low:
        return "gate.location"
    if "posture" in low or "shelved" in low or "churn" in low \
            or "clock float" in low or "stand_aside" in low:
        return "regime.scope"
    if "flip" in low:
        return "direction.flip"
    if "bias" in low or "direction" in low:
        return "direction.bias_conflict"
    if "manipulation" in low:
        return "path.manipulation_blocked"
    if "paused" in low:
        return "path.paused"
    if "market_closed" in low or "market closed" in low:
        return "path.market_closed"
    if "feed stale" in low or "feed degraded" in low:
        return "feed.stale"
    if "playbook_error" in low or "exception" in low:
        return "path.exception"
    return "gate.location"


def evaluation_records(records: list[dict]) -> list[dict]:
    """All funnel evaluation records in a journal read."""
    return [r for r in records if r.get("type") == "evaluation"]


def _new_funnel_slot() -> dict:
    """One empty per-playbook funnel slot (the shape
    :func:`summarize_evaluations` returns per playbook)."""
    return {
        "evaluations": 0, "by_clock": {}, "outcomes": {},
        "candidates": 0, "refusals_by_code": {},
        "refusals_by_category": {},
        "terminal_by_code": {}, "qualified": 0,
        "reached_execution": 0, "orders": {},
        "terminal": {"ordered": 0, "refused": 0, "ineligible": 0,
                     "no_order": 0, "unresolved": 0, "shelf": 0}}


def funnel_fold_record(by_playbook: dict, state: dict,
                       rec: dict) -> None:
    """Fold ONE evaluation record into ``by_playbook`` + ``state``
    (``{"frame_mismatches": int, "trigger_events": dict}``) —
    the per-record body of :func:`summarize_evaluations`,
    factored out so the incremental lifecycle fold
    (``lifecycle_ledger.LedgerFold``) runs the SAME code one
    record at a time instead of a second copy that could
    drift.  Non-evaluation records are ignored; trigger-event
    records count into ``state["trigger_events"]`` only."""
    if rec.get("type") != "evaluation":
        return
    if rec.get("kind") == "trigger_event":
        stage = str(rec.get("trigger_stage") or "?")
        events = state.setdefault("trigger_events", {})
        events[stage] = events.get(stage, 0) + 1
        return
    name = str(rec.get("playbook") or "?")
    slot = by_playbook.setdefault(name, _new_funnel_slot())
    slot["evaluations"] += 1
    clock = str(rec.get("evaluation_clock") or "?")
    slot["by_clock"][clock] = slot["by_clock"].get(clock, 0) + 1
    outcome = str(rec.get("outcome") or "?")
    slot["outcomes"][outcome] = slot["outcomes"].get(outcome, 0) + 1
    if rec.get("intended_tf") and rec.get("actual_input_tf") \
            and rec["intended_tf"] != rec["actual_input_tf"]:
        state["frame_mismatches"] = state.get("frame_mismatches", 0) + 1
    if outcome == "candidate_emitted":
        slot["candidates"] += 1
        dec = terminal_decision(rec.get("decision")) or {}
        # Terminal bucket: candidates reconcile in ONE view —
        # candidates == sum(terminal.values()), always.
        bucket = decision_bucket(dec)
        slot["terminal"][bucket] += 1
        # EVERY bucket's reason code (Runtime Truth item 2):
        # the terminal decision's code wins; the record-level
        # code is the fallback (the native routes stamp the
        # eligibility code at record level).  A candidate with
        # no code anywhere is counted under an explicit
        # "no_code_recorded" key — visible, never silent.
        code = dec.get("reason_code") or rec.get("reason_code") \
            or "no_code_recorded"
        if not isinstance(code, str):
            code = "no_code_recorded"  # Exec5 unhashable crash
        by_code = slot["terminal_by_code"].setdefault(bucket, {})
        by_code[code] = by_code.get(code, 0) + 1
        # Analytical layer (two-layer verdict law): how many
        # candidates the STRATEGY layer qualified, whatever
        # the risk layer then did with them.
        av = dec.get("analytical_verdict") or {}
        if isinstance(av, dict) \
                and av.get("verdict") == "qualified":
            slot["qualified"] += 1
        code = dec.get("reason_code")
        if not isinstance(code, str):
            code = None
        if decision_bucket(dec) == "refused" and code:
            slot["refusals_by_code"][code] = \
                slot["refusals_by_code"].get(code, 0) + 1
            cat = dec.get("reason_category")
            if cat is None:
                cat = category_for_code(
                    code, dec.get("result"))
            if cat is not None:
                slot["refusals_by_category"][cat] = \
                    slot["refusals_by_category"].get(cat, 0) + 1
        if dec.get("execution_eligible") is True:
            slot["reached_execution"] += 1
        ores = dec.get("order_result")
        if isinstance(ores, str) and ores:
            slot["orders"][ores] = slot["orders"].get(ores, 0) + 1


def summarize_evaluations(records: list[dict],
                          registered_names=()) -> dict:
    """Aggregate funnel records into per-playbook funnel counts.

    Returns::

        {"by_playbook": {name: {
            "evaluations": n,                # playbook_eval records
            "by_clock": {clock: n},
            "outcomes": {outcome: n},
            "candidates": n,                 # candidate_emitted
            "refusals_by_code": {code: n},   # decision reason codes
            "terminal_by_code": {bucket: {code: n}},
                        # EVERY terminal bucket's reason codes —
                        # Runtime Truth item 2: ineligible /
                        # no-order / unresolved candidates carry
                        # their codes too, so no candidate class
                        # is a bare count with its reasons nowhere
            "qualified": n,   # candidates whose ANALYTICAL verdict
                        # was "qualified" (strategy layer) —
                        # readable separately from the terminal
                        # bucket, per the two-layer verdict law
            "reached_execution": n,          # execution_eligible
            "orders": {order_result: n}}},
         "not_called": [names with ZERO evaluations — synthesized
                        here, so "never called" is a reported fact,
                        not an absence],
         "frame_mismatches": n,   # intended_tf != actual_input_tf
         "trigger_events": {stage: n}}

    Counts reconcile by construction: for every playbook,
    evaluations == sum(outcomes.values()) and
    candidates == sum(terminal.values()) ==
    sum over buckets of sum(terminal_by_code[bucket].values()).
    """
    by_playbook: dict[str, dict] = {}
    not_called: list[str] = []
    state: dict = {"frame_mismatches": 0, "trigger_events": {}}
    for r in evaluation_records(records):
        funnel_fold_record(by_playbook, state, r)
    frame_mismatches = state["frame_mismatches"]
    trigger_events = state["trigger_events"]
    for name in registered_names:
        if name not in by_playbook:
            not_called.append(str(name))
    totals = {"candidates": 0, "qualified": 0,
              "terminal": {"ordered": 0, "refused": 0,
                           "ineligible": 0, "no_order": 0,
                           "unresolved": 0, "shelf": 0},
              "terminal_by_code": {}}
    for slot in by_playbook.values():
        totals["candidates"] += slot["candidates"]
        totals["qualified"] += slot["qualified"]
        for bucket, n in slot["terminal"].items():
            totals["terminal"][bucket] += n
        for bucket, codes in slot["terminal_by_code"].items():
            agg = totals["terminal_by_code"].setdefault(bucket, {})
            for code, n in codes.items():
                agg[code] = agg.get(code, 0) + n
    return {"by_playbook": by_playbook,
            "not_called": not_called,
            "frame_mismatches": frame_mismatches,
            "trigger_events": trigger_events,
            "totals": totals}
