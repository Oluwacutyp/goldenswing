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
proof the snapshot matches a live terminal.  The sanitized inputs
(account identity hashed) and applied limits are embedded so verify
recomputes every field; that is consistency/freshness evidence, not
capture authenticity.  ``evidence_ready`` is scoped to the embedded
limits, whose source is named in the manifest.  ``external_policy``
is claimed only when a policy is actually supplied to build (and
must be supplied again to verify): a snapshot-declared
``limits_source``/``policy_hash`` is ignored and named, never
trusted, so provenance cannot be forged through embedded inputs.
Freshness is bounded in both directions at verify (future beyond a
small clock skew is a finding).  Symbols use closed
canonicalisation: canonical forms plus an explicit broker-variant
suffix map, everything else rejected named -- no first-segment
truncation.  Embedded inputs are allowlist-sanitised (unknown
fields and invalid raw values are never republished), and nesting
depth is capped with a named finding instead of a crash.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

SCHEMA = "goldenswing-book-risk/1"
_SIDES = {"long", "short"}
_PENDING_KINDS = {"limit", "stop"}
_ENVIRONMENTS = {"demo", "real", "contest"}
_MISSING_PLAYBOOK = "__missing__"
_MAX_ABS = Decimal("1e15")
_MAX_LEGS = 10000
_MAX_FUTURE_SKEW_SECONDS = 60
_MAX_JSON_DEPTH = 64
_MAX_LEG_ID_CHARS = 128
_MAX_POSITIONS_LIMIT = 1000000
# Closed symbol canonicalisation: a canonical symbol, or a canonical
# base plus one explicit broker-variant suffix (attached, separated
# by . _ -, or parenthetical "(m)", e.g. XAUUSDm / XAUUSD.m /
# XAUUSDpro).  Anything else -- XAU.USD, XAU-USD, XAU-EUR -- is
# non-canonical and rejected named, never truncated to a first
# segment (which both split XAU.USD from XAUUSD and over-merged
# XAU-USD with XAU-EUR).
_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9]{2,7}$")
_SYMBOL_VARIANT_SUFFIXES = ("MICRO", "MINI", "PRO", "RAW", "ECN",
                            "STD", "M")
_SYMBOL_VARIANT_BASE_RE = re.compile(
    r"^(?:[A-Z]{6}|[A-Z]{2,3}[0-9]{2,3})$")
# Ambiguous single-letter broker suffix shapes (cent/i/x/e accounts)
# are rejected named rather than mapped or bucketed apart: mapping
# would over-merge e.g. BTCUSDC into BTCUSD, bucketing apart would
# split one instrument's exposure under the cap.
_SYMBOL_AMBIGUOUS_VARIANT_RE = re.compile(r"^[A-Z]{6}[CIXE]$")
_PLAYBOOK_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# Marker fields written into embedded inputs so recomputation
# reproduces findings whose raw cause is deliberately not embedded
# (unknown fields, ignored policy claims, excessive depth).  A
# forged marker can only add findings (block), never grant trust.
_SNAPSHOT_FIELDS = {"account", "positions", "pending", "limits",
                    "captured_at", "limits_source", "policy_hash",
                    "policy_invalid", "snapshot_not_object",
                    "__unknown_fields__",
                    "snapshot_limits_source_ignored",
                    "snapshot_policy_hash_ignored",
                    "snapshot_too_deeply_nested",
                    "policy_too_deeply_nested"}
_UNKNOWN_TAG_RE = re.compile(
    r"^(?:snapshot|account|limit|open\[\d+\]|pending\[\d+\])$")
_ID_TOO_LONG_RE = re.compile(r"^__id_too_long__:[0-9a-f]{16}$")
_ACCOUNT_FIELDS = {"environment", "balance", "equity", "margin_used",
                   "margin_free", "account_id", "login", "server",
                   "identity_hash"}
_LIMIT_FIELDS = {"max_committed_risk_pct", "max_symbol_risk_pct",
                 "max_direction_risk_pct", "max_playbook_risk_pct",
                 "max_concentration_share", "max_margin_usage_pct",
                 "max_positions", "max_snapshot_age_seconds"}
_LEG_FIELDS = {"id", "symbol", "side", "playbook", "kind", "entry",
               "stop", "volume", "tick_size", "tick_value", "margin",
               "contract_size"}
_SECRET_KEY_RE = re.compile(
    r"(password|secret|token|api[_-]?key|credential)", re.I)


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str, allow_nan=False)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _dec(value):
    # Strings are refused: "1e999" must not become inf money.  Every
    # accepted magnitude is bounded so rendering can never emit inf.
    if isinstance(value, bool) or value is None \
            or not isinstance(value, (int, float, Decimal)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() and abs(out) <= _MAX_ABS else None


def _hash8(text: str) -> str:
    """Correlation tag for a raw value; the value itself is withheld."""
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def _too_deep(value, limit=_MAX_JSON_DEPTH) -> bool:
    """Iterative depth/cycle check; never recurses into the input."""
    stack = [(value, 0, False)]
    path = set()
    while stack:
        item, depth, exiting = stack.pop()
        if exiting:
            path.discard(id(item))
            continue
        if depth > limit:
            return True
        if isinstance(item, (dict, list, tuple, set, frozenset)):
            if id(item) in path:
                return True  # a cycle nests without bound
            path.add(id(item))
            stack.append((item, depth, True))
            children = list(item.keys()) + list(item.values()) \
                if isinstance(item, dict) else list(item)
            for child in children:
                stack.append((child, depth + 1, False))
    return False


def _norm_word(value):
    return value.strip().lower() if isinstance(value, str) else None


def _attached_variant_base(symbol):
    for suffix in _SYMBOL_VARIANT_SUFFIXES:
        if symbol.endswith(suffix):
            base = symbol[:-len(suffix)]
            if _SYMBOL_VARIANT_BASE_RE.match(base):
                return base
    return None


def _norm_symbol(value):
    if not isinstance(value, str):
        return None
    symbol = value.strip().upper()
    if not symbol or len(symbol) > 32:
        return None
    suffix_alt = "|".join(_SYMBOL_VARIANT_SUFFIXES)
    match = re.fullmatch(
        r"([A-Z][A-Z0-9]{2,7})(?:[._\-](?:" + suffix_alt
        + r")|\(M\))", symbol)
    if match:
        base = match.group(1)
        if len(base) < 4 \
                or _SYMBOL_AMBIGUOUS_VARIANT_RE.match(base):
            return None
        # A double variant (XAUUSDm.m) composes through the same map.
        return _attached_variant_base(base) or base
    if any(char in symbol for char in "._-()"):
        return None  # XAU.USD / XAU-USD / XAU-EUR: non-canonical
    attached = _attached_variant_base(symbol)
    if attached:
        return attached  # XAUUSDpro / XAUUSDm bucket with XAUUSD
    if _SYMBOL_AMBIGUOUS_VARIANT_RE.match(symbol):
        return None
    return symbol if _SYMBOL_RE.match(symbol) else None


def _norm_playbook(value):
    if not isinstance(value, str):
        return None
    playbook = re.sub(r"[\s\-]+", "_", value.strip().lower())
    playbook = re.sub(r"_+", "_", playbook).strip("_")
    return playbook if _PLAYBOOK_RE.match(playbook) else None


def _parse_time(value):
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
    supplied = account.get("identity_hash")
    if isinstance(supplied, str) and re.fullmatch(r"[0-9a-f]{64}",
                                                  supplied):
        return supplied
    account_id = account.get("account_id")
    login, server = account.get("login"), account.get("server")
    if isinstance(account_id, str) and account_id.strip() \
            or isinstance(account_id, int) \
            and not isinstance(account_id, bool) \
            and abs(account_id) < 10 ** 19:
        material = f"account_id:{account_id}"
    elif isinstance(server, str) and server.strip() and (
            isinstance(login, str) and login.strip()
            or isinstance(login, int)
            and not isinstance(login, bool)
            and abs(login) < 10 ** 19):
        material = f"login:{login}|server:{server.strip()}"
    else:
        return None
    return hashlib.sha256(
        f"goldenswing-book-risk-identity:{material}".encode()
    ).hexdigest()


def _sanitize(value, depth=0, budget=None):
    """JSON-safe copy for hashing a supplied policy.

    Embedded inputs are built by the allowlist sanitiser below, not
    by copying raw values; this bounded copy only feeds policy_hash.
    """
    if budget is None:
        budget = [20000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 12:
        return {"__truncated__": True}
    if isinstance(value, int) and not isinstance(value, bool) \
            and abs(value) > 10 ** 18:
        return {"__truncated__": True}
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else {
            "__nonfinite__": str(value)}
    if isinstance(value, Decimal):
        return {"__decimal__": str(value)}
    if isinstance(value, str):
        return value[:10000]
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            name = key if isinstance(key, str) else f"__key__:{key!r}"
            if _SECRET_KEY_RE.search(name):
                out[name] = {"__redacted__": True}
            else:
                out[name] = _sanitize(item, depth + 1, budget)
        return out
    if isinstance(value, (list, tuple)):
        items = [_sanitize(item, depth + 1, budget) for item in value]
        return {"__tuple__": items} if isinstance(value, tuple) else items
    if isinstance(value, (set, frozenset)):
        return {"__set__": sorted(repr(item)[:200] for item in value)}
    return {"__object__": type(value).__name__}


def _decode(value, depth=0):
    if depth > _MAX_JSON_DEPTH:
        return "__truncated__"
    if isinstance(value, dict):
        if set(value) == {"__decimal__"}:
            try:
                return Decimal(str(value["__decimal__"]))
            except InvalidOperation:
                return None
        if set(value) == {"__nonfinite__"}:
            return float(value["__nonfinite__"].replace("inf", "inf"))
        if set(value) == {"__tuple__"}:
            return tuple(_decode(item, depth + 1)
                         for item in value["__tuple__"])
        if set(value) == {"__set__"}:
            return set(value["__set__"])
        if set(value) == {"__redacted__"}:
            return "__redacted__"
        if set(value) == {"__object__"}:
            return f"__object__:{value['__object__']}"
        if set(value) == {"__truncated__"}:
            return "__truncated__"
        return {key: _decode(item, depth + 1)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_decode(item, depth + 1) for item in value]
    return value


def _clean_number(value):
    """Embeddable form of a numeric field, or an invalid placeholder.

    Valid magnitudes are preserved exactly; anything _dec would
    refuse (strings, bools, non-finite, out-of-bound) becomes a
    placeholder that recomputes to the same invalid finding, so a
    credential misplaced in a numeric field is never republished.
    """
    if _dec(value) is None:
        return "__invalid__"
    if isinstance(value, Decimal):
        return {"__decimal__": str(value.normalize())}
    return value


def _clean_word(value, allowed):
    word = _norm_word(value)
    if word in allowed:
        return word
    return "__invalid__" if isinstance(value, str) else []


def _clean_leg(raw):
    if not isinstance(raw, dict):
        return []  # recomputes to the same *_not_object finding
    out = {}
    raw_id = raw.get("id")
    if isinstance(raw_id, str) and _ID_TOO_LONG_RE.match(raw_id):
        out["id"] = raw_id
    elif isinstance(raw_id, str) and raw_id.strip():
        stripped = raw_id.strip()
        if len(stripped) > _MAX_LEG_ID_CHARS:
            # Bounded marker: recomputation reproduces id_too_long
            # and duplicate detection without embedding the raw id
            # (a >10000-char id previously truncated in embedding
            # and made the manifest fail its own verify).
            digest = hashlib.sha256(
                stripped[:_MAX_LEG_ID_CHARS].encode()).hexdigest()
            out["id"] = f"__id_too_long__:{digest[:16]}"
        else:
            out["id"] = stripped
    elif isinstance(raw_id, int) and not isinstance(raw_id, bool) \
            and abs(raw_id) < 10 ** 19:
        out["id"] = raw_id
    elif "id" in raw:
        out["id"] = []
    symbol = _norm_symbol(raw.get("symbol"))
    if symbol is not None:
        out["symbol"] = symbol
    elif "symbol" in raw:
        out["symbol"] = "__invalid__" \
            if isinstance(raw.get("symbol"), str) else []
    if "side" in raw:
        out["side"] = _clean_word(raw.get("side"), _SIDES)
    playbook = _norm_playbook(raw.get("playbook"))
    if playbook is not None:
        out["playbook"] = playbook
    elif "playbook" in raw:
        out["playbook"] = []
    if "kind" in raw:
        out["kind"] = _clean_word(raw.get("kind"), _PENDING_KINDS)
    for name in ("entry", "stop", "volume", "tick_size",
                 "tick_value", "margin", "contract_size"):
        if name in raw:
            out[name] = None if raw[name] is None \
                else _clean_number(raw[name])
    return out


def _clean_account(account, identity_hash):
    if not isinstance(account, dict):
        return []
    out = {}
    if "environment" in account:
        out["environment"] = _clean_word(
            account.get("environment"), _ENVIRONMENTS)
    for name in ("balance", "equity", "margin_used", "margin_free"):
        if name in account:
            out[name] = _clean_number(account[name])
    # account_id/login/server are never embedded; identity is the
    # hash only.
    if identity_hash:
        out["identity_hash"] = identity_hash
    return out


def _clean_limits(limits):
    if not isinstance(limits, dict):
        return []
    out = {}
    for name in ("max_committed_risk_pct", "max_symbol_risk_pct",
                 "max_direction_risk_pct", "max_playbook_risk_pct",
                 "max_concentration_share", "max_margin_usage_pct"):
        if name in limits:
            out[name] = _clean_number(limits[name])
    for name in ("max_positions", "max_snapshot_age_seconds"):
        if name in limits:
            value = limits[name]
            out[name] = value if isinstance(value, int) \
                and not isinstance(value, bool) \
                and abs(value) <= 10 ** 9 else []
    return out


def _embedded_inputs(snapshot, identity_hash, limits_embedded,
                     limits_source, policy_hash, markers,
                     raw_open, raw_pending):
    """Allowlist-sanitised inputs verify can recompute from.

    Only known fields survive, normalised or replaced by invalid
    placeholders; unknown fields (a credential under ``note``) and
    invalid raw values (a credential under ``side``) are dropped,
    with marker fields preserving the findings they caused.
    """
    inputs = {}
    if isinstance(snapshot, dict):
        if "account" in snapshot:
            inputs["account"] = _clean_account(
                snapshot.get("account"), identity_hash)
        elif identity_hash:
            inputs["account"] = {"identity_hash": identity_hash}
        captured = _parse_time(snapshot.get("captured_at"))
        if captured is not None:
            inputs["captured_at"] = captured.isoformat()
        elif "captured_at" in snapshot:
            inputs["captured_at"] = []
        # Embed only the legs aggregation actually saw, plus enough
        # pending legs to reproduce a too_many_legs finding.
        open_embedded = [_clean_leg(raw)
                         for raw in raw_open[:_MAX_LEGS]]
        room = _MAX_LEGS - len(open_embedded)
        pending_embedded = [_clean_leg(raw) for raw in
                            raw_pending[:room + 1]]
        if "positions" in snapshot:
            inputs["positions"] = open_embedded \
                if isinstance(snapshot.get("positions"), list) \
                else "__invalid__"
        if "pending" in snapshot:
            inputs["pending"] = pending_embedded \
                if isinstance(snapshot.get("pending"), list) \
                else "__invalid__"
    if limits_embedded is not None:
        inputs["limits"] = limits_embedded
    inputs["limits_source"] = limits_source
    if policy_hash:
        inputs["policy_hash"] = policy_hash
    for name, value in markers.items():
        if value:
            inputs[name] = value
    return inputs


def _money(value):
    if value is None or not value.is_finite() \
            or abs(value) > Decimal("1e18"):
        return None
    out = round(float(value), 2)
    return out if math.isfinite(out) else None


def _ratio(value):
    if value is None or not value.is_finite() \
            or abs(value) > Decimal("1e18"):
        return None
    out = round(float(value), 6)
    return out if math.isfinite(out) else None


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
    for key in raw:
        if key not in _LEG_FIELDS:
            # Named, never echoed: the key/value may be a credential
            # misplaced under e.g. "note".
            findings.append(f"{tag}_unknown_field")
    raw_id = raw.get("id")
    leg_id = None
    if isinstance(raw_id, str) and _ID_TOO_LONG_RE.match(raw_id):
        leg_id = raw_id  # embedded marker for an over-long id
        findings.append(f"{tag}_id_too_long")
    elif isinstance(raw_id, str) and raw_id.strip():
        stripped = raw_id.strip()
        if len(stripped) > _MAX_LEG_ID_CHARS:
            findings.append(f"{tag}_id_too_long")
            digest = hashlib.sha256(
                stripped[:_MAX_LEG_ID_CHARS].encode()).hexdigest()
            leg_id = f"__id_too_long__:{digest[:16]}"
        else:
            leg_id = stripped
    elif isinstance(raw_id, int) and not isinstance(raw_id, bool) \
            and abs(raw_id) < 10 ** 19:
        leg_id = str(raw_id)
    if not leg_id:
        findings.append(f"{tag}_id_invalid")
    leg = {"book": book, "id": leg_id,
           "symbol": _norm_symbol(raw.get("symbol")),
           "side": _norm_word(raw.get("side")),
           "playbook": _norm_playbook(raw.get("playbook"))}
    if leg["symbol"] is None:
        findings.append(f"{tag}_symbol_noncanonical"
                        if isinstance(raw.get("symbol"), str)
                        else f"{tag}_symbol_invalid")
        leg["symbol"] = "__invalid__"
    if leg["side"] not in _SIDES:
        findings.append(f"{tag}_side_unknown")
        leg["side"] = "__invalid__"
    if leg["playbook"] is None:
        findings.append(f"{tag}_playbook_missing")
        leg["playbook"] = _MISSING_PLAYBOOK
    if book == "pending" \
            and _norm_word(raw.get("kind")) not in _PENDING_KINDS:
        findings.append(f"{tag}_kind_unknown")
    entry, volume = _dec(raw.get("entry")), _dec(raw.get("volume"))
    tick_size, tick_value = _dec(raw.get("tick_size")), \
        _dec(raw.get("tick_value"))
    margin = _dec(raw.get("margin"))
    bounds = {"entry": Decimal("1e9"), "volume": Decimal("1e6"),
              "tick_size": Decimal("1e6"),
              "tick_value": Decimal("1e9")}
    for name, value in (("entry", entry), ("volume", volume),
                        ("tick_size", tick_size),
                        ("tick_value", tick_value)):
        if value is None or value <= 0 or value > bounds[name]:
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
            if not risk.is_finite() or risk > Decimal("1e18"):
                findings.append(f"{tag}_risk_out_of_range")
                risk = None
    leg["risk_money"] = risk
    contract = _dec(raw.get("contract_size"))
    leg["notional"] = entry * volume * contract \
        if None not in (entry, volume, contract) \
        and 0 < contract <= Decimal("1e9") \
        and entry * volume * contract <= Decimal("1e18") else None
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


def build_manifest(snapshot, now=None, policy=None) -> dict:
    """Aggregate one declared book; never place, close or promote.

    ``policy`` (a limits dict) is authoritative when supplied and is
    embedded with source ``external_policy``; otherwise the snapshot's
    own limits apply and are embedded as ``declared_snapshot`` so a
    lax cap can never hide behind ``evidence_ready``.  A snapshot
    declaring ``external_policy``/``policy_hash`` without a supplied
    policy is ignored and named -- provenance is never taken from
    the snapshot or from embedded inputs.
    """
    findings: list[str] = []
    original_snapshot = snapshot
    snapshot_not_object = not isinstance(snapshot, dict)
    snapshot_too_deep = _too_deep(snapshot)
    if snapshot_not_object:
        findings.append("snapshot_not_object")
        snapshot = {}
    if snapshot.get("snapshot_not_object") is True:
        snapshot_not_object = True
        findings.append("snapshot_not_object")
    if snapshot.get("snapshot_too_deeply_nested") is True:
        snapshot_too_deep = True
    if snapshot_too_deep:
        findings.append("snapshot_too_deeply_nested")
    unknown_tags = set()
    supplied_tags = snapshot.get("__unknown_fields__")
    if isinstance(supplied_tags, list):
        for tag in supplied_tags:
            if isinstance(tag, str) and _UNKNOWN_TAG_RE.match(tag):
                unknown_tags.add(tag)
                findings.append(f"{tag}_unknown_field")
    for key in snapshot:
        if key not in _SNAPSHOT_FIELDS:
            unknown_tags.add("snapshot")
            findings.append("snapshot_unknown_field")
    account = _obj(snapshot, "account", findings)
    for key in account:
        if key not in _ACCOUNT_FIELDS:
            unknown_tags.add("account")
            findings.append("account_unknown_field")
    # Markers in embedded inputs reproduce blocked findings on
    # recomputation; they are honoured only when no policy is
    # supplied, so they can never upgrade provenance.
    policy_invalid = policy is not None \
        and not isinstance(policy, dict)
    if policy is None and snapshot.get("policy_invalid") is True:
        policy_invalid = True
    policy_too_deep = policy is not None and _too_deep(policy)
    if policy is None \
            and snapshot.get("policy_too_deeply_nested") is True:
        policy_too_deep = True
    if policy_too_deep:
        findings.append("policy_too_deeply_nested")
    claim_source_ignored = False
    claim_hash_ignored = False
    if policy is not None:
        limits = policy if isinstance(policy, dict) else {}
        if policy_invalid:
            findings.append("policy_not_object")
        limits_source = "external_policy"
        policy_hash = _hash(_sanitize(limits))
        limits_embedded = _clean_limits(limits)
    else:
        limits = _obj(snapshot, "limits", findings)
        limits_source = "declared_snapshot"
        policy_hash = None
        if snapshot.get("limits_source") not in \
                (None, "declared_snapshot") \
                or snapshot.get(
                    "snapshot_limits_source_ignored") is True:
            claim_source_ignored = True
            findings.append("snapshot_limits_source_ignored")
        if snapshot.get("policy_hash") not in (None, "") \
                or snapshot.get(
                    "snapshot_policy_hash_ignored") is True:
            claim_hash_ignored = True
            findings.append("snapshot_policy_hash_ignored")
        if policy_invalid:
            findings.append("policy_not_object")
        if "limits" not in snapshot:
            limits_embedded = None
        elif isinstance(snapshot.get("limits"), dict):
            limits_embedded = _clean_limits(limits)
        else:
            limits_embedded = []
    for key in limits:
        if key not in _LIMIT_FIELDS:
            unknown_tags.add("limit")
            findings.append("limit_unknown_field")
    raw_open_all = _legs(snapshot, "positions", findings)
    raw_pending_all = _legs(snapshot, "pending", findings)
    raw_open, raw_pending = raw_open_all, raw_pending_all
    if len(raw_open) + len(raw_pending) > _MAX_LEGS:
        findings.append("too_many_legs")
        raw_open, raw_pending = raw_open[:_MAX_LEGS], []
    for book, raws in (("open", raw_open), ("pending", raw_pending)):
        for index, raw in enumerate(raws):
            if isinstance(raw, dict) and any(
                    key not in _LEG_FIELDS for key in raw):
                unknown_tags.add(f"{book}[{index}]")

    captured_at = _parse_time(snapshot.get("captured_at"))
    if captured_at is None:
        findings.append("snapshot_captured_at_invalid")
    built_at = _parse_time(now) if now is not None \
        else datetime.now(timezone.utc)
    if built_at is None:
        findings.append("built_at_invalid")
        built_at = captured_at or datetime.now(timezone.utc)
    age_seconds = (built_at - captured_at).total_seconds() \
        if captured_at is not None else None
    identity_hash = _identity_hash(account)
    if identity_hash is None:
        findings.append("account_identity_missing")

    environment = _norm_word(account.get("environment"))
    if environment not in _ENVIRONMENTS:
        findings.append("account_environment_unknown")
        environment = None
    balance, equity = _dec(account.get("balance")), \
        _dec(account.get("equity"))
    margin_used = _dec(account.get("margin_used"))
    margin_free = _dec(account.get("margin_free"))
    if balance is None or balance <= 0:
        findings.append("account_balance_invalid")
    if equity is None or equity <= 0:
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
            or isinstance(max_positions, bool) \
            or not (1 <= max_positions <= _MAX_POSITIONS_LIMIT):
        findings.append("limit_max_positions_invalid")
        max_positions = None
    max_age = limits.get("max_snapshot_age_seconds")
    if not isinstance(max_age, int) or isinstance(max_age, bool) \
            or not (1 <= max_age <= 86400):
        findings.append("limit_max_snapshot_age_seconds_invalid")
        max_age = None
    if age_seconds is not None and max_age is not None \
            and age_seconds > max_age:
        findings.append(
            f"snapshot_stale:{int(age_seconds)}>{max_age}")
    if age_seconds is not None and age_seconds < \
            -_MAX_FUTURE_SKEW_SECONDS:
        findings.append("snapshot_captured_in_future")

    legs = []
    for book, raws in (("open", raw_open), ("pending", raw_pending)):
        for index, raw in enumerate(raws):
            leg = _parse_leg(raw, book, index, findings)
            if leg is not None:
                legs.append(leg)
    seen_ids = set()
    for leg in legs:
        if leg["id"] is None:
            continue
        if leg["id"] in seen_ids:
            findings.append(
                f"duplicate_leg_id:{_hash8(leg['id'])}")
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

    denominator = min(balance, equity) \
        if balance and equity and balance > 0 and equity > 0 else None

    def pct_of_balance(value):
        return value / balance if balance and balance > 0 else None

    committed_pct = pct_of_balance(committed)
    committed_pct_equity = committed / equity \
        if equity and equity > 0 else None
    limit = pct_limits["max_committed_risk_pct"]
    if limit is not None and denominator is not None \
            and committed > denominator * limit:
        findings.append(
            f"committed_risk_above_limit:{committed:.2f}>"
            f"{denominator * limit:.2f}")
    for label, buckets, name in (
            ("symbol", by_symbol, "max_symbol_risk_pct"),
            ("direction", by_direction, "max_direction_risk_pct"),
            ("playbook", by_playbook, "max_playbook_risk_pct")):
        cap = pct_limits[name]
        if cap is None or denominator is None:
            continue
        for bucket_name in sorted(buckets):
            gross = buckets[bucket_name]["gross_risk"]
            if gross > denominator * cap:
                findings.append(
                    f"{label}_risk_above_limit:{bucket_name}:"
                    f"{gross:.2f}>{denominator * cap:.2f}")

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
    # Declared usage can never floor below the open legs' own margin:
    # margin_used=0 with margined legs is a cap bypass, not netting.
    effective_margin_used = max(margin_used, open_margin) \
        if margin_used is not None else None
    tolerance = max(Decimal(1), equity * Decimal("0.01")) \
        if equity and equity > 0 else Decimal(1)
    if margin_used is not None \
            and abs(margin_used - open_margin) > tolerance:
        findings.append(
            "margin_reconciliation_delta_above_tolerance:"
            f"{margin_used - open_margin:.2f}")
    if margin_free is not None and margin_used is not None \
            and equity is not None and abs(
                margin_free - (equity - margin_used)) > tolerance:
        findings.append(
            "margin_free_inconsistent_with_equity:"
            f"{margin_free:.2f}!={equity - margin_used:.2f}")
    projected_margin = effective_margin_used + pending_margin \
        if effective_margin_used is not None else None
    margin_usage = effective_margin_used / equity \
        if effective_margin_used is not None and equity \
        and equity > 0 else None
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
    markers = {
        "policy_invalid": policy_invalid or None,
        "snapshot_not_object": snapshot_not_object or None,
        "__unknown_fields__": sorted(unknown_tags) or None,
        "snapshot_limits_source_ignored":
            claim_source_ignored or None,
        "snapshot_policy_hash_ignored": claim_hash_ignored or None,
        "snapshot_too_deeply_nested": snapshot_too_deep or None,
        "policy_too_deeply_nested": policy_too_deep or None,
    }
    inputs = _embedded_inputs(
        original_snapshot, identity_hash, limits_embedded,
        limits_source, policy_hash, markers,
        raw_open_all, raw_pending_all)
    rendered_limits = {
        name: (_ratio(pct_limits[name])
               if name in pct_limits else None)
        for name in sorted(_LIMIT_FIELDS)}
    rendered_limits["max_positions"] = max_positions
    rendered_limits["max_snapshot_age_seconds"] = max_age
    body = {
        "schema": SCHEMA,
        "verdict": "blocked" if findings else "evidence_ready",
        "verdict_scope": "ready_vs_embedded_limits_only",
        "environment": environment,
        "captured_at": captured_at.isoformat()
        if captured_at is not None else None,
        "built_at": built_at.isoformat(),
        "snapshot_age_seconds": round(age_seconds, 3)
        if age_seconds is not None else None,
        "max_snapshot_age_seconds": max_age,
        "account_identity_hash": identity_hash,
        "limits": rendered_limits,
        "limits_source": limits_source,
        "policy_hash": policy_hash,
        "inputs": inputs,
        "inputs_hash": _hash(inputs),
        "snapshot_hash": _hash(inputs),
        "counts": {"open": len(open_legs), "pending": len(pending_legs),
                   "total": len(legs), "unstopped": len(unstopped),
                   "symbols": len(by_symbol),
                   "playbooks": len(by_playbook)},
        "balance": _money(balance), "equity": _money(equity),
        "open_risk_money": _money(open_risk),
        "pending_risk_money": _money(pending_risk),
        "committed_risk_money": _money(committed),
        "committed_risk_pct_balance": _ratio(committed_pct),
        "committed_risk_pct_equity": _ratio(committed_pct_equity),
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
            "effective_margin_used": _money(effective_margin_used),
            "reconciliation_tolerance": _money(tolerance),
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


def verify_manifest(manifest, now=None, policy=None) -> dict:
    """Recompute from embedded inputs; every field must match.

    This proves internal consistency and freshness at verify time.
    It cannot prove the embedded snapshot came from a live terminal:
    inputs are self-declared, so a fully self-consistent forgery is
    indistinguishable -- that bound is stated, never hidden.  An
    ``external_policy`` manifest verifies only when the policy is
    supplied again here; the embedded label alone is never trusted.
    Freshness is bounded both ways: expired, or captured/built in
    the future beyond a small clock skew, is a finding.
    """
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"],
                "verdict": None}
    verdict = manifest.get("verdict") \
        if manifest.get("verdict") in ("evidence_ready", "blocked") \
        else None
    if _too_deep(manifest):
        return {"ok": False,
                "findings": ["manifest_too_deeply_nested"],
                "verdict": verdict}
    findings = []

    def finite(value, path="manifest"):
        # Path segments never echo raw key names.
        if isinstance(value, float) and not math.isfinite(value):
            findings.append(f"nonfinite_value:{path}")
        elif isinstance(value, dict):
            for item in value.values():
                finite(item, f"{path}.{{}}")
        elif isinstance(value, list):
            for item in value:
                finite(item, f"{path}[]")

    finite(manifest)
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    if verdict is None:
        findings.append("verdict_unknown")
    for flag, finding in (("promotion_authorized", "promotion_claimed"),
                          ("live_allowed", "live_allowed_claimed"),
                          ("placed", "placed_claimed")):
        if manifest.get(flag) is not False:
            findings.append(finding)
    worst = manifest.get("worst_case")
    if not isinstance(worst, dict):
        findings.append("worst_case_not_object")
    else:
        if worst.get("model") != "correlation_naive_all_stops_hit":
            findings.append("worst_case_model_unnamed")
        if worst.get("diversification_credit_money") not in (0, 0.0) \
                or worst.get("netting_credit_money") not in (0, 0.0):
            findings.append("worst_case_credit_claimed")
        if worst.get("all_stops_hit_money") != \
                manifest.get("committed_risk_money"):
            findings.append("worst_case_not_committed_sum")
    inputs = manifest.get("inputs")
    if not isinstance(inputs, dict):
        findings.append("inputs_missing")
        return {"ok": False, "findings": sorted(set(findings)),
                "verdict": verdict}
    try:
        inputs_digest = _hash(inputs)
    except (TypeError, ValueError, RecursionError):
        inputs_digest = None
    if manifest.get("inputs_hash") != inputs_digest \
            or manifest.get("snapshot_hash") != inputs_digest:
        findings.append("inputs_hash_mismatch")
    built_at = _parse_time(manifest.get("built_at"))
    if built_at is None:
        findings.append("built_at_invalid")
        return {"ok": False, "findings": sorted(set(findings)),
                "verdict": verdict}
    decoded = _decode(inputs)
    if isinstance(decoded, dict) and set(decoded) >= {"__snapshot__"} \
            and "account" not in decoded:
        decoded = decoded["__snapshot__"]
    try:
        recomputed = build_manifest(decoded, now=built_at,
                                    policy=policy)
    except RecursionError:
        return {"ok": False,
                "findings": sorted(set(
                    findings + ["manifest_too_deeply_nested"])),
                "verdict": verdict}
    expected = {key: value for key, value in recomputed.items()
                if key != "manifest_hash"}
    actual = {key: value for key, value in manifest.items()
              if key != "manifest_hash"}
    for key in sorted(set(expected) | set(actual)):
        if actual.get(key) != expected.get(key):
            findings.append(f"field_mismatch:{key}")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    try:
        digest = _hash(body)
    except (TypeError, ValueError, RecursionError):
        digest = None
    if manifest.get("manifest_hash") != digest:
        findings.append("manifest_hash_mismatch")
    verify_at = _parse_time(now) if now is not None \
        else datetime.now(timezone.utc)
    captured_at = _parse_time(manifest.get("captured_at"))
    max_age = manifest.get("max_snapshot_age_seconds")
    if verify_at is None:
        findings.append("verify_time_invalid")
    else:
        if captured_at is not None \
                and isinstance(max_age, int) \
                and not isinstance(max_age, bool) \
                and (verify_at - captured_at).total_seconds() \
                > max_age:
            findings.append("snapshot_expired_at_verify")
        if captured_at is not None and \
                (captured_at - verify_at).total_seconds() \
                > _MAX_FUTURE_SKEW_SECONDS:
            findings.append("snapshot_captured_in_future_at_verify")
        if (built_at - verify_at).total_seconds() \
                > _MAX_FUTURE_SKEW_SECONDS:
            findings.append("manifest_built_in_future_at_verify")
    return {"ok": not findings, "findings": sorted(set(findings)),
            "verdict": verdict}
