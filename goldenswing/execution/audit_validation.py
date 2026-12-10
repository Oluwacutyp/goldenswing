"""Independent validation of self-audit labels (audit P5).

The self-audit grades the engine's own labels — a system
grading itself. This module is the second pair of eyes: it
recomputes all five categories from the RAW journal + bars
with its OWN logic, and compares its counts against the
engine's record. A label the independent check cannot
reproduce is flagged UNREPRODUCIBLE — never trusted.

Independence is structural, not decorative:
- this module imports NOTHING from ``self_audit`` or
  ``judgment_validation`` — the engine's grading code is not
  consulted, so a bug in it cannot certify itself;
- the wrong-judgment and premature-exit categories are
  recomputed from the BARS (what price actually did), not
  from the engine's reconciliation records — the engine says
  a judgment was wrong; the bars say whether it was;
- the funnel bucket/class rules used here are re-derived
  locally from the journal taxonomy (an order exists at the
  broker / a refusal is terminal), so the check stands on its
  own two feet.

``validate_labels(records, bars, audit_record, *, now=None)``
returns {"agreement": bool, "categories": {name: {...}}} with,
per category: engine_found, independent_found, agreement,
mismatched keys, unreproducible items (engine items the raw
evidence cannot reproduce), plus both item lists.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import timedelta

import pandas as pd

# ---- journal taxonomy, re-derived locally (see module docstring) ----
ORDERED_RESULTS = ("filled", "placed_pending", "layer_filled",
                   "layer_pending")
TERMINAL_ORDER_REFUSALS = ("refused_in_order_path", "rejected")
KNOWN_READS = frozenset({"displacement", "acceptance",
                         "follow_through", "htf_bias"})
WEAK_MAX_KNOWN_READS = 2
SLIPPAGE_STOP_FRAC = 0.25
PREMATURE_WINDOW_H = 4
JUDGMENT_HORIZON_H = 4
ITEM_LIMIT = 100


def _ts(value):
    if value is None:
        return None
    try:
        stamp = pd.Timestamp(value)
    except (ValueError, TypeError):
        return None
    if pd.isna(stamp):
        return None
    return stamp


def _f(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out):
        return None
    return out


def _bucket(decision: dict | None) -> str:
    """The terminal bucket a candidate's decision falls in."""
    dec = decision or {}
    ores = dec.get("order_result")
    if ores in ORDERED_RESULTS:
        return "ordered"
    if dec.get("result") == "refused" \
            or ores in TERMINAL_ORDER_REFUSALS:
        return "refused"
    if dec.get("result") in ("registered", "watch") \
            or dec.get("reason_code") in (
                "path.setup_registered", "path.pullback_watch"):
        return "shelf"
    if dec.get("execution_eligible") is False:
        return "ineligible"
    if ores == "layer_no_order":
        return "no_order"
    return "unresolved"


def _reason_category(reason_code) -> int | None:
    """Local reason-code -> category map (funnel taxonomy).

    8 = hard risk veto (risk.*), 9 = execution / broker failure
    (execution.*). Anything else is not an execution-boundary
    category."""
    code = str(reason_code or "")
    if code.startswith("execution."):
        return 9
    if code.startswith("risk."):
        return 8
    return None


def _bars_by_ts(bars):
    rows = []
    for b in bars or []:
        ts = _ts(b.get("ts"))
        if ts is None:
            continue
        rows.append((ts, _f(b.get("high")), _f(b.get("low"))))
    rows.sort(key=lambda r: r[0])
    return rows


def _grade_from_bars(bar_rows, ts, direction, entry, stop, targets):
    """Grade one judgment from the bars alone.

    Returns ("lost" | "won" | "unresolved", first_touch_ts).
    A LONG loses when the low reaches the stop before the high
    reaches the target inside the 4h window; it wins when the
    target is reached first. A bar that reaches both is graded
    adverse-first. A window the bars do not cover is
    unresolved — never estimated.
    """
    if not targets:
        return "unresolved", None
    target = float(targets[0])
    horizon_end = ts + timedelta(hours=JUDGMENT_HORIZON_H)
    if not bar_rows or bar_rows[0][0] > ts \
            or bar_rows[-1][0] + timedelta(hours=1) < horizon_end:
        return "unresolved", None
    one_h = timedelta(hours=1)
    for b_ts, high, low in bar_rows:
        if b_ts + one_h <= ts or b_ts >= horizon_end:
            continue
        if direction == 1:
            if low is not None and low <= stop:
                return "lost", b_ts
            if high is not None and high >= target:
                return "won", b_ts
        else:
            if high is not None and high >= stop:
                return "lost", b_ts
            if low is not None and low <= target:
                return "won", b_ts
    return "unresolved", None


# ---------------------------------------------------------- categories

def _missed(records):
    """Setups detected/armed that never became attempts.

    Three journal shapes, mirroring the taxonomy (not the
    engine's code): evaluation records whose candidate died
    before the order path (bucket != ordered — the reason it
    died is the record's own reason code); evaluation records
    of kind trigger_event for armed setups that expired or
    were invalidated; and judgment_audit_event records of
    kind missed_opportunity (a material move nobody
    evaluated at all — the bar-level miss)."""
    items = []
    for row in records:
        rtype = row.get("type")
        if rtype == "judgment_audit_event" \
                and row.get("kind") == "missed_opportunity":
            items.append({"kind": "bar_miss",
                          "bar": row.get("bar"),
                          "direction": row.get("direction"),
                          "move_atr": row.get("move_atr"),
                          "reason_code": row.get("reason_code")})
            continue
        if rtype != "evaluation":
            continue
        kind = row.get("kind")
        if kind == "trigger_event":
            if row.get("trigger_stage") in ("expired",
                                            "invalidated"):
                items.append({
                    "playbook": "__trigger__",
                    "reason_code": str(
                        row.get("reason_code")
                        or "trigger_" + str(row.get("trigger_stage")))})
            continue
        if kind == "trigger_binding":
            continue
        if row.get("outcome") != "candidate_emitted":
            continue
        decision = row.get("decision")
        if not isinstance(decision, dict):
            continue  # died somewhere unrecorded — unmeasurable
        if _bucket(decision) == "ordered":
            continue
        items.append({"ts": row.get("ts"),
                      "playbook": str(row.get("playbook") or "?"),
                      "bucket": _bucket(decision),
                      "reason_code": str(
                          decision.get("reason_code")
                          or row.get("reason_code")
                          or "no_code_recorded")})
    return items


def _wrong(records, bar_rows):
    items = []
    for row in records:
        if row.get("type") not in ("judgment", "judgment_shadow"):
            continue
        candidate = row.get("candidate")
        judgment = row.get("judgment") or {}
        if not isinstance(candidate, dict):
            continue
        decision = judgment.get("decision")
        if decision not in ("take", "abstain"):
            continue
        ts = _ts(row.get("ts"))
        if ts is None:
            continue
        direction = candidate.get("direction")
        entry = _f(candidate.get("entry"))
        stop = _f(candidate.get("stop"))
        targets = candidate.get("targets")
        if direction not in (1, -1) or entry is None \
                or stop is None or not targets:
            continue
        outcome, _hit = _grade_from_bars(
            bar_rows, ts, direction, entry, stop, targets)
        if outcome == "unresolved":
            continue
        wrong = (decision == "take" and outcome == "lost") \
            or (decision == "abstain" and outcome == "won")
        if not wrong:
            continue
        stop_dist = abs(entry - stop)
        realized = None
        if stop_dist > 0:
            if outcome == "lost":
                realized = -1.0
            else:
                realized = abs(float(targets[0]) - entry) / stop_dist
        items.append({"ts": row.get("ts"),
                      "playbook": str(row.get("playbook") or "?"),
                      "decision": decision,
                      "realized_r": realized,
                      "expected_r": judgment.get("expected_r")})
    return items


def _weak(records):
    items = []
    for row in records:
        if row.get("type") not in ("judgment", "judgment_shadow"):
            continue
        if row.get("gate_order_result") not in ORDERED_RESULTS:
            continue
        judgment = row.get("judgment") or {}
        structure = judgment.get("structure") or {}
        reads = structure.get("reads") if isinstance(
            structure, dict) else None
        if not isinstance(reads, list):
            continue
        known = {str(r.get("name") or "") for r in reads
                 if isinstance(r, dict)
                 and str(r.get("name") or "") in KNOWN_READS
                 and r.get("direction") not in (0, None)}
        if len(known) > WEAK_MAX_KNOWN_READS:
            continue
        items.append({"ts": row.get("ts"),
                      "playbook": str(row.get("playbook") or "?"),
                      "known_reads": len(known),
                      "reads_present": sorted(known),
                      "reads_missing": sorted(KNOWN_READS - known)})
    return items


def _touched(bar_rows, ts_lo, ts_hi, direction, target):
    """First bar whose hour overlaps [ts_lo, ts_hi) and reaches
    ``target`` in ``direction``, or None."""
    one_h = timedelta(hours=1)
    for b_ts, high, low in bar_rows:
        if b_ts + one_h <= ts_lo or b_ts >= ts_hi:
            continue
        if direction == 1 and high is not None and high >= target:
            return b_ts
        if direction == -1 and low is not None and low <= target:
            return b_ts
    return None


def _premature(records, bar_rows, now):
    items = []
    targets_by_signal = {}
    opens = {}
    closes = []
    for row in records:
        rtype = row.get("type")
        if rtype == "signal":
            targets_by_signal[str(row.get("signal_id"))] = \
                row.get("targets")
        elif rtype == "open":
            opens[str(row.get("alert_id"))] = row
        elif rtype == "close":
            closes.append(row)
    one_h = timedelta(hours=1)
    for close in closes:
        alert_id = str(close.get("alert_id"))
        open_row = opens.get(alert_id)
        if open_row is None:
            continue
        targets = targets_by_signal.get(alert_id)
        if not targets:
            continue
        open_ts = _ts(open_row.get("ts"))
        exit_ts = _ts(close.get("ts"))
        if open_ts is None or exit_ts is None:
            continue
        due = exit_ts + timedelta(hours=PREMATURE_WINDOW_H)
        if now is None or now < due:
            continue
        if not bar_rows or bar_rows[0][0] > open_ts \
                or bar_rows[-1][0] + one_h < due:
            continue
        if close.get("partial_taken"):
            continue
        direction = int(open_row.get("direction") or 1)
        target = float(targets[0])

        if _touched(bar_rows, open_ts, exit_ts, direction,
                    target) is not None:
            continue  # target reached while held — not premature
        hit = _touched(bar_rows, exit_ts, due, direction, target)
        if hit is None:
            continue
        items.append({
            "ticket": open_row.get("ticket"),
            "alert_id": alert_id,
            "playbook": str(open_row.get("playbook") or "?"),
            "exit_ts": close.get("ts"),
            "exit_price": close.get("exit"),
            "target": target,
            "r_net": close.get("r_net"),
            "minutes_to_target_after_exit": int(max(
                0.0, (hit - exit_ts).total_seconds() // 60))})
    return items


def _execution(records):
    items = []
    for row in records:
        rtype = row.get("type")
        if rtype == "open":
            slippage = _f(row.get("slippage"))
            stop_distance = _f(row.get("stop_distance"))
            intended = _f(row.get("intended_entry"))
            if slippage is None or stop_distance is None \
                    or intended is None:
                continue
            if stop_distance > 0 and slippage > \
                    SLIPPAGE_STOP_FRAC * stop_distance:
                items.append({
                    "kind": "fill_differs_from_intent",
                    "ticket": row.get("ticket"),
                    "alert_id": row.get("alert_id"),
                    "playbook": str(row.get("playbook") or "?"),
                    "intended_entry": intended,
                    "fill_entry": row.get("entry"),
                    "slippage": round(slippage, 4),
                    "slippage_frac_of_stop": round(
                        slippage / stop_distance, 4)})
            continue
        if rtype != "evaluation" \
                or row.get("kind") in ("trigger_event",
                                       "trigger_binding"):
            continue
        if row.get("outcome") != "candidate_emitted":
            continue
        decision = row.get("decision")
        if not isinstance(decision, dict):
            continue
        bucket = _bucket(decision)
        code = str(decision.get("reason_code")
                   or row.get("reason_code") or "no_code_recorded")
        playbook = str(row.get("playbook") or "?")
        if bucket == "unresolved":
            items.append({"kind": "unfilled_unaccounted",
                          "ts": row.get("ts"), "playbook": playbook,
                          "reason_code": code})
        elif bucket == "refused":
            category = _reason_category(
                decision.get("reason_code"))
            order_result = decision.get("order_result")
            if category == 9 \
                    or order_result in TERMINAL_ORDER_REFUSALS:
                items.append({
                    "kind": "refused_at_execution_boundary",
                    "ts": row.get("ts"), "playbook": playbook,
                    "reason_code": code,
                    "reason_category": category,
                    "order_result": order_result})
    return items


# ------------------------------------------------------------- comparison

def _key(category: str, item: dict):
    """The identity a category's items are compared on.

    The engine aggregates missed opportunities by
    (playbook, reason_code), so that is the comparable
    identity there — not the timestamp, which the engine
    does not keep for that category."""
    if category == "missed_opportunities":
        if item.get("kind") == "bar_miss":
            return ("bar_miss", str(item.get("bar")),
                    str(item.get("direction")),
                    str(item.get("move_atr")),
                    str(item.get("reason_code")))
        return ("missed", str(item.get("playbook")),
                str(item.get("reason_code")))
    if category == "premature_exits":
        return ("premature", str(item.get("alert_id")))
    if category == "execution_failures":
        if item.get("kind") == "fill_differs_from_intent":
            return ("execution-slippage", str(item.get("ticket")))
        return ("execution-refused", str(item.get("ts")),
                str(item.get("playbook")))
    return (category, str(item.get("ts")), str(item.get("playbook")))


def _compare(category: str, engine_items, independent_items,
             engine_found=None):
    """Compare one category's engine items against the
    independent recompute, as multisets of keys.

    The engine aggregates some categories (missed carries an
    ``n`` per item), so the comparison repeats each engine
    item ``n`` times. Agreement needs the counts to match AND
    every engine item to be reproducible from the raw
    evidence. An engine item with no independent counterpart
    is unreproducible — flagged, never trusted."""
    engine_counter = Counter()
    for it in engine_items:
        n = it.get("n", 1)
        n = n if isinstance(n, int) and n > 0 else 1
        engine_counter[_key(category, it)] += n
    indep_counter = Counter(_key(category, it)
                            for it in independent_items)
    if engine_found is None:
        engine_found = sum(engine_counter.values())
    remaining = Counter(indep_counter)
    unreproducible = []
    for it in engine_items:
        key = _key(category, it)
        n = it.get("n", 1)
        n = n if isinstance(n, int) and n > 0 else 1
        for _ in range(n):
            if remaining.get(key, 0) > 0:
                remaining[key] -= 1
            else:
                unreproducible.append(it)
                break
    mismatched = sorted(
        {k for k in set(engine_counter) | set(indep_counter)
         if engine_counter[k] != indep_counter[k]}, key=str)
    agreement = (engine_found == len(independent_items)
                 and not unreproducible and not mismatched)
    return {
        "engine_found": engine_found,
        "independent_found": len(independent_items),
        "agreement": agreement,
        "mismatched": mismatched,
        "unreproducible": unreproducible,
        "engine_items": engine_items,
        "independent_items": independent_items,
    }


def validate_labels(records, bars, audit_record, *, now=None):
    """Recompute the five self-audit categories from the raw
    journal + bars and compare against the engine's record.

    ``audit_record`` is the dict the engine's audit cycle
    returned (its ``categories`` block). ``now`` is the
    decision instant (defaults to the record's own ``now``).
    A category agrees only when the engine's count matches
    the independent count AND every engine item is
    reproducible from the raw evidence. Unreproducible items
    are flagged, never trusted.
    """
    if now is None:
        now = _ts(audit_record.get("now"))
    bar_rows = _bars_by_ts(bars)
    engine_cats = audit_record.get("categories") or {}
    independent = {
        "missed_opportunities": _missed(records),
        "wrong_judgments": _wrong(records, bar_rows),
        "weak_setups": _weak(records),
        "premature_exits": _premature(records, bar_rows, now),
        "execution_failures": _execution(records),
    }
    categories = {}
    for name, items in independent.items():
        engine_cat = engine_cats.get(name) or {}
        engine_items = list(engine_cat.get("items") or [])
        if name == "missed_opportunities":
            # The engine keeps bar-level misses on a separate
            # list; they are part of the same category's count.
            engine_items += [
                dict(bm, kind="bar_miss")
                for bm in engine_cat.get("bar_misses") or []]
        categories[name] = _compare(
            name, engine_items, items,
            engine_found=engine_cat.get("found"))
    return {
        "agreement": all(c["agreement"] for c in categories.values()),
        "categories": categories,
    }
