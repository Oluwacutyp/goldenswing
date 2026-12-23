"""Phase→playbook routing: measured, not believed.

The owner's architecture principle: *the bot must know what works best
in situations and phases — and the phase decides the playbook.*  This
module makes that a measurement, not an opinion:

1. ``build_matrix`` slices an EXISTING shadow book (every signal
   simulated standalone) by (phase at the signal bar × playbook) and
   reports trades / win rate / avg R per cell.
2. ``derive_route_table`` turns the matrix into muting rules: a cell
   whose measured avg R is negative on at least ``MUTE_MIN_N`` trades
   is muted — signals of that playbook in that phase are capped just
   below the golden threshold, so they are visible but never traded.
   Cells with less data are left alone: absence of evidence is not
   evidence, in either direction.

Honesty note: the matrix is computed from the same window it then
routes on (that is the Phase-5 method — derive the table from the
shadow book, re-backtest with it on).  The routing on/off comparison
is therefore IN-SAMPLE evidence about the routing mechanism, not
out-of-sample proof.  MODES.md says so, in those words.
"""
from __future__ import annotations

import base64 as _b64
import codecs as _codecs
import html as _html
import math
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from urllib.parse import unquote as _unquote

from ..golden.detector import PLAYBOOKS, playbook_of

#: Minimum sample before a losing cell may be muted.  Below this the
#: cell is reported but never routed on.
MUTE_MIN_N = 30

#: Phase groups for the matrix: the AMD machine's eight raw labels
#: collapse to the owner's five situations + bases + unknown.
_PHASE_GROUPS = {
    "accumulation": "accumulation",
    "distribution": "distribution",
    "consolidation": "consolidation",
    "manipulation": "manipulation",
    "expansion_up": "expansion",
    "expansion_down": "expansion",
    "trend_up": "trend",
    "trend_down": "trend",
    "unknown": "unknown",
}

PHASE_GROUPS = ("accumulation", "distribution", "consolidation",
                "manipulation", "expansion", "trend", "unknown")


_NUMPY_SCALARS = frozenset({
    "float16", "float32", "float64", "longdouble",
    "int8", "int16", "int32", "int64",
    "uint8", "uint16", "uint32", "uint64"})
_NUMPY_INTS = frozenset({
    "int8", "int16", "int32", "int64",
    "uint8", "uint16", "uint32", "uint64"})


def _finite(v) -> float | None:
    """Finite float or None — a huge int (10**400) is corrupt,
    not an OverflowError escaping math.isfinite.  Stored value,
    never a lying subclass's __float__: a winner avg_r stored
    +5.0 with __float__ -5.0 muted its cell (modes6a).  Exact
    Decimal/Fraction/numpy scalars are honest numeric dress: a
    measured loser in Decimal dress escaped muting entirely
    (modes7a).  Masked constants and subclasses of the exact
    types stay absent."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, int):
            f = float(int.__int__(v))
        elif type(v) in (Decimal, Fraction):
            if type(v) is Decimal and not v.is_finite():
                return None
            f = float(v)
        elif type(v).__module__ == "numpy" \
                and type(v).__name__ in _NUMPY_SCALARS:
            f = float(v)
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _plain_str(v):
    return str.__str__(v) if isinstance(v, str) else v


def _plain_int(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return int.__int__(v)
    if (type(v) is Decimal and v.is_finite()
            and v == v.to_integral_value()
            or type(v) is Fraction and v.denominator == 1) \
            and abs(v) <= 10 ** 15:
        return int(v)
    if type(v).__module__ == "numpy" \
            and type(v).__name__ in _NUMPY_INTS:
        return int(v)
    return None


def _plain_dict(v):
    return dict.copy(v) if isinstance(v, dict) else {}


def _plain_seq(v):
    if isinstance(v, list):
        return list.copy(v)
    if isinstance(v, tuple):
        return tuple.__getitem__(v, slice(None))
    return None


def _cap_below(threshold: float) -> float:
    """Score cap strictly inside (0, threshold): threshold - 1 for
    the normal gate, half the gate when the gate itself is <= 1,
    and one ULP below when threshold - 1 == threshold in float
    (huge gates, where the old cap muted nothing while the cell
    still read muted)."""
    if threshold <= 1.0:
        return threshold / 2.0
    cap = threshold - 1.0
    return cap if cap < threshold else math.nextafter(threshold, 0.0)


_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f",
    "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l",
    "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s",
    "ᴛ": "t", "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u04bb": "h", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    # Armenian / Cherokee / Canadian / IPA twins (feed13b).
    "\u0561": "a", "\u0562": "b", "\u0581": "c", "\u0564": "d",
    "\u0565": "e", "\u0563": "g", "\u0570": "h", "\u056b": "i",
    "\u056f": "k", "\u056c": "l", "\u0574": "m", "\u0576": "n",
    "\u0585": "o", "\u057a": "p", "\u0580": "r", "\u057d": "s",
    "\u057f": "t", "\u0578": "u", "\u057e": "v", "\u056d": "x",
    "\u0575": "y", "\u0566": "z",
    "\u13aa": "a", "\u13cf": "b", "\u13df": "c", "\u13a0": "d",
    "\u13a1": "e", "\u13ac": "e", "\u13bb": "h", "\u13a5": "i", "\u13e6": "k",
    "\u13de": "l", "\u13b7": "m", "\u13c1": "n", "\u13be": "o",
    "\u13e2": "p", "\u13d2": "r", "\u13cd": "s", "\u13d6": "t",
    "\u13a4": "u", "\u13a9": "y",
    "\u140a": "a", "\u1401": "e", "\u1403": "i", "\u1405": "o",
    "\u0251": "a", "\u025b": "e", "\u0259": "e", "\u026a": "i",
    "\u0131": "i", "\u0254": "o", "\u00f8": "o", "\u0275": "o",
    "\u028a": "u", "\u0283": "s", "\u0292": "z", "\u0261": "g",
    "\u0142": "l", "\u014b": "n", "\u028b": "v", "\u028c": "v"})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s"})


def _fold_token(v):
    """Respelled identity folds to its canonical token: case,
    separator, padding, encoded (%5f, &#95;, \\u005f), small-caps,
    fullwidth, homoglyph, leet and zero-width dress is the same
    phase/playbook, never an escape from a measured mute
    (modes10b, feed11b).  Stored text only (modes6a)."""
    if isinstance(v, (bytes, bytearray)):
        # Bytes identity dress (feed12b): b"trend_up" escaped
        # the measured mute as unknown phase.
        try:
            v = bytes(v).decode("utf-8")
        except UnicodeDecodeError:
            return v
    if not isinstance(v, str):
        return v
    folded = str.__str__(v)
    for _ in range(4):
        nxt = _unquote(_html.unescape(folded))
        nxt = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == folded:
            break
        folded = nxt
    folded = unicodedata.normalize("NFKD", folded)
    folded = "".join(c for c in folded
                     if unicodedata.category(c)
                     not in ("Cf", "Cc", "Cs", "Mn", "Me")
                     and not unicodedata.combining(c))
    folded = folded.strip().translate(_CONFUSABLES).casefold(
        ).translate(_SMALL_CAPS).translate(
        _CONFUSABLES).translate(_LEET)
    folded = re.sub(r"[\s\-./:;|]+", "_", folded)
    while "__" in folded:
        folded = folded.replace("__", "_")
    return folded.strip("_")


_PHASE_SYNONYMS = {
    "uptrend": "trend", "downtrend": "trend",
    "up_trend": "trend", "down_trend": "trend",
    "bull_trend": "trend", "bear_trend": "trend",
    "bullish_trend": "trend", "bearish_trend": "trend",
    "bullish": "trend", "bearish": "trend",
    "bull_market": "trend", "bear_market": "trend",
    "trending": "trend", "ranging": "consolidation",
    "range": "consolidation", "sideways": "consolidation",
    "range_bound": "consolidation", "rangebound": "consolidation",
    "sideways_market": "consolidation", "chop": "consolidation",
    "choppy": "consolidation",
    "accumulating": "accumulation",
    "distributing": "distribution",
    "manipulating": "manipulation",
    "expanding": "expansion", "consolidating": "consolidation",
}


def _singular(folded: str) -> str:
    return "_".join(part[:-1] if len(part) > 3
                    and part.endswith("s") else part
                    for part in folded.split("_"))


_PHASE_FOLDED = {}
for _raw, _group in _PHASE_GROUPS.items():
    _PHASE_FOLDED[_fold_token(_raw)] = _group
    _PHASE_FOLDED[_fold_token(_raw).replace("_", "")] = _group
for _group in PHASE_GROUPS:
    _PHASE_FOLDED[_fold_token(_group)] = _group


def _encoded_candidates(v):
    """Encoded spellings of an identity (feed12b): base64,
    rot13, reversed and hex dress of trend_up/breakout escaped
    a measured mute beside the plain label.  Candidates only
    ever resolve against the known phase/playbook vocabulary,
    so an honest junk token stays junk."""
    if not isinstance(v, str):
        return ()
    raw = str.__str__(v).strip()
    out = [raw[::-1]]
    if raw.replace("_", "").isalpha():
        out.append(_codecs.decode(raw, "rot_13"))
        out.append(raw.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
            "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")))
    if re.fullmatch(r"[A-Za-z2-7]+={0,6}", raw) and len(raw) >= 7:
        # Base32 dress (feed13b), padding optional.
        try:
            decoded = _b64.b32decode(
                raw.upper() + "=" * (-len(raw) % 8)).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            decoded = ""
        if decoded and all(c.isalnum() or c == "_" for c in decoded):
            out.append(decoded)
    if re.fullmatch(r"[0-9a-fA-F]{4,}", raw) and len(raw) % 2 == 0:
        try:
            out.append(bytes.fromhex(raw).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", raw) and len(raw) >= 4:
        try:
            decoded = _b64.b64decode(
                raw + "=" * (-len(raw) % 4),
                validate=False).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            decoded = ""
        if decoded and all(c.isalnum() or c == "_" for c in decoded):
            out.append(decoded)
    return tuple(out)


def _fold_phase(v, _depth=0):
    folded = _fold_token(v)
    if isinstance(folded, str):
        for cand in (folded, _singular(folded)):
            if cand in _PHASE_SYNONYMS:
                return _PHASE_SYNONYMS[cand]
            if cand in _PHASE_FOLDED:
                return _PHASE_FOLDED[cand]
            squashed = cand.replace("_", "")
            if squashed in _PHASE_FOLDED:
                return _PHASE_FOLDED[squashed]
        for encoded in _encoded_candidates(v) if not _depth else ():
            hit = _fold_phase(encoded, 1) \
                if encoded != v else None
            if hit in PHASE_GROUPS:
                return hit
    return _plain_str(v)


_PLAYBOOK_SYNONYMS = {
    "continuation_trend": "trend_continuation",
    "reversal_sweep": "sweep_reversal",
    "liquidity_sweep": "sweep_reversal",
    "stop_hunt": "sweep_reversal",
    "sweep": "sweep_reversal",
}


def _fold_playbook(v, _depth=0):
    folded = _fold_token(v)
    if isinstance(folded, str):
        for cand in (folded, _singular(folded)):
            if cand in PLAYBOOKS:
                return cand
            if cand in _PLAYBOOK_SYNONYMS:
                return _PLAYBOOK_SYNONYMS[cand]
            squashed = cand.replace("_", "")
            for pb in PLAYBOOKS:
                if squashed == pb.replace("_", ""):
                    return pb
            for syn, pb in _PLAYBOOK_SYNONYMS.items():
                if squashed == syn.replace("_", ""):
                    return pb
        for encoded in _encoded_candidates(v) if not _depth else ():
            hit = _fold_playbook(encoded, 1) \
                if encoded != v else None
            if hit in PLAYBOOKS:
                return hit
    return _plain_str(v)


def phase_group(raw: str | None) -> str:
    """Group a raw AMD phase label for the routing matrix."""
    if not isinstance(raw, (str, bytes, bytearray)):
        return "unknown"
    # Stored label: a lying __eq__/__hash__ must not group
    # "trend_up" as expansion (modes6a); respelled dress of a
    # known label groups with it, never as unknown (modes10b).
    folded = _fold_phase(raw)
    return folded if folded in PHASE_GROUPS else "unknown"


@dataclass(frozen=True)
class CellStats:
    n: int = 0
    win_rate: float = 0.0     # %
    avg_r: float = 0.0
    total_r: float = 0.0


def _snapshot_cell(c) -> CellStats:
    """Plain copy of an evaluated cell: mutating the caller's
    CellStats (object.__setattr__ past frozen) must not rewrite
    the table/matrix record it was evaluated into (modes7a).
    Each field is read exactly once."""
    n = _plain_int(getattr(c, "n", None))
    win = _finite(getattr(c, "win_rate", None))
    avg = _finite(getattr(c, "avg_r", None))
    total = _finite(getattr(c, "total_r", None))
    return CellStats(n=n if n is not None else 0,
                     win_rate=win if win is not None else 0.0,
                     avg_r=avg if avg is not None else 0.0,
                     total_r=total if total is not None else 0.0)


def _cell_consistent(n: int, win, avg: float, total) -> bool:
    """Aggregates that contradict each other are corrupt
    evidence, never a muted cell: 100% wins averaging negative
    R, a win% that is not a count of wins, or a total_r whose
    sign/magnitude belies avg_r x n (modes7a).  A zero total_r
    is the hand-built-cell default (absent), not a claim."""
    if win is not None:
        if not 0.0 <= win <= 100.0:
            return False
        if win == 100.0 and avg < 0.0:
            return False
        wins = win * n / 100.0
        if abs(wins - round(wins)) > n * 0.0005 + 1e-9:
            return False
    if total:
        if (total < 0.0) != (avg < 0.0):
            return False
        expected = avg * n
        if math.isfinite(expected) and abs(total) < 1.7e308 \
                and abs(total - expected) > max(
                    0.01 * n, 0.01 * abs(expected)):
            return False
    return True


def build_matrix(outcomes, states) -> dict[tuple[str, str], CellStats]:
    """Slice shadow-book outcomes by (phase group × playbook).

    ``outcomes`` are harness Outcomes (each signal simulated
    standalone); ``states`` are the featured MarketStates the signals
    were scanned from — the phase is the AMD label AT the signal bar,
    and the playbook is the detector's own ``playbook_of`` definition,
    so the matrix and the router can never drift apart.
    """
    agg: dict[tuple[str, str], list[float]] = {}
    if not isinstance(states, (list, tuple)) or not states \
            or outcomes is None \
            or isinstance(outcomes, (str, bytes, dict)):
        # States are indexed by signal position: a generator /
        # string / dict has no honest slot for a signal bar.
        return {}
    states = _plain_seq(states)
    # Bounded consumption: an endless/hostile outcome container
    # must not hang the matrix; a shadow book carries at most a
    # few outcomes per bar (feed11b).
    _cap = max(1024, len(states) * 8)
    plain_outcomes = _plain_seq(outcomes)
    if plain_outcomes is not None:
        if len(plain_outcomes) > _cap:
            return {}
        outcomes = plain_outcomes
    else:
        try:
            bounded = []
            for _o in outcomes:
                bounded.append(_o)
                if len(bounded) > _cap:
                    return {}
            outcomes = bounded
        except TypeError:
            return {}
    for o in outcomes:
        # A negative index must not wrap to the LAST state (phase
        # misattributed from the future), an out-of-range index or a
        # corrupt R is absent — one NaN outcome used to poison the
        # cell avg to NaN, and NaN < 0 is False, silently un-muting
        # a measured losing cell.
        # Stored index: a lying __index__ pointing at slot 0 must
        # not attribute an out-of-range outcome to that state.
        # Snapshot once: a flipping signal/phase property must
        # not validate one object and attribute another (modes7a).
        sig = getattr(o, "signal", None)
        idx = _plain_int(getattr(sig, "index", None))
        if idx is None or not 0 <= idx < len(states):
            continue
        st = states[idx]
        if st is None:
            continue
        # A string R ("-1.5") was coerced into the matrix and
        # muted cells on fabricated stats; exact Decimal/
        # Fraction/numpy R is measured dress, masked is absent.
        r = _finite(getattr(o, "r_net", None))
        if r is None:
            continue
        # Forged outcome geometry is corrupt evidence: entry
        # must be the bar after the signal, exit at/after entry,
        # hold the exit-signal span, reason in the simulator
        # vocabulary.  A moon/live_fill outcome minting a muted
        # cell is fabricated sample (modes9c).
        entry_raw = getattr(o, "entry_index", None)
        exit_raw = getattr(o, "exit_index", None)
        hold_raw = getattr(o, "hold_bars", None)
        reason_raw = getattr(o, "exit_reason", None)
        entry_i = _plain_int(entry_raw)
        exit_i = _plain_int(exit_raw)
        hold = _plain_int(hold_raw)
        reason = _plain_str(reason_raw)
        # Absent geometry (legacy duck outcome) carries no
        # claim; present-but-forged geometry is corrupt.
        if (entry_raw is not None
                    and (entry_i is None
                         or entry_i - idx not in (0, 1))) \
                or (exit_raw is not None
                    and (exit_i is None or exit_i < idx
                         or (entry_i is not None
                             and exit_i < entry_i))) \
                or (hold_raw is not None
                    and (hold is None or hold < 1
                         or (exit_i is not None
                             and entry_i is not None
                             and hold != exit_i - entry_i + 1))) \
                or (reason_raw is not None
                    and reason not in ("target", "stop", "timeout",
                                       "trail")):
            continue
        kind = _plain_str(getattr(sig, "kind", None))
        if not isinstance(kind, str) or not kind:
            continue
        features = getattr(st, "features", None)
        if features is None:
            raw = None
        else:
            phase_obj = getattr(features, "phase", None)
            if not hasattr(phase_obj, "phase"):
                # A corrupt feature read is absent, not "unknown"
                # phase evidence (features=None is honest absent).
                continue
            raw = phase_obj.phase
        try:
            playbook = playbook_of(st, kind)
        except (AttributeError, TypeError, ValueError):
            continue
        playbook = _plain_str(playbook)
        if not isinstance(playbook, str) or not playbook:
            continue
        key = (phase_group(raw), playbook)
        agg.setdefault(key, []).append(r)
    cells: dict[tuple[str, str], CellStats] = {}
    for key, rs in agg.items():
        # Scaled mean: 40 x -1e308 overflows a plain sum/mean to
        # -inf, and a non-finite avg_r silently un-muted the loser.
        scale = max(abs(r) for r in rs)
        avg = (scale * (math.fsum(r / scale for r in rs) / len(rs))
               if scale > 0 else 0.0)
        total = avg * len(rs)
        if not math.isfinite(total):
            total = math.copysign(1.7976931348623157e308, total)
        cells[key] = CellStats(
            n=len(rs),
            win_rate=sum(1 for r in rs if r > 0) / len(rs) * 100.0,
            avg_r=float(avg),
            total_r=float(total))
    return cells


def _plain_muted(muted):
    """Plain muted frozenset, or None when the stored shape is
    corrupt (forged past the frozen gate): every entry a
    (phase-vocab, playbook) pair of stored plain strings."""
    if isinstance(muted, dict):
        entries = list(dict.copy(muted).keys())
    elif isinstance(muted, (set, frozenset)):
        entries = set.copy(muted) if isinstance(muted, set) \
            else frozenset.copy(muted)
    elif isinstance(muted, (list, tuple)):
        entries = _plain_seq(muted)
    else:
        return None
    plain = set()
    for k in entries:
        pair = _plain_seq(k) if isinstance(k, tuple) else None
        if pair is None or len(pair) != 2:
            return None
        phase = _fold_phase(pair[0])
        playbook = _fold_playbook(pair[1])
        if phase not in PHASE_GROUPS \
                or playbook not in PLAYBOOKS:
            return None
        plain.add((phase, playbook))
    return frozenset(plain)


def _cell_items(cells):
    """(key, cell) items from a dict, a list/tuple of pairs, or
    a bounded generator of pairs: container dress must not
    drop measured dissent (feed13b).  Junk shapes are absent."""
    if isinstance(cells, dict):
        return list(dict.copy(cells).items())
    if isinstance(cells, (str, bytes)):
        return []
    seq = _plain_seq(cells)
    if seq is None:
        seq = []
        try:
            for item in cells:
                seq.append(item)
                if len(seq) > 1000:
                    break
        except TypeError:
            return []
    items = []
    for item in seq[:1000]:
        pair = _plain_seq(item) if isinstance(
            item, (tuple, list)) else None
        if pair is not None and len(pair) == 2:
            items.append((pair[0], pair[1]))
    return items


@dataclass(frozen=True)
class RouteTable:
    """Muting rules derived from a measured matrix.

    ``cap_for`` is the duck-typed hook the detector calls: it returns
    the score cap for a (phase, playbook) pair, or None when the pair
    is not muted.  The cap sits one point below the golden threshold
    (59 vs 60) — the same "visible but never a Golden Swing" pattern
    as the Phase-4 MTF veto.
    """

    cells: dict = field(default_factory=dict)
    muted: frozenset = frozenset()
    min_n: int = MUTE_MIN_N
    cap: float = 59.0
    golden_threshold: float = 60.0

    def __post_init__(self):
        # A non-finite cap is no cap at all while the cell still
        # reads muted; a cap at/above the golden threshold
        # mutes nothing while reading muted.  Junk muted
        # entries (unknown phase vocabulary) can never match
        # honestly — phase_group only ever returns PHASE_GROUPS.
        # Frozen + copied cells: mutating the caller's dict (or
        # table.cap = nan after construction) used to rewrite the
        # measured table under the detector.
        thr = _finite(self.golden_threshold)
        object.__setattr__(
            self, "golden_threshold",
            thr if thr is not None and thr >= 0.001 else 60.0)
        cap = _finite(self.cap)
        object.__setattr__(
            self, "cap",
            cap if cap is not None and 1e-9 <= cap
            < self.golden_threshold
            else _cap_below(self.golden_threshold))
        min_n = _plain_int(self.min_n)
        object.__setattr__(
            self, "min_n",
            min_n if min_n is not None and min_n >= MUTE_MIN_N
            else MUTE_MIN_N)
        # Stored entries: dict.copy/list.copy bypass a lying
        # subclass's items()/__iter__; plain str entries bypass
        # lying __eq__/__hash__ vocabulary matches (modes6a).
        # Snapshot EVERY cell (a duck cell aliased to the caller
        # rewrote the table after evaluation), plain keys only,
        # and an ambiguous duplicate plain key drops the cell
        # whole rather than letting insertion order win (modes9c).
        plain_cells: dict = {}
        ambiguous_cells: set = set()
        for k, v in _cell_items(self.cells):
            pair = _plain_seq(k) if isinstance(k, tuple) else None
            if pair is None or len(pair) != 2:
                continue
            phase = _fold_phase(pair[0])
            playbook = _fold_playbook(pair[1])
            if phase not in PHASE_GROUPS \
                    or playbook not in PLAYBOOKS:
                continue
            plain_key = (phase, playbook)
            if plain_key in plain_cells:
                ambiguous_cells.add(plain_key)
                continue
            plain_cells[plain_key] = _snapshot_cell(v)
        for plain_key in ambiguous_cells:
            plain_cells.pop(plain_key, None)
        object.__setattr__(self, "cells", plain_cells)
        muted = self.muted
        if isinstance(muted, (str, bytes)):
            entries = []
        elif isinstance(muted, dict):
            # Dict-carried dissent (feed13b): keys are the
            # muted pairs, never dropped whole.
            entries = list(dict.copy(muted).keys())
        else:
            entries = _plain_seq(muted)
            if entries is None and isinstance(
                    muted, (set, frozenset)):
                entries = list(set.copy(muted)
                               if isinstance(muted, set)
                               else frozenset.copy(muted))
            if entries is None:
                # Bounded consumption of a generator/hostile
                # container: measured mutes are at most
                # phases x playbooks (feed11b).
                entries = []
                try:
                    for _entry in muted:
                        entries.append(_entry)
                        if len(entries) > 1000:
                            break
                except TypeError:
                    entries = []
            entries = entries[:1000]
        plain_entries = []
        for k in entries:
            pair = _plain_seq(k) if isinstance(
                k, (tuple, list)) else None
            if pair is None or len(pair) != 2:
                continue
            phase = _fold_phase(pair[0])
            playbook = _fold_playbook(pair[1])
            if phase in PHASE_GROUPS and playbook in PLAYBOOKS:
                plain_entries.append((phase, playbook))
        # Junk entries drop (established doctrine, modes6a: a
        # lying-vocabulary entry is not a mute); only a forged
        # muted set past the frozen gate caps at cap_for time.
        object.__setattr__(self, "muted", frozenset(plain_entries))

    def cap_for(self, phase_raw: str | None, playbook: str) -> float | None:
        playbook = _fold_playbook(playbook)
        if not isinstance(playbook, str):
            return None
        # Re-validate muted at call time: a forged muted set
        # (object.__setattr__ past the frozen gate — a string
        # crashed the membership test, lying-hash entries
        # un-muted the measured loser) fails closed: corrupt
        # muting state caps, it never silently un-mutes
        # (modes9c).
        muted = _plain_muted(self.muted)
        # A bare "continuation" kind is either continuation
        # playbook depending on BOS freshness the cap seam
        # cannot see: ambiguous dress caps if either measured
        # continuation cell is muted (feed12b).
        _group = phase_group(phase_raw)
        if muted is None or (_group, playbook) in muted or (
                playbook == "continuation" and (
                    (_group, "trend_continuation") in muted
                    or (_group, "breakout") in muted)):
            # Re-validate at call time: a forged cap (object
            # __setattr__ past the frozen gate) must not un-mute.
            thr = _finite(self.golden_threshold)
            thr = thr if thr is not None and thr >= 0.001 else 60.0
            cap = _finite(self.cap)
            if cap is None or not 1e-9 <= cap < thr:
                cap = _cap_below(thr)
            return cap
        return None


def derive_route_table(cells: dict[tuple[str, str], CellStats],
                       min_n: int = MUTE_MIN_N,
                       golden_threshold: float = 60.0) -> RouteTable:
    """Mute exactly the cells that are measured losers with enough
    sample: avg R < 0 AND n >= min_n.  Nothing else is touched."""
    plain_min = _plain_int(min_n)
    # Sample floor is doctrine, not a caller knob: min_n=1 muted
    # a cell on one trade (modes10b).
    min_n = plain_min if plain_min is not None \
        and plain_min >= MUTE_MIN_N else MUTE_MIN_N
    thr = _finite(golden_threshold)
    golden_threshold = thr if thr is not None and thr >= 0.001 else 60.0
    cell_items = _cell_items(cells)
    muted = set()
    seen: set = set()
    ambiguous: set = set()
    for key, c in cell_items:
        pair = _plain_seq(key) if isinstance(key, tuple) else None
        if pair is None or len(pair) != 2:
            continue
        phase = _fold_phase(pair[0])
        playbook = _fold_playbook(pair[1])
        if phase not in PHASE_GROUPS \
                or playbook not in PLAYBOOKS:
            continue
        plain_key = (phase, playbook)
        if plain_key in seen:
            # Two entries for one plain cell (lying-hash key):
            # which aggregate is measured is ambiguous — the
            # loser must not win by insertion order (modes7a).
            ambiguous.add(plain_key)
            continue
        seen.add(plain_key)
        # Snapshot each field once (flipping properties).
        n = _plain_int(getattr(c, "n", None))
        avg = _finite(getattr(c, "avg_r", None))
        win_raw = getattr(c, "win_rate", None)
        total_raw = getattr(c, "total_r", None)
        win = _finite(win_raw)
        total = _finite(total_raw)
        # Present-but-corrupt aggregates (NaN win, inf total,
        # string dress) are corrupt evidence, not absent fields:
        # they mint no mute (modes10b).
        if (win_raw is not None and win is None) \
                or (total_raw is not None and total is None):
            continue
        if n is not None and n >= min_n and avg is not None \
                and avg < -1e-9 \
                and _cell_consistent(n, win, avg, total):
            muted.add(plain_key)
    muted -= ambiguous
    muted = frozenset(muted)
    cap = _cap_below(golden_threshold)
    return RouteTable(cells=dict(cell_items), muted=muted,
                      min_n=min_n,
                      cap=cap, golden_threshold=golden_threshold)


def matrix_rows(cells: dict[tuple[str, str], CellStats]):
    """Full (phase × playbook) grid for reporting — observed cells
    plus explicit empty cells, in stable order."""
    # Plain-key scan: a lying-hash duplicate key silently
    # replaced the measured cell in dict.get order; an
    # ambiguous duplicate plain key is withheld empty (modes9c).
    plain: dict = {}
    ambiguous: set = set()
    for k, v in _plain_dict(cells).items():
        pair = _plain_seq(k) if isinstance(k, tuple) else None
        if pair is None or len(pair) != 2:
            continue
        phase = _fold_phase(pair[0])
        playbook = _fold_playbook(pair[1])
        if phase not in PHASE_GROUPS \
                or playbook not in PLAYBOOKS:
            continue
        plain_key = (phase, playbook)
        if plain_key in plain:
            ambiguous.add(plain_key)
            continue
        plain[plain_key] = v
    for ph in PHASE_GROUPS:
        for pb in PLAYBOOKS:
            cell = None if (ph, pb) in ambiguous \
                else plain.get((ph, pb))
            yield ph, pb, (_snapshot_cell(cell)
                           if cell is not None else CellStats())
