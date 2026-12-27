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

Freshness and identity bind the verdict to one capture of one
account (mirroring book-risk): the snapshot carries a timezone-aware
``captured_at``, limits carry ``max_snapshot_age_seconds``, and the
account carries ``account_id`` or ``login``+``server`` (or a supplied
``identity_hash``).  Raw identity is never embedded -- only its hash
-- a stale or future capture blocks at build and expires at verify,
and ``evidence_ready`` is scoped to the embedded limits, whose
provenance is named (``limits_source``): self-declared limits can
never hide behind the verdict.  That is consistency/freshness
evidence over a declared snapshot, not capture authenticity.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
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
                "equity": "num", "margin_free": "num",
                "identity_hash": "str"},
    "symbol": {"name": "str", "point": "num", "tick_size": "num",
               "tick_value": "num", "volume_min": "num",
               "volume_max": "num", "volume_step": "num",
               "trade_stops_level": "num", "trade_freeze_level": "num",
               "margin_per_lot": "num"},
    "tick": {"bid": "num", "ask": "num"},
    "book": {"open_positions": "positions",
             "pending_orders": "positions"},
    "limits": {"max_risk_pct": "num", "max_open_risk_pct": "num",
               "max_positions": "int", "max_spread_points": "num",
               "max_snapshot_age_seconds": "int"},
}
_POSITION_SCHEMA = {"id": "id", "risk_money": "num", "stopped": "bool"}
# Raw identity inputs: accepted, hashed, never embedded or echoed.
_IDENTITY_FIELDS = {"account_id", "login", "server"}
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_MANIFEST_FIELDS = {
    "schema", "verdict", "environment", "symbol", "side", "kind",
    "entry", "stop", "target", "volume", "risk_distance",
    "reward_distance", "r_multiple", "min_r", "spread_points",
    "risk_money", "margin_required", "committed_risk_money",
    "open_risk_money", "pending_risk_money", "unstopped_count",
    "slots_used", "balance", "equity", "margin_free", "findings",
    "captured_at", "built_at", "snapshot_age_seconds",
    "max_snapshot_age_seconds", "account_identity_hash",
    "limits_source", "verdict_scope",
    "inputs", "inputs_hash", "live_allowed", "promotion_authorized",
    "placed", "manifest_hash",
}


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _parse_time(value):
    """Timezone-aware datetime from a datetime or ISO string, else None."""
    if isinstance(value, datetime):
        out = value
    elif isinstance(value, str):
        try:
            out = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return out if out.tzinfo is not None else None


def _identity_hash(account):
    """Hash of the declared account identity; raw values never kept.

    A supplied well-formed ``identity_hash`` is taken as the binding
    (the embedded form verify recomputes from); otherwise
    ``account_id``, else ``login``+``server``, is hashed under a
    domain label.  Missing/blank/mistyped identity is None, which
    build names -- an unbound verdict is never evidence_ready.
    """
    if not isinstance(account, dict):
        return None
    supplied = account.get("identity_hash")
    if isinstance(supplied, str) and _HEX64_RE.match(supplied):
        return supplied

    def material_part(value):
        if isinstance(value, bool) \
                or not isinstance(value, (str, int)):
            return None
        if isinstance(value, int) and value.bit_length() > 63:
            return None
        text = str(value).strip()
        return text if text and len(text) <= 128 else None

    account_id = material_part(account.get("account_id"))
    if account_id is not None:
        material = f"account_id:{account_id}"
    else:
        login = material_part(account.get("login"))
        server = material_part(account.get("server")) \
            if isinstance(account.get("server"), str) else None
        if login is None or server is None:
            return None
        material = f"login:{login}|server:{server}"
    return hashlib.sha256(
        f"goldenswing-placement-risk-identity:{material}".encode()
    ).hexdigest()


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
        if key not in _SCHEMA and key not in ("extra_fields",
                                              "captured_at"):
            extras.append(str(key)[:80])
    # Normalized capture time only; an unparseable/naive/missing
    # captured_at sanitizes to None and build names it, identically
    # at verify recomputation.
    captured_at = _parse_time(snapshot.get("captured_at"))
    inputs["captured_at"] = captured_at.isoformat() \
        if captured_at is not None else None
    for section, fields in _SCHEMA.items():
        raw = snapshot.get(section)
        if not isinstance(raw, dict):
            inputs[section] = None
            continue
        cleaned = {}
        for key in raw:
            if key not in fields and not (
                    section == "account" and key in _IDENTITY_FIELDS):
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
        if section == "account":
            # Only the hash is embedded; account_id/login/server are
            # consumed here and never reach the manifest.
            cleaned["identity_hash"] = _identity_hash(raw)
        inputs[section] = cleaned
    inputs["extra_fields"] = sorted(set(extras))
    return inputs, []


def build_manifest(snapshot, now=None) -> dict:
    """Evaluate one placement intent; never place, never promote.

    ``now`` (datetime or ISO string) is the build time freshness is
    judged against; it defaults to the wall clock and is recorded as
    ``built_at`` so verify can recompute the identical manifest.
    """
    inputs, findings = _sanitize(snapshot)
    for extra in inputs.get("extra_fields", []):
        findings.append(f"extra_field:{extra}")
    captured_at = _parse_time(inputs.get("captured_at"))
    if captured_at is None:
        findings.append("snapshot_captured_at_invalid")
    built_at = _parse_time(now) if now is not None \
        else datetime.now(timezone.utc)
    if built_at is None:
        # Persisted via extra_fields so verify recomputation from the
        # embedded inputs reproduces this blocked manifest exactly.
        findings.append("extra_field:built_at_invalid")
        inputs["extra_fields"] = sorted(
            set(inputs.get("extra_fields", []))
            | {"built_at_invalid"})
        built_at = captured_at or datetime.now(timezone.utc)
    age_seconds = (built_at - captured_at).total_seconds() \
        if captured_at is not None else None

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

    identity_hash = account.get("identity_hash")
    if not isinstance(identity_hash, str) \
            or not _HEX64_RE.match(identity_hash):
        findings.append("account_identity_missing")
        identity_hash = None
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
    max_age = limits.get("max_snapshot_age_seconds")
    if not isinstance(max_age, int) or isinstance(max_age, bool) \
            or not (1 <= max_age <= 86400):
        findings.append("limit_max_snapshot_age_seconds_invalid")
        max_age = None
    if age_seconds is not None and max_age is not None \
            and age_seconds > max_age:
        findings.append(f"snapshot_stale:{int(age_seconds)}>{max_age}")
    if age_seconds is not None and age_seconds < -60:
        findings.append("snapshot_captured_in_future")

    # Book aggregates are recomputed from identified rows, never
    # trusted: duplicate ids (double-count) and unstopped rows named.
    # The id space is the whole book: an id in both open_positions
    # and pending_orders is one order counted twice, not two slots.
    seen_ids = set()

    def book_side(field):
        rows = book.get(field)
        if rows is None:
            findings.append(f"book_{field}_invalid")
            return None, 0, 0
        total, unstopped = Decimal(0), 0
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
            if str(rid) in seen_ids:
                findings.append(f"book_duplicate_id:{field}")
            seen_ids.add(str(rid))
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
    # The grid is anchored at zero (broker step multiples), not at
    # volume_min: an off-grid min (0.015 on a 0.01 step) is itself
    # an unplaceable volume and is named, never used as the origin.
    if None not in (volume, vol_min, vol_max, vol_step) and vol_step > 0:
        if volume < vol_min:
            findings.append("volume_below_min")
        if volume > vol_max:
            findings.append("volume_above_max")
        with localcontext() as ctx:
            ctx.prec = 50
            if vol_min % vol_step != 0:
                findings.append("volume_min_off_step_grid")
            if volume % vol_step != 0:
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
        "captured_at": captured_at.isoformat()
        if captured_at is not None else None,
        "built_at": built_at.isoformat(),
        "snapshot_age_seconds": round(age_seconds, 3)
        if age_seconds is not None else None,
        "max_snapshot_age_seconds": max_age,
        "account_identity_hash": identity_hash,
        # Limits are self-declared in the snapshot; the verdict is
        # ready only against those embedded limits, by name.
        "limits_source": "declared_snapshot",
        "verdict_scope": "ready_vs_embedded_limits_only",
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


def verify_manifest(manifest, now=None) -> dict:
    """Recompute everything from the embedded inputs; trust nothing.

    Exact field set, closed verdict vocabulary, finite JSON-safe
    values, inputs hash, manifest hash, and full recomputation of
    geometry/risk/budget/committed/margin from the bound snapshot,
    judged at the manifest's own ``built_at``.  Freshness is then
    re-judged at verify time (``now``, default wall clock): a
    capture older than its max age has expired, and one still in
    the future is named -- a ready manifest verifies neither
    forever nor for another account (identity hash recomputes).
    Malformed manifests -- mixed-type extra keys, unhashable
    verdicts -- are named findings, never crashes.
    """
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"],
                "verdict": None}
    findings = []
    keys = set(manifest)
    for missing in sorted(_MANIFEST_FIELDS - keys):
        findings.append(f"manifest_field_missing:{missing}")
    # Mixed-type keys (1 beside "zzz") must sort by repr, not crash.
    for extra in sorted(keys - _MANIFEST_FIELDS, key=repr):
        label = extra if isinstance(extra, str) else repr(extra)
        findings.append(f"manifest_field_extra:{label}"[:96])
    if not _finite_tree(manifest):
        findings.append("manifest_non_finite_or_unserializable")
        return {"ok": False, "findings": sorted(set(findings)),
                "verdict": None}
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    verdict = manifest.get("verdict")
    if not isinstance(verdict, str) or verdict not in _VERDICTS:
        findings.append("verdict_unknown")
        verdict = None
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
    else:
        try:
            inputs_hash = _hash(inputs)
        except (ValueError, TypeError):
            inputs_hash = None
        if manifest.get("inputs_hash") != inputs_hash:
            findings.append("inputs_hash_mismatch")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    try:
        if manifest.get("manifest_hash") != _hash(body):
            findings.append("manifest_hash_mismatch")
    except (ValueError, TypeError):
        findings.append("manifest_unhashable")
    built_at = _parse_time(manifest.get("built_at"))
    if built_at is None:
        findings.append("built_at_invalid")
    if isinstance(inputs, dict):
        # Recompute at the manifest's built_at: age/stale/future
        # findings reproduce exactly; verify-time expiry is separate.
        recomputed = build_manifest(inputs, now=built_at)
        for field in sorted(_MANIFEST_FIELDS - {"manifest_hash"}):
            if manifest.get(field) != recomputed.get(field):
                findings.append(f"recompute_mismatch:{field}")
    verify_at = _parse_time(now) if now is not None \
        else datetime.now(timezone.utc)
    captured_at = _parse_time(manifest.get("captured_at"))
    max_age = manifest.get("max_snapshot_age_seconds")
    if verify_at is None:
        findings.append("verify_time_invalid")
    elif captured_at is not None:
        verify_age = (verify_at - captured_at).total_seconds()
        if isinstance(max_age, int) \
                and not isinstance(max_age, bool) \
                and verify_age > max_age:
            findings.append("snapshot_expired_at_verify")
        if verify_age < -60:
            findings.append("snapshot_captured_in_future_at_verify")
    return {"ok": not findings, "findings": sorted(set(findings)),
            "verdict": verdict}
