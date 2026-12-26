"""Book-risk aggregation evidence: the whole book, one hash-bound verdict.

Placement risk prices one intent against a declared committed total.
It cannot see *where* that total sits.  This organ aggregates a
declared book -- open positions plus pending orders -- into
per-symbol, per-direction and per-playbook exposure, committed risk,
unstopped legs, margin usage (now and if every pending fills),
concentration, and a worst case that is named for what it is:
correlation-naive.  Every quantified stop is assumed hit at once;
no correlation, diversification, hedging or netting credit is taken,
and gaps/slippage beyond stops are excluded, by name, in the
manifest itself.

It places, closes and promotes nothing.  ``live_allowed``,
``promotion_authorized`` and ``placed`` are always False.  Inputs are
never defaulted: a missing field is a named finding, an unstopped leg
makes committed risk a stated lower bound (its risk is unquantified,
never zero), and ``evidence_ready`` requires zero findings.  This is
arithmetic over a declared snapshot a reviewer can recompute -- not
proof the snapshot matches a live terminal.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation

SCHEMA = "goldenswing-book-risk/1"
_SIDES = {"long", "short"}
_PENDING_KINDS = {"limit", "stop"}
_ENVIRONMENTS = {"demo", "real", "contest"}
_MISSING_PLAYBOOK = "__missing__"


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


def _money(value):
    return round(float(value), 2) if value is not None else None


def _ratio(value):
    return round(float(value), 6) if value is not None else None


def _obj(snapshot, key, findings):
    value = snapshot.get(key)
    if not isinstance(value, dict):
        findings.append(f"{key}_not_object")
        return {}
    return value


def _legs(snapshot, key, findings):
    value = snapshot.get(key)
    if not isinstance(value, list):
        findings.append(f"{key}_not_list")
        return []
    return value


def _parse_leg(raw, book, index, findings):
    """Validate one leg; return quantified fields or None-risk leg."""
    tag = f"{book}[{index}]"
    if not isinstance(raw, dict):
        findings.append(f"{tag}_not_object")
        return None
    leg = {"book": book, "id": raw.get("id"),
           "symbol": raw.get("symbol"), "side": raw.get("side"),
           "playbook": raw.get("playbook")}
    if leg["id"] is None or isinstance(leg["id"], bool) \
            or not isinstance(leg["id"], (str, int)) or leg["id"] == "":
        findings.append(f"{tag}_id_invalid")
    if not isinstance(leg["symbol"], str) or not leg["symbol"]:
        findings.append(f"{tag}_symbol_invalid")
        leg["symbol"] = "__invalid__"
    if leg["side"] not in _SIDES:
        findings.append(f"{tag}_side_unknown:{leg['side']!r}")
    if not isinstance(leg["playbook"], str) or not leg["playbook"]:
        findings.append(f"{tag}_playbook_missing")
        leg["playbook"] = _MISSING_PLAYBOOK
    if book == "pending" and raw.get("kind") not in _PENDING_KINDS:
        findings.append(f"{tag}_kind_unknown:{raw.get('kind')!r}")
    entry, volume = _dec(raw.get("entry")), _dec(raw.get("volume"))
    tick_size, tick_value = _dec(raw.get("tick_size")), \
        _dec(raw.get("tick_value"))
    margin = _dec(raw.get("margin"))
    for name, value in (("entry", entry), ("volume", volume),
                        ("tick_size", tick_size),
                        ("tick_value", tick_value)):
        if value is None or value <= 0:
            findings.append(f"{tag}_{name}_invalid")
    if margin is None or margin < 0:
        findings.append(f"{tag}_margin_invalid")
        margin = None
    leg.update(entry=entry, volume=volume, margin=margin)
    # Stop: absent means unstopped -- risk unquantified, never zero.
    stop = _dec(raw.get("stop")) if raw.get("stop") is not None else None
    leg["stopped"] = stop is not None and stop > 0
    if raw.get("stop") is not None and not leg["stopped"]:
        findings.append(f"{tag}_stop_invalid")
    risk = None
    if leg["stopped"] and None not in (entry, volume, tick_size,
                                       tick_value) \
            and leg["side"] in _SIDES and entry > 0 and volume > 0 \
            and tick_size > 0 and tick_value > 0:
        distance = entry - stop if leg["side"] == "long" else stop - entry
        if distance <= 0:
            findings.append(f"{tag}_stop_wrong_side")
        else:
            risk = distance / tick_size * tick_value * volume
    leg["risk_money"] = risk
    contract = _dec(raw.get("contract_size"))
    leg["notional"] = entry * volume * contract \
        if None not in (entry, volume, contract) and contract > 0 \
        else None
    return leg


def _bucket():
    return {"count": 0, "open_count": 0, "pending_count": 0,
            "long_risk": Decimal(0), "short_risk": Decimal(0),
            "gross_risk": Decimal(0), "volume": Decimal(0),
            "margin": Decimal(0), "unstopped_count": 0}


def _aggregate(legs, key):
    buckets = defaultdict(_bucket)
    for leg in legs:
        bucket = buckets[leg[key]]
        bucket["count"] += 1
        bucket[f"{leg['book']}_count"] += 1
        if leg["volume"] is not None and leg["volume"] > 0:
            bucket["volume"] += leg["volume"]
        if leg["margin"] is not None:
            bucket["margin"] += leg["margin"]
        if not leg["stopped"]:
            bucket["unstopped_count"] += 1
        if leg["risk_money"] is not None:
            bucket["gross_risk"] += leg["risk_money"]
            if leg["side"] in _SIDES:
                bucket[f"{leg['side']}_risk"] += leg["risk_money"]
    return buckets


def _render(buckets, committed):
    out = {}
    for name in sorted(buckets):
        b = buckets[name]
        out[name] = {
            "count": b["count"], "open_count": b["open_count"],
            "pending_count": b["pending_count"],
            "long_risk_money": _money(b["long_risk"]),
            "short_risk_money": _money(b["short_risk"]),
            "net_risk_money": _money(b["long_risk"] - b["short_risk"]),
            "gross_risk_money": _money(b["gross_risk"]),
            "volume": _ratio(b["volume"]),
            "margin_money": _money(b["margin"]),
            "unstopped_count": b["unstopped_count"],
            "share_of_committed": _ratio(b["gross_risk"] / committed)
            if committed and committed > 0 else None,
        }
    return out


def build_manifest(snapshot) -> dict:
    """Aggregate one declared book; never place, close or promote."""
    findings: list[str] = []
    if not isinstance(snapshot, dict):
        snapshot = {}
        findings.append("snapshot_not_object")
    account = _obj(snapshot, "account", findings)
    limits = _obj(snapshot, "limits", findings)
    raw_open = _legs(snapshot, "positions", findings)
    raw_pending = _legs(snapshot, "pending", findings)

    environment = account.get("environment")
    if environment not in _ENVIRONMENTS:
        findings.append(f"account_environment_unknown:{environment!r}")
    balance, equity = _dec(account.get("balance")), \
        _dec(account.get("equity"))
    margin_used = _dec(account.get("margin_used"))
    margin_free = _dec(account.get("margin_free"))
    if balance is None or balance <= 0:
        findings.append("account_balance_invalid")
    if equity is None or equity < 0:
        findings.append("account_equity_invalid")
    if margin_used is None or margin_used < 0:
        findings.append("account_margin_used_invalid")
    if margin_free is None:
        findings.append("account_margin_free_invalid")
    elif margin_free < 0:
        findings.append(f"margin_free_negative:{margin_free:.2f}")

    pct_limits = {}
    for name in ("max_committed_risk_pct", "max_symbol_risk_pct",
                 "max_direction_risk_pct", "max_playbook_risk_pct",
                 "max_concentration_share", "max_margin_usage_pct"):
        value = _dec(limits.get(name))
        if value is None or not (0 < value <= 1):
            findings.append(f"limit_{name}_invalid")
            value = None
        pct_limits[name] = value
    max_positions = limits.get("max_positions")
    if not isinstance(max_positions, int) \
            or isinstance(max_positions, bool) or max_positions <= 0:
        findings.append("limit_max_positions_invalid")
        max_positions = None

    legs = []
    for book, raws in (("open", raw_open), ("pending", raw_pending)):
        for index, raw in enumerate(raws):
            leg = _parse_leg(raw, book, index, findings)
            if leg is not None:
                legs.append(leg)
    seen_ids = set()
    for leg in legs:
        if leg["id"] in seen_ids:
            findings.append(f"duplicate_leg_id:{leg['id']!r}")
        seen_ids.add(leg["id"])

    open_legs = [leg for leg in legs if leg["book"] == "open"]
    pending_legs = [leg for leg in legs if leg["book"] == "pending"]
    unstopped = [leg for leg in legs if not leg["stopped"]]
    if unstopped:
        findings.append(f"unstopped_legs:{len(unstopped)}")
    if max_positions is not None and len(legs) > max_positions:
        findings.append(
            f"positions_above_limit:{len(legs)}/{max_positions}")

    def risk_sum(subset):
        return sum((leg["risk_money"] for leg in subset
                    if leg["risk_money"] is not None), Decimal(0))

    open_risk, pending_risk = risk_sum(open_legs), risk_sum(pending_legs)
    committed = open_risk + pending_risk
    lower_bound = bool(unstopped) or any(
        leg["risk_money"] is None for leg in legs)
    by_symbol = _aggregate(legs, "symbol")
    by_direction = _aggregate(legs, "side")
    by_playbook = _aggregate(legs, "playbook")

    def pct_of_balance(value):
        return value / balance if balance and balance > 0 else None

    committed_pct = pct_of_balance(committed)
    limit = pct_limits["max_committed_risk_pct"]
    if limit is not None and committed_pct is not None \
            and committed_pct > limit:
        findings.append(
            f"committed_risk_above_limit:{committed:.2f}>"
            f"{balance * limit:.2f}")
    for label, buckets, name in (
            ("symbol", by_symbol, "max_symbol_risk_pct"),
            ("direction", by_direction, "max_direction_risk_pct"),
            ("playbook", by_playbook, "max_playbook_risk_pct")):
        cap = pct_limits[name]
        if cap is None or not balance or balance <= 0:
            continue
        for bucket_name in sorted(buckets):
            gross = buckets[bucket_name]["gross_risk"]
            if gross > balance * cap:
                findings.append(
                    f"{label}_risk_above_limit:{bucket_name}:"
                    f"{gross:.2f}>{balance * cap:.2f}")

    # Concentration over symbol gross risk; HHI named, never hidden.
    shares = {name: b["gross_risk"] / committed
              for name, b in by_symbol.items()} \
        if committed > 0 else {}
    largest_symbol = max(shares, key=shares.get) if shares else None
    largest_share = shares[largest_symbol] if largest_symbol else None
    hhi = sum((share * share for share in shares.values()),
              Decimal(0)) if shares else None
    conc_cap = pct_limits["max_concentration_share"]
    if conc_cap is not None and largest_share is not None \
            and largest_share > conc_cap:
        findings.append(
            f"concentration_above_limit:{largest_symbol}:"
            f"{largest_share:.4f}>{conc_cap}")

    # Margin: declared account usage now, projected if pending fills.
    open_margin = sum((leg["margin"] for leg in open_legs
                       if leg["margin"] is not None), Decimal(0))
    pending_margin = sum((leg["margin"] for leg in pending_legs
                          if leg["margin"] is not None), Decimal(0))
    projected_margin = margin_used + pending_margin \
        if margin_used is not None else None
    margin_usage = margin_used / equity \
        if margin_used is not None and equity and equity > 0 else None
    projected_usage = projected_margin / equity \
        if projected_margin is not None and equity and equity > 0 \
        else None
    if margin_used is not None and margin_used > 0 \
            and (equity is None or equity <= 0):
        findings.append("margin_used_without_equity")
    usage_cap = pct_limits["max_margin_usage_pct"]
    if usage_cap is not None and margin_usage is not None \
            and margin_usage > usage_cap:
        findings.append(
            f"margin_usage_above_limit:{margin_usage:.4f}>{usage_cap}")
    if usage_cap is not None and projected_usage is not None \
            and projected_usage > usage_cap:
        findings.append(
            f"projected_margin_usage_above_limit:"
            f"{projected_usage:.4f}>{usage_cap}")
    if projected_margin is not None and equity is not None \
            and projected_margin > equity:
        findings.append(
            f"projected_margin_above_equity:{projected_margin:.2f}>"
            f"{equity:.2f}")

    long_risk = by_direction["long"]["gross_risk"] \
        if "long" in by_direction else Decimal(0)
    short_risk = by_direction["short"]["gross_risk"] \
        if "short" in by_direction else Decimal(0)
    notional_complete = bool(legs) and all(
        leg["notional"] is not None for leg in legs)
    body = {
        "schema": SCHEMA,
        "verdict": "blocked" if findings else "evidence_ready",
        "environment": environment,
        "snapshot_hash": _hash(snapshot),
        "counts": {"open": len(open_legs), "pending": len(pending_legs),
                   "total": len(legs), "unstopped": len(unstopped),
                   "symbols": len(by_symbol),
                   "playbooks": len(by_playbook)},
        "balance": _money(balance), "equity": _money(equity),
        "open_risk_money": _money(open_risk),
        "pending_risk_money": _money(pending_risk),
        "committed_risk_money": _money(committed),
        "committed_risk_pct_balance": _ratio(committed_pct),
        "committed_risk_is_lower_bound": lower_bound,
        "gross_notional_money": _money(sum(
            (leg["notional"] for leg in legs), Decimal(0)))
        if notional_complete else None,
        "notional_complete": notional_complete,
        "per_symbol": _render(by_symbol, committed),
        "per_direction": _render(by_direction, committed),
        "per_playbook": _render(by_playbook, committed),
        "directional_imbalance": _ratio(
            abs(long_risk - short_risk) / committed)
        if committed > 0 else None,
        "concentration": {
            "largest_symbol": largest_symbol,
            "largest_symbol_share": _ratio(largest_share),
            "symbol_risk_hhi": _ratio(hhi),
            "effective_symbols": _ratio(1 / hhi)
            if hhi and hhi > 0 else None,
        },
        "margin": {
            "margin_used": _money(margin_used),
            "margin_free": _money(margin_free),
            "open_leg_margin_sum": _money(open_margin),
            "pending_margin_if_filled": _money(pending_margin),
            "projected_margin_used": _money(projected_margin),
            "margin_usage_pct_equity": _ratio(margin_usage),
            "projected_margin_usage_pct_equity": _ratio(projected_usage),
            # Broker netting/hedging modes can legitimately separate
            # the leg sum from account usage; the delta is reported,
            # never silently reconciled.
            "reconciliation_delta": _money(margin_used - open_margin)
            if margin_used is not None else None,
        },
        "worst_case": {
            "model": "correlation_naive_all_stops_hit",
            "correlation_model": "none",
            "diversification_credit_money": 0.0,
            "netting_credit_money": 0.0,
            "excludes": ["gaps_beyond_stops", "slippage",
                         "unstopped_leg_risk_unquantified"],
            "all_stops_hit_money": _money(committed),
            "long_book_stops_hit_money": _money(long_risk),
            "short_book_stops_hit_money": _money(short_risk),
            "largest_symbol_stops_hit_money": _money(
                by_symbol[largest_symbol]["gross_risk"])
            if largest_symbol else None,
            "is_lower_bound": lower_bound,
        },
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
    worst = manifest.get("worst_case") or {}
    if worst.get("model") != "correlation_naive_all_stops_hit":
        findings.append("worst_case_model_unnamed")
    if worst.get("diversification_credit_money") not in (0, 0.0) \
            or worst.get("netting_credit_money") not in (0, 0.0):
        findings.append("worst_case_credit_claimed")
    if worst.get("all_stops_hit_money") != \
            manifest.get("committed_risk_money"):
        findings.append("worst_case_not_committed_sum")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    if manifest.get("manifest_hash") != _hash(body):
        findings.append("manifest_hash_mismatch")
    return {"ok": not findings, "findings": findings,
            "verdict": manifest.get("verdict")}
