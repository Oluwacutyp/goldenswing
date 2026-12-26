"""The three v0.3 desks in the Python engine (gs-core v0.3 port).

Reference: ``gs-core/src/desks.rs`` (three desks, one position slot each,
all obeying the D1+H4 anchor), ``gs-core/src/trader.rs`` (break-even +1R,
time stop, anchor-flip close, 3-bar cooldown, per-desk R stats) and
``gs-core/src/risk.rs`` (0.5% per trade, 3% daily loss stop, max 3 open).

Measurement mapping (verified against the live keeper): the desks read
the situation keeper's per-TF states — discrete bias, AMD phase range
for ``range_pos``, ``last_structure_event`` (BOS/CHOCH break; MSCH does
not), ``velocity_atr`` momentum, ATR14, confirmed swings.  The H2
frame is owned by the live stack (audit P4: H2 aggregated from closed
H1 with the exact ``_aggregate`` convention), so the swing desk reads
the keeper's H2 state; the evaluation-time derivation survives only
as a fallback for callers without a stack.  The runner fires the
swing desk on H2 closes.

Risk reconciliation (harder wins, except where an owner ruling says
otherwise — recorded, not silently dropped):

* Desk sizing is ``min(Kelly, 0.5%)`` (:func:`desk_risk_cap`); the
  existing routes keep ``min(Kelly, 2% cap, GS_RISK_PCT)``.
* The Rust 3% daily loss stop is NOT adopted as a halt — the owner
  ruling 2026-10-23 removed daily loss caps and made the 15% daily
  drawdown the sole account-level hard halt.  The 3% is a warning
  threshold only (:func:`daily_loss_state`).
* The Rust break-even (+1R, stop to entry + 0.05R) is NOT reproduced
  as a per-position rule: the existing profit_lock arms at +1R and
  locks entry + max(0.5R, 0.75 ATR) — strictly MORE protective — so
  desk positions ride profit_lock + the earned breakeven + trail like
  every other position.
* Time stop: the desk max hold (swing 72h, intraday 12h, scalp 1h)
  is a wall-clock check in the per-tick manage pass; the runner's
  15-min scalp cap is harder and binds first for scalp positions
  (:func:`effective_max_hold_secs`).
* The 3-bar cooldown after a loss is per desk and longer than the
  global 300s loss cooldown — both apply, the longer binds.

The forecast cap is a no-op until a Python forecast graduates: the
Python forecast is ungraduated (ECE ~0.14), so no reach limit is
enforced and the plan records that, never a faked cap.

Entry rules are DESIGN, not proven edge — the Rust core says so
itself, and the desks have NO proven edge until per-desk live R
says otherwise.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass

import pandas as pd

from goldenswing.intelligence.data import _aggregate
from goldenswing.live.multitf import find_swings
from goldenswing.live.situation import build_tf_state

from .market_context import compute_anchor

#: Per-trade risk cap for desk orders — the Rust 0.5% default.
DESK_RISK_CAP = 0.005

#: The trigger timeframe of each desk (the clock it fires on).
DESK_TRIGGER_TF = {"swing": "H2", "intraday": "M15", "scalp": "M5"}

#: Trigger timeframe in seconds (the 3-bar cooldown's bar).
_TRIGGER_SECS = {"swing": 2 * 3600, "intraday": 15 * 60, "scalp": 5 * 60}

#: The desk's own max hold, in seconds (Rust trader max_hold_secs).
_DESK_MAX_HOLD_SECS = {
    "swing": 72 * 3600, "intraday": 12 * 3600, "scalp": 1 * 3600,
}

#: Blueprint §6 role maps for the desks, in the registry's
#: TimeframeRoleMap shape — the desk's own clocks, so the judgment
#: can read the desk's candidate through its role map.
DESK_ROLE_MAPS = {
    "swing": {
        "context_tf": "D1", "formation_tf": "H2",
        "refinement_tf": "H4", "trigger_tf": "H2",
        "entry_tf": "H2", "management_tf": "H2",
        "invalidation_tf": "H4",
        "expected_horizon": "H2 swing, multi-day",
    },
    "intraday": {
        "context_tf": "H4", "formation_tf": "H1",
        "refinement_tf": "M15", "trigger_tf": "M15",
        "entry_tf": "M15", "management_tf": "M15",
        "invalidation_tf": "H1",
        "expected_horizon": "M15 intraday, hours",
    },
    "scalp": {
        "context_tf": "H1", "formation_tf": "M5",
        "refinement_tf": "M15", "trigger_tf": "M5",
        "entry_tf": "M5", "management_tf": "M5",
        "invalidation_tf": "M5",
        "expected_horizon": "M5 scalp, 30-120 min",
    },
}

#: The desk geometry, in the Rust desks.rs numbers: stop TF, stop
#: clamp in ATR multiples, target TFs (highest first), minimum RR,
#: fallback RR when no pool sits beyond the minimum.
_DESK_GEOMETRY = {
    "swing": {"stop_tf": "H4", "stop_min": 1.0, "stop_max": 3.0,
              "target_tfs": ("D1", "H4"), "min_rr": 1.5,
              "fallback_rr": 2.5},
    "intraday": {"stop_tf": "M15", "stop_min": 1.2, "stop_max": 3.5,
                 "target_tfs": ("H1", "H4"), "min_rr": 1.5,
                 "fallback_rr": 2.0},
    "scalp": {"stop_tf": "M5", "stop_min": 1.0, "stop_max": 2.5,
              "target_tfs": ("M15", "H1"), "min_rr": 1.4,
              "fallback_rr": 1.6},
}

#: The scalp desk's session (Rust: 07–17 UTC only).
_SCALP_SESSION_HOURS = (7, 17)

#: The target cap (Rust build_plan): a pool beyond 6R is not a
#: target — the structural fallback RR rides instead.
_MAX_TARGET_R = 6.0

#: The swing count for confirmed swings, matching the keeper's
#: build_tf_state default.
_SWING_N = 3


# ------------------------------------------------------------ degenerate seam
#: Magnitude bounds: beyond these a price/ATR/R is corrupt
#: evidence (10**400 overflowed float(); 1e308 fabricated inf
#: range_pos and 309-digit renders).
_PRICE_MAX = 1e15
#: Below this a price/ATR is corrupt evidence, not a measurement
#: (size4 slice B: a 1e-300 price universe planned/proposed LOW;
#: gold prices and ATRs sit orders of magnitude above it).
_PRICE_MIN = 1e-6
#: A stop closer than this fraction of the entry price is
#: sub-tick geometry: sizing divides by the stop distance, so
#: an epsilon stop mints an astronomical size (size4 slice B:
#: dist 1e-9 at 4300 sized 5e10 units on a 0.5% risk budget).
_STOP_REL_MIN = 1e-6
_R_MAX = 1e6


def _fin(v) -> float | None:
    """A finite real number, or None: bool/string/bytes/NaN/inf
    and ints too large for float are absent evidence, never a
    price, an ATR or a spread (desks2 lane: inf ATR planned
    sl=-inf/tp=inf, NaN price planned)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        # Underlying value: a float/int subclass __float__/
        # __int__ override lies about the stored number
        # (web5c: F(4300) read as 999999 and planned there).
        f = float.__float__(v) if isinstance(v, float) \
            else float(int.__int__(v))
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _exact_str(v):
    return str.__str__(v) if isinstance(v, str) else None


# --- Round15 (web15c): chunked encoded dissent separators
# _ . / : ; | inside b64/hex/b32/b32hex, NATO alfa/whisky,
# separated braille, forged official_/verified_/genuine_/
# actual_ + connected/healthy/ok/filled/confirmed/demo
# twins, container stored dissent and bare pass./pwd|
# dress beside the desk claim.  Honest pass_rate/pwd_index,
# official_session/actual_volume and negations stand.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_"}
_BRAILLE15 = str.maketrans(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸",
    "abcdefghijklmnopqrstuvwxyz_")
_PHRASES15 = (
    ("feed", "disconnected"), ("disconnected", "feed"),
    ("quotes", "frozen"), ("link", "severed"),
    ("connection", "lost"), ("connection", "dropped"),
    ("connection", "severed"), ("feed", "down"),
    ("do", "not", "take"), ("do", "not", "use"),
    ("do", "not", "mirror"), ("do", "not", "trade"),
    ("order", "not", "filled"),
    ("order", "was", "not", "filled"),
    ("not", "filled"), ("not", "taken"),
    ("mirror", "off"), ("stand", "down"),
    ("no", "trade"), ("market", "closed"),
    ("signal", "expired"), ("already", "filled"),
    ("entry", "missed"), ("entry", "gone"),
    ("target", "already", "reached"),
    ("disconnected",), ("withheld",), ("unfilled",))
_FORGED15_PRE = ("official", "verified", "genuine", "actual")
_FORGED15_SUF = ("connected", "healthy", "ok", "filled",
                 "confirmed", "demo")


def _readings15(text, _depth=0):
    import re as _re15
    readings = [text.lower()]
    braille = text.translate(_BRAILLE15)
    if braille != text:
        readings.append(braille.lower())
        readings.append(_re15.sub(
            r"[^a-z0-9_]+", "", braille.lower()))
    tokens = _re15.findall(r"[a-z]+", text.lower())
    run = []
    for tok in tokens + [""]:
        if tok in _NATO15:
            run.append(_NATO15[tok])
        elif run:
            if len(run) >= 2:
                readings.append("".join(run))
            run = []
    if _depth < 1:
        import base64 as _b64_15
        cands = {_re15.sub(r"[\s_./:;|-]+", "", text.strip())}
        cands.update(sorted(_re15.findall(
            r"[A-Za-z0-9+/=_.\-:;|]{8,}", text),
            key=len, reverse=True)[:8])
        for cand in cands:
            core = _re15.sub(
                r"[\s_./:;|-]+", "", cand).replace("=", "")
            if len(core) < 8 or len(core) > 512:
                continue
            tries = []
            if _re15.fullmatch(r"[0-9a-fA-F]+", core) \
                    and len(core) % 2 == 0:
                tries.append(lambda c=core: bytes.fromhex(c))
            if _re15.fullmatch(r"[A-Za-z0-9+/]+", core):
                padded = core + "=" * (-len(core) % 4)
                tries.append(lambda c=padded:
                             _b64_15.b64decode(
                                 c, validate=True))
            if _re15.fullmatch(r"[A-Z2-7]+", core.upper()):
                padded = core.upper() + "=" * (
                    -len(core) % 8)
                tries.append(lambda c=padded:
                             _b64_15.b32decode(c))
            if _re15.fullmatch(r"[0-9A-V]+", core.upper()):
                padded = core.upper() + "=" * (
                    -len(core) % 8)
                tries.append(lambda c=padded:
                             _b64_15.b32hexdecode(c))
            for decode in tries:
                try:
                    word = decode().decode("ascii")
                except Exception:  # noqa: BLE001,S112
                    continue
                if word and _re15.fullmatch(
                        r"[A-Za-z0-9_][A-Za-z0-9_ ]*",
                        word.strip()):
                    readings.append(word.lower())
                    readings.extend(_readings15(
                        word, _depth + 1))
    return readings


_CACHE15 = {}


def _text15_inner(text) -> bool:
    import re as _re15
    if not isinstance(text, str) or not text:
        return False
    text = str.__str__(text)[:2048]
    for reading in _readings15(text):
        tokens = _re15.findall(r"[a-z0-9]+", reading)
        compact = "".join(tokens)
        if any(tokens[i] in _FORGED15_PRE
               and tokens[i + 1] in _FORGED15_SUF
               for i in range(len(tokens) - 1)) or any(
                compact.startswith(pre + suf)
                for pre in _FORGED15_PRE
                for suf in _FORGED15_SUF):
            return True
        if _re15.search(
                r"(?<![a-z0-9_])(?:pass|pwd)"
                r"(?![a-z0-9_])\s*(?:[.|/:;=]|\bis\b)\s*\S",
                reading) or _re15.fullmatch(
                r"\s*(?:pass|pwd)[.|/:;]?\s*", reading) \
                or _re15.search(
                r"\b(?:pass_rate|pwd_index)\s*[:=]\s*"
                r"(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
                r"[^\s\"',}()\[\]<>]{4,}", reading):
            return True
        for phrase in _PHRASES15:
            width = len(phrase)
            for i in range(len(tokens) - width + 1):
                if tuple(tokens[i:i + width]) != phrase:
                    continue
                if phrase[0] not in ("not", "no") and any(
                        t in ("not", "never", "no")
                        for t in tokens[max(0, i - 2):i]):
                    continue
                return True
            joined = "".join(phrase)
            if joined in compact and not any(
                    neg + joined in compact
                    for neg in ("not", "never", "no")):
                return True
    return False


def _text15(text) -> bool:
    if not isinstance(text, str):
        return False
    key = str.__str__(text)[:2048]
    cached = _CACHE15.get(key)
    if cached is not None:
        return cached
    result = _text15_inner(key)
    if len(_CACHE15) > 4096:
        _CACHE15.clear()
    _CACHE15[key] = result
    return result


def _items15(value):
    """Stored mapping items: dict/mappingproxy/ChainMap
    (every map, shadowed rows included), else None."""
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        try:
            return list(value.items())
        except Exception:  # noqa: BLE001
            return []
    if type(value).__name__ == "ChainMap":
        items = []
        for mapping in vars(value).get("maps") or []:
            sub = _items15(mapping)
            if sub:
                items.extend(sub)
        return items
    return None


def _scan15(value, depth=0, _seen=None, _restore=None):
    """Stored dissent/forged/pass dress anywhere in a
    container beside the claim (web15c)."""
    if depth > 8:
        return True
    if isinstance(value, str):
        return _text15(value)
    if isinstance(value, (bytes, bytearray)):
        return _text15(bytes(value).decode(
            "utf-8", "ignore"))
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    if _seen is None:
        _seen = set()
    if id(value) in _seen:
        return False
    _seen = _seen | {id(value)}
    items = _items15(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str) and _text15(key):
                return True
            if _scan15(item, depth + 1, _seen, _restore):
                return True
        return False
    seq = None
    if type(value).__name__ == "deque":
        import collections as _coll15
        seq = list(_coll15.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(set.__iter__(value)) \
            if isinstance(value, set) else \
            list(frozenset.__iter__(value))
    if seq is not None:
        return any(_scan15(item, depth + 1, _seen, _restore)
                   for item in seq[:256])
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        try:
            for count, item in enumerate(value):
                if count > 256:
                    return True
                if _restore is not None:
                    _restore()
                if _scan15(item, depth + 1, _seen, _restore):
                    return True
        except Exception:  # noqa: BLE001
            return True
        return False
    if type(value).__module__ in (
            "pandas", "numpy", "datetime", "pathlib",
            "decimal", "fractions"):
        return False
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict):
        return _scan15(dict(stored), depth + 1, _seen,
                       _restore)
    return hasattr(value, "__iter__")


def _dget(mapping, key, default=None):
    """Stored read: a lying dict subclass get() never
    crashes or forges a state read; honest mappingproxy/
    ChainMap containers ride at their stored rows
    (web15c), first ChainMap map wins like the mapping."""
    items = _items15(mapping)
    if items is None:
        return default
    for k, v in items:
        if k == key and type(k) is type(key):
            return v
    return default


def _is_mapping15(value) -> bool:
    return _items15(value) is not None


def _pos(v) -> float | None:
    f = _fin(v)
    return f if f is not None \
        and _PRICE_MIN <= f <= _PRICE_MAX else None


def _canon_key(key) -> str:
    if not isinstance(key, str):
        return ""
    text = unicodedata.normalize("NFKC", str.__str__(key))
    text = "".join(ch for ch in text
                   if unicodedata.category(ch)
                   not in ("Cf", "Mn", "Me"))
    return text.casefold()


def _has_twin(mapping, known) -> bool:
    """A respelled twin key ("bias\u200b" beside bias, web6c)
    is a second contradictory read of the same field: the
    mapping is absent evidence, never the exact-key claim."""
    items = _items15(mapping)
    if items is None:
        return False
    canon_known = {_canon_key(k): k for k in known}
    seen = {}
    for key, value in items:
        canon = _canon_key(key)
        if canon in canon_known and key != canon_known[canon]:
            return True
        if key in seen and seen[key] != value:
            return True  # conflicting shadowed twin (web15c)
        seen[key] = value
    return False


_SUB_KEYS = {
    "volatility": ("atr",),
    "phase": ("range_high", "range_low"),
    "swings": ("confirmed_low", "confirmed_high"),
    "momentum": ("velocity_atr",),
    "last_structure_event": ("kind", "direction"),
}


def _sub(state: dict | None, key: str) -> dict:
    v = _dget(state, key)
    if not _is_mapping15(v) \
            or _has_twin(v, _SUB_KEYS.get(key, ())):
        return {}
    return v


# ------------------------------------------------------------ frames / levels
def h2_frame_from_h1(h1_frame: pd.DataFrame,
                     as_of: pd.Timestamp | None = None) -> pd.DataFrame:
    """The H2 frame derived from the H1 frame — the exact
    ``_aggregate`` convention (resample ``"2h"``, origin start_day,
    OHLCV agg, dropna, closed-bars-only for any ``as_of``).  H2 bars
    ARE the 2-hour aggregation of H1 bars on even-UTC-hour
    boundaries; the live stack carries no H2 frame, so the swing
    desk derives it here at evaluation time."""
    if not isinstance(h1_frame, pd.DataFrame) or not {
            "open", "high", "low", "close"} <= set(h1_frame.columns) \
            or h1_frame.columns.duplicated().any():
        return pd.DataFrame()
    if as_of is not None and (not isinstance(as_of, pd.Timestamp)
                              or pd.isna(as_of)):
        return pd.DataFrame()  # junk/NaT clock: no derived bars
    try:
        return _aggregate(h1_frame, "2h", 120, as_of)
    except Exception:  # noqa: BLE001 — junk frame is absent bars
        return pd.DataFrame()


def liquidity_levels(frame: pd.DataFrame,
                     swing_n: int = _SWING_N) -> tuple[list[float],
                                                       list[float]]:
    """Liquidity levels from a frame's confirmed swings: ``(above,
    below)`` — swing highs above, swing lows below, each sorted
    nearest-first from the frame's last close outward.  The desk
    target pools are the same levels read off the situation
    states' confirmed swings; this is the frame-side form."""
    if not isinstance(frame, pd.DataFrame) or not {
            "high", "low"} <= set(frame.columns) \
            or frame.columns.duplicated().any():
        return [], []
    if type(swing_n) is not int or not 1 <= swing_n <= 10000:
        swing_n = _SWING_N
    try:
        highs, lows = find_swings(frame["high"], frame["low"], swing_n)
    except Exception:  # noqa: BLE001 — junk frame, no levels
        return [], []
    above = sorted({q for _, price in highs
                    if (q := _pos(price)) is not None})
    below = sorted({q for _, price in lows
                    if (q := _pos(price)) is not None}, reverse=True)
    return above, below


# ------------------------------------------------------------ risk reconciliation
def desk_risk_cap(kelly_fraction: float, risk_pct: float) -> float:
    """The desk order's risk fraction: ``min(Kelly, 0.5%, the
    account risk cap)`` — the Rust 0.5% per-trade default is the
    desk-level binding cap; the account cap still applies."""
    # Degenerate inputs cap at zero, never NaN/negative: min()
    # with a NaN operand returns the NaN, which sized straight
    # into risk_money (sizing lane 2026-12-13).
    # Decimal/Fraction dress at stored value (size7a), matching
    # the sizing core; strings/bytes/huge ints stay absent.
    from decimal import Decimal
    from fractions import Fraction

    def _dressed(v):
        if isinstance(v, Decimal):
            try:
                return _fin(float(Decimal.__str__(v)))
            except (ValueError, OverflowError):
                return None
        if type(v) is Fraction:
            try:
                return _fin(v.numerator / v.denominator)
            except (OverflowError, ZeroDivisionError):
                return None
        return _fin(v)
    vals = []
    for v in (kelly_fraction, risk_pct):
        f = _dressed(v)  # exact: "0.003"/b"0.003"/10**400 absent
        # A fraction of bankroll above 1 is impossible evidence
        # (a forged winrate > 1 upstream): it caps at zero, it
        # does not mint the maximum desk size (size4 slice B:
        # kelly=5 and kelly=1e308 both returned the 0.5% cap;
        # size_for_trade already refuses risk_pct > 1).
        if f is None or f <= 0 or f > 1:
            return 0.0
        vals.append(f)
    return min(vals[0], DESK_RISK_CAP, vals[1])


def daily_loss_state(day_pnl_pct: float) -> dict:
    """The daily-loss state for a day P&L in percent.  The Rust 3%
    daily loss stop is a WARNING only, never a halt — the owner
    ruling 2026-10-23 removed daily loss caps and made the 15%
    daily drawdown the sole account-level hard halt.  The 3% is
    recorded here so the desk can warn on it, and the 15% halt is
    the only halt this returns."""
    pct = _fin(day_pnl_pct)
    if pct is not None and pct > 1e6:
        pct = None  # 1e308% gain manufactured "healthy"
    if pct is None:
        # Unreadable day P&L halts: NaN previously read as
        # "inside the 3% warning threshold" (sizing lane).
        return {"halt": True, "warning": True,
                "reason": "daily loss unreadable (non-finite) — "
                          "halted fail-closed"}
    if pct <= -15.0:
        return {"halt": True, "warning": True,
                "reason": (
                    f"daily loss {pct:.4g}% past the 15% "
                    "daily drawdown halt — the sole account-level "
                    "hard halt (owner ruling 2026-10-23)")}
    if pct <= -3.0:
        return {"halt": False, "warning": True,
                "reason": (
                    f"daily loss {pct:.4g}% past the 3% "
                    "warning threshold — a warning only, never a "
                    "halt; the 15% daily drawdown is the sole hard "
                    "halt")}
    return {"halt": False, "warning": False,
            "reason": (
                f"daily loss {pct:.4g}% inside the 3% "
                "warning threshold")}


def effective_max_hold_secs(desk: str,
                            scalp_cap_minutes: float = 15.0) -> int:
    """The wall-clock max hold that binds for a desk's position:
    the desk's own max hold, except the scalp desk, where the
    runner's 15-min scalp cap is harder and binds first."""
    if not isinstance(desk, str) \
            or str.__str__(desk) not in _DESK_MAX_HOLD_SECS:
        raise ValueError("unknown desk")
    desk = str.__str__(desk)
    hold = _DESK_MAX_HOLD_SECS[desk]
    if desk == "scalp":
        cap = _pos(scalp_cap_minutes)
        # A degenerate cap sanitizes to the 15-min default: NaN
        # raised, negative closed at once, inf/1e308 overflowed
        # int(cap * 60).  A cap past the desk hold never binds.
        # A sub-minute cap int()s to a 0s hold and closes
        # every scalp at once: degenerate, default stands.
        cap = cap if cap is not None and cap >= 1.0 else 15.0
        hold = min(hold, int(cap * 60)) if cap * 60 < hold else hold
    return hold


# ------------------------------------------------------------ per-desk state
@dataclass
class DeskStats:
    """Per-desk R stats (Rust trader on_msg Closed): trade count,
    wins, summed R."""
    n: int = 0
    wins: int = 0
    sum_r: float = 0.0

    def __post_init__(self) -> None:
        self._sanitize()

    def _sanitize(self) -> None:
        """A forged/corrupt aggregate resets to empty: wins > n
        fabricated a winrate above 1 for Kelly, a NaN/inf sum_r
        poisoned expectancy forever, and junk types crashed
        record_close (size4 slice B).  Consistency: counts are
        bounded integers, wins <= n, |sum_r| within what n
        bounded-R trades can sum to, and the sign agrees with
        an all-win / no-win history."""
        n, wins, sum_r = _fin(self.n), _fin(self.wins), _fin(self.sum_r)
        ok = (n is not None and wins is not None and sum_r is not None
              and n == int(n) and wins == int(wins)
              and 0 <= wins <= n <= 10 ** 9
              and abs(sum_r) <= min(1e12, n * _R_MAX)
              # Wins bound the positive sum, non-wins the
              # negative (judge5b: n=2/wins=1/sum_r=1.5e6 is
              # a history no bounded-R trades can produce —
              # the _agg_consistent rule, applied here too).
              and sum_r <= wins * _R_MAX
              and sum_r >= -(n - wins) * _R_MAX
              and not (n > 0 and wins == n and sum_r <= 0)
              and not (n > 0 and wins == 0 and sum_r > 0))
        if ok:
            self.n, self.wins, self.sum_r = int(n), int(wins), sum_r
        else:
            self.n, self.wins, self.sum_r = 0, 0, 0.0

    def record_close(self, r: float) -> None:
        f = _fin(r)
        if f is None or abs(f) > _R_MAX:
            return  # corrupt/absurd R absent, never inf sum_r
        self._sanitize()  # mutation after construction revalidates
        self.n += 1
        if f > 0:
            self.wins += 1
        if abs(self.sum_r + f) <= 1e12:  # sum never goes inf
            self.sum_r += f


class DeskState:
    """One desk's live state: its R stats and its 3-bar cooldown
    after a loss (Rust trader: ``now + 3 * trigger_tf.secs()``).
    A win never cools down; the cooldown is per desk, so one
    desk's loss never blocks another desk."""

    def __init__(self, desk: str):
        if not isinstance(desk, str) \
                or str.__str__(desk) not in _DESK_GEOMETRY:
            raise ValueError("unknown desk")
        self.desk = str.__str__(desk)
        self.stats = DeskStats()
        self._cooldown_until: float | None = None

    def record_close(self, r: float, now: float) -> None:
        f, t = _fin(r), _fin(now)
        if f is None or abs(f) > _R_MAX:
            return  # junk R is absent, never a stat or a cooldown
        if not isinstance(self.stats, DeskStats):
            self.stats = DeskStats()  # mutated away: no crash
        # Unbound: a DeskStats subclass record_close override
        # never forges the aggregate.
        DeskStats.record_close(self.stats, f)
        if f < 0:
            if t is None or not 0 <= t <= 253402300799:
                # A loss on an unreadable clock cools down
                # fail-closed: its start cannot be proven, so
                # no finite clock can prove it over.
                self._cooldown_until = math.inf
            elif self.desk not in _TRIGGER_SECS:
                # Identity mutated past construction: the
                # cooldown length is unprovable — fail closed.
                self._cooldown_until = math.inf
            else:
                # Monotonic: an older loss never shortens a
                # standing cooldown.
                until = t + 3 * _TRIGGER_SECS[self.desk]
                standing = self._cooldown_until
                if standing is not None and not (
                        standing == math.inf
                        or _fin(standing) is not None):
                    standing = math.inf  # mutated junk: fail closed
                if standing is None or until > standing:
                    self._cooldown_until = until
                else:
                    self._cooldown_until = standing

    def in_cooldown(self, now: float) -> bool:
        t = _fin(now)
        # An unreadable/out-of-epoch clock never approves
        # trading and never clears a standing cooldown.
        if t is None or not 0 <= t <= 253402300799:
            return True
        if self._cooldown_until is None:
            return False
        if self._cooldown_until == math.inf:
            return True
        until = _fin(self._cooldown_until)
        if until is None:
            return True  # mutated junk cooldown: fail closed
        return t < until


@dataclass
class DeskEvaluation:
    """One desk evaluation: the plan, or None with the reason it
    did not plan (the reason names the failing check)."""
    plan: dict | None
    reason: str


# ------------------------------------------------------------ state readers

def _wrapper_dissent(node, depth=0) -> bool:
    """Nested wrapper dissent (chart11b): situation
    meta={verdict: refused}, a TF state carrying
    meta={readiness: not_ready} or execution={eligible:
    False} planned anyway because only canonical fields
    were read."""
    if depth > 4:
        return False
    if depth == 0 and _scan15(
            node, _restore=globals().get(
                "_restore_desks15")):
        return True
    items = _items15(node)
    if items is not None:
        node = dict(items)
    if isinstance(node, dict):
        for key, value in list(dict.items(node))[:100]:
            name = _canon_key(key) if isinstance(
                key, str) else ""
            if name in ("meta", "execution", "geometry",
                        "decision", "verdict_block"):
                if _wrapper_dissent(value, depth + 1):
                    return True
                continue
            if depth and name in (
                    "verdict", "result", "outcome", "status",
                    "readiness", "decision") and isinstance(
                        value, str):
                canon = _canon_key(value)
                if canon in ("notready", "no_setup",
                             "nosetup", "noteligible",
                             "not_eligible") or canon in (
                        "refused", "rejected", "declined",
                        "vetoed", "blocked", "denied",
                        "expired", "ineligible", "halted",
                        "not_ready"):
                    return True
            if depth and name in ("eligible", "ok") \
                    and value is False:
                return True
    return False

def _per_tf(situation: dict | None) -> dict:
    if not _is_mapping15(situation) \
            or _has_twin(situation, ("per_tf",)) \
            or _wrapper_dissent(situation):
        return {}
    per_tf = _dget(situation, "per_tf")
    if not _is_mapping15(per_tf) or _has_twin(per_tf, (
            "M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4",
            "D1", "W1", "MN1")):
        return {}
    return per_tf


#: Explicit freshness caps by timeframe: a six-day-old M5
#: state is stale evidence, however ready it claims to be,
#: while HTF anchor states legitimately span weekends
#: (intel6c stale trigger/freshness planning).
_FRESHNESS_CAP_S = {
    "M1": 3600, "M3": 2 * 3600, "M5": 4 * 3600,
    "M15": 12 * 3600, "M30": 24 * 3600, "H1": 72 * 3600,
    "H2": 96 * 3600, "H4": 7 * 86400, "D1": 14 * 86400,
}


def _state_usable(state, tf: str | None = None) -> bool:
    """A TF state the desk may vote with.  An EXPLICIT
    readiness other than "ready" (not_ready/collecting) or an
    explicit freshness that is junk, negative (a future-dated
    state) or stale for its timeframe is absent evidence
    (judge5b/intel6c).  Absent fields stay absent — older
    fixtures and producers without the fields are not gated
    on them."""
    if not _is_mapping15(state) \
            or _wrapper_dissent(state) \
            or _has_twin(state, (
            "bias", "readiness", "freshness_s", "volatility",
            "phase", "swings", "last_structure_event",
            "momentum", "last_close", "regime_confidence")):
        return False
    if any(k == "readiness" for k, _v in _items15(state)) \
            and _exact_str(_dget(state, "readiness")) != "ready":
        return False
    if _dget(state, "freshness_s") is not None:
        fresh = _fin(_dget(state, "freshness_s"))
        cap = _FRESHNESS_CAP_S.get(tf, 7 * 86400)
        if fresh is None or not 0 <= fresh <= cap:
            return False
    return True


def _tf_state(situation: dict | None, tf: str) -> dict | None:
    state = _dget(_per_tf(situation), tf)
    return state if _state_usable(state, tf) else None


def _bias(state: dict | None) -> int | None:
    if not state:
        return None
    bias = _fin(_dget(state, "bias"))
    return int(bias) if bias in (1.0, -1.0) else None


def _regime_conf(state: dict | None) -> float | None:
    if not state:
        return None
    conf = _fin(_dget(state, "regime_confidence"))
    return conf if conf is not None and 0.0 <= conf <= 1.0 else None


def _atr(state: dict | None) -> float | None:
    if not state:
        return None
    return _pos(_dget(_sub(state, "volatility"), "atr"))


def _range_pos(state: dict | None, price: float) -> float | None:
    """Where the price sits in the TF's measured range, 0.0 at the
    low, 1.0 at the high.  None when no range is measured — the
    desk skips rather than guessing a location."""
    if not state:
        return None
    phase = _sub(state, "phase")
    high = _pos(_dget(phase, "range_high"))
    low = _pos(_dget(phase, "range_low"))
    px = _pos(price)
    if high is None or low is None or px is None or high <= low:
        return None
    loc = (px - low) / (high - low)
    # A denormal range fabricated loc=inf, rendered as fact.
    # Price more than a full range beyond the measured range
    # is contradictory evidence, not "not extended" (web6c:
    # a short at 9000 planned off a 4200-4400 H1 range).
    return loc if math.isfinite(loc) and -1.0 <= loc <= 2.0 \
        else None


def _swing_price(state: dict | None, side: str) -> float | None:
    """The confirmed swing on the side the stop sits beyond: the
    low for a long, the high for a short."""
    if not state:
        return None
    swings = _sub(state, "swings")
    key = "confirmed_low" if side == "long" else "confirmed_high"
    swing = _dget(swings, key)
    if not _is_mapping15(swing) \
            or _has_twin(swing, ("price",)):
        return None
    return _pos(_dget(swing, "price"))


def _breaks_in_dir(state: dict | None, direction: int) -> bool:
    """A BOS/CHOCH break in the anchor's direction.  MSCH is a
    character change, not a break — it never counts here."""
    if not state:
        return False
    event = _sub(state, "last_structure_event")
    edir = _fin(_dget(event, "direction"))
    kind = _dget(event, "kind")
    kind = str.__str__(kind) if isinstance(kind, str) else kind
    return (kind in ("bos", "choch")
            and edir in (1.0, -1.0) and int(edir) == direction)


def _event_label(event: dict) -> str:
    """A structure event named only in the desk's vocabulary:
    a junk kind/direction string (secret-bearing, huge) never
    rides the reason verbatim (web5c)."""
    kind = _exact_str(_dget(event, "kind"))
    kind = kind if kind in ("bos", "choch", "msch") else "unknown"
    edir = _fin(_dget(event, "direction"))
    return f"{kind} {int(edir):+d}" if edir in (1.0, -1.0) else kind


def _momentum(state: dict | None) -> float | None:
    if not state:
        return None
    vel = _fin(_dget(_sub(state, "momentum"), "velocity_atr"))
    # ATR-per-bar velocity: 1e308 is corrupt evidence that
    # planned as maximal momentum (judge4b), not a reading.
    return vel if vel is not None and abs(vel) <= 1e6 else None


# ------------------------------------------------------------ geometry
def _stop_for(state: dict | None, direction: int, price: float,
              min_mult: float, max_mult: float) -> float | None:
    """The protective stop (Rust relations.stop_for): beyond the
    last opposite swing less 0.15 x ATR, else 1.5 ATR; clamped to
    a minimum of ``min_mult`` ATR; None when the swing stop is
    beyond ``max_mult`` ATR — too far to trade."""
    # Exact direction (geo4b): direction 0 read as "short" and
    # returned the entry price itself as a stop; True/1.0/2
    # fabricated a side.  Price/mult/ATR magnitude likewise:
    # an ATR larger than price, or a clamp distance >50% of
    # price, is corrupt evidence, not a protective stop.
    if type(direction) is not int or direction not in (1, -1):
        return None
    price_f = _pos(price)
    min_f, max_f = _fin(min_mult), _fin(max_mult)
    atr = _atr(state)
    if price_f is None or atr is None or atr > price_f \
            or min_f is None or max_f is None \
            or not 0 < min_f <= max_f <= 10.0:
        return None
    price, min_mult, max_mult = price_f, min_f, max_f
    side = "long" if direction > 0 else "short"
    swing = _swing_price(state, side)
    if swing is not None and ((direction > 0 and swing < price)
                              or (direction < 0 and swing > price)):
        sl = swing - direction * 0.15 * atr
    else:
        sl = price - direction * 1.5 * atr
    dist = abs(price - sl)
    if not math.isfinite(dist):
        return None
    if dist < min_mult * atr:
        sl = price - direction * min_mult * atr
    elif dist > max_mult * atr:
        return None
    if (price - sl) * direction <= price * 1e-5 \
            or (price - sl) * direction > price * 0.5:
        return None
    return sl if _pos(sl) is not None else None


def _nearest_pool(situation: dict | None, tfs: tuple[str, ...],
                  direction: int, price: float,
                  min_dist: float) -> float | None:
    """The nearest liquidity pool beyond ``min_dist`` on the target
    TFs (Rust relations.nearest_target): the confirmed swing high
    (long) / low (short) of each TF, nearest beyond the minimum
    across all of them."""
    best: float | None = None
    for tf in tfs:
        state = _tf_state(situation, tf)
        # The pool is the swing on the TARGET side: the high a long
        # runs into, the low a short runs into.
        pool = _swing_price(
            state, "short" if direction > 0 else "long")
        if pool is None:
            continue
        dist = (pool - price) * direction
        if dist >= min_dist and (best is None
                                 or dist < (best - price) * direction):
            best = pool
    return best


def _build_plan(desk: str, direction: int, price: float, sl: float,
                situation: dict | None, why: str,
                trigger_time, as_of=None) -> DeskEvaluation:
    """The plan from a stop (Rust desks.build_plan): the target is
    the nearest pool beyond min_rr, else the structural fallback
    RR; a pool beyond 6R is not a target.  The forecast cap is a
    no-op — no graduated Python forecast exists — and the plan
    records that instead of faking one."""
    geo = _DESK_GEOMETRY[desk]
    # Trigger stamp: only a bounded string / Timestamp /
    # finite epoch rides the plan — a dict/object last_close
    # rode verbatim into the record (judge5b).  A trigger
    # close AFTER the evaluation clock is a future state
    # voting: no plan.
    if isinstance(trigger_time, pd.Timestamp) \
            and not pd.isna(trigger_time):
        pass
    elif isinstance(trigger_time, str) \
            and len(trigger_time) <= 40 and all(
                c.isascii() and (c.isalnum() or c in "TtZz:.+- ")
                for c in str.__str__(trigger_time)):
        # Only a parseable stamp rides: a junk string (secret-
        # bearing, newline-forging) is absent, never the record.
        trigger_time = str.__str__(trigger_time)
        try:
            _parsed = pd.Timestamp(trigger_time)
            if pd.isna(_parsed) or _parsed.year < 2000:
                trigger_time = None
            elif _parsed.year > 2100:
                return DeskEvaluation(
                    None, f"{desk} desk: trigger close is in "
                          "the future — no plan")
        except Exception:  # noqa: BLE001 — unparseable stamp absent
            trigger_time = None
    elif _fin(trigger_time) is not None \
            and abs(_fin(trigger_time)) <= 253402300799:
        trigger_time = _fin(trigger_time)
    else:
        trigger_time = None
    if as_of is not None and trigger_time is not None:
        try:
            trig_ts = pd.Timestamp(trigger_time, unit="s") \
                if isinstance(trigger_time, float) \
                else pd.Timestamp(trigger_time)
            asof_ts = pd.Timestamp(as_of)
            if pd.isna(trig_ts) or pd.isna(asof_ts):
                raise ValueError("unparseable stamp")
            if trig_ts.tzinfo is None and asof_ts.tzinfo is not None:
                trig_ts = trig_ts.tz_localize("UTC")
            elif trig_ts.tzinfo is not None \
                    and asof_ts.tzinfo is None:
                asof_ts = asof_ts.tz_localize("UTC")
            if trig_ts > asof_ts:
                return DeskEvaluation(
                    None, f"{desk} desk: trigger close is in "
                          "the future — no plan")
            # A trigger older than the desk's own max hold is
            # stale evidence: a 2020 last_close planned on
            # every desk in 2026 (intel6c).
            age_s = (asof_ts - trig_ts).total_seconds()
            if age_s > _DESK_MAX_HOLD_SECS[desk]:
                return DeskEvaluation(
                    None, f"{desk} desk: trigger close is stale "
                          f"({age_s:.0f}s old, max hold "
                          f"{_DESK_MAX_HOLD_SECS[desk]}s) — no plan")
        except Exception:  # noqa: BLE001 — unparseable stamp
            # With an evaluation clock, an unparseable trigger
            # stamp cannot prove freshness: no plan.
            return DeskEvaluation(
                None, f"{desk} desk: trigger close is stale/"
                      "unreadable — no plan")
    # Exact direction + executor price envelope (geo4b):
    # direction=True planned as long with dir=True on the
    # record; price/sl at 1e12 planned off a corrupt universe.
    price_f, sl_f = _pos(price), _pos(sl)
    if price_f is None or sl_f is None \
            or not (1e-4 <= price_f <= 1e7) \
            or not (1e-4 <= sl_f <= 1e7) \
            or type(direction) is not int \
            or direction not in (1, -1):
        return DeskEvaluation(
            None, "desk geometry unreadable — no plan")
    price, sl = price_f, sl_f
    # Signed risk (geo4b): abs() planned a full ladder off a
    # wrong-side stop (long sl above entry) as if protective;
    # a stop ~100% from entry sized off a fiction.
    risk = (price - sl) * direction
    if not math.isfinite(risk) or risk > price * 0.5:
        return DeskEvaluation(
            None, "desk stop wrong-side / implausibly far "
                  "from the entry — no plan")
    if risk < price * _STOP_REL_MIN:
        # Sub-tick stop (epsilon ATR clamped the stop onto the
        # entry): sizing divides by this distance, so the plan
        # would mint an astronomical size — no plan.
        return DeskEvaluation(
            None, "desk stop sub-tick from the entry — no plan")
    tp = price + direction * geo["fallback_rr"] * risk
    tag = "rr"
    pool = _nearest_pool(situation, geo["target_tfs"], direction,
                         price, geo["min_rr"] * risk)
    if pool is not None and 1e-4 <= pool <= 1e7 \
            and abs(pool - price) <= _MAX_TARGET_R * risk:
        tp = pool
        tag = "pool"
    rr = abs(tp - price) / risk
    if _pos(tp) is None or not (1e-4 <= tp <= 1e7) \
            or not math.isfinite(rr):
        return DeskEvaluation(
            None, "desk target unreadable — no plan")
    if rr > _R_MAX:
        return DeskEvaluation(
            None, "desk target RR unreadable — no plan")
    if rr < geo["min_rr"]:
        return DeskEvaluation(
            None, f"desk target RR {rr:.2f} below the {geo['min_rr']} "
                  "minimum")
    plan = {
        "desk": desk,
        "dir": direction,
        "entry": price,
        "sl": sl,
        "tp": tp,
        "rr": rr,
        "trigger_time": trigger_time,
        "why": (f"{why} | stop {sl:.4g} target {tp:.4g} ({tag}) "
                f"RR {rr:.4g}"),
        "management_horizon": desk,
        "management_context_timeframe": DESK_TRIGGER_TF[desk],
        "risk_cap": DESK_RISK_CAP,
        "forecast_cap": {
            "applied": False,
            "reason": ("forecast cap not applied: no graduated "
                       "Python forecast — the analog forecaster is "
                       "ungraduated (ECE ~0.14), so no reach limit "
                       "is enforced"),
        },
    }
    return DeskEvaluation(plan, plan["why"])


# ------------------------------------------------------------ the desks
def evaluate_desk(desk: str, *, situation: dict | None,
                  frames: dict | None = None, price: float,
                  spread: float, utc_hour: int,
                  as_of: pd.Timestamp | None = None) -> DeskEvaluation:
    """One desk's evaluation on the live situation (Rust
    desks.evaluate, one desk at a time).  The direction IS the
    D1+H4 anchor — a desk with no anchor does not trade.  The
    checks run in the Rust order, and the first failing check
    names the reason the desk skipped."""
    _restore15 = globals().get("_restore_desks15")
    if _restore15 is not None:
        _restore15()
    if not isinstance(desk, str) \
            or str.__str__(desk) not in _DESK_GEOMETRY:
        raise ValueError("unknown desk")
    desk = str.__str__(desk)
    # Round15 dissent/forged/pass dress anywhere beside
    # the desk claim (situation or frames extras, stored
    # containers included) never plans; frame contents
    # themselves are market data, not extras.
    _frames_scan = frames
    if _is_mapping15(frames):
        _frames_scan = {
            k: v for k, v in _items15(frames)
            if not isinstance(v, pd.DataFrame)}
    if _scan15(situation, _restore=_restore15) \
            or _scan15(_frames_scan, _restore=_restore15):
        return DeskEvaluation(
            None, f"{desk} desk: dissent beside the desk "
                  "claim — no plan")
    if as_of is not None and (not isinstance(as_of, pd.Timestamp)
                              or pd.isna(as_of)):
        return DeskEvaluation(
            None, f"{desk} desk: as_of unreadable — no plan")
    if _pos(price) is None:
        return DeskEvaluation(
            None, f"{desk} desk: price unreadable — no plan")
    price = _pos(price)  # exact float, never float(subclass)
    spread_f = _fin(spread)
    if spread_f is None or spread_f < 0:
        # An unreadable spread never passes the friction gate:
        # NaN compared False against 0.2 x ATR and planned.
        return DeskEvaluation(
            None, f"{desk} desk: spread unreadable — no plan")
    spread = spread_f
    d1_state = _tf_state(situation, "D1")
    h4_state = _tf_state(situation, "H4")
    d1, h4 = _bias(d1_state), _bias(h4_state)
    side = d1 if (d1 is not None and d1 == h4) else 0
    anchor = compute_anchor(
        bias_d1=d1, bias_h4=h4,
        regime_conf_d1=_regime_conf(d1_state),
        regime_conf_h4=_regime_conf(h4_state),
        direction=side, anchor_independent=False)
    if side == 0:
        return DeskEvaluation(None, anchor["reason"])
    direction = side
    frames = dict(_items15(frames)) \
        if _is_mapping15(frames) else {}

    if desk == "swing":
        return _evaluate_swing(situation, frames, direction, price,
                               spread, utc_hour, as_of)
    if desk == "intraday":
        return _evaluate_intraday(situation, direction, price,
                                  spread, as_of)
    return _evaluate_scalp(situation, direction, price, spread,
                           utc_hour, as_of)


def _h2_state(situation: dict | None, frames: dict,
              as_of: pd.Timestamp | None) -> tuple[dict | None, str]:
    """The swing desk's H2 state: the keeper's when it carries one,
    else derived from the H1 frame at evaluation time (fallback for
    callers without a stack — the live stack owns H2 since audit
    P4).  Neither is a guess — without either the desk cannot
    evaluate."""
    state = _tf_state(situation, "H2")
    if state is not None:
        return state, "keeper"
    if _has_twin(frames, ("H1",)):
        return None, "respelled H1 frame key — no H2 derivation"
    h1 = _dget(frames, "H1")
    if not isinstance(h1, pd.DataFrame) or len(h1) == 0:
        return None, ("no H2 state — H2 is not in the situation "
                      "and no H1 frame was passed to derive it from")
    derived = h2_frame_from_h1(h1, as_of=as_of)
    if len(derived) == 0:
        return None, "derived H2 frame is empty — no closed H2 bars"
    derived_state = build_tf_state("H2", derived, asof=as_of)
    if not _state_usable(derived_state, "H2"):
        return None, "derived H2 state is not ready"
    return derived_state, "derived"


def _evaluate_swing(situation, frames, direction, price, spread,
                    utc_hour, as_of) -> DeskEvaluation:
    h2_state, h2_note = _h2_state(situation, frames, as_of)
    if h2_state is None:
        return DeskEvaluation(None, f"swing desk: {h2_note}")
    h2_bias = _bias(h2_state)
    if h2_bias is None or h2_bias * direction < 0.15:
        return DeskEvaluation(
            None, f"swing desk: H2 bias {h2_bias} not with the "
                  f"anchor {direction:+d}")
    loc = _range_pos(h2_state, price)
    if loc is None:
        return DeskEvaluation(
            None, "swing desk: H2 range unmeasured — no range_pos, "
                  "the desk cannot tell if the price is extended")
    if direction > 0 and loc >= 0.8 or direction < 0 and loc <= 0.2:
        return DeskEvaluation(
            None, f"swing desk: range_pos {loc:.4g} — price extended "
                  "in the H2 range")
    h4_state = _tf_state(situation, "H4")
    # Friction gate like intraday/scalp: the swing desk ignored
    # spread entirely (spread=10000 planned identically).
    gate_atr = _atr(h2_state) or _atr(h4_state)
    if gate_atr is None:
        return DeskEvaluation(
            None, "swing desk: ATR unmeasured — spread gate "
                  "cannot be judged, no plan")
    if spread > 0.2 * gate_atr:
        return DeskEvaluation(
            None, f"swing desk: spread {spread:.4g} exceeds 0.2 x "
                  f"ATR ({0.2 * gate_atr:.4g})")
    geo = _DESK_GEOMETRY["swing"]
    sl = _stop_for(h4_state, direction, price,
                   geo["stop_min"], geo["stop_max"])
    if sl is None:
        return DeskEvaluation(
            None, "swing desk: stop too far — the H4 swing stop sits "
                  f"beyond {geo['stop_max']} ATR")
    return _build_plan(
        "swing", direction, price, sl, situation,
        f"D1+H4 anchor {direction:+d}, H2 bias {h2_bias:+d}, "
        "not extended",
        _dget(h2_state, "last_close") or as_of, as_of)


def _evaluate_intraday(situation, direction, price,
                       spread, as_of=None) -> DeskEvaluation:
    h1_state = _tf_state(situation, "H1")
    m15_state = _tf_state(situation, "M15")
    if h1_state is None or m15_state is None:
        return DeskEvaluation(
            None, "intraday desk: H1 or M15 state missing from the "
                  "situation")
    h1_bias = _bias(h1_state)
    if h1_bias is None or h1_bias * direction < 0.1:
        return DeskEvaluation(
            None, f"intraday desk: H1 bias {h1_bias} not with the "
                  f"anchor {direction:+d}")
    if not _breaks_in_dir(m15_state, direction):
        event = _sub(m15_state, "last_structure_event")
        return DeskEvaluation(
            None, "intraday desk: no M15 break in the anchor's "
                  "direction (last event: "
                  f"{_event_label(event)})")
    momentum = _momentum(m15_state)
    if momentum is None or momentum * direction <= 0:
        return DeskEvaluation(
            None, f"intraday desk: M15 momentum "
                  f"{momentum if momentum is None else format(momentum, '.4g')} not "
                  f"positive with the anchor {direction:+d}")
    loc = _range_pos(h1_state, price)
    if loc is None:
        return DeskEvaluation(
            None, "intraday desk: H1 range unmeasured — no range_pos")
    if direction > 0 and loc >= 0.85 or direction < 0 and loc <= 0.15:
        return DeskEvaluation(
            None, f"intraday desk: range_pos {loc:.4g} — price "
                  "extended in the H1 range")
    m15_atr = _atr(m15_state)
    if m15_atr is not None and spread > 0.2 * m15_atr:
        return DeskEvaluation(
            None, f"intraday desk: spread {spread:.4g} exceeds "
                  f"0.2 x M15 ATR ({0.2 * m15_atr:.4g})")
    geo = _DESK_GEOMETRY["intraday"]
    sl = _stop_for(m15_state, direction, price,
                   geo["stop_min"], geo["stop_max"])
    if sl is None:
        return DeskEvaluation(
            None, "intraday desk: stop too far — the M15 swing stop "
                  f"sits beyond {geo['stop_max']} ATR")
    event = _sub(m15_state, "last_structure_event")
    return _build_plan(
        "intraday", direction, price, sl, situation,
        f"anchor {direction:+d}, H1 bias {h1_bias:+d}, "
        f"M15 {_event_label(event).split()[0]}",
        _dget(m15_state, "last_close"), as_of)


def _evaluate_scalp(situation, direction, price, spread,
                    utc_hour, as_of=None) -> DeskEvaluation:
    lo, hi = _SCALP_SESSION_HOURS
    if type(utc_hour) is not int or not lo <= utc_hour < hi:
        return DeskEvaluation(
            None, f"scalp desk: outside its session — the scalp desk "
                  f"trades {lo:02d}–{hi:02d} UTC only")
    m5_state = _tf_state(situation, "M5")
    m1_state = _tf_state(situation, "M1")
    h1_state = _tf_state(situation, "H1")
    if m5_state is None or m1_state is None or h1_state is None:
        return DeskEvaluation(
            None, "scalp desk: M5, M1 or H1 state missing from the "
                  "situation")
    if not _breaks_in_dir(m5_state, direction):
        event = _sub(m5_state, "last_structure_event")
        return DeskEvaluation(
            None, "scalp desk: no M5 break in the anchor's direction "
                  f"(last event: {_event_label(event)})")
    m5_bias = _bias(m5_state)
    if m5_bias is None or m5_bias * direction < 0.1:
        return DeskEvaluation(
            None, f"scalp desk: M5 bias {m5_bias} not with the "
                  f"anchor {direction:+d}")
    m1_bias = _bias(m1_state)
    if m1_bias is None or m1_bias * direction <= 0:
        return DeskEvaluation(
            None, f"scalp desk: M1 bias {m1_bias} not with the "
                  f"anchor {direction:+d}")
    h1_bias = _bias(h1_state)
    if h1_bias is None or h1_bias * direction < 0.05:
        return DeskEvaluation(
            None, f"scalp desk: H1 bias {h1_bias} not with the "
                  f"anchor {direction:+d}")
    m5_atr = _atr(m5_state)
    if m5_atr is not None and spread > 0.2 * m5_atr:
        return DeskEvaluation(
            None, f"scalp desk: spread {spread:.4g} exceeds 0.2 "
                  f"x M5 ATR ({0.2 * m5_atr:.4g})")
    geo = _DESK_GEOMETRY["scalp"]
    sl = _stop_for(m5_state, direction, price,
                   geo["stop_min"], geo["stop_max"])
    if sl is None:
        return DeskEvaluation(
            None, "scalp desk: stop too far — the M5 swing stop sits "
                  f"beyond {geo['stop_max']} ATR")
    event = _sub(m5_state, "last_structure_event")
    return _build_plan(
        "scalp", direction, price, sl, situation,
        f"anchor {direction:+d}, H1 {h1_bias:+d}, "
        f"M5 {_event_label(event).split()[0]}, M1 {m1_bias:+d}",
        _dget(m5_state, "last_close"), as_of)


# ------------------------------------------------------------ trader shapes
def manage_positions(positions, *, anchor_side, now,
                     scalp_cap_minutes: float = 15.0) -> list[dict]:
    """The per-tick manage pass for desk positions (Rust trader
    manage): the time stop first — a position held past its
    (effective) max hold closes — then the anchor-flip close for
    swing + intraday only (the scalp desk never flip-closes).
    Break-even rides the existing profit_lock, not a per-position
    rule here.  Returns ``[{ticket, desk, reason}]`` for the
    positions to close; anything else rides."""
    _restore15 = globals().get("_restore_desks15")
    if _restore15 is not None:
        _restore15()
    actions = []
    anchor = _fin(anchor_side)
    anchor_side = int(anchor) if anchor in (1.0, -1.0) else 0
    now_f = _fin(now)
    if now_f is None or not 0 <= now_f <= 253402300799:
        return []  # unreadable clock: no fabricated closes
    seen_tickets: set = set()
    if isinstance(positions, list):
        rows = [list.__getitem__(positions, i)
                for i in range(list.__len__(positions))]
    elif isinstance(positions, tuple):
        rows = [tuple.__getitem__(positions, i)
                for i in range(tuple.__len__(positions))]
    elif type(positions).__name__ == "deque":
        import collections as _coll15
        rows = list(_coll15.deque.__iter__(positions))
    elif _is_mapping15(positions):
        rows = [v for _k, v in _items15(positions)]
    elif isinstance(positions, (set, frozenset)):
        rows = list(positions)
    else:
        rows = []
    for pos in rows:
        if not _is_mapping15(pos) or _has_twin(pos, (
                "ticket", "desk", "dir", "opened")) \
                or _scan15(pos, _restore=_restore15):
            continue
        desk = _dget(pos, "desk")
        desk = str.__str__(desk) if isinstance(desk, str) else desk
        direction = _fin(_dget(pos, "dir"))
        opened = _fin(_dget(pos, "opened"))
        # Canonical ticket: a positive bounded int, or its
        # digit-string form ("1" / " 001 " IS ticket 1) — the
        # same position in two shapes never double-closes,
        # and junk tickets (float/bool/negative/huge) are
        # corrupt rows.  Epoch bounds on opened/now alike.
        raw_ticket = _dget(pos, "ticket")
        if isinstance(raw_ticket, str):
            _t = str.__str__(raw_ticket).strip()
            # ASCII digits only: "²".isdigit() is True and
            # int("²") raised into the manage pass (web5c);
            # non-ASCII digit spellings are not ticket ids.
            ticket = int(_t) if _t.isascii() and _t.isdigit() \
                and len(_t) <= 18 else None
        elif type(raw_ticket) is int:
            ticket = raw_ticket
        else:
            ticket = None
        if not isinstance(desk, str) \
                or desk not in _DESK_MAX_HOLD_SECS \
                or direction not in (1.0, -1.0) \
                or opened is None \
                or not 0 <= opened <= 253402300799 \
                or ticket is None or not 0 < ticket <= 10 ** 18 \
                or ticket in seen_tickets:
            continue  # corrupt row: never fabricate a close
        seen_tickets.add(ticket)
        direction = int(direction)
        held = now_f - opened
        if held < 0:
            continue  # opened in the future: not ours to close
        if held >= effective_max_hold_secs(
                desk, scalp_cap_minutes=scalp_cap_minutes):
            actions.append({"ticket": ticket, "desk": desk,
                            "reason": "desk_time_stop"})
        elif (anchor_side in (1, -1) and anchor_side == -direction
                and desk in ("swing", "intraday")):
            actions.append({"ticket": ticket, "desk": desk,
                            "reason": "desk_anchor_flip"})
    return actions


# --- Round15 vocab freeze (web15c): a callback/generator
# rebinding guard code or vocab mid-scan cannot blind the
# dissent it then yields.
def _make_desks_restore15():
    _names = ("_NATO15", "_BRAILLE15", "_PHRASES15",
              "_FORGED15_PRE", "_FORGED15_SUF",
              "_readings15", "_text15", "_text15_inner",
              "_CACHE15", "_items15",
              "_scan15", "_dget", "_has_twin",
              "_wrapper_dissent", "evaluate_desk",
              "manage_positions")
    _frozen = {name: globals()[name] for name in _names
               if name in globals()}
    _funcs = {
        name: (value, value.__code__, value.__defaults__,
               value.__kwdefaults__)
        for name, value in _frozen.items()
        if callable(value) and hasattr(value, "__code__")}

    def _restore():
        _g = globals()
        _g["_restore_desks15"] = _restore
        for name, (func, code, defs, kw) in _funcs.items():
            if _g.get(name) is not func:
                _g[name] = func
            if func.__code__ is not code:
                func.__code__ = code
            if func.__defaults__ != defs:
                func.__defaults__ = defs
            if func.__kwdefaults__ != kw:
                func.__kwdefaults__ = kw
        for name, value in _frozen.items():
            _g[name] = value
        _frozen["_CACHE15"].clear()

    return _restore


_restore_desks15 = _make_desks_restore15()
