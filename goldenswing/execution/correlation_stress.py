"""Correlation-stress evidence: scenario matrix over a declared book.

Book risk (PR11) aggregates exposure and names its worst case
correlation-naive: every quantified stop hit at once, no credit.
This organ stresses that book.  It builds a scenario matrix over the
same declared snapshot -- same-direction cluster shocks, caller-
declared symbol clusters, currency-leg shocks where legs declare
their currency exposure, gap-through-stop multipliers, spread
widening, a pending-fill-then-stop cascade, and margin-call distance
under each scenario -- and bounds the matrix with a named worst and
best case.

Correlation assumptions are explicit.  The default is conservative
and named as such: perfect intra-cluster correlation (1.0), zero
diversification credit, zero netting credit.  A caller may declare a
lower correlation and a diversification credit, but only together
with a declared bound the credit must sit inside (and under a hard
cap); even then the credit appears only in its own labelled
assumption scenario, never in the worst bounded case, and is
labelled assumption-not-proof in the manifest itself.  Undeclared
stress parameters fall back to named conservative defaults *and* a
finding, so a manifest built on defaults can never be
``evidence_ready``: ready requires the caller to have declared the
assumptions the arithmetic rests on.

Hardening mirrors book-risk (PR11).  The sanitized, allowlisted
inputs (account identity hashed, unknown/secret-bearing fields
withheld and named) and the applied limits are embedded so verify
recomputes every field from them; the verdict vocabulary is closed
and a rehashed tamper therefore fails recomputation.  Limits carry
their source: ``external_policy`` is only ever minted when a policy
is actually supplied to build/verify -- a snapshot- or manifest-
supplied provenance claim is stripped and named, never honoured.
Capture timestamp + identity hash + a declared max age bound
freshness in both directions (stale and future-dated block at build
and at verify).  Declared margin usage is floored at the open legs'
own margin sum and reconciled against equity/margin_free; loss caps
judge against ``min(balance, equity)``.  Symbols, currencies, sides
and cluster references are case-normalised to one canonical form (or
rejected named), duplicate cluster names are named and never
overwrite.  Numeric strings are refused, magnitudes are bounded,
and rendering is ``allow_nan=False`` so no ``inf``/``Infinity`` can
be emitted or accepted.  Unhashable/malformed fields are named
findings, and findings never echo raw values (safe identifiers only,
everything else is a type placeholder).

Missing fields are named, never silently defaulted.  An unstopped
leg blocks the verdict and makes every scenario loss a stated lower
bound (its risk is unquantified, never zero).  All arithmetic is
Decimal.  ``placed``, ``live_allowed`` and ``promotion_authorized``
are always False: this is recomputable arithmetic over a declared
snapshot, not proof the snapshot matches a live terminal, not a
forecast, and never promotion.  ``evidence_ready`` is scoped to the
embedded limits, whose source is named in the manifest.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

SCHEMA = "goldenswing-correlation-stress/1"
_VERDICTS = {"evidence_ready", "blocked"}
_SIDES = {"long", "short"}
_PENDING_KINDS = {"limit", "stop"}
_ENVIRONMENTS = {"demo", "real", "contest"}
# Named conservative defaults: used only with a finding, never ready.
_DEFAULT_GAP_MULTIPLIER = Decimal("2")
_DEFAULT_SPREAD_WIDENING_MULTIPLIER = Decimal("3")
_DEFAULT_INTRA_CLUSTER_CORRELATION = Decimal("1")
# A declared diversification credit may never exceed this share of
# committed risk, whatever bound the caller declares.
_HARD_MAX_DIVERSIFICATION_CREDIT_PCT = Decimal("0.5")
_MAX_ABS = Decimal("1e15")
_MAX_MONEY = Decimal("1e18")
_MAX_LEGS = 10000
_MAX_DEPTH = 32
_FUTURE_SKEW_SECONDS = 60
_SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_CLUSTER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_SAFE_ECHO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_SECRET_WORD_RE = re.compile(
    r"(password|secret|token|api[_-]?key|credential)", re.I)
_SNAPSHOT_FIELDS = {"account", "positions", "pending", "stress",
                    "captured_at"}
_ACCOUNT_FIELDS = {"environment", "balance", "equity", "margin_used",
                   "margin_free", "margin_call_level", "account_id",
                   "login", "server", "identity_hash"}
_STRESS_FIELDS = {"gap_multiplier", "spread_widening_multiplier",
                  "intra_cluster_correlation",
                  "diversification_credit_pct",
                  "max_diversification_credit_pct", "clusters",
                  "limits"}
_LIMIT_FIELDS = {"max_stressed_loss_pct_balance",
                 "max_cluster_loss_pct_balance",
                 "min_margin_call_distance_pct_equity",
                 "max_snapshot_age_seconds"}
_LEG_FIELDS = {"id", "symbol", "side", "kind", "entry", "stop",
               "volume", "tick_size", "tick_value", "margin",
               "spread", "currency_legs"}
_CLUSTER_FIELDS = {"name", "symbols"}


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


def _safe_echo(value) -> str:
    """Echo only short safe identifiers; never republish raw values."""
    if isinstance(value, str) and _SAFE_ECHO_RE.match(value) \
            and not _SECRET_WORD_RE.search(value):
        return value
    if isinstance(value, int) and not isinstance(value, bool) \
            and abs(value) <= 10 ** 12:
        return str(value)
    return f"<{type(value).__name__}>"


def _norm_word(value):
    return value.strip().lower() if isinstance(value, str) else None


def _norm_symbol(value):
    if not isinstance(value, str):
        return None
    symbol = value.strip().upper()
    return symbol if _SYMBOL_RE.match(symbol) else None


def _norm_currency(value):
    if not isinstance(value, str):
        return None
    ccy = value.strip().upper()
    return ccy if _CURRENCY_RE.match(ccy) else None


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
    if isinstance(account_id, (str, int)) \
            and not isinstance(account_id, bool) \
            and str(account_id).strip():
        material = f"account_id:{account_id}"
    elif isinstance(login, (str, int)) \
            and not isinstance(login, bool) \
            and isinstance(server, str) \
            and str(login).strip() and server.strip():
        material = f"login:{login}|server:{server.strip()}"
    else:
        return None
    return hashlib.sha256(
        f"goldenswing-correlation-stress-identity:{material}".encode()
    ).hexdigest()


def _sanitize(value, depth=0, budget=None):
    """JSON-safe copy for embedding; bounded depth/size/strings."""
    if budget is None:
        budget = [40000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 12:
        return {"__truncated__": True}
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= 10 ** 18 else {
            "__huge_int__": 1 if value > 0 else -1}
    if isinstance(value, float):
        return value if math.isfinite(value) else {
            "__nonfinite__": str(value)}
    if isinstance(value, Decimal):
        return {"__decimal__": str(value)}
    if isinstance(value, str):
        return value[:1000]
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            name = key if isinstance(key, str) else f"__key__:{key!r}"
            if _SECRET_WORD_RE.search(name):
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
    if depth > 16:
        return "__truncated__"
    if isinstance(value, dict):
        if set(value) == {"__decimal__"}:
            try:
                return Decimal(str(value["__decimal__"]))
            except InvalidOperation:
                return None
        if set(value) == {"__nonfinite__"}:
            return float(value["__nonfinite__"])
        if set(value) == {"__huge_int__"}:
            return 10 ** 19 * (1 if value["__huge_int__"] >= 0 else -1)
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


def _allowlist(raw, fields, label, unknown):
    """Keep only known fields; name (safely) and drop the rest, so a
    credential misplaced under an extra key is never republished."""
    if not isinstance(raw, dict):
        return raw
    out = {}
    for key, item in raw.items():
        if key in fields:
            out[key] = item
        else:
            unknown.append(f"{label}_unknown_field:{_safe_echo(key)}")
    return out


def _embedded_inputs(snapshot, identity_hash, limits, policy_supplied,
                     build_flags):
    """Allowlisted sanitized snapshot for recomputation.

    Provenance (limits_source/policy_hash) is deliberately NOT
    embedded: it is minted only from a policy actually supplied to
    build/verify, so embedded inputs cannot forge it.  When a policy
    is supplied its limits replace the snapshot's in the embedding.
    """
    unknown = build_flags["unknown_fields"]
    inputs = {}
    for key in ("captured_at",):
        if key in snapshot:
            inputs[key] = _sanitize(snapshot[key])
    account = _allowlist(snapshot.get("account"), _ACCOUNT_FIELDS,
                         "account", unknown) \
        if isinstance(snapshot.get("account"), dict) \
        else snapshot.get("account")
    if isinstance(account, dict):
        account = dict(account)
        for key in ("account_id", "login", "server"):
            account.pop(key, None)
        if identity_hash:
            account["identity_hash"] = identity_hash
        else:
            account.pop("identity_hash", None)
    if "account" in snapshot:
        inputs["account"] = _sanitize(account)
    for book in ("positions", "pending"):
        raws = snapshot.get(book)
        if isinstance(raws, list):
            cleaned = []
            for index, raw in enumerate(raws):
                label = "open" if book == "positions" else "pending"
                cleaned.append(_allowlist(
                    raw, _LEG_FIELDS, f"{label}[{index}]", unknown)
                    if isinstance(raw, dict) else raw)
            inputs[book] = _sanitize(cleaned)
        elif book in snapshot:
            inputs[book] = _sanitize(raws)
    stress = snapshot.get("stress")
    if isinstance(stress, dict):
        stress = dict(_allowlist(stress, _STRESS_FIELDS, "stress",
                                 unknown))
        if isinstance(stress.get("limits"), dict):
            stress["limits"] = _allowlist(
                stress["limits"], _LIMIT_FIELDS, "limit", unknown)
        if isinstance(stress.get("clusters"), list):
            clusters = []
            for index, cluster in enumerate(stress["clusters"]):
                clusters.append(_allowlist(
                    cluster, _CLUSTER_FIELDS,
                    f"stress_clusters[{index}]", unknown)
                    if isinstance(cluster, dict) else cluster)
            stress["clusters"] = clusters
        if policy_supplied:
            stress["limits"] = limits
        inputs["stress"] = _sanitize(stress)
    elif "stress" in snapshot:
        inputs["stress"] = _sanitize(stress)
        if policy_supplied and isinstance(inputs["stress"], dict):
            inputs["stress"]["limits"] = _sanitize(limits)
    if build_flags["unknown_fields"] \
            or build_flags["provenance_claim_stripped"] \
            or build_flags["policy_invalid"]:
        inputs["__build_flags__"] = {
            "unknown_fields": sorted(set(build_flags["unknown_fields"])),
            "provenance_claim_stripped":
                bool(build_flags["provenance_claim_stripped"]),
            "policy_invalid": bool(build_flags["policy_invalid"]),
        }
    return inputs


def _money(value):
    if value is None or not value.is_finite() \
            or abs(value) > _MAX_MONEY:
        return None
    out = round(float(value), 2)
    return out if math.isfinite(out) else None


def _ratio(value):
    if value is None or not value.is_finite() \
            or abs(value) > _MAX_MONEY:
        return None
    out = round(float(value), 6)
    return out if math.isfinite(out) else None


def _obj(snapshot, key, findings):
    value = snapshot.get(key)
    if not isinstance(value, dict):
        findings.append(f"{key}_not_object")
        return {}
    return value


def _parse_leg(raw, book, index, findings):
    tag = f"{book}[{index}]"
    if not isinstance(raw, dict):
        findings.append(f"{tag}_not_object")
        return None
    raw_id = raw.get("id")
    leg_id = str(raw_id).strip() \
        if isinstance(raw_id, (str, int)) \
        and not isinstance(raw_id, bool) else None
    leg = {"book": book, "id": leg_id,
           "symbol": _norm_symbol(raw.get("symbol")),
           "side": _norm_word(raw.get("side"))}
    if not leg_id or len(leg_id) > 128:
        findings.append(f"{tag}_id_invalid")
        leg["id"] = leg_id if leg_id and len(leg_id) <= 128 else None
    if leg["symbol"] is None:
        findings.append(
            f"{tag}_symbol_invalid:{_safe_echo(raw.get('symbol'))}")
        leg["symbol"] = "__invalid__"
    if leg["side"] not in _SIDES:
        findings.append(
            f"{tag}_side_unknown:{_safe_echo(raw.get('side'))}")
        leg["side"] = "__invalid__"
    if book == "pending" \
            and _norm_word(raw.get("kind")) not in _PENDING_KINDS:
        findings.append(
            f"{tag}_kind_unknown:{_safe_echo(raw.get('kind'))}")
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
            if not risk.is_finite() or risk > _MAX_MONEY:
                findings.append(f"{tag}_risk_out_of_range")
                risk = None
    leg["risk_money"] = risk
    # Spread in price units, only if declared; widening cost is
    # unquantified (named, lower bound) when it is not.
    spread = _dec(raw.get("spread")) if raw.get("spread") is not None \
        else None
    if raw.get("spread") is not None and (spread is None or spread < 0):
        findings.append(f"{tag}_spread_invalid")
        spread = None
    spread_cost = spread / tick_size * tick_value * volume \
        if None not in (spread, tick_size, tick_value, volume) \
        and tick_size > 0 and tick_value > 0 and volume > 0 else None
    if spread_cost is not None and (not spread_cost.is_finite()
                                    or spread_cost > _MAX_MONEY):
        findings.append(f"{tag}_spread_out_of_range")
        spread_cost = None
    leg["spread_cost_money"] = spread_cost
    if leg["spread_cost_money"] is None:
        findings.append(f"{tag}_spread_undeclared")
    # Currency legs: signed dict {"EUR": 1, "USD": -1} or unsigned
    # list ["EUR", "USD"].  Codes are case-normalised to one bucket;
    # a case-variant duplicate is named, never double-counted.
    legs_ccy = raw.get("currency_legs")
    leg["currency_legs"] = {}
    leg["currency_legs_unsigned"] = False
    if isinstance(legs_ccy, dict) and legs_ccy:
        for ccy, sign in legs_ccy.items():
            parsed = _dec(sign)
            norm = _norm_currency(ccy)
            if norm is None or parsed not in (Decimal(1), Decimal(-1)):
                findings.append(
                    f"{tag}_currency_leg_invalid:{_safe_echo(ccy)}")
            elif norm in leg["currency_legs"]:
                findings.append(
                    f"{tag}_currency_leg_duplicate:{norm}")
            else:
                leg["currency_legs"][norm] = parsed
    elif isinstance(legs_ccy, list) and legs_ccy:
        leg["currency_legs_unsigned"] = True
        for ccy in legs_ccy:
            norm = _norm_currency(ccy)
            if norm is None:
                findings.append(
                    f"{tag}_currency_leg_invalid:{_safe_echo(ccy)}")
            elif norm in leg["currency_legs"]:
                findings.append(
                    f"{tag}_currency_leg_duplicate:{norm}")
            else:
                leg["currency_legs"][norm] = Decimal(1)
    elif legs_ccy is not None:
        findings.append(f"{tag}_currency_legs_invalid")
    return leg


def _declared_or_default(stress, name, default, findings, valid):
    """Caller-declared value, else named conservative default+finding."""
    raw = stress.get(name)
    value = _dec(raw) if raw is not None else None
    if value is not None and valid(value):
        return value, "caller_declared"
    if raw is not None:
        findings.append(f"stress_{name}_invalid:{_safe_echo(raw)}")
    else:
        findings.append(
            f"stress_{name}_undeclared_default_conservative:{default}")
    return default, "default_conservative"


def build_manifest(snapshot, now=None, policy=None,
                   _from_embedded=False) -> dict:
    """Stress one declared book; never place, close or promote.

    ``policy`` (a limits dict) is authoritative when supplied and is
    embedded with source ``external_policy``; otherwise the
    snapshot's own stress limits apply and are embedded as
    ``declared_snapshot`` so a lax cap can never hide behind
    ``evidence_ready``.  A snapshot-supplied ``limits_source`` /
    ``policy_hash`` claim is stripped and named, never honoured.
    """
    findings: list[str] = []
    original = snapshot
    if not isinstance(snapshot, dict):
        snapshot = {}
        findings.append("snapshot_not_object")
    build_flags = {"unknown_fields": [],
                   "provenance_claim_stripped": False,
                   "policy_invalid": False}
    if _from_embedded and isinstance(
            snapshot.get("__build_flags__"), dict):
        flags = snapshot["__build_flags__"]
        if isinstance(flags.get("unknown_fields"), list):
            build_flags["unknown_fields"] = [
                item for item in flags["unknown_fields"]
                if isinstance(item, str)]
        build_flags["provenance_claim_stripped"] = \
            flags.get("provenance_claim_stripped") is True
        build_flags["policy_invalid"] = \
            flags.get("policy_invalid") is True
    for key in snapshot:
        if key == "__build_flags__" and _from_embedded:
            continue
        if key in ("limits_source", "policy_hash"):
            build_flags["provenance_claim_stripped"] = True
        elif key not in _SNAPSHOT_FIELDS:
            build_flags["unknown_fields"].append(
                f"snapshot_unknown_field:{_safe_echo(key)}")
    if build_flags["provenance_claim_stripped"]:
        findings.append("limits_provenance_snapshot_supplied_ignored")
    account = _obj(snapshot, "account", findings)
    stress = _obj(snapshot, "stress", findings)
    raw_open = snapshot.get("positions")
    if not isinstance(raw_open, list):
        findings.append("positions_not_list")
        raw_open = []
    raw_pending = snapshot.get("pending")
    if not isinstance(raw_pending, list):
        findings.append("pending_not_list")
        raw_pending = []
    if len(raw_open) + len(raw_pending) > _MAX_LEGS:
        findings.append("too_many_legs")
        raw_open, raw_pending = raw_open[:_MAX_LEGS], []

    # Freshness + identity: stale/future/anonymous never ready.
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
        findings.append(
            "account_environment_unknown:"
            f"{_safe_echo(account.get('environment'))}")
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
    # Margin-call level as equity/margin_used fraction (0.5 = 50%).
    # Undeclared means distance is null and named, never assumed.
    margin_call_level = _dec(account.get("margin_call_level")) \
        if account.get("margin_call_level") is not None else None
    if margin_call_level is None:
        findings.append("account_margin_call_level_undeclared")
    elif not (0 < margin_call_level <= 2):
        findings.append(
            f"account_margin_call_level_invalid:{margin_call_level}")
        margin_call_level = None

    gap_multiplier, gap_source = _declared_or_default(
        stress, "gap_multiplier", _DEFAULT_GAP_MULTIPLIER, findings,
        lambda v: 1 <= v <= 100)
    spread_multiplier, spread_source = _declared_or_default(
        stress, "spread_widening_multiplier",
        _DEFAULT_SPREAD_WIDENING_MULTIPLIER, findings,
        lambda v: 1 <= v <= 100)
    correlation, correlation_source = _declared_or_default(
        stress, "intra_cluster_correlation",
        _DEFAULT_INTRA_CLUSTER_CORRELATION, findings,
        lambda v: 0 <= v <= 1)

    # Diversification credit: only caller-declared AND bounded.
    credit_pct = _dec(stress.get("diversification_credit_pct")) \
        if stress.get("diversification_credit_pct") is not None else None
    credit_bound = _dec(stress.get("max_diversification_credit_pct")) \
        if stress.get("max_diversification_credit_pct") is not None \
        else None
    credit_applied = Decimal(0)
    if credit_pct is not None and credit_pct != 0:
        if credit_pct < 0:
            findings.append("diversification_credit_negative")
        elif credit_bound is None:
            findings.append("diversification_credit_unbounded")
        elif credit_bound < 0 or credit_bound > \
                _HARD_MAX_DIVERSIFICATION_CREDIT_PCT:
            findings.append(
                f"diversification_credit_bound_above_hard_cap:"
                f"{credit_bound}>{_HARD_MAX_DIVERSIFICATION_CREDIT_PCT}")
        elif credit_pct > credit_bound:
            findings.append(
                f"diversification_credit_above_declared_bound:"
                f"{credit_pct}>{credit_bound}")
        elif correlation_source != "caller_declared" \
                or correlation >= 1:
            findings.append(
                "diversification_credit_without_declared_correlation_"
                "below_1")
        else:
            credit_applied = credit_pct
    elif credit_pct is not None and credit_pct < 0:
        findings.append("diversification_credit_negative")
    if stress.get("diversification_credit_pct") is not None \
            and credit_pct is None:
        findings.append("diversification_credit_invalid")
    if stress.get("max_diversification_credit_pct") is not None \
            and credit_bound is None:
        findings.append("diversification_credit_bound_invalid")

    # Applied limits + source, embedded.  Policy wins when supplied.
    policy_invalid = policy is not None and not isinstance(policy, dict)
    if build_flags["policy_invalid"]:
        policy_invalid = True
    if policy is not None:
        limits = policy if isinstance(policy, dict) else {}
        if policy_invalid and not build_flags["policy_invalid"]:
            findings.append("policy_not_object")
        limits_source = "external_policy"
        policy_hash = _hash(_sanitize(
            _allowlist(limits, _LIMIT_FIELDS, "limit",
                       build_flags["unknown_fields"])))
        limits = _allowlist(limits, _LIMIT_FIELDS, "limit",
                            build_flags["unknown_fields"])
    else:
        limits = stress.get("limits")
        if not isinstance(limits, dict):
            findings.append("stress_limits_not_object")
            limits = {}
        limits_source = "declared_snapshot"
        policy_hash = None
        if policy_invalid:
            findings.append("policy_not_object")
    pct_limits = {}
    for name in ("max_stressed_loss_pct_balance",
                 "max_cluster_loss_pct_balance",
                 "min_margin_call_distance_pct_equity"):
        value = _dec(limits.get(name))
        if value is None or not (0 < value <= 1):
            findings.append(f"stress_limit_{name}_invalid")
            value = None
        pct_limits[name] = value
    max_age = limits.get("max_snapshot_age_seconds")
    if not isinstance(max_age, int) or isinstance(max_age, bool) \
            or not (1 <= max_age <= 86400):
        findings.append("stress_limit_max_snapshot_age_seconds_invalid")
        max_age = None
    if age_seconds is not None and max_age is not None \
            and age_seconds > max_age:
        findings.append(f"snapshot_stale:{int(age_seconds)}>{max_age}")
    if age_seconds is not None and age_seconds < -_FUTURE_SKEW_SECONDS:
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
                f"duplicate_leg_id:{_safe_echo(leg['id'])}")
        seen_ids.add(leg["id"])
    open_legs = [leg for leg in legs if leg["book"] == "open"]
    pending_legs = [leg for leg in legs if leg["book"] == "pending"]
    unstopped = [leg for leg in legs if not leg["stopped"]]
    if unstopped:
        findings.append(f"unstopped_legs:{len(unstopped)}")
    if not legs:
        findings.append("book_empty")
    if legs and not any(leg["currency_legs"] for leg in legs):
        findings.append("currency_legs_undeclared_for_all_legs")
    elif any(not leg["currency_legs"] for leg in legs):
        findings.append("currency_legs_undeclared_for_some_legs")

    def risk_sum(subset):
        return sum((leg["risk_money"] for leg in subset
                    if leg["risk_money"] is not None), Decimal(0))

    open_risk, pending_risk = risk_sum(open_legs), risk_sum(pending_legs)
    committed = open_risk + pending_risk
    lower_bound = bool(unstopped) or any(
        leg["risk_money"] is None for leg in legs)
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
    denominator = min(balance, equity) \
        if balance and equity and balance > 0 and equity > 0 else None
    spread_costs = [leg["spread_cost_money"] for leg in legs]
    spread_complete = bool(legs) and all(
        cost is not None for cost in spread_costs)
    spread_extra = (spread_multiplier - 1) * sum(
        (cost for cost in spread_costs if cost is not None), Decimal(0))

    def margin_distance(loss, margin_basis):
        """Equity headroom above the margin-call level after loss."""
        if equity is None or margin_call_level is None \
                or margin_basis is None:
            return None
        return (equity - loss) - margin_call_level * margin_basis

    scenarios = {}

    def add_scenario(name, loss, margin_basis, basis, *,
                     cluster=False, assumption=None):
        distance = margin_distance(loss, margin_basis)
        scenarios[name] = {
            "loss_money": _money(loss),
            "loss_pct_balance": _ratio(loss / balance)
            if balance and balance > 0 else None,
            "loss_pct_min_balance_equity": _ratio(loss / denominator)
            if denominator else None,
            "equity_after_money": _money(equity - loss)
            if equity is not None else None,
            "margin_used_basis_money": _money(margin_basis),
            "margin_call_distance_money": _money(distance),
            "margin_call_distance_pct_equity": _ratio(distance / equity)
            if distance is not None and equity and equity > 0 else None,
            "is_lower_bound": lower_bound or (
                "spread" in name and not spread_complete),
            "basis": basis,
            "assumption": assumption,
        }
        if distance is not None and distance <= 0:
            findings.append(f"stress_scenario_breaches_margin_call:{name}")
        cap_name = "max_cluster_loss_pct_balance" if cluster \
            else "max_stressed_loss_pct_balance"
        cap = pct_limits[cap_name]
        if cap is not None and denominator is not None \
                and loss > denominator * cap:
            findings.append(
                f"stress_loss_above_limit:{name}:{loss:.2f}>"
                f"{denominator * cap:.2f}")
        min_distance = pct_limits["min_margin_call_distance_pct_equity"]
        if min_distance is not None and distance is not None \
                and equity and equity > 0 \
                and distance < equity * min_distance:
            findings.append(
                f"margin_call_distance_below_limit:{name}:"
                f"{distance:.2f}<{equity * min_distance:.2f}")
        return loss

    # Baseline: PR11's correlation-naive all-stops-hit, restated.
    add_scenario("all_stops_hit_correlation_naive", committed,
                 projected_margin,
                 "every quantified stop hit at once; no correlation, "
                 "diversification or netting credit")
    # Same-direction cluster shocks.
    cluster_losses = {}
    for side in sorted(_SIDES):
        loss = risk_sum([leg for leg in legs if leg["side"] == side])
        cluster_losses[f"same_direction_{side}_cluster_shock"] = loss
        add_scenario(f"same_direction_{side}_cluster_shock", loss,
                     projected_margin,
                     f"every {side} leg stopped at once; opposite "
                     f"side assumed untouched, no netting credit",
                     cluster=True)
    # Caller-declared symbol clusters.  Names/symbols are
    # case-normalised; a duplicate name (any case) is named and the
    # first declaration stands -- never a silent overwrite.
    declared_clusters = stress.get("clusters")
    if declared_clusters is not None and not isinstance(
            declared_clusters, list):
        findings.append("stress_clusters_not_list")
        declared_clusters = []
    seen_cluster_names = set()
    for index, cluster in enumerate(declared_clusters or []):
        if not isinstance(cluster, dict) \
                or not isinstance(cluster.get("name"), str) \
                or not _CLUSTER_NAME_RE.match(cluster["name"].strip()) \
                or not isinstance(cluster.get("symbols"), list) \
                or not cluster.get("symbols"):
            findings.append(f"stress_clusters[{index}]_invalid")
            continue
        name = cluster["name"].strip()
        if name.lower() in seen_cluster_names:
            findings.append(
                f"stress_cluster_duplicate_name:{_safe_echo(name)}")
            continue
        seen_cluster_names.add(name.lower())
        symbols = set()
        for raw_symbol in cluster["symbols"]:
            norm = _norm_symbol(raw_symbol)
            if norm is None:
                findings.append(
                    f"stress_cluster_symbol_invalid:{name}:"
                    f"{_safe_echo(raw_symbol)}")
            else:
                symbols.add(norm)
        unknown = symbols - {leg["symbol"] for leg in legs}
        if unknown:
            findings.append(
                f"stress_cluster_unknown_symbols:{name}:"
                f"{sorted(unknown)}")
        loss = risk_sum([leg for leg in legs
                         if leg["symbol"] in symbols])
        scenario_name = f"declared_cluster_shock:{name}"
        cluster_losses[scenario_name] = loss
        add_scenario(scenario_name, loss, projected_margin,
                     "every leg in the caller-declared symbol cluster "
                     "stopped at once", cluster=True)
    # Currency-leg shocks: adverse single-currency move.  Signed legs
    # bound the loss at the larger exposed side; unsigned legs are
    # gross, named as such.
    by_ccy = defaultdict(lambda: {"long_ccy": Decimal(0),
                                  "short_ccy": Decimal(0),
                                  "unsigned": False})
    for leg in legs:
        if leg["risk_money"] is None:
            continue
        for ccy, sign in leg["currency_legs"].items():
            bucket = by_ccy[ccy]
            bucket["long_ccy" if sign > 0 else "short_ccy"] += \
                leg["risk_money"]
            bucket["unsigned"] = bucket["unsigned"] or \
                leg["currency_legs_unsigned"]
    for ccy in sorted(by_ccy):
        bucket = by_ccy[ccy]
        if bucket["unsigned"]:
            loss = bucket["long_ccy"] + bucket["short_ccy"]
            basis = "unsigned currency legs: gross sum, no sign " \
                    "convention declared"
        else:
            loss = max(bucket["long_ccy"], bucket["short_ccy"])
            basis = "adverse single-currency move hits the larger " \
                    "signed side; the other side is not credited " \
                    "as a gain"
        name = f"currency_leg_shock:{ccy}"
        cluster_losses[name] = loss
        add_scenario(name, loss, projected_margin, basis, cluster=True)
    # Gap through stops.
    add_scenario("gap_through_stop_open_only",
                 open_risk * gap_multiplier, effective_margin_used,
                 f"open stops gapped through at {gap_multiplier}x "
                 f"stop distance ({gap_source}); pending assumed "
                 f"not filled")
    add_scenario("gap_through_stop_all_committed",
                 committed * gap_multiplier, projected_margin,
                 f"every committed stop gapped through at "
                 f"{gap_multiplier}x stop distance ({gap_source})")
    # Spread widening on top of all stops hit.
    add_scenario("spread_widening_all_stops_hit",
                 committed + spread_extra, projected_margin,
                 f"all stops hit plus spread widened to "
                 f"{spread_multiplier}x declared spread "
                 f"({spread_source})"
                 + ("" if spread_complete else
                    "; legs without declared spread excluded, "
                    "loss is a lower bound"))
    # Pending-fill-then-stop cascade.
    add_scenario("pending_fill_then_stop_cascade", committed,
                 projected_margin,
                 "every pending fills (margin projected) then every "
                 "stop hits; loss equals committed, margin basis is "
                 "the stressed quantity")
    add_scenario("pending_fill_then_gap_cascade",
                 open_risk + pending_risk * gap_multiplier,
                 projected_margin,
                 f"every pending fills then gaps through its stop at "
                 f"{gap_multiplier}x ({gap_source}); open stops hit "
                 f"at their levels")
    # Declared+bounded diversification credit: its own scenario only.
    credit_money = committed * credit_applied
    if credit_applied > 0:
        add_scenario(
            "declared_diversification_credit_assumption",
            committed - credit_money, projected_margin,
            "caller-declared correlation and bounded credit applied "
            "to the correlation-naive baseline",
            assumption="assumption_not_proof: declared correlation "
                       f"{correlation} and credit {credit_applied} "
                       f"within declared bound {credit_bound}; "
                       "never applied to worst_bounded")
    # Bounds over the matrix.  Worst takes no credit, ever.
    worst_loss = committed * gap_multiplier + spread_extra
    add_scenario("worst_bounded", worst_loss, projected_margin,
                 "gap-through-stop on all committed plus spread "
                 "widening; zero diversification credit, zero "
                 "netting credit, unstopped risk excluded and named")
    best_name = min(cluster_losses, key=cluster_losses.get) \
        if cluster_losses else None
    best_loss = cluster_losses[best_name] if best_name else None

    # Embedded inputs are built last so unknown-field findings from
    # every section are collected into the build flags; they join
    # the verdict findings here.
    inputs = _embedded_inputs(
        original if isinstance(original, dict) else {},
        identity_hash, limits, policy is not None, build_flags)
    findings.extend(build_flags["unknown_fields"])
    rendered_limits = {
        name: _ratio(pct_limits[name]) for name in (
            "max_stressed_loss_pct_balance",
            "max_cluster_loss_pct_balance",
            "min_margin_call_distance_pct_equity")}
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
                   "symbols": len({leg["symbol"] for leg in legs}),
                   "currencies_declared": sorted(by_ccy)},
        "balance": _money(balance), "equity": _money(equity),
        "committed_risk_money": _money(committed),
        "committed_risk_is_lower_bound": lower_bound,
        "assumptions": {
            "gap_multiplier": _ratio(gap_multiplier),
            "gap_multiplier_source": gap_source,
            "spread_widening_multiplier": _ratio(spread_multiplier),
            "spread_widening_multiplier_source": spread_source,
            "spread_complete": spread_complete,
            "spread_widening_extra_money": _money(spread_extra),
            "intra_cluster_correlation": _ratio(correlation),
            "intra_cluster_correlation_source": correlation_source,
            "diversification_credit_pct": _ratio(credit_applied),
            "diversification_credit_money": _money(credit_money),
            "diversification_credit_bound_pct": _ratio(credit_bound),
            "diversification_credit_hard_cap_pct": _ratio(
                _HARD_MAX_DIVERSIFICATION_CREDIT_PCT),
            "diversification_credit_label":
                "assumption_not_proof" if credit_applied > 0
                else "none_taken",
            "netting_credit_money": 0.0,
            "correlation_model": "declared" if correlation_source
                == "caller_declared" else "default_conservative_"
                "perfect_correlation",
        },
        "margin": {
            "margin_used": _money(margin_used),
            "effective_margin_used": _money(effective_margin_used),
            "open_leg_margin_sum": _money(open_margin),
            "reconciliation_delta": _money(margin_used - open_margin)
            if margin_used is not None else None,
            "reconciliation_tolerance": _money(tolerance),
            "margin_free": _money(margin_free),
            "pending_margin_if_filled": _money(pending_margin),
            "projected_margin_used": _money(projected_margin),
            "margin_call_level": _ratio(margin_call_level),
            "margin_call_distance_now_money": _money(
                margin_distance(Decimal(0), effective_margin_used)),
            "margin_call_distance_projected_money": _money(
                margin_distance(Decimal(0), projected_margin)),
        },
        "scenarios": scenarios,
        "bounds": {
            "worst_bounded_scenario": "worst_bounded",
            "worst_bounded_loss_money": _money(worst_loss),
            "worst_bounded_is_lower_bound": lower_bound
            or not spread_complete,
            "worst_bounded_excludes": [
                "unstopped_leg_risk_unquantified",
                "gap_beyond_declared_multiplier",
                "spread_beyond_declared_multiplier",
                "legs_without_declared_spread"
                if not spread_complete else "nothing_declared_missing",
            ],
            "best_bounded_scenario": best_name,
            "best_bounded_loss_money": _money(best_loss),
            "best_bounded_label": "smallest single cluster shock in "
                                  "the matrix; a lower envelope of "
                                  "the declared scenarios, not a "
                                  "forecast and not a floor on loss",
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
    ``external_policy`` claim is only honoured when the caller
    supplies that policy here; provenance inside the manifest or
    its embedded inputs mints nothing.
    """
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"],
                "verdict": None}
    findings = []

    # Iterative walk: nonfinite values and pathological depth are
    # named findings, never a RecursionError traceback.
    stack = [(manifest, "manifest", 0)]
    while stack:
        value, path, depth = stack.pop()
        if depth > _MAX_DEPTH:
            findings.append("manifest_too_deep")
            continue
        if isinstance(value, float) and not math.isfinite(value):
            findings.append(f"nonfinite_value:{path}")
        elif isinstance(value, dict):
            for key, item in value.items():
                stack.append((item, f"{path}.{_safe_echo(key)}",
                              depth + 1))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                stack.append((item, f"{path}[{index}]", depth + 1))
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    if manifest.get("verdict") not in _VERDICTS:
        findings.append("verdict_unknown")
    for flag, finding in (("promotion_authorized", "promotion_claimed"),
                          ("live_allowed", "live_allowed_claimed"),
                          ("placed", "placed_claimed")):
        if manifest.get(flag) is not False:
            findings.append(finding)
    if manifest.get("verdict") == "evidence_ready" \
            and manifest.get("findings"):
        findings.append("ready_with_findings")
    assumptions = manifest.get("assumptions") \
        if isinstance(manifest.get("assumptions"), dict) else {}
    scenarios = manifest.get("scenarios") \
        if isinstance(manifest.get("scenarios"), dict) else {}
    bounds = manifest.get("bounds") \
        if isinstance(manifest.get("bounds"), dict) else {}
    committed = _dec(manifest.get("committed_risk_money"))
    gap = _dec(assumptions.get("gap_multiplier"))
    spread_extra = _dec(assumptions.get("spread_widening_extra_money"))
    worst = _dec(bounds.get("worst_bounded_loss_money"))
    if None in (committed, gap, spread_extra, worst):
        findings.append("bounds_unquantified")
    elif abs(worst - (committed * gap + spread_extra)) > Decimal("0.01"):
        # Any credit (or other shaving) inside the worst case lands here.
        findings.append("worst_bounded_not_gap_plus_spread_no_credit")
    if assumptions.get("netting_credit_money") not in (0, 0.0):
        findings.append("netting_credit_claimed")
    credit_pct = _dec(assumptions.get("diversification_credit_pct")) \
        or Decimal(0)
    credit_bound = _dec(
        assumptions.get("diversification_credit_bound_pct"))
    if credit_pct > 0:
        if credit_bound is None or credit_pct > credit_bound \
                or credit_bound > _HARD_MAX_DIVERSIFICATION_CREDIT_PCT:
            findings.append("diversification_credit_unbounded_claimed")
        if assumptions.get("diversification_credit_label") != \
                "assumption_not_proof":
            findings.append("diversification_credit_unlabelled")
        scenario = scenarios.get(
            "declared_diversification_credit_assumption")
        scenario = scenario if isinstance(scenario, dict) else {}
        if "assumption_not_proof" not in str(
                scenario.get("assumption") or ""):
            findings.append("diversification_credit_scenario_unlabelled")
    baseline = scenarios.get("all_stops_hit_correlation_naive")
    baseline = baseline if isinstance(baseline, dict) else {}
    if baseline.get("loss_money") != manifest.get("committed_risk_money"):
        findings.append("baseline_not_committed_sum")
    if manifest.get("verdict") == "evidence_ready" and any(
            assumptions.get(f"{name}_source") == "default_conservative"
            for name in ("gap_multiplier", "spread_widening_multiplier",
                         "intra_cluster_correlation")):
        findings.append("ready_on_default_conservative_assumptions")
    if manifest.get("limits_source") not in (
            "declared_snapshot", "external_policy"):
        findings.append("limits_source_unknown")
    elif manifest.get("limits_source") == "external_policy" \
            and policy is None:
        findings.append("external_policy_claimed_without_policy")
    inputs = manifest.get("inputs")
    if not isinstance(inputs, dict):
        findings.append("inputs_missing")
        return {"ok": False, "findings": sorted(set(findings)),
                "verdict": manifest.get("verdict")}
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
                "verdict": manifest.get("verdict")}
    decoded = _decode(inputs)
    recomputed = build_manifest(decoded, now=built_at, policy=policy,
                                _from_embedded=True)
    expected = {key: value for key, value in recomputed.items()
                if key != "manifest_hash"}
    actual = {key: value for key, value in manifest.items()
              if key != "manifest_hash"}
    for key in sorted(set(expected) | set(actual), key=str):
        if actual.get(key) != expected.get(key):
            findings.append(f"field_mismatch:{_safe_echo(key)}")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    try:
        digest = _hash(body)
    except (TypeError, ValueError, RecursionError):
        digest = None
    if manifest.get("manifest_hash") != digest:
        findings.append("manifest_hash_mismatch")
    # Freshness at verify, both directions.
    verify_at = _parse_time(now) if now is not None \
        else datetime.now(timezone.utc)
    captured_at = _parse_time(manifest.get("captured_at"))
    max_age = manifest.get("max_snapshot_age_seconds")
    if verify_at is None:
        findings.append("verify_time_invalid")
    else:
        if captured_at is not None and isinstance(max_age, int) \
                and not isinstance(max_age, bool) \
                and (verify_at - captured_at).total_seconds() > max_age:
            findings.append("snapshot_expired_at_verify")
        if captured_at is not None and (
                captured_at - verify_at).total_seconds() \
                > _FUTURE_SKEW_SECONDS:
            findings.append("snapshot_captured_in_future_at_verify")
        if (built_at - verify_at).total_seconds() \
                > _FUTURE_SKEW_SECONDS:
            findings.append("manifest_built_in_future_at_verify")
    return {"ok": not findings, "findings": sorted(set(findings)),
            "verdict": manifest.get("verdict")}
