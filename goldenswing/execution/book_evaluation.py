"""Whole-book SELF-EVALUATION (MarketSituation Pass 9 —
SPEC §2.2's validation row + the §G discipline, generalised
from per-family verdicts to one comparison surface).

Every family and route grades on ONE shared instrument
(execution/evaluation.py — the S4 pairing at +4h, the same
degenerate-R exclusions, the same per-arm floors): the five
families' rows (range, volatility expansion, trend /
momentum, auction / value, mean reversion, session /
opening range) and the connected routes (hot_scalp,
arrival_zone) and the roster / native routes
(h1_roster, qm_m5_native, qm_d1_native).  Each group's
POOLED read (its routes' paired outcomes combined) is
verdict_for over the pooled arms — one evaluator, one
rule, applied to the pool: inverted discrimination can
never read ready at any level.

POSTURE: evaluation and reporting only.  This record
grants, promotes, demotes and changes NO authority — the
promotion gate is deleted (owner order 2026-11-25/27),
so a verdict is a measurement, never a recommendation
for a promotion that no longer exists.  Every route is
live; the families' rows are their measured history, the
same as the governing routes'.

The cycle host is the unified self-audit (the runner feeds
this module the same journal windows, inside the same S3
cadence, persisted in the same state file under its own
key).  Findings feed back nowhere.
"""
from __future__ import annotations

import copy
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from . import evaluation as _eval
from .playbook_registry import (
    AUCTION_SPECS, NATIVE_SPECS, RANGE_SPECS, REVERSION_SPECS,
    ROSTER_SPECS, SESSION_SPECS, TREND_SPECS, VOL_SPECS,
    order_route_for as _order_route_for)

#: Journal record type for one comparison snapshot.
RECORD_TYPE = "book_evaluation"

#: The families, in program order: (group key, plain label,
#: the registry specs whose playbooks form the group).  Each
#: group's route map is its playbooks' own live routes
#: (playbook_registry.order_route_for) — one truth, derived.
FAMILY_GROUPS: tuple[tuple[str, str, tuple], ...] = (
    ("range", "§G range", RANGE_SPECS),
    ("vol", "volatility expansion", VOL_SPECS),
    ("trend", "trend / momentum", TREND_SPECS),
    ("auction", "auction / value", AUCTION_SPECS),
    ("reversion", "mean reversion", REVERSION_SPECS),
    ("session", "session / opening range", SESSION_SPECS),
)

#: Connected routes (the two sleeves outside the registry's
#: playbook specs): hot_scalp and arrival_zone, each on its
#: own live route.
CONNECTED_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("connected", "connected routes",
     ("hot_scalp", "arrival_zone")),
)


def _routes_map_for(specs) -> dict[str, tuple[str, ...]]:
    """Playbook -> accepted route stamps for a spec group.

    A family playbook's history carries TWO stamps: its
    scheduled-scan tap stamps the playbook's own name
    (_sweep_eval_one judgment_route=name), its governing
    trigger verdict stamps the family route
    (order_route_for).  Accepting only the family route made
    every scan judgment invisible to this grading."""
    return {spec.name: tuple(dict.fromkeys(
                (spec.name,
                 _order_route_for(spec.name) or spec.name)))
            for spec in specs}


def _playbooks_for(specs) -> tuple[str, ...]:
    return tuple(spec.name for spec in specs)

#: The roster / native / desk routes and the playbooks whose
#: judged history is stamped with them: the roster playbooks
#: ride the h1_roster route, EVERY native spec (bespoke +
#: registered earners) rides its own ``<name>_native`` route,
#: and the v0.3 desks ride their desk names.  Derived from
#: the registry — the old hand tuple (h1_roster, qm_m5_native,
#: qm_d1_native) left 98 native earner routes and all three
#: desk routes ungraded.  (The same playbooks' family-route
#: history is a different question and is graded in those
#: families' own rows, never here.)
DESK_ROUTES: tuple[str, ...] = (
    "desk_swing", "desk_intraday", "desk_scalp")
GOVERNING_ROUTES: tuple[str, ...] = tuple(dict.fromkeys(
    ["h1_roster"]
    + [_order_route_for(spec.name) or spec.name
       for spec in NATIVE_SPECS]
    + list(DESK_ROUTES)))
GOVERNING_JUDGMENT_ROUTES: dict[str, str] = {
    **{spec.name: (_order_route_for(spec.name) or spec.name)
       for spec in tuple(ROSTER_SPECS) + tuple(NATIVE_SPECS)
       if (_order_route_for(spec.name) or spec.name)
       in GOVERNING_ROUTES},
    **{desk: desk for desk in DESK_ROUTES}}
GOVERNING_PLAYBOOKS: tuple[str, ...] = tuple(
    GOVERNING_JUDGMENT_ROUTES)

_GOVERNING_BASIS = (
    "roster / native / desk routes' own route-stamped "
    "judgment records only (judgment.authority_route naming "
    "the route: h1_roster for the roster, <name>_native for "
    "every native spec, desk_<name> for the v0.3 desks).")

_COMPARISON_BASIS = (
    "one instrument for every row: S4 pairing at +4h, "
    "degenerate-R pairs excluded and counted, per-arm "
    "paired floor of 20, medians and hit rates (never "
    "means alone), inverted discrimination can never read "
    "ready.  Family rows are each family's own evaluation "
    "snapshot; roster / native rows are folded from the "
    "journal on the same machinery; each group's pooled "
    "read combines its routes' paired outcomes and applies "
    "the same verdict rule to the pool.")


# ------------------------------------------------------------ state

def new_state() -> dict:
    """The standing state (rides inside the S3 audit state
    file, under its own key): the shared evaluator's block
    for the governing fold, plus the comparison's own
    journaling bookkeeping."""
    state = _eval.new_state()
    state.update({
        "last_comparison": None,
        "last_journaled_comparison": None,
    })
    return state


def _count(value) -> int:
    """Exact non-negative count; string/bool/NaN/fraction
    junk reads 0 (int() coerced "5" and crashed on NaN).
    Exact types only: a lying int/float subclass whose
    __int__/__float__ returns another number is not a count
    a journal wrote (journal7c)."""
    if type(value) is int:
        return min(max(0, value), 10 ** 12)
    if type(value) is float and math.isfinite(value) \
            and value.is_integer() and value >= 0:
        return min(int(value), 10 ** 12)
    return 0


def _finite_rs(values) -> list:
    out = []
    if isinstance(values, (list, tuple)):
        # Stored, bounded entries: a lying/huge list minted
        # or hung the pooled read (judge8c).
        _stored = (list.__getitem__(values, slice(100000))
                   if isinstance(values, list)
                   else tuple.__getitem__(
                       values, slice(100000)))
        for value in _stored:
            if type(value) not in (int, float):
                continue
            try:
                number = float(value)
            except OverflowError:
                continue
            # Denormal-epsilon R is no outcome (journal7c).
            if math.isfinite(number) and abs(number) <= 1000.0 \
                    and (number == 0.0 or abs(number) >= 1e-12):
                out.append(number)
    return out


def _damaged(value) -> bool:
    """Fail closed: anything but an exact zero/empty reads
    as a damaged window.  Exact types only — an object whose
    __eq__ claims equality with 0, or Decimal(0), is junk
    type, never an undamaged window (journal7c)."""
    if value is None or value is False:
        return False
    if type(value) in (int, float):
        return value != 0
    if type(value) is str:
        return value != ""
    return True


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u0442": "t", "\u0432": "b",
    "\u043d": "h", "\u1d04": "c", "\u029f": "l",
    "\u1d0f": "o", "\u1d07": "e", "\u017f": "s",
    "\u026a": "i"})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b",
                       "@": "a", "$": "s"})


def _decode_encoded(text: str) -> str:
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


def _canon_word(value) -> str:
    if type(value) is not str:
        return ""
    text = unicodedata.normalize(
        "NFKD", _decode_encoded(value))
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = text.translate(_CONFUSABLES)
    return " ".join(text.split()).casefold()


def _plain(value) -> dict:
    if not isinstance(value, dict):
        return {}
    try:
        return dict(dict.items(value))
    except Exception:  # noqa: BLE001
        return {}


_SECRET_KEY = re.compile(
    r"token|secret|password|passwd|pwd|api[_-]?key|"
    r"private[_-]?key|credential|authorization|bearer",
    re.IGNORECASE)


def _clean_stamp(value):
    """A bar/run_id for the journal record: exact string,
    single-line, format/ANSI-free, bounded — a newline or
    escape in a stamp forged record lines (journal7c)."""
    if type(value) is not str:
        return None
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", value[:256])
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    return " ".join(text.split())[:128] or None


def _clean_window(value):
    """Window bookkeeping for the record: deep-copied (never
    aliased to caller state), secret-named keys dropped,
    strings bounded (journal7c)."""
    if not isinstance(value, dict):
        return None

    def clean(node, depth=0):
        if depth > 4:
            return None
        if isinstance(node, dict):
            def _secret(k) -> bool:
                # Compact identity: "api key" / "api.key"
                # respellings evaded the secret regex
                # (judge8c).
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
            _stored = (list.__getitem__(node, slice(32))
                       if isinstance(node, list)
                       else tuple.__getitem__(node, slice(32)))
            return [clean(v, depth + 1) for v in _stored]
        if type(node) is str:
            # Bare/leet secret shapes in values redact too
            # (journal8c), not only secret-named keys.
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


def _dedupe_alias(records):
    """The same record object aliased xN folds once
    (journal7c); distinct identical dicts are journal facts.
    Stored entries only: a lying list iteration mints
    records (journal8c)."""
    if isinstance(records, list):
        records = list.__getitem__(records, slice(1000000))
    elif isinstance(records, tuple):
        records = tuple.__getitem__(records, slice(1000000))
    seen = set()
    out = []
    for rec in records:
        if id(rec) in seen:
            continue
        seen.add(id(rec))
        out.append(rec)
    return out


# ------------------------------------------------------------ pooling

def _pooled_slot(route_slots: dict) -> dict:
    """Combine per-route evaluator slots into one pooled
    slot (the group's combined paired history)."""
    slot = {"evaluated": 0, "take_r": [], "take_hits": 0,
            "abstain_r": [], "abstain_hits": 0,
            "excluded_degenerate_r": 0,
            "duplicate_key_records": 0,
            "unmeasurable_expired": 0,
            "pending_outcomes": 0}
    if not isinstance(route_slots, dict):
        return slot
    seen_ids: set = set()
    seen_r_lists: set = set()
    seen_route_keys: set = set()
    seen_slot_content: set = set()
    for route_key, raw_sub in _plain(route_slots).items():
        # A respelled route key ("Route_A" beside "route_a")
        # is the same route's history, never a second pool
        # share (journal7c).
        canon = _canon_word(route_key)
        if canon and canon in seen_route_keys:
            continue
        if canon:
            seen_route_keys.add(canon)
        sub = _plain(raw_sub)
        if not sub or id(raw_sub) in seen_ids:
            # Same slot object under two routes is aliasing,
            # not two routes' history.
            continue
        # A copied slot (distinct dict, identical evaluated +
        # both arms) under a second route is the same
        # history respelled, not a second route's (judge8c).
        _fingerprint = (
            _count(sub.get("evaluated")),
            tuple(_finite_rs(sub.get("take_r"))),
            tuple(_finite_rs(sub.get("abstain_r"))),
            _count(sub.get("take_hits")),
            _count(sub.get("abstain_hits")),
            _count(sub.get("excluded_degenerate_r")),
            _count(sub.get("duplicate_key_records")),
            _count(sub.get("unmeasurable_expired")))
        if _fingerprint[0] and (_fingerprint[1]
                                or _fingerprint[2]):
            if _fingerprint in seen_slot_content:
                continue
            seen_slot_content.add(_fingerprint)
        seen_ids.add(id(raw_sub))
        slot["evaluated"] += _count(sub.get("evaluated"))
        for arm in ("take", "abstain"):
            values = sub.get(f"{arm}_r")
            # The same R list object under two routes is
            # aliasing, not two routes' paired history.
            if isinstance(values, (list, tuple)) and values \
                    and id(values) in seen_r_lists:
                continue
            if isinstance(values, (list, tuple)) and values:
                seen_r_lists.add(id(values))
            slot[f"{arm}_r"] += _finite_rs(values)
            slot[f"{arm}_hits"] += _count(sub.get(f"{arm}_hits"))
        slot["excluded_degenerate_r"] += _count(
            sub.get("excluded_degenerate_r"))
        slot["duplicate_key_records"] += _count(
            sub.get("duplicate_key_records"))
        slot["unmeasurable_expired"] += _count(
            sub.get("unmeasurable_expired"))
        slot["pending_outcomes"] += _count(
            sub.get("pending_outcomes"))
    return slot


def _pooled_read(slot: dict, *, family: str) -> dict:
    """The verdict rule over one pooled slot — the same
    verdict_for every route faces, applied to the pool."""
    if not isinstance(slot, dict):
        slot = {}
    clean = {
        "evaluated": _count(slot.get("evaluated")),
        "take_r": _finite_rs(slot.get("take_r")),
        "take_hits": _count(slot.get("take_hits")),
        "abstain_r": _finite_rs(slot.get("abstain_r")),
        "abstain_hits": _count(slot.get("abstain_hits")),
        "excluded_degenerate_r": _count(
            slot.get("excluded_degenerate_r")),
    }
    # Hits may exceed the capped R list in long history
    # (evaluation._R_CAP); evaluated must still cover every
    # paired + excluded outcome it claims.
    inconsistent = (
        clean["evaluated"] < len(clean["take_r"])
        + len(clean["abstain_r"])
        + clean["excluded_degenerate_r"])
    verdict, reason = _eval.verdict_for(clean, family=family)
    if inconsistent:
        verdict = _eval.VERDICT_INSUFFICIENT
        reason = ("inconsistent pooled counts (hits/evaluated "
                  "cannot cover the paired outcomes) — "
                  "withheld, never ready")
    return {
        "binds": False,
        "evaluated": clean["evaluated"],
        "take": _eval._arm(clean["take_r"], clean["take_hits"]),
        "abstain": _eval._arm(clean["abstain_r"],
                              clean["abstain_hits"]),
        "excluded_degenerate_r": clean["excluded_degenerate_r"],
        "verdict": verdict,
        "verdict_reason": reason,
    }


def _verdict_counts(rows: dict) -> dict:
    counts = {_eval.VERDICT_READY: 0, _eval.VERDICT_NOT_READY: 0,
              _eval.VERDICT_INSUFFICIENT: 0}
    if not isinstance(rows, dict):
        return counts
    for row in rows.values():
        verdict = row.get("verdict") if isinstance(row, dict) \
            else None
        if not isinstance(verdict, str) or verdict not in counts:
            verdict = _eval.VERDICT_INSUFFICIENT
        counts[verdict] += 1
    return counts


def _group(key: str, label: str, posture: str, snap: dict,
           pool_slots: dict) -> dict:
    """One comparison group: the source snapshot's route
    rows verbatim, plus the pooled read over its routes'
    combined paired history."""
    snap = snap if isinstance(snap, dict) else {}
    rows = snap.get("routes")
    rows = rows if isinstance(rows, dict) else {}
    pooled = _pooled_read(_pooled_slot(pool_slots),
                          family=label)
    return {
        "key": key,
        "label": label,
        "authority_posture": posture,
        "window_start": _clean_stamp(snap.get("window_start")),
        "routes": rows,
        "route_verdicts": _verdict_counts(rows),
        "pooled": pooled,
    }


# ------------------------------------------------------------ snapshot

def comparison(*, family_states: dict | None,
               governing_state: dict) -> dict:
    """The whole-book comparison over the families' standing
    states + the governing fold's standing state.  Pure: the
    same states in, the same table out.

    ``family_states`` maps group keys ("range", "vol", …,
    "connected") to their evaluator standing states (each
    accumulated over the journal on the shared instrument).
    A group whose state has not been supplied reads as an
    empty snapshot — stated, never invented.  Every group
    is live: the promotion gate is deleted, so no group
    carries a shadow or governing posture anymore."""
    if not isinstance(family_states, dict):
        family_states = {}
    if not isinstance(governing_state, dict):
        governing_state = new_state()
    seen_sub_ids: set = {id(governing_state)}
    seen_pool_ids: set = set()

    def _fresh_pool(pool):
        if not isinstance(pool, dict) or id(pool) in seen_pool_ids:
            return {}
        seen_pool_ids.add(id(pool))
        return pool

    def _fresh_sub(sub):
        if not isinstance(sub, dict) or id(sub) in seen_sub_ids:
            return None
        seen_sub_ids.add(id(sub))
        return sub

    def _family_state(key):
        # A respelled family key ("Range") is that family's
        # state, never an empty snapshot beside it
        # (journal8c); the exact spelling wins if both ride.
        plain = _plain(family_states)
        if key in plain:
            return plain[key]
        for raw_key, value in plain.items():
            if _canon_word(raw_key) == key:
                return value
        return None

    groups: list[dict] = []
    for key, label, specs in FAMILY_GROUPS:
        sub = _fresh_sub(_family_state(key))
        routes_map = _routes_map_for(specs)
        playbooks = _playbooks_for(specs)
        if isinstance(sub, dict):
            snap = _eval.snapshot(
                sub, routes_map=routes_map, playbooks=playbooks,
                family=label)
            pool = _fresh_pool(sub.get("routes"))
        else:
            snap = _eval.snapshot(
                _eval.new_state(), routes_map=routes_map,
                playbooks=playbooks, family=label)
            pool = {}
        groups.append(_group(key, label, "live", snap, pool))
    connected_map = {"hot_scalp": "hot_scalp_promotion",
                     "arrival_zone": "resting_limit"}
    connected_playbooks = ("hot_scalp", "arrival_zone")
    connected_sub = _fresh_sub(_family_state("connected"))
    if isinstance(connected_sub, dict):
        connected_snap = _eval.snapshot(
            connected_sub, routes_map=connected_map,
            playbooks=connected_playbooks,
            family="connected routes")
        connected_pool = _fresh_pool(
            connected_sub.get("routes"))
    else:
        connected_snap = _eval.snapshot(
            _eval.new_state(), routes_map=connected_map,
            playbooks=connected_playbooks,
            family="connected routes")
        connected_pool = {}
    groups.append(_group(
        "connected", "connected routes",
        "live", connected_snap, connected_pool))
    governing_snap = _eval.snapshot(
        governing_state, routes_map=GOVERNING_JUDGMENT_ROUTES,
        playbooks=GOVERNING_PLAYBOOKS, basis=_GOVERNING_BASIS,
        family="governing routes")
    for row in governing_snap["routes"].values():
        row["authority"] = "live"
    groups.append(_group(
        "governing", "governing routes (measured)",
        "live", governing_snap,
        _fresh_pool(governing_state.get("routes"))))
    return {
        "horizon_h": _eval.HORIZON_H,
        "floors": {"min_paired_per_arm":
                   _eval.MIN_PAIRED_PER_ARM},
        "window_basis": _COMPARISON_BASIS,
        "groups": groups,
    }


# ------------------------------------------------------------ the cycle

def cycle(*, state: dict, records: list[dict],
          now=None, damaged_lines: int = 0,
          window: dict | None = None, run_id: str | None = None,
          bar: str | None = None) -> dict | None:
    """One comparison cycle over one journal window (the
    self-audit's contract): fold the window into the
    governing routes' standing state AND into each family's
    own standing state (kept here, under ``family_<key>`` —
    the promotion modules that used to hold them are
    deleted), and return the journal record when the
    comparison changed — or None.  The FIRST cycle always
    journals: that record is the deployment marker stating
    the comparison has opened.  A damaged window degrades
    the cycle (counted, nothing folded)."""
    if not isinstance(state, dict):
        raise TypeError("state must be a dict")
    for key, value in new_state().items():
        state.setdefault(key, value)
    if _damaged(damaged_lines):
        state["damaged_cycles"] = _count(
            state.get("damaged_cycles")) + 1
        return None
    if not isinstance(records, (list, tuple)):
        records = []
    records = _dedupe_alias(records)
    _eval.accumulate(
        state, records, now=now,
        routes_map=GOVERNING_JUDGMENT_ROUTES,
        playbooks=GOVERNING_PLAYBOOKS, basis=_GOVERNING_BASIS,
        family="governing routes")
    family_states: dict[str, dict] = {}
    seen_ids = {id(state)}
    for key, label, specs in FAMILY_GROUPS:
        sub = state.get(f"family_{key}")
        if not isinstance(sub, dict) or id(sub) in seen_ids:
            sub = state[f"family_{key}"] = _eval.new_state()
        seen_ids.add(id(sub))
        _eval.accumulate(
            sub, records, now=now,
            routes_map=_routes_map_for(specs),
            playbooks=_playbooks_for(specs), family=label)
        family_states[key] = sub
    connected_sub = state.get("family_connected")
    if not isinstance(connected_sub, dict) \
            or id(connected_sub) in seen_ids:
        connected_sub = state["family_connected"] = \
            _eval.new_state()
    _eval.accumulate(
        connected_sub, records, now=now,
        routes_map={"hot_scalp": "hot_scalp_promotion",
                    "arrival_zone": "resting_limit"},
        playbooks=("hot_scalp", "arrival_zone"),
        family="connected routes")
    family_states["connected"] = connected_sub
    table = comparison(family_states=family_states,
                       governing_state=state)
    state["last_comparison"] = copy.deepcopy(table)
    state["last_cycle_bar"] = _clean_stamp(bar)
    if table == state.get("last_journaled_comparison"):
        return None
    state["cycles"] = _count(state.get("cycles")) + 1
    state["last_journaled_comparison"] = copy.deepcopy(table)
    return {
        "type": RECORD_TYPE,
        "bar": _clean_stamp(bar),
        "run_id": _clean_stamp(run_id),
        "window": _clean_window(window),
        **copy.deepcopy(table),
        "note": (
            "Whole-book self-evaluation: every family's and "
            "the governing routes' measured history on one "
            "instrument (S4 pairing, +4h, degenerate-R "
            "excluded).  This record grants, promotes, "
            "demotes and changes no authority — every route "
            "is live, and the verdicts here are measurements, "
            "never actions."),
    }


def evaluate_records(records: list[dict], *, now=None) -> dict:
    """One-shot comparison over a complete record list (an
    exported journal): every family's own accumulate over
    fresh states, the connected routes' accumulate, and the
    governing fold — the same computation the live cycle
    performs."""
    if not isinstance(records, (list, tuple)):
        records = []
    records = _dedupe_alias(records)
    records = [r for r in records if isinstance(r, dict)]
    if now is None:
        # Derive "now" from real instants, never lexical max:
        # a 9999 stamp matured every outcome at once, and
        # offset spellings sorted wrong (journal7c).
        ceiling = datetime.now(timezone.utc) + timedelta(days=1)
        instants = []
        for r in records:
            plain = _plain(r)
            if plain.get("type") not in \
                    _eval.JUDGMENT_RECORD_TYPES:
                continue
            stamp = plain.get("ts")
            if type(stamp) is not str:
                continue
            text = stamp.strip()
            if text[-1:] in ("Z", "z"):
                text = text[:-1] + "+00:00"
            try:
                parsed = datetime.fromisoformat(text)
            except ValueError:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if 1980 <= parsed.year <= 2100 and parsed <= ceiling:
                instants.append(parsed)
        now = max(instants) if instants else None
    family_states: dict[str, dict] = {}
    for key, label, specs in FAMILY_GROUPS:
        sub = _eval.new_state()
        _eval.accumulate(
            sub, records, now=now,
            routes_map=_routes_map_for(specs),
            playbooks=_playbooks_for(specs),
            basis=None, family=label)
        family_states[key] = sub
    connected_sub = _eval.new_state()
    _eval.accumulate(
        connected_sub, records, now=now,
        routes_map={"hot_scalp": "hot_scalp_promotion",
                    "arrival_zone": "resting_limit"},
        playbooks=("hot_scalp", "arrival_zone"),
        basis=None, family="connected routes")
    family_states["connected"] = connected_sub
    governing = new_state()
    _eval.accumulate(
        governing, records, now=now,
        routes_map=GOVERNING_JUDGMENT_ROUTES,
        playbooks=GOVERNING_PLAYBOOKS, basis=_GOVERNING_BASIS,
        family="governing routes")
    return comparison(family_states=family_states,
                      governing_state=governing)


# ------------------------------------------------------------ rendering

def _label(value, cap=128) -> str:
    if not isinstance(value, str) or not value.strip():
        return "?"
    text = "".join(ch if ch.isprintable() else " "
                   for ch in value)
    return " ".join(text.split())[:cap] or "?"


def _median_or_none(value):
    number = _finite_or_none(value)
    return number if number is not None \
        and abs(number) <= 1000.0 else None


def _rate_or_none(value):
    number = _finite_or_none(value)
    return number if number is not None \
        and 0.0 <= number <= 1.0 else None


def _finite_or_none(value):
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


_VERDICT_PLAIN = {
    _eval.VERDICT_READY: "ready (measured)",
    _eval.VERDICT_NOT_READY: "not ready",
    _eval.VERDICT_INSUFFICIENT: "not enough data yet",
}


def _derived_verdict(verdict, evaluated, take, abstain):
    """A ready verdict is derived, never believed (journal8c):
    thin arms, a negative take median, or inverted
    discrimination cannot render ready however the forged
    snapshot labels itself."""
    if verdict != _eval.VERDICT_READY:
        return verdict
    floor = _eval.MIN_PAIRED_PER_ARM
    take_med = take.get("median_r")
    abstain_med = abstain.get("median_r")
    take_hit = take.get("hit_rate")
    abstain_hit = abstain.get("hit_rate")
    if take.get("paired", 0) < floor \
            or abstain.get("paired", 0) < floor \
            or take.get("paired", 0) \
            + abstain.get("paired", 0) > evaluated \
            or take_med is None or abstain_med is None \
            or take_hit is None or abstain_hit is None \
            or take_med < 0 or abstain_med > take_med \
            or abstain_hit > take_hit:
        return _eval.VERDICT_INSUFFICIENT
    return verdict


def render_lines(state: dict) -> list[str]:
    """The /status block, plain words first: one line per
    group with its pooled read and its routes' verdict
    counts — the comparison on one page."""
    if not isinstance(state, dict):
        state = {}
    table = state.get("last_comparison")
    if not isinstance(table, dict) or not table:
        return [("book evaluation (Pass 9): no comparison "
                 "cycle has run yet — the whole-book table "
                 "(every family + the governing routes on one "
                 "instrument) lands here once the self-audit "
                 "cycle journals it")]
    lines = [
        (f"book evaluation (Pass 9): every family and the "
         f"governing routes graded at +{_eval.HORIZON_H}h, "
         f"floor {_eval.MIN_PAIRED_PER_ARM} paired outcomes "
         f"per arm, degenerate-R excluded — one instrument, "
         f"no authority moved by this table")]
    damaged = _count(state.get("damaged_cycles"))
    if damaged:
        lines.append(
            f"  journal damage degraded {damaged} cycle(s) "
            "— those windows were not graded, never guessed")
    groups = table.get("groups")
    # Bounded render: a forged comparison with 5000 groups
    # rendered 5001 lines into /status (judge8c).
    _groups = (list.__getitem__(groups, slice(64))
               if isinstance(groups, list) else [])
    for group in _groups:
        if not isinstance(group, dict):
            continue
        pooled = group.get("pooled")
        pooled = pooled if isinstance(pooled, dict) else {}
        take = pooled.get("take")
        take = take if isinstance(take, dict) else {}
        abstain = pooled.get("abstain")
        abstain = abstain if isinstance(abstain, dict) else {}
        counts_in = group.get("route_verdicts")
        counts = {k: _count(counts_in.get(k))
                  for k in (_eval.VERDICT_READY,
                            _eval.VERDICT_NOT_READY,
                            _eval.VERDICT_INSUFFICIENT)} \
            if isinstance(counts_in, dict) else {}
        verdict = pooled.get("verdict")
        if not isinstance(verdict, str) \
                or verdict not in _VERDICT_PLAIN:
            verdict = _eval.VERDICT_INSUFFICIENT
        pooled = {**pooled,
                  "evaluated": _count(pooled.get("evaluated"))}
        take = {**take, "paired": _count(take.get("paired")),
                "median_r": _median_or_none(take.get("median_r")),
                "hit_rate": _rate_or_none(take.get("hit_rate"))}
        abstain = {**abstain,
                   "paired": _count(abstain.get("paired")),
                   "median_r": _median_or_none(
                       abstain.get("median_r")),
                   "hit_rate": _rate_or_none(
                       abstain.get("hit_rate"))}
        verdict = _derived_verdict(
            verdict, pooled["evaluated"], take, abstain)
        # Route verdict counts are derived from the route
        # rows themselves (journal8c): a forged count of
        # ready routes beside no rows is not a measurement.
        _routes_in = group.get("routes")
        if isinstance(_routes_in, dict) and _routes_in:
            counts = _verdict_counts(_routes_in)
        elif counts.get(_eval.VERDICT_READY) \
                or counts.get(_eval.VERDICT_NOT_READY):
            counts = {_eval.VERDICT_READY: 0,
                      _eval.VERDICT_NOT_READY: 0,
                      _eval.VERDICT_INSUFFICIENT: counts.get(
                          _eval.VERDICT_INSUFFICIENT, 0)}
        head = (f"  {_label(group.get('label'))}: pooled "
                f"{_VERDICT_PLAIN.get(verdict, verdict)}")
        if pooled.get("evaluated"):
            head += (
                f" — takes median "
                f"{_eval._r(take.get('median_r'))} "
                f"(hit {_eval._pct(take.get('hit_rate'))}, "
                f"{take.get('paired', 0)} paired) vs abstains "
                f"median {_eval._r(abstain.get('median_r'))} "
                f"(hit {_eval._pct(abstain.get('hit_rate'))}, "
                f"{abstain.get('paired', 0)} paired) · "
                f"{pooled.get('evaluated', 0)} evaluated")
        head += (
            f" · routes: {counts.get(_eval.VERDICT_READY, 0)} "
            f"ready / {counts.get(_eval.VERDICT_NOT_READY, 0)} "
            f"not ready / "
            f"{counts.get(_eval.VERDICT_INSUFFICIENT, 0)} "
            f"insufficient")
        lines.append(head)
        # Each route WITH history gets its own row with its
        # own n — the comparison is per route first, pooled
        # second (routes with no history are counted in the
        # group line, not padded out as empty rows).
        routes = group.get("routes")
        routes = routes if isinstance(routes, dict) else {}
        for name, row in sorted(
                list(dict.items(routes))[:256],
                key=lambda kv: str(kv[0])):
            if not isinstance(row, dict) \
                    or not _count(row.get("evaluated")):
                continue
            r_take = row.get("take")
            r_take = r_take if isinstance(r_take, dict) else {}
            r_abstain = row.get("abstain")
            r_abstain = (r_abstain
                         if isinstance(r_abstain, dict) else {})
            r_take = {**r_take,
                      "paired": _count(r_take.get("paired")),
                      "median_r": _median_or_none(
                          r_take.get("median_r")),
                      "hit_rate": _rate_or_none(
                          r_take.get("hit_rate"))}
            r_abstain = {**r_abstain,
                         "paired": _count(r_abstain.get("paired")),
                         "median_r": _median_or_none(
                             r_abstain.get("median_r")),
                         "hit_rate": _rate_or_none(
                             r_abstain.get("hit_rate"))}
            row = {**row, "evaluated": _count(row.get("evaluated"))}
            r_verdict = row.get("verdict")
            if not isinstance(r_verdict, str) \
                    or r_verdict not in _VERDICT_PLAIN:
                r_verdict = _eval.VERDICT_INSUFFICIENT
            r_verdict = _derived_verdict(
                r_verdict, row["evaluated"], r_take, r_abstain)
            lines.append(
                f"    {_label(name)}: "
                f"{_VERDICT_PLAIN.get(r_verdict, r_verdict)}"
                f" — takes median "
                f"{_eval._r(r_take.get('median_r'))} "
                f"(hit {_eval._pct(r_take.get('hit_rate'))}, "
                f"{r_take.get('paired', 0)} paired) vs "
                f"abstains median "
                f"{_eval._r(r_abstain.get('median_r'))} "
                f"(hit {_eval._pct(r_abstain.get('hit_rate'))}, "
                f"{r_abstain.get('paired', 0)} paired) · "
                f"{row.get('evaluated', 0)} evaluated")
    return lines
