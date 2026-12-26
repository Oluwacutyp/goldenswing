"""Placement-risk evidence: one hash-bound pre-placement risk verdict.

Rehearsal proves a request can be shaped; terminal evidence proves
what a terminal said.  Neither binds the *placement decision* itself:
geometry against the 1.50R floor, spread/stops/freeze distance,
volume grid, margin, and the risk already committed by the open and
pending book.  This organ evaluates a declared placement intent
against a declared account/symbol/tick/book snapshot and emits a
manifest whose verdict is ``evidence_ready`` only when every check
passes, ``blocked`` with named findings otherwise.

It places nothing.  ``live_allowed`` and ``promotion_authorized``
are always False: forecast, terminal and human gates own promotion;
this manifest is the risk arithmetic a reviewer can recompute.
Inputs are never defaulted -- a missing field is a named finding,
not a silent zero.
"""
from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal, InvalidOperation

SCHEMA = "goldenswing-placement-risk/1"
MIN_R = Decimal("1.50")
_SIDES = {"long", "short"}
_KINDS = {"market", "limit", "stop"}
_ENVIRONMENTS = {"demo", "real", "contest"}


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _dec(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() else None


def _num(value):
    out = _dec(value)
    return float(out) if out is not None else None


def _obj(snapshot, key, findings):
    value = snapshot.get(key)
    if not isinstance(value, dict):
        findings.append(f"{key}_not_object")
        return {}
    return value


def build_manifest(snapshot) -> dict:
    """Evaluate one placement intent; never place, never promote."""
    findings: list[str] = []
    if not isinstance(snapshot, dict):
        snapshot = {}
        findings.append("snapshot_not_object")
    intent = _obj(snapshot, "intent", findings)
    account = _obj(snapshot, "account", findings)
    symbol = _obj(snapshot, "symbol", findings)
    tick = _obj(snapshot, "tick", findings)
    book = _obj(snapshot, "book", findings)
    limits = _obj(snapshot, "limits", findings)

    side, kind = intent.get("side"), intent.get("kind")
    if side not in _SIDES:
        findings.append(f"side_unknown:{side!r}")
    if kind not in _KINDS:
        findings.append(f"kind_unknown:{kind!r}")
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
        findings.append(f"account_environment_unknown:{environment!r}")
    balance, equity = _dec(account.get("balance")), _dec(account.get("equity"))
    margin_free = _dec(account.get("margin_free"))
    for name, value in (("balance", balance), ("equity", equity),
                        ("margin_free", margin_free)):
        if value is None or value < 0:
            findings.append(f"account_{name}_invalid")

    point = _dec(symbol.get("point"))
    tick_size = _dec(symbol.get("tick_size")) or point
    tick_value = _dec(symbol.get("tick_value"))
    vol_min, vol_max = _dec(symbol.get("volume_min")), _dec(symbol.get("volume_max"))
    vol_step = _dec(symbol.get("volume_step"))
    stops_level = _dec(symbol.get("trade_stops_level"))
    freeze_level = _dec(symbol.get("trade_freeze_level"))
    margin_per_lot = _dec(symbol.get("margin_per_lot"))
    for name, value in (("point", point), ("tick_value", tick_value),
                        ("volume_min", vol_min), ("volume_max", vol_max),
                        ("volume_step", vol_step),
                        ("trade_stops_level", stops_level),
                        ("trade_freeze_level", freeze_level),
                        ("margin_per_lot", margin_per_lot)):
        if value is None or value < 0 or (name in
                ("point", "tick_value", "volume_min", "volume_step")
                and value == 0):
            findings.append(f"symbol_{name}_invalid")
    if not symbol.get("name"):
        findings.append("symbol_name_missing")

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
    if (not isinstance(max_positions, int)
            or isinstance(max_positions, bool) or max_positions <= 0):
        findings.append("limit_max_positions_invalid")
        max_positions = None
    if max_spread_points is None or max_spread_points < 0:
        findings.append("limit_max_spread_points_invalid")

    open_risk = _dec(book.get("open_risk_money"))
    pending_risk = _dec(book.get("pending_risk_money"))
    unstopped = book.get("unstopped_count")
    slots_used = book.get("slots_used")
    for name, value in (("open_risk_money", open_risk),
                        ("pending_risk_money", pending_risk)):
        if value is None or value < 0:
            findings.append(f"book_{name}_invalid")
    for name, value in (("unstopped_count", unstopped),
                        ("slots_used", slots_used)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            findings.append(f"book_{name}_invalid")

    # Geometry: directional distances, R against the frozen floor.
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
            r_multiple = reward_distance / risk_distance
            if r_multiple < MIN_R:
                findings.append(
                    f"r_below_floor:{r_multiple:.4f}<{MIN_R}")
    # Broker distance rules, in points from the relevant quote.
    if spread is not None and point:
        if (max_spread_points is not None
                and spread / point > max_spread_points):
            findings.append(
                f"spread_above_limit:{spread / point:.1f}pts")
    if kind in ("limit", "stop") and None not in (entry, bid, ask, point):
        quote = ask if side == "long" else bid
        distance_points = abs(entry - quote) / point
        if stops_level is not None and distance_points < stops_level:
            findings.append(
                f"entry_inside_stops_level:{distance_points:.1f}pts")
        if freeze_level is not None and distance_points < freeze_level:
            findings.append(
                f"entry_inside_freeze_level:{distance_points:.1f}pts")
    if None not in (stop, entry, point) and stops_level is not None:
        if abs(entry - stop) / point < stops_level:
            findings.append("stop_inside_stops_level")

    # Volume grid: min/max/step exact on Decimal, never rounded up.
    if None not in (volume, vol_min, vol_max, vol_step) and vol_step > 0:
        if volume < vol_min:
            findings.append("volume_below_min")
        if volume > vol_max:
            findings.append("volume_above_max")
        if (volume - vol_min) % vol_step != 0:
            findings.append("volume_off_step_grid")

    # Money risk + margin + committed-book budget.
    risk_money = margin_required = None
    if None not in (risk_distance, tick_size, tick_value, volume) \
            and risk_distance > 0 and tick_size > 0:
        risk_money = risk_distance / tick_size * tick_value * volume
    if None not in (margin_per_lot, volume):
        margin_required = margin_per_lot * volume
    if risk_money is not None and balance is not None and balance > 0 \
            and max_risk_pct is not None:
        if risk_money > balance * max_risk_pct:
            findings.append(
                f"risk_above_budget:{risk_money:.2f}>"
                f"{balance * max_risk_pct:.2f}")
    committed = None
    if None not in (open_risk, pending_risk, risk_money):
        committed = open_risk + pending_risk + risk_money
        if balance is not None and balance > 0 \
                and max_open_risk_pct is not None \
                and committed > balance * max_open_risk_pct:
            findings.append(
                f"committed_risk_above_limit:{committed:.2f}>"
                f"{balance * max_open_risk_pct:.2f}")
    if margin_required is not None and margin_free is not None \
            and margin_required > margin_free:
        findings.append(
            f"margin_above_free:{margin_required:.2f}>{margin_free:.2f}")
    if isinstance(unstopped, int) and unstopped > 0:
        findings.append(f"unstopped_book:{unstopped}")
    if max_positions is not None and isinstance(slots_used, int) \
            and slots_used >= max_positions:
        findings.append(f"slots_full:{slots_used}/{max_positions}")

    def money(value):
        return round(float(value), 2) if value is not None else None

    body = {
        "schema": SCHEMA,
        "verdict": "blocked" if findings else "evidence_ready",
        "environment": environment,
        "symbol": symbol.get("name"),
        "side": side, "kind": kind,
        "entry": _num(entry), "stop": _num(stop),
        "target": _num(target), "volume": _num(volume),
        "risk_distance": _num(risk_distance),
        "reward_distance": _num(reward_distance),
        "r_multiple": round(float(r_multiple), 6)
        if r_multiple is not None else None,
        "min_r": float(MIN_R),
        "spread_points": round(float(spread / point), 3)
        if spread is not None and point else None,
        "risk_money": money(risk_money),
        "margin_required": money(margin_required),
        "committed_risk_money": money(committed),
        "balance": money(balance), "equity": money(equity),
        "margin_free": money(margin_free),
        "findings": sorted(set(findings)),
        "live_allowed": False,
        "promotion_authorized": False,
        "placed": False,
    }
    body["manifest_hash"] = _hash(body)
    return body


def verify_manifest(manifest) -> dict:
    """Recompute the hash; tamper/promotion claims are named."""
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"]}
    findings = []
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    if manifest.get("promotion_authorized") is not False:
        findings.append("promotion_claimed")
    if manifest.get("live_allowed") is not False:
        findings.append("live_allowed_claimed")
    if manifest.get("placed") is not False:
        findings.append("placed_claimed")
    if manifest.get("verdict") == "evidence_ready" \
            and manifest.get("findings"):
        findings.append("ready_with_findings")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    if manifest.get("manifest_hash") != _hash(body):
        findings.append("manifest_hash_mismatch")
    return {"ok": not findings, "findings": findings,
            "verdict": manifest.get("verdict")}
