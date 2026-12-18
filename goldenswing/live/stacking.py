"""Risk-aware stacking policy for Hot Scalp research.

This module decides whether a *proposed additional layer* is structurally
eligible. It does not place orders. Risk values supplied here must be based on
normalized broker stops (not a tighter internal structural stop), and unknown
risk fails closed.

Supported modes:
- pyramid: add only after the parent position has moved favourably by a
  configured amount and a fresh, independent trigger appears.
- same_setup: permit a second/third independently triggered entry under the
  same parent thesis, but never add while the parent is losing.

Both modes share the parent setup's total risk budget. A child trigger ID is
idempotent and distinct from the parent ID; repeated processing cannot create a
new identity for the same trigger.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from typing import Any

_NUMPY_NUM = ("float16", "float32", "float64", "int8",
              "int16", "int32", "int64", "uint8", "uint16",
              "uint32", "uint64")


def _stored_num(value) -> float | None:
    """Stored numeric value as a plain float, or None.

    Order6c/7c: subclasses read at their STORED value (a float
    subclass storing $1 whose __float__ claims $1e12 minted
    that budget through float(value)); honest Decimal/Fraction/
    numpy dress reads as itself instead of refusing — the pool
    budget IS a Decimal, and a gate that refuses its own
    ledger's number type fails closed on real evidence.
    Bool/str/arbitrary __float__ objects are absent."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, Decimal):
            out = float(Decimal.__str__(value))
        elif isinstance(value, Fraction):
            out = Fraction.__float__(value)
        elif type(value).__module__ == "numpy" \
                and type(value).__name__ in _NUMPY_NUM:
            out = float(value.item())
        else:
            return None
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return out if math.isfinite(out) else None


def _strict_int(value) -> int | None:
    """Exact integer or None: bool/str/float counts are corrupt
    shapes, never coerced (True was one layer, 1.5 layers passed
    the ceiling, NaN crashed the decision).

    Order6c: an int subclass whose __index__ claims 1 while
    storing 3 read as one active layer at a 3-layer ceiling —
    stored value governs.  Order7c: Decimal/Fraction/numpy
    integral dress reads stored too; a float count (even 1.0)
    stays refused."""
    if isinstance(value, (bool, float)):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    out = _stored_num(value)
    if out is None or out != int(out) or abs(out) > 2 ** 53:
        return None
    return int(out)


def _strict_num(value) -> float | None:
    """Finite float or None: bool/str/NaN/inf are absent, never
    coerced (parent_r=True read as +1R, a string budget parsed)."""
    return _stored_num(value)


def _strict_flag(value) -> bool | None:
    """Real bool or numpy bool_ dress, else None."""
    if isinstance(value, bool):
        return value
    if type(value).__module__ == "numpy" \
            and type(value).__name__ == "bool_":
        return bool(value.item())
    return None


_ID_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
    "\u0251": "a", "\u2113": "l", "\u0131": "i",
    "\u017f": "s", "\u04bb": "h", "\u0501": "d",
}


_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}


def _leet_fold(text: str) -> str:
    # Word-position leet only, fixpoint (tick _canon shape,
    # order9c): numeric identities keep their digits and the
    # fold is idempotent.
    for _pass in range(4):
        folded = []
        for i, c in enumerate(text):
            if c in _LEET:
                prev = text[i - 1] if i else ""
                nxt = text[i + 1] if i + 1 < len(text) else ""
                if (prev.isalpha() and not nxt.isdigit()) or \
                        (nxt.isalpha() and not (
                            prev.isalpha() or prev.isdigit())):
                    c = _LEET[c]
            folded.append(c)
        if "".join(folded) == text:
            break
        text = "".join(folded)
    return text


def _strict_id(value) -> str | None:
    # Order6c: stored text, whitespace/zero-width respellings
    # are one identity — a str subclass whose strip() claims
    # another trigger minted a fresh child id for a used one.
    # Size7c: case / separator / fullwidth / homoglyph /
    # combining respellings are the same identity too — a
    # consumed trigger replayed as "Trig_1" for "trig-1"
    # minted a fresh child id and a second layer booking.
    if not isinstance(value, str):
        return None
    # Order8c: mirror tick layer_identity (size8c: any
    # separator run, leading zeros, unicode digits, integral
    # ".00") — "p/1" / "p-01" replayed the parent "p-1" as
    # its own independent trigger and minted a fresh child id.
    # Order9c: mirror the tick/pool leet + i/l fold too
    # (exec9c/size9a widened those canons; stacking never
    # followed) — "fa1se-1" / "alert-l" replayed the parent
    # "false-1" / "alert-i" as its own independent trigger
    # and minted a fresh child id for a consumed identity.
    # Fixpoint over leet + strip (tick _canon shape): a
    # zero-width char between a letter and a leet digit
    # ("P\u200b1") hid the digit's word position on the
    # first pass and respelled the parent past the fold.
    decomposed = unicodedata.normalize(
        "NFKD", str.__str__(value))
    for _pass in range(4):
        kept = []
        for c in _leet_fold(decomposed):
            if unicodedata.category(c) in ("Cf", "Mn", "Me"):
                continue
            kept.append(_ID_CONFUSABLES.get(c, c))
        cleaned = "".join(kept)
        if cleaned == decomposed:
            break
        decomposed = cleaned
    folded = decomposed.casefold().replace("i", "l")
    out = []
    i = 0
    while i < len(folded):
        c = folded[i]
        if c == "." and out and out[-1].isdigit():
            j = i + 1
            while j < len(folded) and folded[j] == "0":
                j += 1
            if j > i + 1 and (j == len(folded)
                              or not folded[j].isalnum()):
                i = j
                continue
        if unicodedata.category(c) == "Nd":
            out.append(str(unicodedata.digit(c)))
        elif c.isalnum():
            out.append(c)
        else:
            out.append("-")
        i += 1
    parts = []
    for part in "".join(out).split("-"):
        if not part:
            continue
        if part.isdigit():
            part = part.lstrip("0") or "0"
        parts.append(part)
    text = "-".join(parts)
    return text or None


def _strict_mode(value) -> str | None:
    if not isinstance(value, str):
        return None
    mode = str.__str__(value).strip().lower()
    return mode if mode in {"pyramid", "same_setup"} else None


@dataclass(frozen=True)
class StackingConfig:
    max_layers: int = 3
    pyramid_min_favourable_r: float = 0.50
    same_setup_min_parent_r: float = 0.0

    def __post_init__(self) -> None:
        # Degenerate thresholds fail at construction (order5c):
        # NaN < 0 is False, so a NaN pyramid threshold passed and
        # then parent_r < NaN was False for a LOSING parent.
        max_layers = _strict_int(self.max_layers)
        if max_layers is None or not 1 <= max_layers <= 3:
            raise ValueError("max_layers must be between 1 and 3")
        pyramid = _strict_num(self.pyramid_min_favourable_r)
        if pyramid is None or not 0 <= pyramid <= 100:
            raise ValueError(
                "pyramid threshold must be finite and non-negative")
        same = _strict_num(self.same_setup_min_parent_r)
        if same is None or not 0 <= same <= 100:
            raise ValueError(
                "same-setup threshold must be finite and must not "
                "permit adding into a loss")


def child_entry_id(parent_setup_id: str, mode: str,
                   trigger_id: str) -> str:
    """Stable child identity; never depends on scan time or process ID."""
    parent = _strict_id(parent_setup_id)
    trigger = _strict_id(trigger_id)
    clean_mode = _strict_mode(mode)
    if parent is None or trigger is None:
        raise ValueError("parent_setup_id and trigger_id are required")
    if clean_mode is None:
        raise ValueError("mode must be 'pyramid' or 'same_setup'")
    digest = sha256(
        f"{parent}|{clean_mode}|{trigger}".encode()).hexdigest()[:28]
    return f"hl-{digest}"


def evaluate_layer_add(*, parent_setup_id: str, mode: str,
                       trigger_id: str, trigger_direction: int,
                       parent_direction: int, parent_open: bool,
                       parent_thesis_valid: bool, trigger_fresh: bool,
                       trigger_independent: bool, trigger_already_used: bool,
                       parent_unrealized_r: float | None,
                       active_layers: int, max_layers: int,
                       risk_budget_money: float | None,
                       existing_worst_case_risk_money: float | None,
                       proposed_worst_case_risk_money: float | None,
                       broker_stop_verified: bool,
                       config: StackingConfig | None = None) -> dict[str, Any]:
    """Return a reason-coded layer decision; never authorizes an order.

    `existing_worst_case_risk_money` and `proposed_worst_case_risk_money`
    must use broker-normalized stop prices and correct contract/volume specs.
    `risk_budget_money` is the parent setup's shared total risk budget.

    Degenerate inputs refuse with a reason code, never raise and
    never coerce (order5c): a junk mode crashed the gate, "false"
    flags read truthy, None ids stringified into identities, and
    string/bool money parsed as real risk.
    """
    parent_id = _strict_id(parent_setup_id)
    trigger = _strict_id(trigger_id)
    clean_mode = _strict_mode(mode)
    stable_child_id = None
    if parent_id is not None and trigger is not None \
            and clean_mode is not None:
        stable_child_id = child_entry_id(
            parent_id, clean_mode, trigger)

    def no(code: str, reason: str) -> dict[str, Any]:
        return {"eligible": False, "reason_code": code, "reason": reason,
                "parent_setup_id": parent_id,
                "child_entry_id": stable_child_id,
                "mode": clean_mode,
                "execution_authority": "research_policy_only"}

    if parent_id is None or trigger is None or clean_mode is None:
        return no("stack.input_invalid",
                  "parent/trigger identity or stacking mode is invalid")
    # Config re-validated at use: a frozen dataclass mutated
    # after construction (or a duck-typed stand-in) must not
    # smuggle a NaN threshold or a fourth layer past the gate.
    if config is None:
        cfg_max = _strict_int(max_layers)
        if cfg_max is None:
            return no("stack.input_invalid",
                      "max_layers is not an integer layer ceiling")
        cfg = StackingConfig(max_layers=min(max(cfg_max, 1), 3))
        cfg_pyramid = cfg.pyramid_min_favourable_r
        cfg_same = cfg.same_setup_min_parent_r
    else:
        cfg = config
        # Order6c: each field read ONCE into a local and the
        # local governs — a config property that answered 0.5
        # at validation and -100 at use pyramided a losing
        # parent past the re-read threshold.
        cfg_max = _strict_int(getattr(cfg, "max_layers", None))
        cfg_pyramid = _strict_num(
            getattr(cfg, "pyramid_min_favourable_r", None))
        cfg_same = _strict_num(
            getattr(cfg, "same_setup_min_parent_r", None))
        if cfg_max is None or not 1 <= cfg_max <= 3 \
                or cfg_pyramid is None \
                or not 0 <= cfg_pyramid <= 100 \
                or cfg_same is None \
                or not 0 <= cfg_same <= 100:
            return no("stack.input_invalid",
                      "stacking config is degenerate")
    active = _strict_int(active_layers)
    ceiling_arg = _strict_int(max_layers)
    if active is None or ceiling_arg is None:
        return no("stack.input_invalid",
                  "layer counts are not integers")
    flags = tuple(_strict_flag(flag) for flag in (
        parent_open, parent_thesis_valid, trigger_fresh,
        trigger_independent, trigger_already_used,
        broker_stop_verified))
    if any(flag is None for flag in flags):
        return no("stack.input_invalid",
                  "stacking flags are not booleans")
    (parent_open, parent_thesis_valid, trigger_fresh,
     trigger_independent, trigger_already_used,
     broker_stop_verified) = flags
    if not parent_open:
        return no("stack.parent_not_open", "additional layers require an open parent position")
    if not parent_thesis_valid:
        return no("stack.parent_invalid", "parent setup is invalid or expired")
    parent_dir = _strict_int(parent_direction)
    trigger_dir = _strict_int(trigger_direction)
    if parent_dir not in (-1, 1) or trigger_dir != parent_dir:
        return no("stack.direction_mismatch", "layer direction does not match parent thesis")
    if not trigger_fresh:
        return no("stack.trigger_stale", "layer trigger is not fresh")
    # Order9c: the tick/pool canon REMOVES whitespace ("p 1"
    # is "p1" there); this canon spells it as a separator for
    # child-id stability (size7c pin), so the replay check
    # also compares the whitespace-removed spelling.
    def _ws(v):
        if not isinstance(v, str):
            return None
        return _strict_id("".join(
            c for c in str.__str__(v) if not c.isspace()))
    if not trigger_independent or trigger == parent_id \
            or (_ws(trigger_id) is not None
                and _ws(trigger_id) == _ws(parent_setup_id)):
        # Size7c: the parent setup replayed as its own trigger
        # is not independent evidence, whatever the flag claims.
        return no("stack.correlated_trigger", "trigger duplicates evidence already used by the parent")
    if trigger_already_used:
        return no("stack.trigger_duplicate", "this child trigger has already been consumed")
    effective_max = min(ceiling_arg, cfg_max)
    if effective_max < 1 or active >= effective_max:
        return no("stack.layer_limit", "configured maximum layer count reached")
    if active < 1:
        return no("stack.layer_state_invalid", "parent layer count is inconsistent")
    if not broker_stop_verified:
        return no("stack.stop_unverified", "broker-normalized protective stop is not verified")
    unreal_r = _strict_num(parent_unrealized_r)
    if unreal_r is not None and abs(unreal_r) > 1000.0:
        # Size7c: a 1e308R excursion is a forged mark, not
        # favourable progress (thresholds cap at 100R).
        unreal_r = None
    if unreal_r is None:
        return no("stack.parent_pnl_unknown", "parent mark-to-market in R is unavailable")
    threshold = (cfg_pyramid if clean_mode == "pyramid"
                 else cfg_same)
    if threshold is None or unreal_r < threshold:
        code = "stack.not_favourable_enough" if clean_mode == "pyramid" else "stack.averaging_down_refused"
        reason = (f"pyramid requires parent >= {threshold:.2f}R favourable progress"
                  if clean_mode == "pyramid" and threshold is not None else
                  "same-setup adds are refused while the parent position is losing")
        return no(code, reason)

    risk_values = (risk_budget_money, existing_worst_case_risk_money,
                   proposed_worst_case_risk_money)
    parsed = tuple(_strict_num(v) for v in risk_values)
    if any(v is None for v in parsed):
        return no("stack.risk_unknown", "shared budget or normalized stop-risk is unknown")
    budget, existing, proposed = parsed
    # Size7c money envelope: a denormal proposed risk booked a
    # layer against no budget, a zero existing risk erased the
    # parent leg, and a 1e15 forged budget minted headroom no
    # account holds.  Real worst-case risk is cents or more on
    # a book inside the account envelope.
    if not 0.01 <= budget <= 1e12 or existing < 0.01 \
            or proposed < 0.01:
        return no("stack.risk_invalid", "risk budget must be positive and layer risks valid")
    combined = existing + proposed
    if not math.isfinite(combined) \
            or combined > budget + max(1e-9, budget * 1e-12):
        return no("stack.parent_budget_exceeded",
                  f"combined worst-case risk {combined:.2f} exceeds shared budget {budget:.2f}")

    return {
        "eligible": True, "reason_code": "stack.layer_eligible",
        "reason": "fresh independent same-direction trigger fits parent risk budget",
        "parent_setup_id": parent_id, "child_entry_id": stable_child_id,
        "mode": clean_mode, "active_layers_before": active,
        "active_layers_after": active + 1,
        "max_layers": effective_max,
        "existing_worst_case_risk_money": round(existing, 2),
        "proposed_worst_case_risk_money": round(proposed, 2),
        "combined_worst_case_risk_money": round(combined, 2),
        "shared_risk_budget_money": round(budget, 2),
        "execution_authority": "research_policy_only",
    }
