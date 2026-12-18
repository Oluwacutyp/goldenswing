"""Shared strategy mechanisms (Slice S1 of the GoldenSwing REAL
strategy program).

Every family slice needs the same four mechanisms; this module builds
them once, as pure functions, so the families wire into one shape
instead of inventing conflicting copies:

1. R floor — 1.50R net on the ACTUAL fill (the hot_scalp planner's
   shape, generalized).  A setup whose first target pays less does
   not trade at that target: it plans to a further target that
   clears the floor, or it does not trade.
2. TP ladder / runner — one declaration on the signal (TP1/TP2
   prices + fractions + a runner leg), one execution of it (bank
   the fractions at their levels, the runner lives while its
   thesis holds).  The declaration generalizes the narrative
   ladder shape (``live/entry.py``: TP1 +1R, TP2 +2R or the
   opposite structural level, TP3 +3R or the opposite level).
3. Hold-through-pullback policy — the progress/drift stall exits
   YIELD (defer, do not trim/exit) for one window when the
   thesis is intact AND the zone/structure is intact AND price
   has not closed through invalidation.  Never overrides a real
   invalidation, the panic rule, or the broker stop.
4. Re-entry unlock for non-zone setups — a structural anchor the
   setup DOES carry (session range, QM level, coil, value area,
   trendline/structure, or the setup's own invalidation zone)
   in place of ``zone_d``.  Same hunt detection, same
   anchor-intact check, same 2-attempt cap, same journal record
   type as the zone path.
5. Single-geometry rule — the verdict and the order are measured
   on the same executed geometry (actual fill + the playbook's
   levels).  The trigger geometry rides as evidence; the
   executed geometry is marked as the decision geometry.

Pure: no broker I/O, no state, no invented numbers.  1.50R is the
conservative fallback (the hot-scalp standard, owner order
2026-12-07, ticket 646323819) — NOT Paul's/Nina's number; no
record settles one.  Fractions 50/25/25 are the desk's standing
split (``TickConfig.partial_tiers``: 50% at 1R, 25% at 2R, 25%
at 3R).  The 1.0R ladder step is hot_scalp's
``min_ladder_step_r``: consecutive planned targets must sit at
least one risk multiple apart, or they are the same level
re-priced.
"""
from __future__ import annotations

import array
import html
import itertools
import math
import numbers
import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from fractions import Fraction

# Geo8: the constants below are exported for readers, but
# judgment reads the invariant LITERALS, never these mutable
# globals — a generator/dict-get callback fired by validation
# rebound R_FLOOR mid-read and declared a 0.5R TP1.  Same
# shape in geometry_floor / friction_gate.
#: The R floor, in net risk multiples on the actual fill.
#: Conservative fallback — the hot-scalp planner standard
#: (``live/hot_scalp.py`` ``min_planned_net_rr``).  Paul's /
#: Nina's records name no R:R number, so the conservative
#: value is taken; never tune it to one trade.
R_FLOOR = 1.50

R_FLOOR_NOTE = (
    "1.50R is the conservative fallback (the hot-scalp planner "
    "standard, owner order 2026-12-07, ticket 646323819) — NOT "
    "Paul's/Nina's number: no record settles one.")

#: Ladder fractions (TP1 / TP2 / runner) — the desk's standing
#: 50/25/25 split (``TickConfig.partial_tiers``).
LADDER_FRACTIONS = (0.50, 0.25, 0.25)

#: Consecutive ladder rungs must sit at least this many risk
#: multiples apart (hot_scalp ``min_ladder_step_r``).
LADDER_MIN_STEP_R = 1.0

#: Extension rescues only a MARGINAL floor miss: the first
#: target must already pay within 0.25R of the floor (owner
#: live 2026-12-14: 1.47R vs 1.50R).  A setup whose own
#: target pays 0.94R (ticket 646323819) is not a near-miss —
#: its thesis target does not pay, and planning it to an
#: unrelated level would trade a different setup.
EXTENSION_MIN_FIRST_R = R_FLOOR - 0.25

#: Price magnitude envelope (geo4): ratio arithmetic alone
#: passed entry/target 1e308; a price outside the executor
#: envelope is corrupt evidence, not a measurement.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7
#: Declared-target / extension bound: a ladder is short, and
#: an unbounded iterable must not drain (cap + 1 read).
_MAX_LEVELS = 64
#: Epsilon risk: a stop within this fraction of entry is
#: inside quote precision (geometry_floor's ATR rule shape).
_RISK_REL_MIN = 1e-5
#: An R multiple beyond this is corrupt, not a floor.
_R_MAX = 100.0
#: Distance envelope (geo5, executor/tick-manager shape): a
#: stop/target distance beyond half the entry price is corrupt
#: geometry, however sane its R ratio reads (stop at 1.0 on a
#: 3700 entry minted a 9248 TP1; a 1e7 target paid 999630R).
_DIST_MAX_REL = 0.5


def _num(value) -> float | None:
    """Finite real number or None, judged on the STORED value.

    Bool is not a price and a numeric string is a corrupt
    shape.  Geo6: a lying subclass (float stored 3705 claiming
    3715 via ``__float__``, int stored 2 claiming 1 via
    ``__eq__``, Fraction / numpy-scalar subclasses likewise)
    is converted through the base class's own conversion, so
    the gate measures what is stored, never what is claimed.
    A custom ``numbers.Real`` registration has no stored
    value to judge — refused, its ``__float__`` never invoked.
    Decimal stays refused (geo5): not a producer number here.
    Honest numpy scalars convert through numpy's own generic
    base, found in the MRO (no numpy import in this module)."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, Fraction):
            out = Fraction.__float__(value)
        else:
            out = None
            for base in type(value).__mro__[1:]:
                if base.__module__ == "numpy" \
                        and base.__name__ == "generic":
                    out = base.__dict__["__float__"](value)
                    break
            if out is None:
                return None
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _stored_str(value) -> str | None:
    """The stored text of a string, as a plain str, or None.
    A str subclass claiming another role/source via ``__eq__``
    (stored "junk", claiming "tp1") reads as its stored text."""
    if not isinstance(value, str):
        return None
    out = str.__str__(value)
    return out if type(out) is str else None


_SECRET_RE = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{8,}|bearer\s+\S+|"
    r"(?:api[_-]?key|token|secret|password|passwd)\s*[:=]\s*\S+|"
    r"\b[A-Fa-f0-9]{32,}\b|\b[A-Za-z0-9_+/=-]{40,}\b)")


def _scrub_text(text: str) -> str:
    """Secret-shaped substrings never ride a journaled
    reason/detail/label (geo9): a forged detail or extension
    source carrying a credential shape is redacted, the
    verdict itself unchanged."""
    return _SECRET_RE.sub("[redacted]", text)


def _num_text(value: float, places: int = 2,
              boundary: float | None = None,
              exact: bool = False) -> str:
    """Boundary-honest rendering (geo9): 1.4999R must not
    print as 1.50R beside a 1.50R floor, and a sub-cent
    price must not print as the floor price.  Values whose
    short form does not dress across the boundary keep it;
    dressed values print the deciding precision."""
    dressed = boundary is not None \
        and round(value, places) == round(boundary, places) \
        and abs(value - boundary) > 1e-12
    sub_cent = exact and abs(value * 100
                             - round(value * 100)) > 1e-6
    if not dressed and not sub_cent:
        return f"{value:.{places}f}"
    text = f"{value:.10f}".rstrip("0")
    if "." in text:
        whole, frac = text.split(".")
        text = whole + "." + frac.ljust(places, "0")
    return text

def _price(value) -> float | None:
    out = _num(value)
    return out if out is not None \
        and 1e-4 <= out <= 1e7 else None


def _direction(value) -> int:
    """Exactly +1/-1 on the stored value; True/1.9/"1"/2/-2/
    "long" and a lying int subclass are corrupt, never
    truncated or believed."""
    out = _num(value)
    if out == 1.0:
        return 1
    if out == -1.0:
        return -1
    return 0


def _stored_iter(values):
    """Iterator over a stored container's own items, read
    through the base class — or None when ``values`` is not a
    stored container.  Geo6/7: a list/tuple/set/deque/array/
    ndarray subclass is judged on what it stores, never a
    lying ``__iter__`` claiming a clearing target list.  A
    masked array reads through the masked base, so a masked
    rung stays masked (geo6).  No user code runs here."""
    for base, kind in ((list, list), (tuple, tuple),
                       (frozenset, frozenset), (set, set),
                       (deque, deque), (array.array, array.array)):
        if isinstance(values, kind):
            return base.__iter__(values)
    masked = None
    for base in type(values).__mro__:
        if base.__module__.startswith("numpy.ma") \
                and base.__name__ == "MaskedArray":
            masked = base
            break
        if base.__module__ == "numpy" \
                and base.__name__ == "ndarray":
            return (masked or base).__iter__(values)
    return None


def _bounded_seq(values, cap=64):
    """At most ``cap + 1`` items of an iterable, or None when
    the container is corrupt / hostile / over the cap.  A
    scalar is one item; None is [].  Never drains unbounded."""
    if values is None:
        return []
    # Bytes-like containers iterate byte values, not prices
    # (geo7: bytearray([12]) minted a trade on a 10.0 entry);
    # a string iterates characters, a dict labels.
    if isinstance(values, (str, bytes, bytearray, dict,
                               memoryview)):
        return None
    try:
        it = _stored_iter(values)
        if it is None:
            it = iter(values)
        seq = list(itertools.islice(it, cap + 1))
    except TypeError:
        return [values]
    except Exception:  # noqa: BLE001 - hostile iterable
        return None
    return seq if len(seq) <= cap else None


def _bounded_seqs(containers) -> list:
    """Bounded snapshots of several containers, stored
    containers first (geo7): a generator consumed first must
    not forge — by appending to or mutating — a stored
    container read second.  Stored snapshots run no user
    code, so taking them first closes the window."""
    pending = object()
    seqs: list = [pending] * len(containers)
    for stored_first in (True, False):
        for i, values in enumerate(containers):
            if seqs[i] is not pending:
                continue
            if values is None:
                seqs[i] = []
            elif (_stored_iter(values) is not None) \
                    is stored_first:
                seqs[i] = _bounded_seq(values)
    return seqs


def _prices_from_seq(seq) -> list[float] | None:
    if seq is None:
        return None
    out = [_price(v) for v in seq]
    return None if any(v is None for v in out) else out


def _price_list(values) -> list[float] | None:
    """Declared prices as a list, or None when the container or
    any element is corrupt.  A string iterates characters and a
    dict iterates labels — neither is a target list.  A scalar
    price is one declared target.  None/empty is []."""
    return _prices_from_seq(_bounded_seq(values))


# Deep-snapshot sentinel: a nested value too deep / wide /
# respelled to snapshot is junk wherever it is judged.
_JUNK = object()


def _snapshot_value(value, registry=None):
    """A deep copy of a nested container value (geo7).

    Two phases: every stored container is copied first, with
    no user callback; only then is each copied dict's own
    ``get`` checked against its stored items (the geo5
    hostile-dict rule — a deep copy must not launder a
    hostile dict into a plain one).  A disagreeing/raising
    dict node becomes junk in the copy.  By the time any
    callback fires, everything judged is already copied, so
    the callback cannot rewrite legs/fractions in place
    while they are being validated.  Scalars pass through
    and are judged on their stored value downstream."""
    own_registry = registry is None
    if own_registry:
        registry = []

    def snap(v, depth, setter):
        if depth > 6:
            return _JUNK
        if isinstance(v, dict):
            try:
                items = list(dict.items(v))
            except Exception:  # noqa: BLE001 - hostile dict
                return _JUNK
            if len(items) > 64 or any(
                    type(k) is not str for k, _ in items):
                return _JUNK
            out = {}
            registry.append((v, items, setter))
            for k, item in items:
                out[k] = snap(item, depth + 1,
                              lambda junk, out=out, k=k:
                              out.__setitem__(k, junk))
            return out
        it = _stored_iter(v)
        if it is not None:
            seq = list(itertools.islice(it, 64 + 1))
            if len(seq) > 64:
                return _JUNK
            out = [None] * len(seq)
            for i, item in enumerate(seq):
                out[i] = snap(item, depth + 1,
                              lambda junk, out=out, i=i:
                              out.__setitem__(i, junk))
            return out
        return v

    root = [None]
    copied = snap(value, 0, lambda junk: root.__setitem__(0, junk))
    if own_registry:
        _run_snapshot_checks(registry)
    # With a shared registry the caller runs the checks once
    # every sibling value is copied (geo7 cross-value window:
    # a nested callback must not rewrite a not-yet-copied
    # fractions list); the root box rides the registry so a
    # disagreeing root still patches to junk.
    else:
        registry.append((None, root, None))
    return (root, copied) if not own_registry else \
        root[0] if root[0] is not None else copied


def _run_snapshot_checks(registry):
    for original, items, setter in registry:
        if original is not None \
                and not _dict_get_agrees(original, items):
            setter(_JUNK)


def _snapshot_values(values, registry=None):
    """Deep snapshots of several values, ALL copied before
    ANY get callback fires (see ``_snapshot_value``).  With a
    shared ``registry`` the checks are the caller's to run
    later; roots then resolve after those checks."""
    own = registry is None
    if own:
        registry = []
    roots = [_snapshot_value(v, registry) for v in values]
    if own:
        _run_snapshot_checks(registry)
        return [root[0] if root[0] is not None else copied
                for root, copied in roots]
    return roots


def _resolve_roots(roots):
    return [root[0] if root[0] is not None else copied
            for root, copied in roots]


def _machinery_snapshot():
    """Identity snapshot of the judging machinery (geo8).

    A callback fired by validation (generator ``__next__``,
    hostile dict ``get``) that replaces a helper function or
    the result class mid-judgment must not mint the verdict:
    gates snapshot machinery identity at entry and fail
    closed when it changed under them.  The checker closure
    captures the snapshot and the module dict, so replacing
    this function itself mid-judgment changes nothing."""
    names = (
        "_num", "_stored_str", "_scrub_text", "_num_text",
        "_price", "_direction",
        "_stored_iter", "_bounded_seq", "_bounded_seqs",
        "_prices_from_seq", "_price_list", "_snapshot_value",
        "_run_snapshot_checks", "_snapshot_values",
        "_resolve_roots", "_machinery_snapshot", "_net_r",
        "_dict_stored", "_dict_get_agrees", "_dict_snapshot",
        "_dict_snapshots", "_canonical_key",
        "_prepare_extensions", "_extension_levels",
        "assess_r_floor", "assess_tp1_qualification",
        "_valid_legs", "LadderDeclaration", "declare_ladder",
        "_ladder_legs", "_banked_roles", "ladder_progress",
    )
    module_globals = globals()
    snapshot = tuple(module_globals.get(name) for name in names)

    def unchanged() -> bool:
        return tuple(module_globals.get(name)
                     for name in names) == snapshot

    return unchanged


# ------------------------------------------------------- 1. R floor
def _net_r(*, attainable: float, stop: float, target: float,
           direction: int, spread: float) -> float:
    """Net R of one target, on the hot_scalp planner's math
    (``live/hot_scalp.py`` ``_plan_targets``): risk from the
    attainable entry to the structural stop; the exit
    half-spread comes off the leg's reward."""
    risk = (attainable - stop) * direction
    if not math.isfinite(risk) or risk <= 0:
        return 0.0
    gross = (target - attainable) * direction
    net = (gross - float(spread) / 2.0) / risk
    return net if math.isfinite(net) else 0.0


def _dict_stored(mapping, registry=None):
    """(deep snapshot, original items) of a dict's STORED
    content, read with no user callback, or None.  Geo6: a
    dict subclass whose ``get`` claims a valid leg/ladder
    while storing junk is read through ``dict.items``.
    Keys must be exact plain strings: a lying str-subclass
    key (stored "junk", claiming "price" via hash/eq) is
    corrupt, never a field.  Geo7: values are deep-copied
    here, before any ``get`` callback can fire, so the
    callback cannot rewrite nested legs/fractions in place
    while they are being validated."""
    if not isinstance(mapping, dict):
        return None
    try:
        items = list(dict.items(mapping))
    except Exception:  # noqa: BLE001 - hostile dict subclass
        return None
    if any(type(k) is not str for k, _ in items):
        return None
    if registry is not None:
        # Checks deferred to the caller; values resolve then.
        roots = _snapshot_values([v for _, v in items], registry)
        return (({k: root for (k, _), root
                  in zip(items, roots)}, items), True)
    copied = _snapshot_values([v for _, v in items])
    return ({k: v for (k, _), v in zip(items, copied)}, items)


def _dict_get_agrees(mapping, items) -> bool:
    # A dict whose own ``get`` disagrees with its stored items
    # (or raises — geo5's hostile dict) is corrupt shape, even
    # when the stored items look valid: two readings of one
    # record is exactly the ambiguity fail-closed rejects.
    # The snapshot taken before this check is what gets judged
    # either way; the callback cannot rewrite it (geo7).
    for key, value in items:
        try:
            if mapping.get(key) is not value:
                return False
        except Exception:  # noqa: BLE001 - hostile dict subclass
            return False
    return True


def _dict_snapshot(mapping) -> dict | None:
    """A dict's STORED items as a plain dict, read once, or
    None (see ``_dict_stored``)."""
    stored = _dict_stored(mapping)
    if stored is None:
        return None
    snapshot, items = stored
    return snapshot if _dict_get_agrees(mapping, items) else None


def _dict_snapshots(seq) -> list:
    """Snapshots of every dict in ``seq`` (None elsewhere),
    ALL stored content copied before ANY ``get`` callback
    fires (geo7): leg 1's callback mutating leg 2's dict in
    place must not rewrite the ladder being validated."""
    stored = [_dict_stored(item) for item in seq]
    out = []
    for item, entry in zip(seq, stored):
        if entry is None:
            out.append(None)
            continue
        snapshot, items = entry
        out.append(snapshot
                   if _dict_get_agrees(item, items) else None)
    return out


# Homoglyphs that respell a field name without changing how
# it reads (Cyrillic/Greek lookalikes of Latin letters).
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "А": "A", "В": "B", "Е": "E",
    "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "ο": "o", "ρ": "p",
    "τ": "t", "ν": "v", "ι": "i", "κ": "k",
})


def _canonical_key(key: str) -> str:
    """A field name with every respelling folded away (geo9):
    percent/entity/literal-escape decoding, fullwidth and
    circled forms (NFKC), homoglyphs, combining marks and
    format characters, case, leet (tpI/tp|/leg5/fracti0ns),
    and punctuation — every respelling of a known journal
    field canonicalizes to the field itself, so a respelled
    duplicate beside the real field is a forged journal."""
    folded = key
    for _ in range(3):
        decoded = html.unescape(re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), folded))
        decoded = re.sub(
            r"\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1) or m.group(2), 16)),
            decoded)
        if decoded == folded:
            break
        folded = decoded
    folded = unicodedata.normalize("NFKD", folded) \
        .translate(str.maketrans({
            "а": "a", "е": "e", "о": "o", "р": "p",
            "с": "c", "у": "y", "х": "x", "А": "A",
            "В": "B", "Е": "E", "К": "K", "М": "M",
            "Н": "H", "О": "O", "Р": "P", "С": "C",
            "Т": "T", "Х": "X", "ο": "o", "ρ": "p",
            "τ": "t", "ν": "v", "ι": "i", "κ": "k",
        })).casefold()
    leet = str.maketrans({
        "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
        "7": "t", "8": "b", "@": "a", "$": "s", "|": "i",
        "!": "i", "l": "i"})
    return "".join(
        ch for ch in folded.translate(leet)
        if ch.isalnum()
        and not unicodedata.category(ch).startswith("M"))


def _prepare_extensions(values):
    """Extension entries snapshotted with no user callback,
    or None when the container is corrupt.  Geo7: a stored
    container is prepared BEFORE a generator of declared
    targets is consumed, so the generator cannot forge an
    extension level by appending to / mutating the container
    mid-read; every dict's stored content is copied before
    any ``get`` callback fires (that check is deferred to
    judging, where it can no longer rewrite anything)."""
    seq = _bounded_seq(values)
    if seq is None:
        return None
    # One shared registry: NO get callback fires during
    # prepare, nested or otherwise (see docstring).
    registry: list = []
    prepared = []
    for item in seq:
        if isinstance(item, dict):
            prepared.append(
                ("dict", _dict_stored(item, registry), item))
        elif isinstance(item, (list, tuple)):
            prepared.append(
                ("pair", _snapshot_value(item, registry), None))
        else:
            prepared.append(("junk", None, None))
    return prepared, registry


def _extension_levels(values=None, prepared=_JUNK
                      ) -> list[tuple[float, str]]:
    """Real levels beyond the declared targets, with provenance.

    Each entry is ``(price, source)`` or a dict carrying
    ``level``/``target``/``price`` + ``source``.  Corrupt
    entries are dropped, never coerced: a string price, a bool,
    NaN — none is a real level, and an invented extension
    would trade geometry nobody measured.  A level without a
    named source is dropped too: provenance is the point."""
    unchanged = _machinery_snapshot()
    if prepared is _JUNK:
        prepared = _prepare_extensions(values)
    if prepared is None:
        return []
    entries, registry = prepared
    # Deferred get-agreement checks (geo7): every stored
    # snapshot already exists, so a callback mutating a later
    # entry in place rewrites nothing that gets judged.
    _run_snapshot_checks(registry)
    snaps = []
    for kind, entry, original in entries:
        if kind == "dict" and entry is not None:
            (snap_roots, items), _deferred = entry
            snapshot = {k: _resolve_roots([root])[0]
                        for k, root in snap_roots.items()}
            snaps.append(snapshot if _dict_get_agrees(
                original, items) else None)
        else:
            snaps.append(None)
    out: list[tuple[float, str]] = []
    for (kind, item, _original), snap in zip(entries, snaps):
        if kind == "dict":
            # Stored items, read once (geo6): a lying dict
            # subclass, a respelled/extra key, or two price
            # fields disagreeing (level vs price) is ambiguous
            # provenance — the entry is dropped, never guessed.
            if snap is None or not set(snap) <= {
                    "level", "target", "price", "source"}:
                continue
            price_keys = [k for k in ("level", "target", "price")
                          if k in snap]
            if len(price_keys) != 1 or "source" not in snap:
                continue
            price = _price(snap[price_keys[0]])
            source = _stored_str(snap["source"])
        elif kind == "pair":
            # Stored pair (geo6): a tuple subclass lying via
            # __getitem__/__len__ reads as what it stores.
            pair = _bounded_seq(
                _resolve_roots([item])[0], cap=2)
            if pair is None or len(pair) != 2:
                continue
            price, source = _price(pair[0]), _stored_str(pair[1])
        else:
            continue
        # Provenance is a named real source family, not any
        # string: the runner stamps census pattern/PD/block
        # levels, structural zones, the opposing zone.
        # Family boundary, not a bare prefix: "censusXYZ
        # forged" is not the census (geo5).  Stored text only
        # (geo6): a str subclass overriding strip/lower, or a
        # zero-width/BOM/homoglyph/fullwidth respelling of the
        # family name, is not the family.
        if source is None or not source.isascii() \
                or any(ord(ch) < 32 for ch in source) \
                or _SECRET_RE.search(source):
            # A credential-shaped provenance label is not a
            # source family (geo9): dropped, never journaled.
            continue
        src = source.strip().lower()
        if price is None or len(src) > 128 or not any(
                src == fam or src.startswith(fam + " ")
                for fam in ("census", "structural zone",
                            "opposing structural zone")):
            continue
        out.append((price, source.strip()))
    # Geo8: machinery replaced by a callback during prepare /
    # get-agreement checks judged nothing.
    return out if unchanged() else []


def assess_r_floor(*, entry_fill: float, stop: float, direction: int,
                   targets, spread: float = 0.0,
                   floor: float = 1.50,
                   extension_levels=()) -> dict:
    """The shared R-floor gate, on the ACTUAL fill.

    ``entry_fill`` is the fill reference price (the tick mid
    for a market order, the pending level for a limit/stop —
    the price the trade actually happens at, never the zone
    midpoint or the next bar's open).  ``stop`` is the
    playbook's structural stop (its invalidation — the
    hot_scalp planner measures risk from the structural stop,
    and the ticket-646323819 proof (0.94R on stop 3786.0) is
    priced that way).  ``spread`` is the live spread in price
    units (0.0 when unmeasured — the attainable entry then
    equals the fill reference).

    Returns ``{"decision", "first_target", "first_net_r",
    "planned_target", "planned_net_r", "reason"}`` where
    ``decision`` is one of:

    - ``"trade"`` — the first target ahead clears the floor;
    - ``"plan_further"`` — the first target is below the floor
      but a further target clears it (``planned_target`` is the
      first clearing target — the trade plans to it, not to the
      sub-floor first target);
    - ``"refuse"`` — no target ahead clears the floor;
    ``extension_levels`` are real measured levels beyond the
    declared targets (structure / census pattern targets /
    zone levels, each with its source named — owner live
    2026-12-14: first target 3664.44 paid 1.47R and refused
    while the same card's census head_shoulders target
    3659.45 sat unused).  When no declared target clears,
    the nearest extension level beyond the first target that
    clears the floor becomes the planned target
    (``plan_further`` with ``extension_source`` named) —
    the floor itself never moves, and no level is invented;
    - ``"unassessed"`` — no target lies ahead at all, so the
      floor cannot be measured (the caller journals it and
      proceeds — the family slices close this by declaring
      targets; the gate refuses only what it can measure).
    """
    unchanged = _machinery_snapshot()
    fill = _price(entry_fill)
    stop_f = _price(stop)
    spread_f = 0.0 if spread is None else _num(spread)
    floor_f = _num(floor)
    d = _direction(direction)
    refuse = {"decision": "refuse", "first_target": None,
              "first_net_r": 0.0, "planned_target": None,
              "planned_net_r": 0.0}
    if fill is None or stop_f is None or d == 0:
        return {**refuse,
                "reason": "r_floor: entry/stop/direction unreadable "
                          "— cannot measure the floor"}
    if spread_f is None or spread_f < 0 \
            or spread_f > 1e7 or spread_f > fill \
            or 0 < spread_f < 1e-4:
        # A denormal/epsilon spread (geo6) is corrupt quote
        # precision, not a measured cost: it shaved the net R
        # invisibly below the floor while the float reading
        # still showed 1.50R.  Zero stays "unmeasured".
        return {**refuse,
                "reason": "r_floor: spread is not a finite "
                          "non-negative price distance — cannot "
                          "measure the floor"}
    if floor_f is None or floor_f < 1.50 or floor_f > 100.0:
        # A sub-1.50 floor arg traded a 0.001R target (geo5):
        # the floor may only rise above the owner invariant,
        # never lower it.
        return {**refuse,
                "reason": "r_floor: floor is not a finite R "
                          "multiple at/above the 1.50R invariant "
                          "— a corrupt floor never disables "
                          "the gate"}
    # The attainable entry: the executable side of the quote
    # (ask for a long, bid for a short) — the spread/slippage
    # between the mid reference and the fill is paid there.
    attainable = fill + d * spread_f / 2.0
    risk = (attainable - stop_f) * d
    if not math.isfinite(attainable) or attainable <= 0 \
            or attainable > 1e7 \
            or not math.isfinite(risk) or risk <= 0 \
            or risk <= fill * 1e-5:
        return {**refuse,
                "reason": "r_floor: no measurable risk distance "
                          "— the fill sits on the stop (or "
                          "inside quote precision)"}
    raw_risk = (fill - stop_f) * d
    if raw_risk > fill * 0.5 or spread_f > raw_risk:
        # Spread wider than the risk itself (cost/risk > 1,
        # the harness bound) or a stop half the entry away:
        # ratio arithmetic on corrupt geometry (geo5).
        return {**refuse,
                "reason": "r_floor: stop distance / spread "
                          "outside the sane envelope — corrupt "
                          "geometry, no trade"}
    # Geo7: a stored extension container is snapshotted
    # before the declared targets are consumed — a generator
    # of targets must not forge an extension level by
    # appending to / mutating it mid-read.
    prepared_ext = _prepare_extensions(extension_levels) \
        if _stored_iter(extension_levels) is not None else _JUNK
    declared = _price_list(targets)
    if not unchanged():
        return {**refuse,
                "reason": "r_floor: judging machinery replaced "
                          "mid-read — fail closed, no trade"}
    if declared is None:
        return {**refuse,
                "reason": "r_floor: a declared target is not a "
                          "positive finite price — corrupt target "
                          "geometry, no trade"}
    if any((t - attainable) * d <= 0 for t in declared):
        return {**refuse,
                "reason": "r_floor: a declared target does not pay "
                          "in the trade direction — corrupt target "
                          "geometry, no trade"}
    ahead = list(declared)
    ahead.sort(key=lambda t: (t - attainable) * d)
    if any((t - fill) * d > fill * 0.5
           or _net_r(attainable=attainable, stop=stop_f,
                     target=t, direction=d,
                     spread=spread_f) > 100.0
           for t in ahead):
        return {**refuse,
                "reason": "r_floor: a declared target is beyond "
                          "the sane envelope (distance / R) — "
                          "corrupt target geometry, no trade"}
    if not ahead:
        return {"decision": "unassessed", "first_target": None,
                "first_net_r": 0.0, "planned_target": None,
                "planned_net_r": 0.0,
                "reason": "r_floor: no target ahead of the fill — "
                          "the floor cannot be measured (no declared "
                          "target); proceeding on the setup's own "
                          "geometry, journaled"}
    first = ahead[0]
    first_r = _net_r(attainable=attainable, stop=stop_f,
                     target=first, direction=d, spread=spread_f)
    if first_r >= floor_f:
        return {"decision": "trade", "first_target": first,
                "first_net_r": first_r, "planned_target": first,
                "planned_net_r": first_r,
                "reason": f"r_floor: first target {_num_text(first, exact=True)} pays "
                          f"{_num_text(first_r, boundary=floor_f)}R net >= {_num_text(floor_f)}R "
                          f"(1.50R is the conservative fallback (the hot-scalp planner standard, owner order 2026-12-07, ticket 646323819) — NOT Paul's/Nina's number: no record settles one.)"}
    for t in ahead[1:]:
        net_r = _net_r(attainable=attainable, stop=stop_f,
                       target=t, direction=d, spread=spread_f)
        if net_r >= floor_f:
            return {"decision": "plan_further",
                    "first_target": first, "first_net_r": first_r,
                    "planned_target": t, "planned_net_r": net_r,
                    "reason": f"r_floor: first target {_num_text(first, exact=True)} "
                              f"pays {_num_text(first_r, boundary=floor_f)}R net < "
                              f"{_num_text(floor_f)}R — planning to "
                              f"the further target {_num_text(t, exact=True)} "
                              f"({_num_text(net_r, boundary=floor_f)}R net) instead"}
    # No declared target clears: extend to the nearest REAL
    # level beyond the first target that does (owner live
    # 2026-12-14).  The sub-floor first target is dropped as
    # the planned rung exactly as in plan_further above, so
    # ladder spacing is measured from the planned target.
    extensions = sorted(
        ((p, s) for p, s in _extension_levels(
            extension_levels, prepared=prepared_ext)
         if (p - first) * d > 0),
        key=lambda ps: (ps[0] - attainable) * d) \
        if first_r >= floor_f - 0.25 else []
    if not unchanged():
        return {**refuse, "first_target": first,
                "first_net_r": first_r,
                "reason": "r_floor: judging machinery replaced "
                          "mid-read — fail closed, no trade"}
    for price, source in extensions:
        net_r = _net_r(attainable=attainable, stop=stop_f,
                       target=price, direction=d, spread=spread_f)
        if (price - fill) * d > fill * 0.5 \
                or net_r > 100.0:
            continue  # absurd level: dropped, never planned to
        if net_r >= floor_f:
            return {"decision": "plan_further",
                    "first_target": first, "first_net_r": first_r,
                    "planned_target": price,
                    "planned_net_r": net_r,
                    "extension_source": source,
                    "reason": f"r_floor: first target {_num_text(first, exact=True)} "
                              f"pays {_num_text(first_r, boundary=floor_f)}R net < "
                              f"{_num_text(floor_f)}R — extending to "
                              f"the real level {_num_text(price, exact=True)} "
                              f"({source}, {_num_text(net_r, boundary=floor_f)}R net) "
                              f"instead of refusing"}
    return {"decision": "refuse", "first_target": first,
            "first_net_r": first_r, "planned_target": None,
            "planned_net_r": 0.0,
            "reason": f"r_floor: first target {_num_text(first, exact=True)} pays "
                      f"{_num_text(first_r, boundary=floor_f)}R net < {_num_text(floor_f)}R "
                      f"and no further target or real extension "
                      f"level clears the floor — "
                      f"no trade at this target (1.50R is the conservative fallback (the hot-scalp planner standard, owner order 2026-12-07, ticket 646323819) — NOT Paul's/Nina's number: no record settles one.)"}


def assess_tp1_qualification(*, entry: float, stop: float,
                             direction: int, targets,
                             floor: float) -> dict:
    """A family's TP1 QUALIFICATION gate — not order
    authorization.  Some families (session_range, slice S6)
    declare a first-target qualification floor BELOW the
    1.50R invariant: the signal may exist/journal when TP1
    pays the family floor, while the ladder declaration and
    the order path still enforce ``R_FLOOR`` on the actual
    fill (a 1.13R breakout fires, its ladder is empty, the
    order path refuses/re-plans — Battery33).  Routing that
    qualification through ``assess_r_floor(floor=1.0)`` made
    geo5's corrupt-floor hardening refuse every session
    signal (battery38 slice A); the two floors are different
    mechanisms and now have different doors.

    Same fail-closed envelopes as ``assess_r_floor`` (price
    magnitude, epsilon risk, distance/R sanity, targets
    strictly ahead); the qualification floor itself must be
    a finite real in (0, R_FLOOR] — stricter than the
    invariant is ``assess_r_floor``'s job, and a corrupt
    floor never qualifies anything.  Decision is "trade"
    ONLY when the FIRST target clears the family floor (no
    plan_further: a compressed pattern is skipped, not
    re-targeted); "refuse" otherwise.  "trade" here means
    qualified to exist as a signal — never that an order
    may place below the 1.50R invariant."""
    refuse = {"decision": "refuse", "first_target": None,
              "first_net_r": 0.0, "planned_target": None,
              "planned_net_r": 0.0}
    unchanged = _machinery_snapshot()
    fill = _price(entry)
    stop_f = _price(stop)
    floor_f = _num(floor)
    d = _direction(direction)
    if fill is None or stop_f is None or d == 0:
        return {**refuse,
                "reason": "tp1_qualification: entry/stop/"
                          "direction unreadable — cannot "
                          "measure the qualification"}
    if floor_f is None or floor_f <= 0 or floor_f > 1.50:
        return {**refuse,
                "reason": "tp1_qualification: floor is not a "
                          "finite R multiple in (0, 1.50R] — "
                          "a corrupt floor never qualifies"}
    risk = (fill - stop_f) * d
    if not math.isfinite(risk) or risk <= 0 \
            or risk <= fill * 1e-5 \
            or risk > fill * 0.5:
        return {**refuse,
                "reason": "tp1_qualification: no measurable "
                          "risk distance inside the sane "
                          "envelope — corrupt geometry"}
    declared = _price_list(targets)
    if not unchanged():
        return {**refuse,
                "reason": "tp1_qualification: judging machinery "
                          "replaced mid-read — fail closed"}
    if declared is None or not declared:
        return {**refuse,
                "reason": "tp1_qualification: no declared "
                          "target — nothing to qualify"}
    if any((t - fill) * d <= 0 for t in declared):
        return {**refuse,
                "reason": "tp1_qualification: a declared "
                          "target does not pay in the trade "
                          "direction — corrupt geometry"}
    ahead = sorted(declared, key=lambda t: (t - fill) * d)
    if any((t - fill) * d > fill * 0.5
           or _net_r(attainable=fill, stop=stop_f, target=t,
                     direction=d, spread=0.0) > 100.0
           for t in ahead):
        return {**refuse,
                "reason": "tp1_qualification: a declared "
                          "target is beyond the sane "
                          "envelope — corrupt geometry"}
    first = ahead[0]
    first_r = _net_r(attainable=fill, stop=stop_f,
                     target=first, direction=d, spread=0.0)
    if first_r >= floor_f:
        return {"decision": "trade", "first_target": first,
                "first_net_r": first_r,
                "planned_target": first,
                "planned_net_r": first_r,
                "reason": f"tp1_qualification: first target "
                          f"{_num_text(first, exact=True)} pays {_num_text(first_r, boundary=floor_f)}R "
                          f">= the family {_num_text(floor_f)}R "
                          f"qualification floor (the 1.50R "
                          f"invariant still governs the "
                          f"ladder and the order path)"}
    return {"decision": "refuse", "first_target": first,
            "first_net_r": first_r, "planned_target": None,
            "planned_net_r": 0.0,
            "reason": f"tp1_qualification: first target "
                      f"{_num_text(first, exact=True)} pays {_num_text(first_r, boundary=floor_f)}R < "
                      f"the family {_num_text(floor_f)}R "
                      f"qualification floor — skipped, "
                      f"not re-targeted"}


# ------------------------------------------------- 2. TP ladder

def _valid_legs(raw, direction: int = 0) -> list | None:
    """A complete declared ladder's legs, cleaned — or None.

    Geo5: a forged/partial ladder banked real fractions (a
    lone tp2, a tp1 at price 1.0 banking 100%, duplicate
    roles, sub-floor / <1R-apart rungs).  Only the exact
    declared shape executes: tp1/tp2/runner in order, the
    standing 50/25/25 fractions, TP1 >= 1.50R, rungs >= 1.0R
    apart and <= 100R, whitelisted sources, and price gaps
    proportional to the R gaps (one implied risk, one implied
    entry inside the sane envelope).  Anything else is no
    ladder — bank nothing, journal nothing."""
    unchanged = _machinery_snapshot()
    if isinstance(raw, (str, bytes, bytearray, dict,
                             memoryview)):
        return None
    seq = _bounded_seq(raw)
    if seq is None or len(seq) != 3:
        return None
    legs = []
    # All legs snapshotted before any get callback fires
    # (geo7): leg 1's callback mutating leg 2 in place must
    # not rewrite the ladder being validated.
    snaps = _dict_snapshots(seq)
    for snap, role, frac in zip(snaps, ("tp1", "tp2", "runner"),
                                (0.50, 0.25, 0.25)):
        # Stored items, exact declared keys (geo6): a lying
        # dict subclass, an extra/respelled key ("price\\u200b"
        # beside "price"), a str subclass claiming the role/
        # source, or a lying price scalar is no declared leg.
        if snap is None or set(snap) != {
                "role", "price", "fraction", "r_multiple",
                "source"} \
                or _stored_str(snap["role"]) != role:
            return None
        price = _price(snap["price"])
        fraction = _num(snap["fraction"])
        mult = _num(snap["r_multiple"])
        source = _stored_str(snap["source"])
        if price is None or fraction != frac \
                or mult is None or source not in (
                    "structural_target", "r_rung"):
            return None
        legs.append({"role": role, "price": price,
                     "fraction": frac, "r_multiple": mult,
                     "source": source})
    mults = [leg["r_multiple"] for leg in legs]
    # Tolerance is float-division noise only (geo6): the old
    # 1e-9 window banked a 1.50R-minus-5e-10 TP1.
    if mults[0] < 1.50 - 1e-12 or mults[2] > 100.0 \
            or mults[1] - mults[0] < 1.0 - 1e-12 \
            or mults[2] - mults[1] < 1.0 - 1e-12:
        return None
    gaps = [legs[1]["price"] - legs[0]["price"],
            legs[2]["price"] - legs[1]["price"]]
    d = direction or (1 if gaps[0] > 0 else -1 if gaps[0] < 0
                      else 0)
    if d == 0 or any(gap * d <= 0 for gap in gaps):
        return None
    risks = [abs(gap) / (mults[i + 1] - mults[i])
             for i, gap in enumerate(gaps)]
    if abs(risks[0] - risks[1]) > 1e-6 * max(risks):
        return None  # price/R gaps disagree: forged geometry
    risk = risks[0]
    entry = legs[0]["price"] - d * mults[0] * risk
    if _price(entry) is None or risk <= entry * 1e-5 \
            or risk > entry * 0.5 \
            or mults[2] * risk > entry * 0.5:
        return None
    return legs if unchanged() else None


@dataclass
class LadderDeclaration:
    """One declared TP ladder: TP1/TP2 prices + fractions + a
    runner leg.  The declaration rides the signal/candidate;
    the management path executes it (``ladder_progress``)."""

    tp1: float | None
    tp2: float | None
    runner: float | None
    legs: list = field(default_factory=list)

    def __post_init__(self):
        # Exact type only (geo6): a subclass with flipping
        # tp1/legs properties validated as one ladder and
        # banked as another (TOCTOU).  The declaration is a
        # snapshot: tp fields normalize to their stored plain
        # float (junk -> None), and legs are copied out of the
        # caller's containers, so mutating the input list/dicts
        # after declaration cannot rewrite the ladder.
        # Geo8: exact type via __bases__, not the module
        # global — the global may be rebound mid-judgment
        # (checkpoint construction must still validate).
        if type(self).__bases__ != (object,):
            raise TypeError(
                "LadderDeclaration is exact-type: a subclass "
                "declaration is not a declared ladder")
        unchanged = _machinery_snapshot()
        stored = object.__getattribute__(self, "__dict__")
        for name in ("tp1", "tp2", "runner"):
            dict.__setitem__(
                stored, name, _num(dict.get(stored, name)))
        raw_legs = dict.get(stored, "legs")
        if isinstance(raw_legs, (list, tuple)):
            seq = _bounded_seq(raw_legs, cap=64) or []
            # Batch snapshot (geo7): no leg's get callback
            # fires until every leg's stored content is copied.
            snaps = _dict_snapshots(seq)
            # A corrupt dict leg snapshots as junk, never as
            # the original object (geo7): a sibling's get
            # callback may have mutated that original into a
            # valid leg during the agreement checks.
            dict.__setitem__(stored, "legs", [
                snap if snap is not None
                else {} if isinstance(leg, dict) else leg
                for snap, leg in zip(snaps, seq)])
        if not unchanged():
            # Geo8: a leg callback replaced the machinery
            # mid-declaration — declare no ladder.
            for name in ("tp1", "tp2", "runner"):
                dict.__setitem__(stored, name, None)
            dict.__setitem__(stored, "legs", [])

    def __getattribute__(self, name):
        # Fields read as stored (geo6): a mutated/forged
        # attribute dict is the only source, read once per
        # access; nothing else can claim a different ladder.
        if name in ("tp1", "tp2", "runner", "legs"):
            stored = object.__getattribute__(self, "__dict__")
            # dict.get, never stored.get (geo7): a lying dict
            # subclass installed as __dict__ claims a ladder
            # its stored content denies.
            return dict.get(
                stored, name, [] if name == "legs" else None)
        return object.__getattribute__(self, name)

    def journal(self) -> dict:
        """JSON-safe record for the management block / journal.

        Complete-or-empty (geo5): a forged/partial/mutated
        declaration — tp fields disagreeing with its legs, a
        lone tp1 leg, NaN/string/bool prices — journals as no
        ladder, never as geometry management could bank."""
        empty = {"tp1": None, "tp2": None, "runner": None,
                 "legs": [], "fractions": [0.50, 0.25, 0.25]}
        unchanged = _machinery_snapshot()
        if type(self) is not LadderDeclaration:
            return empty
        stored = object.__getattribute__(self, "__dict__")
        legs = _valid_legs(dict.get(stored, "legs"))
        if legs is None:
            return empty
        fields = [_price(dict.get(stored, name))
                  for name in ("tp1", "tp2", "runner")]
        # Exact agreement (geo6): a tp field a hair off its
        # leg price is not the declared ladder.
        if any(f is None or f != leg["price"]
               for f, leg in zip(fields, legs)):
            return empty
        if not unchanged():
            return empty
        return {"tp1": fields[0], "tp2": fields[1],
                "runner": fields[2], "legs": legs,
                "fractions": [0.50, 0.25, 0.25]}

def declare_ladder(*, entry: float, stop: float, direction: int,
                   targets=(), structural_levels=(),
                   spread: float = 0.0) -> LadderDeclaration:
    """Declare the TP1/TP2 + runner ladder for one setup.

    The narrative ladder shape (``live/entry.py``), generalized:
    TP1 is the first structural target ahead clearing the
    1.50R floor (its own level — never moved by this slice); TP2 is the next
    structural level ahead beyond TP1, else the next R rung;
    the runner is the next level beyond TP2, else the next R
    rung.  With no structural targets at all the ladder is the
    plain R-rung ladder floored at TP1 +1.50R (TP2 +2.50R,
    runner +3.50R); declared targets that never clear the
    floor, or sit at/behind entry, declare no ladder.  The
    floor is NET of ``spread`` when the caller knows it (the
    harness passes its round-trip cost): TP1 must sit at
    least ``1.50R + spread`` from entry, and the no-target
    R rung is that net floor rung — never a gross-1.50R rung
    that nets below the floor once cost is paid (the FVG
    floor-ladder rule, generalized).  Proposal-time callers
    with no measured spread pass the default 0.0; the order
    path re-declares on executed geometry.  A corrupt spread
    declares no ladder.  Rungs sit at least ``1.0`` (1.0R, hot_scalp's
    ladder step) apart — a rung closer than one R to the
    previous planned target is the same level re-priced, not a
    new structural target.  Fractions are the desk's standing
    50/25/25 (TP1 banks half, TP2 a quarter, the runner rides
    the last quarter while its thesis holds).
    """
    unchanged = _machinery_snapshot()
    _Decl = LadderDeclaration
    entry_f = _price(entry)
    stop_f = _price(stop)
    spread_f = _num(spread)
    d = _direction(direction)
    if entry_f is None or stop_f is None or d == 0 \
            or spread_f is None or spread_f < 0 \
            or spread_f > 1e7 \
            or 0 < spread_f < 1e-4:
        # Epsilon spread: corrupt quote precision (geo6,
        # assess_r_floor shape) declares no ladder.
        return _Decl(None, None, None, [])
    risk = (entry_f - stop_f) * d
    if risk <= 0 or not math.isfinite(risk) \
            or risk <= entry_f * 1e-5 \
            or risk > entry_f * 0.5 \
            or spread_f > risk:
        return _Decl(None, None, None, [])
    ahead: list[float] = []
    declared_any = False
    # Stored containers snapshotted before any generator is
    # consumed (geo7): a targets generator must not forge a
    # structural level by appending to that list mid-read.
    seqs = _bounded_seqs([targets, structural_levels])
    if not unchanged():
        return _Decl(None, None, None, [])
    for seq in seqs:
        prices = _prices_from_seq(seq)
        if prices is None:
            return _Decl(None, None, None, [])
        if prices:
            declared_any = True
        # A declared rung at/behind entry is corrupt geometry:
        # a far rung must not mask it (geo4).
        if any((t - entry_f) * d <= 0
               or (t - entry_f) * d > entry_f * 0.5
               for t in prices):
            return _Decl(None, None, None, [])
        ahead.extend(prices)
    ahead = sorted(set(ahead), key=lambda t: (t - entry_f) * d)
    step = 1.0 * risk

    def _next_beyond(price: float, min_gap: float
                     ) -> tuple[float | None, str]:
        for t in ahead:
            if (t - price) * d >= min_gap:
                return t, "structural_target"
        return None, ""

    # TP1 must clear the 1.50R floor: a sub-floor nearest
    # target plans further to the first clearing level; when
    # declared targets exist but none clears, no rung is
    # invented.  With no declared target at all the plain
    # R-rung ladder stands, floored at 1.50R.
    tp1, tp1_src = _next_beyond(
        entry_f, 1.50 * risk + spread_f)
    if tp1 is None:
        if declared_any:
            return _Decl(None, None, None, [])
        tp1 = entry_f + d * (1.50 * risk + spread_f)
        tp1_src = "r_rung"
    tp1_r = (tp1 - entry_f) * d / risk
    tp2, tp2_src = _next_beyond(tp1, step)
    if tp2 is None:
        tp2 = entry_f + d * (tp1_r + 1.0) * risk
        tp2_src = "r_rung"
    tp2_r = (tp2 - entry_f) * d / risk
    runner_p, runner_src = _next_beyond(tp2, step)
    if runner_p is None:
        runner_p = entry_f + d * (tp2_r + 1.0) * risk
        runner_src = "r_rung"
    runner_r = (runner_p - entry_f) * d / risk
    if (runner_p - entry_f) * d > entry_f * 0.5 \
            or not all(_price(v) is not None
                       for v in (tp1, tp2, runner_p)) \
            or not all(math.isfinite(v) and 0 < v <= 100.0
                       for v in (tp1_r, tp2_r, runner_r)):
        return _Decl(None, None, None, [])
    legs = [
        {"role": "tp1", "price": float(tp1),
         "fraction": (0.50, 0.25, 0.25)[0], "r_multiple": tp1_r,
         "source": tp1_src},
        {"role": "tp2", "price": float(tp2),
         "fraction": (0.50, 0.25, 0.25)[1], "r_multiple": tp2_r,
         "source": tp2_src},
        {"role": "runner", "price": float(runner_p),
         "fraction": (0.50, 0.25, 0.25)[2], "r_multiple": runner_r,
         "source": runner_src},
    ]
    return _Decl(tp1=float(tp1), tp2=float(tp2),
                             runner=float(runner_p), legs=legs)


_JOURNAL_KEYS = ("tp1", "tp2", "runner", "legs", "fractions")


def _ladder_legs(ladder, direction: int = 0) -> list | None:
    unchanged = _machinery_snapshot()
    if type(ladder) is LadderDeclaration:
        stored = object.__getattribute__(ladder, "__dict__")
        legs = _valid_legs(dict.get(stored, "legs"), direction)
        if legs is None:
            return None
        fields = [_price(dict.get(stored, name))
                  for name in ("tp1", "tp2", "runner")]
        if any(f is None or f != leg["price"]
               for f, leg in zip(fields, legs)):
            return None
        return legs if unchanged() else None
    if isinstance(ladder, dict):
        # Journal dict, stored items read once (geo6): a lying
        # dict subclass, a respelled duplicate key ("tp_1",
        # "TP1", "legs " beside "legs"), or tp/fraction fields
        # disagreeing with the legs is a forged journal — the
        # legs alone never bank against a contradictory record.
        snap = _dict_snapshot(ladder)
        if snap is None or "legs" not in snap:
            return None
        known = {_canonical_key(k) for k in (
            "tp1", "tp2", "runner", "legs", "fractions")}
        if any(_canonical_key(k) in known
               and k not in ("tp1", "tp2", "runner",
                             "legs", "fractions")
               for k in snap):
            return None
        legs = _valid_legs(snap["legs"], direction)
        if legs is None:
            return None
        for name, leg in zip(("tp1", "tp2", "runner"), legs):
            if name in snap and _price(snap[name]) != leg["price"]:
                return None
        if "fractions" in snap:
            fracs = _bounded_seq(snap["fractions"], cap=3)
            if fracs is None or [_num(f) for f in fracs] \
                    != [0.50, 0.25, 0.25]:
                return None
        return legs if unchanged() else None
    return None


def _banked_roles(banked) -> set | None:
    """Banked state, strictly: a prefix of (tp1, tp2) as a
    string / list / tuple / set.  A generator/dict state, a
    tp2 banked without tp1, a banked runner, duplicates or
    junk roles are corrupt state — re-banking a leg is the
    failure this guards, so corrupt state banks nothing."""
    if isinstance(banked, str):
        stored = _stored_str(banked)
        roles = [stored] if stored else []
    elif isinstance(banked, (list, tuple, set, frozenset)):
        # Stored items, stored text (geo6): a set/list subclass
        # claiming "tp1" via __iter__, or a str subclass
        # claiming it via __eq__, reads as what it stores.
        seq = _bounded_seq(banked, cap=2)
        if seq is None:
            return None
        roles = [_stored_str(r) for r in seq]
    else:
        return None
    if len(roles) != len(set(roles)) or any(
            r not in ("tp1", "tp2") for r in roles):
        return None
    done = set(roles)
    return done if done in (set(), {"tp1"}, {"tp1", "tp2"}) \
        else None


def ladder_progress(*, ladder, direction: int, price: float,
                    banked=(), thesis_holds: bool) -> dict:
    """Execute one declared ladder at one price: which legs
    bank now, and whether the runner lives.

    A leg banks when price has reached its level (a banked leg
    never banks twice — ``banked`` carries the roles already
    taken).  The runner lives while its thesis holds — a dead
    thesis ends the runner (exit review), never a silent hold.
    Pure: the caller banks the fractions and moves the broker
    TP; nothing here touches a broker.

    Only a complete declared ladder executes (``_valid_legs``):
    a forged/partial ladder, corrupt banked state, or an
    unreadable price/direction banks nothing and the runner
    does not live (geo5)."""
    unchanged = _machinery_snapshot()
    done = _banked_roles(banked)
    d = _direction(direction)
    price_f = _price(price)
    legs = _ladder_legs(ladder, d) if d else None
    if not unchanged():
        legs = None
    if done is None or d == 0 or price_f is None or legs is None:
        return {"bank": [],
                "banked_roles": sorted(done) if done else [],
                "runner_lives": False,
                "reason": "ladder: no complete declared ladder / "
                          "banked state / price unreadable — "
                          "bank nothing, runner does not live"}
    lives = thesis_holds is True
    bank = [(leg["role"], leg["price"], leg["fraction"])
            for leg in legs[:2]
            if leg["role"] not in done
            and (price_f - leg["price"]) * d >= 0]
    done |= {role for role, _, _ in bank}
    if bank:
        reason = ("ladder: banked " + ", ".join(
            f"{r} {p:.2f} ({f:.0%})" for r, p, f in bank)
            + ("; runner lives (thesis holds)"
               if lives else "; runner ends (thesis dead)"))
    else:
        reason = ("ladder: no leg reached at "
                  f"{price_f:.2f}" + ("; runner lives (thesis holds)"
                                     if lives else
                                     "; runner ends (thesis dead)"))
    return {"bank": bank, "banked_roles": sorted(done),
            "runner_lives": lives, "reason": reason}


# -------------------------------------------- 3. hold policy
def hold_policy_decision(*, thesis_intact: bool,
                         structure_intact: bool,
                         closed_through_invalidation: bool,
                         within_validity: bool = True) -> dict:
    """The hold-through-pullback policy, as one decision.

    HOLD (the progress/drift stall exits yield for this
    window) iff the thesis is intact AND the zone/structure
    is intact AND price has NOT closed through invalidation
    AND the position is within its validity window.  The
    policy is a YIELD, never an override: a real invalidation,
    the panic rule, and the broker stop are untouched by it —
    a close through invalidation never holds.  The caller
    names the exact checks in its journal reason; no
    confidence field is invented (none honest exists at order
    time — C stays x1.0).
    """
    # Exact bools only (geo9): "false"/1/object() truthiness
    # dress held a pullback exit on a dead thesis, and a
    # raising __bool__ crashed the policy.  Anything but the
    # exact True/False the contract promises fails closed.
    thesis = thesis_intact is True
    structure = structure_intact is True
    closed_through = closed_through_invalidation is not False
    valid = within_validity is True
    hold = thesis and structure and not closed_through and valid
    if hold:
        reason = ("hold policy: thesis intact + zone/structure "
                  "intact + no close through invalidation — "
                  "hold through the pullback, stall exits yield "
                  "this window")
    elif closed_through:
        reason = ("hold policy: no hold — price closed through "
                  "invalidation (the idea is dead, not late)")
    elif not thesis:
        reason = "hold policy: no hold — thesis not intact"
    elif not structure:
        reason = ("hold policy: no hold — structure broken "
                  "(through-CHoCH against the position)")
    else:
        reason = "hold policy: no hold — past the validity window"
    return {"hold": hold, "reason": reason}


# ------------------------------------- 4. re-entry anchor
def _anchor_from_band(*, top, bottom, tf: str, kind: str):
    # Stored prices only (geo9): a string top / bool bottom /
    # 1e308 band minted an anchor from corrupt shapes.
    top_f = _price(top)
    bottom_f = _price(bottom)
    if top_f is None or bottom_f is None or top_f <= bottom_f:
        return None
    tf_text = _stored_str(tf)
    kind_text = _stored_str(kind)
    if tf_text is None or not tf_text.isascii() \
            or not 0 < len(tf_text) <= 16 \
            or kind_text is None or not kind_text.isascii() \
            or not 0 < len(kind_text) <= 64 \
            or _SECRET_RE.search(kind_text):
        return None
    return {"top": top_f, "bottom": bottom_f, "tf": tf_text,
            "kind": kind_text}


def _stored_dict(value) -> dict:
    """A dict's stored items as a plain dict (no get callback),
    or {} — a lying/raising dict subclass reads as stored."""
    if not isinstance(value, dict):
        return {}
    try:
        return {k: v for k, v in dict.items(value)
                if type(k) is str}
    except Exception:  # noqa: BLE001 - hostile dict subclass
        return {}


def _safe_attr(obj, name):
    try:
        return getattr(obj, name, None)
    except Exception:  # noqa: BLE001 - raising property
        return None


def resolve_reentry_anchor(*, playbook, signal=None, ctx=None,
                           direction: int = 1) -> dict | None:
    """The structural anchor a non-zone setup DOES carry, in
    place of ``zone_d`` for re-entry (and for the shared hold).

    Precedence — first resolvable anchor wins, each from a
    field the setup already carries (nothing invented):

    1. an explicit ``reentry_anchor`` stamped on the signal /
       decision context (family slices stamp it);
    2. the session range (``live_context["day"]["range"]`` —
       the IB high/low the session playbooks carry);
    3. the vol coil (``live_context["coil"]`` high/low);
    4. the value area (``live_context["value"]`` VAH/VAL);
    5. the QM level (``live_context`` ``qm_level`` /
       ``neckline`` — the structure the QM stands on);
    6. the signal's own entry zone (a real band, never a
       degenerate point);
    7. the setup's own invalidation zone — the band between
       the entry and its invalidation (a close through the
       invalidation kills the idea, exactly the PullbackWatch
       rule).

    Returns ``{"top", "bottom", "tf", "kind"}`` or None when
    the setup carries no anchor at all (fail closed: no
    re-entry on unproven ground).
    """
    ctx_d = _stored_dict(ctx)
    lc = _stored_dict(_safe_attr(signal, "live_context")) \
        or _stored_dict(ctx_d.get("live_context"))
    # 1. Explicit anchor, stamped by the route.
    # Slice S4 (audit §3(f)/§4(f)): the stamp's third
    # home is the signal's live_context itself — family
    # slices stamp ``reentry_anchor`` on the signal
    # context (which becomes live_context), and the
    # resolver read only the ctx dict and the signal
    # attribute, so a stamped anchor fell through to the
    # entry zone (precedence 6) instead of winning as
    # precedence 1 means it to.  The explicit stamp wins
    # wherever it lives; the VOL stamp is the resolved
    # coil anchor itself, so VOL's outcome is unchanged.
    for raw_src in (ctx_d.get("reentry_anchor"),
                    _safe_attr(signal, "reentry_anchor"),
                    lc.get("reentry_anchor")):
        src = _stored_dict(raw_src)
        if src.get("top") is not None \
                and src.get("bottom") is not None:
            anchor = _anchor_from_band(
                top=src.get("top"), bottom=src.get("bottom"),
                tf=src.get("tf") or ctx_d.get("clock_tf") or "H1",
                kind=src.get("kind") or "explicit")
            if anchor is not None:
                return anchor
    tf = _stored_str(lc.get("formation_tf")
                     or lc.get("management_context_timeframe")
                     or ctx_d.get("clock_tf")) or "H1"
    # 2. Session range (IB high/low).
    day = _stored_dict(lc.get("day"))
    rng = _stored_dict(day.get("range"))
    if rng.get("high") is not None \
            and rng.get("low") is not None:
        anchor = _anchor_from_band(top=rng.get("high"),
                                   bottom=rng.get("low"), tf=tf,
                                   kind="session_range")
        if anchor is not None:
            return anchor
    # 3. Vol coil.
    coil = _stored_dict(lc.get("coil"))
    if coil.get("high") is not None \
            and coil.get("low") is not None:
        anchor = _anchor_from_band(top=coil.get("high"),
                                   bottom=coil.get("low"), tf=tf,
                                   kind="vol_coil")
        if anchor is not None:
            return anchor
    # 4. Value area (VAH/VAL).
    value = _stored_dict(lc.get("value"))
    if value.get("vah") is not None \
            and value.get("val") is not None:
        anchor = _anchor_from_band(top=value.get("vah"),
                                   bottom=value.get("val"), tf=tf,
                                   kind="value_area")
        if anchor is not None:
            return anchor
    # 5. QM level / neckline.
    if lc.get("qm_level") is not None \
            and lc.get("neckline") is not None:
        qm = _price(lc["qm_level"])
        neck = _price(lc["neckline"])
        anchor = _anchor_from_band(
            top=max(qm, neck), bottom=min(qm, neck),
            tf=tf, kind="qm_level") \
            if qm is not None and neck is not None else None
        if anchor is not None:
            return anchor
    # 6. The signal's own entry zone (a real band).
    zone = _bounded_seq(_safe_attr(signal, "entry_zone"), cap=2)
    if zone is not None and len(zone) == 2:
        lo, hi = _price(zone[0]), _price(zone[1])
        if lo is not None and hi is not None and hi > lo:
            anchor = _anchor_from_band(top=hi, bottom=lo, tf=tf,
                                       kind="entry_zone")
            if anchor is not None:
                return anchor
    # 7. The setup's own invalidation zone (entry <-> stop).
    entry_ref = _safe_attr(signal, "entry_ref")
    if entry_ref is None:
        entry_ref = ctx_d.get("entry_ref")
    invalidation = _safe_attr(signal, "invalidation")
    if invalidation is None:
        invalidation = ctx_d.get("invalidation")
    if entry_ref is not None and invalidation is not None:
        ref_f = _price(entry_ref)
        inv_f = _price(invalidation)
        anchor = _anchor_from_band(
            top=max(ref_f, inv_f), bottom=min(ref_f, inv_f),
            tf=ctx_d.get("clock_tf") or tf,
            kind="invalidation_zone") \
            if ref_f is not None and inv_f is not None else None
        if anchor is not None:
            return anchor
    return None


# --------------------------------------- 5. single geometry
def _clean_geometry(value, depth=0):
    """Deep plain copy of a geometry record (geo9): nested
    legs cannot be mutated after the verdict through an
    aliased container, secret-shaped strings never journal,
    and hostile/deep shapes degrade to plain junk values."""
    if depth > 6:
        return None
    if isinstance(value, dict):
        return {k: _clean_geometry(v, depth + 1)
                for k, v in _stored_dict(value).items()}
    seq = _stored_iter(value)
    if seq is not None:
        items = list(itertools.islice(seq, 65))
        if len(items) > 64:
            return None
        return [_clean_geometry(v, depth + 1) for v in items]
    if isinstance(value, str):
        text = _stored_str(value)
        return _scrub_text(text)[:500] if text is not None else None
    if type(value) in (int, float, bool, type(None)):
        return value if type(value) is not float \
            or math.isfinite(value) else None
    num = _num(value)
    return num


def resolve_decision_geometry(*, trigger_geometry,
                              executed_geometry) -> dict:
    """One geometry source for the decision AND the execution.

    The verdict is scored on trigger-computed geometry (zone-edge
    stop, 2R target); the order executes the playbook's own
    geometry (actual fill + the playbook's levels).  The
    DECISION geometry is the executed one — the floor (§1) and
    the ladder (§2) are computed on it — and the trigger
    geometry rides as evidence, never as the decision number.
    Both are carried on the journal record with the executed
    one marked as the decision geometry.  Records are deep
    plain snapshots (geo9), never aliased caller containers.
    """
    return {"decision_geometry": "executed",
            "decision": _clean_geometry(executed_geometry)
            if isinstance(executed_geometry, dict) else {},
            "evidence": _clean_geometry(trigger_geometry)
            if isinstance(trigger_geometry, dict) else {}}
