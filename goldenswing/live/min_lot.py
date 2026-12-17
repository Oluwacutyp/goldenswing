"""Min-lot floor: the smallest order is 0.01 lots, and the
SL is invalidation — never shrink the SL to fit a risk
target, never use fake fractional lots below 0.01.

XAUUSD: 0.01 lot = 1 oz, so $1 of gold move = $1 P&L.
Min risk = 0.01 lots x SL distance x $1.

Decision tree when min-lot risk > target risk (owner ruling
2026-10-24, trader sizing doctrine — the 50% SKIP is REMOVED:
when the stop risk exceeds the balance the engine trades the
broker minimum, never abandons the trade):
- min_risk_pct = min_risk / equity.
- min_risk_pct > 10% equity AND min_risk > target AND
  mode == FIXED_LOTS (user explicitly enabled fixed lots,
  $12 fast-growth mode, timing-based, margin-aware, NOT
  1% R grinding): ACCEPT WITH WARNING + guards — max 1
  trade open, no layering, no scaling in, margin shield ON
  (margin < 50% equity, free margin > SL risk).
- Otherwise: ACCEPT at 0.01 lots — target risk is a
  guideline, never a refusal.  When the minimum's risk
  exceeds the 15% halt allowance the decision carries
  ``exceeds_halt_allowance=True`` + a warning: the halt
  stops further trading, it cannot retroactively bound
  this loss.
- min_risk <= target_risk: normal sizing, lots =
  target / (SL distance x 100), rounded down to the 0.01
  step, min 0.01.

$12 account special: a $10 target risk = 83% equity is
NOT risk management, it is gambling.  The correct target
for $12 is fixed-lots mode, margin-aware, not % risk.  If
the user sets target $10 on $12 equity, log the WARNING
"target risk $10 = 83% equity, unrealistic, using
fixed-lots 0.01 + margin shield, max 1 trade,
timing-based".  Never allow 2 trades on $12, never
allow layering, never allow risk > equity.

Margin shield: before placing 0.01 lot, free margin must
exceed min_risk (and cover the margin required).  If
free margin < min_risk -> SKIP, "margin shield: free
margin insufficient for min lot risk".
"""

from __future__ import annotations

import math
import unicodedata
from decimal import Decimal
from fractions import Fraction

MIN_LOT = 0.01
XAUUSD_OZ_PER_LOT = 100.0
#: The 15% drawdown halt allowance: when the broker minimum's
#: risk exceeds this share of equity the decision is flagged
#: (exceeds_halt_allowance) — the halt bounds further trading,
#: never this loss (owner ruling 2026-10-24).  The old 50%
#: SKIP is REMOVED, never reintroduced: the engine trades the
#: minimum, never abandons.
HALT_ALLOWANCE_PCT = 0.15
FIXED_LOTS_EQUITY_PCT = 0.10
UNREALISTIC_TARGET_PCT = 0.50
FAST_GROWTH_MODES = frozenset({"FAST_GROWTH", "FIXED_LOTS"})


def _plain(v) -> float | None:
    """Stored numeric value as plain float, or None (size6a):
    float(v) dispatched to lying subclass __float__ — equity
    stored $12 claiming $1e9 hid an 83%-of-equity min risk, and
    free margin stored $0 claiming cover passed the shield.
    Decimal/Fraction/numpy dress reads at face value (size7a),
    matching the sizing core: honest Decimal equity previously
    skipped the min lot the doctrine says never to abandon."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        if isinstance(v, float):
            out = float.__float__(v)
        elif isinstance(v, int):
            if int.__int__(v).bit_length() > 4096:
                return None
            out = float(int.__int__(v))
        elif isinstance(v, Decimal):
            if len(Decimal.as_tuple(v).digits) > 64:
                return None
            out = float(Decimal.__str__(v))
        elif type(v) is Fraction:
            if v.numerator.bit_length() > 8192 \
                    or v.denominator.bit_length() > 8192:
                return None
            out = v.numerator / v.denominator
        elif type(v).__module__ == "numpy" \
                and type(v).__name__ != "bool_":
            item = v.item()
            if type(item) not in (int, float):
                return None
            out = float(item)
        else:
            return None
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return out if math.isfinite(out) else None


_MODE_CONFUSABLES = {
    "\u0406": "I", "\u0456": "I", "\u041e": "O",
    "\u043e": "O", "\u039f": "O", "\u03bf": "O",
    "\u0410": "A", "\u0430": "A", "\u0415": "E",
    "\u0435": "E", "\u0421": "C", "\u0441": "C",
    "\u0420": "P", "\u0440": "P", "\u0425": "X",
    "\u0445": "X", "\u0422": "T", "\u0442": "T",
    "\u041d": "H", "\u041a": "K", "\u041c": "M",
    "\u0412": "B", "\u0405": "S", "\u0455": "S",
    "0": "O",
}


def _canon_mode(mode) -> str | None:
    """Canonical mode word (size7a): respellings of FIXED_LOTS
    (zero-width, hyphen/space separators, fullwidth) previously
    missed FAST_GROWTH_MODES and bypassed the one-trade guard
    while still accepting the minimum.  Size8a: homoglyphs
    (Cyrillic I/O), tab/dot/slash separators and digit-0-for-O
    bypassed it the same way — every non-alphanumeric run is
    one separator, lookalikes fold to their Latin twin."""
    if mode is None:
        return ""
    if not isinstance(mode, str):
        return None
    text = unicodedata.normalize("NFKC", str.__str__(mode))
    kept = []
    for ch in text:
        if unicodedata.category(ch) in ("Cf", "Mn", "Me"):
            continue
        ch = _MODE_CONFUSABLES.get(ch, ch)
        kept.append(ch if ch.isalnum() else "_")
    text = "".join(kept).upper()
    while "__" in text:
        text = text.replace("__", "_")
    return text.strip("_")


def _finite(v) -> bool:
    """Finite real number, OverflowError-safe: math.isfinite
    itself raises on a huge int (10**400), which crashed the
    shield checks below instead of skipping (size4a)."""
    return _plain(v) is not None


def min_lot_risk(sl_distance: float) -> float:
    """$ risk of the minimum 0.01-lot order at this SL.
    Unreadable distance is inf risk — never a crash, never a
    small number a caller could size against (size4a)."""
    plain = _plain(sl_distance)
    if plain is None:
        return float("inf")
    return MIN_LOT * abs(plain) * XAUUSD_OZ_PER_LOT


def evaluate_min_lot(*, sl_distance: float, target_risk: float,
                     equity: float, mode: str = "PERCENT",
                     free_margin: float | None = None,
                     margin_required: float | None = None,
                     open_trades: int = 0) -> dict:
    """The min-lot floor decision.  Pure — no I/O.

    Returns a dict: decision (accept | skip), lots,
    min_risk, min_risk_pct, target_risk, mode, guards,
    warnings, log.  SL is never adjusted here — the caller
    keeps the invalidation SL exactly as computed.
    """
    # Non-finite inputs skip: NaN equity previously read as
    # pct=NaN, exceeds_allowance=False and ACCEPTED the minimum
    # against an unreadable account.
    # Mode canonicalized (size7a): respelled FIXED_LOTS missed
    # the one-trade guard.  Stored text only (size6a).
    mode = _canon_mode(mode)
    # Every input snapshotted ONCE into a plain float (size7a
    # TOCTOU): repeated _plain reads let a flipping numpy-dress
    # item() validate cover at one value and size at another.
    _sl, _target, _equity = (_plain(sl_distance),
                             _plain(target_risk), _plain(equity))
    _free = None if free_margin is None else _plain(free_margin)
    _req = None if margin_required is None \
        else _plain(margin_required)
    _open_ok = not isinstance(open_trades, bool) \
        and isinstance(open_trades, int) \
        and int.__int__(open_trades) >= 0
    _shield_bad = mode is None or not _open_ok or (
        free_margin is not None and (_free is None or _free < 0)) or (
        margin_required is not None
        and (_req is None or _req < 0)) or (
        # Free margin above equity is a fabricated account read
        # (size5a; preflight flags the same shape): the shield
        # verified cover against money that cannot exist.
        _free is not None and _equity is not None and _equity > 0
        and _free > _equity + 0.01)
    # Past-money envelope (size8a): sl/equity/target at 1e308
    # accepted the minimum with inf-scale min_risk/pct evidence
    # journaled as a 300-digit number.  The sizing core's money
    # ceiling is 1e15; past it the account read is corrupt.
    _past_money = any(
        v is not None and v > 1e15
        for v in (_sl, _target, _equity, _free, _req))
    if _shield_bad or _past_money or _sl is None \
            or _target is None \
            or _equity is None or _equity <= 0 or _sl <= 0 \
            or _target < 0:
        return {"decision": "skip", "lots": 0.0, "min_risk": 0.0,
                "min_risk_pct": float("inf"),
                # Plain snapshot, never the caller's object
                # (size7a): a lying float subclass journaled its
                # claimed target risk from the skip record.
                "target_risk": _target if _target is not None else 0.0,
                "mode": mode or "",
                "guards": {"max_trades": 1, "no_layering": True,
                           "no_scaling_in": True,
                           "margin_shield": True},
                "warnings": [("non-finite or nonpositive account "
                              "read — min lot refused")],
                "exceeds_halt_allowance": False,
                "log": "margin shield: account read unreadable "
                       "(non-finite/nonpositive equity)"}
    # Plain floats from here: a float subclass with lying
    # comparisons must not steer the shield (size4a).
    sl_distance, target_risk, equity = _sl, _target, _equity
    open_trades = int.__int__(open_trades)
    free_margin, margin_required = _free, _req
    min_risk = min_lot_risk(sl_distance)
    pct = (min_risk / equity) if equity > 0 else float("inf")
    target_pct = (target_risk / equity) if equity > 0 else 0.0
    warnings = []
    if target_pct > UNREALISTIC_TARGET_PCT:
        warnings.append(
            f"target risk ${target_risk:.2f} = "
            f"{target_pct * 100:.0f}% equity, unrealistic, "
            f"using fixed-lots 0.01 + margin shield, max 1 "
            f"trade, timing-based")
    if min_risk > target_risk:
        warnings.append("SL is invalidation, never shrink to "
                        "fit size")
    # 2026-10-24 trader doctrine: the 50% SKIP is gone — the
    # engine trades the broker minimum, never abandons.  When
    # the minimum's risk exceeds the 15% halt allowance, flag
    # it: the halt stops further trading, it cannot
    # retroactively bound this loss.
    exceeds_allowance = bool(
        equity > 0 and min_risk > HALT_ALLOWANCE_PCT * equity)
    if exceeds_allowance:
        warnings.append(
            f"min lot risk ${min_risk:.2f} = "
            f"{pct * 100:.0f}% equity exceeds the 15% halt "
            f"allowance — trading the 0.01 minimum per the "
            f"2026-10-24 ruling; the halt bounds further "
            f"trading, not this loss")
    guards = {"max_trades": 1, "no_layering": True,
              "no_scaling_in": True, "margin_shield": True}
    base = {"min_risk": min_risk, "min_risk_pct": pct,
            "target_risk": target_risk, "mode": mode,
            "guards": guards, "warnings": warnings,
            "exceeds_halt_allowance": exceeds_allowance}
    # Margin shield first: cannot even open the min lot.
    if free_margin is not None and free_margin < min_risk:
        return {**base, "decision": "skip", "lots": 0.0,
                "log": ("margin shield: free margin "
                        f"insufficient for min lot risk "
                        f"(${free_margin:.2f} < "
                        f"${min_risk:.2f})")}
    if margin_required is not None and margin_required > 0 \
            and free_margin is None:
        # Required margin known, free margin unknown: the
        # shield cannot verify cover — a partial margin read
        # previously accepted unverified (size4a).  Both
        # unknown stays the established no-read accept.
        return {**base, "decision": "skip", "lots": 0.0,
                "log": ("margin shield: free margin unknown "
                        "against margin required "
                        f"${margin_required:.2f} — cover "
                        "unverifiable")}
    if margin_required is not None and free_margin is not None \
            and free_margin < margin_required:
        return {**base, "decision": "skip", "lots": 0.0,
                "log": ("margin shield: free margin "
                        f"insufficient for margin required "
                        f"(${free_margin:.2f} < "
                        f"${margin_required:.2f})")}
    # One trade at a time on the fixed-lots floor.
    if open_trades >= 1 and mode in FAST_GROWTH_MODES:
        return {**base, "decision": "skip", "lots": 0.0,
                "log": ("min lot floor: max 1 trade open in "
                        "fixed-lots mode, already "
                        f"{open_trades} open")}
    if min_risk <= target_risk:
        return {**base, "decision": "accept", "lots": None,
                "log": (f"min lot risk ${min_risk:.2f} <= "
                        f"target ${target_risk:.2f}, normal "
                        "sizing")}
    if pct > FIXED_LOTS_EQUITY_PCT \
            and mode in FAST_GROWTH_MODES:
        return {**base, "decision": "accept",
                "lots": MIN_LOT,
                "log": (f"min lot floor, risk ${min_risk:.2f} "
                        f"exceeds ${target_risk:.2f} target, "
                        f"fixed-lots mode, accepting with "
                        f"margin shield, max 1 trade")}
    return {**base, "decision": "accept", "lots": MIN_LOT,
            "log": (f"min lot floor, risk ${min_risk:.2f} "
                    f"exceeds ${target_risk:.2f} target "
                    f"({pct * 100:.0f}% equity), accepting "
                    f"0.01 lots per the 2026-10-24 ruling")}


def describe_min_lot(decision: dict, *, equity: float) -> str:
    """One /status line for the min-lot decision.  A forged or
    partial decision dict (persisted status state) renders
    n/a — never a KeyError/format crash on the status path
    (size4a; callers also guard, this is the pure layer)."""
    equity_plain = _plain(equity)
    if not isinstance(decision, dict) or not decision \
            or dict.__len__(decision) > 512 \
            or equity_plain is None or equity_plain <= 0 \
            or equity_plain > 1e15:
        return "Risk: min lot n/a"
    # Stored dict values / stored numbers only (size6a), each
    # field snapshotted once (size7a).  A respelled twin key is
    # a second contradictory read — n/a, never the exact claim.
    _known = {"decision", "lots", "min_risk", "min_risk_pct",
              "target_risk", "mode", "guards", "warnings",
              "exceeds_halt_allowance", "log"}
    for _k in dict.keys(decision):
        if isinstance(_k, str) and len(str.__str__(_k)) > 128:
            return "Risk: min lot n/a"
        if isinstance(_k, str) and _k not in _known:
            _canon = "".join(
                ch for ch in unicodedata.normalize(
                    "NFKC", str.__str__(_k)).casefold()
                if ch.isalnum()
                and unicodedata.category(ch)
                not in ("Cf", "Mn", "Me"))
            if _canon in {k.replace("_", "") for k in _known}:
                return "Risk: min lot n/a"
    def _get(key):
        try:
            return dict.__getitem__(decision, key)
        except KeyError:
            return None
    verdict = _get("decision")
    verdict = str.__str__(verdict) if isinstance(verdict, str) \
        else None
    min_risk_raw = _get("min_risk")
    min_risk = _plain(min_risk_raw)
    if min_risk is None and isinstance(min_risk_raw, float) \
            and float.__float__(min_risk_raw) == float("inf"):
        min_risk = float("inf")
    if min_risk is None or min_risk < 0:
        return "Risk: min lot n/a"
    lots_raw = _get("lots")
    lots = None if lots_raw is None else _plain(lots_raw)
    if verdict == "skip":
        if lots_raw is not None and lots != 0.0:
            return "Risk: min lot n/a"
        log = _get("log")
        # One status line (size8a): a forged log carried
        # newlines + a megabyte of text into /status.
        log_text = "".join(
            ch if ch.isprintable() else " "
            for ch in str.__str__(log)[:200]) \
            if isinstance(log, str) else "skipped"
        return (f"SKIP: min lot risk "
                f"${min_risk:.2f} — {log_text}")
    pct_raw = _get("min_risk_pct")
    pct_plain = _plain(pct_raw)
    if pct_plain is None and isinstance(pct_raw, float) \
            and float.__float__(pct_raw) == float("inf"):
        pct_plain = float("inf")
    target = _plain(_get("target_risk"))
    mode_raw = _get("mode")
    mode = _canon_mode(mode_raw) \
        if isinstance(mode_raw, str) else None
    # Absent flag derives from the numbers (older persisted
    # decisions); a present flag must be a bool that agrees.
    exceeds = _get("exceeds_halt_allowance") \
        if dict.__contains__(decision, "exceeds_halt_allowance") \
        else min_risk > HALT_ALLOWANCE_PCT * equity_plain
    # Coherence (size7a): forged accept dicts rendered a $0.00 /
    # 0% min-risk line over real exposure, lots=50 as "min lot
    # 0.01", and a truthy "false" string as the halt warning.
    # An accept must be the decision evaluate_min_lot can emit:
    # positive min risk, pct == min_risk/equity, lots the
    # minimum or normal-sizing None, canonical known mode, and
    # a bool halt flag agreeing with the 15% allowance.
    if verdict != "accept" or target is None or target < 0 \
            or target > 1e15 or min_risk > 1e15 \
            or mode not in ("", "PERCENT") + tuple(FAST_GROWTH_MODES) \
            or str.__str__(mode_raw) != mode \
            or pct_plain is None or min_risk <= 0 \
            or (lots_raw is not None and lots != MIN_LOT) \
            or type(exceeds) is not bool \
            or exceeds != (min_risk
                           > HALT_ALLOWANCE_PCT * equity_plain) \
            or not math.isclose(pct_plain, min_risk / equity_plain,
                                rel_tol=0.01, abs_tol=1e-9):
        return "Risk: min lot n/a"
    line = (f"Risk: min lot 0.01 risks "
            f"${min_risk:.2f} "
            f"({pct_plain * 100:.0f}% equity "
            f"${equity_plain:.2f}), target "
            f"${target:.2f}, mode "
            f"{mode}, margin shield ON, max 1 trade")
    if exceeds:
        line += (" — exceeds the 15% halt allowance "
                 "(halt bounds further trading, not this loss)")
    return line
