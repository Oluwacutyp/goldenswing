"""Placement-risk evidence: one hash-bound pre-placement risk verdict.

Rehearsal proves a request can be shaped; terminal evidence proves
what a terminal said.  Neither binds the *placement decision* itself:
geometry against the 1.50R floor, quote binding, spread/stops/freeze
distance, volume grid, margin, and the risk already committed by the
open and pending book.  This organ evaluates a declared placement
intent against a declared account/symbol/tick/book snapshot and emits
a manifest whose verdict is ``evidence_ready`` only when every check
passes, ``blocked`` with named findings otherwise.

The manifest embeds its sanitized inputs and their hash.
``verify_manifest`` does not trust the manifest's own arithmetic: it
requires the exact field set, recomputes the whole manifest from the
embedded inputs, and compares every field.  A rehashed forgery --
edited R, risk, environment or findings -- fails recomputation.

It places nothing.  ``live_allowed`` and ``promotion_authorized``
are always False: forecast, terminal and human gates own promotion.
Inputs are never defaulted and never coerced: a missing, mistyped,
non-finite or out-of-bound field is a named finding, not a silent
zero, and string numbers are refused, not parsed.
"""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, localcontext

SCHEMA = "goldenswing-placement-risk/1"
MIN_R = Decimal("1.50")
_SIDES = {"long", "short"}
_KINDS = {"market", "limit", "stop"}
_ENVIRONMENTS = {"demo", "real", "contest"}
_VERDICTS = {"evidence_ready", "blocked"}
_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_MAX_ADJUSTED = 15  # |value| < 1e16 and >= 1e-15 when nonzero
_MAX_BOOK = 512

# Strict snapshot schema: section -> {field: kind}.  Anything outside
# this is a named extra field; anything mistyped becomes None in the
# sanitized inputs and a named finding in the verdict.
_SCHEMA = {
    "intent": {"side": "str", "kind": "str", "entry": "num",
               "stop": "num", "target": "num", "volume": "num"},
    "account": {"environment": "str", "balance": "num",
                "equity": "num", "margin_free": "num"},
    "symbol": {"name": "str", "point": "num", "tick_size": "num",
               "tick_value": "num", "volume_min": "num",
               "volume_max": "num", "volume_step": "num",
               "trade_stops_level": "num", "trade_freeze_level": "num",
               "margin_per_lot": "num"},
    "tick": {"bid": "num", "ask": "num"},
    "book": {"open_positions": "positions",
             "pending_orders": "positions"},
    "limits": {"max_risk_pct": "num", "max_open_risk_pct": "num",
               "max_positions": "int", "max_spread_points": "num"},
}
_POSITION_SCHEMA = {"id": "id", "risk_money": "num", "stopped": "bool"}

_MANIFEST_FIELDS = {
    "schema", "verdict", "environment", "symbol", "side", "kind",
    "entry", "stop", "target", "volume", "risk_distance",
    "reward_distance", "r_multiple", "min_r", "spread_points",
    "risk_money", "margin_required", "committed_risk_money",
    "open_risk_money", "pending_risk_money", "unstopped_count",
    "slots_used", "balance", "equity", "margin_free", "findings",
    "inputs", "inputs_hash", "live_allowed", "promotion_authorized",
    "placed", "manifest_hash",
}


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _dec(value):
    """Strict Decimal: real int/float only, finite, bounded magnitude.

    Strings, bools, NaN/Infinity and absurd exponents are refused
    (None), never parsed, clamped or defaulted.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        out = Decimal(str(value))
    except Exception:
        return None
    if not out.is_finite():
        return None
    if out != 0 and not (-_MAX_ADJUSTED <= out.adjusted()
                         <= _MAX_ADJUSTED):
        return None
    return out


def _clean_num(value):
    out = _dec(value)
    return float(out) if out is not None else None


def _clean_positions(value):
    if not isinstance(value, list) or len(value) > _MAX_BOOK:
        return None
    cleaned = []
    for row in value:
        if not isinstance(row, dict):
            cleaned.append(None)
            continue
        entry = {}
        for field, kind in _POSITION_SCHEMA.items():
            raw = row.get(field)
            if kind == "id":
                entry[field] = raw if isinstance(raw, (int, str)) \
                    and not isinstance(raw, bool) \
                    and str(raw) != "" and len(str(raw)) <= 64 else None
            elif kind == "bool":
                entry[field] = raw if isinstance(raw, bool) else None
            else:
                entry[field] = _clean_num(raw)
        extra = sorted(str(k) for k in row
                       if k not in _POSITION_SCHEMA and k != "_extra")
        prior = row.get("_extra")
        if isinstance(prior, list):
            extra = sorted(set(extra) | {str(x)[:80] for x in prior
                                         if isinstance(x, str)})
        if extra:
            entry["_extra"] = extra[:8]
        cleaned.append(entry)
    return cleaned


def _sanitize(snapshot):
    """Known fields only, JSON-safe values only; extras named.

    The sanitized form is what the manifest embeds and what verify
    recomputes from, so build and verify see identical inputs.
    """
    inputs = {}
    extras = []
    if not isinstance(snapshot, dict):
        return inputs, ["snapshot_not_object"]
    declared = snapshot.get("extra_fields")
    if isinstance(declared, list):
        extras.extend(str(x)[:80] for x in declared[:32]
                      if isinstance(x, str))
    for key in snapshot:
        if key not in _SCHEMA and key != "extra_fields":
            extras.append(str(key)[:80])
    for section, fields in _SCHEMA.items():
        raw = snapshot.get(section)
        if not isinstance(raw, dict):
            inputs[section] = None
            continue
        cleaned = {}
        for key in raw:
            if key not in fields:
                extras.append(f"{section}.{key}"[:80])
        for field, kind in fields.items():
            value = raw.get(field)
            if kind == "num":
                cleaned[field] = _clean_num(value)
            elif kind == "int":
                cleaned[field] = value if isinstance(value, int) \
                    and not isinstance(value, bool) \
                    and abs(value) <= 10 ** 6 else None
            elif kind == "str":
                cleaned[field] = value if isinstance(value, str) \
                    and len(value) <= 64 else None
            elif kind == "positions":
                cleaned[field] = _clean_positions(value)
        inputs[section] = cleaned
    inputs["extra_fields"] = sorted(set(extras))
    return inputs, []


def build_manifest(snapshot) -> dict:
    """Evaluate one placement intent; never place, never promote."""
    inputs, findings = _sanitize(snapshot)
    for extra in inputs.get("extra_fields", []):
        findings.append(f"extra_field:{extra}")

    def section(name):
        value = inputs.get(name)
        if not isinstance(value, dict):
            findings.append(f"{name}_not_object")
            return {}
        return value

    intent, account = section("intent"), section("account")
    symbol, tick = section("symbol"), section("tick")
    book, limits = section("book"), section("limits")

    side, kind = intent.get("side"), intent.get("kind")
    if side not in _SIDES:
        findings.append("side_unknown")
    if kind not in _KINDS:
        findings.append("kind_unknown")
    entry, stop, target = (_dec(intent.get("entry")),
                           _dec(intent.get("stop")),
                           _dec(intent.get("target")))
    volume = _dec(intent.get("volume"))
    for name, value in (("entry", entry), ("stop", stop),
                        ("target", target), ("volume", volume)):
        if value is None or value <= 0:
            findings.append(f"intent_{name}_invalid")

    environment = account.get("environment")
    if environment not in _ENVIRONMENTS:
        findings.append("account_environment_unknown")
    balance, equity = _dec(account.get("balance")), _dec(account.get("equity"))
    margin_free = _dec(account.get("margin_free"))
    # Zero balance/equity blocks: budget checks are never gated off.
    for name, value in (("balance", balance), ("equity", equity)):
        if value is None or value <= 0:
            findings.append(f"account_{name}_invalid")
    if margin_free is None or margin_free < 0:
        findings.append("account_margin_free_invalid")
    if None not in (margin_free, equity) and margin_free > equity:
        findings.append("margin_free_above_equity")

    point = _dec(symbol.get("point"))
    tick_size = _dec(symbol.get("tick_size"))  # required, never defaulted
    tick_value = _dec(symbol.get("tick_value"))
    vol_min, vol_max = _dec(symbol.get("volume_min")), _dec(symbol.get("volume_max"))
    vol_step = _dec(symbol.get("volume_step"))
    stops_level = _dec(symbol.get("trade_stops_level"))
    freeze_level = _dec(symbol.get("trade_freeze_level"))
    margin_per_lot = _dec(symbol.get("margin_per_lot"))
    for name, value in (("point", point), ("tick_size", tick_size),
                        ("tick_value", tick_value),
                        ("volume_min", vol_min), ("volume_max", vol_max),
                        ("volume_step", vol_step),
                        ("trade_stops_level", stops_level),
                        ("trade_freeze_level", freeze_level),
                        ("margin_per_lot", margin_per_lot)):
        if value is None or value < 0 or (name in
                ("point", "tick_size", "tick_value", "volume_min",
                 "volume_max", "volume_step", "margin_per_lot")
                and value == 0):
            findings.append(f"symbol_{name}_invalid")
    if None not in (point, tick_size) and point > 0 and tick_size > 0:
        with localcontext() as ctx:
            ctx.prec = 50
            if tick_size < point or tick_size % point != 0:
                findings.append("tick_size_not_point_multiple")
    name = symbol.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        findings.append("symbol_name_invalid")

    bid, ask = _dec(tick.get("bid")), _dec(tick.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask < bid:
        findings.append("tick_invalid")
    spread = (ask - bid) if bid is not None and ask is not None else None

    max_risk_pct = _dec(limits.get("max_risk_pct"))
    max_open_risk_pct = _dec(limits.get("max_open_risk_pct"))
    max_positions = limits.get("max_positions")
    max_spread_points = _dec(limits.get("max_spread_points"))
    if max_risk_pct is None or not (0 < max_risk_pct <= Decimal("0.10")):
        findings.append("limit_max_risk_pct_invalid")
    if max_open_risk_pct is None or not (0 < max_open_risk_pct <= Decimal("1")):
        findings.append("limit_max_open_risk_pct_invalid")
    if not isinstance(max_positions, int) or max_positions <= 0:
        findings.append("limit_max_positions_invalid")
        max_positions = None
    if max_spread_points is None or max_spread_points < 0:
        findings.append("limit_max_spread_points_invalid")

    # Book aggregates are recomputed from identified rows, never
    # trusted: duplicate ids (double-count) and unstopped rows named.
    def book_side(field):
        rows = book.get(field)
        if rows is None:
            findings.append(f"book_{field}_invalid")
            return None, 0, 0
        total, unstopped, seen = Decimal(0), 0, set()
        for row in rows:
            if not isinstance(row, dict) or row.get("_extra"):
                findings.append(f"book_{field}_row_invalid")
                continue
            rid, risk, stopped = (row.get("id"),
                                  _dec(row.get("risk_money")),
                                  row.get("stopped"))
            if rid is None or risk is None or risk < 0 \
                    or not isinstance(stopped, bool):
                findings.append(f"book_{field}_row_invalid")
                continue
            if str(rid) in seen:
                findings.append(f"book_duplicate_id:{field}")
            seen.add(str(rid))
            total += risk
            if not stopped:
                unstopped += 1
        return total, unstopped, len(rows)

    open_risk, open_unstopped, open_count = book_side("open_positions")
    pending_risk, pend_unstopped, pend_count = book_side("pending_orders")
    unstopped = open_unstopped + pend_unstopped
    slots_used = open_count + pend_count

    # Geometry: directional distances, R against the frozen floor.
    # Floor compared by exact multiplication, never rounded division.
    risk_distance = reward_distance = r_multiple = None
    if None not in (entry, stop, target) and side in _SIDES:
        if side == "long":
            risk_distance, reward_distance = entry - stop, target - entry
        else:
            risk_distance, reward_distance = stop - entry, entry - target
        if risk_distance <= 0:
            findings.append("stop_wrong_side")
        if reward_distance <= 0:
            findings.append("target_wrong_side")
        if risk_distance > 0 and reward_distance > 0:
            with localcontext() as ctx:
                ctx.prec = 50
                r_multiple = reward_distance / risk_distance
                if reward_distance < MIN_R * risk_distance:
                    findings.append(
                        f"r_below_floor:{r_multiple:.6f}<{MIN_R}")

    # On-tick grid for every price the broker would have to accept.
    if tick_size is not None and tick_size > 0:
        with localcontext() as ctx:
            ctx.prec = 50
            for label, price in (("entry", entry), ("stop", stop),
                                 ("target", target), ("bid", bid),
                                 ("ask", ask)):
                if price is not None and price % tick_size != 0:
                    findings.append(f"{label}_off_tick_grid")

    # Quote binding: market entry is the quote; pending entry sits on
    # the correct side of it.  A far-away "market" price is fiction.
    if None not in (entry, bid, ask) and side in _SIDES \
            and kind in _KINDS:
        if kind == "market":
            if not (bid <= entry <= ask):
                findings.append("market_entry_not_at_quote")
        elif kind == "limit":
            wrong = entry >= ask if side == "long" else entry <= bid
            if wrong:
                findings.append("pending_wrong_side_of_quote")
        else:  # stop
            wrong = entry <= ask if side == "long" else entry >= bid
            if wrong:
                findings.append("pending_wrong_side_of_quote")

    # Broker distance rules, in points from the relevant quote, for
    # pending entry and for stop/target alike (stops + freeze).
    if spread is not None and point:
        if (max_spread_points is not None
                and spread / point > max_spread_points):
            findings.append(
                f"spread_above_limit:{spread / point:.1f}pts")
    if None not in (bid, ask, point) and point > 0 and side in _SIDES:
        quote = ask if side == "long" else bid
        checks = [("stop", stop), ("target", target)]
        if kind in ("limit", "stop"):
            checks.append(("entry", entry))
        for label, price in checks:
            if price is None:
                continue
            distance_points = abs(price - quote) / point
            if stops_level is not None \
                    and distance_points < stops_level:
                findings.append(
                    f"{label}_inside_stops_level:"
                    f"{distance_points:.1f}pts")
            if freeze_level is not None \
                    and distance_points < freeze_level:
                findings.append(
                    f"{label}_inside_freeze_level:"
                    f"{distance_points:.1f}pts")
    if None not in (stop, entry, point) and point > 0 \
            and stops_level is not None:
        if abs(entry - stop) / point < stops_level:
            findings.append("stop_inside_stops_level")

    # Volume grid: min/max/step exact on Decimal, never rounded up.
    if None not in (volume, vol_min, vol_max, vol_step) and vol_step > 0:
        if volume < vol_min:
            findings.append("volume_below_min")
        if volume > vol_max:
            findings.append("volume_above_max")
        with localcontext() as ctx:
            ctx.prec = 50
            if (volume - vol_min) % vol_step != 0:
                findings.append("volume_off_step_grid")

    # Money risk + margin + committed-book budget, against equity.
    risk_money = margin_required = None
    if None not in (risk_distance, tick_size, tick_value, volume) \
            and risk_distance > 0 and tick_size > 0:
        with localcontext() as ctx:
            ctx.prec = 50
            risk_money = risk_distance / tick_size * tick_value * volume
    if None not in (margin_per_lot, volume):
        margin_required = margin_per_lot * volume
    if risk_money is not None and equity is not None and equity > 0 \
            and max_risk_pct is not None:
        if risk_money > equity * max_risk_pct:
            findings.append(
                f"risk_above_budget:{risk_money:.2f}>"
                f"{equity * max_risk_pct:.2f}")
    committed = None
    if None not in (open_risk, pending_risk, risk_money):
        committed = open_risk + pending_risk + risk_money
        if equity is not None and equity > 0 \
                and max_open_risk_pct is not None \
                and committed > equity * max_open_risk_pct:
            findings.append(
                f"committed_risk_above_limit:{committed:.2f}>"
                f"{equity * max_open_risk_pct:.2f}")
    if margin_required is not None and margin_free is not None \
            and margin_required > margin_free:
        findings.append(
            f"margin_above_free:{margin_required:.2f}>{margin_free:.2f}")
    if unstopped > 0:
        findings.append(f"unstopped_book:{unstopped}")
    if max_positions is not None and slots_used >= max_positions:
        findings.append(f"slots_full:{slots_used}/{max_positions}")

    def money(value):
        return round(float(value), 2) if value is not None else None

    def num(value):
        return float(value) if value is not None else None

    body = {
        "schema": SCHEMA,
        "verdict": "blocked" if findings else "evidence_ready",
        "environment": environment if environment in _ENVIRONMENTS
        else None,
        "symbol": name if isinstance(name, str)
        and _NAME_RE.match(name) else None,
        "side": side if side in _SIDES else None,
        "kind": kind if kind in _KINDS else None,
        "entry": num(entry), "stop": num(stop),
        "target": num(target), "volume": num(volume),
        "risk_distance": num(risk_distance),
        "reward_distance": num(reward_distance),
        "r_multiple": round(float(r_multiple), 6)
        if r_multiple is not None else None,
        "min_r": float(MIN_R),
        "spread_points": round(float(spread / point), 3)
        if spread is not None and point else None,
        "risk_money": money(risk_money),
        "margin_required": money(margin_required),
        "committed_risk_money": money(committed),
        "open_risk_money": money(open_risk),
        "pending_risk_money": money(pending_risk),
        "unstopped_count": unstopped,
        "slots_used": slots_used,
        "balance": money(balance), "equity": money(equity),
        "margin_free": money(margin_free),
        "findings": sorted(set(findings)),
        "inputs": inputs,
        "inputs_hash": _hash(inputs),
        "live_allowed": False,
        "promotion_authorized": False,
        "placed": False,
    }
    body["manifest_hash"] = _hash(body)
    return body


def _finite_tree(value, depth=0) -> bool:
    if depth > 12:
        return False
    if isinstance(value, float):
        return value == value and value not in (float("inf"),
                                                float("-inf"))
    if isinstance(value, dict):
        return all(isinstance(k, str) and _finite_tree(v, depth + 1)
                   for k, v in value.items())
    if isinstance(value, list):
        return all(_finite_tree(v, depth + 1) for v in value)
    return value is None or isinstance(value, (str, int, bool))


def verify_manifest(manifest) -> dict:
    """Recompute everything from the embedded inputs; trust nothing.

    Exact field set, closed verdict vocabulary, finite JSON-safe
    values, inputs hash, manifest hash, and full recomputation of
    geometry/risk/budget/committed/margin from the bound snapshot.
    """
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"],
                "verdict": None}
    findings = []
    keys = set(manifest)
    for missing in sorted(_MANIFEST_FIELDS - keys):
        findings.append(f"manifest_field_missing:{missing}")
    for extra in sorted(keys - _MANIFEST_FIELDS):
        findings.append(f"manifest_field_extra:{extra}")
    if not _finite_tree(manifest):
        findings.append("manifest_non_finite_or_unserializable")
        return {"ok": False, "findings": sorted(set(findings)),
                "verdict": None}
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    if manifest.get("verdict") not in _VERDICTS:
        findings.append("verdict_unknown")
    if manifest.get("promotion_authorized") is not False:
        findings.append("promotion_claimed")
    if manifest.get("live_allowed") is not False:
        findings.append("live_allowed_claimed")
    if manifest.get("placed") is not False:
        findings.append("placed_claimed")
    if manifest.get("verdict") == "evidence_ready" \
            and manifest.get("findings"):
        findings.append("ready_with_findings")
    inputs = manifest.get("inputs")
    if not isinstance(inputs, dict):
        findings.append("inputs_missing")
    elif manifest.get("inputs_hash") != _hash(inputs):
        findings.append("inputs_hash_mismatch")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    try:
        if manifest.get("manifest_hash") != _hash(body):
            findings.append("manifest_hash_mismatch")
    except (ValueError, TypeError):
        findings.append("manifest_unhashable")
    if isinstance(inputs, dict):
        recomputed = build_manifest(inputs)
        for field in sorted(_MANIFEST_FIELDS - {"manifest_hash"}):
            if manifest.get(field) != recomputed.get(field):
                findings.append(f"recompute_mismatch:{field}")
    return {"ok": not findings, "findings": sorted(set(findings)),
            "verdict": manifest.get("verdict")
            if manifest.get("verdict") in _VERDICTS else None}
