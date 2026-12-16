"""Coverage-gap CONSUMPTION (MarketSituation Pass 9 —
AMENDMENTS-1 §A6's second half).

Pass 3's book cycle detects blind spots: a situation
configuration (a measured per-TF state, or a cross-TF
relationship kind) that persists uncovered across the
stated window journals ONE ``coverage_gap`` record per
episode (execution/judgment_book.py's CoverageTracker).
Detection alone leaves the fact scattered — one record per
episode, no standing account of which gaps are still open,
how old they are, or whether a gap is the system standing
aside ON PURPOSE versus a hole nobody is watching.

This module is the standing account.  It folds the
``coverage_gap`` records into episodes, adjudicates each
open episode against the LATEST situation and the book's
live scenarios every cycle (an episode closes when its
configuration is covered — reusing judgment_book's own
``configuration_covered`` — or leaves the situation), and
classifies every open gap from the situation's own state:

- ``deliberate_data`` — the situation itself says the read
  is not there: the data-quality gate reads ``halt``, or
  the configuration's timeframe is not ``ready`` in the
  latest situation (or is named in its missing list).  The
  engine does not propose into a market it cannot see;
  that is the fail-closed design working, not a hole.
- ``deliberate_news`` — the situation's activity block
  reports a news blackout: the desk's standing rule is to
  stand aside, and the situation says so.
- ``unwatched`` — no stand-aside fact in the situation
  explains the absence.  This is the class that matters:
  a market configuration the whole book can see and none
  of its families describes.

Classification is read from situation fields, named on
every gap row with the field that decided it — never
guessed, never inferred from the gap's age or shape.  A
classification can change as the situation changes (a gap
that was unwatched becomes deliberate the hour the feed
dies); the current read is what the report states, with
the episode's origin kept beside it.

POSTURE: a gap gets a RESPONSE, never just a report.
execution/gap_response.py answers every open unwatched gap:
it names the missing behaviour, proposes a candidate detector
for it, and evaluates that detector on chronological data; the
outcome rides beside the gap in this record.  A deliberate gap
(data halt / timeframe not ready / news blackout) gets no
detector — the system stands aside there on purpose.  The
response is evidence: no family is spawned, no parameter
moves, no decision reads this record (§G discipline stands —
the response feeds no decision automatically; promotion stays
a separate, governed step).  The cycle host is the unified
self-audit, in the standing arrangement (same windows, same
cadence, same state file, own key).
"""
from __future__ import annotations

import copy
import math

from . import evaluation as _eval
from . import gap_response as _response
from . import judgment_book as _jb

#: Journal record type for one standing coverage report.
RECORD_TYPE = "coverage_report"

CLASS_DELIBERATE_DATA = "deliberate_data"
CLASS_DELIBERATE_NEWS = "deliberate_news"
CLASS_UNWATCHED = "unwatched"

_CLASSIFICATION_BASIS = (
    "each open gap is classified from the LATEST "
    "situation's own fields: deliberate_data when the "
    "data-quality gate reads halt or the configuration's "
    "timeframe is not ready / named missing; "
    "deliberate_news when the activity block reports a "
    "news blackout; otherwise unwatched — no stand-aside "
    "fact in the situation explains the absence")


# ------------------------------------------------------------ state

def new_state() -> dict:
    """The standing state (rides inside the S3 audit state
    file, under its own key): the episode ledger plus the
    journaling bookkeeping."""
    return {
        "cycles": 0,
        "damaged_cycles": 0,
        "episodes": {},
        "episodes_total": 0,
        "closed_total": 0,
        "closed_by_class": {},
        "last_snapshot": None,
        "last_journaled": None,
        "last_cycle_bar": None,
        "responses": {},
    }


# ------------------------------------------------------------ classification

def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _exact_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if abs(value) <= 10 ** 15 else None
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer() and abs(value) <= 10 ** 15:
        return int(value)
    return None


def _count(value) -> int:
    n = _exact_int(value)
    return max(0, n) if n is not None else 0


def _count_or_none(value):
    n = _exact_int(value)
    return n if n is not None and 0 <= n <= 10 ** 12 else None


def _line(value, cap=300) -> str:
    text = "".join(
        ch if ch.isprintable() and ch not in "\u2028\u2029"
        else " " for ch in str(value))
    return " ".join(text.split()).replace("#", "＃")[:cap]


def _clean_situation(situation) -> dict | None:
    """Situation shape the book seams can read: junk sections
    are absent sections, never a crash mid-cycle."""
    if not isinstance(situation, dict):
        return None
    out = dict(situation)
    per_tf = situation.get("per_tf")
    out["per_tf"] = {tf: state for tf, state in per_tf.items()
                     if isinstance(tf, str)
                     and isinstance(state, dict)} \
        if isinstance(per_tf, dict) else {}
    rels = situation.get("relationships")
    out["relationships"] = [r for r in rels if isinstance(r, dict)] \
        if isinstance(rels, (list, tuple)) else []
    return out


def _clean_live(live) -> list[dict]:
    if not isinstance(live, (list, tuple)):
        return []
    return [sc for sc in live if isinstance(sc, dict)]


def _configurations(situation) -> list[dict]:
    try:
        configs = _jb.configurations_of(situation)
    except Exception:  # noqa: BLE001 - unreadable situation is absent
        # A situation the book cannot read presents no
        # configurations this cycle — absent, never a crash.
        return []
    return [c for c in configs if isinstance(c, dict)
            and isinstance(c.get("key"), str)]


def _covered(config, live) -> bool:
    try:
        return _jb.configuration_covered(config, live) is True
    except Exception:  # noqa: BLE001 - unreadable config is uncovered
        return False

def _config_tfs(config: dict) -> list[str]:
    config = _dict(config)
    if config.get("kind") == "relationship":
        return [tf for tf in (config.get("htf"),
                              config.get("ltf"))
                if isinstance(tf, str) and tf]
    tf = config.get("tf")
    return [tf] if isinstance(tf, str) and tf else []


def classify_gap(config: dict, situation: dict | None
                 ) -> tuple[str, str]:
    """One open gap's classification from the situation's
    own state — (class, basis) with the deciding field
    named.  Absent situation: the gap stands as first
    classified (the caller keeps the stored class); this
    function is only called with a situation in hand."""
    situation = _dict(situation)
    dq = _dict(situation.get("data_quality"))
    if dq.get("health") == "halt":
        return CLASS_DELIBERATE_DATA, (
            "data_quality.health is 'halt' — the data "
            "gate has halted market reads (fail-closed); "
            "no family proposes into a halted read")
    per_tf = _dict(situation.get("per_tf"))
    _missing = dq.get("missing")
    missing = [m for m in _missing if isinstance(m, str)] \
        if isinstance(_missing, (list, tuple)) else \
        [_missing] if isinstance(_missing, str) else []
    for tf in _config_tfs(config):
        state = _dict(per_tf.get(tf))
        readiness = state.get("readiness")
        if readiness is not None and readiness != "ready":
            return CLASS_DELIBERATE_DATA, (
                f"per_tf.{_line(tf, 64)}.readiness is "
                f"'{_line(readiness, 64)}' in the latest situation — "
                "the configuration's own timeframe cannot "
                "currently be read")
        if any(m == tf or m.startswith(f"{tf}:")
               for m in missing):
            return CLASS_DELIBERATE_DATA, (
                f"data_quality.missing names {tf} in the "
                "latest situation — the input is absent, "
                "and absent stays absent")
    activity = _dict(situation.get("activity"))
    if activity.get("news_blackout") is True:
        return CLASS_DELIBERATE_NEWS, (
            "activity.news_blackout is true in the latest "
            "situation — the desk stands aside around the "
            "news by its own rule")
    if not _config_tfs(config):
        # No timeframe named: readiness was never read, so
        # the basis must not claim the timeframes are ready.
        return CLASS_UNWATCHED, (
            "the configuration names no timeframe, so no "
            "readiness/missing fact can explain the absence "
            "and no news blackout is reported — unwatched "
            "until a readable configuration adjudicates it")
    return CLASS_UNWATCHED, (
        "no stand-aside fact in the latest situation "
        "(data gate not halted, the configuration's "
        "timeframes ready, no news blackout) explains "
        "the absence — the book can see this configuration "
        "and no family describes it")


def _age_hours(first_seen_ts, now_ts) -> float | None:
    first = _eval._ts(first_seen_ts)
    if first is None or now_ts is None:
        return None
    try:
        hours = (now_ts - first).total_seconds() / 3600.0
    except Exception:  # noqa: BLE001 - corrupt clock is unmeasured
        return None
    # A first-seen stamp in the future is a corrupt clock:
    # age unmeasured, never negative.
    if not math.isfinite(hours) or hours < 0:
        return None
    return round(hours, 2)


# ------------------------------------------------------------ snapshot

def _snapshot(state: dict, *, situation: dict | None,
              live: list[dict] | None, now_ts) -> dict:
    state = _dict(state)
    episodes = _dict(state.get("episodes"))
    open_rows: list[dict] = []
    counts = {CLASS_DELIBERATE_DATA: 0,
              CLASS_DELIBERATE_NEWS: 0, CLASS_UNWATCHED: 0}
    for key in sorted(episodes, key=str):
        if not isinstance(key, str):
            continue
        ep = _dict(episodes[key])
        if ep.get("status") != "open":
            continue
        cls = ep.get("classification")
        if cls not in counts:
            cls = CLASS_UNWATCHED
        counts[cls] += 1
        open_rows.append({
            "config_key": key,
            "label": ep.get("label"),
            "configuration": copy.deepcopy(
                ep.get("configuration")),
            "first_seen_ts": ep.get("first_seen_ts"),
            "fired_ts": ep.get("fired_ts"),
            "age_hours": _age_hours(
                ep.get("first_seen_ts"), now_ts),
            "cycles_at_fire": ep.get("cycles_at_fire"),
            "classification": cls,
            "classification_basis": ep.get(
                "classification_basis"),
        })
    open_rows.sort(key=lambda row: (
        -(row["age_hours"] or 0.0), str(row["config_key"])))
    coverage = None
    situation = _clean_situation(situation)
    if situation is not None:
        configs = _configurations(situation)
        live = _clean_live(live)
        rows = []
        covered_n = 0
        seen_keys = set()
        deduped = []
        for config in configs:   # same key twice: one config
            if config["key"] in seen_keys:
                continue
            seen_keys.add(config["key"])
            deduped.append(config)
        configs = deduped
        for config in configs:
            covering = sorted({
                _line(sc.get("family") or "?", 128) or "?"
                for sc in live
                if _covered(config, [sc])})
            covered = bool(covering)
            covered_n += 1 if covered else 0
            rows.append({
                "key": config["key"],
                "label": config.get("label"),
                "covered": covered, "covered_by": covering})
        coverage = {
            "situation_id": situation.get("situation_id"),
            "configurations": len(configs),
            "covered": covered_n,
            "uncovered": len(configs) - covered_n,
            "rows": rows,
            "live_families": sorted({
                _line(sc.get("family") or "?", 128) or "?"
                for sc in live}),
        }
    return {
        "classification_basis": _CLASSIFICATION_BASIS,
        "coverage": coverage,
        "open_gaps": open_rows,
        "open_by_class": counts,
        # Junk/negative totals are unknown (None), never a
        # clamped fabricated 0; only the three real classes.
        "episodes_total": _count_or_none(
            state.get("episodes_total")),
        "closed_total": _count_or_none(
            state.get("closed_total")),
        "closed_by_class": {
            k: _count_or_none(v) for k, v in
            _dict(state.get("closed_by_class")).items()
            if k in counts},
    }


# ------------------------------------------------------------ the cycle

def cycle(*, state: dict, records: list[dict], now=None,
          situation: dict | None = None,
          live: list[dict] | None = None,
          damaged_lines: int = 0, window: dict | None = None,
          run_id: str | None = None,
          bar: str | None = None,
          situations: list[dict] | None = None,
          window_hours: float = _response.DEFAULT_WINDOW_HOURS
          ) -> dict | None:
    """One coverage cycle (the self-audit's contract): fold
    new ``coverage_gap`` records into episodes, adjudicate
    open episodes against the latest situation + live book,
    answer every open gap (execution/gap_response.py: the
    missing behaviour named, a candidate detector proposed,
    the detector evaluated on chronological data when the
    situation stream is supplied), and return the report
    record when the standing account changed — or None.  The
    FIRST cycle always journals.  A damaged window degrades
    the cycle (counted, nothing folded).  Without a situation
    stream the answers are proposals only (the evaluation
    rides in when the stream is supplied)."""
    if not isinstance(state, dict):
        raise TypeError(
            f"coverage state must be a dict, "
            f"got {type(state).__name__}")
    for key, value in new_state().items():
        state.setdefault(key, value)
    if not isinstance(state.get("episodes"), dict):
        state["episodes"] = {}
    if not isinstance(state.get("responses"), dict):
        state["responses"] = {}
    situation = _clean_situation(situation)
    live = _clean_live(live)
    damaged_n = _count_or_none(damaged_lines)
    if damaged_n is None or damaged_n:
        # Junk damage count is damage unknown: fail closed,
        # fold nothing — never read a torn window as clean.
        state["damaged_cycles"] = _count(
            state.get("damaged_cycles")) + 1
        return None
    now_ts = _eval._ts(now) if now is not None else None
    episodes: dict = state["episodes"]

    # --- fold new gap episodes.
    for row in records if isinstance(records, (list, tuple)) else []:
        if not isinstance(row, dict) \
                or row.get("type") != "coverage_gap":
            continue
        key = row.get("config_key")
        # Respelled whitespace is one configuration, not a
        # phantom second episode beside the first.
        key = " ".join(key.split()) \
            if isinstance(key, str) else ""
        if not key:
            continue
        existing = episodes.get(key)
        if isinstance(existing, dict) \
                and existing.get("status") == "open":
            continue  # one open episode per configuration
        if isinstance(existing, dict) \
                and existing.get("status") == "closed" \
                and str(existing.get("fired_ts")) \
                == str(row.get("ts")) \
                and str(existing.get("first_seen_ts")) \
                == str(row.get("first_seen_ts")):
            continue  # exact re-emit, not a resurrection
        config = copy.deepcopy(_dict(row.get("configuration")))
        classification, basis = (
            classify_gap(config, situation)
            if situation is not None
            else (CLASS_UNWATCHED,
                  ("no situation read accompanied the gap's "
                   "arrival; classified unwatched until a "
                   "situation read adjudicates it")))
        episodes[key] = {
            "status": "open",
            "label": row.get("label"),
            "configuration": config,
            "first_seen_ts": row.get("first_seen_ts"),
            "fired_ts": row.get("ts"),
            "first_situation_id": row.get(
                "first_situation_id"),
            "cycles_at_fire": row.get("cycles"),
            "classification": classification,
            "classification_basis": basis,
        }
        state["episodes_total"] = _count(
            state.get("episodes_total")) + 1

    # --- adjudicate open episodes against the latest read.
    if situation is not None:
        present = {" ".join(config["key"].split()): config
                   for config in _configurations(situation)}
        for key, ep in list(episodes.items()):
            if not isinstance(ep, dict) or ep.get("status") != "open":
                continue
            config = present.get(key)
            if config is None or _covered(config, live):
                ep["status"] = "closed"
                ep["closed_ts"] = str(now) \
                    if now is not None else None
                ep["closed_reason"] = (
                    "configuration covered by a live "
                    "scenario" if config is not None else
                    "configuration left the situation")
                state["closed_total"] = _count(
                    state.get("closed_total")) + 1
                if not isinstance(state.get("closed_by_class"),
                                  dict):
                    state["closed_by_class"] = {}
                by_class = state["closed_by_class"]
                cls = ep.get("classification")
                if cls not in (CLASS_DELIBERATE_DATA,
                               CLASS_DELIBERATE_NEWS,
                               CLASS_UNWATCHED):
                    cls = CLASS_UNWATCHED
                by_class[cls] = _count(by_class.get(cls)) + 1
                continue
            classification, basis = classify_gap(
                _dict(ep.get("configuration")), situation)
            ep["classification"] = classification
            ep["classification_basis"] = basis

    snap = _snapshot(state, situation=situation, live=live,
                     now_ts=now_ts)
    snap["gap_responses"] = _response.cycle_responses(
        state, open_gaps=snap.get("open_gaps") or [],
        situations=situations, window_hours=window_hours)
    state["last_snapshot"] = snap
    state["last_cycle_bar"] = bar
    if snap == state.get("last_journaled"):
        return None
    state["cycles"] = _count(state.get("cycles")) + 1
    # Copies, never aliases: a caller mutating the returned
    # record must not rewrite the standing snapshot or the
    # journaled comparison baseline.
    state["last_journaled"] = copy.deepcopy(snap)
    return {
        "type": RECORD_TYPE, "bar": bar, "run_id": run_id,
        "window": copy.deepcopy(window),
        **copy.deepcopy(snap),
        "note": (
            "Standing coverage account (AMENDMENTS-1 §A6 "
            "consumed): the book's configurations, which "
            "are covered and by whom, and every open "
            "coverage gap with its age and its "
            "classification read from the situation's own "
            "state — and every open gap's RESPONSE "
            "(gap_response): the missing behaviour named, "
            "a candidate detector proposed, the detector "
            "evaluated on chronological data when the "
            "situation stream was supplied.  The response "
            "is evidence: it spawns no family, moves no "
            "parameter and feeds no decision."),
    }


def evaluate_records(records: list[dict], *,
                     situation: dict | None = None,
                     live: list[dict] | None = None,
                     now=None,
                     situations: list[dict] | None = None,
                     window_hours: float
                     = _response.DEFAULT_WINDOW_HOURS) -> dict:
    """One-shot standing account over a complete record
    list: the same fold + adjudication the live cycle
    performs, over a fresh state.  With ``situations`` (the
    journal's situation stream) the open gaps are answered
    with evaluated detectors, not proposals alone."""
    state = new_state()
    records = [r for r in records if isinstance(r, dict)] \
        if isinstance(records, (list, tuple)) else []
    if now is None:
        stamps = [r["ts"] for r in records
                  if r.get("type") == "coverage_gap"
                  and isinstance(r.get("ts"), str) and r["ts"]]
        now = max(stamps) if stamps else None
    cycle(state=state, records=records, now=now,
          situation=situation, live=live,
          situations=situations, window_hours=window_hours)
    return state["last_snapshot"]


# ------------------------------------------------------------ rendering

_CLASS_PLAIN = {
    CLASS_DELIBERATE_DATA: "deliberate (data)",
    CLASS_DELIBERATE_NEWS: "deliberate (news)",
    CLASS_UNWATCHED: "UNWATCHED",
}


def render_lines(state: dict) -> list[str]:
    """The /status block, plain words first: the coverage
    count, then every open gap with its age and class."""
    state = _dict(state)
    snap = _dict(state.get("last_snapshot"))
    if not snap:
        return [("coverage (Pass 9): no coverage cycle has "
                 "run yet — the standing account of covered "
                 "configurations and open gaps lands here "
                 "once the self-audit cycle journals it")]
    lines = []
    coverage = _dict(snap.get("coverage"))
    if coverage:
        cov = _count_or_none(coverage.get("covered"))
        total = _count_or_none(coverage.get("configurations"))
        unc = _count_or_none(coverage.get("uncovered"))
        if cov is None or total is None or unc is None \
                or cov > total or unc != total - cov:
            lines.append(
                "coverage (Pass 9): covered count unknown "
                "(inconsistent coverage snapshot)")
        elif total == 0:
            # Empty evidence is unmeasured, never a clean
            # "0 of 0 covered · 0 uncovered" pass.
            lines.append(
                "coverage (Pass 9): coverage unmeasured "
                "(no configurations in the situation read)")
        else:
            lines.append(
                f"coverage (Pass 9): {cov} "
                f"of {total} situation "
                f"configurations covered by a live scenario · "
                f"{unc} uncovered")
    else:
        lines.append(
            "coverage (Pass 9): no situation read on the "
            "last cycle — coverage of configurations "
            "unmeasured this cycle, gap episodes carried")
    damaged = _count(state.get("damaged_cycles"))
    if damaged:
        lines.append(
            f"  journal damage degraded {damaged} cycle(s) "
            "— those windows were not read, never guessed")
    counts = _dict(snap.get("open_by_class"))
    _gaps = snap.get("open_gaps")
    gaps = []
    _seen_gap_keys = set()
    for g in _gaps if isinstance(_gaps, (list, tuple)) else []:
        if not isinstance(g, dict):
            continue
        gkey = g.get("config_key")
        gkey = " ".join(gkey.split()) \
            if isinstance(gkey, str) else None
        if gkey is not None:
            if gkey in _seen_gap_keys:
                continue  # forged duplicate row: one gap
            _seen_gap_keys.add(gkey)
        gaps.append(g)
    by_class = [_count_or_none(counts.get(k)) for k in (
        CLASS_UNWATCHED, CLASS_DELIBERATE_DATA,
        CLASS_DELIBERATE_NEWS)]
    closed_n = _count_or_none(snap.get("closed_total"))
    episodes_n = _count_or_none(snap.get("episodes_total"))
    if any(v is None for v in by_class) \
            or sum(by_class) != len(gaps):
        class_txt = "class counts unknown"
    else:
        class_txt = (f"{by_class[0]} unwatched, "
                     f"{by_class[1]} deliberate data, "
                     f"{by_class[2]} deliberate news")
    if closed_n is None or episodes_n is None \
            or closed_n > episodes_n:
        closed_txt = "episodes closed so far: unknown"
    else:
        closed_txt = (f"episodes closed so far: "
                      f"{closed_n} of {episodes_n}")
    lines.append(
        f"  open gaps: {len(gaps)} ({class_txt}) · {closed_txt}")
    for gap in gaps:
        age = gap.get("age_hours")
        age_ok = isinstance(age, (int, float)) \
            and not isinstance(age, bool) \
            and math.isfinite(age) and 0 <= age <= 1e6
        age_txt = f"{age:.1f}h old" if age_ok \
            else "age unmeasured"
        cls = gap.get("classification")
        lines.append(
            f"  {_line(gap.get('label') or 'gap', 200)}: "
            f"{_CLASS_PLAIN.get(cls, 'unknown class')}"
            f" · {age_txt}")
        lines.append(
            f"    {_line(gap.get('classification_basis') or '')}")
        response = _dict(snap.get("gap_responses")).get(
            gap.get("config_key")
            if isinstance(gap.get("config_key"), str) else "")
        if isinstance(response, dict):
            lines.append(
                f"    response: {_response_line(response)}")
    return lines


def _response_line(response: dict) -> str:
    """One gap's response in plain words."""
    response = _dict(response)
    status = response.get("status")
    if status == _response.STATUS_STANDING_ASIDE:
        return _line(response.get("reason") or "standing aside")
    if status == _response.STATUS_UNTEMPLATED:
        return _line(response.get("reason") or "no detector yet")
    detector = _dict(response.get("detector"))
    key = _line(detector.get("detector_key") or "detector", 200)
    if status == _response.STATUS_PROPOSED:
        return (f"detector {key} proposed — evaluation "
                "pending (no situation stream supplied)")
    evaluation = _dict(response.get("evaluation"))
    evaluated = _count(evaluation.get("evaluated"))
    if not evaluated:
        return (f"detector {key} — evaluated over "
                f"{_count(evaluation.get('episodes'))} "
                "episodes, none evaluable "
                f"({_count(evaluation.get('excluded_incomplete'))} "
                "incomplete, "
                f"{_count(evaluation.get('excluded_no_reference'))} "
                "no reference)")
    hit_rate = evaluation.get("hit_rate")
    hits = _count_or_none(evaluation.get("hits"))
    rate_ok = isinstance(hit_rate, (int, float)) \
        and not isinstance(hit_rate, bool) \
        and math.isfinite(hit_rate) and 0.0 <= hit_rate <= 1.0 \
        and hits is not None and hits <= evaluated \
        and abs(hit_rate - hits / evaluated) <= 0.0051
    rate_txt = f"{hit_rate:.2f}" if rate_ok else "n/a"
    def _atr(v, sign=0):
        if not (isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v) and abs(v) <= 1e6):
            return "n/a"
        # Favourable excursion cannot average negative,
        # adverse cannot average positive.
        if sign > 0 and v < -0.001 or sign < 0 and v > 0.001:
            return "n/a"
        return f"{v:.2f}"
    return (f"detector {key}: "
            f"{hits if hits is not None and hits <= evaluated else 'unknown'}/{evaluated} "
            f"hit (rate {rate_txt}) · mean "
            f"{_atr(evaluation.get('mean_favourable_atr'), 1)} "
            "ATR favourable, "
            f"{_atr(evaluation.get('mean_adverse_atr'), -1)} "
            "ATR adverse "
            f"over {evaluated} episodes")
