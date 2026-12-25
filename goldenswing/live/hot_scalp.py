"""Hot Scalping live sleeve: persistent structure, live tick reaction.

This sleeve trades live by default. It builds three
playbook families from closed market structure, persists their setups, watches
live ticks for a reaction at the level, scores independent evidence, and emits
an auditable candidate that the runner's live order path places when live
authority is on (hot_scalp_live_enabled=True by default; GS_HOT_SCALP_LIVE=0
or the config flag False disables it). The engine itself has no broker/order
dependency by design — the runner owns placement.

Families:
  * pullback_continuation: aligned higher context + M5 structure break + fresh
    unfilled imbalance, entered only after a live tap/reclaim of its midpoint.
  * sweep_reclaim: a confirmed liquidity sweep plus structure shift, entered
    only after a later retest/reclaim of the swept pool.
  * breakout_retest: a confirmed structure break retested from the broken side.

Patterns are source facts, not votes by themselves. A structure break and the
imbalance created by the same impulse share one correlation group. Missing
inputs remain neutral. Score weights are research weights, not calibrated
probabilities; they rank candidates but never by themselves authorize an
order — authorization sits with the runner's live order path.

Targets come from the setup's own structure, at creation: the M5 hierarchy
of distinct structural levels, ANCHORED on the next higher-timeframe (M15/H1)
swing beyond the zone edge — the setup's real objective, the level the trade
is actually playing toward (owner order 2026-12-08, ticket 646323819: the
move had ~10 points in it and the planner grabbed the nearest 2.5-point M5
rung). The HTF objective is T1 when it clears the 1.50R planned-objective
floor; M5 near legs never select while HTF structure exists. The ladder
after the anchor is HTF levels only, and with no HTF level the setup plans
M5-only under the same floor, saying so on the plan.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from typing import Any

import numpy as np
import pandas as pd

from ..finite import clamp_finite
from .evidence import (BASE_CATEGORY_WEIGHTS, EvidenceItem, score_evidence)
from .multitf import SCALP, atr14, find_swings
from .patterns import (detect_sweep, liquidity_pools, premium_discount,
                       session_label, structure_event, trend_bias,
                       unfilled_fvgs, volume_confirm)
from .setup_store import SetupStore, SetupStoreError
from .stacking import StackingConfig, child_entry_id


CATEGORY_WEIGHTS = dict(BASE_CATEGORY_WEIGHTS)


# Price magnitude envelope (geo4): ratio arithmetic alone
# planned entry/target 1e308; outside the executor envelope
# a price is corrupt evidence, not a measurement.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7
_RISK_REL_MIN = 1e-5
_MAX_HIERARCHY = 1024


def _num(value) -> float | None:
    """Stored-value finite number or None (geo6b) —
    bool/string are never coerced, and a float subclass
    stored entry 3790 claiming 3700 (or stored spread 500
    claiming 0.4) is judged on the STORED value via
    base-class conversion; honest numpy/Decimal/Fraction
    producers measure the same."""
    if isinstance(value, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, np.floating):
            out = np.floating.__float__(value)
        elif isinstance(value, np.integer):
            out = float(np.integer.__int__(value))
        elif isinstance(value, Decimal):
            out = Decimal.__float__(value)
        elif isinstance(value, Fraction):
            pair = _fraction_pair(value)
            if pair is None:
                return None
            out = float(Fraction(pair[0], pair[1]))
        # geo7b: no numbers.Real branch — a virtual-Real
        # dress stored far claiming near via __float__
        # planned at the claim.  Honest producers are the
        # concrete types above.
        else:
            return None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return out if math.isfinite(out) else None

def _fraction_pair(value):
    """Stored Fraction pair, exact ints only (geo8b): a
    mutated _numerator holding Fraction(3700)/True/Decimal
    was judged as the CLAIM by the pair constructor — the
    stored 3800 market-filled at 3700.  Type dress in the
    private pair is corrupt, never a value."""
    num = object.__getattribute__(value, "_numerator")
    den = object.__getattribute__(value, "_denominator")
    if isinstance(num, bool) or isinstance(den, bool) \
            or not isinstance(num, int) \
            or not isinstance(den, int):
        return None
    num, den = int.__int__(num), int.__int__(den)
    return (num, den) if den > 0 else None


def _decimal_exact(sign, digits, exponent):
    """Exact Decimal rational, bounded (geo8b): a compact
    Decimal('1e100000') amplified into a 332k-bit integer
    in the chase path.  Magnitude beyond 1e30 (far outside
    every price envelope) clamps to a sentinel preserving
    sign/order vs envelope values; in-envelope dress —
    however many digits — stays exact."""
    if not digits or all(d == 0 for d in digits):
        return Fraction(0)
    adjusted = exponent + len(digits) - 1
    if adjusted > 30:
        return Fraction(-(10 ** 31) if sign else 10 ** 31)
    if adjusted < -30:
        return Fraction(-1, 10 ** 31) if sign \
            else Fraction(1, 10 ** 31)
    num = 0
    for i in range(0, len(digits), 9):
        chunk = digits[i:i + 9]
        part = 0
        for digit in chunk:
            part = part * 10 + digit
        num = num * 10 ** len(chunk) + part
    if sign:
        num = -num
    if exponent >= 0:
        return Fraction(num * 10 ** exponent)
    return Fraction(num, 10 ** (-exponent))


def _exact_frac(value) -> Fraction | None:
    """Exact stored rational (geo7b) for the planned-floor
    boundary: dress a hair under 1.50R rounded onto the
    floor in float and selected."""
    if isinstance(value, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
            return Fraction(out) if math.isfinite(out) else None
        if isinstance(value, int):
            return Fraction(int.__int__(value))
        if isinstance(value, np.floating):
            if isinstance(value, np.longdouble):
                num, den = np.longdouble.as_integer_ratio(value)
                return Fraction(int(num), int(den))
            out = np.floating.__float__(value)
            return Fraction(out) if math.isfinite(out) else None
        if isinstance(value, np.integer):
            return Fraction(np.integer.__int__(value))
        if isinstance(value, Decimal):
            sign, digits, exponent = Decimal.as_tuple(value)
            if not isinstance(exponent, int):
                return None
            return _decimal_exact(sign, digits, exponent)
        if isinstance(value, Fraction):
            pair = _fraction_pair(value)
            return Fraction(pair[0], pair[1]) \
                if pair is not None else None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return None


def _price(value) -> float | None:
    out = _num(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _direction(value) -> int:
    """Exactly stored +1/-1 (geo6b); 0/2/True/"1" and an int
    subclass stored 999 claiming +1 via __eq__/__int__ are
    corrupt, never a side.  Honest 1.0/Fraction(1) measure
    the same as 1."""
    out = _num(value)
    if out is None or out not in (1.0, -1.0):
        return 0
    return int(out)


def _stored_dict(value) -> dict | None:
    """Snapshot of a dict's stored items, read once (geo6b)."""
    if not isinstance(value, dict):
        return None
    try:
        # geo7b: only exact plain-str keys are evidence — a
        # respelled key whose __eq__/__hash__ claim the exact
        # key overwrote it in the dict itself.
        return {k: dict.__getitem__(value, k)
                for k in dict.keys(value) if type(k) is str}
    except Exception:  # noqa: BLE001 - corrupt container
        return None


def _stored_items(value) -> list | None:
    """Snapshot of a list/tuple's stored items (geo6b): an
    iteration/len hook claiming a far hierarchy or an HTF
    anchor kind over stored near/m5 items is judged stored."""
    if isinstance(value, list):
        return list(list.__iter__(value))
    if isinstance(value, tuple):
        return list(tuple.__iter__(value))
    return None


def _cfg_field(cfg, name, default=None):
    """Config field from stored __dict__ (geo8b): a property
    claiming a 0.1 floor over the stored 1.50 selected
    sub-floor legs.  Stored evidence wins."""
    try:
        stored = object.__getattribute__(cfg, "__dict__")
    except Exception:  # noqa: BLE001 - no stored fields
        stored = None
    if isinstance(stored, dict) and stored:
        snap = _stored_dict(stored)
        if snap is not None and name in snap:
            return snap[name]
        # Field absent from stored evidence (setter dress
        # stored it elsewhere): the property claim is
        # unproven — canonical default, never the claim.
        return default
    return getattr(cfg, name, default)


def _fold_kind(value) -> str:
    """Leg-kind vocabulary from stored text (geo9b): leet /
    encoded / homoglyph respellings fold to the kind they
    spell — "htf_anch0r" binds as the anchor, so the M5
    leg never selects over it.  Digits that are part of a
    kind (m5) are not leet-folded away."""
    if not isinstance(value, str):
        return ""
    # Confusable/encoded anchor dress (geo13b) binds as
    # the anchor/source it spells.
    for _cand13 in _fold13_candidates(str.__str__(value)):
        _toks13 = set(_cand13.split("_"))
        if _cand13 in ("htf_anchor", "anchor",
                       "htf_objective", "objective") or \
                _toks13 in ({"htf", "anchor"}, {"anchor"},
                            {"htf", "objective"},
                            {"objective"}):
            return "htf_anchor"
        if _cand13 in ("m15_swing_high", "m15_swing_low",
                       "h1_swing_high", "h1_swing_low"):
            return _cand13
    import html as _html
    import re as _re
    import unicodedata as _ud
    import urllib.parse as _url

    raw = str.__str__(value)
    for _ in range(3):
        prev = raw
        raw = _url.unquote(_html.unescape(raw))
        raw = _re.sub(r"\\{1,2}u([0-9a-fA-F]{4})",
                      lambda m: chr(int(m.group(1), 16)), raw)
        raw = _re.sub(r"\\{1,2}x([0-9a-fA-F]{2})",
                      lambda m: chr(int(m.group(1), 16)), raw)
        if raw == prev:
            break
    # Base64 dress, up to double-encoded (geo10b).
    token = raw.strip()
    for _ in range(3):
        if len(token) < 4 or len(token) % 4 != 0 or not _re.fullmatch(
                r"[A-Za-z0-9+/]+={0,2}", token):
            break
        import base64 as _b64

        try:
            decoded = _b64.b64decode(
                token, validate=True).decode("utf-8")
        except Exception:  # noqa: BLE001 - not base64
            break
        if _fold_kind(decoded) in ("htf_anchor", "htf", "m5"):
            return _fold_kind(decoded)
        token = decoded.strip()
    folded = _ud.normalize("NFKC", raw).lower()
    folded = folded.translate(str.maketrans({
        "\u0430": "a", "\u0435": "e", "\u043e": "o",
        "\u0440": "p", "\u0441": "c", "\u0445": "x",
        "\u0443": "y", "\u0456": "i", "\u0455": "s",
        "\u043c": "m", "\u043d": "h", "\u0442": "t",
        "\u043a": "k", "\u0433": "r",
        "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
        "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
        "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
        "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u",
        "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
        "0": "o", "3": "e", "4": "a", "7": "t",
        "@": "a", "$": "s"}))
    folded = _ud.normalize("NFD", folded)
    folded = "".join(
        ch for ch in folded
        if _ud.category(ch) not in ("Mn", "Me", "Cf"))
    out = "".join(ch if ch.isalnum() else "_" for ch in folded)
    folded = "_".join(part for part in out.split("_") if part)
    # Compound/synonym/plural/reversed kind words (geo10b):
    # the anchor binds however spelled, so the M5 leg
    # never selects over it; source provenance likewise.
    if folded[::-1] in ("htf_anchor", "htf", "m5"):
        return folded[::-1]
    tokens = [tok[:-1] if len(tok) > 2
              and tok.endswith("s")
              and not tok.endswith("ss") else tok
              for tok in folded.split("_")]
    token_set = set(tokens)
    if token_set in ({"htf", "anchor"}, {"anchor"},
                     {"htf", "objective"}, {"objective"},
                     {"higher", "timeframe", "anchor"}):
        return "htf_anchor"
    if token_set in ({"m5", "leg"}, {"m5"}):
        return "m5"
    if token_set in ({"htf", "leg"}, {"htf"}):
        return "htf"
    for _tf in ("m15", "h1"):
        for _side in ("high", "low"):
            if token_set == {_tf, "swing", _side}:
                return f"{_tf}_swing_{_side}"
    return "_".join(tokens)


def _clock_minutes(value):
    """Clock text to minutes, respellings folded (geo9b):
    "Ml5" / Cyrillic-em "М15" / encoded clocks measure the
    clock they spell.  None = unknown clock."""
    if not isinstance(value, str):
        return None
    import html as _html
    import re as _re
    import unicodedata as _ud
    import urllib.parse as _url

    raw = str.__str__(value)
    for _ in range(3):
        prev = raw
        raw = _url.unquote(_html.unescape(raw))
        raw = _re.sub(r"\\u([0-9a-fA-F]{4})",
                      lambda m: chr(int(m.group(1), 16)), raw)
        if raw == prev:
            break
    raw = "".join(
        chr(ord(ch) - 0xE0000)
        if 0xE0001 <= ord(ch) <= 0xE007F else ch
        for ch in raw)
    folded = _ud.normalize("NFKC", raw).lower()
    folded = folded.translate(_SMALL13)
    folded = "".join(_CONF13.get(ch, ch) for ch in folded)
    folded = folded.translate(str.maketrans({
        "\u043c": "m", "\u043d": "h", "\u0442": "t",
        "\u0430": "a", "\u0435": "e", "\u043e": "o",
        "\u0440": "p", "\u0441": "c", "\u0445": "x",
        "\u0443": "y", "\u0456": "i", "\u0455": "s",
        "ᴍ": "m", "ʜ": "h", "ᴅ": "d", "ᴡ": "w",
        "ɪ": "i", "ɴ": "n", "ᴏ": "o", "ʀ": "r",
        "ꜱ": "s", "ᴛ": "t", "ᴇ": "e", "ᴀ": "a"}))
    # Word clocks (geo10b) measure the clock they spell.
    _word = {
        "quarter_hour": 15, "quarter-hour": 15,
        "fifteen_minutes": 15, "fifteen_minute": 15,
        "five_minutes": 5, "five_minute": 5,
        "thirty_minutes": 30, "half_hour": 30,
        "sixty_minutes": 60, "hour": 60, "one_hour": 60,
        "four_hours": 240, "day": 1440, "daily": 1440,
    }.get(folded.strip())
    if _word is not None:
        return _word
    folded = _ud.normalize("NFD", folded)
    folded = "".join(
        ch for ch in folded
        if _ud.category(ch) not in ("Mn", "Me", "Cf"))
    tf = "".join(ch for ch in folded.upper() if ch.isalnum())
    _leet_digit = {"I": "1", "L": "1", "S": "5", "O": "0",
                   "Z": "2", "G": "6", "B": "8"}
    match = _re.fullmatch(r"(MN|MIN|HR|M|H|D|W)(.+)", tf)
    if match is not None and not match.group(2).isdigit():
        tf = match.group(1) + "".join(
            _leet_digit.get(ch, ch) for ch in match.group(2))
    match = _re.fullmatch(
        r"(?:(MINUTES|MINUTE|MINS|MIN|MN|M|HOURS|HOUR|HR|H|D|W)"
        r"(\d+)|(\d+)(MINUTES|MINUTE|MINS|MIN|MN|M|HOURS|"
        r"HOUR|HR|H|D|W))", tf)
    if match is None:
        return None
    unit = match.group(1) or match.group(4)
    count = int(match.group(2) or match.group(3))
    per = {"M": 1, "MIN": 1, "MINS": 1, "MINUTE": 1,
           "MINUTES": 1, "H": 60, "HR": 60, "HOUR": 60,
           "HOURS": 60, "D": 1440, "W": 10080,
           "MN": 43200}[unit]
    return count * per if count > 0 else None



# Affix/currency twins + phrase dissent (geo12b).
_AFFIX_TOKENS = frozenset({
    "usd", "xau", "xag", "gold", "silver", "eur", "gbp",
    "jpy", "aud", "cad", "chf", "nzd"})
_HONEST_KEYS = frozenset({
    "session_open", "pin_bar", "token_count",
    "fencing_token", "sweep_index", "planned_targets",
    "stop_loss", "margin_free", "currency_usd"})
_DIRECTION_CORES = frozenset({
    "direction", "side", "bias", "trade_direction",
    "signal_direction", "order_side", "dir", "position",
    "long_short"})
_LEVEL_CORES = frozenset({
    "entry", "entry_price", "limit", "limit_price",
    "trigger", "trigger_price", "retest", "retest_level",
    "chase", "chase_level"})
_VERDICT_CORES = frozenset({
    "decision", "verdict", "status", "state", "confirmation"})
_HS_PINNED = (
    "_num", "_price", "_exact_frac", "_stored_dict",
    "_stored_items", "_cfg_field", "_fold_kind",
    "_clock_minutes", "_secret_shaped", "_affix_core",
    "_phrase_dissent", "_direction", "HotScalpConfig",
    "_MAX_HIERARCHY", "_PRICE_MIN", "_PRICE_MAX",
    "_RISK_REL_MIN")
_HS_PINNED = _HS_PINNED + ("_fold13_plain_cached", "_fold13_candidates_cached", "_secret13_shaped_cached", 
    "_pin_snapshot", "_pin_restore", "_fold13_plain",
    "_fold13_candidates", "_embedded13_pairs", "_secret13_shaped",
    "_CONF13", "_CONF13_ALT", "_SMALL13", "_LEET13", "math",
    "unicodedata", "np", "pd", "_direction", "_AFFIX_TOKENS",
    "_HONEST_KEYS", "_DIRECTION_CORES", "_LEVEL_CORES",
    "_VERDICT_CORES", "_fraction_pair", "_decimal_exact",
    "_plan_targets_impl", "_plan_targets", "_snapshot_frame",
)


def _affix_core(key) -> str:
    if not isinstance(key, str):
        return ""
    folded = _fold13_plain(str.__str__(key))
    if folded in _HONEST_KEYS or folded.startswith(
            ("session_", "margin_", "currency_")):
        return folded

    def _core_of(form):
        tokens = []
        for tok in form.split("_"):
            core = tok.rstrip("0123456789")
            if len(core) >= 3:
                tok = core
            if tok and tok not in _AFFIX_TOKENS:
                tokens.append(tok)
        return "_".join(tokens)

    primary = _core_of(folded)
    known = (_DIRECTION_CORES | _LEVEL_CORES
             | _VERDICT_CORES | {
                 "confirmation_candle", "confirmed",
                 "extreme", "low", "high", "sweep",
                 "price", "level", "poc", "poc_price",
                 "point_of_control", "nodes",
                 "high_vol_nodes", "high_volume_nodes",
                 "volume_nodes", "close", "close_price"})
    if primary in known:
        return primary
    for cand in _fold13_candidates(str.__str__(key)):
        core = _core_of(cand)
        if core in known:
            return core
    return primary



# --- geo13b: confusable/encoded/invisible dress, JSON
# two-truths, descriptor flips, callback pin hardening ---
_CONF13 = {}
for _lat13, _chars13 in (
        ("a", "аαɑæӕⲁᐊա"),
        ("b", "вβɓʙⲃ"),
        ("c", "сϲⲥƈ"),
        ("d", "дδđðɖⲇᎠ"),
        ("e", "еεєэәɇəɛⲉեէᎬᐁ"),
        ("f", "ֆϥƒ"),
        ("g", "ɡɠγ"),
        ("h", "нһηհħɦʜⲏᎭ"),
        ("i", "іїɪɨıիⲓᎢᐃӏ"),
        ("j", "јϳʝ"),
        ("k", "кκƙĸկⲕʞ"),
        ("l", "łɫʟլⲗ"),
        ("m", "мմⲙɱᎷᕔ"),
        ("n", "նⲛŋɳ"),
        ("o", "оοօⲟøɔɵөӧᎣᐅո"),
        ("p", "рρպⲡ"),
        ("q", "գքϙ"),
        ("r", "гґяɹʀռրⲣᎡ"),
        ("s", "ѕսσςʃʂſⲥᏌ"),
        ("t", "тτտⲧʇ"),
        ("u", "υʊʉⲩᎤμ"),
        ("v", "νվʋᎥ"),
        ("w", "ωѡʍⲱᏔ"),
        ("x", "хχխⲭˣ"),
        ("y", "уўյʏɣ"),
        ("z", "ζʒʐ"),
):
    for _ch13 in _chars13:
        _CONF13[_ch13] = _lat13
        _CONF13[_ch13.lower()] = _lat13
_CONF13_ALT = {
    "μ": "m", "ν": "n", "η": "n", "π": "n", "σ": "o",
    "γ": "r", "υ": "y", "ո": "u", "ս": "u", "ա": "u",
    "в": "v", "у": "u", "ρ": "r", "τ": "r", "χ": "y",
}
_SMALL13 = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})
_LEET13 = str.maketrans({"0": "o", "1": "i", "3": "e",
                         "4": "a", "5": "s", "7": "t",
                         "@": "a", "$": "s"})


def _fold13_plain(text):
    return _fold13_plain_cached(str.__str__(text)[:1024])


import functools as _functools13


@_functools13.lru_cache(maxsize=512)
def _fold13_plain_cached(text):
    """Folded underscore form (geo13b): tag characters
    decode to the ASCII they tag, confusable-script
    homoglyphs (Armenian/Cherokee/Canadian Aboriginal/
    IPA/Coptic/Greek/Cyrillic/accented) fold to the
    Latin they dress as, invisible bidi/VS/ZWSP/format
    dress drops, leet folds."""
    import unicodedata as _ud13

    raw = "".join(
        chr(ord(ch) - 0xE0000)
        if 0xE0001 <= ord(ch) <= 0xE007F else ch
        for ch in str.__str__(text)[:1024])
    folded = _ud13.normalize("NFKC", raw).lower()
    folded = folded.translate(_SMALL13)
    folded = "".join(_CONF13.get(ch, ch) for ch in folded)
    folded = _ud13.normalize("NFD", folded)
    folded = "".join(
        ch for ch in folded
        if _ud13.category(ch) not in ("Mn", "Me", "Cf"))
    folded = _ud13.normalize("NFC", folded)
    folded = folded.translate(_LEET13)
    out = "".join(ch if ch.isalnum() else "_" for ch in folded)
    return "_".join(part for part in out.split("_") if part)


def _embedded13_pairs(text):
    """(key, value) pairs from JSON text, duplicates kept
    (geo13b): duplicate-key JSON two-truths — the first
    truth never hides the second."""
    if not isinstance(text, str):
        return []
    raw = str.__str__(text).strip()[:4096]
    if not raw.startswith(("{", "[")):
        return []
    import json as _json13

    pairs = []

    def _hook(items):
        pairs.extend(items)
        return dict(items)

    try:
        _json13.loads(raw, object_pairs_hook=_hook)
    except Exception:  # noqa: BLE001 - not JSON evidence
        return []
    return pairs[:256]


def _fold13_candidates(text):
    if not isinstance(text, str):
        return set()
    return set(_fold13_candidates_cached(
        str.__str__(text)[:1024]))


@_functools13.lru_cache(maxsize=512)
def _fold13_candidates_cached(text):
    """Every folded reading of a dressed token (geo13b):
    plain, ambiguous-confusable alternatives, spaced
    letters, reversed, rot13/atbash, base64/base32/hex/
    quoted-printable decodings, and JSON pair texts.
    Callers bind only protective readings."""
    if not isinstance(text, str):
        return set()
    raw = str.__str__(text)[:1024]
    out = set()

    def _add(value):
        if isinstance(value, str) and value:
            folded = _fold13_plain(value)
            if folded:
                out.add(folded)

    _add(raw)
    lowered = raw.lower()
    alt_pos = [i for i, ch in enumerate(lowered)
               if ch in _CONF13_ALT][:6]
    for mask in range(1, 1 << len(alt_pos)):
        chars = list(lowered)
        for j, pos in enumerate(alt_pos):
            if mask & (1 << j):
                chars[pos] = _CONF13_ALT[lowered[pos]]
        _add("".join(chars))
    import re as _re13

    tokens = [t for t in _re13.split(r"[^A-Za-z0-9]+", raw)
              if t]
    if len(tokens) >= 3 and all(len(t) == 1 for t in tokens):
        _add("".join(tokens))
    _add(raw[::-1])
    if tokens:
        _add(" ".join(t[::-1] for t in tokens))
        _add(" ".join(tokens[::-1]))

    def _rot13(value):
        return "".join(
            chr((ord(ch) - base + 13) % 26 + base)
            if ch.isalpha() and ch.isascii() else ch
            for ch in value
            for base in (97 if ch.islower() else 65,))

    def _atbash(value):
        return "".join(
            chr(219 - ord(ch)) if "a" <= ch <= "z"
            else chr(155 - ord(ch)) if "A" <= ch <= "Z"
            else ch for ch in value)

    for _fn13 in (_rot13, _atbash):
        _add(_fn13(raw))
    if "=" in raw:
        try:
            import quopri as _qp13

            _add(_qp13.decodestring(
                raw.encode("utf-8", "ignore")).decode(
                    "utf-8", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not QP dress
            pass
    def _decoded_layer13(value):
        out13 = []
        hex_raw = _re13.sub(r"[^0-9A-Fa-f]", "", value)
        if len(hex_raw) >= 6 and len(hex_raw) % 2 == 0 and \
                _re13.fullmatch(r"[0-9A-Fa-f\s:._-]+",
                                value.strip()):
            try:
                out13.append(bytes.fromhex(hex_raw).decode(
                    "utf-8"))
            except Exception:  # noqa: BLE001,S110 - not hex
                pass
        for token in _re13.findall(
                r"[A-Za-z0-9+/=_-]{4,}", value)[:8]:
            import base64 as _b6413

            stripped = token.rstrip("=")
            for _decoder13, _pad13 in (
                    (_b6413.b64decode, 4),
                    (_b6413.b32decode, 8)):
                try:
                    padded = stripped.upper() \
                        if _pad13 == 8 else stripped
                    padded += "=" * (-len(padded) % _pad13)
                    out13.append(_decoder13(
                        padded).decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
            try:
                out13.append(_b6413.urlsafe_b64decode(
                    stripped + "=" * (-len(stripped) % 4)
                ).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        return out13

    # Layered encoding (geo10b): double-base64 dissent
    # decoded once to a second encoded statement nobody
    # judged and proceeded.  Decode bounded layers of a
    # single-token reading; callers bind only protective /
    # known readings, never permissive ones.
    decoded_texts = []
    _seen13 = set()
    _frontier13 = [raw]
    for _layer13 in range(3):
        _next13 = []
        for _item13 in _frontier13:
            for decoded in _decoded_layer13(_item13):
                if not decoded or decoded in _seen13 \
                        or len(decoded_texts) >= 64 \
                        or not all(
                            ch.isprintable() or ch.isspace()
                            for ch in decoded):
                    continue
                _seen13.add(decoded)
                decoded_texts.append(decoded)
                _token13 = decoded.strip()
                if " " not in _token13 and _re13.fullmatch(
                        r"[A-Za-z0-9+/=_:.-]{4,}", _token13):
                    _next13.append(decoded)
        _frontier13 = _next13
        if not _frontier13:
            break
    for decoded in decoded_texts:
        if decoded and all(ch.isprintable() or ch.isspace()
                           for ch in decoded):
            _add(decoded)
            _add(_rot13(decoded))
            _add(_atbash(decoded))
            _add(decoded[::-1])
    for key, value in _embedded13_pairs(raw):
        _add(key)
        if isinstance(value, (str, int, float, bool)):
            _add(str(value))
    return frozenset(out)


def _secret13_shaped(text):
    if not isinstance(text, str):
        return False
    return _secret13_shaped_cached(str.__str__(text)[:512])


@_functools13.lru_cache(maxsize=256)
def _secret13_shaped_cached(text):
    """Secret shape on normalized text (geo13b): invisible
    /confusable/leet dress and head/tail shapes
    (``hunter password``, ``my password hunter``,
    spaced IBAN) redact like the plain phrase; honest
    telemetry labels survive."""
    import re as _re13

    if not isinstance(text, str):
        return False
    raw = str.__str__(text)
    if _re13.fullmatch(
            r"(?i:\s*(session_(?:open|close|high|low|volume|"
            r"score|label|name|range)|margin_(?:free|used|"
            r"level|required)|currency_(?:usd|eur|gbp|jpy|"
            r"code|pair)|pin_bar\w*|token_count|"
            r"fencing_token|sweep_index|planned_targets|"
            r"stop_loss|<redacted>)\s*([:=]\s*[\w.+-]+)?\s*)",
            raw):
        return False
    import unicodedata as _ud13

    raw = _re13.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)), raw)
    raw = _re13.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), raw)
    norm = "".join(
        chr(ord(ch) - 0xE0000)
        if 0xE0001 <= ord(ch) <= 0xE007F else ch
        for ch in raw[:512])
    norm = _ud13.normalize("NFKC", norm).lower()
    norm = "".join(_CONF13.get(ch, ch) for ch in norm)
    norm = _ud13.normalize("NFD", norm)
    norm = "".join(
        ch for ch in norm
        if _ud13.category(ch) not in ("Mn", "Me", "Cf"))
    norm = norm.translate(_LEET13)
    return bool(_re13.search(
        r"(sk-[a-z0-9]|ghp_[a-z0-9]|github_pat_|"
        r"akia[0-9a-z]{12}|xox[baprs]-|aiza[a-z0-9_-]{10}|"
        r"-----begin|\b\d{6,}:[a-z0-9_-]{20,}\b|"
        r"\b(basic|bearer)\s*[a-z0-9+/=_-]{8,}|"
        r"[\w-]*(password|passwd|pwd|token|secret|"
        r"api[_-]?key|private[_-]?key|session|cookie|"
        r"credential|authorization|passphrase|passcode|"
        r"otp|pin|mnemonic|ssh[_-]?key|login[_-]?code|"
        r"recovery[_-]?code|jwt)[\w-]*\s*[:=]|"
        r"\b(password|passwd|pwd|token|secret|api[_-]?key|"
        r"private[_-]?key|session|cookie|credential|"
        r"passphrase|passcode|seed\s+phrase|mnemonic)"
        r"\s+(is\s+)?\S+|"
        r"\S+\s+(is\s+(my\s+)?)?(password|passwd|passcode|"
        r"secret|token)\b|"
        r"\b(recovery|seed|secret|pass)\s*phrase\b\s*"
        r"(is\s+)?\S+|"
        r"\b(passcode|otp|cvv|cvc|iban|pin)\b\s*"
        r"(code\s+)?(is\s+|[:=]\s*)?\S+|"
        r"\b(private|api|secret|access)\s*key\s+(is\s+)?\S+|"
        r"\b[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){3,7}"
        r"(?:\s?[a-z0-9]{1,3})?\b)", norm))


def _pin_snapshot(names):
    """Module globals pinned at judgement entry (geo13b):
    a callback rebinding helpers/constants/vocabularies,
    helper __defaults__/__kwdefaults__/__code__, or class
    methods/defaults mid-judgement re-judges nothing;
    the snapshot restores all of it."""
    snap = {}
    for name in names:
        if name in globals():
            value = globals()[name]
            if isinstance(value, dict):
                copied = {
                    k: dict(v) if isinstance(v, dict)
                    else list(v) if isinstance(v, list)
                    else set(v) if isinstance(v, set) else v
                    for k, v in value.items()}
            elif isinstance(value, list):
                copied = [
                    dict(v) if isinstance(v, dict) else v
                    for v in value]
            elif isinstance(value, set):
                copied = set(value)
            else:
                copied = None
            extra = None
            try:
                if isinstance(value, type):
                    extra = ("class", dict(vars(value)), {
                        k: (getattr(v, "__defaults__", None),
                            dict(v.__kwdefaults__)
                            if getattr(v, "__kwdefaults__", None)
                            else None,
                            dict(getattr(v, "__dict__", {})))
                        for k, v in vars(value).items()
                        if callable(v)})
                elif callable(value):
                    extra = ("func",
                             getattr(value, "__defaults__", None),
                             dict(value.__kwdefaults__)
                             if getattr(value, "__kwdefaults__",
                                        None) else None,
                             dict(getattr(value, "__dict__", {})),
                             getattr(value, "__code__", None))
            except Exception:  # noqa: BLE001 - unpinnable dress
                extra = None
            snap[name] = (value, copied, extra)
    return snap


def _pin_restore(snap) -> None:

    for name, entry in snap.items():
        value, copied = entry[0], entry[1]
        extra = entry[2] if len(entry) > 2 else None
        if copied is not None:
            try:
                if isinstance(value, dict):
                    value.clear()
                    value.update({
                        k: dict(v) if isinstance(v, dict)
                        else list(v) if isinstance(v, list)
                        else set(v) if isinstance(v, set)
                        else v for k, v in copied.items()})
                elif isinstance(value, list):
                    value[:] = [
                        dict(v) if isinstance(v, dict) else v
                        for v in copied]
                else:
                    value.clear()
                    value.update(copied)
            except Exception:  # noqa: BLE001,S110 - rebind below
                pass
        if extra is not None:
            try:
                if extra[0] == "func":
                    _d, _kw, _attrs, _code = extra[1:]
                    if _code is not None:
                        value.__code__ = _code
                    value.__defaults__ = _d
                    value.__kwdefaults__ = _kw
                    value.__dict__.clear()
                    value.__dict__.update(_attrs)
                else:
                    _saved, _methods = extra[1], extra[2]
                    for _k in list(vars(value)):
                        if _k not in _saved:
                            try:
                                delattr(value, _k)
                            except Exception:  # noqa: BLE001,S110
                                pass
                    for _k, _v in _saved.items():
                        if vars(value).get(_k) is not _v:
                            try:
                                setattr(value, _k, _v)
                            except Exception:  # noqa: BLE001,S110
                                pass
                    for _k, (_d, _kw, _attrs) in \
                            _methods.items():
                        _fn = _saved.get(_k)
                        try:
                            _fn.__defaults__ = _d
                            _fn.__kwdefaults__ = _kw
                            _fn.__dict__.clear()
                            _fn.__dict__.update(_attrs)
                        except Exception:  # noqa: BLE001,S110
                            pass
            except Exception:  # noqa: BLE001,S110 - rebind below
                pass
        globals()[name] = value


def _phrase13_tokens(form):
    tokens = []
    for tok in form.split("_"):
        if not tok:
            continue
        tok = tok.rstrip("s") if len(tok) > 3 \
            and not tok.endswith("ss") else tok
        tokens.append({
            "waiting": "wait", "holding": "hold",
            "chasing": "chase", "chased": "chase",
            "needs": "need", "needed": "need",
            "don": "do"}.get(tok, tok))
    return [t for t in tokens if t != "t"]


def _phrase13_form_dissent(form) -> bool:
    tokens = _phrase13_tokens(form)
    ts = set(tokens)
    if form in ("chasingthemove", "entrytoofar",
                "toolatetoenter", "noconfirmation",
                "missingconfirmation", "waitingforretest",
                "standaside"):
        return True
    if any(tok in ("missed", "late", "stale", "invalid",
                   "gone") and any(
                prev in ("not", "no", "never")
                for prev in tokens[max(0, i - 2):i])
            for i, tok in enumerate(tokens)) and not (
            ts & {"chase", "enter", "confirmation",
                  "confirm", "confirmed", "candle"}):
        return False
    if ts & {"not", "no", "never"} and ts & {
            "missed", "late", "stale", "invalid", "gone"} \
            and not (ts & {"chase", "enter", "confirmation",
                           "confirm", "confirmed", "candle"}):
        return False
    if ts & {"missed", "mitigated", "stale", "invalid",
             "complex", "wait", "hold", "awaiting", "pending",
             "expired", "dead", "cancelled", "canceled",
             "filled", "runaway", "gone", "unconfirmed",
             "chase", "skip"}:
        return True
    if {"too", "late"} <= ts or {"too", "far"} <= ts:
        return True
    if "far" in ts and ts & {"entry", "enter", "price",
                             "move"}:
        return True
    if "left" in ts and ts & {"without", "behind", "us"}:
        return True
    if "already" in ts and ts & {"ran", "run", "running",
                                 "moved", "gone", "left"}:
        return True
    if ts & {"do", "never", "not", "no"} and ts & {
            "enter", "entry", "confirmation", "confirm",
            "confirmed", "candle", "trigger", "signal"}:
        return True
    if ts & {"missing", "lacking", "without"} and ts & {
            "confirmation", "confirm", "confirmed",
            "candle", "trigger", "signal"}:
        return True
    if ts & {"wait", "await", "hold", "need"} and ts & {
            "retest", "pullback", "confirmation", "candle",
            "confirm", "structure", "fvg", "retracement"}:
        return True
    if "retest" in ts and ts & {"need", "pending", "yet",
                                "no", "not"}:
        return True
    return {"stand", "aside"} <= ts or {"sit", "out"} <= ts \
        or {"stay", "out"} <= ts or {"no", "trade"} <= ts


def _phrase_dissent(raw) -> bool:
    """Protective phrase dissent (geo13b): confusable/
    invisible/encoded readings bind like the plain
    phrase; honest negations proceed."""
    if not isinstance(raw, str):
        return False
    return any(_phrase13_form_dissent(cand)
               for cand in _fold13_candidates(
                   str.__str__(raw)))


def _embedded13_dissent(text, direction) -> bool:
    """Duplicate-key JSON two-truths (geo13b)."""
    words = {"long": 1, "buy": 1, "bullish": 1, "bull": 1,
             "short": -1, "sell": -1, "bearish": -1,
             "bear": -1}
    for key, value in _embedded13_pairs(text):
        core = _affix_core(key)
        if core in _DIRECTION_CORES:
            word = value if type(value) is int else None
            if word is None and isinstance(value, str):
                word = words.get(_fold13_plain(value))
                if word is None and any(
                        words.get(cand) == -direction
                        for cand in _fold13_candidates(value)):
                    return True
            num = _num(value)
            if value is not None and not (
                    num is not None and num == 0.0) and \
                    word != direction:
                return True
        if core in _VERDICT_CORES and \
                _phrase_dissent(value):
            return True
        if core in ("confirmation_candle", "confirmed") \
                and value is False:
            return True
    return False


def _secret_shaped(text) -> bool:
    """Secret shape (geo13b): dress/tail shapes redact,
    honest telemetry labels survive."""
    return _secret13_shaped(text)


def _snapshot_frame(frame, keep_extra=False):
    """Plain frame copied from validated OHLC arrays, read
    once (geo6b), or None: a lying/masked frame cannot
    shift bars between swing detection and the fallback
    extreme, and corrupt bars yield no levels."""
    if frame is None:
        return None
    try:
        # Stored data only (geo7b): fabricated column reads
        # invented objectives from a flat stored frame.
        if not isinstance(frame, pd.DataFrame):
            return None
        n = pd.DataFrame.__len__(frame)
        stored_cols = pd.DataFrame.__dict__["columns"].__get__(
            frame, pd.DataFrame)
        col_names = [c for c in pd.Index.to_list(stored_cols)
                     if type(c) is str]
        stored_index = pd.DataFrame.__dict__["index"].__get__(
            frame, pd.DataFrame)
        index = pd.Index.to_list(stored_index)
        # One bar, one timestamp, in order (geo9b): a
        # duplicated/spliced bar counted twice into armed
        # structure.
        for _prev, _cur in zip(index, index[1:]):  # noqa: RUF007
            def _stamp13_ok(_v):
                if type(_v) in (int, float, str):
                    return True
                _mod13 = type(_v).__module__
                if _mod13.startswith(("pandas", "numpy")):
                    return True
                if _mod13 == "datetime":
                    _tz13 = getattr(_v, "tzinfo", None)
                    return _tz13 is None or \
                        type(_tz13).__module__ in (
                            "datetime", "zoneinfo", "pytz",
                            "dateutil.tz.tz")
                return False

            if not _stamp13_ok(_prev) or not _stamp13_ok(_cur):
                return None
            try:
                _ok = _prev < _cur
            except Exception:  # noqa: BLE001 - uncomparable
                return None
            if _ok is not True and not (
                    isinstance(_ok, np.bool_) and bool(_ok)):
                return None
        arrays = {}
        extra_cols = []
        if keep_extra:
            extra_cols = [c for c in col_names
                          if c not in ("open", "high", "low",
                                       "close")]
        for col in ("open", "high", "low", "close"):
            if col not in col_names:
                return None
            series = pd.DataFrame.__getitem__(frame, col)
            if not isinstance(series, pd.Series):
                return None
            dtype = pd.Series.__dict__["dtype"].fget(series)
            if getattr(dtype, "kind", "") not in "fiu" \
                    or pd.Series.__len__(series) != n \
                    or len(index) != n:
                return None
            arrays[col] = np.array(
                pd.Series.to_numpy(series, dtype=float),
                dtype=float, copy=True)
        if not all(np.all(np.isfinite(a)) and np.all(a > 0)
                   and np.all(a <= _PRICE_MAX)
                   for a in arrays.values()) \
                or not np.all(arrays["high"] >= np.maximum(
                    arrays["open"], arrays["close"])) \
                or not np.all(arrays["low"] <= np.minimum(
                    arrays["open"], arrays["close"])):
            return None
        for col in extra_cols:
            # Extra stored numeric columns (volume) ride the
            # snapshot; corrupt extras drop, never claim.
            try:
                series = pd.DataFrame.__getitem__(frame, col)
                if not isinstance(series, pd.Series):
                    continue
                dtype = pd.Series.__dict__["dtype"].fget(series)
                if getattr(dtype, "kind", "") not in "fiu" \
                        or pd.Series.__len__(series) != n:
                    continue
                arr = np.array(pd.Series.to_numpy(
                    series, dtype=float), dtype=float, copy=True)
                if np.all(np.isfinite(arr)):
                    arrays[col] = arr
            except Exception:  # noqa: BLE001,S112 - drop extra
                continue
        return pd.DataFrame(arrays, index=index)
    except Exception:  # noqa: BLE001 - corrupt frame shape
        return None


@dataclass(frozen=True)
class HotScalpConfig:
    enabled: bool = True
    # Staleness horizon, NOT a kill: a setup older than this is
    # journaled once as setup_stale and stays live — a level lives
    # until price invalidates it (survey finding 1.6).  The clock
    # never terminates a setup; only invalidation, promotion, or a
    # blocked plan does.  The horizon is also carried on every
    # setup as expires_at so the runner's staleness read keeps
    # working.
    max_setup_age_minutes: float = 45.0
    max_active_setups: int = 40
    min_m5_bars: int = 35
    min_m15_bars: int = 35
    min_m1_bars: int = 20
    stop_buffer_atr: float = 0.15
    trigger_band_atr: float = 0.08
    max_spread_atr_m1: float = 0.20
    # Recorded on every plan for reference only.  This value no
    # longer gates promotion (survey finding 1.4); the LIVE planner
    # gate is min_planned_net_rr below, and the system-wide cost gate
    # at the order boundary (net-tp1-r >= 0.6, confluence.py) is now
    # consulted by the promotion path in mt5_runner.py.
    min_net_reward_risk: float = 1.20
    # LIVE GATE (owner order 2026-12-07, ticket 646323819): the
    # planned objective must pay at least this many net risk
    # multiples at the attainable entry.  The old rule selected the
    # first leg with ANY net reward (survey finding 1.4), so a 0.94R
    # leg became T1 and the sleeve paid a coin flip minus spread.
    # 1.50R is the conservative floor: confluence.py's own tp1RR
    # default, above the retired 1.20R legacy floor and the 0.6
    # order-boundary cost-gate floor.  Paul's records name no R:R
    # number, so the conservative value is taken (see WORKLOG).
    min_planned_net_rr: float = 1.50
    # Ladder separation: consecutive planned targets must sit at
    # least this many risk multiples apart.  A rung closer than one
    # R to the previous planned target is the same level re-priced,
    # not a new structural target (the live ladder had 372 rungs
    # 0.5 points apart).
    min_ladder_step_r: float = 1.0
    # Objective separation (owner refinement 2026-12-07): the
    # hierarchy collapses to DISTINCT structural levels — a swing
    # counts as a new objective only when it sits at least this
    # many M5 ATRs from the last kept level.  Two levels within one
    # ATR are within one bar's expected range of each other: the
    # same level, not two objectives.  The live hierarchy carried
    # 372 window-3 swings 0.5 apart; the collapse is what makes
    # the planner's first leg the setup's real objective instead
    # of the nearest micro-rung.
    min_objective_separation_atr: float = 1.0
    fresh_m1_seconds: float = 120.0
    fresh_m5_seconds: float = 600.0
    fresh_m15_seconds: float = 1200.0
    # Higher-timeframe freshness (owner order 2026-12-08): the H1
    # frame is read for the HTF objective only when its last close
    # is this fresh.  The horizon scales like the M15 one (1200s
    # for a 15-minute bar — ~1.3 bars): 4800s for a 60-minute bar.
    # A stale H1 contributes no levels rather than stale ones; M15
    # is already freshness-gated for the whole scan, so it needs no
    # second gate here.
    fresh_h1_seconds: float = 4800.0
    # Zone-arrival entries (owner order 2026-11-03, Nina geometry):
    # a candidate may trigger AT the zone on a qualifying reaction,
    # without waiting for a cross of the level — displacement moves
    # slice through zones without reclaiming them.  The proven
    # cross/reclaim trigger stays armed alongside; first to satisfy
    # its reaction requirement wins, and the mode is recorded on
    # every candidate so the two are measured separately.
    arrival_trigger_enabled: bool = True
    # Friction viability is ESTIMATED at arming against the shared
    # order path's invariant (spread / stop distance); the gate
    # itself is never consulted or moved by this sleeve.
    friction_limit: float = 0.10
    # A setup whose price is approaching its zone (within this many
    # M5 ATRs) earns TTL extensions instead of expiring while the
    # opportunity is still forming — prepared, not chasing.
    # NOTE: the extension mechanism is gone (survey finding 1.6):
    # a setup is never extended because it never expires.  The
    # band and the extension count were removed with it.
    # Continuation-target planning (owner approval 2026-11-04,
    # workstream 2 — his PRIORITY item): a setup carries the FULL
    # structural objective hierarchy from creation, and at the touch
    # every objective is priced separately from the attainable
    # entry, so an exhausted TP1 can no longer hide a viable
    # continuation objective behind it (the Nov 4 disease: risk
    # 5.586 vs remaining reward 0.685 priced against a micro-swing
    # inside the zone while the real shelf sat ~19 points out).
    # When False, planning is the legacy single-target behaviour,
    # byte-identical.  The geometry floor (min_net_reward_risk) and
    # the shared friction gate are NOT moved by this flag.
    multi_target_planning_enabled: bool = True

    def __post_init__(self):
        # Strict finite/magnitude/type validation (geo4):
        # NaN comparisons are all False, so a NaN floor/step
        # slipped every <= check and disabled the gate; a
        # bool floor (True == 1.0) lowered it; a string
        # crashed or coerced.  Every field is checked.
        for name in ("enabled", "arrival_trigger_enabled",
                     "multi_target_planning_enabled"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(  # noqa: TRY004 - config contract
                    f"{name} must be a bool")
        for name in ("max_active_setups", "min_m5_bars",
                     "min_m15_bars", "min_m1_bars"):
            v = _num(getattr(self, name))
            if v is None or v != int(v) or not 1 <= v <= 100000:
                raise ValueError(f"{name} must be a bounded "
                                 "positive count")
        bounds = {
            "max_setup_age_minutes": (0.0, 1e7, False),
            "stop_buffer_atr": (0.0, 100.0, True),
            "trigger_band_atr": (0.0, 100.0, False),
            "max_spread_atr_m1": (0.0, 100.0, False),
            "min_net_reward_risk": (0.0, 100.0, False),
            "min_planned_net_rr": (0.0, 100.0, False),
            "min_ladder_step_r": (0.0, 100.0, False),
            "min_objective_separation_atr": (0.0, 1000.0, True),
            "fresh_m1_seconds": (0.0, 1e8, False),
            "fresh_m5_seconds": (0.0, 1e8, False),
            "fresh_m15_seconds": (0.0, 1e8, False),
            "fresh_h1_seconds": (0.0, 1e8, False),
            "friction_limit": (0.0, 10.0, True),
        }
        for name, (lo, hi, allow_lo) in bounds.items():
            v = _num(getattr(self, name))
            if v is None or v > hi or v < lo \
                    or (v == lo and not allow_lo):
                raise ValueError(f"{name} is not a finite "
                                 "bounded number in range")


def _utc(value: Any) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


def _close_ts(frame: pd.DataFrame, tf: str) -> pd.Timestamp | None:
    if frame is None or not len(frame):
        return None
    minutes = {"M1": 1, "M5": 5, "M15": 15, "H1": 60}.get(tf)
    if minutes is None:
        return None
    return _utc(frame.index[-1]) + pd.Timedelta(minutes=minutes)


def _fresh(frame: pd.DataFrame, tf: str, now: pd.Timestamp,
           max_age_seconds: float) -> tuple[bool, float | None]:
    closed = _close_ts(frame, tf)
    if closed is None:
        return False, None
    age = (now - closed).total_seconds()
    return age >= -2.0 and age <= max_age_seconds, float(max(0.0, age))


def _fresh_h1_frame(frames: dict[str, pd.DataFrame], now: pd.Timestamp,
                    cfg: HotScalpConfig) -> pd.DataFrame | None:
    """The H1 frame for the HTF objective, or None when it is absent
    or stale.  A stale H1 contributes no levels rather than stale
    ones; the caller falls back to M15-only HTF structure."""
    frames_s = _stored_dict(frames) or {}
    h1 = _snapshot_frame(frames_s.get("H1"), keep_extra=True)
    if h1 is None or not len(h1):
        return None
    ok, _ = _fresh(h1, "H1", now,
                   _num(_cfg_field(cfg, "fresh_h1_seconds"))
                   or 4800.0)
    return h1 if ok else None


def _stable_setup_id(symbol: str, strategy: str, direction: int,
                     formation_ts: Any, level: float,
                     stop: float) -> str:
    # Do NOT include scan time: two processes and repeated scans must produce
    # the same identity for the same market structure.
    material = "|".join((str(symbol).upper(), strategy, str(int(direction)),
                         _utc(formation_ts).isoformat(),
                         f"{float(level):.5f}", f"{float(stop):.5f}"))
    return "hs-" + sha256(material.encode("utf-8")).hexdigest()[:28]


def _stable_parent_id(symbol: str, strategy: str, direction: int,
                       structure_ts: Any) -> str:
    """Parent thesis identity shared by distinct entry zones from one structure."""
    material = "|".join((str(symbol).upper(), strategy, str(int(direction)),
                         _utc(structure_ts).isoformat()))
    return "hp-" + sha256(material.encode("utf-8")).hexdigest()[:28]


def _setup_payload(*, symbol: str, strategy: str, direction: int,
                   formation_ts: Any, now: pd.Timestamp, level: float,
                   zone_low: float, zone_high: float, stop: float,
                   structure_ts: Any, context_direction: int,
                   atr_m5: float, description: str,
                   cfg: HotScalpConfig) -> dict:
    formed = _utc(formation_ts)
    setup_id = _stable_setup_id(symbol, strategy, direction, formed,
                                level, stop)
    zlo, zhi = float(min(zone_low, zone_high)), float(
        max(zone_low, zone_high))
    expires = (formed + pd.Timedelta(
        minutes=_num(_cfg_field(cfg, "max_setup_age_minutes")) or 45.0)).isoformat()
    return {
        "setup_id": setup_id,
        "parent_setup_id": _stable_parent_id(symbol, strategy, direction, structure_ts),
        "symbol": str(symbol),
        "strategy": str(strategy),
        "direction": int(direction),
        "formation_ts": formed.isoformat(),
        "armed_ts": now.isoformat(),
        "expires_at": expires,
        "level": float(level),
        "zone_low": zlo,
        "zone_high": zhi,
        "stop": float(stop),
        "structure_ts": _utc(structure_ts).isoformat(),
        "context_direction": int(context_direction),
        "atr_m5": float(atr_m5),
        "description": str(description),
        # The zone as an analytical object (owner order 2026-11-03):
        # not a pair of numbers — a formation with a reason, bounds,
        # freshness, a touch state, a reaction requirement, an
        # invalidation and an expiry.  The flat fields above stay
        # for existing consumers; this is the canonical object.
        "zone": {
            "low": zlo,
            "high": zhi,
            "level": float(level),
            "formation": str(description),
            "formed_at": formed.isoformat(),
            "freshness_s": max(
                0.0, (now - formed).total_seconds()),
            "state": "armed",
            "reaction": {
                "required": True,
                "min_strength": 0.55,
                "modes": ["arrival", "cross_reclaim"],
            },
            "invalidation": float(stop),
            "expires_at": expires,
        },
    }


def _recent_structure_events(m5: pd.DataFrame, m15_bias: int,
                             lookback: int = 18) -> list[dict]:
    """Evaluate each recent closed bar as-of that bar; no future candles leak."""
    if m5 is None or len(m5) < 35:
        return []
    start = max(2 * 3 + 5, len(m5) - lookback)
    out = []
    for pos in range(start, len(m5)):
        prefix = m5.iloc[:pos + 1]
        try:
            # M5 bars get the M5 (SCALP) preset, explicitly — never
            # the D1/H4/H1 default.
            event = structure_event(prefix, trend=m15_bias, config=SCALP)
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        if event.get("present") and event.get("direction") in (-1, 1):
            out.append({**event, "event_ts": _utc(m5.index[pos]),
                        "event_pos": pos})
    # The detector may describe the same last-bar event on more than one
    # historical prefix only if its implementation permits it; keep one/bar.
    unique = {item["event_ts"].isoformat(): item for item in out}
    return sorted(unique.values(), key=lambda x: x["event_ts"])


class _BuiltSetups(list):
    """The setups a scan built, with the ones the active cap dropped.

    A plain list for every caller (the engine and the tests iterate
    it); the dropped setups ride the ``.dropped`` attribute so the
    engine can journal them instead of dropping them silently.
    """


def build_hot_scalp_setups(symbol: str, frames: dict[str, pd.DataFrame],
                           now: Any,
                           cfg: HotScalpConfig | None = None) -> list[dict]:
    """Create persistent setup descriptions from M1/M5/M15 closed history.

    This function may run during startup warmup: it can arm structure that is
    still valid now, but it never emits an order or replays a past trigger.
    Actual candidate creation only occurs on a new live tick in the engine.
    """
    cfg = cfg or HotScalpConfig()
    if _cfg_field(cfg, "enabled", True) is not True:
        return []
    now_ts = _utc(now)
    # Stored frames/bars only (geo8b): fabricated/reversed
    # column claims armed setups from claimed bars; a dict
    # .get claim or property cfg cannot substitute frames.
    frames_s = _stored_dict(frames) or {}
    m5 = _snapshot_frame(frames_s.get("M5"), keep_extra=True)
    m15 = _snapshot_frame(frames_s.get("M15"), keep_extra=True)
    m1 = _snapshot_frame(frames_s.get("M1"), keep_extra=True)
    frames = dict(frames_s, M1=m1, M5=m5, M15=m15)
    def _cfg_num(name, default):
        v = _num(_cfg_field(cfg, name, default))
        return v if v is not None else default
    if (m1 is None or len(m1) < _cfg_num("min_m1_bars", 20)
            or m5 is None or len(m5) < _cfg_num("min_m5_bars", 35)
            or m15 is None
            or len(m15) < _cfg_num("min_m15_bars", 35)):
        return []
    fresh_m1, _ = _fresh(m1, "M1", now_ts,
                         _cfg_num("fresh_m1_seconds", 120.0))
    fresh_m5, _ = _fresh(m5, "M5", now_ts,
                         _cfg_num("fresh_m5_seconds", 600.0))
    fresh_m15, _ = _fresh(m15, "M15", now_ts,
                          _cfg_num("fresh_m15_seconds", 1200.0))
    if not (fresh_m1 and fresh_m5 and fresh_m15):
        return []
    atr = float(atr14(m5) or 0.0)
    if not math.isfinite(atr) or atr <= 0:
        return []
    context = trend_bias(m15, faster=m5)
    # The bias read itself carries the reversal (26 Nov 2026: the M15
    # swing read stayed -1 through the evening fade while M5 printed
    # a confirmed bull reversal at 00:00 and the sleeve armed shorts
    # into the rip to 3666).  trend_bias(m15, faster=m5) returns the
    # current direction — a confirmed first break on M5 (MSCH/CHoCH/
    # MSB) overturns the stale swing read — so there is no override
    # layer here: the bias IS the arming direction.  The events are
    # evaluated against the RAW swing bias (base_bias), the trend in
    # force when the breaks printed, so their CHoCH/MSB labels are
    # the ones the bias scan itself used.
    context_dir = int(context.get("bias", 0) or 0)
    base_dir = int(context.get("base_bias", context_dir) or 0)
    overturn = int(context.get("overturn", 0) or 0)
    overturn_kind = context.get("overturn_kind")
    events = _recent_structure_events(m5, base_dir)
    setups: list[dict] = []

    # Strategy A — continuation into a fresh unfilled M5 imbalance, with a
    # recent same-direction structure event. Structure + FVG are later grouped
    # under the same impulse so they cannot create two votes for one leg.
    # Arms in the bias direction: the confirmed-reversal direction when
    # a first break overturns the stale M15 swing read, else the bias.
    if context_dir in (-1, 1):
        try:
            fvgs = unfilled_fvgs(m5, direction=context_dir, lookback=100)
        except (ValueError, TypeError, IndexError, KeyError):
            fvgs = []
        for fvg in fvgs[:8]:
            fvg_ts = _utc(fvg.get("ts", m5.index[-1]))
            # An unfilled FVG is fresh by definition — its validity
            # is the unfilled state, not its age (survey finding
            # 1.6).  The slice above is the recency bound: the 8
            # most recent unfilled imbalances (fvg_list is
            # newest-first), and the confirming event is bounded by
            # the 18-bar recent-events list.  Only a future-dated
            # FVG (a data error) is refused.
            if now_ts < fvg_ts:
                continue
            candidates = [e for e in events
                          if e["direction"] == context_dir]
            if not candidates:
                continue
            ev = min(candidates, key=lambda e: abs(
                (fvg_ts - e["event_ts"]).total_seconds()))
            bottom, top = float(fvg["bottom"]), float(fvg["top"])
            level = float(fvg.get("ce", (top + bottom) / 2.0))
            stop = bottom - _cfg_num("stop_buffer_atr", 0.15) * atr if context_dir > 0 \
                else top + _cfg_num("stop_buffer_atr", 0.15) * atr
            arm_detail = (f"M5 {overturn_kind} reversal overrides M15 "
                          f"{context.get('base_detail', context['detail'])}"
                          if overturn
                          else f"M15 {context['detail']}")
            setups.append(_setup_payload(
                symbol=symbol, strategy="pullback_continuation",
                direction=context_dir, formation_ts=fvg_ts, now=now_ts,
                level=level, zone_low=bottom, zone_high=top, stop=stop,
                structure_ts=ev["event_ts"], context_direction=context_dir,
                atr_m5=atr,
                description=(f"{arm_detail}; M5 {ev['kind']} "
                             f"and unfilled FVG {bottom:.5f}-{top:.5f}"),
                cfg=cfg))

    # Strategy B — sweep and reclaim, only after a subsequent structure event
    # confirms the reversal side. A sweep alone is not an entry trigger.
    try:
        pools = liquidity_pools(m5, lookback=min(240, len(m5)))
    except (ValueError, TypeError, IndexError, KeyError):
        pools = []
    for pool in pools[:12]:
        direction = 1 if pool.get("side") == "sell_side" else -1
        # A confirmed first break vetoes fading it: a sweep in the
        # break's path is the reversal breaking through the pool,
        # not a liquidity grab to fade.
        if overturn and direction == -overturn:
            continue
        level = float(pool.get("level", 0.0) or 0.0)
        if level <= 0:
            continue
        try:
            sweep = detect_sweep(m5, level, direction=direction, atr=atr)
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        if not sweep.get("present"):
            continue
        pos = int(sweep.get("bar_index", -1))
        if pos < 0 or pos >= len(m5):
            continue
        sweep_ts = _utc(m5.index[pos])
        # No age check: detect_sweep only sees the last 5 bars, so
        # a detected sweep is at most 25 minutes old by
        # construction — the 45-minute check could never fire and
        # only misled readers into thinking sweeps expire.
        if now_ts < sweep_ts:
            continue
        # The confirm must FOLLOW the sweep (structural order).
        # The old <= 6-bar bound is gone: it was vacuous too (a
        # sweep in the last 5 bars and a confirm in the 18-bar
        # recent-events list can be at most 4 bars apart), and a
        # sweep confirmed late is still a sweep.
        confirms = [e for e in events if e["direction"] == direction
                    and e["event_pos"] >= pos]
        if not confirms:
            continue
        ev = confirms[-1]
        wick = float(sweep.get("invalidation") or sweep.get("wick") or level)
        stop = wick - _cfg_num("stop_buffer_atr", 0.15) * atr if direction > 0 \
            else wick + _cfg_num("stop_buffer_atr", 0.15) * atr
        band = _cfg_num("trigger_band_atr", 0.08) * atr
        setups.append(_setup_payload(
            symbol=symbol, strategy="sweep_reclaim", direction=direction,
            formation_ts=sweep_ts, now=now_ts, level=level,
            zone_low=level - band, zone_high=level + band, stop=stop,
            structure_ts=ev["event_ts"], context_direction=context_dir,
            atr_m5=atr,
            description=(f"M5 confirmed {('sell-side' if direction > 0 else 'buy-side')} "
                         f"sweep at {level:.5f}; {ev['kind']} confirms reclaim"),
            cfg=cfg))

    # Strategy C — broken-level retest, independent of the FVG family. The
    # higher context aligns the setup; tick reaction, not a later candle close,
    # supplies the actual trigger. Arms in the bias direction (context_dir):
    # the confirmed-reversal direction when a first break overturns the
    # stale M15 swing read.
    if context_dir in (-1, 1):
        # Every recent event arms (bounded to the 18-bar
        # recent-events list): a break that printed 50 minutes ago
        # and has not been retested is still a level waiting for
        # its retest (survey finding 1.6).  Only a future-dated
        # event (a data error) is refused.
        for ev in events:
            if ev["direction"] != context_dir:
                continue
            formed = ev["event_ts"] + pd.Timedelta(minutes=5)
            if now_ts < formed:
                continue
            level = float(ev["ref_high"] if context_dir > 0
                          else ev["ref_low"])
            band = _cfg_num("trigger_band_atr", 0.08) * atr
            stop = float(ev["invalidation"]) - _cfg_num("stop_buffer_atr", 0.15) * atr \
                if context_dir > 0 else \
                float(ev["invalidation"]) + _cfg_num("stop_buffer_atr", 0.15) * atr
            desc = (f"M5 {ev['kind']} of {level:.5f}; "
                    "waiting for a live retest and reclaim")
            if overturn_kind:
                desc += f"; {overturn_kind} reversal overrides M15 bias"
            setups.append(_setup_payload(
                symbol=symbol, strategy="breakout_retest",
                direction=context_dir, formation_ts=formed, now=now_ts,
                level=level, zone_low=level - band, zone_high=level + band,
                stop=stop, structure_ts=ev["event_ts"],
                context_direction=context_dir, atr_m5=atr,
                description=desc, cfg=cfg))

    # Same strategy + same structure identity can be found via multiple
    # detectors. Keep only the first deterministic representation.
    unique: dict[str, dict] = {}
    for setup in sorted(setups, key=lambda x: (x["formation_ts"], x["setup_id"])):
        unique.setdefault(setup["setup_id"], setup)
    # The active cap is a per-scan triage bound on how many setups
    # the sleeve watches at once (survey finding 1.6) — it keeps
    # the NEAREST levels to the last M5 close, not the newest: a
    # live level is the one price is about to test, and an old
    # level price has returned to is more live than a fresh one
    # far away.  Dropped setups are returned on .dropped so the
    # engine journals them (setup_dropped, reason setup.active_cap)
    # — a level that re-arms on the next scan if its structure is
    # still in the frames and price moved toward it.
    _last_close = float(m5["close"].iloc[-1])
    _ranked = sorted(unique.values(), key=lambda x: (
        abs(float(x["level"]) - _last_close), x["formation_ts"],
        x["setup_id"]))
    final = _BuiltSetups(_ranked[:int(_cfg_num("max_active_setups", 40))])
    final.dropped = _ranked[int(_cfg_num("max_active_setups", 40)):]
    if _cfg_field(cfg, "multi_target_planning_enabled", True) is True:
        # Continuation-target planning (owner approval 2026-11-04):
        # the FULL structural objective hierarchy is fixed HERE, at
        # creation, from the structure that created the setup.  The
        # touch-time planner prices these objectives and no others —
        # it can never reach for a level the setup was not born with.
        for setup in final:
            setup["target_hierarchy"] = _target_hierarchy(
                m5, int(setup["direction"]), float(setup["zone_low"]),
                float(setup["zone_high"]), atr=atr,
                min_separation_atr=_cfg_num("min_objective_separation_atr", 1.0),
                # The HTF objective rides the creation frames: M15
                # is already freshness-gated for the whole scan; H1
                # only when its last close is fresh (a stale H1
                # contributes no levels rather than stale ones).
                # The runner hands the sleeve the full stack frames
                # (D1/H4/H1/M15/M30/M5) — until this lane the sleeve
                # read only M1/M5/M15, so the H1 levels the setup
                # was playing toward were never in its hierarchy.
                m15=m15, h1=_fresh_h1_frame(frames, now_ts, cfg))
    return final


def _htf_swings(frame: pd.DataFrame, direction: int, edge: float,
                timeframe: str) -> list[dict]:
    """Confirmed window-3 swings on a higher timeframe beyond the
    zone edge, nearest first.

    The same detector as the M5 hierarchy (``find_swings(..., 3)``),
    so an HTF level is the same kind of object as an M5 level — a
    named swing with a timestamp — never an ATR multiple or an
    invented distance.  ``[]`` when the frame is absent or too short
    to confirm a swing.
    """
    direction = _direction(direction)
    edge = _price(edge)
    frame = _snapshot_frame(frame)
    if direction == 0 or edge is None or frame is None \
            or len(frame) < 2 * 3 + 1:
        return []
    try:
        highs, lows = find_swings(frame["high"].to_numpy(dtype=float),
                                  frame["low"].to_numpy(dtype=float), 3)
    except (ValueError, TypeError, IndexError, KeyError):
        return []
    pool = highs if direction > 0 else lows
    side = "high" if direction > 0 else "low"
    found = [(int(pos), _price(price)) for pos, price in pool
             if _price(price) is not None
             and (_price(price) > edge if direction > 0
                  else _price(price) < edge)]
    found.sort(key=lambda item: item[1], reverse=direction < 0)
    return [{
        "price": price,
        "timeframe": timeframe,
        "source": f"{timeframe.lower()}_swing_{side}",
        "swing_ts": (_utc(frame.index[pos]).isoformat()
                     if 0 <= pos < len(frame) else None),
    } for pos, price in found]


def _targets_from_structure(m5: pd.DataFrame, direction: int,
                            entry: float) -> list[float]:
    """Opposing structural levels beyond the entry, nearest first.

    TP1 is the nearest opposing swing; TP2 the next one out.  The
    runner leg beyond TP2 is open (no structural level) by design.
    """
    direction = _direction(direction)
    entry = _price(entry)
    m5 = _snapshot_frame(m5)
    if direction == 0 or entry is None or m5 is None:
        return []
    try:
        highs, lows = find_swings(m5["high"].to_numpy(dtype=float),
                                  m5["low"].to_numpy(dtype=float), 3)
        levels = sorted(
            (_price(p) for _, p in (highs if direction > 0 else lows)
             if _price(p) is not None
             and (_price(p) > entry if direction > 0
                  else _price(p) < entry)),
            reverse=direction < 0)
        if levels:
            return levels
    except (ValueError, TypeError, IndexError, KeyError):
        pass
    recent = m5.tail(60)
    if direction > 0:
        candidates = recent.loc[recent["high"] > entry, "high"]
        return [float(candidates.min())] if len(candidates) else []
    candidates = recent.loc[recent["low"] < entry, "low"]
    return [float(candidates.max())] if len(candidates) else []


def _target_from_structure(m5: pd.DataFrame, direction: int,
                           entry: float) -> float | None:
    """Nearest confirmed opposing swing beyond the actual tick entry."""
    targets = _targets_from_structure(m5, direction, entry)
    return targets[0] if targets else None


def _target_hierarchy(m5: pd.DataFrame, direction: int,
                      zone_low: float, zone_high: float, *,
                      atr: float = 0.0,
                      min_separation_atr: float = 1.0,
                      m15: pd.DataFrame | None = None,
                      h1: pd.DataFrame | None = None) -> list[dict]:
    """The setup's FULL structural objective hierarchy at creation.

    Every confirmed opposing swing STRICTLY beyond the trade-side
    zone edge (above ``zone_high`` for a long, below ``zone_low``
    for a short), nearest first.  The zone edge is the anchor — an
    objective inside the entry zone is the entry's own noise, never
    an objective (the Nov 4 Exhibit B failure priced a "target"
    inside the zone it was entering).  Each objective traces to a
    swing in the creation frame; NOTHING is derived from distances,
    ATR multiples or R thresholds, so no target can be invented to
    satisfy a floor — prices are only ever DROPPED, never created.

    DISTINCT levels only (owner refinement 2026-12-07): the raw
    swing list collapses to structural levels — a swing counts as
    a new objective only when it sits at least
    ``min_separation_atr`` x ``atr`` from the last kept level.
    In a grinding market the raw list is hundreds of window-3
    swings 0.5 apart (the live trade's 372-leg ladder); those are
    one level re-priced, and the planner taking the nearest one as
    T1 is how a 2.5-point rung became the target of a setup whose
    move had ~10 points in it.  After the collapse the planner's
    first leg IS the setup's real objective: the nearest DISTINCT
    structural level.  With ``atr`` unknown (0.0) the collapse is
    off and every swing is kept, the old behaviour.
    The runner terminus beyond the last objective stays open by
    design (``runner: "open"`` on the candidate).

    HIGHER-TIMEFRAME ANCHOR (owner order 2026-12-08, ticket
    646323819): the ~10-point move the owner names is the next
    M15/H1 swing beyond the zone edge, which is not in the M5
    hierarchy at all — no M5-only rule can name it.  When ``m15``
    / ``h1`` frames are supplied, their confirmed window-3 swings
    beyond the edge join the hierarchy: the NEAREST across both
    timeframes is the anchor (``kind: "htf_anchor"``, role
    ``"htf_objective"``), further HTF swings ride behind it
    (``kind: "htf"``).  No record settles which timeframe outranks
    which, so nearest-across-both is the conservative pick — the
    closest real HTF level, never the furthest.  Each HTF level
    carries its provenance (``timeframe``, ``source``,
    ``swing_ts``) so the journal shows WHY that level is the
    target.  An M5 objective within one ATR of an HTF level is
    the same level re-priced: the HTF entry keeps it and the M5
    duplicate drops.  Zone edges are not sourced separately: the
    sleeve has no zone-store handle at creation, and the zones
    themselves are built from these swings — the swing IS the
    level the zone edge names.

    Fallback mirrors the legacy target search (recent-window
    extreme) when no confirmed swing exists beyond the edge.
    """
    direction = _direction(direction)
    m5 = _snapshot_frame(m5)
    if direction == 0 or m5 is None:
        return []
    edge = _price(zone_high) if direction > 0 else _price(zone_low)
    if edge is None:
        return []
    found: list[tuple[int, float]] = []
    try:
        highs, lows = find_swings(m5["high"].to_numpy(dtype=float),
                                  m5["low"].to_numpy(dtype=float), 3)
        pool = highs if direction > 0 else lows
        found = [(int(pos), _price(price)) for pos, price in pool
                 if _price(price) is not None
                 and (_price(price) > edge if direction > 0
                      else _price(price) < edge)]
        found.sort(key=lambda item: item[1], reverse=direction < 0)
    except (ValueError, TypeError, IndexError, KeyError):
        found = []
    _atr = _num(atr)
    _sep = _num(min_separation_atr)
    min_sep = (_sep * _atr if _atr is not None and _sep is not None
               and _atr > 0 and _sep >= 0 else 0.0)
    if not math.isfinite(min_sep):
        min_sep = 0.0
    if min_sep > 0 and found:
        kept: list[tuple[int, float]] = []
        for pos, price in found:
            if not kept or abs(price - kept[-1][1]) >= min_sep:
                kept.append((pos, price))
        found = kept
    objectives: list[dict] = []
    for rank, (pos, price) in enumerate(found, start=1):
        objectives.append({
            "rank": rank,
            "role": ("tp1" if rank == 1 else
                     "tp2" if rank == 2 else "continuation"),
            "price": float(price),
            "source": ("m5_swing_high" if direction > 0
                       else "m5_swing_low"),
            "swing_ts": (_utc(m5.index[pos]).isoformat()
                         if 0 <= pos < len(m5) else None),
        })
    if not objectives:
        recent = m5.tail(60)
        column = "high" if direction > 0 else "low"
        beyond = recent.loc[(recent[column] > edge if direction > 0
                             else recent[column] < edge), column]
        if len(beyond):
            price = _price(beyond.min() if direction > 0
                           else beyond.max())
            if price is not None:
                extreme_label = (beyond.idxmin() if direction > 0
                                 else beyond.idxmax())
                objectives = [{
                    "rank": 1, "role": "tp1", "price": price,
                    "source": ("recent_extreme_high"
                               if direction > 0
                               else "recent_extreme_low"),
                    "swing_ts": _utc(extreme_label).isoformat()}]
    # Higher-timeframe anchor: the next M15/H1 swing beyond the
    # edge is the setup's real objective.  HTF levels collapse
    # among themselves by the same ATR rule, then keep their level
    # against the M5 list — an M5 objective within one ATR of an
    # HTF level is the same level re-priced, and the HTF entry
    # (with its provenance) is the one that stays.
    htf_levels: list[dict] = []
    for _frame, _tf in ((m15, "M15"), (h1, "H1")):
        htf_levels.extend(_htf_swings(_frame, direction, edge, _tf))
    if htf_levels:
        htf_levels.sort(key=lambda o: o["price"],
                        reverse=direction < 0)
        if min_sep > 0:
            _kept_htf: list[dict] = []
            for _lvl in htf_levels:
                if not _kept_htf or abs(
                        _lvl["price"] - _kept_htf[-1]["price"]) >= min_sep:
                    _kept_htf.append(_lvl)
            htf_levels = _kept_htf
            objectives = [o for o in objectives
                          if all(abs(o["price"] - h["price"]) >= min_sep
                                 for h in htf_levels)]
        for _i, _lvl in enumerate(htf_levels):
            _lvl["kind"] = "htf_anchor" if _i == 0 else "htf"
            _lvl["role"] = ("htf_objective" if _i == 0
                            else "continuation")
        objectives = objectives + htf_levels
        objectives.sort(key=lambda o: o["price"],
                        reverse=direction < 0)
    # Exact duplicates are one level however the ATR read
    # went (a NaN ATR disabled the separation collapse and
    # the same HTF swing rode twice): keep the strongest
    # provenance per price.
    _rank_kind = {"htf_anchor": 0, "htf": 1, "m5": 2}
    _by_price: dict[float, dict] = {}
    for _obj in objectives:
        _kind = _obj.get("kind") or "m5"
        _prev = _by_price.get(_obj["price"])
        if _prev is None or _rank_kind.get(_kind, 3) \
                < _rank_kind.get(_prev.get("kind") or "m5", 3):
            _by_price[_obj["price"]] = _obj
    objectives = sorted(_by_price.values(),
                        key=lambda o: o["price"],
                        reverse=direction < 0)
    # One ranking for the merged hierarchy; every objective carries
    # its kind and timeframe so the planner (and the journal) can
    # tell an M5 leg from the HTF anchor without re-deriving it.
    for _rank, _obj in enumerate(objectives, start=1):
        _obj.setdefault("kind", "m5")
        _obj.setdefault("timeframe", "M5")
        _obj["rank"] = _rank
        if _obj["kind"] == "m5":
            _obj["role"] = ("tp1" if _rank == 1 else
                            "tp2" if _rank == 2 else "continuation")
    return objectives


def _plan_targets_impl(*, hierarchy_prices: list[float], direction: int,
                  entry_mid: float, spread: float, stop: float,
                  cfg: HotScalpConfig,
                  leg_kinds: list[str] | None = None,
                  htf_objective: dict | None = None) -> dict:
    """Price EVERY objective in the hierarchy at the zone touch.

    The legacy planner priced only the nearest level from the mid
    — a price nobody can trade at.  This planner prices from the
    ATTAINABLE entry (the executable side of the quote: ask for a
    long, bid for a short — the spread/slippage between the mid
    reference and the fill is paid there, and the exit half-spread
    comes off each leg's reward), against the setup's structural
    invalidation.  There IS a reward floor (owner order 2026-12-07,
    ticket 646323819): a leg is selectable only when its NET reward
    at the attainable entry is at least ``cfg.min_planned_net_rr``
    (1.50R) — the old rule selected the first leg with ANY net reward
    (survey finding 1.4), so a 0.94R leg became T1 and the sleeve
    paid a coin flip minus spread.  Legs that pay net but below the
    floor are ``rejected`` and the plan is ``blocked`` when no leg
    clears it, which terminates the setup through the existing
    candidate_blocked path.  The planned ladder is SEPARATED: rungs
    closer than ``cfg.min_ladder_step_r`` (1.0R) to the previous
    planned target are not separate structural levels — they drop
    out of ``planned_targets`` (the full ``legs`` table still prices
    every objective, for audit).  The system-wide cost gate at the
    order boundary (net-tp1-r >= 0.6, confluence.py) is now consulted
    by the promotion path in mt5_runner.py; it is the tripwire, the
    floor is the gate.

    HIGHER-TIMEFRAME ANCHOR (owner order 2026-12-08, ticket
    646323819): when the hierarchy carries an HTF objective
    (``leg_kinds`` marks it ``"htf_anchor"``, ``htf_objective``
    carries its provenance), the plan is anchored on it — the
    setup's real objective, the level the trade is sized around.
    The anchor is T1 when it clears the floor (``plan_kind``
    ``"htf_objective"``).  M5 legs never select while an anchor
    exists: they price for audit as ``"m5_leg"`` and never enter
    the ladder — the nearest-rung grab is not reintroduced through
    the back door.  A sub-floor or spent anchor CONTINUES to the
    next HTF level that clears the floor (``plan_kind``
    ``"continuation"``), exactly as the M5 planner continues past
    a sub-floor TP1 to TP2 — the anchor is the first HTF level,
    not a veto over the HTF levels behind it — and the plan blocks
    when no HTF level clears.  The ladder after the selected leg
    is HTF levels only, still >= 1.0R apart; with no further HTF
    level it is short (anchor + open runner), never a dense M5
    list.  With no anchor at all (``leg_kinds`` omitted, or no
    ``"htf_anchor"`` among them) the behaviour is the c4e1d892
    one: the first leg clearing the floor selects, M5-only, and
    the plan says so (``htf_status`` ``"no_htf_level"``).

    - ``exhausted``: no gross reward remains at the attainable
      entry (price already travelled to/past the objective);
    - ``rejected``: gross reward remains but the spread eats it —
      no net reward remains, so there is no trade on this leg — OR
      the leg pays net but below the planned-objective floor;
    - ``m5_leg``: an M5 structural leg in an anchored plan —
      priced for audit, never selectable, never a ladder rung;
    - ``selected``: the first leg whose net reward clears the floor
      — the planned objective; later legs that clear it are
      ``viable``.

    Net R/R is monotonic along the hierarchy (same risk, growing
    reward), so the first leg clearing the floor is the honest plan:
    TP1 when TP1 still clears it, the continuation objective when it
    does not.
    No leg's price ever comes from anywhere but the hierarchy the
    setup was created with.
    """
    # Strict validation (geo4): bool/string/NaN/inf/huge/
    # epsilon geometry, a negative spread, a corrupt config
    # or a forged HTF anchor never plan — the plan blocks
    # with the defect on the legs, never coerces.
    _restore13 = _pin_restore
    _pin = _pin_snapshot(_HS_PINNED)
    d = _direction(direction)
    mid = _price(entry_mid)
    stop_f = _price(stop)
    spread_f = _num(spread)
    # cfg fields read exactly once (geo6b): a flipping
    # property cannot validate at the 1.50R floor and plan
    # at a claimed lower one.
    _floor_raw = _cfg_field(cfg, "min_planned_net_rr", 1.50)
    floor = _num(_floor_raw)
    floor_e = _exact_frac(_floor_raw)
    step_r = _num(_cfg_field(cfg, "min_ladder_step_r", 1.0))
    min_net_rr = _num(_cfg_field(
        cfg, "min_net_reward_risk", 1.20))
    # Descriptor flipping after the first probe (geo13b):
    # a cfg field telling two truths is corrupt.
    _cfg_flip13 = False
    for _fname13, _fdefault13, _fseen13 in (
            ("min_planned_net_rr", 1.50, _floor_raw),
            ("min_ladder_step_r", 1.0,
             _cfg_field(cfg, "min_ladder_step_r", 1.0)),
            ("enabled", True,
             _cfg_field(cfg, "enabled", True))):
        _again13 = _cfg_field(cfg, _fname13, _fdefault13)
        if _again13 is not _fseen13 and _again13 != _fseen13:
            _cfg_flip13 = True
    # Config restore shapes the writer cannot produce
    # (geo10b): enabled must be exactly True — "false"/1
    # restored dress planned as if enabled.
    cfg_ok = isinstance(cfg, HotScalpConfig) \
        and _cfg_field(cfg, "enabled", True) is True \
        and floor is not None and 0 < floor <= 100 \
        and step_r is not None and 0 < step_r <= 100
    if floor is None or not 0 < floor <= 100:
        floor = 1.50
    if step_r is None or not 0 < step_r <= 100:
        step_r = 1.0
    corrupt = _cfg_flip13 or not cfg_ok or d == 0 \
        or mid is None \
        or stop_f is None or spread_f is None \
        or spread_f < 0 or spread_f > _PRICE_MAX \
        or (mid is not None and spread_f is not None
            and spread_f > mid)
    entry = (mid + d * spread_f / 2.0
             if mid is not None and spread_f is not None
             and d != 0 else (mid or 0.0))
    risk = ((entry - stop_f) * d
            if stop_f is not None and d != 0 else 0.0)
    if not math.isfinite(entry) or entry <= 0 \
            or entry > _PRICE_MAX or not math.isfinite(risk) \
            or risk <= 0 or (mid is not None
                             and risk <= mid * _RISK_REL_MIN):
        corrupt = True
        risk = risk if math.isfinite(risk) and risk > 0 else 0.0
    # Snapshot exact geometry BEFORE the hierarchy container
    # runs (geo9b): a hierarchy generator mutating the shared
    # stop Fraction pair mid-scan repriced risk after the
    # float validation.  Anchor provenance likewise (geo10b):
    # the generator mutating the anchor-price Fraction to
    # match the hierarchy forged the provenance check.
    _mid_e0, _stop_e0, _spread_e0 = (_exact_frac(entry_mid),
                                     _exact_frac(stop),
                                     _exact_frac(spread))
    _anchor_src0 = _stored_dict(htf_objective) or {}
    _anchor_snap = {
        "price": _price(_anchor_src0.get("price")),
        "timeframe": str.__str__(_anchor_src0["timeframe"])
        if isinstance(_anchor_src0.get("timeframe"), str)
        else _anchor_src0.get("timeframe"),
        "source": str.__str__(_anchor_src0["source"])
        if isinstance(_anchor_src0.get("source"), str)
        else _anchor_src0.get("source"),
        "swing_ts": str.__str__(_anchor_src0["swing_ts"])
        if isinstance(_anchor_src0.get("swing_ts"), str)
        else _anchor_src0.get("swing_ts"),
    }
    # Anchor synonym dissent (geo11b): side=/bias= opposite
    # direction, a dissenting entry/trigger level, or an
    # unconfirmed confirmation candle beside the anchor
    # planned on the anchor as if it agreed.
    if htf_objective is not None:
        def _verdict13_texts(v, depth=0):
            if depth > 4:
                return []
            if isinstance(v, str):
                return [str.__str__(v)]
            if isinstance(v, dict):
                snap = _stored_dict(v) or {}
                out = []
                for kk, vv in snap.items():
                    if _affix_core(kk) in _VERDICT_CORES:
                        out += _verdict13_texts(vv, depth + 1)
                    elif isinstance(vv, str):
                        out.append(kk)
                        out += _verdict13_texts(vv, depth + 1)
                return out[:101]
            if isinstance(v, (list, tuple, set, frozenset)):
                items = _stored_items(v)
                if items is None:
                    items = list(set.__iter__(v)) \
                        if isinstance(v, set) else list(
                            frozenset.__iter__(v))
                out = []
                for item in items[:101]:
                    out += _verdict13_texts(item, depth + 1)
                return out[:101]
            if v is not None and not isinstance(
                    v, (bool, int, float, bytes)):
                out = []
                for _walk13 in range(2):
                    try:
                        iterator = iter(v)
                    except Exception:  # noqa: BLE001
                        return ["invalid"]
                    for _ in range(101):
                        try:
                            item = next(iterator)
                        except StopIteration:
                            break
                        except Exception:  # noqa: BLE001
                            out.append("invalid")
                            break
                        _restore13(_pin)
                        out += _verdict13_texts(
                            item, depth + 1)
                return out[:101]
            return []

        for _k in list(_anchor_src0):
            if d in (1, -1) and \
                    _embedded13_dissent(_k, d):
                corrupt = True
            if _affix_core(_k) in _DIRECTION_CORES:
                _av = _anchor_src0.get(_k)
                if _av is None:
                    continue
                _aw = _direction(_av)
                if _aw == 0 and isinstance(_av, str):
                    _words13 = {
                        "long": 1, "buy": 1, "bullish": 1,
                        "short": -1, "sell": -1,
                        "bearish": -1}
                    _aw = _words13.get(_fold13_plain(_av), 0)
                    if _aw == 0 and any(
                            _words13.get(cand) == -d
                            for cand in _fold13_candidates(_av)):
                        corrupt = True
                if _num(_av) == 0.0:
                    continue
                if _aw != d:
                    corrupt = True
        for _k, _v in _anchor_src0.items():
            if _affix_core(_k) in _LEVEL_CORES:
                _lv = _price(_v)
                if _lv is None or _anchor_snap["price"] is None \
                        or _lv != _anchor_snap["price"]:
                    corrupt = True
            if _affix_core(_k) in (
                    "confirmation_candle", "confirmed") \
                    and _v is False:
                corrupt = True
            if _affix_core(_k) in _VERDICT_CORES and any(
                    _phrase_dissent(_t) or (
                        d in (1, -1) and
                        _embedded13_dissent(_t, d))
                    for _t in _verdict13_texts(_v)):
                corrupt = True
        _restore13(_pin)
    # Hierarchy: bounded consumption, each element snapshot
    # AT YIELD (geo10b) — an element yielded sub-floor then
    # mutated to a clearing price selected on the claim.
    _price_snap: list = []
    stored_prices = _stored_items(hierarchy_prices)
    if stored_prices is not None:
        for _v in stored_prices:
            _price_snap.append((_price(_v), _exact_frac(_v)))
            if len(_price_snap) > _MAX_HIERARCHY:
                corrupt = True
                break
        _price_snap = _price_snap[:_MAX_HIERARCHY]
    elif isinstance(hierarchy_prices, (str, bytes, dict)):
        corrupt = True
    else:
        try:
            for _v in iter(hierarchy_prices):
                _restore13(_pin)
                _price_snap.append((_price(_v), _exact_frac(_v)))
                if len(_price_snap) > _MAX_HIERARCHY:
                    corrupt = True
                    break
            # Second walk (geo13b): a hierarchy container
            # flipping its prices is corrupt evidence.
            _again13 = []
            for _v in iter(hierarchy_prices):
                _restore13(_pin)
                _again13.append((_price(_v), _exact_frac(_v)))
                if len(_again13) > _MAX_HIERARCHY:
                    corrupt = True
                    break
            if _again13 and _again13 != _price_snap:
                corrupt = True
            _price_snap = _price_snap[:_MAX_HIERARCHY]
        except TypeError:
            _price_snap = [(_price(hierarchy_prices),
                            _exact_frac(hierarchy_prices))]
            corrupt = True
        except Exception:  # noqa: BLE001 - hostile iterable
            corrupt = True
            _price_snap = _price_snap or [(None, None)]
    raw_prices = _price_snap
    prices = [v for v, _e in _price_snap]
    if any(v is None for v in prices):
        corrupt = True
    if mid is not None and (
            any(v is not None and not mid * 0.5 <= v <= mid * 2.0
                for v in prices)
            or (stop_f is not None
                and not mid * 0.5 <= stop_f <= mid * 2.0)):
        # Foreign-scale objective/stop (geo9b): a factor-100
        # hierarchy level selected as a planned target on
        # another instrument's scale.
        corrupt = True
    # The anchor rides the kinds, not a position: a stored
    # hierarchy from before this lane carries no kinds at
    # all, and a length-mismatched kinds list is a caller
    # bug — both fall back to M5-only.  Unknown kinds or
    # multiple anchors are corrupt, never selectable.
    kinds = ["m5"] * len(raw_prices)
    stored_kinds = _stored_items(leg_kinds)
    if stored_kinds is None and leg_kinds is not None \
            and not isinstance(leg_kinds, (str, bytes, dict,
                                           set, frozenset)):
        # Kinds generator (geo10b): the anchor dissent inside
        # it binds — bounded consumption, each kind snapshot
        # at yield; truncation/dying is corrupt, blocked.
        try:
            stored_kinds = []
            for _k in iter(leg_kinds):
                _restore13(_pin)
                stored_kinds.append(
                    str.__str__(_k) if isinstance(_k, str)
                    else _k)
                if len(stored_kinds) > 10000:
                    stored_kinds = None
                    break
            if stored_kinds is not None:
                _again13 = []
                for _k in iter(leg_kinds):
                    _restore13(_pin)
                    _again13.append(
                        str.__str__(_k)
                        if isinstance(_k, str) else _k)
                    if len(_again13) > 10000:
                        _again13 = None
                        break
                if _again13 and _again13 != stored_kinds:
                    stored_kinds = None
        except Exception:  # noqa: BLE001 - dying container
            stored_kinds = None
    if stored_kinds is not None \
            and len(stored_kinds) == len(raw_prices):
        # Stored kind text only (geo6b): iteration claiming
        # an HTF anchor over stored m5 kinds, or a str
        # subclass claiming "htf_anchor", never anchors.
        kinds_s = [_fold_kind(k) if isinstance(k, str) else None
                   for k in stored_kinds]
        if all(k in ("m5", "htf", "htf_anchor")
               for k in kinds_s) \
                and kinds_s.count("htf_anchor") <= 1:
            kinds = kinds_s
        else:
            corrupt = True
    elif leg_kinds is not None:
        # Truncated/overlong kinds (geo8b): lost anchor
        # evidence is corrupt, never an M5-only licence for
        # the near leg to select over the HTF objective.
        corrupt = True
    _restore13(_pin)
    pairs = [(price, kind, exact)
             for (price, exact), kind
             in zip(raw_prices, kinds)]
    mid_e, stop_e, spread_e = _mid_e0, _stop_e0, _spread_e0
    entry_e = (mid_e + d * spread_e / 2
               if mid_e is not None and spread_e is not None
               and d != 0 else None)
    risk_e = ((entry_e - stop_e) * d
              if entry_e is not None and stop_e is not None
              and d != 0 else None)
    # Exact per leg (geo8b): duplicate float prices with
    # different dress each judge their own exact value.
    if not corrupt:
        # Nearest-first, kinds riding their prices: an
        # unsorted hierarchy must not skip the nearer
        # clearing leg for a farther one.
        pairs.sort(key=lambda pk: (pk[0] - mid) * d)
    anchor_idx = next((i for i, (_, k, _r) in enumerate(pairs)
                       if k == "htf_anchor"), None)
    anchor = None
    if anchor_idx is not None:
        src = _anchor_snap
        tf_raw = src.get("timeframe")
        # Respelled clock/provenance binds (geo9b): "Ml5" /
        # "m15_sw1ng_h1gh" spell the M15 anchor they dress.
        _tf_minutes = _clock_minutes(tf_raw)
        tf = {15: "M15", 60: "H1"}.get(_tf_minutes)
        source_raw = src.get("source")
        source = _fold_kind(source_raw) \
            if isinstance(source_raw, str) else None
        if source is not None:
            source = source.replace("sw1ng", "swing") \
                .replace("h1gh", "high")
        swing_ts = src.get("swing_ts")
        if isinstance(swing_ts, str):
            swing_ts = str.__str__(swing_ts)
            if _secret_shaped(swing_ts):
                swing_ts = "<redacted>"
        expected_source = (
            f"{tf.lower()}_swing_"
            f"{'high' if d > 0 else 'low'}"
            if tf in ("M15", "H1") else None)
        if src.get("price") is None \
                or src.get("price") != pairs[anchor_idx][0] \
                or expected_source is None \
                or source != expected_source \
                or not (swing_ts is None
                        or (isinstance(swing_ts, str)
                            and len(swing_ts) <= 64)):
            corrupt = True  # forged anchor provenance
        else:
            anchor = {"price": pairs[anchor_idx][0],
                      "timeframe": tf, "source": source,
                      "swing_ts": swing_ts}
    legs: list[dict] = []
    planned_rank: int | None = None
    for rank, (price, kind, raw_exact) in enumerate(pairs, start=1):
        if corrupt or price is None:
            gross = net_reward = net_rr = 0.0
            verdict = "rejected"
            reason = ("corrupt plan geometry (entry/stop/"
                      "spread/direction/config/hierarchy/"
                      "anchor unreadable) — blocked, "
                      "nothing coerced")
        else:
            gross = (price - entry) * d
            net_reward = gross - spread_f / 2.0
            net_rr = net_reward / risk if risk > 0 else 0.0
            if not math.isfinite(net_rr):
                net_rr = 0.0
            if kind == "m5" and anchor_idx is not None:
                verdict = "m5_leg"
                reason = ("M5 structural leg, priced for audit — "
                          "the plan is anchored on HTF levels; "
                          "an M5 leg never selects while an "
                          "HTF objective exists (owner order "
                          "2026-12-08)")
            elif gross <= 0:
                verdict = "exhausted"
                reason = ("no reward remains at the attainable "
                          "entry — price already reached this "
                          "objective")
            elif net_reward <= 0:
                verdict = "rejected"
                reason = ("no net reward remains at the "
                          "attainable entry — the spread eats "
                          "the gross reward")
            elif (raw_exact is not None
                    and entry_e is not None
                    and spread_e is not None
                    and risk_e is not None and risk_e > 0
                    and floor_e is not None
                    and (raw_exact - entry_e) * d
                    - spread_e / 2 < floor_e * risk_e) or (
                    raw_exact is None
                    and net_rr < floor):
                verdict = "rejected"
                reason = (f"pays net reward {net_rr:.2f}R but "
                          f"below the {floor:.2f}R "
                          "planned-objective floor (owner "
                          "order 2026-12-07)")
            elif planned_rank is None:
                verdict = "selected"
                planned_rank = rank
                reason = ("first objective whose remaining "
                          "reward clears the planned-objective "
                          "floor at the attainable entry")
            else:
                verdict = "viable"
                reason = "also clears the floor; rides behind the plan"
        legs.append({
            "rank": rank,
            "role": ("tp1" if rank == 1 else
                     "tp2" if rank == 2 else "continuation"),
            "price": price,
            "kind": kind,
            "remaining_reward": gross,
            "net_reward": net_reward,
            "net_rr": net_rr,
            "verdict": verdict,
            "reason": reason,
        })
    if not legs:
        plan_kind = "no_target"
    elif planned_rank is None:
        plan_kind = "blocked"
    elif legs[planned_rank - 1]["kind"] == "htf_anchor":
        plan_kind = "htf_objective"
    elif planned_rank == 1:
        plan_kind = "standard"
    else:
        plan_kind = "continuation"
    planned = (legs[planned_rank - 1]
               if planned_rank is not None else None)
    planned_targets: list[float] = []
    if planned_rank is not None:
        step = step_r * risk
        last_kept: float | None = None
        for leg in legs[planned_rank - 1:]:
            if anchor_idx is not None and \
                    leg["kind"] not in ("htf_anchor", "htf"):
                continue
            price = leg["price"]
            if last_kept is None or \
                    (price - last_kept) * d >= step:
                planned_targets.append(price)
                last_kept = price
    if anchor is None:
        htf_status = "no_htf_level"
        htf_reason = (f"no M15/H1 swing beyond the zone edge — "
                      f"M5-only plan under the {floor:.2f}R floor")
    else:
        _anchor_leg = legs[anchor_idx]
        _anchor_tf = anchor.get("timeframe") or "HTF"
        _anchor_src = anchor.get("source") or "swing"
        if _anchor_leg["verdict"] == "selected":
            htf_status = "anchored"
            htf_reason = (f"HTF objective "
                          f"{_anchor_leg['price']:.5f} "
                          f"({_anchor_tf} {_anchor_src}) anchors "
                          f"the plan at "
                          f"{_anchor_leg['net_rr']:.2f}R net")
        elif _anchor_leg["verdict"] == "exhausted":
            htf_status = "anchor_exhausted"
            htf_reason = (f"HTF objective "
                          f"{_anchor_leg['price']:.5f} "
                          f"({_anchor_tf} {_anchor_src}) is "
                          "spent — price already reached it")
        elif _anchor_leg["net_rr"] > 0:
            htf_status = "anchor_below_floor"
            htf_reason = (f"HTF objective "
                          f"{_anchor_leg['price']:.5f} "
                          f"({_anchor_tf} {_anchor_src}) pays "
                          f"{_anchor_leg['net_rr']:.2f}R net, "
                          f"below the {floor:.2f}R floor")
        else:
            htf_status = "anchor_no_net"
            htf_reason = (f"HTF objective "
                          f"{_anchor_leg['price']:.5f} "
                          f"({_anchor_tf} {_anchor_src}) pays "
                          "no net reward at the attainable entry")
    return {
        "entry_attainable": entry,
        "entry_reference_mid": mid if mid is not None else 0.0,
        "risk": risk,
        "spread": spread_f if spread_f is not None
                  and spread_f >= 0 else 0.0,
        "min_net_reward_risk": min_net_rr or 0.0,
        "min_planned_net_rr": floor,
        "min_ladder_step_r": step_r,
        "legs": legs,
        "planned_objective": (planned["price"] if planned
                              else None),
        "planned_rank": planned_rank,
        "plan_kind": plan_kind,
        "planned_targets": planned_targets,
        "runner": "open",
        "htf_objective": anchor,
        "htf_status": htf_status,
        "htf_reason": htf_reason,
    }


def _plan_targets(*, hierarchy_prices: list[float], direction: int,
                  entry_mid: float, spread: float, stop: float,
                  cfg: HotScalpConfig,
                  leg_kinds: list[str] | None = None,
                  htf_objective: dict | None = None) -> dict:
    """Public planner: globals pinned (geo12b) against
    callback rebinding mid-judgement."""
    _restore13 = _pin_restore
    pin = _pin_snapshot(_HS_PINNED)
    try:
        return _plan_targets_impl(
            hierarchy_prices=hierarchy_prices,
            direction=direction, entry_mid=entry_mid,
            spread=spread, stop=stop, cfg=cfg,
            leg_kinds=leg_kinds, htf_objective=htf_objective)
    finally:
        _restore13(pin)


class HotScalpResearchEngine:
    """Persistent, multi-process-safe candidate evaluator."""

    def __init__(self, store: SetupStore, cfg: HotScalpConfig | None = None,
                 *, instance_id: str | None = None):
        self.store = store
        self.cfg = cfg or HotScalpConfig()
        self.instance_id = instance_id or uuid.uuid4().hex
        self._last_setup_scan_key: tuple[str | None, str | None] | None = None
        self._previous_mid: float | None = None
        self._forming_minute: pd.Timestamp | None = None
        self._forming_ohlc: dict[str, float] = {}
        # Setups currently deferred for a wide spread (survey
        # finding 1.3): one deferral event per episode, so the
        # journal records the deferral without flooding with one
        # event per tick.  An entry is cleared when the setup
        # promotes, invalidates, or is otherwise terminated — a
        # re-armed setup with the same stable id must not inherit
        # a stale episode.
        self._spread_deferred: set[str] = set()
        # Setups currently deferred for no opposing structure
        # (survey finding 1.5): same episode discipline as the
        # spread deferral.  A level with no target yet is not
        # deleted — it waits for a new bar to form a swing beyond
        # the zone edge, and invalidation still kills it.
        self._no_target_deferred: set[str] = set()
        # Setups already noted as stale (survey finding 1.6): the
        # staleness note fires once per setup, never per tick, and
        # never terminates it.  Cleared when the setup terminates
        # or its claim succeeds — a refused claim returns it to
        # touched and must not re-note.
        self._stale_noted: set[str] = set()
        # Weak-reaction skips already journaled, keyed by setup to
        # the forming minute they were noted in (survey finding
        # 1.6): one trigger_skipped event per setup per minute,
        # never one per tick.  Cleared when the setup terminates
        # or its claim succeeds.
        self._weak_reaction_logged: dict[str, str] = {}
        self._restore_blocked_noted: set[str] = set()

    def _update_live_m1(self, now: pd.Timestamp, mid: float) -> None:
        minute = now.floor("min")
        if self._forming_minute != minute:
            self._forming_minute = minute
            self._forming_ohlc = {"open": mid, "high": mid,
                                  "low": mid, "close": mid}
        else:
            self._forming_ohlc["high"] = max(self._forming_ohlc["high"], mid)
            self._forming_ohlc["low"] = min(self._forming_ohlc["low"], mid)
            self._forming_ohlc["close"] = mid

    def on_tick(self, *, symbol: str, tick: dict, frames: dict[str, pd.DataFrame],
                now: Any = None) -> list[dict]:
        """Process one live tick; returns only lifecycle events/candidates."""
        # Config restore dress (geo10b): enabled must be
        # exactly True — "false"/1 never runs the sleeve.
        if _cfg_field(self.cfg, "enabled", True) is not True:
            return []
        events: list[dict] = []
        try:
            now_ts = _utc(now if now is not None else tick.get("time"))
            mid = float(tick.get("mid"))
            if not math.isfinite(mid) or mid <= 0:
                return []
            self._update_live_m1(now_ts, mid)
            m1, m5, m15 = (frames.get("M1"), frames.get("M5"),
                           frames.get("M15"))
            missing_tfs = [tf for tf, frame in (("M1", m1), ("M5", m5), ("M15", m15))
                           if frame is None or not len(frame)]
            if missing_tfs:
                self._previous_mid = mid
                return [{"event": "scan_degraded",
                         "reason_code": "data.missing_timeframe",
                         "reason": "Hot Scalp scan withheld because required bars are missing",
                         "missing_timeframes": missing_tfs,
                         "execution_authority": "none"}]
            fresh1, age1 = _fresh(m1, "M1", now_ts, self.cfg.fresh_m1_seconds)
            fresh5, age5 = _fresh(m5, "M5", now_ts, self.cfg.fresh_m5_seconds)
            fresh15, age15 = _fresh(m15, "M15", now_ts, self.cfg.fresh_m15_seconds)
            if not (fresh1 and fresh5 and fresh15):
                self._previous_mid = mid
                # Do not age/invalidate setups using stale market data.
                return [{"event": "scan_degraded", "reason_code": "data.stale",
                         "reason": "Hot Scalp scan withheld: M1/M5/M15 data stale",
                         "freshness_seconds": {"M1": age1, "M5": age5, "M15": age15}}]

            scan_key = (str(_utc(m5.index[-1])), str(_utc(m15.index[-1])))
            if self._last_setup_scan_key != scan_key:
                _built = build_hot_scalp_setups(symbol, frames, now_ts, self.cfg)
                # The cap drops are journaled, never silent (survey
                # finding 1.6): each dropped setup gets one
                # setup_dropped event with its distance from the
                # last M5 close, so the journal shows what the
                # triage kept and what it left behind.  A dropped
                # setup re-arms on the next scan if its structure
                # is still in the frames and price moved toward it.
                _last_close = float(m5["close"].iloc[-1])
                for _dropped in getattr(_built, "dropped", []):
                    _ev = {"event": "setup_dropped",
                           "setup_id": _dropped["setup_id"],
                           "reason_code": "setup.active_cap",
                           "level": float(_dropped["level"]),
                           "distance_to_last_close": abs(
                               float(_dropped["level"]) - _last_close),
                           "formation_ts": _dropped["formation_ts"]}
                    if self.store.write_event_once(
                            event_id=(f"cap_dropped:{_dropped['setup_id']}:"
                                      f"{_dropped['formation_ts']}"),
                            setup_id=_dropped["setup_id"],
                            event_type="setup_dropped",
                            now=now_ts.isoformat(), payload=_ev):
                        events.append(_ev)
                for setup in _built:
                    # Cost viability at ARMING (Nov 3 audit C): with
                    # the spread as it stands now, could the best
                    # fill inside this zone ever pass the friction
                    # invariant?  Best fill = the zone edge FARTHEST
                    # from the stop (largest honest stop distance).
                    # The estimate is recorded on the setup; the
                    # shared path's gate remains the only arbiter at
                    # order time — this only stops the desk from
                    # treating a structurally uneconomic zone as a
                    # live candidate in silence.
                    _bid, _ask = tick.get("bid"), tick.get("ask")
                    if _bid is not None and _ask is not None:
                        _spread = float(_ask) - float(_bid)
                        _best = max(
                            abs(float(setup["zone_low"])
                                - float(setup["stop"])),
                            abs(float(setup["zone_high"])
                                - float(setup["stop"])))
                        _ratio = (_spread / _best
                                  if _best > 0 else None)
                        setup["cost_viability"] = {
                            "spread_at_arm": _spread,
                            "best_stop_distance": _best,
                            "friction_ratio_best": _ratio,
                            "friction_limit": self.cfg.friction_limit,
                            "viable": bool(
                                _ratio is not None
                                and _ratio <= self.cfg.friction_limit),
                        }
                    result = self.store.arm(setup)
                    if result["inserted"]:
                        event_payload = {"event": "setup_armed", "setup": setup,
                                         "status": result["status"]}
                        inserted = self.store.write_event_once(
                            event_id=f"armed:{setup['setup_id']}",
                            setup_id=setup["setup_id"], event_type="setup_armed",
                            now=now_ts.isoformat(), payload=event_payload)
                        if inserted:
                            events.append(event_payload)
                self._last_setup_scan_key = scan_key

            # Current tick may arrive after a restart; setup identity/status are
            # recovered from SQLite, but the first tick in a process is never
            # mistaken for a cross/reclaim because previous_mid is unknown.
            prev_mid = self._previous_mid
            self._previous_mid = mid
            atr1 = float(atr14(m1) or 0.0) if len(m1) >= 15 else 0.0
            if not math.isfinite(atr1) or atr1 <= 0:
                atr1 = float(atr14(m5) or 0.0) * 0.2
            if not math.isfinite(atr1) or atr1 <= 0:
                return [{"event": "scan_degraded",
                         "reason_code": "volatility.unavailable",
                         "reason": "Hot Scalp trigger withheld because ATR cannot be measured",
                         "execution_authority": "none"}]
            forming = dict(self._forming_ohlc)
            for row in self.store.active():
                setup = row["payload"]
                sid = row["setup_id"]
                status = row["status"]
                # Restore shapes the writer cannot produce
                # (geo10b): direction True/1.0/"long", unknown
                # or secret-shaped strategy, inverted zone,
                # foreign-scale level/stop beside the tick —
                # never a candidate, named blocked.
                _dir_raw = setup.get("direction") \
                    if isinstance(setup, dict) else None
                _strat_raw = setup.get("strategy") \
                    if isinstance(setup, dict) else None
                _lo_v = _price(setup.get("zone_low")) \
                    if isinstance(setup, dict) else None
                _hi_v = _price(setup.get("zone_high")) \
                    if isinstance(setup, dict) else None
                _level_v = _price(setup.get("level")) \
                    if isinstance(setup, dict) else None
                _stop_v = _price(setup.get("stop")) \
                    if isinstance(setup, dict) else None
                if type(_dir_raw) is not int \
                        or _dir_raw not in (1, -1) \
                        or _strat_raw not in (
                            "pullback_continuation",
                            "sweep_reclaim",
                            "breakout_retest") \
                        or _lo_v is None or _hi_v is None \
                        or _lo_v > _hi_v \
                        or _level_v is None or _stop_v is None \
                        or not mid * 0.5 <= _level_v <= mid * 2.0 \
                        or not mid * 0.5 <= _stop_v <= mid * 2.0 \
                        or _secret_shaped(
                            str(setup.get("symbol") or "")):
                    if sid not in self._restore_blocked_noted:
                        self._restore_blocked_noted.add(sid)
                        events.append({
                            "event": "candidate_blocked",
                            "setup_id": sid,
                            "reason_code": "setup.restore_shape",
                            "reason": "restored setup shape the "
                                      "writer cannot produce — "
                                      "no candidate"})
                    continue
                expires = _utc(setup["expires_at"])
                if now_ts >= expires and sid not in self._stale_noted:
                    # Staleness, not death (survey finding 1.6): a
                    # level lives until price invalidates it, so the
                    # horizon is a journal note, once per setup, and
                    # the flow falls through to invalidation, touch,
                    # and trigger below.  The extension mechanism is
                    # gone with the kill — there is nothing to extend.
                    self._stale_noted.add(sid)
                    events.append({
                        "event": "setup_stale",
                        "setup_id": sid,
                        "reason_code": "setup.stale",
                        "stale_at": now_ts.isoformat(),
                        "age_minutes": (now_ts - _utc(
                            setup["armed_ts"])).total_seconds() / 60.0})
                # Invalidation is close-confirmed on the fast one-minute chart;
                # a transient tick wick alone does not destroy the thesis.
                last_close = float(m1["close"].iloc[-1]) if len(m1) else mid
                direction = int(setup["direction"])
                stop = float(setup["stop"])
                if (direction > 0 and last_close <= stop) or \
                        (direction < 0 and last_close >= stop):
                    if self.store.terminate(sid, "invalidated",
                                            "closed M1 candle breached structural invalidation",
                                            now_ts):
                        self._spread_deferred.discard(sid)
                        self._no_target_deferred.discard(sid)
                        self._stale_noted.discard(sid)
                        self._weak_reaction_logged.pop(sid, None)
                        events.append({"event": "setup_invalidated",
                                       "setup_id": sid,
                                       "reason_code": "setup.invalidated_close"})
                    continue
                lo, hi = float(setup["zone_low"]), float(setup["zone_high"])
                if status == "armed" and lo <= mid <= hi:
                    if self.store.mark_touched(sid, now_ts):
                        events.append({"event": "setup_touched", "setup_id": sid,
                                       "reason_code": "setup.level_touched"})
                    continue
                # Cross/reclaim is an intrabar event: it cannot fire from a
                # historical bar or on the first tick after process restart.
                if status != "touched" or prev_mid is None or atr1 <= 0:
                    continue
                level = float(setup["level"])
                crossed = ((direction > 0 and prev_mid <= level < mid) or
                           (direction < 0 and prev_mid >= level > mid))
                if crossed:
                    trigger_mode = "cross_reclaim"
                elif _cfg_field(self.cfg,
                                "arrival_trigger_enabled",
                                True) is True \
                        and float(setup["zone_low"]) <= mid \
                        <= float(setup["zone_high"]):
                    # Zone-arrival (Nina shape): price is IN the
                    # zone and the forming bar reacts the trade's
                    # way.  Displacement moves slice through zones
                    # without reclaiming them; requiring a cross
                    # first was the Nov 3 trigger-shape miss.
                    trigger_mode = "arrival"
                else:
                    continue
                bar_range = max(float(forming.get("high", mid)) -
                                float(forming.get("low", mid)), 1e-12)
                if direction > 0:
                    reaction_strength = (mid - float(forming.get("low", mid))) / bar_range
                else:
                    reaction_strength = (float(forming.get("high", mid)) - mid) / bar_range
                if reaction_strength < 0.55:
                    # The forming-bar reaction is a genuine quality
                    # bar — a setup that has not reacted yet waits.
                    # But the skip is journaled (survey finding
                    # 1.6): a block that leaves no trace is a lie
                    # in the journal.  One trigger_skipped event
                    # per setup per forming minute, never one per
                    # tick; a stronger reaction later in the same
                    # minute still candidates.
                    _minute = str(self._forming_minute)
                    if self._weak_reaction_logged.get(sid) != _minute:
                        self._weak_reaction_logged[sid] = _minute
                        events.append({
                            "event": "trigger_skipped",
                            "setup_id": sid,
                            "reason_code": "trigger.weak_reaction",
                            "reaction_strength": reaction_strength,
                            "required": 0.55,
                            "trigger_mode": trigger_mode})
                    continue

                bid, ask = tick.get("bid"), tick.get("ask")
                if bid is None or ask is None:
                    events.append({"event": "candidate_blocked",
                                   "setup_id": sid,
                                   "reason_code": "costs.quote_missing",
                                   "reason": "live bid/ask unavailable; no cost estimate"})
                    continue
                bid, ask = float(bid), float(ask)
                spread = ask - bid
                if not math.isfinite(spread) or spread < 0:
                    continue
                if spread > self.cfg.max_spread_atr_m1 * atr1:
                    # Spread is a momentary execution condition,
                    # not a reason to delete the level (survey
                    # finding 1.3): the setup stays touched and
                    # retries on later ticks while it is still
                    # alive and valid.  The owner's friction
                    # invariant at the order boundary remains the
                    # only spread refusal — it refuses the ORDER,
                    # never the setup.  One deferral event per
                    # episode, carrying the spread that deferred
                    # it, so the journal stays honest without
                    # flooding one event per tick.
                    if sid not in self._spread_deferred:
                        self._spread_deferred.add(sid)
                        events.append({"event": "candidate_blocked",
                                       "setup_id": sid,
                                       "reason_code": "costs.spread_too_wide",
                                       "spread": spread, "atr_m1": atr1,
                                       "deferred": True})
                    continue
                self._spread_deferred.discard(sid)

                target_plan: dict | None = None
                legacy_geometry: dict | None = None
                planned_targets: list[float] = []
                if _cfg_field(self.cfg,
                              "multi_target_planning_enabled",
                              True) is True:
                    # Continuation-target planning (owner approval
                    # 2026-11-04, workstream 2): price EVERY
                    # objective in the setup's creation hierarchy
                    # from the attainable entry.  The legacy
                    # single-target computation is still produced
                    # alongside — as the journaled shadow comparison
                    # (old plan vs new plan on the same touch) — but
                    # it no longer decides anything.
                    _legacy_targets = _targets_from_structure(
                        m5, direction, mid)
                    _legacy_target = (_legacy_targets[0]
                                       if _legacy_targets else None)
                    if _legacy_target is not None:
                        _l_risk = ((mid - stop) if direction > 0
                                   else (stop - mid))
                        _l_reward = ((_legacy_target - mid)
                                     if direction > 0
                                     else (mid - _legacy_target))
                        _l_net = ((_l_reward - spread)
                                  / (_l_risk + spread)
                                  if _l_risk > 0 and _l_reward > spread
                                  else 0.0)
                        legacy_geometry = {
                            "planner": "legacy_single_target_mid",
                            "target": float(_legacy_target),
                            "risk": _l_risk, "reward": _l_reward,
                            "net_rr": _l_net,
                            # The shadow verdict records what the
                            # LEGACY planner would have decided under
                            # its own (retired) 1.20R floor rule — the
                            # audit trail that reproduces the journal
                            # block exactly.  It never decides
                            # anything; the live rule is net reward
                            # > 0 (survey finding 1.4).
                            "verdict": ("candidate"
                                        if _l_risk > 0 and _l_reward > 0
                                        and _l_net >=
                                        self.cfg.min_net_reward_risk
                                        else "blocked"),
                        }
                    else:
                        legacy_geometry = {
                            "planner": "legacy_single_target_mid",
                            "target": None, "risk": None,
                            "reward": None, "net_rr": None,
                            "verdict": "blocked_no_target",
                        }
                    _stored = setup.get("target_hierarchy") or []
                    if _stored:
                        _objs = list(_stored)
                        _h_source = "creation"
                    else:
                        # Armed before the hierarchy existed (or by
                        # a flag-off build): recompute from THIS
                        # frame, anchored at the zone edge — never
                        # from the mid — and say so on the record.
                        # The setup's own stored M5 ATR drives the
                        # distinct-level collapse, as at creation.
                        # The recompute sees the HTF frames too: a
                        # legacy setup's objective is an M15/H1
                        # level exactly as a fresh setup's is.
                        _objs = _target_hierarchy(
                            m5, direction, lo, hi,
                            atr=float(setup.get("atr_m5") or 0.0),
                            min_separation_atr=(
                                self.cfg.min_objective_separation_atr),
                            m15=m15,
                            h1=_fresh_h1_frame(frames, now_ts, self.cfg))
                        _h_source = "touch_recomputed"
                    _prices = [_price(o.get("price"))
                               if isinstance(o, dict) else None
                               for o in _objs]
                    # Kinds ride the stored objects; a hierarchy
                    # armed before this lane carries none, and the
                    # planner reads that as M5-only (its fallback).
                    # Synonym anchor kinds bind (geo10b).
                    _kinds = [o.get("kind") or "m5"
                              if isinstance(o, dict) else "m5"
                              for o in _objs]
                    _anchor = next(
                        (dict(o) for o in _objs
                         if isinstance(o, dict)
                         and _fold_kind(o.get("kind"))
                         == "htf_anchor"), None)
                    _plan = _plan_targets(
                        hierarchy_prices=_prices, direction=direction,
                        entry_mid=mid, spread=spread, stop=stop,
                        cfg=self.cfg, leg_kinds=_kinds,
                        htf_objective=_anchor)
                    _plan["hierarchy_source"] = _h_source
                    target_plan = _plan
                    if not _prices:
                        # No opposing structure exists YET — not a
                        # reason to delete the level (survey finding
                        # 1.5): the setup stays touched and retries
                        # on later ticks, when a new bar may have
                        # formed a swing beyond the zone edge.  One
                        # deferral event per episode; invalidation
                        # and TTL still kill it.  A candidate with
                        # no target is NOT promoted here: the
                        # runner's order-target fallback would
                        # manufacture a 0.0 target, which the
                        # earned profit-lock reads as a real TP1
                        # (instant earn on a long) — so the setup
                        # waits for structure instead of promoting
                        # blind.  Genuine targetless promotion
                        # needs the runner to return an empty
                        # ladder for a targetless candidate, which
                        # is outside this sleeve.
                        if sid not in self._no_target_deferred:
                            self._no_target_deferred.add(sid)
                            events.append({
                                "event": "candidate_blocked",
                                "setup_id": sid,
                                "reason_code": "geometry.no_target",
                                "target_plan": _plan,
                                "legacy_geometry": legacy_geometry,
                                "deferred": True})
                        continue
                    self._no_target_deferred.discard(sid)
                    if _plan["planned_objective"] is None:
                        _best = max(_plan["legs"],
                                    key=lambda leg: leg["net_rr"])
                        # Two blocked shapes, named distinctly: no leg
                        # pays net at all (old shape) vs legs pay net
                        # but none clears the planned-objective floor
                        # (owner order 2026-12-07 — a 0.94R leg is
                        # not a trade, and the journal must say so).
                        if _best["net_rr"] > 0:
                            _reason_code = \
                                "geometry.below_planned_floor"
                            _terminate = (
                                f"no objective clears the "
                                f"{_plan['min_planned_net_rr']:.2f}R "
                                f"planned-objective floor at the "
                                f"attainable entry (best leg pays "
                                f"{_best['net_rr']:.2f}R net)")
                        else:
                            _reason_code = \
                                "geometry.no_positive_net_reward"
                            _terminate = (
                                "no objective pays positive net "
                                "reward at the attainable entry")
                        _ev = {"event": "candidate_blocked",
                               "setup_id": sid,
                               "reason_code": _reason_code,
                               "target_plan": _plan,
                               "legacy_geometry": legacy_geometry}
                        # The headline risk/reward/net_rr keep the
                        # legacy numbers when the legacy planner had
                        # a target (continuity with the historical
                        # records); otherwise the best leg the new
                        # planner could find stands in.
                        if legacy_geometry.get("risk") is not None:
                            _ev["risk"] = legacy_geometry["risk"]
                            _ev["reward"] = legacy_geometry["reward"]
                            _ev["net_rr"] = legacy_geometry["net_rr"]
                        else:
                            _ev["risk"] = _plan["risk"]
                            _ev["reward"] = _best["remaining_reward"]
                            _ev["net_rr"] = _best["net_rr"]
                        if self.store.terminate(
                                sid, "blocked",
                                _terminate,
                                now_ts):
                            self._spread_deferred.discard(sid)
                            self._no_target_deferred.discard(sid)
                            self._stale_noted.discard(sid)
                            self._weak_reaction_logged.pop(sid, None)
                            events.append(_ev)
                        continue
                    targets = _prices
                    target = float(_plan["planned_objective"])
                    _leg = _plan["legs"][_plan["planned_rank"] - 1]
                    risk = float(_plan["risk"])
                    reward = float(_leg["remaining_reward"])
                    net_rr = float(_leg["net_rr"])
                    planned_targets = [float(p) for p in
                                       _plan["planned_targets"]]
                else:
                    targets = _targets_from_structure(m5, direction, mid)
                    target = targets[0] if targets else None
                    if target is None:
                        # Same deferral as the multi-target path
                        # (survey finding 1.5): no opposing
                        # structure yet is not a reason to delete
                        # the level.  The setup stays touched and
                        # retries on later ticks.
                        if sid not in self._no_target_deferred:
                            self._no_target_deferred.add(sid)
                            events.append({"event": "candidate_blocked",
                                           "setup_id": sid,
                                           "reason_code": "geometry.no_target",
                                           "deferred": True})
                        continue
                    self._no_target_deferred.discard(sid)
                    risk = (mid - stop) if direction > 0 else (stop - mid)
                    reward = (target - mid) if direction > 0 else (mid - target)
                    net_rr = ((reward - spread) / (risk + spread)
                              if risk > 0 and reward > spread else 0.0)
                    if risk <= 0 or reward <= 0 or net_rr <= 0:
                        if self.store.terminate(sid, "blocked",
                                                "no positive net reward "
                                                "at the attainable entry",
                                                now_ts):
                            self._spread_deferred.discard(sid)
                            self._no_target_deferred.discard(sid)
                            self._stale_noted.discard(sid)
                            self._weak_reaction_logged.pop(sid, None)
                            events.append({"event": "candidate_blocked",
                                           "setup_id": sid,
                                           "reason_code": "geometry.no_positive_net_reward",
                                           "risk": risk, "reward": reward,
                                           "net_rr": net_rr})
                        continue

                evidence = self._evidence(setup, frames, now_ts, mid,
                                         spread, atr1, reaction_strength)
                score = score_evidence(evidence, CATEGORY_WEIGHTS)
                claim = self.store.claim_trigger(sid, self.instance_id,
                                                  now_ts.isoformat())
                if claim is None:
                    continue  # another process already claimed this setup
                # A successful claim ends this arming's active life:
                # a later re-arm of the same stable id is a new
                # arming and may note stale / log a weak skip again.
                # A refused claim (above) clears nothing — the setup
                # returns to touched and must not re-note.
                self._stale_noted.discard(sid)
                self._weak_reaction_logged.pop(sid, None)
                candidate = {
                    "event": "candidate",
                    "setup_id": sid,
                    "parent_setup_id": str(setup.get("parent_setup_id") or sid),
                    "entry_id": child_entry_id(
                        str(setup.get("parent_setup_id") or sid),
                        "same_setup", sid),
                    "symbol": str(symbol),
                    "session_context": session_label(now_ts),
                    "strategy": str(setup["strategy"]),
                    "direction": direction,
                    "entry_reference": mid,
                    "structural_stop": stop,
                    "target_reference": float(target),
                    "risk_distance": risk,
                    "reward_distance": reward,
                    "spread": spread,
                    "net_reward_risk": net_rr,
                    "score": score.score,
                    "score_is_calibrated_probability": False,
                    "evidence_score": score.to_dict(),
                    "evidence": [i.to_dict() for i in evidence],
                    "formation_ts": setup["formation_ts"],
                    "armed_ts": setup["armed_ts"],
                    "trigger_ts": now_ts.isoformat(),
                    "invalidation_ts": None,
                    "expiry_ts": setup["expires_at"],
                    "trigger_mode": trigger_mode,
                    "trigger_source": (
                        "live_tick_arrival" if trigger_mode == "arrival"
                        else "live_tick_reclaim"),
                    # Staged objectives (Nina sleeve): TP1 nearest
                    # opposing structure, TP2 the next level out,
                    # and an open runner beyond — levels from the
                    # market's own swings, never invented distances.
                    "targets": {
                        "tp1": float(targets[0]),
                        "tp2": (float(targets[1])
                                if len(targets) > 1 else None),
                        "runner": "open",
                    },
                    "stacking_policy": {
                        "supported_modes": ["pyramid", "same_setup"],
                        "max_layers": StackingConfig().max_layers,
                        "shared_parent_risk_budget": True,
                        "pyramid_min_favourable_r": StackingConfig().pyramid_min_favourable_r,
                        "same_setup_min_parent_r": StackingConfig().same_setup_min_parent_r,
                        "no_averaging_down": True,
                        "requires_fresh_independent_trigger_per_layer": True,
                        "requires_broker_normalized_stop_risk": True,
                        "execution_authority": "research_policy_only",
                    },
                    "execution_authority": "live",
                    "claim": claim,
                }
                if target_plan is not None:
                    # The full per-target table rides the candidate:
                    # which objectives existed, what each still paid
                    # at the touch, and why the plan chose the one
                    # it did.  The promotion path consumes
                    # planned_targets — the viable ladder — instead
                    # of the raw tp1/tp2 pair, so a continuation
                    # plan's broker target is the objective the plan
                    # actually selected, not the exhausted TP1.
                    candidate["targets"]["planned_objective"] = float(
                        target_plan["planned_objective"])
                    candidate["targets"]["plan_kind"] = str(
                        target_plan["plan_kind"])
                    candidate["planned_targets"] = planned_targets
                    candidate["target_plan"] = target_plan
                    candidate["legacy_geometry"] = legacy_geometry
                if self.store.write_event_once(
                        event_id=f"candidate:{sid}", setup_id=sid,
                        event_type="candidate", now=now_ts.isoformat(),
                        payload=candidate):
                    events.append(candidate)
                # The claim stays 'claimed': the runner resolves it
                # after the live order path runs (order placed ->
                # order_reconciled; refused -> touched, re-arms).
                # Nothing here closes it as shadow — the sleeve is
                # live (owner order 2026-11-25/27).
        except SetupStoreError as exc:
            # Fail closed: a persistence/ownership failure cannot produce a
            # candidate that looks eligible for execution.
            return [{"event": "scan_degraded", "reason_code": "setup_store.unavailable",
                     "reason": str(exc), "execution_authority": "none"}]
        except Exception as exc:  # the tick loop must survive this sleeve
            return [{"event": "scan_degraded", "reason_code": "hot_scalp.scan_error",
                     "reason": f"{type(exc).__name__}: {exc}",
                     "execution_authority": "none"}]
        return events

    def _evidence(self, setup: dict, frames: dict[str, pd.DataFrame],
                  now: pd.Timestamp, mid: float, spread: float,
                  atr_m1: float, reaction_strength: float) -> list[EvidenceItem]:
        direction = int(setup["direction"])
        m1, m5, m15 = frames["M1"], frames["M5"], frames["M15"]
        evidence: list[EvidenceItem] = []
        ctx = trend_bias(m15, faster=m5)
        cdir = int(ctx.get("bias", 0) or 0)
        evidence.append(EvidenceItem(
            key=f"context:{_utc(m15.index[-1]).isoformat()}:{direction}",
            label="broader price structure", source="patterns.trend_bias",
            observed_at=_close_ts(m15, "M15").isoformat(), timeframe="M15",
            category="higher_context", correlation_group=f"m15-trend:{_utc(m15.index[-1]).isoformat()}",
            stance=("supports" if cdir == direction else
                    "contradicts" if cdir == -direction else "neutral"),
            strength=1.0 if cdir else 0.0,
            detail=str(ctx.get("detail", "bias unavailable"))))
        ev_ts = str(setup.get("structure_ts") or setup["formation_ts"])
        evidence.append(EvidenceItem(
            key=f"structure:{setup['setup_id']}", label="confirmed M5 structure event",
            source="patterns.structure_event", observed_at=ev_ts,
            timeframe="M5", category="structure",
            correlation_group=f"impulse:{ev_ts}", stance="supports",
            strength=1.0, detail=setup["description"]))
        if setup["strategy"] == "pullback_continuation":
            evidence.append(EvidenceItem(
                key=f"imbalance:{setup['setup_id']}", label="unfilled price imbalance",
                source="patterns.unfilled_fvgs", observed_at=setup["formation_ts"],
                timeframe="M5", category="imbalance",
                correlation_group=f"impulse:{ev_ts}", stance="supports",
                strength=0.8, detail="FVG remains unfilled at setup scan"))
        pd_loc = premium_discount(m15)
        position = str(pd_loc.get("zone", pd_loc.get("position", pd_loc.get("location", "")))).lower()
        # The exact schema evolved across source snapshots; only score it when
        # the detector explicitly says premium/discount. Unknown is neutral.
        loc_stance = "neutral"
        if position in ("discount", "below_eq", "below equilibrium"):
            loc_stance = "supports" if direction > 0 else "contradicts"
        elif position in ("premium", "above_eq", "above equilibrium"):
            loc_stance = "supports" if direction < 0 else "contradicts"
        evidence.append(EvidenceItem(
            key=f"location:{_utc(m15.index[-1]).isoformat()}:{direction}",
            label="premium/discount location", source="patterns.premium_discount",
            observed_at=_close_ts(m15, "M15").isoformat(), timeframe="M15",
            category="location", correlation_group=f"range-location:{_utc(m15.index[-1]).isoformat()}",
            stance=loc_stance, strength=0.7 if loc_stance != "neutral" else 0.0,
            detail=str(pd_loc.get("detail", "location schema not recognized"))))
        if len(m5) >= 21:
            vc = volume_confirm(m5)
            if vc.get("present"):
                last_bar_direction = (1 if float(m5["close"].iloc[-1]) > float(m5["open"].iloc[-1])
                                      else -1 if float(m5["close"].iloc[-1]) < float(m5["open"].iloc[-1])
                                      else 0)
                volume_stance = ("supports" if last_bar_direction == direction else
                                  "contradicts" if last_bar_direction == -direction else
                                  "neutral")
                evidence.append(EvidenceItem(
                    key=f"volume:{_utc(m5.index[-1]).isoformat()}",
                    label="direction-aware tick-volume expansion", source="patterns.volume_confirm + M5 candle direction",
                    observed_at=_close_ts(m5, "M5").isoformat(), timeframe="M5",
                    category="activity", correlation_group=f"volume:{_utc(m5.index[-1]).isoformat()}",
                    stance=volume_stance,
                    strength=min(1.0, float(vc.get("ratio", 1.5)) / 2.0) if volume_stance != "neutral" else 0.0,
                    detail=str(vc.get("detail", "volume surge")) + f"; candle direction={last_bar_direction}"))

        # A small, non-gating momentum indicator vote: EMA(9)/EMA(21) alignment
        # on M1. This is evidence, not a standalone signal or hard veto.
        if len(m1) >= 22:
            closes = m1["close"].astype(float)
            fast = closes.ewm(span=9, adjust=False).mean()
            slow = closes.ewm(span=21, adjust=False).mean()
            ema_gap = float(fast.iloc[-1] - slow.iloc[-1])
            normalized_gap = abs(ema_gap) / max(float(atr_m1), 1e-12)
            if normalized_gap < 0.05:
                momentum_stance = "neutral"
                momentum_strength = 0.0
            else:
                momentum_stance = "supports" if direction * ema_gap > 0 else "contradicts"
                momentum_strength = min(1.0, normalized_gap / 0.25)
            evidence.append(EvidenceItem(
                key=f"ema9x21:{_utc(m1.index[-1]).isoformat()}:{direction}",
                label="M1 EMA(9)/EMA(21) momentum alignment",
                source="pandas.ewm EMA(9), EMA(21)",
                observed_at=_close_ts(m1, "M1").isoformat(), timeframe="M1",
                category="momentum", correlation_group=f"m1-ema-momentum:{_utc(m1.index[-1]).isoformat()}",
                stance=momentum_stance, strength=momentum_strength,
                detail=f"EMA9-EMA21={ema_gap:.5f}; normalized by ATR={normalized_gap:.3f}"))
        session = session_label(now)
        in_killzone = bool(session.get("in_killzone"))
        from .market_hours import trading_day as _tday
        _sday = _tday(now) or now.date()
        evidence.append(EvidenceItem(
            key=f"session:{_sday}:{session.get('session')}:{session.get('killzone')}",
            label="session / killzone state", source="reader.session_timeframes + patterns.session_label",
            observed_at=now.isoformat(), timeframe="clock", category="timing",
            correlation_group=f"session-window:{_sday}:{session.get('session')}:{session.get('killzone')}",
            stance="supports" if in_killzone else "neutral",
            strength=0.7 if in_killzone else 0.0,
            detail=str(session.get("detail", "session state unavailable"))))
        evidence.append(EvidenceItem(
            key=f"reaction:{setup['setup_id']}:{now.isoformat()}",
            label="live tick crossed the setup level after a touch",
            source="HotScalpResearchEngine.on_tick", observed_at=now.isoformat(),
            timeframe="tick/M1", category="reaction",
            correlation_group=f"live-reaction:{setup['setup_id']}",
            stance="supports", strength=clamp_finite(reaction_strength, 0.0, 1.0, 0.0),
            detail="intrabar rejection/reclaim; no completed-bar wait"))
        spread_ratio = spread / atr_m1 if atr_m1 > 0 else 1.0
        evidence.append(EvidenceItem(
            key=f"cost:{setup['setup_id']}:{now.isoformat()}",
            label="spread relative to fast-chart volatility", source="tick.bid/ask + atr14",
            observed_at=now.isoformat(), timeframe="tick/M1",
            category="execution_cost", correlation_group=f"spread:{now.floor('min')}",
            stance="supports" if spread_ratio <= self.cfg.max_spread_atr_m1 else "contradicts",
            strength=clamp_finite(
                1.0 - spread_ratio / self.cfg.max_spread_atr_m1,
                0.0, 1.0, 0.0),
            detail=f"spread/ATR={spread_ratio:.3f}"))
        return evidence
