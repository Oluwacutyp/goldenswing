"""Coverage depth: is the desk actually present everywhere?

Owner doctrine (2026-12-11): "always ready any time any sessions
any where" — measure coverage, participation, expectancy,
diversity, session coverage and missed opportunities, so
abstaining cannot hide behind win rate.

What existed before this module, traced in code:

- ``OpportunityLedger.stats()`` (consolidated_desk.py) — global
  counts only: evaluated / proposed / rejected / participation /
  expectancy / win rate.  No session, no playbook, no diversity.
- ``MissedTracker.summary()`` (opportunity.py) — global verdict
  counts + avoidable cost.  No session / playbook / reason split.
- ``funnel.summarize_evaluations()`` — per-playbook evaluations,
  outcomes, candidates, terminal buckets, refusals, not_called.
  No session dimension, although every evaluation record already
  carries a DST-aware session stamp (``record["session"]``,
  reader/session_timeframes.py — asia / london / overlap /
  newyork / off).  The stamp was written and never aggregated:
  nothing proved the engine was present and evaluating in every
  session.
- ``coverage_report.py`` — situation-configuration coverage (a
  different axis: which market configurations a live scenario
  describes), not session/playbook participation.

This module folds the records the engine already writes — funnel
evaluation records, missed-opportunity dicts, desk trade
outcomes — into the missing measurements:

- **Session presence**: per canonical session, evaluations,
  distinct playbooks present, candidates, terminal buckets,
  participation (ordered / candidates).  A session with zero
  evaluations is a named absence ("presence unproven"), never a
  silent zero.  Records without a session stamp count under
  ``unknown`` — named, never guessed into a session.
- **Per-playbook participation vs opportunity**: every registered
  playbook classified never_called / evaluated_never_fired /
  fired_never_ordered / ordered, with its no-setup share (the
  opportunity it saw and constructed no candidate from), its top
  refusal code, and the sessions it was present in.
- **Diversity of takes**: ordered candidates by playbook, by
  family (registry route) and by session — top share, Herfindahl
  concentration (HHI) and the effective number of contributors
  (1/HHI).  Zero ordered = named absence, not a fake 0.0.
- **Missed opportunities split** by session (from ``missed_at``
  through the same DST-aware authority), playbook, reason code
  and avoidability, with avoidable cost in R per session.
- **Expectancy split** by playbook, risk class and session.
  Outcome sessions ride the desk proposal's own clock vocabulary
  (asian / london / new_york / late_ny — mt5_runner's fixed-hour
  read for the unified assessment), which is NOT the funnel
  stamp's DST-aware vocabulary; rows are keyed verbatim and the
  source is named, never silently merged.
- **Blind spots** (2026-12-12 lane): the session x playbook
  matrix the fold now carries — where a playbook that fires
  elsewhere never fires (or is never even evaluated), each
  absence classified structural (its own definition restricts
  the entry session; mechanism cited in
  STRUCTURAL_SESSION_GATES) vs statistical (the setup did not
  form there).  ``candidate_matrix`` is the same measurement
  over replay candidate rows, with expectancy per cell and a
  bar-share baseline for near-zero cells; the missed split
  now also carries every resolved counterfactual's R per
  session, avoidable or not.

Observation-only: nothing here feeds a decision.  Absent data
reads as named absence throughout.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone

from .funnel import (
    _AMBIGUOUS,
    decision_bucket,
    terminal_decision,
)
from .funnel import (
    _fold_label as _funnel_fold,
)

#: The canonical sessions (reader/session_timeframes.SESSIONS —
#: the DST-aware authority that stamps every evaluation record).
SESSIONS = ("asia", "london", "overlap", "newyork", "off")

SESSION_PLAIN = {
    "asia": "Asia",
    "london": "London",
    "overlap": "London/New York overlap",
    "newyork": "New York",
    "off": "off-hours",
    "unknown": "session not stamped",
}

_TERMINAL = ("ordered", "refused", "ineligible", "no_order",
             "unresolved", "shelf")

#: Playbooks whose ENTRY session is restricted by their own
#: definition (audited in code, 2026-12-12 blind-spot lane) —
#: absence outside ``allowed`` is STRUCTURAL (the mechanism
#: refuses/never forms there), never a statistical surprise.
#: Every other registered playbook declares session_scope="any"
#: and has no session/hour gate in its detector, so a zero cell
#: for it is statistical (the setup did not form / did not
#: survive its own pattern rules in that session).
STRUCTURAL_SESSION_GATES: dict[str, dict] = {
    "killzone_open": {
        "allowed": ("asia", "london", "overlap", "newyork"),
        "mechanism": "OPEN_SESSIONS=(asia, london, overlap, "
                     "newyork) — arms on every session-open "
                     "transition, setup dies at the session "
                     "boundary; off-hours never arms "
                     "(playbooks/killzone_open.py)"},
    "judas_swing": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "sweep is London-session only, of the frozen "
                     "Asia range; confirm/arm/retest phases are "
                     "bar-bounded after it, so Asia/off entries "
                     "are anchored out by construction "
                     "(playbooks/judas_swing.py)"},
    "session_opening_breakout": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "an entry read in Asia/off-hours is refused "
                     "as the family's declared time-honesty "
                     "cutoff (live/session_range.py, "
                     "playbooks/session_range.py)"},
    "session_opening_failure": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "declared time-honesty cutoff "
                     "(live/session_range.py)"},
    "session_drive_reversal": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "declared time-honesty cutoff; the sweep it "
                     "fades is London's raid of the Asia extreme "
                     "(live/session_range.py)"},
    "session_asia_sweep": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "declared time-honesty cutoff; the raid it "
                     "fades is London's (live/session_range.py)"},
    "auction_value_acceptance": {
        "allowed": ("london", "overlap", "newyork", "off"),
        "mechanism": "developing value needs >=10 H1 bars of the "
                     "NY trading day (starts 18:00 ET); Asia "
                     "holds bars 1-8 of the day, so the value "
                     "state is 'insufficient bars' all Asia "
                     "(live/developing_value.py MIN_BARS, "
                     "live/day_context.trading_day_key)"},
    "auction_value_rejection": {
        "allowed": ("london", "overlap", "newyork", "off"),
        "mechanism": "developing value 'insufficient bars' all "
                     "Asia (MIN_BARS=10 H1 bars of the NY "
                     "trading day; live/developing_value.py)"},
    "auction_lvn_traversal": {
        "allowed": ("london", "overlap", "newyork", "off"),
        "mechanism": "developing value 'insufficient bars' all "
                     "Asia (MIN_BARS=10 H1 bars of the NY "
                     "trading day; live/developing_value.py)"},
    "qm_d1": {
        "allowed": ("asia",),
        "mechanism": "D1-clock playbook: the entry bar is a D1 bar "
                     "opening 00:00 UTC, so its session label is "
                     "always asia — a labelling artifact of the "
                     "daily clock, not Asia presence "
                     "(playbooks/qm_d1.py, registry native_tf=D1)"},
}

_TOKEN = re.compile(r"[a-z][a-z0-9_]*\Z")
_CODE = re.compile(
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\Z")


# Census6b: stored-value reads only (a lying subclass's
# __eq__/__float__/get() claim never counts), one snapshot per
# record, junk containers are named absence.
def _plain(v):
    return str.__str__(v) if isinstance(v, str) else None


def _fold_label(v):
    """Label folded past respelling (census8b/9b): the funnel
    skeleton — fullwidth, homoglyph, leet/encoded and
    separator dress collapse, so a respelled "0pen" /
    "av01dable" still names itself.  One skeleton truth."""
    return _funnel_fold(v)


#: Unfinished-work vocabulary (census10b): synonyms,
#: compounds, plurals, reversed/small-caps/encoded spellings
#: of "open" counted unfinished work as earnings.
_OPEN_TOKENS = frozenset(
    _funnel_fold(word) for word in (
        "open", "unclosed", "pending", "running", "active",
        "live", "unfinished", "in_progress"))


def _is_open_label(v) -> bool:
    folded = _fold_label(v)
    if not folded:
        return False
    for cand in (folded, folded[::-1]):
        tokens = cand.split(".")
        # Negated finish is unfinished: "not_closed".
        if any(tok in {_fold_label(w) for w in (
                "closed", "finished", "complete")}
               and i > 0 and tokens[i - 1] in (
                   "not", "no", "never", "un")
               for i, tok in enumerate(tokens)):
            return True
        if any(tok in _OPEN_TOKENS for tok in tokens):
            # "not_closed" / "still_running" are open;
            # "not_open" is the denial, not the state.
            if "open" in tokens or _funnel_fold(
                    "open") in tokens:
                i = tokens.index(_funnel_fold("open")) \
                    if _funnel_fold("open") in tokens else -1
                if i > 0 and tokens[i - 1] in (
                        "not", "no", "never"):
                    continue
            return True
        if cand.replace(".", "") in {
                t.replace(".", "") for t in _OPEN_TOKENS}:
            return True
    return False


def _is_avoidable_label(v) -> bool:
    """Avoidable vocabulary (census10b): "preventable",
    plurals, small-caps, reversed and encoded spellings
    count; the negated "unavoidable"/"not_avoidable"
    never does."""
    folded = _fold_label(v)
    if not folded:
        return False
    targets = {_fold_label("avoidable"),
               _fold_label("preventable")}
    for cand in (folded, folded[::-1]):
        tokens = cand.split(".")
        for i, tok in enumerate(tokens):
            if tok in targets and not any(
                    t in ("not", "no", "never", "non", "un")
                    for t in tokens[:i]):
                return True
    return False


def _snap(v) -> dict:
    """Stored items, plain keys; a duplicate stored key with
    a different value is _AMBIGUOUS, never last-wins
    (census7b — a twin "result" erased a refusal)."""
    if not isinstance(v, dict):
        return {}
    out = {}
    for k, val in dict.items(v):
        if not isinstance(k, str):
            continue
        key = _plain(k)
        if key in out:
            prev = out[key]
            if prev is _AMBIGUOUS or not (
                    type(prev) in (str, int, float, bool,
                                   type(None))
                    and type(val) is type(prev)
                    and prev == val):
                out[key] = _AMBIGUOUS
        else:
            out[key] = val
    return out


def _rows(v) -> list:
    """Stored list/tuple items, or a bounded iterator
    materialized once (generator records read empty was
    dissent dropped, census7b; a raising iterator keeps
    what it yielded).  Junk containers are empty."""
    if isinstance(v, list):
        return [list.__getitem__(v, i)
                for i in range(list.__len__(v))]
    if isinstance(v, tuple):
        return [tuple.__getitem__(v, i)
                for i in range(tuple.__len__(v))]
    if hasattr(v, "__next__") and hasattr(v, "__iter__"):
        out = []
        try:
            for item in v:
                out.append(item)
                if len(out) > 2_000_000:
                    break
        except Exception:  # noqa: BLE001, S110 — keep yielded
            pass
        return out
    return []


def _token(v, fallback, *, dots=False):
    """Canonical identity token or the named fallback: a
    respelled/homoglyph/whitespace identity is not a second
    playbook/session/code in the census (census5a)."""
    pat = _CODE if dots else _TOKEN
    p = _plain(v)
    return p if p is not None and len(p) <= 80 \
        and pat.match(p) else fallback


_NP_EXACT = None


def _stored_number(v):
    """Stored float of a real number, or None.  Numpy scalars
    (the replay/desk shapes) are honest numbers; arbitrary
    objects with a claimed __float__ are not."""
    if isinstance(v, bool):
        return None
    if isinstance(v, float):
        return float.__float__(v)
    if isinstance(v, int):
        out = int.__int__(v)
        return float(out) if abs(out) <= 10 ** 15 else None
    if type(v).__module__ == "numpy":
        # Exact numpy scalar types only (census7b): np.bool_
        # counted as a +1R win / a count of 1, and a forged
        # class merely claiming __module__="numpy" ran its
        # __float__ callback to mint a count.
        global _NP_EXACT
        if _NP_EXACT is None:
            try:
                import numpy as _np
                _NP_EXACT = frozenset(
                    _np.dtype(t).type for t in "bBhHiIlLqQefd")
            except Exception:  # noqa: BLE001
                return None
        if type(v) not in _NP_EXACT:
            return None
        return float(v)
    return None


def _sound_r(v):
    """A real R multiple or None: string/bool/NaN/inf is
    corrupt, never coerced into expectancy (census5a).
    Epsilon R normalizes to 0.0 — it is not a win."""
    f = _stored_number(v)
    if f is None or not math.isfinite(f) or abs(f) > 1e6:
        return None
    return 0.0 if abs(f) < 1e-12 else f


def _exact_count(v):
    f = _stored_number(v)
    if f is None or not math.isfinite(f) \
            or not f.is_integer() or f < 0 or f > 10 ** 12:
        return None
    return int(f)


def _count(v):
    """Exact non-negative count or 0 for junk."""
    out = _exact_count(v)
    return out if out is not None else 0


def _registered_pairs(registered) -> dict:
    """(name, route) pairs, sanitized and deduped first-wins:
    junk entries and respelled duplicates never mint extra
    registered playbooks."""
    if isinstance(registered, dict):
        entries = list(_snap(registered).items())
    else:
        entries = _rows(registered)
    routes: dict[str, str] = {}
    for entry in entries:
        items = _rows(entry)
        if len(items) != 2:
            continue
        name = _token(items[0], None)
        if name is None or name in routes:
            continue
        routes[name] = _token(items[1], "unregistered")
    return routes


# A record clock outside this window is stale/future junk: it
# must not poison first/last evidence or mint session presence.
_TS_MIN = datetime(2000, 1, 1)
_TS_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def _parse_ts(ts):
    """Aware/naive timestamp -> comparable UTC-naive datetime,
    or None for junk (bool/number/unparseable/date-only/
    stale/future)."""
    if isinstance(ts, str):
        p = _plain(ts)
        if p is None or len(p) > 64 or not _TS_RE.match(p) \
                or any(not ch.isprintable() for ch in p):
            return None
        text = p[:-1] + "+00:00" if p.endswith(("Z", "z")) \
            else p
        try:
            ts = datetime.fromisoformat(text)
        except ValueError:
            return None
    if not isinstance(ts, datetime):
        return None
    # Stored calendar fields, never a subclass claim.
    plain = datetime(
        datetime.year.__get__(ts), datetime.month.__get__(ts),
        datetime.day.__get__(ts), datetime.hour.__get__(ts),
        datetime.minute.__get__(ts),
        datetime.second.__get__(ts),
        datetime.microsecond.__get__(ts),
        tzinfo=datetime.tzinfo.__get__(ts))
    if plain.tzinfo is not None:
        # Only real fixed-offset / ZoneInfo zones (census7b):
        # an evil tzinfo's utcoffset callback could shift
        # the session or mutate state mid-fold.
        if type(plain.tzinfo) is not timezone:
            try:
                from zoneinfo import ZoneInfo
                if type(plain.tzinfo) is not ZoneInfo:
                    return None
            except Exception:  # noqa: BLE001
                return None
        try:
            plain = plain.astimezone(timezone.utc) \
                .replace(tzinfo=None)
        except (OverflowError, ValueError, OSError):
            return None
    latest = datetime.now(timezone.utc).replace(tzinfo=None) \
        + timedelta(hours=1)
    if plain < _TS_MIN or plain > latest:
        return None
    return plain


def _session_of_record(rec: dict) -> str:
    """The record's own session stamp (evaluation instant first,
    candidate bar second); ``unknown`` when unstamped — named,
    never derived here from a second clock.  A present but
    corrupt evaluation stamp does not fall through to the
    candidate bar (that would mint presence from a second
    clock)."""
    stamp = _snap(rec.get("session"))
    if not stamp:
        return "unknown"
    for key in ("evaluation", "candidate_bar"):
        if key not in stamp:
            continue
        part = _snap(stamp.get(key))
        name = _plain(part.get("session"))
        return name if name in SESSIONS else "unknown"
    return "unknown"


def _session_of_ts(ts) -> str:
    """Session for a bare timestamp (missed_at, candidate time)
    through the one DST-aware authority.  Unparseable, stale or
    future = unknown."""
    parsed = _parse_ts(ts)
    if parsed is None:
        return "unknown"
    try:
        from ..reader.session_timeframes import session_of
        name = session_of(
            parsed.replace(tzinfo=timezone.utc))[0]
        return name if name in SESSIONS else "unknown"
    except Exception:  # noqa: BLE001 — absence stays named
        return "unknown"


# ------------------------------------------------------------ fold

def new_state() -> dict:
    """Incremental fold state (the runner folds each evaluation
    record as it is emitted, like the funnel counters; a restart
    resets it — the journal is the durable record and
    :func:`measure_records` replays it through the same fold)."""
    return {"evaluations": 0, "sessions": {}, "playbooks": {},
            "matrix": {}, "first_ts": None, "last_ts": None}


def _slot() -> dict:
    return {"evaluations": 0, "outcomes": {}, "candidates": 0,
            "terminal": {b: 0 for b in _TERMINAL},
            "refusals_by_code": {}, "playbooks": {},
            "sessions": {}}


def _count_map(value, *, key_ok) -> dict:
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, n in _snap(value).items():
        count = _exact_count(n)
        if count is None or not key_ok(key):
            continue
        if count:
            out[key] = out.get(key, 0) + count
    return out


def _repair_slot(slot) -> dict:
    """A slot whose counts reconcile.  Impossible forged counts
    never render: candidates cap at evaluations, a terminal
    breakdown that does not sum to candidates collapses to
    unresolved (never a forged ordered), outcome/refusal/
    presence maps that do not reconcile are dropped."""
    slot = _snap(slot)
    ev = _exact_count(slot.get("evaluations"))
    if ev is None:
        return _slot()
    cand = _exact_count(slot.get("candidates"))
    cand = min(cand, ev) if cand is not None else 0
    terminal_raw = _snap(slot.get("terminal"))
    terminal = {}
    for bucket in _TERMINAL:
        n = _exact_count(terminal_raw.get(bucket))
        terminal[bucket] = n if n is not None else 0
    if sum(terminal.values()) != cand:
        terminal = {b: (cand if b == "unresolved" else 0)
                    for b in _TERMINAL}
    outcomes = _count_map(
        slot.get("outcomes"),
        key_ok=lambda k: k == "?" or _token(k, None))
    if sum(outcomes.values()) != ev:
        outcomes = {}
    refusals = _count_map(
        slot.get("refusals_by_code"),
        key_ok=lambda k: _token(k, None, dots=True))
    if sum(refusals.values()) > terminal["refused"]:
        refusals = {}
    playbooks = _count_map(
        slot.get("playbooks"),
        key_ok=lambda k: k == "?" or _token(k, None))
    if sum(playbooks.values()) != ev:
        playbooks = {}
    sessions = _count_map(
        slot.get("sessions"),
        key_ok=lambda k: k in SESSIONS or k == "unknown")
    if sum(sessions.values()) != ev:
        sessions = {}
    return {"evaluations": ev, "outcomes": outcomes,
            "candidates": cand, "terminal": terminal,
            "refusals_by_code": refusals,
            "playbooks": playbooks, "sessions": sessions}


def _merge_slots(slots) -> dict:
    merged = _slot()
    for slot in slots:
        slot = _repair_slot(slot)
        merged["evaluations"] += slot["evaluations"]
        merged["candidates"] += slot["candidates"]
        for bucket in _TERMINAL:
            merged["terminal"][bucket] += slot["terminal"][bucket]
        for field in ("outcomes", "refusals_by_code",
                      "playbooks", "sessions"):
            for key, n in slot[field].items():
                merged[field][key] = \
                    merged[field].get(key, 0) + n
    return _repair_slot(merged)


def _sanitize_state(state) -> dict:
    """Internal reconciled copy of a fold state: session keys
    canonical (respelled merges into unknown), playbook keys
    canonical (respelled merges into "?"), matrix keys
    canonical, first/last are sound clock extremes, and the
    evaluation total is DERIVED from the session slots — a
    claimed total never renders.  The caller's state is never
    mutated."""
    state = _snap(state)
    sessions: dict[str, list] = {}
    for name, slot in _snap(state.get("sessions")).items():
        key = name if name in SESSIONS else "unknown"
        sessions.setdefault(key, []).append(slot)
    playbooks: dict[str, list] = {}
    for name, slot in _snap(state.get("playbooks")).items():
        key = _token(name, "?")
        playbooks.setdefault(key, []).append(slot)
    matrix: dict[str, dict] = {}
    for key, cell in _snap(state.get("matrix")).items():
        if "|" not in key:
            continue
        sess, _, name = key.partition("|")
        sess = sess if sess in SESSIONS else "unknown"
        name = _token(name, "?")
        cell = _snap(cell)
        ev = _count(cell.get("evaluations"))
        cand = min(_count(cell.get("candidates")), ev)
        ordered = _count(cell.get("ordered"))
        refused = _count(cell.get("refused"))
        if ordered + refused > cand:
            ordered = refused = 0
        slot = matrix.setdefault(
            f"{sess}|{name}",
            {"evaluations": 0, "candidates": 0,
             "ordered": 0, "refused": 0})
        slot["evaluations"] += ev
        slot["candidates"] += cand
        slot["ordered"] += ordered
        slot["refused"] += refused
    stamps = [t for t in (_parse_ts(state.get("first_ts")),
                          _parse_ts(state.get("last_ts")))
              if t is not None]
    clean_sessions = {k: _merge_slots(v)
                      for k, v in sessions.items()}
    return {
        "evaluations": sum(
            s["evaluations"] for s in clean_sessions.values()),
        "sessions": clean_sessions,
        "playbooks": {k: _merge_slots(v)
                      for k, v in playbooks.items()},
        "matrix": matrix,
        "first_ts": min(stamps).isoformat() if stamps else None,
        "last_ts": max(stamps).isoformat() if stamps else None}


def fold_record(state: dict, rec: dict) -> None:
    """Fold ONE journal record.  Non-evaluation and trigger-event
    records are ignored (trigger lifecycle is the funnel's count,
    not an evaluation presence).  Never raises into the caller:
    a malformed record counts as an evaluation under unknown
    session/playbook rather than breaking the signal path — the
    runner still guards the call.

    Census6b: the record is snapshotted once; a respelled kind
    is neither trigger nor presence; corrupt prefilled state
    is repaired before the real record counts, so forged
    counts are never laundered into the census."""
    if not isinstance(state, dict):
        return
    rec = _snap(rec)
    if _plain(rec.get("type")) != "evaluation":
        return
    kind = _plain(rec.get("kind"))
    if kind == "trigger_event":
        return
    if rec.get("kind") is _AMBIGUOUS or (
            kind is not None and _token(kind, None) is None):
        return
    session = _session_of_record(rec)
    name = _token(rec.get("playbook"), "?")
    # Ambiguous outcome: candidate that resolves to nothing
    # (census7b, mirroring the funnel fold).
    outcome_ambiguous = rec.get("outcome") is _AMBIGUOUS
    outcome = "candidate_emitted" if outcome_ambiguous \
        else _token(rec.get("outcome"), "?")
    # Repair only the slots this record touches (measure()
    # fully sanitizes); a full-state sanitize per record made
    # the live fold quadratic in roster size.
    sessions = dict.get(state, "sessions")
    if not isinstance(sessions, dict):
        sessions = {}
        dict.__setitem__(state, "sessions", sessions)
    playbooks = dict.get(state, "playbooks")
    if not isinstance(playbooks, dict):
        playbooks = {}
        dict.__setitem__(state, "playbooks", playbooks)
    matrix = dict.get(state, "matrix")
    if not isinstance(matrix, dict):
        matrix = {}
        dict.__setitem__(state, "matrix", matrix)
    # Duplicate-stored / evil keys in prefilled state never
    # total (census7b): only exact-string slots survive.
    for _map in (sessions, playbooks, matrix):
        for _key in list(dict.keys(_map)):
            if type(_key) is not str:
                dict.__delitem__(_map, _key)
    dict.__setitem__(sessions, session,
                     _repair_slot(dict.get(sessions, session)))
    dict.__setitem__(playbooks, name,
                     _repair_slot(dict.get(playbooks, name)))
    stamps = [t for t in (_parse_ts(dict.get(state, "first_ts")),
                          _parse_ts(dict.get(state, "last_ts")))
              if t is not None]
    dict.__setitem__(state, "first_ts",
                     min(stamps).isoformat() if stamps else None)
    dict.__setitem__(state, "last_ts",
                     max(stamps).isoformat() if stamps else None)
    ts = _parse_ts(rec.get("ts"))
    if ts is not None:
        for key, better in (("first_ts", min), ("last_ts", max)):
            cur = _parse_ts(dict.get(state, key))
            dict.__setitem__(
                state, key,
                (better(cur, ts) if cur else ts).isoformat())
    for slot in (dict.get(sessions, session),
                 dict.get(playbooks, name)):
        slot["evaluations"] += 1
        slot["outcomes"][outcome] = \
            slot["outcomes"].get(outcome, 0) + 1
    dict.get(sessions, session)["playbooks"][name] = \
        dict.get(sessions, session)["playbooks"].get(name, 0) + 1
    dict.get(playbooks, name)["sessions"][session] = \
        dict.get(playbooks, name)["sessions"].get(session, 0) + 1
    cell_key = f"{session}|{name}"
    cell = _snap(dict.get(matrix, cell_key))
    cell_ev = _count(cell.get("evaluations"))
    cell_cand = min(_count(cell.get("candidates")), cell_ev)
    cell = {"evaluations": cell_ev, "candidates": cell_cand,
            "ordered": _count(cell.get("ordered")),
            "refused": _count(cell.get("refused"))}
    if cell["ordered"] + cell["refused"] > cell_cand:
        cell["ordered"] = cell["refused"] = 0
    dict.__setitem__(matrix, cell_key, cell)
    cell["evaluations"] += 1
    if outcome == "candidate_emitted":
        dec = terminal_decision(rec.get("decision")) or {}
        bucket = "unresolved" if outcome_ambiguous \
            else decision_bucket(dec)
        code = _token(dec.get("reason_code"), None, dots=True) \
            or _token(rec.get("reason_code"), None, dots=True) \
            or "no_code_recorded"
        for slot in (dict.get(sessions, session),
                     dict.get(playbooks, name)):
            slot["candidates"] += 1
            slot["terminal"][bucket] += 1
            if bucket == "refused":
                slot["refusals_by_code"][code] = \
                    slot["refusals_by_code"].get(code, 0) + 1
        cell["candidates"] += 1
        if bucket in ("ordered", "refused"):
            cell[bucket] += 1
    dict.__setitem__(
        state, "evaluations",
        sum(_repair_slot(slot)["evaluations"]
            for slot in dict.values(sessions)))


# ------------------------------------------------------------ measure

def _blind_class(playbook: str, session: str) -> tuple[str, str]:
    """(class, mechanism) for a zero cell: structural when the
    playbook's own definition restricts its entry session
    (STRUCTURAL_SESSION_GATES), statistical otherwise — the
    setup genuinely did not form/survive there."""
    gate = STRUCTURAL_SESSION_GATES.get(playbook)
    if gate and session not in gate["allowed"]:
        return "structural", gate["mechanism"]
    return "statistical", ""


def blind_spots_from_matrix(matrix: dict, registered=()) -> list[dict]:
    """Per (playbook, session) absences from the fold matrix.

    ``presence_blind``: evaluated in some session, never
    evaluated in this one.  ``fire_blind``: evaluated here,
    constructed no candidate here, but fired elsewhere.
    Each row carries its structural/statistical class and, for
    structural rows, the code mechanism that anchors it out.
    Playbooks with no evaluations at all are never_called (the
    participation class already names them), not blind spots.
    """
    matrix = _snap(matrix)
    names = list(_registered_pairs(registered)) or sorted(
        {k.split("|", 1)[1] for k in matrix
         if "|" in k and k.split("|", 1)[0] in SESSIONS
         and _token(k.split("|", 1)[1], None)})
    out = []
    for name in names:
        cells = {}
        for sess in SESSIONS:
            raw = _snap(matrix.get(f"{sess}|{name}"))
            ev = _count(raw.get("evaluations"))
            cells[sess] = {
                "evaluations": ev,
                # Candidates cannot exceed evaluations.
                "candidates": min(_count(raw.get("candidates")),
                                  ev)}
        total_ev = sum(c["evaluations"] for c in cells.values())
        total_cand = sum(c["candidates"] for c in cells.values())
        if not total_ev:
            continue
        for session in SESSIONS:
            cell = cells[session]
            if not cell["evaluations"]:
                kind = "presence_blind"
            elif not cell["candidates"] and total_cand:
                kind = "fire_blind"
            else:
                continue
            cls, mech = _blind_class(name, session)
            out.append({
                "playbook": name, "session": session,
                "plain": SESSION_PLAIN[session], "kind": kind,
                "class": cls, "mechanism": mech,
                "evaluations": cell["evaluations"],
                "candidates_elsewhere": total_cand
                - cell["candidates"],
                "evaluations_elsewhere": total_ev
                - cell["evaluations"],
            })
    return out


def _diversity(counts: dict) -> dict | None:
    """Concentration of takes: top contributor + share, HHI, and
    the effective number of contributors (1/HHI — "the takes
    behave like N equal contributors").  None when nothing was
    taken: absence, not zero diversity.

    Census6b: contributor keys are canonical tokens (respelled
    keys merge into "?", never extra contributors) and counts
    are exact stored integers — junk/epsilon/1e308 is absence,
    never a share."""
    if not isinstance(counts, dict):
        return None
    merged: dict[str, int] = {}
    for key, value in _snap(counts).items():
        count = _exact_count(value)
        if count is None:
            return None
        name = _token(key, "?")
        if count:
            merged[name] = merged.get(name, 0) + count
    total = sum(merged.values())
    if not total:
        return None
    shares = {k: v / total for k, v in merged.items()}
    hhi = sum(s * s for s in shares.values())
    top = max(shares, key=lambda k: shares[k])
    # Exact, never boundary-dressed (census10b): rounding
    # hhi/effective_n dressed 99999/1 as hhi 1.0 behaving
    # like exactly 1.0 equal contributors.
    return {"total": total, "contributors": len(shares),
            "top": top, "top_share": shares[top],
            "hhi": hhi,
            "effective_n": 1.0 / hhi if hhi else None}


# Expectancy axes have canonical vocabularies: a respelled
# label is unknown, never a second group (census6b).
_EXPECTANCY_VOCAB = {
    "risk_class": ("LOW", "MEDIUM", "HIGH"),
    "session": ("asian", "london", "new_york", "late_ny"),
}


def _expectancy_rows(outcomes: list[dict], key: str) -> list[dict]:
    groups: dict[str, list[float]] = {}
    for o in _rows(outcomes):
        o = _snap(o)
        if not o:
            continue
        r = _sound_r(o.get("r"))
        if r is None:
            continue
        raw = _plain(o.get(key))
        if key in _EXPECTANCY_VOCAB:
            name = raw if raw in _EXPECTANCY_VOCAB[key] \
                else "unknown"
        else:
            name = _token(raw, "unknown")
        groups.setdefault(name, []).append(r)
    return [{"name": name, "closed": len(rs),
             "total_r": round(sum(rs), 2),
             "expectancy": round(sum(rs) / len(rs), 3),
             "win_rate": sum(1 for r in rs if r > 0)
             / len(rs)}
            for name, rs in sorted(
                groups.items(),
                key=lambda kv: -len(kv[1]))]


def measure(state: dict, *, registered=(), missed=(),
            outcomes=()) -> dict:
    """The coverage-depth report from a folded state.

    ``registered`` is (name, route) pairs for the whole registry
    (route = the family axis); playbooks seen in records but not
    registered still get rows, route ``unregistered``.
    ``missed`` is MissedTracker dicts; ``outcomes`` desk outcome
    dicts (playbook / risk_class / session / r)."""
    routes = _registered_pairs(registered)
    # Census6b: measure a reconciled copy; the caller's state
    # is never mutated and claimed totals never render.
    state = _sanitize_state(state)
    sessions = []
    for name in SESSIONS + ("unknown",):
        slot = state["sessions"].get(name) or _slot()
        cand = slot["candidates"]
        sessions.append({
            "session": name, "plain": SESSION_PLAIN[name],
            "evaluations": slot["evaluations"],
            "playbooks_present": len(slot["playbooks"]),
            "candidates": cand,
            "terminal": dict(slot["terminal"]),
            "participation": (
                slot["terminal"]["ordered"] / cand
                if cand else None),
            "present": slot["evaluations"] > 0,
        })
    absent_sessions = [s["session"] for s in sessions
                       if s["session"] in SESSIONS
                       and not s["present"]]

    playbooks = []
    names = list(routes) + [n for n in state["playbooks"]
                            if n not in routes]
    for name in names:
        slot = state["playbooks"].get(name) or _slot()
        ev, cand = slot["evaluations"], slot["candidates"]
        ordered = slot["terminal"]["ordered"]
        if not ev:
            cls = "never_called"
        elif not cand:
            cls = "evaluated_never_fired"
        elif not ordered:
            cls = "fired_never_ordered"
        else:
            cls = "ordered"
        refusals = slot["refusals_by_code"]
        top_code = max(refusals, key=lambda c: refusals[c]) \
            if refusals else None
        playbooks.append({
            "name": name,
            "route": routes.get(name, "unregistered"),
            "class": cls, "evaluations": ev,
            "no_setup": slot["outcomes"].get("no_setup", 0),
            "no_setup_share": (
                slot["outcomes"].get("no_setup", 0) / ev
                if ev else None),
            "candidates": cand, "terminal": dict(slot["terminal"]),
            "top_refusal_code": top_code,
            "top_refusal_n": refusals.get(top_code, 0)
            if top_code else 0,
            "sessions_present": sorted(
                s for s in slot["sessions"] if s in SESSIONS),
        })
    by_class: dict[str, list[str]] = {}
    for p in playbooks:
        by_class.setdefault(p["class"], []).append(p["name"])

    ordered_by_pb = {p["name"]: p["terminal"]["ordered"]
                     for p in playbooks}
    ordered_by_family: dict[str, int] = {}
    for p in playbooks:
        ordered_by_family[p["route"]] = \
            ordered_by_family.get(p["route"], 0) \
            + p["terminal"]["ordered"]
    ordered_by_session = {s["session"]: s["terminal"]["ordered"]
                          for s in sessions}
    diversity = {
        "by_playbook": _diversity(ordered_by_pb),
        "by_family": _diversity(ordered_by_family),
        "by_session": _diversity(ordered_by_session),
    }
    # Slot contradiction (census8b): session slots claiming
    # ordered takes the playbook slots never made (or the
    # reverse) is forged state — diversity is absence, not
    # a concentration read off one side of the lie.
    if sum(ordered_by_pb.values()) \
            != sum(ordered_by_session.values()):
        diversity = {axis: None for axis in diversity}

    missed_rows = [_snap(m) for m in _rows(missed)
                   if isinstance(m, dict)]
    missed_by_session: dict[str, dict] = {}
    missed_by_playbook: dict[str, int] = {}
    missed_by_reason: dict[str, int] = {}
    for m in missed_rows:
        sess = _session_of_ts(m.get("missed_at"))
        row = missed_by_session.setdefault(sess, {
            "session": sess, "plain": SESSION_PLAIN.get(
                sess, sess), "total": 0, "avoidable": 0,
            "avoidable_cost_r": 0.0,
            # Every resolved counterfactual, avoidable or not:
            # the R the refused/absent setups would have made
            # in this session (blind-spot cross-check).
            "counterfactual_n": 0, "counterfactual_r": 0.0,
            "counterfactual_outcomes": {}})
        row["total"] += 1
        cf = _snap(m.get("counterfactual"))
        cf_r = _sound_r(cf.get("realized_r"))
        # An open counterfactual is unresolved (census10b):
        # its unrealized R is not resolved earnings/cost.
        if _is_open_label(cf.get("outcome")):
            cf_r = None
        if cf_r is not None:
            row["counterfactual_n"] += 1
            row["counterfactual_r"] += cf_r
        oc = _token(cf.get("outcome"), None)
        if oc and cf_r is not None:
            row["counterfactual_outcomes"][oc] = \
                row["counterfactual_outcomes"].get(oc, 0) + 1
        if _is_avoidable_label(m.get("avoidability")):
            row["avoidable"] += 1
            if cf_r is not None:
                row["avoidable_cost_r"] += cf_r
        pb = _token(m.get("playbook"), "?")
        missed_by_playbook[pb] = missed_by_playbook.get(pb, 0) + 1
        code = _token(m.get("reason_code"), "?", dots=True)
        missed_by_reason[code] = missed_by_reason.get(code, 0) + 1
    for row in missed_by_session.values():
        row["avoidable_cost_r"] = round(row["avoidable_cost_r"], 2)
        row["counterfactual_r"] = round(
            row["counterfactual_r"], 2)

    outcome_rows = [_snap(o) for o in _rows(outcomes)
                    if isinstance(o, dict)
                    and _sound_r(_snap(o).get("r")) is not None]
    report = {
        "evaluations": state["evaluations"],
        "first_ts": state["first_ts"], "last_ts": state["last_ts"],
        "sessions": sessions,
        "absent_sessions": absent_sessions,
        "playbooks": playbooks,
        "playbooks_by_class": by_class,
        "blind_spots": blind_spots_from_matrix(
            state.get("matrix") or {},
            registered=list(routes.items())),
        "registered": len(routes),
        "diversity": diversity,
        "missed": {
            "total": len(missed_rows),
            "by_session": [missed_by_session[s]
                           for s in SESSIONS + ("unknown",)
                           if s in missed_by_session],
            "by_playbook": dict(sorted(
                missed_by_playbook.items(),
                key=lambda kv: -kv[1])),
            "by_reason": dict(sorted(
                missed_by_reason.items(), key=lambda kv: -kv[1])),
        },
        "expectancy": {
            "by_playbook": _expectancy_rows(outcome_rows,
                                            "playbook"),
            "by_risk_class": _expectancy_rows(outcome_rows,
                                              "risk_class"),
            # Desk-clock vocabulary, verbatim — see module doc.
            "by_session_desk_clock": _expectancy_rows(
                outcome_rows, "session"),
            "closed": len(outcome_rows),
        },
    }
    report["verdict_line"] = _verdict_line(report)
    return report


def measure_records(records, **kw) -> dict:
    """One-shot report over journal records (the same fold the
    live runner runs incrementally)."""
    state = new_state()
    for rec in _rows(records):
        fold_record(state, rec)
    return measure(state, **kw)


def _pct(share) -> str:
    """A share as a percent that never dresses across a
    boundary (census9b): 9999/10000 is 99.99%, never 100%;
    1/10000 is 0.01%, never 0%.  Exact 0/1 keep 0%/100%."""
    f = _stored_number(share)
    if f is None or not math.isfinite(f) \
            or f < 0.0 or f > 1.0:
        # An impossible share is unknown, never dressed
        # as the 0%/100% boundary it overshoots (10b).
        return "?%"
    if f == 0.0:
        return "0%"
    if f == 1.0:
        return "100%"
    pct = f * 100.0
    if pct < 0.01:
        return "<0.01%"
    if pct > 99.99:
        return ">99.99%"
    text = f"{pct:.2f}".rstrip("0").rstrip(".")
    return f"{text}%"


def _verdict_line(report: dict) -> str:
    ev = report["evaluations"]
    if not ev:
        return ("No evaluation recorded yet — session presence, "
                "participation and diversity are all unproven "
                "until the engine evaluates.")
    present = [s for s in report["sessions"]
               if s["session"] in SESSIONS and s["present"]]
    cand = sum(s["candidates"] for s in report["sessions"])
    ordered = sum(s["terminal"]["ordered"]
                  for s in report["sessions"])
    line = (f"Present in {len(present)} of {len(SESSIONS)} "
            f"sessions · {ev} evaluations · {cand} candidates · "
            f"{ordered} ordered")
    if report["absent_sessions"]:
        line += (" · NO evaluation recorded in "
                 + ", ".join(SESSION_PLAIN[s]
                             for s in report["absent_sessions"])
                 + " — presence there is unproven")
    div = report["diversity"]["by_playbook"]
    if div:
        line += (f" · takes behave like {div['effective_n']} "
                 f"equal playbooks (top: {div['top']} "
                 f"{_pct(div['top_share'])})")
    elif cand:
        line += " · candidates fired but nothing ordered yet"
    return line + "."


# ------------------------------------------------------------ rendering


def _sanitize_report(report) -> dict:
    """A renderable report rebuilt from canonical rows: a
    forged report dict (injected verdict text, participation
    999, ordered > candidates, newline names) renders only
    what reconciles, and the verdict line is recomputed."""
    report = _snap(report)
    sessions = []
    seen_sessions = set()
    for row in _rows(report.get("sessions")):
        row = _snap(row)
        name = _plain(row.get("session"))
        if name not in SESSIONS + ("unknown",) \
                or name in seen_sessions:
            continue
        seen_sessions.add(name)
        ev = _count(row.get("evaluations"))
        cand = min(_count(row.get("candidates")), ev)
        terminal_raw = _snap(row.get("terminal"))
        terminal = {b: _count(terminal_raw.get(b))
                    for b in _TERMINAL}
        if sum(terminal.values()) != cand:
            terminal = {b: (cand if b == "unresolved" else 0)
                        for b in _TERMINAL}
        sessions.append({
            "session": name, "plain": SESSION_PLAIN[name],
            "evaluations": ev,
            "playbooks_present": min(
                _count(row.get("playbooks_present")), ev),
            "candidates": cand, "terminal": terminal,
            "participation": (
                terminal["ordered"] / cand if cand else None),
            "present": ev > 0})
    for name in SESSIONS + ("unknown",):
        if name not in seen_sessions:
            sessions.append({
                "session": name, "plain": SESSION_PLAIN[name],
                "evaluations": 0, "playbooks_present": 0,
                "candidates": 0,
                "terminal": {b: 0 for b in _TERMINAL},
                "participation": None, "present": False})
    sessions.sort(key=lambda r: (SESSIONS + ("unknown",)).index(
        r["session"]))
    playbooks = []
    seen_playbooks = set()
    for row in _rows(report.get("playbooks")):
        row = _snap(row)
        name = _token(row.get("name"), "?")
        if name in seen_playbooks:
            continue  # duplicate row never double-renders
        seen_playbooks.add(name)
        ev = _count(row.get("evaluations"))
        cand = min(_count(row.get("candidates")), ev)
        # Class is DERIVED from the row's own counts
        # (census7b): a never-called playbook claiming
        # "ordered" hid its absence from the render.
        terminal_raw = _snap(row.get("terminal"))
        terminal = {b: _count(terminal_raw.get(b))
                    for b in _TERMINAL}
        if not ev:
            cls = "never_called"
        elif not cand:
            cls = "evaluated_never_fired"
        elif sum(terminal.values()) == cand \
                and terminal["ordered"]:
            cls = "ordered"
        else:
            cls = "fired_never_ordered"
        top_code = _token(row.get("top_refusal_code"), None,
                          dots=True)
        playbooks.append({
            "name": name,
            "route": _token(row.get("route"), "unregistered"),
            "class": cls, "evaluations": ev,
            "candidates": cand,
            "top_refusal_code": top_code,
            "top_refusal_n": min(
                _count(row.get("top_refusal_n")), cand)
            if top_code else 0})
    by_class: dict[str, list[str]] = {}
    for row in playbooks:
        by_class.setdefault(row["class"], []).append(row["name"])
    # Denominators reconcile with the rows present
    # (census8b): a present-count of 999 / 999999 registered
    # beside one playbook row is a forged denominator.
    for s in sessions:
        s["playbooks_present"] = min(
            s["playbooks_present"], len(playbooks))
    blind = []
    seen_blind = set()
    for row in _rows(report.get("blind_spots")):
        row = _snap(row)
        if _plain(row.get("kind")) != "fire_blind":
            continue
        session = _plain(row.get("session"))
        if session not in SESSIONS:
            continue
        blind_key = (_token(row.get("playbook"), "?"), session)
        if blind_key in seen_blind \
                or blind_key[0] not in seen_playbooks:
            continue
        seen_blind.add(blind_key)
        blind.append({
            "playbook": blind_key[0],
            "session": session, "kind": "fire_blind",
            "class": "structural"
            if _plain(row.get("class")) == "structural"
            else "statistical"})
    diversity = {}
    div_raw = _snap(report.get("diversity"))
    ordered_total = sum(s["terminal"]["ordered"]
                        for s in sessions)
    top_vocab = {
        "by_playbook": seen_playbooks,
        "by_family": {p["route"] for p in playbooks},
        "by_session": set(SESSIONS + ("unknown",))}
    for axis in ("by_playbook", "by_family", "by_session"):
        d = _snap(div_raw.get(axis))
        total = _count(d.get("total"))
        top_share = _stored_number(d.get("top_share"))
        effective = _stored_number(d.get("effective_n"))
        # Shares must reconcile (census7b): top_share is at
        # least one take, and effective_n = 1/HHI lies
        # between 1/top_share and 1/top_share^2 — a 50% top
        # cannot behave like 100 equal contributors.  The
        # total is the sessions' ordered sum and the top is
        # a row that exists (census8b).
        if not total or total != ordered_total \
                or _token(d.get("top"), "?") \
                not in top_vocab[axis] \
                or top_share is None \
                or not 0.0 < top_share <= 1.0 \
                or top_share < 1.0 / total - 1e-4 \
                or effective is None or effective < 1.0 - 1e-6 \
                or effective > total \
                or effective > 1.0 / (top_share * top_share) \
                * 1.01 + 0.1 \
                or effective < 1.0 / top_share * 0.99 - 0.1:
            diversity[axis] = None
        else:
            diversity[axis] = {
                "total": total,
                "top": _token(d.get("top"), "?"),
                "top_share": top_share,
                "effective_n": effective}
    missed_raw = _snap(report.get("missed"))
    missed_rows = []
    seen_missed = set()
    for row in _rows(missed_raw.get("by_session")):
        row = _snap(row)
        name = _plain(row.get("session"))
        if name not in SESSIONS + ("unknown",) \
                or name in seen_missed:
            continue
        seen_missed.add(name)
        total = _count(row.get("total"))
        cost = _sound_r(row.get("avoidable_cost_r"))
        missed_rows.append({
            "session": name, "plain": SESSION_PLAIN[name],
            "total": total,
            "avoidable": min(_count(row.get("avoidable")),
                             total),
            "avoidable_cost_r": cost if cost is not None
            else 0.0})
    exp_raw = _snap(report.get("expectancy"))
    exp_rows = []
    seen_exp = set()
    for row in _rows(exp_raw.get("by_risk_class")):
        row = _snap(row)
        name = _plain(row.get("name"))
        if name in seen_exp:
            continue
        seen_exp.add(name)
        expectancy = _sound_r(row.get("expectancy"))
        if name not in _EXPECTANCY_VOCAB["risk_class"] \
                and name != "unknown":
            continue
        if expectancy is None or not _count(row.get("closed")):
            continue
        exp_rows.append({
            "name": name, "expectancy": expectancy,
            "closed": _count(row.get("closed"))})
    clean = {
        "evaluations": sum(s["evaluations"] for s in sessions),
        "sessions": sessions,
        "absent_sessions": [
            s["session"] for s in sessions
            if s["session"] in SESSIONS and not s["present"]],
        "playbooks": playbooks,
        "playbooks_by_class": by_class,
        "blind_spots": blind,
        "registered": min(_count(report.get("registered")),
                          len(playbooks)),
        "diversity": diversity,
        "missed": {
            "total": sum(r["total"] for r in missed_rows),
            "by_session": missed_rows},
        "expectancy": {
            "closed": sum(r["closed"] for r in exp_rows),
            "by_risk_class": exp_rows},
    }
    clean["verdict_line"] = _verdict_line(clean)
    return clean


def render_lines(report: dict) -> list[str]:
    """Status-hub block: verdict first, plain words, only rows
    with something to say, zero rows collapsed into one line.
    Census6b: the report is sanitized/recomputed first — a
    forged report cannot inject lines or impossible shares."""
    report = _sanitize_report(report)
    lines = [f"Verdict: {report['verdict_line']}"]
    if not report["evaluations"]:
        return lines
    for s in report["sessions"]:
        if not s["present"]:
            continue
        part = (f" · {_pct(s['participation'])} of candidates "
                "ordered" if s["participation"] is not None
                else " · no candidate constructed")
        lines.append(
            f"  {s['plain']}: {s['evaluations']} evaluations by "
            f"{s['playbooks_present']} playbooks · "
            f"{s['candidates']} candidates · "
            f"{s['terminal']['ordered']} ordered · "
            f"{s['terminal']['refused']} refused{part}")
    if report["absent_sessions"]:
        lines.append(
            "  absent (zero evaluations — presence unproven): "
            + ", ".join(SESSION_PLAIN[s]
                        for s in report["absent_sessions"]))
    by_class = report["playbooks_by_class"]
    fired = [p for p in report["playbooks"]
             if p["class"] == "fired_never_ordered"]
    fired.sort(key=lambda p: -p["candidates"])
    for p in fired[:6]:
        why = (f" — top refusal {p['top_refusal_code']} "
               f"×{p['top_refusal_n']}"
               if p["top_refusal_code"] else "")
        lines.append(
            f"  {p['name']}: fired {p['candidates']}×, never "
            f"ordered{why}")
    if len(fired) > 6:
        lines.append(
            f"  …and {len(fired) - 6} more fired-never-ordered")
    never_fired = by_class.get("evaluated_never_fired") or []
    if never_fired:
        lines.append(
            f"  evaluated, never fired ({len(never_fired)}): "
            + ", ".join(never_fired))
    never_called = by_class.get("never_called") or []
    if never_called:
        lines.append(
            f"  never called ({len(never_called)} of "
            f"{report['registered']} registered): "
            + ", ".join(never_called))
    # Blind spots, collapsed by session: evaluated there but
    # never fired there, while firing elsewhere.  Structural
    # absences (the playbook's own session definition) are
    # counted apart from statistical ones — only the latter
    # are a coverage question.
    blind = [b for b in report.get("blind_spots") or []
             if b["kind"] == "fire_blind"]
    if blind:
        parts = []
        for session in SESSIONS:
            rows = [b for b in blind if b["session"] == session]
            if not rows:
                continue
            stat = [b["playbook"] for b in rows
                    if b["class"] == "statistical"]
            n_struct = len(rows) - len(stat)
            shown = ", ".join(stat[:4])
            if len(stat) > 4:
                # Truncation disclosed, never silent (10b).
                shown += f" +{len(stat) - 4} more"
            part = f"{SESSION_PLAIN[session]} — {shown}" \
                if shown else SESSION_PLAIN[session]
            if n_struct:
                part += f" ({n_struct} structural)"
            parts.append(part)
        lines.append(
            "  blind spots (evaluated, never fired there): "
            + " · ".join(parts))
    div = report["diversity"]
    for axis, label in (("by_family", "family"),
                        ("by_session", "session")):
        d = div.get(axis)
        if d and d["total"] > 1:
            lines.append(
                f"  diversity by {label}: takes behave like "
                f"{d['effective_n']} equal {label}s "
                f"(top {d['top']} {_pct(d['top_share'])} of "
                f"{d['total']})")
    missed = report["missed"]
    if missed["total"]:
        parts = [
            f"{r['plain']} {r['total']}"
            + (f" ({r['avoidable']} avoidable, "
               f"{r['avoidable_cost_r']:+.2f}R)"
               if r["avoidable"] else "")
            for r in missed["by_session"]]
        lines.append("  missed by session: " + " · ".join(parts))
    exp = report["expectancy"]
    if exp["closed"]:
        rows = [f"{r['name']} {r['expectancy']:+.2f}R×{r['closed']}"
                for r in exp["by_risk_class"]]
        lines.append(
            f"  expectancy by risk class ({exp['closed']} "
            "closed): " + " · ".join(rows))
    return lines


# ------------------------------------------------------------ route slice
def _reason(row) -> str:
    """Canonical exit reason: either field saying "open"
    (respelled with case/whitespace/zero-width) means open —
    a junk reason field never hides an open exit_reason and
    counts unfinished work as earnings (census6b)."""
    row = _snap(row)
    values = []
    for key in ("reason", "exit_reason"):
        p = _fold_label(row.get(key))
        if p is None:
            continue
        values.append(p)
    # "still_open" / "open." name an open exit too (census9b);
    # synonym/reversed/encoded open vocabulary too (10b).
    if any(_is_open_label(row.get(key))
           for key in ("reason", "exit_reason")):
        return "open"
    return values[0] if values else ""


def _row_r(row):
    """A candidate row's realized R, or None: junk r is not
    rescued by r_net, and r/r_net contradicting each other
    is not earnings."""
    row = _snap(row)
    r = _sound_r(row.get("r"))
    r_net = _sound_r(row.get("r_net"))
    if r is not None and r_net is not None \
            and abs(r - r_net) > 1e-9:
        return None
    if r is not None:
        return r
    if row.get("r") is None:
        return r_net
    return None


def _clean_bar_share(bar_share) -> dict:
    """Session bar shares in [0, 1] or absent: a string/NaN/
    >1 share judged near-zero blind spots on junk.  Shares
    summing past 1 are an impossible baseline — near-zero is
    then not judged at all (census6b)."""
    bar_share = _snap(bar_share)
    out = {}
    for sess in SESSIONS:
        f = _stored_number(bar_share.get(sess))
        if f is not None and math.isfinite(f) \
                and 1e-12 <= f <= 1.0:
            out[sess] = f
    if sum(out.values()) > 1.0 + 1e-9:
        return {}
    return out


def candidate_sessions(rows) -> dict:
    """One route's candidate rows (signal-web replay shape: time,
    r, reason) split by session through the DST-aware authority —
    where in the day this route actually constructs candidates,
    and what they earned there.  Sessions with no candidate are
    named absent; open rows count as candidates, not earnings."""
    by: dict[str, dict] = {}
    for raw in _rows(rows):
        if not isinstance(raw, dict):
            continue
        row = _snap(raw)
        sess = _session_of_ts(row.get("time"))
        slot = by.setdefault(sess, {
            "session": sess,
            "plain": SESSION_PLAIN.get(sess, sess),
            "candidates": 0, "finished": 0, "total_r": 0.0})
        slot["candidates"] += 1
        # Finished means a sound R was realized: a missing/junk
        # r fabricated a 0R finish, and a respelled " Open "
        # counted unfinished work as earnings (census5a).
        r = _row_r(row)
        if _reason(row) != "open" and r is not None:
            slot["finished"] += 1
            slot["total_r"] += r
    out = []
    for name in SESSIONS + ("unknown",):
        slot = by.get(name) or {
            "session": name, "plain": SESSION_PLAIN[name],
            "candidates": 0, "finished": 0, "total_r": 0.0}
        slot = dict(slot)
        slot["total_r"] = round(slot["total_r"], 2)
        slot["expectancy"] = (round(
            slot["total_r"] / slot["finished"], 3)
            if slot["finished"] else None)
        slot["present"] = slot["candidates"] > 0
        out.append(slot)
    absent = [s["session"] for s in out
              if s["session"] in SESSIONS and not s["present"]]
    total = sum(s["candidates"] for s in out)
    if not total:
        verdict = ("No candidate constructed in any session — "
                   "this route's session coverage is empty.")
    elif absent:
        verdict = (
            f"{total} candidates, none in "
            + ", ".join(SESSION_PLAIN[s] for s in absent)
            + " — the route is blind there on this replay.")
    else:
        verdict = (f"{total} candidates across all "
                   f"{len(SESSIONS)} sessions on this replay.")
    return {"sessions": out, "absent_sessions": absent,
            "candidates": total, "verdict_line": verdict}


#: A cell is near-zero when a playbook with at least this many
#: candidates overall puts fewer than a quarter of its
#: bar-share-expected candidates in the session (pre-declared
#: in the 2026-12-12 blind-spot lane, before measuring).
NEAR_ZERO_MIN_TOTAL = 20
NEAR_ZERO_FRACTION = 0.25


def candidate_matrix(rows, *, registered=(), bar_share=None) -> dict:
    """Session x playbook candidate matrix over replay rows.

    ``rows`` are candidate dicts: playbook, time (or entry_time),
    r (or r_net), reason (or exit_reason; "open" = unfinished,
    counted as a candidate, never as earnings — the
    candidate_sessions construction).  ``registered`` is
    (name, route) pairs; unregistered row playbooks still get
    rows.  ``bar_share`` is the measured share of bars per
    session (the participation baseline a cell is judged
    against); without it, near-zero is not judged.

    Returns per-session totals, per-playbook cells, per-family
    (route) cells, and the blind spots: zero cells for a
    playbook that fires elsewhere, plus near-zero cells,
    each classified structural/statistical with the mechanism
    for structural rows.
    """
    routes = _registered_pairs(registered)
    bar_share = _clean_bar_share(bar_share)

    def _cell():
        return {"candidates": 0, "finished": 0, "total_r": 0.0}

    playbooks: dict[str, dict] = {}
    for raw in _rows(rows):
        if not isinstance(raw, dict):
            continue
        row = _snap(raw)
        name = _token(row.get("playbook"), "?")
        # Two clocks naming different bars (census8b): the
        # session is unknown, never whichever clock the
        # reader happened to pick first.
        stamps = [row.get(k) for k in ("time", "entry_time")
                  if row.get(k) is not None]
        parsed = [_parse_ts(s) for s in stamps]
        if len(stamps) > 1 and (None in parsed
                                or parsed[0] != parsed[1]):
            sess = "unknown"
        elif stamps:
            sess = _session_of_ts(stamps[0])
        else:
            sess = "unknown"
        pb = playbooks.setdefault(name, {
            "name": name,
            "route": routes.get(name, "unregistered"),
            "cells": {s: _cell() for s in SESSIONS + ("unknown",)}})
        cell = pb["cells"][sess]
        cell["candidates"] += 1
        r = _row_r(row)
        if _reason(row) != "open" and r is not None:
            cell["finished"] += 1
            cell["total_r"] += r
    for name, route in routes.items():
        playbooks.setdefault(name, {
            "name": name, "route": route,
            "cells": {s: _cell() for s in SESSIONS + ("unknown",)}})

    def _finish(cell):
        out = dict(cell)
        out["total_r"] = round(out["total_r"], 2)
        out["expectancy"] = (round(
            cell["total_r"] / cell["finished"], 3)
            if cell["finished"] else None)
        return out

    pb_rows = []
    for name in list(routes) + [n for n in playbooks
                                if n not in routes]:
        pb = playbooks[name]
        cells = {s: _finish(c) for s, c in pb["cells"].items()}
        total = sum(c["candidates"] for c in cells.values())
        finished = sum(c["finished"] for c in cells.values())
        total_r = round(sum(c["total_r"] for c in cells.values()), 2)
        pb_rows.append({
            "name": name, "route": pb["route"], "cells": cells,
            "candidates": total, "finished": finished,
            "total_r": total_r,
            "expectancy": (round(total_r / finished, 3)
                           if finished else None),
            "sessions_present": [s for s in SESSIONS
                                 if cells[s]["candidates"]],
        })

    sessions = []
    for session in SESSIONS + ("unknown",):
        cand = sum(p["cells"][session]["candidates"]
                   for p in pb_rows)
        finished = sum(p["cells"][session]["finished"]
                       for p in pb_rows)
        total_r = round(sum(p["cells"][session]["total_r"]
                            for p in pb_rows), 2)
        sessions.append({
            "session": session, "plain": SESSION_PLAIN[session],
            "candidates": cand, "finished": finished,
            "total_r": total_r,
            "expectancy": (round(total_r / finished, 3)
                           if finished else None),
            "playbooks_present": sum(
                1 for p in pb_rows
                if p["cells"][session]["candidates"]),
            "bar_share": bar_share.get(session),
        })

    families: dict[str, dict] = {}
    for p in pb_rows:
        fam = families.setdefault(p["route"], {
            "route": p["route"],
            # Unknown-session candidates belong to the family
            # too: omitting them made family totals lie below
            # the playbook totals they sum (census5a).
            "cells": {s: _cell()
                      for s in SESSIONS + ("unknown",)}})
        for session in SESSIONS + ("unknown",):
            c = p["cells"][session]
            fam["cells"][session]["candidates"] += c["candidates"]
            fam["cells"][session]["finished"] += c["finished"]
            fam["cells"][session]["total_r"] += c["total_r"]
    family_rows = [{
        "route": fam["route"],
        "cells": {s: _finish(c) for s, c in fam["cells"].items()},
    } for fam in families.values()]

    blind = []
    for p in pb_rows:
        if not p["candidates"]:
            continue
        for session in SESSIONS:
            cell = p["cells"][session]
            kind = None
            if not cell["candidates"]:
                kind = "zero"
            elif bar_share.get(session) \
                    and p["candidates"] >= NEAR_ZERO_MIN_TOTAL:
                expected = p["candidates"] \
                    * bar_share[session]
                if expected and cell["candidates"] < max(
                        2.0, NEAR_ZERO_FRACTION * expected):
                    kind = "near_zero"
            if kind is None:
                continue
            cls, mech = _blind_class(p["name"], session)
            blind.append({
                "playbook": p["name"], "route": p["route"],
                "session": session,
                "plain": SESSION_PLAIN[session], "kind": kind,
                "class": cls, "mechanism": mech,
                "candidates": cell["candidates"],
                "candidates_total": p["candidates"],
                "expectancy_elsewhere": p["expectancy"],
            })
    return {"sessions": sessions, "playbooks": pb_rows,
            "families": family_rows, "blind_spots": blind,
            "candidates": sum(p["candidates"] for p in pb_rows)}
