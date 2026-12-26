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

Missing fields are named, never silently defaulted.  An unstopped
leg blocks the verdict and makes every scenario loss a stated lower
bound (its risk is unquantified, never zero).  All arithmetic is
Decimal.  ``placed``, ``live_allowed`` and ``promotion_authorized``
are always False: this is recomputable arithmetic over a declared
snapshot, not proof the snapshot matches a live terminal, not a
forecast, and never promotion.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation

SCHEMA = "goldenswing-correlation-stress/1"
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


def _parse_leg(raw, book, index, findings):
    tag = f"{book}[{index}]"
    if not isinstance(raw, dict):
        findings.append(f"{tag}_not_object")
        return None
    leg = {"book": book, "id": raw.get("id"),
           "symbol": raw.get("symbol"), "side": raw.get("side")}
    if leg["id"] is None or isinstance(leg["id"], bool) \
            or not isinstance(leg["id"], (str, int)) or leg["id"] == "":
        findings.append(f"{tag}_id_invalid")
    if not isinstance(leg["symbol"], str) or not leg["symbol"]:
        findings.append(f"{tag}_symbol_invalid")
        leg["symbol"] = "__invalid__"
    if leg["side"] not in _SIDES:
        findings.append(f"{tag}_side_unknown:{leg['side']!r}")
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
    # Spread in price units, only if declared; widening cost is
    # unquantified (named, lower bound) when it is not.
    spread = _dec(raw.get("spread")) if raw.get("spread") is not None \
        else None
    if raw.get("spread") is not None and (spread is None or spread < 0):
        findings.append(f"{tag}_spread_invalid")
        spread = None
    leg["spread_cost_money"] = spread / tick_size * tick_value * volume \
        if None not in (spread, tick_size, tick_value, volume) \
        and tick_size > 0 and tick_value > 0 and volume > 0 else None
    if leg["spread_cost_money"] is None:
        findings.append(f"{tag}_spread_undeclared")
    # Currency legs: signed dict {"EUR": 1, "USD": -1} or unsigned
    # list ["EUR", "USD"].  Absent means undeclared, named once below.
    legs_ccy = raw.get("currency_legs")
    leg["currency_legs"] = {}
    leg["currency_legs_unsigned"] = False
    if isinstance(legs_ccy, dict) and legs_ccy:
        for ccy, sign in legs_ccy.items():
            parsed = _dec(sign)
            if not isinstance(ccy, str) or not ccy \
                    or parsed not in (Decimal(1), Decimal(-1)):
                findings.append(f"{tag}_currency_leg_invalid:{ccy!r}")
            else:
                leg["currency_legs"][ccy] = parsed
    elif isinstance(legs_ccy, list) and legs_ccy:
        leg["currency_legs_unsigned"] = True
        for ccy in legs_ccy:
            if not isinstance(ccy, str) or not ccy:
                findings.append(f"{tag}_currency_leg_invalid:{ccy!r}")
            else:
                leg["currency_legs"][ccy] = Decimal(1)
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
        findings.append(f"stress_{name}_invalid:{raw!r}")
    else:
        findings.append(
            f"stress_{name}_undeclared_default_conservative:{default}")
    return default, "default_conservative"


def build_manifest(snapshot) -> dict:
    """Stress one declared book; never place, close or promote."""
    findings: list[str] = []
    if not isinstance(snapshot, dict):
        snapshot = {}
        findings.append("snapshot_not_object")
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
        lambda v: v >= 1)
    spread_multiplier, spread_source = _declared_or_default(
        stress, "spread_widening_multiplier",
        _DEFAULT_SPREAD_WIDENING_MULTIPLIER, findings, lambda v: v >= 1)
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

    limits = stress.get("limits")
    if not isinstance(limits, dict):
        findings.append("stress_limits_not_object")
        limits = {}
    pct_limits = {}
    for name in ("max_stressed_loss_pct_balance",
                 "max_cluster_loss_pct_balance",
                 "min_margin_call_distance_pct_equity"):
        value = _dec(limits.get(name))
        if value is None or not (0 < value <= 1):
            findings.append(f"stress_limit_{name}_invalid")
            value = None
        pct_limits[name] = value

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
    pending_margin = sum((leg["margin"] for leg in pending_legs
                          if leg["margin"] is not None), Decimal(0))
    projected_margin = margin_used + pending_margin \
        if margin_used is not None else None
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
        if cap is not None and balance and balance > 0 \
                and loss > balance * cap:
            findings.append(
                f"stress_loss_above_limit:{name}:{loss:.2f}>"
                f"{balance * cap:.2f}")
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
    # Caller-declared symbol clusters.
    declared_clusters = stress.get("clusters")
    if declared_clusters is not None and not isinstance(
            declared_clusters, list):
        findings.append("stress_clusters_not_list")
        declared_clusters = []
    for index, cluster in enumerate(declared_clusters or []):
        if not isinstance(cluster, dict) \
                or not isinstance(cluster.get("name"), str) \
                or not cluster.get("name") \
                or not isinstance(cluster.get("symbols"), list) \
                or not cluster.get("symbols"):
            findings.append(f"stress_clusters[{index}]_invalid")
            continue
        symbols = set(cluster["symbols"])
        unknown = symbols - {leg["symbol"] for leg in legs}
        if unknown:
            findings.append(
                f"stress_cluster_unknown_symbols:{cluster['name']}:"
                f"{sorted(map(str, unknown))}")
        loss = risk_sum([leg for leg in legs
                         if leg["symbol"] in symbols])
        name = f"declared_cluster_shock:{cluster['name']}"
        cluster_losses[name] = loss
        add_scenario(name, loss, projected_margin,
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
                 open_risk * gap_multiplier, margin_used,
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

    body = {
        "schema": SCHEMA,
        "verdict": "blocked" if findings else "evidence_ready",
        "environment": environment,
        "snapshot_hash": _hash(snapshot),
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
            "margin_free": _money(margin_free),
            "pending_margin_if_filled": _money(pending_margin),
            "projected_margin_used": _money(projected_margin),
            "margin_call_level": _ratio(margin_call_level),
            "margin_call_distance_now_money": _money(
                margin_distance(Decimal(0), margin_used)),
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


def verify_manifest(manifest) -> dict:
    """Recompute the hash; tamper/credit/promotion claims are named."""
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
    assumptions = manifest.get("assumptions") or {}
    scenarios = manifest.get("scenarios") or {}
    bounds = manifest.get("bounds") or {}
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
            "declared_diversification_credit_assumption") or {}
        if "assumption_not_proof" not in str(
                scenario.get("assumption") or ""):
            findings.append("diversification_credit_scenario_unlabelled")
    baseline = scenarios.get("all_stops_hit_correlation_naive") or {}
    if baseline.get("loss_money") != manifest.get("committed_risk_money"):
        findings.append("baseline_not_committed_sum")
    if manifest.get("verdict") == "evidence_ready" and any(
            assumptions.get(f"{name}_source") == "default_conservative"
            for name in ("gap_multiplier", "spread_widening_multiplier",
                         "intra_cluster_correlation")):
        findings.append("ready_on_default_conservative_assumptions")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    if manifest.get("manifest_hash") != _hash(body):
        findings.append("manifest_hash_mismatch")
    return {"ok": not findings, "findings": findings,
            "verdict": manifest.get("verdict")}
