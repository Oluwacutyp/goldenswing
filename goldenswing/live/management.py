"""Differentiated management: clean vs late confirm get
DIFFERENT rules, not the same rules for less conviction.

Clean first-bar institutional confirm (1.0x size, full
conviction):
- Risk = full risk, SL = sweep extreme - buffer.
- TP1 = +1R, 50% partial, move SL to breakeven on remaining.
- TP2 = +2R, 25% partial, trail SL behind structure (last
  opposing swing / FVG).
- TP3 = +3R, 25% runner, trail behind structure, let run to
  the HTF opposite zone / liquidity pool, time stop 12 H1.
- Management: breakeven at +1R, trailing after +2R, runner
  allowed.  Scaling in on a retest at 0.5x is allowed.

Late second-bar confirm (0.5x size, less conviction, high
volatility):
- Risk = 0.5x normal risk (size halved, SL same distance,
  so $ risk halved, R in $ is half).  Log "late confirm,
  0.5x size, $ risk halved".
- TP1 = +0.75R (earlier, not +1R), 50% partial, move SL to
  breakeven IMMEDIATELY on remaining (not waiting for +1R —
  high vol = protect fast).
- TP2 = +1.5R (not +2R), 30% partial, trail SL behind M5
  structure (tighter, not H1), not H1 structure.
- TP3 = +2R (not +3R), 20% runner OR exit all at +2R if
  high-vol persists (ATR still > 1.5x average).  NO 3R
  runner on late confirm, max +2R, log "late confirm, no
  3R runner, max +2R, high vol".
- Time stop: 6 H1 bars (not 12).  High vol = faster
  invalidation; if not at TP1 in 6 H1 bars, exit, log
  "late confirm, time stop 6 H1, exit".
- Trailing: tighter, trail behind the M5 opposing swing /
  M5 FVG, not H1, step = 0.25 ATR (not 0.5 ATR).
- Invalidation: stricter — if price closes back through
  the CHoCH extreme + mitigates the FVG, exit FULL
  immediately (not partial), log "late confirm,
  invalidation, full exit".
- Scaling IN: NO scaling in / adding on late confirm
  (clean confirm can scale in on retest at 0.5x, late
  confirm never adds, one entry only).
- If TP1 is hit, breakeven, then price returns to
  breakeven, exit with small profit (50% at +0.75R), not
  loss.  Clean confirm runner can give back to breakeven
  on the 25% runner; late confirm cannot afford that,
  tighter.

UPGRADE: if a late-confirm position moves to +1R quickly
(within 2 M15 bars, strong momentum after late confirm),
UPGRADE — log "late confirm, momentum strong, upgrading
to clean management", TP2/TP3 extend to +2R/+3R, runner
allowed, size stays 0.5x (never add), TPs extend.
Upgrade only if +1R in <= 2 M15 bars + volume >= 1.5x,
else stay conservative.
"""

from __future__ import annotations

import base64
import math
import re
from collections import ChainMap, deque
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

UPGRADE_MIN_R = 1.0
UPGRADE_MAX_BARS_M15 = 2
UPGRADE_VOLUME_MIN = 1.5


def _fin(value) -> float | None:
    """Finite float or None — bool/str/bytes/NaN/inf are absent,
    never coerced into geometry (book4b audit: float(True) built
    a ladder off entry 1.0, float("100") off a corrupt shape).
    Order15b: judged on the STORED value — a float subclass
    claiming 2000 while storing 100 built a ladder on fiction;
    exact Decimal/Fraction hairs stand."""
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if type(value) is Decimal:
        return float(value) if value.is_finite() else None
    if type(value) is Fraction:
        out = Fraction.__float__(value)
        return out if math.isfinite(out) else None
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        out = float.__float__(value)
    elif isinstance(value, int):
        try:
            out = float(int.__int__(value))
        except OverflowError:
            return None
    else:
        return None
    return out if math.isfinite(out) else None


#: Executor price envelope (geo4b): a 1e307/1e-300 price
#: universe built a full TP ladder on ratio arithmetic alone.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7


def _pos(value) -> float | None:
    out = _fin(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _risk_ok(entry, stop, direction) -> float | None:
    """Signed risk distance when geometry is measurable
    (geo4b): adverse side, above the relative epsilon floor
    (1e-5 of entry), within magnitude (<= entry)."""
    if None in (entry, stop, direction):
        return None
    r = (entry - stop) * direction
    return r if entry * 1e-5 < r <= entry else None


def _direction(value) -> int | None:
    # Stored int only (order15b): a lying-__eq__ subclass
    # storing 2 equalled +1 and rode into arithmetic as 2.
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    stored = int.__int__(value)
    return stored if stored in (1, -1) else None


def _integral(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    out = _fin(value)
    if out is None or out != int(out) or abs(out) > 2**53:
        return None
    return int(out)


# Round15 dress (order15b): chunked encoded (_ . / : ; |),
# NATO alfa/whisky and braille respellings, and forged
# authority prefixes (official_/verified_/genuine_/actual_)
# dressed dissent past the exact stop/TP/volume claim — a
# plan banked beside a second truth.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q", "romeo": "r",
    "sierra": "s", "tango": "t", "uniform": "u",
    "victor": "v", "whiskey": "w", "whisky": "w",
    "xray": "x", "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "\u2801\u2803\u2809\u2819\u2811\u280b\u281b\u2813"
    "\u280a\u281a\u2805\u2807\u280d\u281d\u2815\u280f"
    "\u281f\u2817\u280e\u281e\u2825\u2827\u283a\u282d"
    "\u283d\u2835\u2800",
    "abcdefghijklmnopqrstuvwxyz "))
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic"))
_NATO_SEQ15 = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(_NATO15, key=len,
                                     reverse=True))
    + r")(?:[^A-Za-z]+(?:"
    + "|".join(sorted(_NATO15, key=len, reverse=True))
    + r")){1,}\b")
_CHUNK_SEQ15 = re.compile(
    r"[A-Za-z0-9+/=]{2,}(?:[ _.\-/:;|][A-Za-z0-9+/=]{2,})+")
_PHRASE15 = (
    "still open", "not protected", "unprotected",
    "not filled", "unfilled", "not adopted", "unadopted",
    "not connected", "disconnected", "not healthy",
    "needs review", "review required", "do not trade",
    "not authorized", "not authorised", "not approved",
    "not cleared", "unresolved", "broker rejected")
_SECRET15_RE = re.compile(
    r"(?i)\b(?:official_|verified_|genuine_|actual_)?"
    r"(?:pass|pwd)(?:\s*[:=]\s*|\s+is\s+|\s+)"
    r"(?!(?:rate|index|changed)\b)\S{4,}")
_HONEST15 = frozenset((
    "pin_bar", "token_count", "fencing_token", "sweep_index",
    "planned_targets", "pass_rate", "pwd_index",
    "pwd_changed_at", "session_label"))


def _nato_glued15(word):
    low = word.casefold()
    if len(low) < 9 or not low.isalpha():
        return None
    states = {0: ""}
    for pos in range(len(low)):
        letters = states.get(pos)
        if letters is None:
            continue
        for name, letter in _NATO15.items():
            if low.startswith(name, pos):
                states[pos + len(name)] = letters + letter
    joined = states.get(len(low))
    return joined if joined and len(joined) >= 3 else None


def _chunk_decoded15(seq):
    joined = "".join(c for c in seq if c not in " _.-/:;|")
    if not 4 <= len(joined) <= 512:
        return None
    body = joined.rstrip("=")
    for decoder, encoder, pad, pattern in (
            (base64.b64decode, base64.b64encode, 4,
             r"[A-Za-z0-9+/]+"),
            (base64.b32decode, base64.b32encode, 8,
             r"[A-Z2-7]+")):
        cand = body.upper() if pad == 8 else body
        if len(cand) < 4 or not re.fullmatch(pattern, cand):
            continue
        try:
            raw = decoder(cand + "=" * (-len(cand) % pad))
            dec = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not encoded
            continue
        if encoder(raw).decode().rstrip("=") == cand \
                and dec.isprintable() and re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", dec):
            return dec
    if len(joined) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", joined):
        try:
            dec = bytes.fromhex(joined).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            return None
        if dec.isprintable() and re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", dec):
            return dec
    return None


def _readings15(text):
    """Braille / NATO / chunked-encoded readings (order15b),
    whole-text and substituted back into the phrase."""
    if not isinstance(text, str):
        return []
    text = str.__str__(text)
    if len(text) > 4096:
        return []
    out = []
    if any(c in _BRAILLE15 for c in text):
        out.append("".join(_BRAILLE15.get(c, c) for c in text))
    for match in _NATO_SEQ15.finditer(text):
        tokens = [t for t in re.split(
            r"[^A-Za-z]+", match.group(0)) if t]
        reading = "".join(
            _NATO15[t.casefold()] for t in tokens)
        out.append(text[:match.start()] + reading
                   + text[match.end():])
        out.append(reading)
    glued = _nato_glued15(text.strip())
    if glued:
        out.append(glued)
    plain = _chunk_decoded15(text.strip())
    if plain and plain != text.strip():
        out.append(plain)
    for match in _CHUNK_SEQ15.finditer(text):
        tokens = list(re.finditer(
            r"[A-Za-z0-9+/=]{2,}", match.group(0)))
        for i in range(len(tokens)):
            start = match.start() + tokens[i].start()
            dec = _chunk_decoded15(text[start:match.end()])
            if dec:
                out.append(text[:start] + dec
                           + text[match.end():])
                out.append(dec)
                break
    return out


def _parts15(key):
    if not isinstance(key, str):
        return []
    text = str.__str__(key)
    readings = [*_readings15(text), text]
    try:
        from .mt5_config import _variant_strings14
        readings.extend(_variant_strings14(text))
    except Exception:  # noqa: BLE001,S110 - dress only tightens
        pass
    best = []
    for reading in readings:
        humps = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])|"
            r"(?<=[A-Z])(?=[A-Z][a-z])", "_", reading)
        parts = [part.rstrip("0123456789") for part in
                 re.split(r"[^a-z0-9]+", humps.casefold())
                 if part]
        while parts and parts[0] in _AUTHORITY15:
            parts = parts[1:]
        while parts and parts[-1] in _AUTHORITY15:
            parts = parts[:-1]
        if parts and (not best or len(parts) < len(best)):
            best = parts
    return best


def _phrase15(value) -> bool:
    if not isinstance(value, str):
        return False
    text = str.__str__(value)
    if _SECRET15_RE.search(text):
        return True
    for reading in [text, *_readings15(text)]:
        low = " " + re.sub(
            r"[^a-z]+", " ", reading.casefold()) + " "
        if any(f" {phrase} " in low for phrase in _PHRASE15):
            return True
        squashed = low.replace(" ", "")
        if any(phrase.replace(" ", "") == squashed
               for phrase in _PHRASE15):
            return True
    return False


def _stored_items15(value):
    """(kind, items) stored container read (order15b):
    deque/mappingproxy/ChainMap/nested wrappers carry the
    same dissent a dict/list does; an iterator cannot be
    inspected without consuming it, so it is unreadable."""
    if isinstance(value, dict):
        if dict.__len__(value) > 256:
            return ("unreadable", None)
        return ("map", list(dict.items(value)))
    if type(value) is MappingProxyType:
        if len(value) > 256:
            return ("unreadable", None)
        return ("map", list(MappingProxyType.items(value)))
    if isinstance(value, ChainMap):
        items = []
        for layer in value.maps:
            kind, layer_items = _stored_items15(layer)
            if kind != "map":
                return ("unreadable", None)
            items.extend(layer_items)
        return ("map", items) if len(items) <= 256 \
            else ("unreadable", None)
    if isinstance(value, (list, tuple, set, frozenset, deque)):
        cls = type(value)
        try:
            size = cls.__len__(value)
        except Exception:  # noqa: BLE001
            return ("unreadable", None)
        if size > 256:
            return ("unreadable", None)
        if isinstance(value, list):
            return ("seq", list(list.__iter__(value)))
        if isinstance(value, tuple):
            return ("seq", list(tuple.__iter__(value)))
        if isinstance(value, deque):
            return ("seq", list(deque.__iter__(value)))
        base = frozenset if isinstance(value, frozenset) else set
        return ("seq", list(base.__iter__(value)))
    data = getattr(value, "data", None)
    if isinstance(data, dict) and not isinstance(
            value, (str, bytes)):
        return ("map", list(dict.items(data)))
    if hasattr(value, "__next__"):
        return ("unreadable", None)
    if hasattr(value, "__iter__") and not isinstance(
            value, (str, bytes, bytearray)):
        return ("unreadable", None)
    return (None, None)



_EXACT_PLAN15 = frozenset((
    "confirm_kind", "size_mult", "tp1_r", "tp1_pct",
    "tp2_r", "tp2_pct", "tp3_r", "tp3_pct", "tp1", "tp2",
    "tp3", "breakeven_at_r", "trail_tf", "trail_step_atr",
    "time_stop_h1", "allow_scale_in", "allow_runner",
    "max_r", "tp3_exit_all_if_high_vol", "invalidation",
    "upgraded", "log", "be_mode", "be_backstop_r",
    "trail_cap_price", "session_label", "pin_bar",
    "sweep_index", "planned_targets", "pass_rate",
    "pwd_index", "pwd_changed_at", "token_count",
    "fencing_token"))
_FLAG_STEMS15 = frozenset((
    "demo", "connected", "healthy", "ok", "filled",
    "protected", "adopted", "live", "halted", "vetoed",
    "eligible", "approved", "authorized", "authorised",
    "cleared", "verdict", "outcome", "decision"))
_LEG_STEMS15 = {
    "tp1": "tp1", "tp2": "tp2", "tp3": "tp3", "tp": "tp1",
    "target": "tp1", "takeprofit": "tp1",
    "breakevenatr": "breakeven_at_r",
    "trailstepatr": "trail_step_atr",
    "timestoph1": "time_stop_h1", "maxr": "max_r",
    "stoploss": "stop", "stop": "stop", "sl": "stop"}


def _plan_snapshot15(plan):
    """Stored plan items as a plain dict (order15b):
    dict/mappingproxy/ChainMap read stored, so a lying
    get()/descriptor or a callback mutating the plan
    mid-check cannot flip the decision.  None = unreadable."""
    kind, items = _stored_items15(plan)
    if kind != "map":
        return None
    snap = {}
    for key, value in items:
        if isinstance(key, str):
            snap.setdefault(str.__str__(key), value)
        else:
            snap[key] = value
    return snap


def _flag_dissent15(value) -> bool:
    if value is True:
        return False
    if isinstance(value, str):
        return str.__str__(value).strip().casefold() not in (
            "true", "yes", "demo", "connected", "healthy",
            "ok", "filled", "protected", "adopted")
    return True


def _value_dissent15(value, exact, _depth=0) -> bool:
    if _depth > 6:
        return True
    if isinstance(value, str):
        return _phrase15(value)
    kind, items = _stored_items15(value)
    if kind == "unreadable":
        return True
    if kind == "map":
        return any(_key_dissent15(k, v, exact, _depth + 1)
                   for k, v in items)
    if kind == "seq":
        return any(_value_dissent15(v, exact, _depth + 1)
                   for v in items)
    return False


def _key_dissent15(key, value, exact, _depth=0) -> bool:
    if isinstance(key, str) and str.__str__(key) in _HONEST15:
        return False
    parts = _parts15(key)
    joined = "".join(parts)
    leg_name = _LEG_STEMS15.get(joined)
    if leg_name is not None:
        leg, exact_leg = _fin(value), _fin(exact.get(leg_name))
        return leg is None or exact_leg is None \
            or leg != exact_leg
    if set(parts) & _FLAG_STEMS15 or joined in _FLAG_STEMS15:
        return _flag_dissent15(value)
    return _value_dissent15(value, exact, _depth)


def _plan_dissent15(snap) -> bool:
    if snap is None:
        return True
    for key, value in snap.items():
        if isinstance(key, str) and str.__str__(key) \
                in _EXACT_PLAN15:
            continue
        if _key_dissent15(key, value, snap):
            return True
    return False


def _redact15(value, _depth=0):
    if isinstance(value, str) and _SECRET15_RE.search(
            str.__str__(value)):
        return "[redacted]"
    if _depth > 4:
        return value
    kind, items = _stored_items15(value)
    if kind == "map":
        return {k: _redact15(v, _depth + 1) for k, v in items}
    if kind == "seq":
        return [_redact15(v, _depth + 1) for v in items]
    return value


@dataclass
class ManagementPlan:
    """Management targets for one filled setup."""

    confirm_kind: str = "clean"  # clean | late
    size_mult: float = 1.0
    tp1_r: float = 1.0
    tp1_pct: float = 0.50
    tp2_r: float = 2.0
    tp2_pct: float = 0.25
    tp3_r: float = 3.0
    tp3_pct: float = 0.20
    tp1: float | None = None
    tp2: float | None = None
    tp3: float | None = None
    breakeven_at_r: float = 1.0
    trail_tf: str = "H1"
    trail_step_atr: float = 0.5
    time_stop_h1: int = 12
    allow_scale_in: bool = True
    allow_runner: bool = True
    max_r: float = 3.0
    tp3_exit_all_if_high_vol: bool = False
    invalidation: str = "standard"
    upgraded: bool = False
    log: str = ""
    # P3 (S9/F13): HOW breakeven is earned.  "earned" = a funding/
    # structure event or TP1 banking arms it; the price touch is
    # demoted to a backstop at be_backstop_r.  "touch" = the
    # legacy pure price-touch rule — plan_management selects it
    # for the LATE profile only (its entries are already late;
    # for them the touch IS the discipline, per S9).
    be_mode: str = "earned"
    be_backstop_r: float = 2.0


def plan_management(*, direction: int, entry_price: float,
                    stop: float, late_confirm: bool = False,
                    high_vol: bool = False) -> ManagementPlan:
    """Build the management plan for a filled setup.

    ``direction`` +1 / -1, ``entry_price`` / ``stop`` from
    the entry plan.  ``late_confirm`` selects the 0.5x
    conservative ladder; ``high_vol`` marks the TP3
    exit-all condition on a late confirm.
    """
    plan = ManagementPlan()
    d = _direction(direction)
    entry_price, stop = _pos(entry_price), _pos(stop)
    # Signed risk: abs() built a full ladder off a wrong-side
    # stop (long stop above entry) as if it were protection.
    r = _risk_ok(entry_price, stop, d)
    if r is None:
        plan.log = "management plan invalid: bad entry/stop"
        return plan
    direction = d
    if late_confirm is True:
        plan.confirm_kind = "late"
        plan.size_mult = 0.5
        plan.tp1_r, plan.tp1_pct = 0.75, 0.50
        plan.tp2_r, plan.tp2_pct = 1.5, 0.30
        plan.tp3_r, plan.tp3_pct = 2.0, 0.20
        plan.breakeven_at_r = 0.0  # breakeven IMMEDIATELY
        plan.trail_tf = "M5"
        plan.trail_step_atr = 0.25
        plan.time_stop_h1 = 6
        plan.allow_scale_in = False
        plan.allow_runner = False
        plan.max_r = 2.0
        plan.tp3_exit_all_if_high_vol = high_vol is True
        plan.invalidation = "full_exit"
        plan.be_mode = "touch"      # S9: late profile keeps the
        plan.be_backstop_r = 0.0    # touch (breakeven immediate)
        plan.log = ("late confirm, 0.5x size, $ risk halved — "
                    "TP1 +0.75R / TP2 +1.5R / TP3 +2R, "
                    "breakeven immediate, M5 trail, time stop "
                    "6 H1, no 3R runner, no scaling in")
    else:
        plan.confirm_kind = "clean"
        plan.size_mult = 1.0
        plan.tp1_r, plan.tp1_pct = 1.0, 0.50
        plan.tp2_r, plan.tp2_pct = 2.0, 0.25
        plan.tp3_r, plan.tp3_pct = 3.0, 0.25
        plan.breakeven_at_r = 1.0
        plan.trail_tf = "H1"
        plan.trail_step_atr = 0.5
        plan.time_stop_h1 = 12
        plan.allow_scale_in = True
        plan.allow_runner = True
        plan.max_r = 3.0
        plan.tp3_exit_all_if_high_vol = False
        plan.invalidation = "standard"
        plan.log = ("clean confirm, 1.0x size — TP1 +1R / "
                    "TP2 +2R / TP3 +3R, breakeven at +1R, H1 "
                    "trail, time stop 12 H1, runner allowed")
    tps = [entry_price + direction * r * mult
           for mult in (plan.tp1_r, plan.tp2_r, plan.tp3_r)]
    if not all(_pos(tp) is not None for tp in tps):
        plan.log = "management plan invalid: bad entry/stop"
        return plan
    plan.tp1, plan.tp2, plan.tp3 = tps
    return plan


def check_upgrade(*, bars_since_entry_m15: int, current_r: float,
                  volume_ratio: float | None) -> bool:
    """Upgrade gate: +1R within <= 2 M15 bars + volume >= 1.5x.
    No volume data -> no upgrade (never assume momentum)."""
    bars = _integral(bars_since_entry_m15)
    r, vol = _fin(current_r), _fin(volume_ratio)
    # NaN current_r slipped `r < 1.0`; inf volume / negative bars
    # upgraded on corrupt reads.
    if bars is None or bars < 0 or bars > UPGRADE_MAX_BARS_M15:
        return False
    if r is None or r < UPGRADE_MIN_R:
        return False
    return vol is not None and vol >= UPGRADE_VOLUME_MIN


def upgrade_plan(plan: ManagementPlan, *, entry_price: float,
                 stop: float, direction: int) -> ManagementPlan:
    """Upgrade a late plan to clean TPs: TP2/TP3 extend to
    +2R/+3R, runner allowed.  Size stays 0.5x (never add),
    time stop stays 6 H1, trailing stays M5 — only the TP
    ladder and the runner change."""
    if not isinstance(plan, ManagementPlan):
        return plan
    # Order15b: forged/encoded extra-attr dissent, or a
    # descriptor flipping confirm_kind/upgraded between
    # reads, never extends the ladder.
    _kind1, _up1 = plan.confirm_kind, plan.upgraded
    if plan.confirm_kind != _kind1 or plan.upgraded != _up1:
        return plan
    _exact15 = {"tp1": plan.tp1, "tp2": plan.tp2,
                "tp3": plan.tp3, "stop": stop}
    try:
        _stored15 = vars(plan)
    except Exception:  # noqa: BLE001
        _stored15 = {}
    if isinstance(_stored15, dict) and any(
            _key_dissent15(k, v, _exact15)
            for k, v in list(dict.items(_stored15))[:256]
            if not (isinstance(k, str)
                    and str.__str__(k) in _EXACT_PLAN15)):
        return plan
    if plan.confirm_kind != "late" or plan.upgraded:
        return plan
    d = _direction(direction)
    entry_price, stop = _pos(entry_price), _pos(stop)
    r = _risk_ok(entry_price, stop, d)
    if r is None:
        return plan
    tp2 = entry_price + d * r * 2.0
    tp3 = entry_price + d * r * 3.0
    if _pos(tp2) is None or _pos(tp3) is None:
        return plan
    plan.tp2_r, plan.tp3_r = 2.0, 3.0
    plan.max_r = 3.0
    plan.allow_runner = True
    plan.upgraded = True
    plan.tp2, plan.tp3 = tp2, tp3
    plan.log = ("late confirm, momentum strong, upgrading to "
                "clean management — TP2 +2R / TP3 +3R, runner "
                "allowed, size stays 0.5x")
    return plan


# ------------------------------------------------- STATE 6 RUNTIME
# The plan above is the ladder.  These pure functions are the
# per-tick / per-bar-close decisions the runner applies to a
# filled position: breakeven, partials, trailing, time-stop,
# invalidation, upgrade.  They never move the SL against the
# trade, never widen it, and never recalculate it from a new
# ATR — the SL locked at fill only moves in favour (breakeven
# / trailing) or exits (time-stop / invalidation).

# ATR HIGH threshold (live/atr_regime.py: HIGH is ratio > 1.5).
HIGH_ATR_RATIO = 1.5
# ATR HIGH early breakeven: +0.5R, not waiting for +1R.
EARLY_BREAKEVEN_R = 0.5


@dataclass
class ManagementAction:
    """One evaluation of STATE 6 for a filled position."""

    breakeven: bool = False
    partials: list = field(default_factory=list)  # newly hit TPs
    new_sl: float | None = None  # in-favour SL move, else None
    exit: str | None = None  # None | "time_stop" | "invalidation"
    upgraded: bool = False
    plan: dict = field(default_factory=dict)  # updated plan copy
    remaining_pct: float = 1.0
    log: list = field(default_factory=list)
    # MarketSituation Pass 6 (SPEC §7.2): the structural
    # verdicts, computed only when the caller supplies the
    # position's ManagementProfile (+ the situation's TFState
    # for its management TF).  All False / empty when not
    # supplied — the pre-Pass-6 evaluation is unchanged.
    stall: bool = False
    validity_expired: bool = False
    structure_break: bool = False
    preserve: bool = False
    verdict_facts: list = field(default_factory=list)


def breakeven_threshold_r(plan: dict, atr_ratio: float) -> float:
    """Effective breakeven trigger: the plan's own threshold,
    pulled early to +0.5R when ATR is HIGH (ratio > 1.5).
    Late plans already carry 0.0 (breakeven immediately)."""
    snap = _plan_snapshot15(plan)
    if snap is None or _plan_dissent15(snap):
        return float("inf")
    base = _fin(snap.get("breakeven_at_r", 1.0))
    if base is None or base < 0:
        # Corrupt threshold: breakeven never arms off a plan
        # nobody can read (missing key keeps the standing 1.0).
        return float("inf")
    ratio = _fin(atr_ratio)
    if ratio is not None and ratio > HIGH_ATR_RATIO:
        return min(base, EARLY_BREAKEVEN_R)
    return base


def should_breakeven(plan: dict, current_r: float,
                     atr_ratio: float = 1.0) -> bool:
    """Breakeven due when current R reaches the effective
    threshold.  Late confirm: threshold 0.0, due at fill."""
    r = _fin(current_r)
    return r is not None and r >= breakeven_threshold_r(plan,
                                                        atr_ratio)


def partials_hit(plan: dict, current_r: float) -> list:
    """TPs reached at current R.  TP3 None (opposing GREEN,
    exit all at TP2) is skipped — never a phantom TP."""
    r = _fin(current_r)
    snap = _plan_snapshot15(plan)
    if r is None or snap is None or _plan_dissent15(snap):
        return []
    hit = []
    for key in ("tp1", "tp2", "tp3"):
        # A TP needs an honest price AND an explicit positive R
        # rung: a missing tp_r defaulted to 0 and banked at once.
        if _pos(snap.get(key)) is None:
            continue
        rung = _fin(snap.get(f"{key}_r"))
        if rung is not None and rung > 0 and r >= rung:
            hit.append(key)
    return hit


def remaining_after_partials(plan: dict, taken: list) -> float:
    """Position fraction left after the taken TPs (0.0 when
    TP2 was exit-all: its pct already includes the runner)."""
    snap = _plan_snapshot15(plan)
    if snap is None or _plan_dissent15(snap):
        return 1.0
    # Stored taken-book (order15b): deque/set/mappingproxy/
    # ChainMap keys are the same record a list is; an
    # unreadable book assumes nothing banked.
    _kind15, _items15 = _stored_items15(taken)
    if _kind15 == "map":
        taken = [k for k, _v in _items15]
    elif _kind15 == "seq":
        taken = _items15
    else:
        return 1.0
    left = 1.0
    seen = set()
    for key in taken:
        # Duplicate partial records (geo4b): ["tp1", "tp1"]
        # double-counted the banked fraction to zero remaining.
        if isinstance(key, str):
            if key in seen:
                continue
            seen.add(key)
        pct = _fin(snap.get(f"{key}_pct")) \
            if isinstance(key, str) else None
        if pct is not None and 0.0 < pct <= 1.0:
            left -= pct
    return min(1.0, max(0.0, left))


def compute_trailing_stop(*, direction: int, current_sl: float,
                          structure_level: float, atr: float,
                          trail_step_atr: float,
                          trail_cap_price: float | None = None
                          ) -> float | None:
    """Trailing SL behind structure, never against the trade.

    Long: candidate = structure low - step*ATR; the new SL is
    max(current, candidate), capped at trail_cap_price
    (opposing zone - 0.25 ATR: trail up to just below the
    barrier, never through it).  Short mirrored.  A cap
    that would move the SL against the trade is ignored."""
    d = _direction(direction)
    cur = _pos(current_sl)
    if cur is None:
        return None  # no honest stop on record to tighten
    structure, step = _pos(structure_level), _fin(trail_step_atr)
    atr_f = _pos(atr)
    if d is None or structure is None or atr_f is None \
            or step is None or not 0 <= step <= 3.0:
        return cur
    # Negative step put the stop beyond structure (long 120
    # behind a 110 swing): an instant stop-out, not a trail.
    candidate = _pos(structure - d * step * atr_f)
    if candidate is None:
        return cur
    cap = _pos(trail_cap_price)
    if trail_cap_price is not None and cap is None:
        return cur  # unreadable barrier: never trail through it
    if d > 0:
        new_sl = max(cur, candidate)
        if cap is not None and cap >= cur:
            new_sl = min(new_sl, cap)
    else:
        new_sl = min(cur, candidate)
        if cap is not None and cap <= cur:
            new_sl = max(new_sl, cap)
    return new_sl


def check_time_stop(elapsed_h1: int, time_stop_h1: int) -> bool:
    """Time-stop due when elapsed H1 bars reach the plan's
    time-stop (tier-scaled, ATR-scaled at fill)."""
    elapsed, limit = _integral(elapsed_h1), _integral(time_stop_h1)
    # A 0/negative limit time-stopped a position at entry.
    return elapsed is not None and limit is not None \
        and limit >= 1 and elapsed >= limit


def check_invalidation(*, through_choch: bool,
                       fvg_mitigated: bool) -> tuple[bool, str]:
    """Invalidation needs BOTH: close back through the CHoCH
    extreme AND the confirm FVG mitigated.  One alone is
    noise, not invalidation.  When it fires, the exit is
    the FULL remaining position (late confirm is stricter
    about the exit, not about the trigger)."""
    if through_choch is True and fvg_mitigated is True:
        return True, ("close back through CHoCH extreme + "
                       "confirm FVG mitigated")
    return False, ""


def evaluate_management(*, plan: dict, direction: int,
                        entry_price: float, stop: float,
                        current_price: float, elapsed_h1: int,
                        atr: float, atr_ratio: float = 1.0,
                        choch_extreme: float | None = None,
                        fvg_mitigated: bool = False,
                        bars_since_entry_m15: int | None = None,
                        volume_ratio: float | None = None,
                        structure_level: float | None = None,
                        already_taken: tuple = (),
                        current_sl: float | None = None,
                        profile=None, tf_state: dict | None = None,
                        best_r: float | None = None,
                        elapsed_mgmt_bars: int | None = None
                        ) -> ManagementAction:
    """STATE 6, one evaluation.  Pure: never mutates the
    input plan, never touches the broker.

    Precedence: invalidation > time-stop > breakeven /
    partials / trailing / upgrade.  The returned plan is a
    copy with any upgrade applied; bookkeeping (partials
    taken, breakeven moved) is the caller's job — the action
    reports newly-hit TPs, not cumulative state.

    Pass 6 (SPEC §7.2): with ``profile`` (the position's
    ManagementProfile) supplied, the action ALSO carries the
    structural verdicts for this management-TF close —
    stall / validity expiry / structure break / preserve —
    computed by live/management_profiles.structural_verdicts
    from the profile, ``elapsed_mgmt_bars`` (management-clock
    bars since entry), ``best_r`` (defaults to the current R)
    and ``tf_state`` (the situation's TFState for the
    management TF).  Judgment's MANAGE verdicts consume these
    same fields as evidence; there is no second management
    logic."""
    # Degenerate geometry/price fails closed: NaN r slipped
    # r <= 0 and candidates=[nan] emitted new_sl=nan (live2
    # audit) — a corrupt read must never move a stop.  Book4b:
    # bool/str/negative prices, a wrong-side stop (abs() hid
    # it), junk current_sl (new_sl=nan, or a widen of an owner
    # stop nobody could read) and a structure read through
    # price (trail above the market) all read as no action.
    # Stored snapshot first (order15b): a callback/profile
    # mutating the plan mid-evaluation, or a lying get(),
    # cannot flip the decision; dissent suppresses every
    # favourable action while protective exits stand.
    snap = _plan_snapshot15(plan)
    dissent15 = snap is None or _plan_dissent15(snap)
    plan = snap if snap is not None else {}
    action = ManagementAction(plan=_redact15(dict(plan)))
    d = _direction(direction)
    entry_price, stop, current_price = (
        _pos(entry_price), _pos(stop), _pos(current_price))
    atr = _pos(atr) or 0.0
    if None in (d, entry_price, stop, current_price):
        action.log.append(
            "STATE 6: unreadable entry/stop/price — no action")
        return action
    direction = d
    r = _risk_ok(entry_price, stop, direction)
    if r is None:
        action.log.append("STATE 6: invalid entry/stop — no action")
        return action
    current_r = _fin((current_price - entry_price) * direction / r)
    if current_r is None:
        action.log.append(
            "STATE 6: unreadable excursion — no action")
        return action
    _tk15, _ti15 = _stored_items15(already_taken)
    taken_known = _tk15 in ("seq", "map")
    _taken_items = [k for k, _v in _ti15] \
        if _tk15 == "map" else (_ti15 or [])
    taken = tuple(t for t in _taken_items
                  if isinstance(t, str)) if taken_known else ()
    if profile is not None:
        from .management_profiles import structural_verdicts
        verdicts = structural_verdicts(
            profile, direction=direction,
            elapsed_mgmt_bars=(elapsed_mgmt_bars
                               if elapsed_mgmt_bars is not None
                               else elapsed_h1),
            best_r=best_r if best_r is not None else current_r,
            tf_state=tf_state,
            targets_open=any(_pos(plan.get(k)) is not None
                             for k in ("tp1", "tp2", "tp3")))
        action.stall = verdicts["stall"]
        action.validity_expired = verdicts["validity_expired"]
        action.structure_break = verdicts["structure_break"]
        action.preserve = verdicts["preserve"]
        action.verdict_facts = verdicts["facts"]
        action.log.extend(
            f"STATE 6 verdict: {fact}"
            for fact in verdicts["facts"])

    # Invalidation first: close back through CHoCH extreme
    # AND confirm FVG mitigated.  A junk extreme (inf used to
    # read as "through" for every long) never invalidates.
    choch = _pos(choch_extreme)
    # Side check (geo4b, tick-manager mirror): an extreme far
    # on the favourable side (>1R from entry) is not this
    # trade's invalidation level; within 1R the through-check
    # stands as pinned.
    through = choch is not None \
        and (choch - entry_price) * direction <= r and (
            (direction > 0 and current_price < choch)
            or (direction < 0 and current_price > choch))
    invalid, reason = check_invalidation(
        through_choch=through, fvg_mitigated=fvg_mitigated)
    if invalid:
        action.exit = "invalidation"
        action.log.append(f"STATE 6: invalidation — {reason} — "
                          "full exit")
        return action

    # Time-stop (conviction-gated, measured 2026-12-12: pure
    # clock exit added +0.0008R noise over ladder+BE; owner
    # doctrine validity by conviction never clock): the clock
    # only arms review — exit only when thesis evidence is
    # absent (no partial banked, price at/below entry).
    if check_time_stop(elapsed_h1, plan.get("time_stop_h1", 12)) \
            and current_r <= 0 and taken_known and not taken:
        action.exit = "time_stop"
        action.log.append(
            f"STATE 6: time stop — {elapsed_h1} H1 elapsed, "
            f"plan {plan.get('time_stop_h1', 12)} H1 — exit")
        return action

    # Upgrade (late confirm only): +1R within <= 2 M15 bars
    # + volume >= 1.5x extends TP2/TP3 to +2R/+3R.  Size
    # stays 0.5x (never add).
    if not dissent15 and plan.get("confirm_kind") == "late" \
            and plan.get("upgraded") is not True:
        tp2 = entry_price + direction * r * 2.0
        tp3 = entry_price + direction * r * 3.0
        if bars_since_entry_m15 is not None and check_upgrade(
                bars_since_entry_m15=bars_since_entry_m15,
                current_r=current_r, volume_ratio=volume_ratio) \
                and _pos(tp2) is not None and _pos(tp3) is not None:
            action.plan["tp2_r"] = 2.0
            action.plan["tp3_r"] = 3.0
            action.plan["max_r"] = 3.0
            action.plan["allow_runner"] = True
            action.plan["upgraded"] = True
            action.plan["tp2"] = tp2
            action.plan["tp3"] = tp3
            action.upgraded = True
            action.log.append(
                "STATE 6: late confirm, momentum strong, "
                "upgrading to clean management — TP2 +2R / "
                "TP3 +3R, runner allowed, size stays 0.5x")

    # Breakeven: clean +1R (or +0.5R early when ATR HIGH),
    # late immediate.
    action.breakeven = not dissent15 and should_breakeven(
        action.plan, current_r, atr_ratio)
    if action.breakeven:
        action.log.append(
            f"STATE 6: breakeven due at +{current_r:.2f}R")

    # Partials: newly hit TPs only (caller tracks taken).  An
    # unreadable taken-book suppresses partials rather than
    # re-banking a leg it cannot prove is fresh.
    hit = [] if dissent15 else partials_hit(
        action.plan, current_r)
    action.partials = [t for t in hit if t not in taken] \
        if taken_known else []
    if action.partials:
        action.log.append(
            "STATE 6: partials hit: " + ", ".join(action.partials))
    action.remaining_pct = remaining_after_partials(
        action.plan, hit)

    # Trailing / breakeven SL: candidates in favour only —
    # entry (breakeven) and structure trailing — capped at
    # the opposing barrier.  SL never moves against.
    # Trailing never regresses: candidates compete against
    # the CURRENT stop (breakeven/trailing already applied),
    # not the original fill stop.  A current stop that cannot
    # be read is never "improved" — the move could widen the
    # owner's real stop.  A candidate through the current
    # price is a corrupt structure read, not a trail.
    if dissent15:
        action.log.append(
            "STATE 6: plan dissent — no favourable action")
        return action
    cur_sl = stop if current_sl is None else _pos(current_sl)
    if cur_sl is None:
        action.log.append(
            "STATE 6: unreadable current SL — stop not moved")
        return action
    # Never wider than the fill stop (geo4b): a current_sl
    # record wider than the placement stop (3600 vs fill
    # 3690) let a structure trail "tighten" to 3655 — still
    # wider than the stop the trade was placed with.  The
    # tightest of fill/current is the floor a candidate must
    # beat to be emitted.
    floor_sl = max(cur_sl, stop) if direction > 0 \
        else min(cur_sl, stop)
    candidates = [floor_sl]
    if action.breakeven:
        candidates.append(entry_price)
    if structure_level is not None and atr > 0:
        trail = compute_trailing_stop(
            direction=direction, current_sl=floor_sl,
            structure_level=structure_level, atr=atr,
            trail_step_atr=action.plan.get("trail_step_atr", 0.5),
            trail_cap_price=action.plan.get("trail_cap_price"))
        if trail is not None:
            candidates.append(trail)
    candidates = [c for c in candidates
                  if _pos(c) is not None and (
                      (direction > 0 and c < current_price)
                      or (direction < 0 and c > current_price)
                      or c == floor_sl)]
    new_sl = max(candidates) if direction > 0 else min(candidates)
    if (direction > 0 and new_sl > floor_sl) \
            or (direction < 0 and new_sl < floor_sl):
        action.new_sl = new_sl
        action.log.append(f"STATE 6: SL -> {new_sl:.2f}")
    return action
