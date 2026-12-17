"""The whole-book EVALUATION instrument (S4 pairing at +4h).

One shared evaluator, extracted from the deleted
execution/range_promotion.py (the §G promotion module): it
grades a route's judged history — per route and arm
(would-take / would-abstain): n paired, hit rate, MEDIAN
realized R — and reads discrimination both ways (a route
whose would-abstains outperform its would-takes reads
INVERTED and can never read ready).  Degenerate-R pairs
are excluded from every statistic and counted beside them.

The dataset is the routes' OWN route-stamped judgment
history only: ``judgment`` records whose judgment block
carries the route stamp (``authority_route``).  The
pre-rework record type "judgment_shadow" is accepted for
old journals.  The evaluation window starts at the route
wiring's deployment, stated on every record: no pre-wiring
history is retroactively evaluated.

Verdicts (per route): ``insufficient_data`` (below the
readable floors), ``not_ready`` (measured and failing:
would-take median R negative, or the discrimination
inverted), ``ready`` (measured, right-way discrimination
on both reads, non-negative would-take median).  A verdict
is a MEASUREMENT only — it grants, promotes, demotes and
changes nothing.  The promotion gate is deleted (owner
order 2026-11-25/27); there is no promotion for a verdict
to recommend.
"""
from __future__ import annotations

import math
import statistics
from datetime import datetime, timezone
from typing import Any

from .judgment_validation import build_pairs
from .playbook_registry import RANGE_SPECS
from .self_audit import JUDGMENT_MAX_AGE_H

#: Judgment record types the evaluator reads: the live type
#: "judgment" and the pre-rework type "judgment_shadow"
#: (old journals on the box still grade).
JUDGMENT_RECORD_TYPES: tuple[str, ...] = (
    "judgment", "judgment_shadow")

#: The judgment route each range playbook's history journals
#: under.  Route name == playbook name (one route per
#: connected path; the journal's judgment records are keyed
#: by playbook).
RANGE_JUDGMENT_ROUTES: dict[str, str] = {
    spec.name: spec.name for spec in RANGE_SPECS}

#: The range playbooks, registry order.
RANGE_PLAYBOOKS: tuple[str, ...] = tuple(RANGE_JUDGMENT_ROUTES)

#: The grading horizon (hours).  The house S4 horizon: the
#: self-audit grades at +4h, build_pairs defaults to it, and
#: the promotion evidence pack's 4h read is the one that held
#: up.  Stated on every record — a verdict without its horizon
#: is not a verdict.
HORIZON_H = 4

#: Paired outcomes required PER ARM before discrimination is
#: readable at all.  Mirrors the house floors (E3 trust earns
#: at >= 20 resolutions; the S4 holdout bar is 20): below it a
#: median is a coin flip wearing a number.
MIN_PAIRED_PER_ARM = 20


#: Standing-state caps (the state file is JSON and rides every
#: S3 save): paired R values kept per arm (medians need the
#: distribution; the cap is 50x the readable floor), pending
#: judgments carried across windows, folded keys remembered so a
#: duplicate journal row can never grade twice.
_R_CAP = 1000
_PENDING_CAP = 500
_KEY_CAP = 4000

VERDICT_INSUFFICIENT = "insufficient_data"
VERDICT_NOT_READY = "not_ready"
VERDICT_READY = "ready"

_WINDOW_BASIS = (
    "route-stamped judgment records only "
    "(judgment.authority_route naming the route).  Records "
    "without the stamp predate the route wiring or belong to "
    "another route and are not evaluated: the window starts "
    "at this wiring's deployment.")


# ------------------------------------------------------------ state

def new_state() -> dict:
    """The standing evaluation state (rides inside the S3
    audit state file, under its own key — the self-audit's
    arrangement)."""
    return {
        "cycles": 0,
        "damaged_cycles": 0,
        "window_start": None,
        "pending": [],
        "folded_keys": [],
        "routes": {},
        "last_snapshot": None,
        "last_journaled": None,
        "last_cycle_bar": None,
    }


def _route_slot(state: dict, playbook: str) -> dict:
    if not isinstance(state["routes"].get(playbook), dict):
        state["routes"].pop(playbook, None)
    slot = state["routes"].setdefault(playbook, {
        "evaluated": 0,
        "take_r": [], "take_hits": 0,
        "abstain_r": [], "abstain_hits": 0,
        "excluded_degenerate_r": 0,
        "duplicate_key_records": 0,
        "unmeasurable_expired": 0,
        "dropped_pending": 0,
    })
    for key in ("take_r", "abstain_r"):
        if not isinstance(slot.get(key), list):
            slot[key] = []
    return slot


def _ts(value) -> Any:
    """Tolerant timestamp parse (the self-audit's rule: an
    unreadable clock is a missing fact, never a guessed one)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(
            value, (str, datetime)):
        return None
    try:
        import pandas as pd

        ts = pd.Timestamp(value)
        if pd.isna(ts):
            return None
        # Naive and aware stamps compared raw raised
        # TypeError into accumulate (judge7c): one clock,
        # UTC, naive read as UTC like everywhere else.
        if ts.tzinfo is None:
            ts = ts.tz_localize(timezone.utc)
        else:
            ts = ts.tz_convert(timezone.utc)
        return ts
    except Exception:  # noqa: BLE001 - unreadable clock
        # Unparseable clock: a missing fact, never a guessed one.
        return None


def _key(ts: str, playbook: str) -> str:
    """One candidate identity: the judged INSTANT plus the
    playbook.  Respelled timestamps ("...Z" vs "...+00:00",
    offsets) are one candidate — the literal-string key
    counted them as two evaluated candidates (judge6c)."""
    stamp = ts if isinstance(ts, str) else ""
    if stamp and len(stamp) <= 128 and ":" in stamp:
        text = stamp.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            stamp = parsed.astimezone(timezone.utc).isoformat()
    return f"{stamp}|{playbook}"


# ------------------------------------------------------------ verdict

def _count(value) -> int:
    # Exact numbers only: "100" string-coerced into a count
    # that cleared floors (judge6c).
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return 0
    if isinstance(value, float) and (
            not math.isfinite(value) or not value.is_integer()):
        return 0
    return min(10 ** 9, max(0, int(value)))


def _finite_rs(r_values) -> list[float]:
    """Only finite numeric R grades; corrupt values are
    absent, never a NaN median that reads ready."""
    out = []
    if isinstance(r_values, (list, tuple)):
        # Stored entries only: a lying list subclass slice
        # minted 20 paired outcomes over one stored value
        # (judge8c).
        _stored = (list.__getitem__(r_values, slice(100000))
                   if isinstance(r_values, list)
                   else tuple.__getitem__(
                       r_values, slice(100000)))
        for v in _stored:
            # Exact bounded R: "5" coerced and 1e308 made a
            # median of +inf that read ready (judge6c).
            if isinstance(v, bool) \
                    or not isinstance(v, (int, float)):
                continue
            f = float(v)
            if math.isfinite(f) and abs(f) <= 1e4:
                out.append(f)
    return out


def _arm(r_values: list, hits: int, *, _raw: bool = False) -> dict:
    values = _finite_rs(r_values)
    n = len(values)
    # Hit is R > 0 by construction (build_pairs): derive it
    # from the retained values.  A stored claim (forged, or
    # stale after the R cap trimmed values without trimming
    # hits) minted hit rates the outcomes never had.
    hits = sum(1 for v in values if v > 0)
    out = {
        "paired": n,
        "hits": hits,
        "hit_rate": (round(hits / n, 4) if n else None),
        "median_r": (round(float(statistics.median(values)), 4)
                     if n else None),
        # Unrounded, for verdict comparisons only: rounding
        # first made a -1e-9 median read 0.00 / ready and
        # hid an abstain median a hair above the take's
        # (judge7c).  Stripped before snapshot output.
        "_median_raw": (float(statistics.median(values))
                        if n else None),
        "_hit_rate_raw": (hits / n if n else None),
    }
    if not _raw:
        out.pop("_median_raw")
        out.pop("_hit_rate_raw")
    return out


def _r(value) -> str:
    return "—" if value is None else f"{float(value):+.2f}R"


def _pct(value) -> str:
    return "—" if value is None else f"{float(value):.0%}"


def verdict_for(slot: dict, *, family: str = "§G"
                ) -> tuple[str, str]:
    """One route's verdict from its accumulated arms — the
    rule, exactly as coded (see the module docstring).

    ``family`` names the route family in the no-candidates
    reason (the range family is §G).  The verdict is a
    measurement only: it grants, promotes, demotes and
    changes nothing — the record, /status and the manifest
    are the whole surface."""
    if not isinstance(slot, dict):
        slot = {}
    evaluated = _count(dict.get(slot, "evaluated"))
    if evaluated == 0:
        return VERDICT_INSUFFICIENT, (
            f"no candidates observed — the {family} route has "
            "journaled no core-evaluated candidates since the "
            "evaluation window opened")
    # Stored values only: a lying dict subclass minted a
    # ready verdict over an empty slot (judge7c).
    if dict.get(slot, "take_r") is not None and \
            dict.get(slot, "take_r") is \
            dict.get(slot, "abstain_r"):
        # The same list object as both arms: one arm's
        # history cannot be the other arm's discrimination
        # evidence — identical medians read "ready" with no
        # abstain outcomes at all (judge8c).
        return VERDICT_INSUFFICIENT, (
            "take and abstain arms alias one list — the "
            "standing state is inconsistent, never ready")
    take = _arm(dict.get(slot, "take_r") or [],
                dict.get(slot, "take_hits") or 0, _raw=True)
    abstain = _arm(dict.get(slot, "abstain_r") or [],
                   dict.get(slot, "abstain_hits") or 0,
                   _raw=True)
    if evaluated < take["paired"] + abstain["paired"]:
        return VERDICT_INSUFFICIENT, (
            "accumulated arms exceed the evaluated count — "
            "the standing state is inconsistent, never ready")
    floor = MIN_PAIRED_PER_ARM
    if take["paired"] < floor or abstain["paired"] < floor:
        return VERDICT_INSUFFICIENT, (
            f"paired outcomes below the readable floor of "
            f"{floor} per arm at +{HORIZON_H}h: would-takes "
            f"{take['paired']}/{floor}, would-abstains "
            f"{abstain['paired']}/{floor} (degenerate-R pairs "
            f"excluded, outcomes still landing are not counted)")
    take_med = float(take["_median_raw"])
    abstain_med = float(abstain["_median_raw"])
    if take_med < 0:
        return VERDICT_NOT_READY, (
            f"measured and failing: would-take median "
            f"{take_med:+.2f}R is negative over "
            f"{take['paired']} paired outcomes — the core's "
            f"takes on this route lose on the typical outcome")
    inverted = abstain_med > take_med \
        or float(abstain["_hit_rate_raw"]) \
        > float(take["_hit_rate_raw"])
    if inverted:
        return VERDICT_NOT_READY, (
            f"measured and failing: INVERTED discrimination — "
            f"would-abstains (median {abstain_med:+.2f}R, hit "
            f"rate {abstain['hit_rate']:.0%}) outperform "
            f"would-takes (median {take_med:+.2f}R, hit rate "
            f"{take['hit_rate']:.0%}); a route whose abstains "
            f"beat its takes can never read ready")
    return VERDICT_READY, (
        f"measured, right-way discrimination on both reads: "
        f"would-takes median {take_med:+.2f}R / hit rate "
        f"{take['hit_rate']:.0%} over {take['paired']} paired, "
        f"would-abstains median {abstain_med:+.2f}R / hit "
        f"rate {abstain['hit_rate']:.0%} over "
        f"{abstain['paired']} paired — a measurement, never "
        f"an action")


def _clean_routes_map(routes_map) -> dict:
    """Playbook -> accepted route stamps, fail-closed.

    None = the range default (the documented default); an
    explicitly empty/junk map is NOT the range map (the old
    ``routes_map or RANGE...`` aliased {} to range grading).
    Keys/values must be exact strings; a value may be a
    tuple/list of stamps — a family playbook's scan history
    stamps its own name, its governing history stamps the
    family route, and both are that route's history."""
    if routes_map is None:
        routes_map = RANGE_JUDGMENT_ROUTES
    if not isinstance(routes_map, dict):
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for playbook, route in routes_map.items():
        if not isinstance(playbook, str) or not playbook:
            continue
        stamps = route if isinstance(route, (tuple, list)) \
            else (route,)
        clean = tuple(dict.fromkeys(
            s for s in stamps if isinstance(s, str) and s))
        if clean:
            out[playbook] = clean
    return out


def _clean_playbooks(playbooks, routes_map: dict) -> tuple:
    if playbooks is None:
        return RANGE_PLAYBOOKS
    if not isinstance(playbooks, (list, tuple)):
        return ()
    return tuple(dict.fromkeys(
        p for p in playbooks if isinstance(p, str) and p))


def snapshot(state: dict, *, routes_map: dict | None = None,
             playbooks: tuple | None = None,
             basis: str | None = None, family: str = "§G"
             ) -> dict:
    """The per-route verdict table, as journaled / rendered /
    manifested.  Every registered route in the map is present —
    absence of data is a stated verdict, never a missing row.

    The keyword parameters let callers grade a different
    playbook→route map, playbook set, window basis and
    verdict voice — the computation is unchanged."""
    routes_map = _clean_routes_map(routes_map)
    playbooks = _clean_playbooks(playbooks, routes_map)
    if not isinstance(state, dict):
        state = {}
    # Stored entries only throughout: a lying state/slot
    # dict's get() minted evaluated=40 over an empty slot
    # while the verdict read stored values (judge8c).
    state = dict(dict.items(state)) if isinstance(
        state, dict) else {}
    routes: dict[str, Any] = {}
    pending_counts: dict[str, int] = {}
    pending = state.get("pending")
    for entry in pending if isinstance(pending, (list, tuple)) \
            else []:
        if not isinstance(entry, dict):
            continue
        pb = dict.get(entry, "playbook")
        if isinstance(pb, str) and pb:
            pending_counts[pb] = pending_counts.get(pb, 0) + 1
    for playbook in playbooks:
        routes_state = state.get("routes")
        slot = dict.get(routes_state, playbook) \
            if isinstance(routes_state, dict) else None
        slot = slot or {}
        if not isinstance(slot, dict):
            slot = {}
        slot = dict(dict.items(slot))
        verdict, reason = verdict_for(slot, family=family)
        stamps = routes_map.get(playbook) or ()
        routes[playbook] = {
            "route": stamps[-1] if stamps else "unregistered",
            "playbook": playbook,
            "authority": "live",
            "evaluated": _count(slot.get("evaluated")),
            "pending_outcomes": pending_counts.get(playbook, 0),
            "take": _arm(slot.get("take_r") or [],
                         slot.get("take_hits") or 0),
            "abstain": _arm(slot.get("abstain_r") or [],
                            slot.get("abstain_hits") or 0),
            "excluded_degenerate_r": _count(
                slot.get("excluded_degenerate_r")),
            "duplicate_key_records": _count(
                slot.get("duplicate_key_records")),
            "unmeasurable_expired": _count(
                slot.get("unmeasurable_expired")),
            "verdict": verdict,
            "verdict_reason": reason,
        }
    return {
        "horizon_h": HORIZON_H,
        "floors": {"min_paired_per_arm": MIN_PAIRED_PER_ARM},
        "window_start": state.get("window_start")
        if isinstance(state.get("window_start"), str)
        and len(state.get("window_start")) <= 128 else None,
        "window_basis": basis or _WINDOW_BASIS,
        "routes": routes,
    }


# ------------------------------------------------------------ accumulate

def _stamped_judgment(row: dict, routes_map: dict | None = None
                      ) -> str | None:
    """The route a journal row belongs to, or None: the row
    must be a judgment record whose judgment block carries
    the route stamp for one of the routes in the map.
    ``routes_map`` is the playbook -> route map; the default
    is the range family's map.  The pre-rework record type
    "judgment_shadow" is accepted for old journals."""
    routes_map = _clean_routes_map(routes_map)
    if not isinstance(row, dict):
        return None
    if row.get("type") not in JUDGMENT_RECORD_TYPES:
        return None
    # Exact strings only: an object whose __str__ returns a
    # registered name/route is not that playbook/route.
    playbook = row.get("playbook")
    if not isinstance(playbook, str):
        return None
    stamps = routes_map.get(playbook)
    if not stamps:
        return None
    judgment = row.get("judgment")
    if not isinstance(judgment, dict):
        return None
    if judgment.get("authority_route") not in stamps:
        return None
    return playbook


def _judgment_row(row: dict) -> dict:
    """The minimal judgment row build_pairs needs, kept in the
    standing state across windows (JSON-shaped)."""
    judgment = row.get("judgment")
    if not isinstance(judgment, dict):
        judgment = {}
    return {
        "type": "judgment",
        "ts": str(row.get("ts") or ""),
        "playbook": str(row.get("playbook") or ""),
        "intended_tf": row.get("intended_tf"),
        "gate_result": row.get("gate_result"),
        "gate_order_result": row.get("gate_order_result"),
        "gate_reason_code": row.get("gate_reason_code"),
        "judgment": {
            "decision": judgment.get("decision"),
            "expected_r": judgment.get("expected_r"),
            "confidence": judgment.get("confidence"),
        },
    }


def accumulate(state: dict, records: list[dict], *,
               now=None, routes_map: dict | None = None,
               playbooks: tuple | None = None,
               basis: str | None = None, family: str = "§G"
               ) -> dict:
    """Fold one journal window into the standing state and
    return the new snapshot.

    Mirrors the self-audit's carry discipline: stamped
    judgments are carried in ``pending`` across windows until
    their +4h reconciliation lands; a judgment whose outcome
    never lands within JUDGMENT_MAX_AGE_H is unmeasurable,
    not pending forever.  Folding is keyed and remembered, so
    re-reading a window (or a duplicated journal row) can
    never grade twice.
    """
    if not isinstance(state, dict):
        state = new_state()
    for key, value in new_state().items():
        state.setdefault(key, value)
    now_ts = _ts(now) if now is not None else None
    clean_map = _clean_routes_map(routes_map)

    if not isinstance(state.get("routes"), dict):
        state["routes"] = {}
    raw_pending = state.get("pending")
    pending = []
    _pending_seen: set[str] = set()
    for e in raw_pending if isinstance(
            raw_pending, (list, tuple)) else []:
        # Carried pending is trusted state: a forged entry
        # for an unregistered playbook graded into a slot
        # the map never named (judge6c).
        if not isinstance(e, dict) \
                or dict.get(e, "playbook") not in clean_map:
            continue
        judged = _ts(dict.get(e, "ts"))
        if judged is None or (now_ts is not None
                              and judged > now_ts):
            continue
        # One candidate, one pending entry: a duplicated
        # carried entry graded the same outcome twice
        # (judge7c restored-state double grade).
        _pkey = _key(str(dict.get(e, "ts") or ""),
                     str(dict.get(e, "playbook") or ""))
        if _pkey in _pending_seen:
            continue
        _pending_seen.add(_pkey)
        pending.append(e)
    pending_keys = {_key(str(e.get("ts") or ""),
                         str(e.get("playbook") or ""))
                    for e in pending}
    raw_folded = state.get("folded_keys")
    folded = set()
    for entry in raw_folded if isinstance(
            raw_folded, (list, tuple)) else []:
        if isinstance(entry, str) and "|" in entry:
            stamp, _, pb = entry.rpartition("|")
            folded.add(_key(stamp, pb))
    fresh: list[dict] = []
    seen_exact: set[tuple] = set()
    for e in pending:
        judgment_e = e.get("judgment")
        if not isinstance(judgment_e, dict):
            judgment_e = {}
        seen_exact.add((
            _key(str(e.get("ts") or ""),
                 str(e.get("playbook") or "")),
            str(judgment_e.get("decision")),
            str(judgment_e.get("expected_r"))))
    records = [r for r in records
               if isinstance(r, dict)] \
        if isinstance(records, (list, tuple)) else []
    for row in records:
        playbook = _stamped_judgment(row, routes_map)
        if playbook is None:
            continue
        judgment = row.get("judgment")
        if not isinstance(judgment, dict):
            judgment = {}
        judged = _ts(row.get("ts"))
        if judged is None or (now_ts is not None
                              and judged > now_ts):
            # Unparseable/future judgment: never carried,
            # never window_start (judge6c year-2999 pending).
            continue
        exact = (_key(str(row.get("ts") or ""), playbook),
                 str(judgment.get("decision")),
                 str(judgment.get("expected_r")))
        if exact in seen_exact:
            # The pack's dedupe: an exact duplicate journal row
            # is not a second candidate.
            continue
        seen_exact.add(exact)
        key = _key(str(row.get("ts") or ""), playbook)
        slot = _route_slot(state, playbook)
        if key in pending_keys or key in folded:
            # A DISTINCT verdict under a key the pairing
            # machinery itself cannot split (h4_generation and
            # h1_refinement can stamp the same tick): counted,
            # never double-graded.
            slot["duplicate_key_records"] = _count(slot.get("duplicate_key_records")) + 1
            continue
        fresh.append(_judgment_row(row))
        pending_keys.add(key)
        slot["evaluated"] = _count(slot.get("evaluated")) + 1
        ts = str(row.get("ts") or "")
        if ts and (state.get("window_start") is None
                   or ts < str(state["window_start"])):
            state["window_start"] = ts

    # S4 pairing over everything carried + this window's rows.
    # First pair wins per key: duplicate-key judgments (counted
    # at intake, never carried) can produce a second pair for
    # the same key out of the raw window rows, and every pair
    # for one key shares the same outcome row by construction
    # (build_pairs keys outcomes on (ts, playbook)) — so the
    # carried/first-seen verdict is the one that grades.
    pairs = build_pairs(pending + fresh + list(records),
                        horizon_h=HORIZON_H)
    resolved: dict[str, dict] = {}
    for pair in pairs:
        key = _key(pair["ts"], pair["playbook"])
        if key in resolved:
            continue
        if pair.get("r_excluded") \
                or pair.get("realized_r") is not None:
            resolved[key] = pair
    # S3-native degenerate marks: a reconciliation row that
    # carries r_excluded itself (its realized_r was never
    # journaled, so build_pairs leaves the pair unresolved) —
    # the exclusion is still the pair's verdict.
    for row in records:
        if row.get("type") != "judgment_reconciliation":
            continue
        if _count(row.get("horizon_h")) != HORIZON_H:
            continue
        if not row.get("r_excluded"):
            continue
        key = _key(str(row.get("judged_ts") or ""),
                   str(row.get("playbook") or ""))
        if key not in resolved:
            resolved[key] = {"ts": str(row.get("judged_ts")
                                      or ""),
                             "playbook": str(
                                 row.get("playbook") or ""),
                             "r_excluded": row.get("r_excluded"),
                             "realized_r": None,
                             "hit": row.get("hit"),
                             "judgment_decision": row.get(
                                 "decision")}

    still_pending: list[dict] = []
    _graded_keys: set[str] = set()
    for entry in pending + fresh:
        key = _key(str(entry.get("ts") or ""),
                   str(entry.get("playbook") or ""))
        if key in _graded_keys:
            continue  # one outcome grades one candidate
        _graded_keys.add(key)
        playbook = str(entry.get("playbook") or "")
        slot = _route_slot(state, playbook)
        pair = resolved.get(key)
        if pair is None:
            judged = _ts(entry.get("ts"))
            if judged is not None and now_ts is not None and (
                    now_ts - judged).total_seconds() \
                    > JUDGMENT_MAX_AGE_H * 3600:
                slot["unmeasurable_expired"] = _count(slot.get("unmeasurable_expired")) + 1
                folded.add(key)
            else:
                still_pending.append(entry)
            continue
        folded.add(key)
        if pair.get("r_excluded"):
            slot["excluded_degenerate_r"] = _count(slot.get("excluded_degenerate_r")) + 1
            continue
        decision = pair.get("judgment_decision")
        if isinstance(pair.get("realized_r"), bool):
            slot["excluded_degenerate_r"] = _count(
                slot.get("excluded_degenerate_r")) + 1
            continue
        try:
            realized = float(pair["realized_r"])
        except (TypeError, ValueError):
            slot["excluded_degenerate_r"] = _count(
                slot.get("excluded_degenerate_r")) + 1
            continue
        if not math.isfinite(realized) or abs(realized) > 1e4:
            slot["excluded_degenerate_r"] = _count(
                slot.get("excluded_degenerate_r")) + 1
            continue
        if decision == "take":
            values = slot["take_r"]
            values.append(realized)
            del values[:-_R_CAP]
            if pair.get("hit") is True:
                slot["take_hits"] = _count(slot.get("take_hits")) + 1
        elif decision == "abstain":
            values = slot["abstain_r"]
            values.append(realized)
            del values[:-_R_CAP]
            if pair.get("hit") is True:
                slot["abstain_hits"] = _count(slot.get("abstain_hits")) + 1
    overflow = len(still_pending) - _PENDING_CAP
    if overflow > 0:
        for entry in still_pending[:overflow]:
            slot = _route_slot(
                state, str(entry.get("playbook") or ""))
            slot["dropped_pending"] = _count(slot.get("dropped_pending")) + 1
            folded.add(_key(str(entry.get("ts") or ""),
                            str(entry.get("playbook") or "")))
        del still_pending[:overflow]
    state["pending"] = still_pending
    folded_list = sorted(folded)
    state["folded_keys"] = folded_list[-_KEY_CAP:]
    return snapshot(state, routes_map=routes_map,
                    playbooks=playbooks, basis=basis,
                    family=family)




def evaluate_records(records: list[dict], *, now=None,
                     routes_map: dict | None = None,
                     playbooks: tuple | None = None) -> dict:
    """One-shot evaluation over a complete record list (an
    exported journal): the same accumulate + snapshot the live
    cycle runs, over a fresh state."""
    state = new_state()
    records = [r for r in records if isinstance(r, dict)] \
        if isinstance(records, (list, tuple)) else []
    if now is None:
        stamps = [ts for r in records
                  if r.get("type") in JUDGMENT_RECORD_TYPES
                  and (ts := _ts(r.get("ts"))) is not None]
        now = max(stamps) if stamps else None
    return accumulate(state, records, now=now,
                      routes_map=routes_map,
                      playbooks=playbooks)
