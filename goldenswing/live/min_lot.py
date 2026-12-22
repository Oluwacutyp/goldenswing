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

import base64
import binascii
import html
import math
import re
import sys
import unicodedata
from decimal import Decimal
from fractions import Fraction
from urllib.parse import unquote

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


_NUMPY_NUMERIC = ("float16", "float32", "float64",
                  "int8", "int16", "int32", "int64",
                  "uint8", "uint16", "uint32", "uint64")


def _numpy_base(v):
    """The numpy numeric scalar class in v's MRO, or None.

    Identity against the loaded numpy module (size11a,
    mirroring sizing._numpy_plain size9a): a module-NAME
    check let any class spoof ``__module__ = "numpy"`` and
    run a user callback from item() as free margin/equity.
    Numeric scalar types only: datetime64/timedelta64/str_/
    object_ are not money."""
    module = sys.modules.get("numpy")
    if module is None:
        return None
    for cls in type(v).__mro__:
        if cls.__name__ in _NUMPY_NUMERIC \
                and getattr(module, cls.__name__, None) is cls:
            return cls
    return None


_SECRET_RE = re.compile(
    r"(?i)(bearer\s+\S+|basic\s+[A-Za-z0-9+/=]{8,}"
    r"|authorization\s*[:=]\s*\S+(?:\s+\S+)?"
    r"|sk-[A-Za-z0-9_\-]{8,}"
    r"|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{8,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{8,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|AIza[A-Za-z0-9_\-]{10,}"
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
    r"\.[A-Za-z0-9_\-]{4,}"
    r"|://[^\s/:@]+:[^\s/@]+@"
    r"|(?:api[_\- ]?key|token|password|passwd|secret)"
    r"\s*[:=]\s*\S+"
    r"|(?:api[_\- ]?key|token|password|secret)\s+\S{8,}"
    # Plain-phrase dress (size12a): recovery/seed phrase,
    # mnemonic, passcode/auth code, glued otp/cvv, iban and
    # quoted "password is '...'" leaked whole through the
    # describe log line.  Honest pin_bar/token_count carry
    # no digit claim and survive.
    r"|(?:recovery|seed)\s+phrase\s*(?:is|:|=)\s*\S+"
    r"(?:\s+\S+)*"
    r"|mnemonic(?:\s+words)?\s*(?:is|:|=)?\s*\S+"
    r"(?:\s+\S+)*"
    r"|(?:password|passwd|passcode|secret|token)\s+is\s+"
    r"(?:'[^']*'|\"[^\"]*\"|\S+)"
    r"|\b(?:passcode|auth\s+code|otp|cvv|pin)\s*[:=#]?\s*"
    r"\d{3,}"
    r"|\b(?:otp|cvv|pin)\d{3,}"
    r"|\biban\s*[:=]?\s*[A-Za-z]{2}\d{2}[A-Za-z0-9]{4,}"
    r"|-----BEGIN[^-]*PRIVATE KEY-----[\s\S]*)")


def _redact(text: str) -> str:
    """Secret-shaped text never renders (size9b): a forged
    decision log carried credentials into /status."""
    return _SECRET_RE.sub("[redacted]", text)


def _money_text(v: float) -> str:
    """$ amount with the deciding digit (size9b): sub-cent
    and fractional-cent amounts showed $20.00 < $20.00 and
    $15.004 as $15.00 beside the halt flag."""
    if v == 0:
        return "$0.00"
    if abs(v) < 10000 and abs(v * 100 - round(v * 100)) > 1e-9:
        return "$" + f"{v:.6f}".rstrip("0").rstrip(".")
    return f"${v:.2f}"


def _pct_text(frac: float) -> str:
    """Percent with the deciding digit near a decision
    boundary (10/15/50%): 15.004% rendered 15% beside
    'exceeds', 14.996% rendered 15% without it."""
    pct = frac * 100
    if not math.isfinite(pct):
        return "inf%"
    for bound in (10.0, 15.0, 50.0, 100.0):
        if pct != bound and (pct - bound) * (round(pct) - bound) <= 0 \
                and abs(pct - bound) < 0.5:
            return f"{pct:.3f}".rstrip("0").rstrip(".") + "%"
    if pct != 0 and abs(pct) < 0.5:
        return f"{pct:.3f}".rstrip("0").rstrip(".") + "%"
    return f"{pct:.0f}%"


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
        elif isinstance(v, Fraction):
            # Stored numerator/denominator (size9b): a subclass
            # property/__float__ claiming $1e9 must not steer,
            # and honest Fraction dress is not abandoned.
            num = Fraction.numerator.fget(v)
            den = Fraction.denominator.fget(v)
            if num.bit_length() > 8192 or den.bit_length() > 8192:
                return None
            out = num / den
        elif _numpy_base(v) is not None:
            item = _numpy_base(v).item(v)
            if type(item) not in (int, float):
                return None
            out = float(item)
        else:
            return None
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return (out + 0.0) if math.isfinite(out) else None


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
    # Leet (size9b): F1XED_LOT5 / FA5T_GR0W7H bypassed the
    # one-trade guard while still accepting the minimum.
    "1": "I", "3": "E", "4": "A", "5": "S", "7": "T",
    "8": "B", "@": "A", "$": "S", "!": "I",
    # Greek / Turkish / Cherokee lookalikes (size9b).
    "\u0391": "A", "\u0392": "B", "\u0395": "E",
    "\u0396": "Z", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0394": "D", "\u03a6": "F", "\u03b1": "A",
    "\u03b5": "E", "\u03b9": "I", "\u03ba": "K",
    "\u03c1": "P", "\u03c4": "T",
    "\u03c7": "X", "\u0130": "I", "\u0131": "I",
    "\u0408": "J", "\u0458": "J",
    "\u13aa": "A", "\u13df": "C", "\u13ac": "E",
    "\u13bb": "H", "\u13a5": "V",
}


def _decode_mode(text: str) -> str:
    """Bounded encoded-mode decoding (size9b): %-encoding,
    HTML entities, literal \\uXXXX and whole-token
    base64/hex spellings of FIXED_LOTS bypassed the guard."""
    for _ in range(3):
        decoded = html.unescape(unquote(text))
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    token = text.strip()
    squashed = re.sub(r"[^A-Za-z0-9+/=]", "", token)
    if len(squashed) >= 8 and squashed == token:
        for decoder in (lambda t: bytes.fromhex(t),
                        lambda t: base64.b64decode(
                            t, validate=True)):
            try:
                raw = decoder(squashed)
                plain = raw.decode("ascii")
            except (ValueError, binascii.Error,
                    UnicodeDecodeError):
                continue
            if plain.isprintable() and any(
                    ch.isalpha() for ch in plain):
                return plain
    return text


_KNOWN_MODES = ("", "PERCENT", "FAST_GROWTH", "FIXED_LOTS")
_SQUASHED_MODES = {"PERCENT": "PERCENT",
                   "FASTGROWTH": "FAST_GROWTH",
                   "FIXEDLOTS": "FIXED_LOTS"}


def _canon_mode(mode) -> str | None:
    """Canonical mode word (size7a/8a/9b): respellings of
    FIXED_LOTS (leet, Greek/Turkish homoglyphs, encoded,
    separator-free) previously missed FAST_GROWTH_MODES and
    bypassed the one-trade guard while accepting."""
    if mode is None:
        return ""
    if not isinstance(mode, str):
        return None
    text = str.__str__(mode)
    if len(text) > 128:
        return None
    text = unicodedata.normalize("NFKC", _decode_mode(text))
    kept = []
    for ch in text:
        if unicodedata.category(ch) in ("Cf", "Mn", "Me"):
            continue
        ch = _MODE_CONFUSABLES.get(ch, ch)
        kept.append(ch if ch.isalnum() else "_")
    text = "".join(kept).upper()
    while "__" in text:
        text = text.replace("__", "_")
    text = text.strip("_")
    return _SQUASHED_MODES.get(text.replace("_", ""), text)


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
        and 0 <= int.__int__(open_trades) <= 100000
    # Unknown mode (size9b): an unrecognised word accepted
    # past every guard and describe then rendered n/a — the
    # accept was not a decision this layer can emit.
    _shield_bad = mode not in _KNOWN_MODES or not _open_ok or (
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
    # Sub-tick SL / sub-cent equity (size9b): denormal reads
    # accepted with $0.00 / inf% evidence — a corrupt account
    # read, not a setup the doctrine must never abandon.
    if _shield_bad or _past_money or _sl is None \
            or _target is None \
            or _equity is None or _equity < 0.01 or _sl < 0.01 \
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
            f"target risk {_money_text(target_risk)} = "
            f"{_pct_text(target_pct)} equity, unrealistic, "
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
            f"min lot risk {_money_text(min_risk)} = "
            f"{_pct_text(pct)} equity exceeds the 15% halt "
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
                        f"({_money_text(free_margin)} < "
                        f"{_money_text(min_risk)})")}
    if margin_required is not None and margin_required > 0 \
            and free_margin is None:
        # Required margin known, free margin unknown: the
        # shield cannot verify cover — a partial margin read
        # previously accepted unverified (size4a).  Both
        # unknown stays the established no-read accept.
        return {**base, "decision": "skip", "lots": 0.0,
                "log": ("margin shield: free margin unknown "
                        "against margin required "
                        f"{_money_text(margin_required)} — cover "
                        "unverifiable")}
    if margin_required is not None and free_margin is not None \
            and free_margin < margin_required:
        return {**base, "decision": "skip", "lots": 0.0,
                "log": ("margin shield: free margin "
                        f"insufficient for margin required "
                        f"({_money_text(free_margin)} < "
                        f"{_money_text(margin_required)})")}
    # One trade at a time on the fixed-lots floor.
    if open_trades >= 1 and mode in FAST_GROWTH_MODES:
        return {**base, "decision": "skip", "lots": 0.0,
                "log": ("min lot floor: max 1 trade open in "
                        "fixed-lots mode, already "
                        f"{open_trades} open")}
    if min_risk <= target_risk:
        return {**base, "decision": "accept", "lots": None,
                "log": (f"min lot risk {_money_text(min_risk)} <= "
                        f"target {_money_text(target_risk)}, normal "
                        "sizing")}
    if pct > FIXED_LOTS_EQUITY_PCT \
            and mode in FAST_GROWTH_MODES:
        return {**base, "decision": "accept",
                "lots": MIN_LOT,
                "log": (f"min lot floor, risk "
                        f"{_money_text(min_risk)} "
                        f"exceeds {_money_text(target_risk)} target, "
                        f"fixed-lots mode, accepting with "
                        f"margin shield, max 1 trade")}
    return {**base, "decision": "accept", "lots": MIN_LOT,
            "log": (f"min lot floor, risk "
                    f"{_money_text(min_risk)} "
                    f"exceeds {_money_text(target_risk)} target "
                    f"({_pct_text(pct)} equity), accepting "
                    f"0.01 lots per the 2026-10-24 ruling")}


# Nested/plain dissent vocabulary for describe (size12a):
# honest telemetry extras abstain whole; secret-named extras
# render n/a; plain phrases judge against the verdict.
_DESCRIBE_HONEST = ("pin_bar", "token_count", "sweep_index",
                    "planned_targets")
_DESCRIBE_SECRET = (
    "token", "session_id", "password", "passwd", "api_key",
    "apikey", "secret", "pin", "otp", "cookie",
    "authorization", "credential", "credentials",
    "private_key", "seed_phrase", "recovery_phrase",
    "passcode", "cvv", "iban", "auth_code", "mnemonic")
_DESCRIBE_NEGATIVE = re.compile(
    r"\b(insufficient margin|margin insufficient|"
    r"not enough margin|no money|margin call|"
    r"trading disabled|trade disabled|market closed|"
    r"not tradable|do not trade|don'?t trade|"
    r"skip(?:ped)? (?:this|the) trade|declin\w+|"
    r"reject\w+|real account|live account|"
    r"not (?:a )?demo|"
    r"(?:decision|verdict|status|outcome|state)\s*"
    r"(?:is|=|:)\s*(?:skip|declin\w+|reject\w+|disabled|"
    r"closed))\b|^\s*(?:skip|declined|rejected|disabled)"
    r"\s*$")
_DESCRIBE_POSITIVE = re.compile(
    r"\b(accept(?:ed|ing)? (?:the|this|0\.01)|"
    r"trade placed|position opened|fill confirmed|"
    r"order accepted|order filled|"
    r"(?:decision|verdict|status|outcome|state)\s*"
    r"(?:is|=|:)\s*(?:accept\w*|ok|filled|executed))\b")
_DESCRIBE_NUMERIC = (
    ("lots", r"lots?"),
    ("min_risk", r"(?:min(?:imum)? risk|min lot risk)"),
    ("target_risk", r"target risk"),
)


def _describe_stored(obj):
    """Stored items of a nested object, no descriptors."""
    items = {}
    stored = getattr(obj, "__dict__", None)
    if isinstance(stored, dict):
        if dict.__len__(stored) > 512:
            return None
        for k in dict.keys(stored):
            if isinstance(k, str) and len(str.__str__(k)) <= 128:
                items[str.__str__(k)] = dict.__getitem__(
                    stored, k)
    for cls in type(obj).__mro__:
        for k, v in vars(cls).items():
            if k not in items and not k.startswith("_") \
                    and not callable(v) \
                    and not hasattr(v, "__get__"):
                items.setdefault(k, v)
        slots = vars(cls).get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        if isinstance(slots, (list, tuple)):
            for k in slots:
                if isinstance(k, str) and k not in items \
                        and not k.startswith("_"):
                    try:
                        items[k] = object.__getattribute__(
                            obj, k)
                    except Exception:  # noqa: BLE001,S112
                        continue
    return items


def describe_min_lot(decision: dict, *, equity: float) -> str:
    """One /status line for the min-lot decision.  A forged or
    partial decision dict (persisted status state) renders
    n/a — never a KeyError/format crash on the status path
    (size4a; callers also guard, this is the pure layer)."""
    equity_plain = _plain(equity)
    if not isinstance(decision, dict) or not decision \
            or dict.__len__(decision) > 512 \
            or equity_plain is None or equity_plain < 0.01 \
            or equity_plain > 1e15:
        return "Risk: min lot n/a"
    # Stored dict values / stored numbers only (size6a), each
    # field snapshotted once (size7a).  A respelled twin key is
    # a second contradictory read — n/a, never the exact claim.
    _known = {"decision", "lots", "min_risk", "min_risk_pct",
              "target_risk", "mode", "guards", "warnings",
              "exceeds_halt_allowance", "log"}
    # Synonym twins (size11a): verdict="skip" / volume=50 /
    # quantity beside decision/lots is a second decision
    # another reader trusts; dissenting, the dict renders n/a.
    _synonyms = {"verdict": "decision", "status": "decision",
                 "outcome": "decision", "volume": "lots",
                 "quantity": "lots", "lot": "lots",
                 "risk": "min_risk",
                 "minimum_risk": "min_risk",
                 "target": "target_risk",
                 "sizing_mode": "mode",
                 "exceeds_halt": "exceeds_halt_allowance",
                 "halt_exceeded": "exceeds_halt_allowance",
                 "guard": "guards", "warning": "warnings",
                 "message": "log"}
    def _key_canon(text):
        return "".join(
            ch for ch in unicodedata.normalize(
                "NFKD", text).casefold()
            if ch.isalnum()
            and unicodedata.category(ch)
            not in ("Cf", "Mn", "Me"))
    _canon_known = {_key_canon(k): k for k in _known}
    _canon_known.update(
        {_key_canon(k + "s"): k for k in _known})
    _canon_syn = {_key_canon(k): v for k, v in _synonyms.items()}
    _canon_syn.update(
        {_key_canon(k + "s"): v for k, v in _synonyms.items()})
    for _k in dict.keys(decision):
        if not isinstance(_k, str) \
                or len(str.__str__(_k)) > 128:
            return "Risk: min lot n/a"
        if str.__str__(_k) in _known:
            continue
        _canon = _key_canon(str.__str__(_k))
        _field = _canon_known.get(_canon) \
            or _canon_syn.get(_canon)
        if _field is None:
            continue
        _twin = dict.__getitem__(decision, _k)
        _exact = dict.__getitem__(decision, _field) \
            if dict.__contains__(decision, _field) else None
        if isinstance(_exact, str) or isinstance(_twin, str):
            _agree = isinstance(_exact, str) \
                and isinstance(_twin, str) \
                and _key_canon(str.__str__(_exact)) \
                == _key_canon(str.__str__(_twin))
        elif isinstance(_exact, bool) \
                or isinstance(_twin, bool):
            _agree = type(_exact) is bool \
                and type(_twin) is bool and _exact == _twin
        elif _exact is None or _twin is None:
            _agree = _exact is None and _twin is None
        else:
            _a, _b = _plain(_exact), _plain(_twin)
            _agree = _a is not None and _a == _b
        if not _agree:
            return "Risk: min lot n/a"
    def _get(key):
        try:
            return dict.__getitem__(decision, key)
        except KeyError:
            return None
    # Forged guards/warnings (size9b): max_trades=99 beside
    # a rendered 'max 1 trade, margin shield ON' claim.
    if dict.__contains__(decision, "guards"):
        guards = _get("guards")
        if not isinstance(guards, dict) or dict(guards) != {
                "max_trades": 1, "no_layering": True,
                "no_scaling_in": True, "margin_shield": True}:
            return "Risk: min lot n/a"
    if dict.__contains__(decision, "warnings"):
        warns = _get("warnings")
        if type(warns) is not list or len(warns) > 20 or not all(
                isinstance(w, str) and len(str.__str__(w)) <= 500
                for w in warns):
            return "Risk: min lot n/a"
    # Nested/wrapped/plain dissent (size12a): detail=
    # {"decision": "skip"}, NS/list/set/generator wrappers,
    # affix/abbreviation twins (lots_usd, vol), secret-named
    # extras and plain-English log/warning claims rendered
    # accept beside the exact decision.  Bounded walker;
    # honest extras (session_*, pin_bar, token_count,
    # sweep_index, planned_targets) abstain whole.
    _verdict0 = _get("decision")
    _verdict0 = str.__str__(_verdict0) \
        if isinstance(_verdict0, str) else None
    _exact_claims = {
        "decision": _verdict0,
        "lots": _get("lots"),
        "min_risk": _get("min_risk"),
        "target_risk": _get("target_risk"),
        "mode": _get("mode"),
        "exceeds_halt_allowance":
            _get("exceeds_halt_allowance"),
        "is_demo": True, "account_type": "demo",
        "max_trades": 1, "no_layering": True,
        "no_scaling_in": True, "margin_shield": True,
    }
    _claim_names = {}
    for _field, _names in (
            ("decision", ("decision", "verdict", "status",
                          "outcome", "state")),
            ("lots", ("lots", "volume", "quantity", "lot",
                      "vol", "qty")),
            ("min_risk", ("min_risk", "minimum_risk", "risk")),
            ("target_risk", ("target_risk", "target")),
            ("mode", ("mode", "sizing_mode")),
            ("exceeds_halt_allowance",
             ("exceeds_halt_allowance", "exceeds_halt",
              "halt_exceeded")),
            ("is_demo", ("is_demo", "demo")),
            ("account_type", ("account_type",)),
            ("max_trades", ("max_trades",)),
            ("no_layering", ("no_layering",)),
            ("no_scaling_in", ("no_scaling_in",)),
            ("margin_shield", ("margin_shield",))):
        for _name in _names:
            for _dressed in (_name, _name + "s",
                             "usd_" + _name,
                             "xauusd_" + _name,
                             "gold_" + _name,
                             _name + "_usd",
                             _name + "_xauusd"):
                _claim_names[_key_canon(_dressed)] = _field
    _honest_canons = {_key_canon(n) for n in _DESCRIBE_HONEST}
    _secret_canons = {_key_canon(n) for n in _DESCRIBE_SECRET}

    def _claim_agrees(field, raw):
        exact = _exact_claims[field]
        if field in ("decision", "account_type"):
            return isinstance(raw, str) and _key_canon(
                str.__str__(raw)) == _key_canon(exact or "")
        if field == "mode":
            return isinstance(raw, str) and isinstance(
                exact, str) and _canon_mode(raw) \
                == _canon_mode(exact)
        if isinstance(exact, bool):
            return type(raw) is bool and raw == exact
        if exact is None:
            return raw is None
        _a, _b = _plain(exact), _plain(raw)
        return _a is not None and _a == _b

    def _phrase_dissent(text):
        flat = re.sub(r"[_\-]+", " ", text.lower()[:2000])
        if _verdict0 == "accept" \
                and _DESCRIBE_NEGATIVE.search(flat):
            return True
        if _verdict0 == "skip" \
                and _DESCRIBE_POSITIVE.search(flat):
            return True
        for _field, _pattern in _DESCRIBE_NUMERIC:
            for _m in re.finditer(
                    _pattern + r"\s*(?:is|are|=|:)?\s*\$?\s*"
                    r"([0-9]+(?:\.[0-9]+)?)", flat):
                if not _claim_agrees(
                        _field, float(_m.group(1))):
                    return True
        if _verdict0 == "accept":
            for _m in re.finditer(
                    r"([0-9]+(?:\.[0-9]+)?)\s*lots?\b", flat):
                if not _claim_agrees(
                        "lots", float(_m.group(1))):
                    return True
        return False

    _budget = [512]
    _stack: set = set()
    _done: set = set()

    def _walk_items(pairs, depth, top):
        for _k, _raw in pairs:
            _budget[0] -= 1
            if _budget[0] <= 0:
                return False
            if isinstance(_k, bytes):
                _k = _k.decode("utf-8", "ignore")
            if not isinstance(_k, str) \
                    or len(str.__str__(_k)) > 128:
                if not _walk_value(_raw, depth + 1):
                    return False
                continue
            _k = str.__str__(_k)
            if _k.startswith("__") and _k.endswith("__"):
                continue
            if top and _k in _known and _k not in (
                    "log", "warnings"):
                continue
            _canons = {_key_canon(_k),
                       _key_canon(unquote(_k)),
                       _key_canon(html.unescape(_k))}
            if _canons & _secret_canons or (
                    any(c.endswith(s) for c in _canons
                        for s in ("token", "password",
                                  "secret", "apikey",
                                  "sessionid", "cookie",
                                  "credential"))
                    and not _canons & _honest_canons):
                return False
            if _canons & _honest_canons or any(
                    c.startswith("session") for c in _canons):
                continue
            _field = next((_claim_names[c] for c in _canons
                           if c in _claim_names), None)
            if _field is not None and not top:
                if not _claim_agrees(_field, _raw):
                    return False
                continue
            if _field is not None and _k not in _known:
                if not _claim_agrees(_field, _raw):
                    return False
                continue
            if callable(_raw):
                continue
            if not _walk_value(_raw, depth + 1):
                return False
        return True

    def _walk_value(raw, depth):
        if depth > 5:
            return False
        if isinstance(raw, str):
            return not _phrase_dissent(str.__str__(raw))
        if isinstance(raw, bytes):
            return not _phrase_dissent(
                raw.decode("utf-8", "ignore"))
        if raw is None or isinstance(
                raw, (bool, int, float, Decimal, Fraction)):
            return True
        if isinstance(raw, dict):
            if dict.__len__(raw) > 512:
                return False
            return _walk_container(raw, depth, lambda: [
                (k, dict.__getitem__(raw, k))
                for k in dict.keys(raw)])
        if isinstance(raw, (list, tuple, set, frozenset)):
            if len(raw) > 512:
                return False
            _els = (list.__iter__(raw)
                    if isinstance(raw, list) else
                    tuple.__iter__(raw)
                    if isinstance(raw, tuple) else
                    set.__iter__(raw)
                    if isinstance(raw, set) else
                    frozenset.__iter__(raw))
            return _walk_container(
                raw, depth, lambda: [(None, v) for v in _els])
        if hasattr(type(raw), "__next__") \
                or hasattr(type(raw), "__iter__"):
            return False
        _nested = _describe_stored(raw)
        if _nested is None:
            return False
        if not _nested:
            return True
        return _walk_container(
            raw, depth, lambda: list(_nested.items()))

    def _walk_container(raw, depth, pairs_fn):
        _ident = id(raw)
        if _ident in _stack:
            return False
        if _ident in _done:
            return True
        _stack.add(_ident)
        try:
            _ok = _walk_items(pairs_fn(), depth, False)
        finally:
            _stack.discard(_ident)
        if _ok:
            _done.add(_ident)
        return _ok

    if not _walk_items(
            [(k, dict.__getitem__(decision, k))
             for k in dict.keys(decision)], 0, True):
        return "Risk: min lot n/a"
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
        if not math.isfinite(min_risk) or min_risk > 1e15:
            return "Risk: min lot n/a"
        log = _get("log")
        # One status line (size8a): a forged log carried
        # newlines + a megabyte of text into /status.
        # Redact before truncating (size11a): a secret split
        # by the 200-char cut leaked its kept prefix.
        log_text = "".join(
            ch if ch.isprintable() else " "
            for ch in _redact(str.__str__(log)[:5000])[:200]) \
            if isinstance(log, str) else "skipped"
        return (f"SKIP: min lot risk "
                f"{_money_text(min_risk)} — {log_text}")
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
            or (dict.__contains__(decision, "lots")
                and lots_raw is None and min_risk > target) \
            or type(exceeds) is not bool \
            or exceeds != (min_risk
                           > HALT_ALLOWANCE_PCT * equity_plain) \
            or not math.isclose(pct_plain, min_risk / equity_plain,
                                rel_tol=0.001, abs_tol=1e-12):
        return "Risk: min lot n/a"
    # Rendered pct derives from min_risk/equity, never the
    # stored pct claim (size9b boundary dressing).
    line = (f"Risk: min lot 0.01 risks "
            f"{_money_text(min_risk)} "
            f"({_pct_text(min_risk / equity_plain)} equity "
            f"{_money_text(equity_plain)}), target "
            f"{_money_text(target)}, mode "
            f"{mode}, margin shield ON, max 1 trade")
    if exceeds:
        line += (" — exceeds the 15% halt allowance "
                 "(halt bounds further trading, not this loss)")
    return line
