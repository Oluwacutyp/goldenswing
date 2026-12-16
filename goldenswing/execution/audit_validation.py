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
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta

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


_SECRET_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[-_ ]?key|"
    r"authorization|auth|credential|cookie|jwt)\b\s*[:=]\s*\S+"
    r"|\bBearer\s+\S+")


def _clean(value) -> str:
    text = _SECRET_RE.sub("[redacted]", str(value))
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    return " ".join(text.split())[:200]


def _norm_key(key) -> str:
    text = unicodedata.normalize("NFKC", str(key)).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _exact_dict(value) -> bool:
    if type(value) is not dict:
        return False
    seen = set()
    for key in value:
        if type(key) is not str or _norm_key(key) in seen:
            return False
        seen.add(_norm_key(key))
    return True


def _exact_str(value, allowed=None) -> bool:
    return type(value) is str and bool(value.strip()) and (
        allowed is None or value in allowed)


def _materialize(value):
    """(exact-dict rows, junk count) from a list/tuple/generator.

    A generator once exhausted itself in the first category and
    every later category read empty — agreement by starvation.
    Junk rows are counted, never silently dropped."""
    if value is None or type(value) in (str, bytes, dict):
        return [], 1
    try:
        rows = list(value)
    except Exception:  # noqa: BLE001 - junk evidence
        return [], 1
    exact = [r for r in rows if _exact_dict(r)]
    return exact, len(rows) - len(exact)


def _ts(value):
    if type(value) is str:
        if not re.match(r"^\d{4}-\d{2}-\d{2}", value.strip()):
            return None
    elif not isinstance(value, (pd.Timestamp, datetime)):
        return None
    try:
        stamp = pd.Timestamp(value)
    except Exception:  # noqa: BLE001 - unreadable clock
        return None
    if stamp is pd.NaT or pd.isna(stamp):
        return None
    return stamp


def _f(value):
    """Finite exact number or None — bool/inf/NaN/huge/str are
    not prices (inf bars once touched every target)."""
    if type(value) not in (int, float):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _direction(value):
    return value if type(value) is int and value in (1, -1) else None


def _id(value):
    """Join identity: exact non-blank str or exact int, typed so
    1 / "1" / True / None never join to each other."""
    if type(value) is str and value.strip():
        return ("str", value)
    if type(value) is int:
        return ("int", value)
    return None


def _target(value):
    if type(value) not in (list, tuple) or not value:
        return None
    target = _f(value[0])
    return target if target is not None and target > 0 else None


def _bucket(decision: dict | None) -> str:
    """The terminal bucket a candidate's decision falls in."""
    dec = decision if _exact_dict(decision) else {}
    ores = dec.get("order_result")
    # Refusal is terminal: refused+filled is refused, never
    # ordered (the funnel taxonomy, re-derived).
    if _exact_str(dec.get("result"), ("refused",)) \
            or _exact_str(ores, TERMINAL_ORDER_REFUSALS):
        return "refused"
    if _exact_str(ores, ORDERED_RESULTS):
        return "ordered"
    if _exact_str(dec.get("result"), ("registered", "watch")) \
            or _exact_str(dec.get("reason_code"), (
                "path.setup_registered", "path.pullback_watch")):
        return "shelf"
    if dec.get("execution_eligible") is False:
        return "ineligible"
    if _exact_str(ores, ("layer_no_order",)):
        return "no_order"
    return "unresolved"


def _reason_category(reason_code) -> int | None:
    """Local reason-code -> category map (funnel taxonomy).

    8 = hard risk veto (risk.*), 9 = execution / broker failure
    (execution.*). Anything else is not an execution-boundary
    category."""
    code = reason_code if type(reason_code) is str else ""
    if code.startswith("execution."):
        return 9
    if code.startswith("risk."):
        return 8
    return None


def _bars_by_ts(bars):
    rows = []
    seen = set()
    for b in bars:
        ts = _ts(b.get("ts"))
        high, low = _f(b.get("high")), _f(b.get("low"))
        if ts is None or high is None or low is None \
                or high < low or low <= 0 or ts in seen:
            continue
        seen.add(ts)
        rows.append((ts, high, low))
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
    target = _target(targets)
    if target is None or entry is None or stop is None \
            or entry <= 0 or stop <= 0 \
            or (direction == 1 and not stop < entry < target) \
            or (direction == -1 and not target < entry < stop):
        return "unresolved", None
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
        if _exact_str(rtype, ("judgment_audit_event",)) \
                and _exact_str(row.get("kind"),
                               ("missed_opportunity",)):
            if _direction(row.get("direction")) is None \
                    or _f(row.get("move_atr")) is None \
                    or not _exact_str(row.get("bar")):
                continue
            items.append({"kind": "bar_miss",
                          "bar": _clean(row.get("bar")),
                          "direction": row.get("direction"),
                          "move_atr": _f(row.get("move_atr")),
                          "reason_code": _clean(
                              row.get("reason_code") or "")})
            continue
        if not _exact_str(rtype, ("evaluation",)):
            continue
        kind = row.get("kind")
        if _exact_str(kind, ("trigger_event",)):
            if _exact_str(row.get("trigger_stage"),
                          ("expired", "invalidated")):
                items.append({
                    "playbook": "__trigger__",
                    "reason_code": _clean(
                        row.get("reason_code")
                        or "trigger_" + str(row.get("trigger_stage")))})
            continue
        if _exact_str(kind, ("trigger_binding",)):
            continue
        if not _exact_str(row.get("outcome"),
                          ("candidate_emitted",)):
            continue
        decision = row.get("decision")
        if not _exact_dict(decision):
            continue  # died somewhere unrecorded — unmeasurable
        if _bucket(decision) == "ordered":
            continue
        items.append({"ts": row.get("ts"),
                      "playbook": _clean(row.get("playbook") or "?"),
                      "bucket": _bucket(decision),
                      "reason_code": _clean(
                          decision.get("reason_code")
                          or row.get("reason_code")
                          or "no_code_recorded")})
    return items


def _wrong(records, bar_rows):
    items = []
    for row in records:
        if not _exact_str(row.get("type"),
                          ("judgment", "judgment_shadow")):
            continue
        candidate = row.get("candidate")
        judgment = row.get("judgment")
        if not _exact_dict(candidate) or not _exact_dict(judgment):
            continue
        decision = judgment.get("decision")
        if not _exact_str(decision, ("take", "abstain")):
            continue
        ts = _ts(row.get("ts"))
        if ts is None:
            continue
        direction = _direction(candidate.get("direction"))
        entry = _f(candidate.get("entry"))
        stop = _f(candidate.get("stop"))
        targets = candidate.get("targets")
        if direction is None or entry is None \
                or stop is None or _target(targets) is None:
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
                realized = abs(_target(targets) - entry) / stop_dist
        items.append({"ts": row.get("ts"),
                      "playbook": _clean(row.get("playbook") or "?"),
                      "decision": decision,
                      "realized_r": realized,
                      "expected_r": _f(judgment.get("expected_r"))})
    return items


def _weak(records):
    items = []
    for row in records:
        if not _exact_str(row.get("type"),
                          ("judgment", "judgment_shadow")):
            continue
        if not _exact_str(row.get("gate_order_result"),
                          ORDERED_RESULTS):
            continue
        judgment = row.get("judgment")
        structure = judgment.get("structure") \
            if _exact_dict(judgment) else None
        reads = structure.get("reads") if _exact_dict(structure) \
            else None
        if type(reads) is not list:
            continue
        known = {r["name"] for r in reads
                 if _exact_dict(r)
                 and _exact_str(r.get("name"), tuple(KNOWN_READS))
                 and _direction(r.get("direction")) is not None}
        if len(known) > WEAK_MAX_KNOWN_READS:
            continue
        items.append({"ts": row.get("ts"),
                      "playbook": _clean(row.get("playbook") or "?"),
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
    duplicate_ids = set()
    for row in records:
        rtype = row.get("type")
        if _exact_str(rtype, ("signal",)):
            ident = _id(row.get("signal_id"))
            if ident is None:
                continue
            if ident in targets_by_signal:
                duplicate_ids.add(ident)
            targets_by_signal[ident] = row.get("targets")
        elif _exact_str(rtype, ("open",)):
            ident = _id(row.get("alert_id"))
            if ident is None:
                continue
            if ident in opens:
                duplicate_ids.add(ident)
            opens[ident] = row
        elif _exact_str(rtype, ("close",)):
            closes.append(row)
    one_h = timedelta(hours=1)
    for close in closes:
        ident = _id(close.get("alert_id"))
        if ident is None or ident in duplicate_ids:
            continue
        alert_id = close.get("alert_id")
        open_row = opens.get(ident)
        if open_row is None:
            continue
        target = _target(targets_by_signal.get(ident))
        if target is None:
            continue
        open_ts = _ts(open_row.get("ts"))
        exit_ts = _ts(close.get("ts"))
        if open_ts is None or exit_ts is None or exit_ts < open_ts:
            continue
        due = exit_ts + timedelta(hours=PREMATURE_WINDOW_H)
        if now is None or now < due:
            continue
        if not bar_rows or bar_rows[0][0] > open_ts \
                or bar_rows[-1][0] + one_h < due:
            continue
        if close.get("partial_taken") is True:
            continue
        direction = _direction(open_row.get("direction"))
        if direction is None:
            continue
        if _touched(bar_rows, open_ts, exit_ts, direction,
                    target) is not None:
            continue
        hit = _touched(bar_rows, exit_ts, due, direction, target)
        if hit is None:
            continue
        items.append({
            "ticket": open_row.get("ticket")
            if type(open_row.get("ticket")) is int else None,
            "alert_id": alert_id,
            "playbook": _clean(open_row.get("playbook") or "?"),
            "exit_ts": close.get("ts"),
            "exit_price": _f(close.get("exit")),
            "target": target,
            "r_net": _f(close.get("r_net")),
            "minutes_to_target_after_exit": int(max(
                0.0, (hit - exit_ts).total_seconds() // 60))})
    return items


def _execution(records):
    items = []
    for row in records:
        rtype = row.get("type")
        if _exact_str(rtype, ("open",)):
            slippage = _f(row.get("slippage"))
            stop_distance = _f(row.get("stop_distance"))
            intended = _f(row.get("intended_entry"))
            if slippage is None or stop_distance is None \
                    or intended is None:
                continue
            if stop_distance > 0 and intended > 0 \
                    and slippage >= 0 and slippage > \
                    SLIPPAGE_STOP_FRAC * stop_distance:
                items.append({
                    "kind": "fill_differs_from_intent",
                    "ticket": row.get("ticket")
                    if type(row.get("ticket")) is int else None,
                    "alert_id": row.get("alert_id")
                    if _id(row.get("alert_id")) else None,
                    "playbook": _clean(row.get("playbook") or "?"),
                    "intended_entry": intended,
                    "fill_entry": _f(row.get("entry")),
                    "slippage": round(slippage, 4),
                    "slippage_frac_of_stop": round(
                        slippage / stop_distance, 4)})
            continue
        if not _exact_str(rtype, ("evaluation",)) \
                or _exact_str(row.get("kind"), ("trigger_event",
                                                "trigger_binding")):
            continue
        if not _exact_str(row.get("outcome"),
                          ("candidate_emitted",)):
            continue
        decision = row.get("decision")
        if not _exact_dict(decision):
            continue
        bucket = _bucket(decision)
        code = _clean(decision.get("reason_code")
                      or row.get("reason_code")
                      or "no_code_recorded")
        playbook = _clean(row.get("playbook") or "?")
        if bucket == "unresolved":
            items.append({"kind": "unfilled_unaccounted",
                          "ts": row.get("ts"), "playbook": playbook,
                          "reason_code": code})
        elif bucket == "refused":
            category = _reason_category(
                decision.get("reason_code"))
            order_result = decision.get("order_result")
            if category == 9 \
                    or _exact_str(order_result,
                                  TERMINAL_ORDER_REFUSALS):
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
        return ("premature", _id(item.get("alert_id")))
    if category == "execution_failures":
        if item.get("kind") == "fill_differs_from_intent":
            return ("execution-slippage", item.get("ticket")
                if type(item.get("ticket")) is int else None)
        return ("execution-refused", str(item.get("ts")),
                str(item.get("playbook")))
    return (category, str(item.get("ts")), str(item.get("playbook")))


def _compare(category: str, engine_items, independent_items,
             engine_found=None, valid=True):
    """Multiset comparison.  Counts are exact ints: found=True,
    found=1.0 or n=True once agreed with a real count of 1, and
    a missing found defaulted to whatever items claimed."""
    def _count(item):
        n = item.get("n", 1) if _exact_dict(item) else None
        return n if type(n) is int and 1 <= n <= 100000 else None

    counts = [_count(it) for it in engine_items]
    if any(n is None for n in counts) \
            or type(engine_found) is not int or engine_found < 0:
        valid = False
    engine_counter = Counter()
    for it, n in zip(engine_items, counts):
        if n is not None:
            engine_counter[_key(category, it)] += n
    indep_counter = Counter(_key(category, it)
                            for it in independent_items)
    remaining = Counter(indep_counter)
    unreproducible = []
    for it, n in zip(engine_items, counts):
        if n is None:
            unreproducible.append(it)
            continue
        key = _key(category, it)
        for _ in range(n):
            if remaining.get(key, 0) > 0:
                remaining[key] -= 1
            else:
                unreproducible.append(it)
                break
    mismatched = sorted(
        {k for k in set(engine_counter) | set(indep_counter)
         if engine_counter[k] != indep_counter[k]}, key=str)
    agreement = (valid
                 and engine_found == len(independent_items)
                 and engine_found == sum(engine_counter.values())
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
    """Recompute the five categories and compare.

    Agreement is earned, never bare: the audit record must
    carry exactly the five categories, each measured with
    exact-int found/unmeasurable counts (unmeasurable > 0 is
    an incomplete label, not agreement), and the raw evidence
    must be exact-shaped rows — junk, generators starving
    later categories, and damaged/unmeasurable cycles never
    agree."""
    records, junk_records = _materialize(records)
    bar_list, junk_bars = _materialize(bars)
    if now is None and _exact_dict(audit_record):
        now = audit_record.get("now")
    now_ts = _ts(now)
    bar_rows = _bars_by_ts(bar_list)
    if len(bar_rows) != len(bar_list):
        junk_bars += len(bar_list) - len(bar_rows)
    engine_cats = audit_record.get("categories") \
        if _exact_dict(audit_record) else None
    cats_ok = _exact_dict(engine_cats) and set(engine_cats) == {
        "missed_opportunities", "wrong_judgments", "weak_setups",
        "premature_exits", "execution_failures"}
    independent = {
        "missed_opportunities": _missed(records),
        "wrong_judgments": _wrong(records, bar_rows),
        "weak_setups": _weak(records),
        "premature_exits": _premature(records, bar_rows, now_ts),
        "execution_failures": _execution(records),
    }
    has_close = any(_exact_str(r.get("type"), ("close",))
                    for r in records)
    evidence_ok = not junk_records and not junk_bars and cats_ok \
        and (now_ts is not None or not has_close)
    categories = {}
    for name, items in independent.items():
        engine_cat = engine_cats.get(name) if cats_ok else None
        valid = evidence_ok and _exact_dict(engine_cat)
        engine_items = []
        found = None
        if valid:
            valid = _exact_str(engine_cat.get("state"),
                               ("measured",)) \
                and type(engine_cat.get("found")) is int \
                and engine_cat["found"] >= 0 \
                and type(engine_cat.get("unmeasurable")) is int \
                and engine_cat["unmeasurable"] == 0 \
                and type(engine_cat.get("items")) is list
            found = engine_cat.get("found")
            if type(engine_cat.get("items")) is list:
                engine_items = list(engine_cat["items"])
            if name == "missed_opportunities":
                bar_misses = engine_cat.get("bar_misses", [])
                if type(bar_misses) is not list:
                    valid = False
                else:
                    engine_items += [
                        dict(bm, kind="bar_miss")
                        if _exact_dict(bm) else bm
                        for bm in bar_misses]
        categories[name] = _compare(
            name, engine_items, items, engine_found=found,
            valid=valid)
    return {
        "agreement": all(c["agreement"]
                         for c in categories.values()),
        "categories": categories,
    }
