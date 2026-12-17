"""Book-vs-S1 PAIRED GRADING (MarketSituation Pass 9).

Every scenario in the book is born stamped with the
situation it was formed under (``formed_situation_id`` —
Pass 0/1's snapshot id) and dies with a journaled close
reason.  Until this pass, nothing ever paired the two:
the book knew what it proposed and how each thesis ended,
but not WHICH market pictures produced theses that
survived.  Judgment's belief about that was assertion.

This module is the pairing.  For every closed scenario it
reads, from the journal's own records:

- the scenario's terminal fact (its ``close_reason``,
  verbatim from the book): ``invalidated`` — the thesis
  died by its own stated terms; ``filled`` — the scenario
  entered and its trade completed; ``expired`` — its
  validity window ran out unresolved; ``superseded`` /
  ``rejected`` / ``merged`` — closed by bookkeeping, and
  any other reason reads ``other``, counted, never
  silently renamed;
- the situation snapshot it was formed under, folded from
  the journal's ``situation`` snapshot records by id, and
  the CELL that snapshot describes for this scenario: its
  formation timeframe's structure phase, the scenario's
  direction against that timeframe's measured bias
  (with / against / flat / neutral), and the relationship
  kind live between its formation and trigger clocks.

Grades land per family and per cell:

- THESIS SURVIVAL = the share of graded closes that were
  NOT invalidated — a thesis survives when the market
  never proved it wrong inside its own terms (it filled,
  expired standing, or was superseded), and dies only on
  ``invalidated``.  The full outcome distribution rides
  beside the rate, so the definition is checkable from
  the record itself.
- A family or cell below the stated floor (20 graded
  closes) reads ``insufficient_data`` — its distribution
  is still reported, but no survival rate is dressed up
  as measured.
- Degenerate scenarios (geometry with no measurable risk:
  entry or stop absent, entry == stop, no targets) are
  excluded from every grade and counted beside them —
  their survival is undefined, not zero.
- A scenario whose formation situation was never folded
  (it predates this grading's window, or its snapshot
  scrolled past the carried set) is UNPAIRED: counted in
  its family's totals and in the unpaired count, graded
  into its family's outcome distribution, but into NO
  cell — the pairing is the mechanism, and an unpaired
  scenario is a stated fact, never a dropped row.
- Per family, the S1 cross-tab: of the graded scenarios
  S1 (the per-candidate Judgment core) took vs abstained
  on, how many were invalidated — the book's outcomes
  graded against S1's own calls, paired per scenario.

POSTURE: grading only.  Nothing here feeds a decision,
moves a parameter, or touches authority — the record is
evidence for the owner and for later passes, in the §G
discipline.  The cycle host is the unified self-audit
(same windows, same cadence, same state file, own key);
the runner feeds it the book's closed scenarios (the
book's persisted state is their durable form) and it
dedupes by scenario identity, so re-feeding is harmless.
"""
from __future__ import annotations

import copy
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone


def _exact_sign(value) -> int:
    """Exactly +-1 (bool/string/fraction is no direction).
    Exact types only: an evil __eq__ claiming 1 is no
    direction (journal7c)."""
    if type(value) in (int, float) and value in (1, -1):
        return int(value)
    return 0


def _canon_word(value) -> str:
    """Vocabulary word with respellings folded: case, padding,
    invisible formats, fullwidth and homoglyph spellings are
    the same word — an "Invalidated" close is invalidated,
    never survival (journal7c)."""
    if type(value) is not str:
        return ""
    if value.isascii() and value == value.lower() \
            and value == value.strip() and "%" not in value \
            and "&" not in value and "\\" not in value:
        return value
    text = unicodedata.normalize(
        "NFKD", _decode_encoded(value))
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = text.translate(_CONFUSABLES)
    return " ".join(text.split()).casefold()


_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b",
                       "@": "a", "$": "s"})


def _decode_encoded(text: str) -> str:
    """Percent/HTML/literal-escape spellings are the word
    they encode (journal8c)."""
    for _ in range(3):
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
        decoded = re.sub(
            r"&#x([0-9A-Fa-f]{1,6});",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else " ",
            decoded)
        decoded = re.sub(
            r"&#([0-9]{1,7});",
            lambda m: chr(int(m.group(1)))
            if int(m.group(1)) <= 0x10FFFF else " ", decoded)
        decoded = re.sub(
            r"\\u([0-9A-Fa-f]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    return text


def _vocab_word(value, known) -> str:
    """A vocabulary word with leet respellings folded only
    into the known set (journal8c): "invalidat3d" is
    invalidated, never survival; unknown words keep their
    spelling and grade "other"."""
    word = _canon_word(value)
    if word not in known:
        leet = word.translate(_LEET)
        if leet in known:
            return leet
    return word


_KNOWN_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
              "M3", "M1")


def _canon_tf(value) -> str:
    word = _canon_word(value).upper()
    if word in _KNOWN_TFS:
        return word
    # Digit/letter confusions in a clock name: Hl is H1,
    # MS is M5 (journal8c).
    folded = word.translate(str.maketrans(
        {"L": "1", "I": "1", "S": "5", "O": "0"}))
    return folded if folded in _KNOWN_TFS else word


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u0442": "t", "\u0432": "b", "\u043d": "h",
    "\u0410": "a", "\u0412": "b", "\u0415": "e", "\u041a": "k",
    "\u041c": "m", "\u041d": "h", "\u041e": "o", "\u0420": "p",
    "\u0421": "c", "\u0422": "t", "\u0425": "x",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03b5": "e"})


_CONFUSABLES.update(str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u0262": "g",
    "\u029c": "h", "\u026a": "i", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u017f": "s", "\u0131": "i", "\u0251": "a"}))


def _plain(value) -> dict:
    if not isinstance(value, dict):
        return {}
    try:
        return dict(dict.items(value))
    except Exception:  # noqa: BLE001
        return {}


def _stored_items(records):
    """Stored entries of a list/tuple, never its iteration
    (journal8c evil list)."""
    if isinstance(records, list):
        return list.__getitem__(records, slice(1000000))
    if isinstance(records, tuple):
        return tuple.__getitem__(records, slice(1000000))
    return records


def _id_key(value) -> str | None:
    """One identity across respellings: 1 / "1" / "01" / 1.0 /
    " 1 " / zero-width spellings are one scenario, never a
    second graded episode (journal7c).  Huge ids are no
    identity, never a crash."""
    if type(value) is int:
        return str(value) if abs(value) <= 10 ** 18 else None
    if type(value) is float:
        if math.isfinite(value) and value == int(value) \
                and abs(value) <= 10 ** 18:
            return str(int(value))
        return None
    if type(value) is str:
        text = _canon_word(value)
        if not text or len(text) > 512:
            return None
        digits = text[1:] if text[:1] in ("+", "-") else text
        if digits.isascii() and digits.isdigit():
            stripped = digits.lstrip("0") or "0"
            return ("-" if text[:1] == "-"
                    and stripped != "0" else "") + stripped
        return text
    return None


def _clean_label(value, cap=128) -> str:
    if type(value) is not str:
        value = str(value) if isinstance(value, (int, float)) \
            and not isinstance(value, bool) else "?"
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", value[:512])
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    return " ".join(text.split())[:cap] or "?"


def _count(value) -> int:
    """A non-negative exact count; junk reads 0.  String
    counts ("5") coerced through int() — a corrupt state
    file could inflate a grade."""
    if type(value) is int:
        return min(max(0, value), 10 ** 12)
    if type(value) is float and math.isfinite(value) \
            and value.is_integer() and value >= 0:
        return min(int(value), 10 ** 12)
    return 0


def _valid_id(value) -> bool:
    """0 is an identity, not absence (journal4c); bool, empty
    and whitespace-only strings are no identity."""
    return _id_key(value) is not None


def _damaged(value) -> bool:
    # Fail closed, exactly as book_evaluation._damaged: only
    # an exact zero/empty is an undamaged window.  A stated
    # "false" string is junk type, never parsed into a
    # boolean — corrupt is absent, not coerced (battery34:
    # "false" graded a window the sibling cycle degraded).
    if value is None or value is False:
        return False
    if type(value) in (int, float):
        return value != 0
    if type(value) is str:
        return value != ""
    return True

#: Journal record type for one grading snapshot.
RECORD_TYPE = "book_grading"

#: Graded closes required before a family or cell survival
#: rate reads as measured (the house floor — E3 trust and
#: the promotion evaluations use the same 20).
MIN_GRADED = 20

#: Carried formation snapshots (one situation per H1 close:
#: the cap is months of snapshots) and folded scenario ids.
_SITUATION_CAP = 1500
_FOLDED_CAP = 8000

#: The book's terminal vocabulary (scenario_book's close
#: reasons).  A reason outside this set grades as "other".
KNOWN_OUTCOMES = ("invalidated", "expired", "filled",
                  "superseded", "rejected", "merged")

_PAIRING_BASIS = (
    "each closed scenario paired by its "
    "formed_situation_id to the journal's situation "
    "snapshot record of that id; the cell is the "
    "snapshot's formation-timeframe structure phase, the "
    "scenario's direction against that timeframe's "
    "measured bias, and the engine relationship kind "
    "between its formation and trigger clocks.  Thesis "
    "survival = graded closes not invalidated, over all "
    "graded closes; degenerate geometry excluded and "
    "counted; scenarios whose snapshot was never folded "
    "are unpaired — counted, graded into family totals, "
    "into no cell")


_SECRET_KEY = re.compile(
    r"token|secret|password|passwd|pwd|api[_-]?key|"
    r"private[_-]?key|credential|authorization|bearer",
    re.IGNORECASE)


def _clean_window(value):
    if not isinstance(value, dict):
        return None

    def clean(node, depth=0):
        if depth > 4:
            return None
        if isinstance(node, dict):
            def _secret(k) -> bool:
                if type(k) is not str:
                    return True
                canon = "".join(
                    c for c in _canon_word(k)
                    .translate(_LEET) if c.isalnum())
                return canon in ("auth", "session",
                                 "private", "cookie") or any(
                    word in canon for word in (
                        "token", "secret", "password",
                        "passwd", "pwd", "apikey",
                        "privatekey", "credential",
                        "authorization", "bearer",
                        "sessionkey", "accesskey", "authkey",
                        "cookie"))

            return {str(k)[:64]: clean(v, depth + 1)
                    for k, v in list(_plain(node).items())[:32]
                    if not _secret(k)}
        if isinstance(node, (list, tuple)):
            return [clean(v, depth + 1)
                    for v in _stored_items(node)[:32]]
        if type(node) is str:
            return re.sub(
                r"(?i)\b(?:t[0o]ken|s3cret|password|passwd|"
                r"pwd|api[_\- ]?key|authorization|bearer)"
                r"\s*(?:[:=]|%3d)\s*\S+"
                r"|\b(?:sk|pk)-[A-Za-z0-9_-]{6,}"
                r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
                r"[A-Za-z0-9_-]{4,}",
                "<redacted>", node[:256])
        if type(node) in (int, float, bool) or node is None:
            return node
        return None

    return clean(value)


# ------------------------------------------------------------ state

def new_state() -> dict:
    """The standing state (rides inside the S3 audit state
    file, under its own key): carried formation snapshots,
    folded scenario identities, and the per-family /
    per-cell aggregates (counters only — the distributions
    are the state)."""
    return {
        "cycles": 0,
        "damaged_cycles": 0,
        "situations": {},
        "folded": [],
        "families": {},
        "cells": {},
        "totals": {
            "closed_seen": 0, "graded": 0,
            "degenerate_excluded": 0, "unpaired": 0,
            "cell_unknown": 0},
        "window_start": None,
        "last_snapshot": None,
        "last_journaled": None,
        "last_cycle_bar": None,
    }


def _aggregate() -> dict:
    return {"graded": 0,
            "outcomes": {name: 0 for name in
                         KNOWN_OUTCOMES + ("other",)}}


def _family_slot(state: dict, family: str) -> dict:
    if not isinstance(state["families"].get(family), dict):
        state["families"].pop(family, None)
    slot = state["families"].setdefault(family, {
        **_aggregate(),
        "degenerate_excluded": 0, "unpaired": 0,
        "cell_unknown": 0,
        "s1": {"take": {"graded": 0, "invalidated": 0},
               "abstain": {"graded": 0, "invalidated": 0},
               "none": 0},
    })
    # Persisted junk counts never crash or inflate a grade.
    slot["graded"] = _count(slot.get("graded"))
    outcomes_in = slot.get("outcomes")
    outcomes_in = outcomes_in if isinstance(outcomes_in, dict) \
        else {}
    slot["outcomes"] = {
        name: _count(outcomes_in.get(name))
        for name in KNOWN_OUTCOMES + ("other",)}
    for field in ("degenerate_excluded", "unpaired",
                  "cell_unknown"):
        slot[field] = _count(slot.get(field))
    if not isinstance(slot.get("s1"), dict):
        slot["s1"] = {"take": {"graded": 0, "invalidated": 0},
                      "abstain": {"graded": 0, "invalidated": 0},
                      "none": 0}
    for arm_name in ("take", "abstain"):
        arm = slot["s1"].get(arm_name)
        if not isinstance(arm, dict):
            arm = slot["s1"][arm_name] = {"graded": 0,
                                         "invalidated": 0}
        arm["graded"] = _count(arm.get("graded"))
        arm["invalidated"] = min(arm["graded"],
                                 _count(arm.get("invalidated")))
    slot["s1"]["none"] = _count(slot["s1"].get("none"))
    return slot


# ------------------------------------------------------------ pairing

def _fold_situations(state: dict, records: list[dict]
                     ) -> None:
    """Carry the compact cell-source of each journaled
    situation snapshot, keyed by its id (the full snapshot
    is the journal's; the grading needs only what a cell
    is made of)."""
    situations: dict = state["situations"]
    if not isinstance(records, (list, tuple)):
        records = []
    seen_objects: set = set()
    for raw_row in _stored_items(records):
        if not isinstance(raw_row, dict) \
                or id(raw_row) in seen_objects:
            continue
        seen_objects.add(id(raw_row))
        row = _plain(raw_row)
        if _vocab_word(row.get("type"),
                       {"situation"}) != "situation" \
                or _vocab_word(row.get("kind"),
                               {"situation_snapshot"}) != \
                "situation_snapshot":
            continue
        situation = _plain(row.get("situation"))
        if not situation:
            continue
        sid = row.get("situation_id")
        if sid is None:
            sid = situation.get("situation_id")
        sid_key = _id_key(sid)
        if sid_key is None:
            continue
        if sid_key in situations:
            # A snapshot is immutable history: a duplicate id
            # rewriting bias/phase re-paired every scenario
            # formed under the original.  First wins.
            continue
        per_tf = {}
        _dup_tf = set()
        raw_per_tf = situation.get("per_tf")
        for tf, raw_tf_state in (_plain(raw_per_tf).items()):
            tf_state = _plain(raw_tf_state)
            # Respelled clock keys are the same clock
            # (journal7c); contradictory voices for one clock
            # are unreadable evidence, never first-wins
            # (journal8c).
            canon_tf = _canon_tf(tf)
            if not canon_tf or not tf_state \
                    or len(per_tf) >= 32:
                continue
            if canon_tf in per_tf:
                _prior = per_tf[canon_tf]
                _bias = tf_state.get("bias")
                _phase = tf_state.get("structure_phase")
                if _prior.get("bias") != (
                        _bias if _exact_sign(_bias) or (
                            type(_bias) in (int, float)
                            and _bias == 0) else None) \
                        or _prior.get("structure_phase") != (
                            _clean_label(_phase, 64)
                            if type(_phase) is str
                            and _phase.strip() else None):
                    _dup_tf.add(canon_tf)
                continue
            bias = tf_state.get("bias")
            phase = tf_state.get("structure_phase")
            per_tf[canon_tf] = {
                "bias": bias if _exact_sign(bias)
                or (type(bias) in (int, float) and bias == 0)
                else None,
                "structure_phase": _clean_label(phase, 64)
                if type(phase) is str and phase.strip()
                else None}
        rels = []
        raw_rels = situation.get("relationships")
        for raw_rel in raw_rels if isinstance(
                raw_rels, (list, tuple)) else []:
            rel = _plain(raw_rel)
            if rel and len(rels) < 128:
                rels.append({
                    "htf": _canon_tf(rel.get("htf")) or None,
                    "ltf": _canon_tf(rel.get("ltf")) or None,
                    "kind": _canon_word(rel.get("kind"))[:64]
                    or None,
                    "source": _canon_word(rel.get("source"))
                    or None})
        for _tf in _dup_tf:
            per_tf.pop(_tf, None)
        snap_ts = row.get("ts")
        situations[sid_key] = {
            "per_tf": per_tf, "relationships": rels,
            "ts": snap_ts[:64] if type(snap_ts) is str
            and snap_ts else None}
    overflow = len(situations) - _SITUATION_CAP
    if overflow > 0:
        for key in list(situations)[:overflow]:
            del situations[key]


def _cell_of(scenario: dict, snap: dict) -> str | None:
    """The situation cell a scenario was formed in, from
    its OWN declared clocks and the paired snapshot — or
    None when the snapshot carries no state for the
    scenario's formation timeframe (the cell is then
    unmeasurable, stated as such)."""
    scenario = _plain(scenario)
    clocks = _plain(scenario.get("clocks"))
    ftf = _canon_tf(clocks.get("formation_tf"))
    ttf = _canon_tf(clocks.get("trigger_tf"))
    if not ftf:
        return None
    snap = _plain(snap)
    per_tf = _plain(snap.get("per_tf"))
    tf_state = None
    for key, value in per_tf.items():
        if _canon_tf(key) == ftf:
            tf_state = _plain(value)
            break
    if not isinstance(tf_state, dict):
        return None
    direction = _exact_sign(scenario.get("direction"))
    raw_bias = tf_state.get("bias")
    bias = _exact_sign(raw_bias)
    if direction == 0:
        alignment = "neutral"
    elif raw_bias is None or type(raw_bias) not in (int, float) \
            or (bias == 0 and raw_bias != 0):
        alignment = "unknown"
    elif bias == 0:
        alignment = "flat"
    elif bias == direction:
        alignment = "with"
    else:
        alignment = "against"
    rel_kind = "none"
    rels = snap.get("relationships")
    for raw_rel in rels if isinstance(rels, (list, tuple)) else []:
        rel = _plain(raw_rel)
        if _canon_word(rel.get("source")) not in ("", "engine"):
            continue
        if _canon_tf(rel.get("htf")) == ftf \
                and _canon_tf(rel.get("ltf")) == ttf \
                and _canon_word(rel.get("kind")):
            rel_kind = _canon_word(rel.get("kind"))[:64]
            break
    phase = tf_state.get("structure_phase")
    phase = _clean_label(phase, 64) \
        if type(phase) is str and phase.strip() else "unknown"
    return f"{ftf}:{phase}:{alignment}:rel={rel_kind}"


def _is_degenerate(scenario: dict) -> bool:
    """Geometry with no measurable risk cannot be graded:
    a survival read needs an invalidation price distinct
    from the entry and at least one target."""
    scenario = _plain(scenario)
    geometry = _plain(scenario.get("geometry"))
    if not geometry:
        return True
    def _price(value):
        if type(value) not in (int, float):
            return None
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) \
            and 0 < number <= 10 ** 7 else None

    entry_f = _price(geometry.get("entry"))
    stop_f = _price(geometry.get("stop"))
    if entry_f is None or stop_f is None or entry_f == stop_f:
        return True
    # Sub-tick risk distance is no measurable geometry
    # (gold tick 0.01) — excluded, never graded as survival.
    if abs(entry_f - stop_f) < 0.01:
        return True
    targets = _stored_items(geometry.get("targets"))
    if not isinstance(targets, (list, tuple)) or not targets \
            or len(targets) > 64:
        return True
    for target in targets:
        target_f = _price(target)
        if target_f is None or abs(target_f - entry_f) < 0.01:
            return True
    return False


def _instant(value):
    if isinstance(value, datetime):
        ts = value
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts if 1980 <= ts.year <= 2100 else None
    if type(value) is not str or "T" not in value:
        return None
    try:
        ts = datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts if 1980 <= ts.year <= 2100 else None


def _after(snap_ts, closed_ts) -> bool:
    """Snapshot instant after close instant (lookahead).
    String order lies across UTC offsets; when both stamps
    parse, instants decide.  Unparseable stamps keep the old
    string rule only when both are plain strings."""
    snap_i, closed_i = _instant(snap_ts), _instant(closed_ts)
    if snap_i is not None and closed_i is not None:
        return snap_i > closed_i
    return isinstance(snap_ts, str) and isinstance(
        closed_ts, str) and snap_ts > closed_ts


def _grade_one(state: dict, scenario: dict) -> None:
    scenario = _plain(scenario)
    raw_family = scenario.get("family")
    # Respelled families pool into one cell of evidence,
    # never thin disguised families (journal7c).
    family = (_canon_word(raw_family)[:256]
              if type(raw_family) is str
              and _canon_word(raw_family) else
              str(raw_family) if type(raw_family) is int
              else "?")
    slot = _family_slot(state, family)
    totals = state["totals"]
    totals["closed_seen"] = _count(totals.get("closed_seen")) + 1
    closed_ts = scenario.get("closed_ts")
    if isinstance(closed_ts, str) and closed_ts and (
            not isinstance(state.get("window_start"), str)
            or closed_ts < state["window_start"]):
        state["window_start"] = closed_ts
    if _is_degenerate(scenario):
        totals["degenerate_excluded"] = _count(
            totals.get("degenerate_excluded")) + 1
        slot["degenerate_excluded"] = _count(
            slot.get("degenerate_excluded")) + 1
        return
    reason = _vocab_word(scenario.get("close_reason"),
                         set(KNOWN_OUTCOMES))
    outcome = reason if reason in KNOWN_OUTCOMES else "other"
    slot["graded"] += 1
    slot["outcomes"][outcome] += 1
    totals["graded"] = _count(totals.get("graded")) + 1
    # S1 cross-tab: what the per-candidate core said about
    # this scenario, graded by what the book recorded.
    s1 = _plain(scenario.get("s1"))
    decision = _vocab_word(s1.get("decision"),
                           {"take", "abstain"}) or None
    if decision in ("take", "abstain"):
        arm = slot["s1"][decision]
        arm["graded"] += 1
        if outcome == "invalidated":
            arm["invalidated"] += 1
    else:
        slot["s1"]["none"] = _count(slot["s1"].get("none")) + 1
    # The situation pairing.
    sid_key = _id_key(scenario.get("formed_situation_id"))
    snap = state["situations"].get(sid_key) \
        if sid_key is not None else None
    if snap is None and sid_key is not None:
        # Situations persisted under a respelled key still pair.
        for key, value in state["situations"].items():
            if _id_key(key) == sid_key:
                snap = value
                break
    if isinstance(snap, dict) and _after(
            snap.get("ts"), scenario.get("closed_ts")):
        # A snapshot timestamped after the scenario closed
        # cannot be the picture it was formed under
        # (journal4c lookahead pairing): unpaired, no cell.
        snap = None
    if snap is None:
        totals["unpaired"] = _count(totals.get("unpaired")) + 1
        slot["unpaired"] = _count(slot.get("unpaired")) + 1
        return
    cell = _cell_of(scenario, snap)
    if cell is None:
        totals["cell_unknown"] = _count(
            totals.get("cell_unknown")) + 1
        slot["cell_unknown"] = _count(
            slot.get("cell_unknown")) + 1
        return
    if not isinstance(state["cells"].get(cell), dict):
        state["cells"].pop(cell, None)
    cell_slot = state["cells"].setdefault(cell, _aggregate())
    cell_slot["graded"] = _count(cell_slot.get("graded"))
    cell_outcomes = cell_slot.get("outcomes")
    cell_outcomes = cell_outcomes if isinstance(
        cell_outcomes, dict) else {}
    cell_slot["outcomes"] = {
        name: _count(cell_outcomes.get(name))
        for name in KNOWN_OUTCOMES + ("other",)}
    cell_slot["graded"] += 1
    cell_slot["outcomes"][outcome] += 1


# ------------------------------------------------------------ snapshot

def _row(slot: dict) -> dict:
    if not isinstance(slot, dict):
        slot = {}
    graded = _count(slot.get("graded"))
    outcomes_in = slot.get("outcomes")
    outcomes_in = outcomes_in if isinstance(outcomes_in, dict) \
        else {}
    outcomes = {name: _count(outcomes_in.get(name))
                for name in KNOWN_OUTCOMES + ("other",)}
    invalidated = min(graded, outcomes["invalidated"])
    # A distribution that does not sum to graded is corrupt
    # state: report it, never dress it as measured.
    consistent = sum(outcomes.values()) == graded
    return {
        "graded": graded,
        "outcomes": outcomes,
        "invalidated": invalidated,
        # An inconsistent distribution (outcomes do not sum
        # to graded — e.g. 30 invalidated over 25 graded) is
        # corrupt state: survival is absent, never a clamped
        # 0.0 dressed as a measured rate (battery34).
        "survival_rate": (
            round((graded - invalidated) / graded, 4)
            if graded and consistent else None),
        "status": ("measured" if graded >= MIN_GRADED
                   and consistent else "insufficient_data"),
    }


def _s1_snapshot(slot) -> dict:
    """Sanitized deep copy — the snapshot aliased the
    standing s1 dict, so mutating a report rewrote state."""
    s1 = slot.get("s1") if isinstance(slot, dict) else None
    s1 = s1 if isinstance(s1, dict) else {}
    out = {}
    for arm_name in ("take", "abstain"):
        arm = s1.get(arm_name)
        arm = arm if isinstance(arm, dict) else {}
        graded = _count(arm.get("graded"))
        out[arm_name] = {
            "graded": graded,
            "invalidated": min(graded,
                               _count(arm.get("invalidated")))}
    out["none"] = _count(s1.get("none"))
    return out


def _totals_snapshot(totals_in) -> dict:
    if not isinstance(totals_in, dict):
        return {}
    totals = {k: _count(totals_in.get(k)) for k in (
        "closed_seen", "graded", "degenerate_excluded",
        "unpaired", "cell_unknown")}
    closed = totals.get("closed_seen", 0)
    graded = totals.get("graded", 0)
    degenerate = totals.get("degenerate_excluded", 0)
    if graded + degenerate != closed \
            or totals.get("unpaired", 0) > graded \
            or totals.get("cell_unknown", 0) > graded:
        # Forged/corrupt totals are withheld, never dressed
        # as measured counts beside honest family rows.
        return {k: None for k in totals}
    return totals


def snapshot(state: dict) -> dict:
    """The grading table over the standing state: per
    family (with its S1 cross-tab and pairing counts) and
    per situation cell."""
    if not isinstance(state, dict):
        state = new_state()
    # Respelled family/cell keys pool (journal8c): "Fam" and
    # "fam" in standing state are one family's evidence,
    # never two thin families beside a pooled total.
    def _merged(slots_in, *, family_rows):
        merged: dict[str, dict] = {}
        labels: dict[str, str] = {}
        if not isinstance(slots_in, dict):
            return merged, labels
        for raw_key, slot in sorted(
                _plain(slots_in).items(),
                key=lambda kv: str(kv[0])):
            slot = slot if isinstance(slot, dict) else {}
            canon = _canon_word(raw_key)[:256] \
                if type(raw_key) is str else ""
            key = canon or _clean_label(raw_key)
            labels.setdefault(
                key, key if family_rows
                else _clean_label(raw_key))
            acc = merged.setdefault(key, {
                "graded": 0, "outcomes": {},
                "degenerate_excluded": 0, "unpaired": 0,
                "cell_unknown": 0,
                "s1": {"take": {"graded": 0,
                                "invalidated": 0},
                       "abstain": {"graded": 0,
                                   "invalidated": 0},
                       "none": 0}})
            acc["graded"] += _count(slot.get("graded"))
            outcomes_in = slot.get("outcomes")
            outcomes_in = outcomes_in if isinstance(
                outcomes_in, dict) else {}
            for name in KNOWN_OUTCOMES + ("other",):
                acc["outcomes"][name] = acc["outcomes"].get(
                    name, 0) + _count(outcomes_in.get(name))
            for field in ("degenerate_excluded", "unpaired",
                          "cell_unknown"):
                acc[field] += _count(slot.get(field))
            s1 = _s1_snapshot(slot)
            for arm in ("take", "abstain"):
                acc["s1"][arm]["graded"] += s1[arm]["graded"]
                acc["s1"][arm]["invalidated"] += \
                    s1[arm]["invalidated"]
            acc["s1"]["none"] += s1["none"]
        return merged, labels

    families: dict[str, dict] = {}
    merged_families, family_labels = _merged(
        state.get("families"), family_rows=True)
    for key, slot in merged_families.items():
        row = _row(slot)
        row.update({
            "degenerate_excluded": slot["degenerate_excluded"],
            "unpaired": slot["unpaired"],
            "cell_unknown": slot["cell_unknown"],
            "s1": slot["s1"],
        })
        # S1 cross-tab cannot exceed the graded closes it
        # cross-tabulates (journal8c jointly impossible).
        s1_total = (slot["s1"]["take"]["graded"]
                    + slot["s1"]["abstain"]["graded"]
                    + slot["s1"]["none"])
        if s1_total > row["graded"]:
            row["status"] = "insufficient_data"
            row["survival_rate"] = None
        families[family_labels[key]] = row
    cells: dict[str, dict] = {}
    merged_cells, cell_labels = _merged(
        state.get("cells"), family_rows=False)
    for key, slot in merged_cells.items():
        cells[cell_labels[key]] = _row(slot)
    window_start = state.get("window_start")
    return {
        "floors": {"min_graded": MIN_GRADED},
        "pairing_basis": _PAIRING_BASIS,
        "window_start": _clean_label(window_start)
        if type(window_start) is str and window_start else None,
        "totals": _totals_snapshot(state.get("totals")),
        "families": families,
        "cells": cells,
    }


# ------------------------------------------------------------ the cycle

def cycle(*, state: dict, records: list[dict],
          closed_scenarios: list[dict] | None = None,
          now=None, damaged_lines: int = 0,
          window: dict | None = None,
          run_id: str | None = None,
          bar: str | None = None) -> dict | None:
    """One grading cycle (the self-audit's contract): fold
    the window's situation snapshots, grade every closed
    scenario not yet folded, and return the journal record
    when the table changed — or None.  The FIRST cycle
    always journals.  A damaged window degrades the cycle
    (counted, nothing folded)."""
    if not isinstance(state, dict):
        raise TypeError("state must be a dict")
    for key, value in new_state().items():
        state.setdefault(key, value)
    for key in ("situations", "families", "cells", "totals"):
        if not isinstance(state.get(key), dict):
            state[key] = new_state()[key]
    for field in ("closed_seen", "graded",
                  "degenerate_excluded", "unpaired",
                  "cell_unknown"):
        state["totals"][field] = _count(
            state["totals"].get(field))
    if not isinstance(state.get("window_start"), str):
        state["window_start"] = None
    if _damaged(damaged_lines):
        state["damaged_cycles"] = _count(
            state.get("damaged_cycles")) + 1
        return None
    _fold_situations(state, records)
    now_instant = _instant(now)
    folded_in = state.get("folded")
    # Insertion order is the dedupe memory (journal4c): the
    # old sorted() cap evicted by spelling, so a just-graded
    # scenario whose id sorted early was forgotten instantly
    # and re-graded on re-feed.  FIFO evicts the oldest.
    folded_list: list[str] = []
    folded: set = set()
    for item in folded_in if isinstance(
            folded_in, (list, tuple)) else []:
        key = _id_key(item)
        if key is not None and key not in folded:
            folded.add(key)
            folded_list.append(key)
    scenarios = _stored_items(closed_scenarios) \
        if isinstance(closed_scenarios, (list, tuple)) else []
    for raw_scenario in scenarios:
        if not isinstance(raw_scenario, dict):
            continue
        scenario = _plain(raw_scenario)
        sid_key = _id_key(scenario.get("scenario_id"))
        if sid_key is None or sid_key in folded:
            continue
        # Open-as-closed / future close (journal7c): a scenario
        # still in a live state, or closed after the cycle's
        # now, is not graded yet — and not folded, so its real
        # close still grades when it lands.
        state_word = _vocab_word(
            scenario.get("state"),
            {"closed", "proposed", "forming", "armed",
             "triggered", "entered", "managing"})
        if state_word and state_word != "closed":
            continue
        closed_instant = _instant(scenario.get("closed_ts"))
        if now_instant is not None \
                and closed_instant is not None \
                and closed_instant > now_instant + timedelta(
                    days=1):
            continue
        folded.add(sid_key)
        folded_list.append(sid_key)
        _grade_one(state, scenario)
    state["folded"] = folded_list[-_FOLDED_CAP:]
    snap = snapshot(state)
    state["last_snapshot"] = copy.deepcopy(snap)
    state["last_cycle_bar"] = _clean_label(bar) \
        if type(bar) is str and bar.strip() else None
    if snap == state.get("last_journaled"):
        return None
    state["cycles"] = _count(state.get("cycles")) + 1
    state["last_journaled"] = copy.deepcopy(snap)
    return {
        "type": RECORD_TYPE,
        "bar": _clean_label(bar)
        if type(bar) is str and bar.strip() else None,
        "run_id": _clean_label(run_id)
        if type(run_id) is str and run_id.strip() else None,
        "window": _clean_window(window),
        **copy.deepcopy(snap),
        "note": (
            "Book-vs-S1 paired grading: every closed "
            "scenario's outcome paired to the situation "
            "snapshot it was formed under — thesis survival "
            "per family and per situation cell, degenerate "
            "geometry excluded and counted, unpaired "
            "scenarios counted, never dropped.  Grading "
            "only: this record feeds no decision and moves "
            "no authority."),
    }


def evaluate_closed(records: list[dict],
                    closed_scenarios: list[dict], *,
                    now=None) -> dict:
    """One-shot grading over a complete record list + the
    book's closed scenarios: the same fold the live cycle
    performs, over a fresh state."""
    state = new_state()
    cycle(state=state, records=records,
          closed_scenarios=closed_scenarios, now=now)
    return state["last_snapshot"]


# ------------------------------------------------------------ rendering

def _pct(value) -> str:
    if type(value) not in (int, float):
        return "—"
    v = float(value)
    return f"{v:.0%}" if math.isfinite(v) and 0.0 <= v <= 1.0 \
        else "—"


def render_lines(state: dict) -> list[str]:
    """The /status block, plain words first: per family,
    the graded count, the invalidated count, and the
    survival rate — or insufficient_data with the n
    named."""
    if not isinstance(state, dict):
        state = {}
    snap = state.get("last_snapshot")
    if not isinstance(snap, dict) or not snap:
        return [("book grading (Pass 9): no grading cycle "
                 "has run yet — thesis survival per family "
                 "and per situation cell lands here once the "
                 "self-audit cycle journals it")]
    totals_in = snap.get("totals")
    totals_in = totals_in if isinstance(totals_in, dict) else {}
    totals = {k: _count(totals_in.get(k)) for k in
              ("graded", "unpaired", "degenerate_excluded")}
    lines = [
        (f"book grading (Pass 9): {totals.get('graded', 0)} "
         f"closed scenarios graded against the situation "
         f"they were formed under · "
         f"{totals.get('unpaired', 0)} unpaired (snapshot "
         f"never folded) · "
         f"{totals.get('degenerate_excluded', 0)} degenerate "
         f"excluded · floor {MIN_GRADED} graded for a "
         f"measured rate")]
    damaged = _count(state.get("damaged_cycles"))
    if damaged:
        lines.append(
            f"  journal damage degraded {damaged} cycle(s) "
            "— those windows were not graded, never guessed")
    families = snap.get("families")
    families = families if isinstance(families, dict) else {}
    for family, row in families.items():
        if not isinstance(row, dict):
            continue
        row = {**row, "graded": _count(row.get("graded"))}
        outcomes_in = row.get("outcomes")
        outcomes_in = outcomes_in if isinstance(
            outcomes_in, dict) else {}
        outcomes = {k: _count(outcomes_in.get(k)) for k in
                    ("invalidated", "filled", "expired")}
        # Measured is derived, never believed (journal4c): a
        # forged snapshot dressed 1 graded close at 500%
        # survival as measured.
        outcomes_all = row.get("outcomes")
        outcomes_all = outcomes_all if isinstance(
            outcomes_all, dict) else {}
        rate = row.get("survival_rate")
        _s1_render = _s1_snapshot(row)
        measured = (
            row.get("status") == "measured"
            and row.get("graded", 0) >= MIN_GRADED
            and type(rate) in (int, float)
            and math.isfinite(float(rate))
            and 0.0 <= float(rate) <= 1.0
            and sum(_count(outcomes_all.get(name))
                    for name in KNOWN_OUTCOMES + ("other",))
            == row.get("graded", 0)
            # The rate must be the distribution's own rate,
            # the totals must cover the family, and the S1
            # cross-tab must fit inside it (journal8c: 20
            # invalidated rendered survival 100%).
            and abs(float(rate) - (
                row.get("graded", 0)
                - _count(outcomes_all.get("invalidated")))
                / row.get("graded", 1)) <= 0.001
            and totals.get("graded", 0) >= row.get("graded", 0)
            and _s1_render["take"]["graded"]
            + _s1_render["abstain"]["graded"]
            + _s1_render["none"] <= row.get("graded", 0))
        if measured:
            head = (f"  {_clean_label(family)}: survival "
                    f"{_pct(row.get('survival_rate'))} over "
                    f"{row.get('graded')} graded "
                    f"(invalidated {outcomes.get('invalidated', 0)}, "
                    f"filled {outcomes.get('filled', 0)}, "
                    f"expired {outcomes.get('expired', 0)})")
        else:
            head = (f"  {_clean_label(family)}: not enough "
                    f"data yet — "
                    f"{row.get('graded', 0)}/{MIN_GRADED} "
                    f"graded closes (invalidated "
                    f"{outcomes.get('invalidated', 0)}, filled "
                    f"{outcomes.get('filled', 0)}, expired "
                    f"{outcomes.get('expired', 0)})")
        s1 = _s1_snapshot(row)
        take = s1["take"]
        abstain = s1["abstain"]
        if take.get("graded") or abstain.get("graded"):
            head += (
                f" · S1 took {take.get('graded', 0)} "
                f"({take.get('invalidated', 0)} invalidated), "
                f"abstained {abstain.get('graded', 0)} "
                f"({abstain.get('invalidated', 0)} "
                f"invalidated)")
        lines.append(head)
    cells = snap.get("cells")
    cells = cells if isinstance(cells, dict) else {}
    def _cell_measured(row) -> bool:
        if not isinstance(row, dict):
            return False
        outcomes = _plain(row.get("outcomes"))
        return (
            row.get("status") == "measured"
            and _count(row.get("graded")) >= MIN_GRADED
            and type(row.get("survival_rate")) in (int, float)
            and math.isfinite(float(row["survival_rate"]))
            and 0.0 <= float(row["survival_rate"]) <= 1.0
            # Distribution must sum to graded, as families
            # already required (journal7c).
            and sum(_count(outcomes.get(name))
                    for name in KNOWN_OUTCOMES + ("other",))
            == _count(row.get("graded"))
            and abs(float(row["survival_rate"]) - (
                _count(row.get("graded"))
                - _count(outcomes.get("invalidated")))
                / max(1, _count(row.get("graded")))) <= 0.001)

    measured_cells = [key for key, row in cells.items()
                      if _cell_measured(row)]

    def _rate(row):
        value = row.get("survival_rate")
        return float(value) if type(value) in (int, float) \
            and math.isfinite(float(value)) else 0.0

    thin_cells = len(cells) - len(measured_cells)
    if measured_cells:
        best = max(measured_cells, key=lambda key: (
            _rate(cells[key]), _count(cells[key].get("graded"))))
        row = {**cells[best],
               "graded": _count(cells[best].get("graded"))}
        lines.append(
            f"  most durable cell: {_clean_label(best)} "
            f"— survival "
            f"{_pct(row.get('survival_rate'))} over "
            f"{row.get('graded')} graded")
    if thin_cells:
        lines.append(
            f"  {thin_cells} situation cell(s) below the "
            f"floor — distributions in the journal record, "
            f"rates not dressed up as measured")
    return lines
