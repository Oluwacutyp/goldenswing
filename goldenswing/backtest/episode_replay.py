"""WS4 — EPISODE REPLAY as full-system acceptance (owner
approval 2026-11-04, missed-move program workstream 4 of 4).

WHAT THIS IS.  An offline acceptance battery: it re-runs
recorded history through the CURRENT engine code — WS1 thesis
revision, WS2 Hot Scalp target planning, WS3 H1 handoff — using
only the information available at each moment, and grades the
whole chain (detection -> arming -> thesis -> handoff ->
trigger -> disposition) against what the live journal proves
was observable at the time.  It is not a backtest strategy and
not a paper loop: it places no orders and talks to no broker.
The runner legs run against a recording null executor (the
same contract the test-suite's fake executor implements); the
setups they register are replay artifacts, never positions.

WHY A DISTINCT HARNESS.  The existing backtest package is
bar-driven strategy simulation over CSV candles (GC=F/OANDA):
it exercises detectors, not the live decision path (Judgment
Core keeper, SetupLifecycleStore, Hot Scalp sleeve), and the
repo holds no bar data for the Nov 3-4 episode at all.  The
evidence tape for these episodes is the owner's live journal
(16,509 records, 2026-10-14 -> 2026-11-04), so the replay is
journal-driven: fixtures under ``episodes/`` are extracted
journal facts (provenance in each file), and every stage
transition in a replay is traceable to a journaled fact or to
a replay-derived record stamped as such.

TIMESTAMP LAW (owner, non-negotiable).  Every forecast record
carries FOUR separate timestamps and a replay decision may
consume a forecast only from its forecast_available_ts:

- forecast_bar_ts: the bar the forecast scores (bar_time;
  ``mtf.score_last_row`` sets bar_time = the last closed H1
  bar's open time).
- forecast_input_cutoff_ts: the last input instant — that
  bar's close (bar_time + 1h on the H1 cadence).  Inputs are
  bars through that close; generated_at as journaled is the
  cadence anchor (bar_time on H1, the D1 anchor date on D1)
  and is reported verbatim as forecast_generated_ts.
- forecast_available_ts: the journal write time (record ts) —
  the first moment any consumer could have seen the forecast.
  A forecast journaled in restart catch-up (the Nov 3 17:00Z
  bar's, written 18:51:56Z) acts from 18:51:56Z, never from
  its bar time.

Reports state as-of-bar results (what the forecast said about
its bar — a hindsight grading view, labeled as such) and
operationally-available results (what a decision at time t
could actually have consumed) SEPARATELY.

DEPLOYMENT RULING.  This battery is acceptance evidence for
the DEMO decision path.  Real-money routing stays forbidden;
safeguards (friction gate, 15% drawdown halt, min-lot floor)
are inputs to the replay, never replay-tunable parameters.
"""
from __future__ import annotations

import copy
import json
import math
import re
import stat
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

EPISODES_DIR = Path(__file__).resolve().parent / "episodes"
EPISODE_NAMES = ("centerpiece", "trend_oct29", "range_oct28")
_FILES = {"centerpiece": "centerpiece.json",
          "trend_oct29": "trend_oct29.json",
          "range_oct28": "range_oct28.json"}


class HindsightError(RuntimeError):
    """A replay consumer tried to use a record before its
    available_ts — the one unforgivable sin of this harness."""


_TS_RE = re.compile(
    r"^([0-9]{4})-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(:[0-9]{2}(\.[0-9]{1,6})?)?"
    r"(Z|([+-])([0-9]{2}):?([0-9]{2}))?$")


def _plain_str(value) -> str | None:
    return str.__str__(value) if isinstance(value, str) else None


def _plain_dict(value) -> dict | None:
    """Underlying dict storage, plain-str keys; respelled
    duplicate keys are ambiguous and absent (bt6a)."""
    if not isinstance(value, dict):
        return None
    out: dict = {}
    for k, v in dict.items(value):
        pk = _plain_str(k) if isinstance(k, str) else k
        try:
            if pk in out:
                return None
        except TypeError:
            return None
        out[pk] = v
    return out


def _plain_items(value) -> list | None:
    if isinstance(value, list):
        return list(list.__iter__(value))
    if isinstance(value, tuple):
        return list(tuple.__iter__(value))
    return None


def _canon(value) -> str:
    """Canonical identity for duplicate detection: respelled
    stamps (``T``/space, ``Z``/``+00:00``) and int/float spellings
    of one number are the SAME journal fact (bt7b) — counting
    them twice double-fed keepers and double-counted chains."""
    def norm(v):
        if isinstance(v, dict):
            plain = _plain_dict(v)
            if plain is None:
                return {"__junk_dict__": repr(v)}
            return {str(k): norm(val) for k, val in plain.items()}
        if isinstance(v, (list, tuple)):
            return [norm(x) for x in _plain_items(v)]
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            num = _num(v)
            if num is None:
                return {"__junk_num__": repr(v)}
            return int(num) if float(num).is_integer() else num
        if isinstance(v, str):
            text = _plain_str(v)
            if _TS_RE.match(text):
                try:
                    return {"__ts__": _ts(text).isoformat()}
                except ValueError:
                    return text
            return text
        return {"__type__": type(v).__name__, "repr": repr(v)}

    try:
        return json.dumps(norm(value), sort_keys=True)
    except (TypeError, ValueError, RecursionError):
        return repr(value)


def _deep_plain(value, _depth=0):
    """Snapshot of JSON-shaped data with lying containers read at
    their underlying storage; anything else is deep-copied once.
    Caller mutation afterwards cannot rewrite the snapshot."""
    if _depth > 64:
        raise ValueError("record nested too deeply")
    if isinstance(value, dict):
        plain = _plain_dict(value)
        if plain is None:
            raise ValueError("record has ambiguous keys")
        return {k: _deep_plain(v, _depth + 1)
                for k, v in plain.items()}
    if isinstance(value, (list, tuple)):
        return [_deep_plain(v, _depth + 1)
                for v in _plain_items(value)]
    if isinstance(value, str):
        return _plain_str(value)
    if isinstance(value, bool) or value is None \
            or type(value) in (int, float):
        return value
    return copy.deepcopy(value)


def _ts(value) -> pd.Timestamp:
    """Strict stamp: Timestamp/datetime/full ISO datetime string
    only.  Epoch numbers, bools, None/NaT, junk and RELATIVE
    strings raise ValueError — "now" used to parse as the wall
    clock (a tape record available whenever it was read), a
    date-only string invented midnight, and a NaT available_ts
    passed ``require`` (NaT comparisons are False)."""
    # bt7b: no respellings — unicode digits, surrounding
    # whitespace/newlines (raw stamp later rendered verbatim),
    # a +00:60 offset pd silently renormalized, sub-microsecond
    # fractions, and years whose +1h arithmetic overflows are
    # all refused, never normalized into a different instant.
    if isinstance(value, str):
        text = _plain_str(value)
        m = _TS_RE.match(text)
        if m is None or not 1970 <= int(m.group(1)) <= 2200:
            raise ValueError(f"unreadable timestamp {value!r}")
        if m.group(5) is not None:
            off_h, off_m = int(m.group(6)), int(m.group(7))
            if off_m >= 60 or off_h > 14 \
                    or (off_h == 14 and off_m > 0):
                raise ValueError(
                    f"unreadable timestamp {value!r}")
        try:
            t = pd.Timestamp(text)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(
                f"unreadable timestamp {value!r}") from exc
    elif isinstance(value, datetime):
        try:
            t = pd.Timestamp(value)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(
                f"unreadable timestamp {value!r}") from exc
    else:
        raise ValueError(  # noqa: TRY004 - named refusal contract
            f"unreadable timestamp {value!r}")
    if pd.isna(t) or not 1970 <= t.year <= 2200:
        raise ValueError(f"unreadable timestamp {value!r}")
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _num(value) -> float | None:
    if isinstance(value, (bool, np.bool_)) \
            or np.ma.isMaskedArray(value) \
            or value is np.ma.masked:
        return None
    try:
        if isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, float):
            v = float.__float__(value)
        elif isinstance(value, (np.integer, np.floating)):
            v = float(value.item())
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _pos_num(value) -> float | None:
    v = _num(value)
    return v if v is not None and v > 0 else None


def _epoch(value) -> float:
    return _ts(value).timestamp()


def _iso(epoch_seconds: float) -> str:
    v = _num(epoch_seconds)
    if v is None:
        raise ValueError("epoch_seconds must be a finite number")
    return pd.Timestamp(v, unit="s", tz="UTC").isoformat()


# ------------------------------------------------------------ the tape

class Tape:
    """Journal facts admitted strictly by available_ts.

    Legs never receive the raw episode: the orchestrator hands
    each leg a view cut at the current replay clock, so a leg
    physically cannot consume a record early.  ``require`` is
    the explicit guard for hand-built consumption points.
    """

    def __init__(self, records: list[dict]):
        items = _plain_items(records)
        if items is None:
            raise ValueError("tape records must be a list of dicts")
        copied = []
        for r in items:
            plain = _plain_dict(r)
            if plain is None or "available_ts" not in plain:
                raise ValueError("tape record lacks available_ts")
            _ts(plain["available_ts"])  # strict: NaT/epoch/junk
            copied.append(_deep_plain(plain))
        # Deep copies both ways: caller mutation after construction
        # (or of a view) must not rewrite the tape's history.
        self._records = sorted(
            copied, key=lambda r: _ts(r["available_ts"]))

    def view(self, at) -> list[dict]:
        clock = _ts(at)
        return [_deep_plain(r) for r in self._records
                if _ts(r["available_ts"]) <= clock]

    def require(self, record: dict, at) -> dict:
        plain = _plain_dict(record)
        if plain is None or "available_ts" not in plain:
            raise ValueError("record lacks available_ts")
        if _ts(plain["available_ts"]) > _ts(at):
            raise HindsightError(
                f"record available {_ts(plain['available_ts'])} "
                f"consumed at {_ts(at)}")
        return _deep_plain(plain)


def load_episode(name: str) -> dict:
    if type(name) is not str or name not in _FILES:
        raise ValueError(f"unknown episode {name!r}")
    path = EPISODES_DIR / _FILES[name]
    # bt7b: the fixture path itself is untrusted shape — a
    # symlink read a secret JSON outside episodes/, a FIFO hung
    # the battery forever, NaN/Infinity constants parsed as
    # floats.  Regular file, inside the episodes dir, bounded.
    try:
        st = path.lstat()
    except OSError as exc:
        raise ValueError(
            f"episode {name!r} fixture unreadable") from exc
    if not stat.S_ISREG(st.st_mode) or st.st_size > 5_000_000 \
            or path.resolve().parent != EPISODES_DIR.resolve():
        raise ValueError(
            f"episode {name!r} fixture is not a regular "
            "episodes file")

    def _no_dup_keys(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(
                    f"episode {name!r} fixture has duplicate "
                    f"key {k!r} (respelled duplicate)")
            out[k] = v
        return out

    def _no_constants(token):
        raise ValueError(
            f"episode {name!r} fixture carries non-JSON "
            f"constant {token!r}")

    try:
        ep = json.loads(
            path.read_bytes().decode("utf-8-sig"),
            object_pairs_hook=_no_dup_keys,
            parse_constant=_no_constants)
    except (OSError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError(
            f"episode {name!r} fixture unreadable") from exc
    if not isinstance(ep, dict):
        raise ValueError(  # noqa: TRY004 - named refusal contract
            f"episode {name!r} fixture is not an object")
    return ep


def _row(episode: str, subject: str, stage: str, ts: str,
         source: str, detail: str) -> dict:
    return {"episode": episode, "subject": subject, "stage": stage,
            "ts": ts, "source": source, "detail": detail}


# ------------------------------------------------- forecast / law leg

def forecast_records(ep: dict) -> list[dict]:
    """The episode's journaled forecasts with the four
    timestamps separated (timestamp law).

    Corrupt records are absent, never graded: a string close, an
    inf/out-of-range up-rank, alert_fired="false" (bool() reads
    True), an unparseable generated_at, or availability before
    the input cutoff (bar close) used to pass as journal fact."""
    out = []
    ep = _plain_dict(ep)
    if ep is None:
        return out
    raw = _plain_items(ep.get("forecasts"))
    if raw is None:
        return out
    seen: set = set()
    for f0 in raw:
        f = _plain_dict(f0)
        if f is None:
            continue
        cadence = f.get("cadence")
        close = _pos_num(f.get("close"))
        horizons = f.get("horizons")
        alert = f.get("alert_fired", False)
        cadence = _plain_str(cadence)
        horizons = _plain_dict(horizons)
        if cadence not in ("H1", "D1") \
                or close is None or horizons is None \
                or not isinstance(alert, bool) \
                or not isinstance(f.get("generated_at"), str):
            continue
        clean_horizons = {}
        bad = False
        for key, val0 in horizons.items():
            # horizon keys are canonical hour counts ("024" is a
            # respelled duplicate of "24"); ranks are percentiles
            val = _plain_dict(val0)
            pkey = _plain_str(key) if isinstance(key, str) else None
            if val is None or pkey is None \
                    or not pkey.isascii() or not pkey.isdigit() \
                    or str(int(pkey)) != pkey \
                    or not 1 <= int(pkey) <= 10000 \
                    or pkey in clean_horizons:
                bad = True
                break
            entry = {}
            if not val:
                bad = True  # empty horizon entry is not a rank
                break
            for k2, v2 in val.items():
                num = _num(v2)
                if _plain_str(k2) not in ("up", "dn") \
                        or num is None or not 0.0 <= num <= 100.0:
                    bad = True
                    break
                entry[_plain_str(k2)] = num
            if bad:
                break
            clean_horizons[pkey] = entry
        if bad or _num((clean_horizons.get("24") or {}).get("up")) is None:
            continue
        try:
            bar = _ts(f.get("bar_time"))
            avail = _ts(f.get("journal_ts"))
            generated = _ts(f.get("generated_at"))
        except ValueError:
            continue
        # Timestamp law ordering: inputs run through the bar close
        # (cutoff), so availability before the cutoff is hindsight
        # dressed as a journal fact; generation after availability
        # is equally impossible.
        if avail < bar + pd.Timedelta(hours=1) or generated > avail:
            continue
        identity = (cadence, bar.isoformat(), avail.isoformat(),
                    _canon(clean_horizons), close, alert)
        if identity in seen:
            continue  # exact duplicate journal fact counts once
        seen.add(identity)
        out.append({
            "cadence": cadence,
            "forecast_bar_ts": bar.isoformat(),
            "forecast_input_cutoff_ts": (bar + pd.Timedelta(hours=1)).isoformat(),
            "forecast_generated_ts": _plain_str(f["generated_at"]),
            "forecast_available_ts": avail.isoformat(),
            "close": close,
            "horizons": clean_horizons,
            "alert_fired": alert,
            "available_ts": avail.isoformat()})
    # Conflicting duplicates: same cadence/bar/availability but
    # different close/ranks/alert is an ambiguous journal fact —
    # both spellings are absent, never double-graded (bt7b).
    by_key: dict = {}
    for rec in out:
        key = (rec["cadence"], rec["forecast_bar_ts"],
               rec["forecast_available_ts"])
        by_key.setdefault(key, set()).add(
            (_canon(rec["horizons"]), rec["close"],
             rec["alert_fired"]))
    return [rec for rec in out
            if len(by_key[(rec["cadence"],
                           rec["forecast_bar_ts"],
                           rec["forecast_available_ts"])]) == 1]

def forecast_leg(ep: dict) -> tuple[list[dict], dict]:
    """Timestamp-law accounting for every journaled forecast,
    plus the centerpiece's as-of-bar vs operationally-available
    grading of the 17:00Z bar — the forecast that called the
    rally."""
    rows: list[dict] = []
    facts: dict = {"forecasts": forecast_records(ep)}
    ep = _plain_dict(ep)
    if ep is None:
        return rows, facts
    try:
        win_start = _ts((ep.get("window") or {}).get("start"))
    except ValueError:
        return rows, facts
    ep_name = ep.get("name") if isinstance(ep.get("name"), str) else "?"
    for rec in facts["forecasts"]:
        if _ts(rec["forecast_available_ts"]) < win_start:
            continue  # stream context before the window; facts keep all
        rows.append(_row(
            ep_name, f"forecast {rec['cadence']} bar {rec['forecast_bar_ts']}",
            "forecast_journaled", rec["forecast_available_ts"], "journal",
            f"bar {rec['forecast_bar_ts']} · inputs through "
            f"{rec['forecast_input_cutoff_ts']} · generated (as journaled) "
            f"{rec['forecast_generated_ts']} · available "
            f"{rec['forecast_available_ts']} · 24h up-rank "
            f"{rec['horizons']['24']['up']:.4f}"))
    tape = Tape(facts["forecasts"])
    center = next((r for r in facts["forecasts"]
                   if r["forecast_bar_ts"].startswith("2026-11-03T17:00")
                   and r["cadence"] == "D1"), None)
    if center is not None:
        avail = center["forecast_available_ts"]
        facts["centerpiece_forecast"] = center

        def _holds(view: list[dict]) -> bool:
            return any(v["forecast_available_ts"] == avail
                       and v["cadence"] == center["cadence"]
                       for v in view)

        facts["visible_at_bar_time"] = _holds(
            tape.view(center["forecast_bar_ts"]))
        facts["visible_at_1852"] = _holds(
            tape.view("2026-11-03T18:52:00+00:00"))
        facts["visible_at_scan_0600"] = _holds(
            tape.view("2026-11-04T06:00:00+00:00"))
        recon = next(
            (r for r in (ep.get("forecast_reconciliations")
                         if isinstance(
                             ep.get("forecast_reconciliations"),
                             (list, tuple)) else [])
             if isinstance(r, dict)
             and isinstance(r.get("bar_time"), str)
             and r["bar_time"].startswith("2026-11-03 17:00")), None)
        h24 = center["horizons"]["24"]["up"]
        h12 = _num((center["horizons"].get("12") or {}).get("up"))
        claim = f"24h up-rank {h24}"
        if h12 is not None:
            claim += f", 12h up-rank {h12}"
        claim += " (side: up)" if h24 >= 50 else " (side: down)"
        horizon_12 = (recon or {}).get("horizon_12")
        if not isinstance(horizon_12, dict):
            horizon_12 = {}
        facts["as_of_bar"] = {
            "claim": claim,
            "realized_12h_run_up": _num(horizon_12.get("run_up")),
            "realized_12h_ret_pct": _num(horizon_12.get("ret_pct")),
            "reconciled_ts": (recon or {}).get("journal_ts")
            if isinstance((recon or {}).get("journal_ts"), str)
            else None}
        facts["operational"] = {
            "available_from": avail,
            "bar_close_at_availability": center["close"],
            "hours_available_before_0600_scan":
                round((_ts("2026-11-04T06:00:00+00:00") - _ts(avail)).total_seconds() / 3600.0, 2),
            "note": "E3 doctrine keeps forecasts evidence-only (journal-only "
                    "until live calibration earns weight) — availability is "
                    "graded as evidence the system HELD, not as a signal it "
                    "was obliged to trade."}
        rows.append(_row(
            ep_name, "forecast D1 bar 2026-11-03T17:00:00+00:00",
            "availability_window", avail, "replay-derived",
            f"NOT consumable at bar time (journaled in restart catch-up); "
            f"operationally available from {avail} — "
            f"{facts['operational']['hours_available_before_0600_scan']}h "
            f"before the 2026-11-04 06:00Z scan"))
    return rows, facts


# ------------------------------------------------------- thesis leg

def thesis_leg(ep: dict) -> tuple[list[dict], dict]:
    """WS1: one current-code ThesisKeeper fed the journaled
    assessment stream + contemporaneous price facts, in tape
    order.  The live journal's keeper was per-run (three
    restarts each re-created the bearish thesis and none ever
    revised it); the replay keeper persists, as the current
    code's does across a single run's cycles.

    Cycles and gate probes interleave chronologically: a probe
    sees only assessments at or before its own timestamp (probes
    used to run against the FINAL keeper state — hindsight), and
    an unsorted cycle list replays in tape order, not list order.
    Corrupt cycles/probes are absent, never fed to the keeper."""
    from goldenswing.execution.judgment_thesis import (
        ThesisConfig, ThesisKeeper)

    rows: list[dict] = []
    keeper = ThesisKeeper(ThesisConfig())
    events: list[dict] = []
    gates: list[dict] = []
    ep = _plain_dict(ep)
    if ep is None:
        return rows, {"events": events, "gates": gates,
                      "status": keeper.status(), "live_events": []}
    ep_name = ep.get("name") if isinstance(ep.get("name"), str) else "?"

    def _clean_cycles():
        raw = _plain_items(ep.get("thesis_cycles"))
        out = []
        if raw is None:
            return out
        seen = set()
        for cyc0 in raw:
            cyc = _plain_dict(cyc0)
            if cyc is None \
                    or _plain_dict(cyc.get("assessment")) is None:
                continue
            identity = _canon(cyc)
            if identity in seen:
                continue  # exact duplicate cycle replays once
            seen.add(identity)
            try:
                ts = _ts(cyc.get("record_ts"))
            except ValueError:
                continue
            price = cyc.get("price")
            if price is not None and _pos_num(price) is None:
                continue
            out.append((ts, cyc))
        return sorted(out, key=lambda x: x[0])

    def _clean_probes():
        raw = _plain_items(ep.get("gate_probes"))
        out = []
        if raw is None:
            return out
        seen = set()
        for probe0 in raw:
            probe = _plain_dict(probe0)
            if probe is None \
                    or not _plain_str(probe.get("playbook")) \
                    or isinstance(probe.get("direction"), bool) \
                    or type(probe.get("direction")) is not int \
                    or probe.get("direction") not in (1, -1) \
                    or _pos_num(probe.get("entry")) is None:
                continue
            identity = _canon(probe)
            if identity in seen:
                continue
            seen.add(identity)
            try:
                ts = _ts(probe.get("ts"))
            except ValueError:
                continue
            out.append((ts, probe))
        return sorted(out, key=lambda x: x[0])

    steps = [(ts, 0, cyc) for ts, cyc in _clean_cycles()] + \
        [(ts, 1, probe) for ts, probe in _clean_probes()]
    # cycles before probes at the same instant: the assessment at
    # time t is available to a gate decision at time t
    steps.sort(key=lambda x: (x[0], x[1]))
    for _step_ts, kind, item in steps:
        if kind == 1:
            probe = item
            verdict = keeper.gate_check(
                playbook=probe["playbook"],
                direction=probe["direction"],
                entry=float(probe["entry"]), ts=_epoch(probe["ts"]))
            gates.append({"ts": probe["ts"],
                          "playbook": probe["playbook"],
                          "direction": probe["direction"],
                          "entry": probe["entry"],
                          "note": probe.get("note"),
                          "verdict": verdict})
            rows.append(_row(
                ep_name, f"gate {probe['playbook']}", "gate_check",
                probe["ts"], "replay-derived",
                f"verdict={verdict.get('verdict')} thesis_id="
                f"{verdict.get('thesis_id')} — {probe.get('note') or ''}"))
            continue
        cyc = item
        evs = keeper.update(
            _deep_plain(cyc["assessment"]),
            ts=_epoch(cyc["record_ts"]),
            candidate=_deep_plain(cyc.get("candidate")),
            playbook=cyc.get("playbook")
            if isinstance(cyc.get("playbook"), str) else "",
            price=cyc.get("price"))
        for ev in evs:
            stamped = dict(ev)
            stamped["source"] = "replay-derived"
            stamped["record_ts"] = cyc["record_ts"]
            events.append(stamped)
            rows.append(_row(
                ep_name, f"thesis {ev.get('thesis_id') or ''}",
                str(ev.get("event")), cyc["record_ts"],
                "replay-derived",
                str(ev.get("reason") or "")[:220]))
        if not evs:
            rows.append(_row(
                ep_name, "thesis", "cycle_no_event",
                cyc["record_ts"], "replay-derived",
                f"assessment consumed (winner "
                f"{cyc['assessment'].get('winner')} p="
                f"{cyc['assessment'].get('winner_p')}); keeper "
                f"journaled no transition — live journal recorded "
                f"'{cyc.get('journal_event')}' for this cycle in run "
                f"{cyc.get('run_id')}"))
    live = ep.get("live_thesis_journal")
    facts = {"events": events, "gates": gates,
             "status": keeper.status(),
             "live_events": _deep_plain(live)
             if isinstance(live, (list, tuple)) else []}
    return rows, facts

# ------------------------------------------------------ handoff leg

class _ReplayExecutor:
    """Recording null executor for the offline harness — the
    same contract as the test-suite fake (orders are recorded,
    never sent anywhere)."""

    def __init__(self):
        from goldenswing.execution.risk import gold_spec
        self._spec = gold_spec()
        self.orders: list[dict] = []
        self._ticket = 9000
        self._positions: list = []

    def symbol_spec(self, symbol):
        return self._spec

    def positions(self, symbol=None):
        # copies: caller mutation of a handed-out Position used
        # to rewrite the executor's live state (bt7b aliasing)
        return [copy.copy(p) for p in self._positions]

    def place_order(self, request):
        from goldenswing.execution.executor import OrderResult, Position
        # A recording executor that fills junk and lies about
        # close/modify fabricates replay dispositions (bt6a).
        # Every attribute is read ONCE into a snapshot: a TOCTOU
        # request flipping volume/magic after validation must
        # not change what was validated (bt7b).
        direction = getattr(request, "direction", None)
        volume = _pos_num(getattr(request, "volume", None))
        price = _pos_num(getattr(request, "entry_ref", None)) \
            or _pos_num(getattr(request, "order_price", None))
        sl = _pos_num(getattr(request, "stop_loss", None))
        tp = _pos_num(getattr(request, "take_profit", None))
        symbol = _plain_str(getattr(request, "symbol", None))
        alert_id = getattr(request, "alert_id", None)
        magic = getattr(request, "magic", None)
        dust = max(1e-7, (price or 0.0) * 1e-10)
        if isinstance(direction, bool) \
                or type(direction) is not int \
                or direction not in (1, -1) \
                or volume is None or volume > 100.0 \
                or price is None or not symbol \
                or not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", symbol) \
                or not (alert_id is None
                        or type(alert_id) in (str, int)) \
                or not (magic is None or type(magic) is int) \
                or (sl is not None
                    and (price - sl) * direction <= dust) \
                or (tp is not None
                    and (tp - price) * direction <= dust):
            return OrderResult(
                False, message="replay executor refused junk order",
                reason_code="replay.junk_order")
        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "alert_id": alert_id})
        self._positions.append(Position(
            ticket=self._ticket, symbol=symbol,
            direction=direction, volume=volume,
            entry_price=price, sl=sl, tp=tp,
            magic=magic, alert_id=alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=price, volume=volume)

    def _find(self, ticket):
        for pos in self._positions:
            if pos.ticket == ticket:
                return pos
        return None

    def modify_sl(self, ticket, sl, tp=None):
        from goldenswing.execution.executor import OrderResult
        pos = self._find(ticket)
        sl_f = _pos_num(sl)
        tp_f = _pos_num(tp) if tp is not None else None
        dust = max(1e-7, (pos.entry_price if pos else 0.0) * 1e-10)
        # validate BOTH legs before mutating either: a refused
        # modify used to leave the new SL applied (bt7b)
        if pos is None or sl_f is None or (
                pos.entry_price - sl_f) * pos.direction <= dust \
                or (tp is not None and (tp_f is None or (
                    tp_f - pos.entry_price) * pos.direction
                    <= dust)):
            return OrderResult(
                False, ticket=ticket,
                message="replay modify refused",
                reason_code="replay.modify_refused")
        pos.sl = sl_f
        if tp is not None:
            pos.tp = tp_f
        return OrderResult(True, ticket=ticket)

    def cancel_pending(self, ticket):
        from goldenswing.execution.executor import OrderResult
        pos = self._find(ticket)
        if pos is None:
            return OrderResult(
                False, ticket=ticket,
                message="replay cancel: unknown ticket",
                reason_code="replay.unknown_ticket")
        self._positions.remove(pos)
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        from goldenswing.execution.executor import OrderResult
        pos = self._find(ticket)
        if pos is None:
            return OrderResult(
                False, ticket=ticket,
                message="replay close: unknown ticket",
                reason_code="replay.unknown_ticket")
        if volume is not None:
            vol = _pos_num(volume)
            if vol is None or vol > pos.volume + 1e-12:
                return OrderResult(
                    False, ticket=ticket,
                    message="replay close volume refused",
                    reason_code="replay.close_volume")
            if vol < pos.volume - 1e-12:
                pos.volume = pos.volume - vol
                return OrderResult(True, ticket=ticket,
                                   volume=vol)
        self._positions.remove(pos)
        return OrderResult(True, ticket=ticket,
                           volume=pos.volume)


class _ReplayPB:
    session_scope = "any"
    hunting_ground = SimpleNamespace(excluded=[], bonuses={})

    def __init__(self, name, sig):
        self.name = name
        self._sig = sig

    def live_signal(self, states, t, df=None):
        return [self._sig]

    def check_live_signal(self, signal, ctx):
        return True, ""


def _replay_runner(workdir: Path):
    from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
    cfg = MT5RunnerConfig(
        journal_path=workdir / "mt5_journal.jsonl",
        risk_state_path=workdir / "mt5_risk.json",
        kill_switch_path=workdir / "mt5_KILL",
        news_pause_enabled=False)
    feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0,
                               "trade_mode": 0, "login": 123456,
                               "connected": True},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0)
    runner = MT5Runner(cfg, feed=feed, executor=_ReplayExecutor())
    runner._send_alert = lambda *a, **k: None
    runner._build_chart = lambda *a, **k: (None, None)
    return runner


def _count(value, label: str) -> int:
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(  # noqa: TRY004 - named refusal contract
            f"{label} must be a positive int")
    if isinstance(value, int):
        n = int.__int__(value)
    elif isinstance(value, np.integer):
        n = int(value.item())
    else:
        raise ValueError(  # noqa: TRY004 - named refusal contract
            f"{label} must be a positive int")
    if not 1 <= n <= 100000:
        raise ValueError(f"{label} must be a positive int")
    return n


def _flat_frame(anchor: float, last_bar_ts: str, final_close: float,
                bars: int = 35) -> pd.DataFrame:
    anchor_f, final_f = _pos_num(anchor), _pos_num(final_close)
    if anchor_f is None or anchor_f <= 1.0 or final_f is None:
        raise ValueError("flat frame anchor/final_close must be "
                         "positive prices (anchor above its 1pt band)")
    anchor, final_close = anchor_f, final_f
    bars = _count(bars, "bars")
    idx = pd.date_range(end=_ts(last_bar_ts), periods=bars,
                        freq="1h")
    rows = [(anchor, anchor + 1.0, anchor - 1.0, anchor + 0.5)] * (bars - 1)
    rows.append((anchor + 0.5, max(anchor + 1.0, final_close),
                 min(anchor - 1.0, final_close), final_close))
    return pd.DataFrame(rows, index=idx,
                        columns=["open", "high", "low", "close"])


def _tape_bar(fact: dict) -> pd.DataFrame:
    """One H1 bar for an upkeep step: the journaled close fact,
    stamped with the bar it closes (fact time floored to the
    hour, minus one bar)."""
    if not isinstance(fact, dict):
        raise ValueError(  # noqa: TRY004 - named refusal contract
            "tape fact must be a dict")
    bar_ts = _ts(fact.get("ts")).floor("1h") - pd.Timedelta(hours=1)
    close = _pos_num(fact.get("close"))
    if close is None:
        raise ValueError("tape fact close must be a positive price")
    return pd.DataFrame(
        [(close, close, close, close)], index=[bar_ts],
        columns=["open", "high", "low", "close"])


def handoff_leg(ep: dict, workdir: Path) -> tuple[list[dict], dict]:
    """WS3: every journaled H1 scan candidate of the window is
    re-driven through the current sweep path into the
    SetupLifecycleStore, then upkeep walks the journal price
    tape until each instance reaches a named terminal."""
    from goldenswing.execution import setup_lifecycle as slc

    rows: list[dict] = []
    ep = _plain_dict(ep)
    if ep is None:
        return rows, {"finals": {}, "orders_placed": 0}
    runner = _replay_runner(workdir)
    store = runner._setup_store
    def _readable_cand(c):
        c = _plain_dict(c)
        if c is None or not _plain_str(c.get("playbook")) \
                or _plain_dict(c.get("candidate")) is None:
            return False
        cand = _plain_dict(c["candidate"])
        entry = _pos_num(cand.get("entry"))
        stop = _pos_num(cand.get("stop"))
        targets = cand.get("targets")
        score = _num(cand.get("score"))
        target_items = _plain_items(targets)
        if type(cand.get("direction")) is not int \
                or cand.get("direction") not in (1, -1) \
                or entry is None or stop is None \
                or score is None or not 0.0 <= score <= 101.0 \
                or target_items is None \
                or any(_pos_num(t) is None for t in target_items) \
                or any((_pos_num(t) - entry) * cand["direction"]
                       <= 0 for t in target_items) \
                or (cand["direction"] == 1 and not stop < entry) \
                or (cand["direction"] == -1 and not stop > entry):
            return False
        try:
            eval_ts = _ts(c.get("eval_ts"))
            last_bar = _ts(c.get("last_bar_ts"))
        except ValueError:
            return False
        # the scan evaluates the CLOSED last bar: eval before that
        # bar's close (last_bar + 1h) consumed a bar still forming
        return eval_ts >= last_bar + pd.Timedelta(hours=1)

    def _readable_fact(f):
        f = _plain_dict(f)
        if f is None or _pos_num(f.get("close")) is None:
            return False
        try:
            _ts(f.get("ts"))
        except ValueError:
            return False
        return True

    raw_cands = _plain_items(ep.get("scan_candidates")) or []
    cand_seen: set = set()
    cands = []
    for c0 in raw_cands:
        c = _plain_dict(c0)
        if c is None or not _readable_cand(c):
            continue
        c["candidate"] = _plain_dict(c["candidate"])
        identity = _canon(c)
        if identity in cand_seen:
            continue  # exact duplicate candidate registers once
        cand_seen.add(identity)
        cands.append(c)
    cands.sort(key=lambda c: _ts(c["eval_ts"]))
    raw_tape = _plain_items(ep.get("price_tape")) or []
    fact_by_ts: dict = {}
    conflict_ts: set = set()
    for f0 in raw_tape:
        f = _plain_dict(f0)
        if f is None or not _readable_fact(f):
            continue
        key = _ts(f["ts"]).isoformat()
        if key in fact_by_ts and _pos_num(
                fact_by_ts[key]["close"]) != _pos_num(f["close"]):
            conflict_ts.add(key)  # conflicting closes: ambiguous
        else:
            fact_by_ts.setdefault(key, f)
    tape_facts = sorted(
        [f for k, f in fact_by_ts.items() if k not in conflict_ts],
        key=lambda f: _ts(f["ts"]))
    live = _plain_dict(ep.get("live_setup")) or {}
    finals: dict[str, dict] = {}
    seen_stages: dict[str, str] = {}

    def note_transitions(step_ts: str):
        for s in _all_setups(store):
            if seen_stages.get(s.setup_id) != s.stage:
                seen_stages[s.setup_id] = s.stage
                rows.append(_row(
                    ep.get("name") or "?", s.setup_id, s.stage, step_ts,
                    "replay-derived",
                    f"{s.playbook} dir {s.direction} entry {s.entry_ref} "
                    f"stop {s.invalidation} — store stage after step"))

    # one chronological pass: registrations and upkeep facts
    # interleaved by time, exactly as the live cycles ran
    steps: list[tuple[pd.Timestamp, str, dict]] = []
    for cand in cands:
        steps.append((_ts(cand["eval_ts"]), "candidate", cand))
    for fact in tape_facts:
        steps.append((_ts(fact["ts"]), "fact", fact))
    steps.sort(key=lambda s: s[0])
    registered: set[str] = set()
    for step_ts, kind, item in steps:
        if kind == "fact":
            if registered:
                runner._upkeep_setups(_tape_bar(item))
                note_transitions(item["ts"])
            continue
        cand = item
        c = cand["candidate"]
        last_bar = cand["last_bar_ts"]
        anchor_facts = [f for f in tape_facts
                        if _ts(f["ts"]) <= _ts(cand["eval_ts"])]
        anchor = float(anchor_facts[-1]["close"]) if anchor_facts \
            else float(c["entry"])
        frame = _flat_frame(anchor, last_bar, anchor + 0.5)
        sig = SimpleNamespace(
            direction=int(c["direction"]), score=float(c["score"]),
            entry_ref=float(c["entry"]), invalidation=float(c["stop"]),
            targets=[float(t) for t in c["targets"]],
            atr=abs(float(c["entry"]) - float(c["stop"])),
            index=len(frame) - 1, factors=["replay"])
        spec = SimpleNamespace(
            name=cand["playbook"], route="h1_roster",
            playbook_class=lambda pb=_ReplayPB(cand["playbook"], sig): pb)
        runner._stack = SimpleNamespace(frames={
            "H1": frame,
            "H4": _flat_frame(anchor, last_bar, anchor + 0.5, bars=40)})
        runner._live_setup = {
            "bias_d1": live.get("bias_d1", 0),
            "bias_h4": live.get("bias_h4", 0),
            "regime": live.get("regime", "trend"),
            "h4_context": live.get("h4_context", ""),
            "size_mult": live.get("size_mult", 1.0)}
        runner._last_tick = {
            "mid": anchor, "bid": anchor - 0.1, "ask": anchor + 0.1,
            "spread": 0.2, "time": _ts(cand["eval_ts"])}
        runner._sweep_eval_one(
            spec, frame, clock="h1_close", intended_tf="H1",
            actual_tf="H1", source="live_close")
        registered.add(cand["playbook"])
        rows.append(_row(
            ep.get("name") or "?", cand["playbook"],
            "candidate_detected",
            cand["eval_ts"], "journal",
            f"live disposition was {cand.get('live_order_result')} / "
            f"{cand.get('live_reason_code')} — the setup then vanished "
            f"from the live chain"))
        note_transitions(cand["eval_ts"])
    for s in _all_setups(store):
        finals[s.setup_id] = {
            "playbook": s.playbook, "direction": s.direction,
            "entry": s.entry_ref, "invalidation": s.invalidation,
            "targets": s.targets, "score": s.score,
            "stage": s.stage,
            "thesis_id": s.thesis_id,
            "history": [h.get("stage") for h in s.history],
            "terminal": s.stage in slc.TERMINAL_STAGES}
    facts = {"finals": finals,
             "orders_placed": len(runner.executor.orders)}
    return rows, facts


def _all_setups(store) -> list:
    return list(store._setups.values())


# ---------------------------------------------------- hot scalp leg

def _m5_frame(highs, end_open) -> pd.DataFrame:
    if not isinstance(highs, (list, tuple)) or not highs \
            or any(_pos_num(h) is None or _pos_num(h) <= 1.1
                   for h in highs):
        raise ValueError("m5 highs must be positive prices above "
                         "their derived band")
    idx = pd.date_range(end=_ts(end_open), periods=len(highs),
                        freq="5min")
    high = np.array([float(h) for h in highs], dtype=float)
    close = high - 0.6
    return pd.DataFrame(
        {"open": close - 0.1, "high": high, "low": close - 0.5,
         "close": close, "volume": np.full(len(highs), 100.0)},
        index=idx)


def _m1_frame(end_open, count, *, base, rng=1.5) -> pd.DataFrame:
    base_f, rng_f = _pos_num(base), _num(rng)
    if base_f is None or rng_f is None or rng_f < 0 \
            or base_f - rng_f / 2.0 <= 0:
        raise ValueError("m1 base/rng must form positive bars")
    count = _count(count, "count")
    idx = pd.date_range(end=_ts(end_open), periods=count, freq="1min")
    close = np.full(count, base_f)
    rng = rng_f
    return pd.DataFrame(
        {"open": close.copy(), "high": close + rng / 2.0,
         "low": close - rng / 2.0, "close": close,
         "volume": np.full(count, 100.0)}, index=idx)


def _m15_frame(end_open, count, *, lo, hi) -> pd.DataFrame:
    lo_f, hi_f = _pos_num(lo), _pos_num(hi)
    if lo_f is None or hi_f is None or min(lo_f, hi_f) <= 1.0:
        raise ValueError("m15 lo/hi must be positive prices above "
                         "their derived band")
    count = _count(count, "count")
    idx = pd.date_range(end=_ts(end_open), periods=count, freq="15min")
    close = np.linspace(lo_f, hi_f, count)
    return pd.DataFrame(
        {"open": close - 0.2, "high": close + 1.0, "low": close - 1.0,
         "close": close, "volume": np.full(count, 100.0)}, index=idx)


def hot_scalp_leg(ep: dict, workdir: Path) -> tuple[list[dict], dict]:
    """WS2: the episode's two journal-exact Hot Scalp exhibits
    (fixtures first pinned by WS2's own suite) re-driven
    through the CURRENT Hot Scalp engine — frames reconstructed
    from journal-established price facts, ticks the recorded
    touch geometry, information at the time only.  Plus the
    window census, straight from the journal."""
    from goldenswing.live.hot_scalp import (
        HotScalpConfig, HotScalpResearchEngine, _target_hierarchy)
    from goldenswing.live.setup_store import SetupStore

    rows: list[dict] = []
    exhibits: list[dict] = []
    ep = _plain_dict(ep)
    if ep is None:
        return rows, {"exhibits": exhibits, "census": {},
                      "geometry_blocked_by_direction": {},
                      "geometry_blocked_total": None}
    raw_exhibits = _plain_items(ep.get("hot_scalp_exhibits")) or []
    seen_ids: set = set()
    for i, ex0 in enumerate(raw_exhibits):
        ex = _plain_dict(ex0)
        # exhibit id becomes a filename: traversal ids wrote the
        # store outside the workdir (bt7b) — slug ids only
        if ex is None or _plain_dict(ex.get("setup")) is None \
                or _plain_dict(ex.get("frames")) is None \
                or not _plain_str(ex.get("id")) \
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",
                                    _plain_str(ex.get("id"))) \
                or not _plain_str(ex.get("setup_id")) \
                or _plain_str(ex.get("id")) in seen_ids:
            continue  # junk/duplicate exhibit is absent, not a crash
        seen_ids.add(_plain_str(ex.get("id")))
        ex["setup"] = _plain_dict(ex["setup"])
        ex["frames"] = _plain_dict(ex["frames"])
        try:
            _ts(ex.get("creation_end"))
            if _plain_items(ex.get("creation_highs")) is None \
                    or _plain_items(ex.get("touch_highs")) is None \
                    or len(_plain_items(ex["creation_highs"])) > 10000 \
                    or len(_plain_items(ex["touch_highs"])) > 10000 \
                    or not isinstance(ex.get("journal_facts"), str):
                continue
        except ValueError:
            continue
        _setup = ex["setup"]
        _frames = ex["frames"]
        zone_lo = _pos_num(_setup.get("zone_low"))
        zone_hi = _pos_num(_setup.get("zone_high"))
        if type(_setup.get("direction")) is not int \
                or _setup.get("direction") not in (1, -1) \
                or zone_lo is None or zone_hi is None \
                or zone_hi - zone_lo <= max(1e-7, zone_hi * 1e-10) \
                or not _plain_str(_setup.get("symbol")) \
                or _plain_str(_setup.get("setup_id")) \
                != _plain_str(ex.get("setup_id")) \
                or not _plain_str(_setup.get("strategy")) \
                or _plain_dict(_frames.get("M1")) is None \
                or _plain_dict(_frames.get("M15")) is None \
                or "M5_end" not in _frames:
            continue
        try:
            for _k in ("formation_ts", "armed_ts", "expires_at"):
                _ts(_setup.get(_k))
            # Causal exhibit tape (bt8b): the creation bars price
            # the target hierarchy at arming, so the last creation
            # bar must have CLOSED by armed_ts; the touch frames'
            # last bars must have OPENED by the first tick (a
            # forming M1 bar is live tape, a future-open bar is
            # hindsight); and no tick may predate arming.
            armed_ts = _ts(_setup.get("armed_ts"))
            if _ts(ex.get("creation_end")) \
                    + pd.Timedelta(minutes=5) > armed_ts:
                continue
            tick_times = []
            for _t0 in (_plain_items(ex.get("ticks")) or [])[:10000]:
                _t = _plain_dict(_t0)
                if _t is None:
                    continue
                try:
                    tick_times.append(_ts(_t.get("time")))
                except ValueError:
                    continue
            if tick_times:
                first_tick = min(tick_times)
                frame_ends = [
                    _ts(_plain_dict(_frames.get("M1")).get("end")),
                    _ts(_frames.get("M5_end")),
                    _ts(_plain_dict(_frames.get("M15")).get("end"))]
                if first_tick < armed_ts or any(
                        end > first_tick for end in frame_ends):
                    continue
        except (ValueError, AttributeError):
            continue
        try:
            setup = _deep_plain(ex["setup"])
            creation = _m5_frame(ex["creation_highs"], ex["creation_end"])
            setup["target_hierarchy"] = _target_hierarchy(
                creation, int(setup["direction"]),
                setup["zone_low"], setup["zone_high"])
            store = SetupStore(workdir / f"hs_exhibit_{ex['id']}.sqlite")
            store.arm(setup)
            engine = HotScalpResearchEngine(
                store, HotScalpConfig(), instance_id=f"replay-{ex['id']}")
            frames = {
                "M1": _m1_frame(ex["frames"]["M1"]["end"],
                                ex["frames"]["M1"]["count"],
                                base=ex["frames"]["M1"]["base"]),
                "M5": _m5_frame(ex["touch_highs"], ex["frames"]["M5_end"]),
                "M15": _m15_frame(ex["frames"]["M15"]["end"],
                                  ex["frames"]["M15"]["count"],
                                  lo=ex["frames"]["M15"]["lo"],
                                  hi=ex["frames"]["M15"]["hi"])}
            events: list[dict] = []
            # ticks replay in tape order, never list order
            tick_items = _plain_items(ex.get("ticks")) or []
            clean_ticks = []
            tick_seen = set()
            for t0 in tick_items[:10000]:
                t = _plain_dict(t0)
                if t is None or _canon(t) in tick_seen:
                    continue
                tick_seen.add(_canon(t))
                try:
                    _ts(t.get("time"))
                except ValueError:
                    continue
                clean_ticks.append(t)
            ticks = sorted(clean_ticks, key=lambda t: _ts(t["time"]))
            for tick in ticks:
                events.extend(engine.on_tick(
                    symbol=setup["symbol"], tick=tick, frames=frames,
                    now=tick["time"]))
            mine = [e for e in events
                    if e.get("setup_id") == ex["setup_id"]]
            cand = next((e for e in mine
                         if e["event"] in ("candidate",
                                           "candidate_blocked")), None)
            result = {"id": ex["id"], "setup_id": ex["setup_id"],
                      "journal_facts": ex["journal_facts"],
                      "hierarchy": [o["price"] for o in setup["target_hierarchy"]],
                      "event": cand.get("event") if cand else None,
                      "reason_code": cand.get("reason_code") if cand else None}
            if cand is not None:
                plan = cand.get("target_plan") or {}
                result["plan_kind"] = plan.get("plan_kind")
                result["planned_objective"] = plan.get("planned_objective")
                result["legs"] = [
                    {"price": leg["price"], "verdict": leg["verdict"],
                     "net_rr": leg["net_rr"]} for leg in plan.get("legs") or []]
                legacy = cand.get("legacy_geometry") or {}
                if legacy:
                    result["legacy"] = {
                        "target": legacy.get("target"),
                        "net_rr": legacy.get("net_rr"),
                        "verdict": legacy.get("verdict")}
                if cand["event"] == "candidate_blocked":
                    result["headline_net_rr"] = cand.get("net_rr")
            exhibits.append(result)
            rows.append(_row(
                ep.get("name") or "?", ex["setup_id"],
                str(result["event"] or "no_candidate_event"),
                ticks[-1]["time"] if ticks else ex["creation_end"],
                "replay-derived",
                f"hierarchy {[o['price'] for o in setup['target_hierarchy']]} · "
                f"plan {result.get('plan_kind')} · legs "
                f"{[(l['price'], l['verdict'], round(l['net_rr'], 3)) for l in result.get('legs') or []]}"))
        except (ValueError, KeyError, TypeError,
                AttributeError, IndexError,
                OverflowError):
            continue  # junk exhibit absent, never a crash
    census = _plain_dict(ep.get("hot_scalp_census")) or {}
    geo = _plain_dict(
        ep.get("hot_scalp_geometry_blocked_by_direction")) or {}
    geo = {k: v for k, v in geo.items()
           if _plain_str(k) and type(v) is int and v >= 0}
    total = ep.get("hot_scalp_geometry_blocked_nov3_4_total")
    facts = {"exhibits": exhibits, "census": census,
             "geometry_blocked_by_direction": geo,
             "geometry_blocked_total":
                 total if type(total) is int and total >= 0
                 else None}
    return rows, facts


# ------------------------------------------------- signal chain leg

def signal_chain_leg(ep: dict) -> tuple[list[dict], dict]:
    """The window's journaled signal chains, reconstructed
    stage by stage in the WS3 disposition vocabulary, and every
    refusal re-classified through the CURRENT funnel taxonomy
    (classify_reason -> category_for_code) — the decision-
    accounting layer graded on the journal's own records.

    A fill must be proven, not approximated into existence: the
    pair's entry/direction must be readable numbers, its open at
    or after the signal (a pre-signal fill matched on |dt|), its
    close at or after its open, and its R finite — a NaN entry
    used to match any pair (NaN comparisons are False) and an
    inf R summed straight into filled_r_sum.  Unknown decisions
    and corrupt signals are ``unaccounted``, never fabricated
    rejections."""
    from goldenswing.execution.funnel import (
        category_for_code, classify_reason)

    rows: list[dict] = []
    chains: list[dict] = []
    ep = _plain_dict(ep)
    if ep is None:
        return rows, {"chains": chains, "filled": 0, "rejected": 0,
                      "accepted_unfilled": 0, "unaccounted": 0,
                      "filled_r_sum": 0.0}
    ep_name = ep.get("name") if isinstance(ep.get("name"), str) else "?"
    def _dedupe(items):
        out, seen = [], set()
        for item in items or []:
            plain = _plain_dict(item)
            identity = _canon(plain if plain is not None else item)
            if identity in seen:
                continue  # exact duplicate journal fact counts once
            seen.add(identity)
            out.append(plain if plain is not None else item)
        return out

    pairs = _dedupe(_plain_items(ep.get("trade_pairs")))
    signals = _dedupe(_plain_items(ep.get("signals")))
    used: set[int] = set()

    def _pair_ok(pair, sig, sig_ts):
        if not isinstance(pair, dict) \
                or pair.get("playbook") != sig.get("playbook") \
                or type(pair.get("direction")) is not int \
                or pair.get("direction") != sig.get("direction"):
            return False
        pair_entry = _pos_num(pair.get("entry"))
        if pair_entry is None or abs(
                pair_entry - float(sig["entry"])) > 2.0:
            return False
        exit_f = _pos_num(pair.get("exit"))
        r_net = _num(pair.get("r_net"))
        pnl = _num(pair.get("pnl_money")) \
            if pair.get("pnl_money") is not None else None
        if exit_f is None or r_net is None or abs(r_net) > 100.0 \
                or (pair.get("pnl_money") is not None and pnl is None):
            return False
        # implied risk distance |move/R| must be a real stop, not
        # dust: 999999R on a 10pt move implied a 1e-5pt stop
        _move_abs = abs(exit_f - pair_entry)
        if _move_abs > 0 and r_net != 0 and \
                _move_abs / abs(r_net) < pair_entry * 1e-4:
            return False
        # sign honesty: R and money cannot contradict the price
        # move (a long exiting 50pts below entry summed +10R with
        # -999 money).  Cost can flip a small win negative, never
        # a loss positive.
        move = (exit_f - pair_entry) * sig["direction"]
        if (move < 0 and r_net > 0) or (move == 0 and r_net > 0) \
                or (pnl is not None and (
                    (r_net > 0 and pnl < 0) or (r_net < 0 and pnl > 0)
                    or (move < 0 and pnl > 0)
                    or (move > 0 and pnl < 0 and r_net > 0))):
            return False
        try:
            open_ts = _ts(pair.get("open_ts"))
            close_ts = _ts(pair.get("close_ts"))
        except ValueError:
            return False
        return sig_ts <= open_ts <= sig_ts + pd.Timedelta(seconds=1800) \
            and close_ts >= open_ts

    # Best-match assignment, not first-match greed: a pair belongs
    # to the signal whose entry it actually filled (smallest entry
    # distance, then earliest open after the signal).  First-match
    # let an earlier signal inside the 2pt tolerance steal a later
    # signal's exact fill.
    def _sig_ts(sig):
        if not isinstance(sig, dict) \
                or not _plain_str(sig.get("playbook")) \
                or type(sig.get("direction")) is not int \
                or sig.get("direction") not in (1, -1) \
                or _pos_num(sig.get("entry")) is None \
                or _num(sig.get("score")) is None \
                or not 0.0 <= _num(sig.get("score")) <= 101.0 \
                or not isinstance(sig.get("decision"), str):
            return None
        try:
            return _ts(sig.get("ts"))
        except ValueError:
            return None

    candidates = []
    for si, sig in enumerate(signals):
        ts = _sig_ts(sig)
        if ts is None or sig.get("decision") != "accepted":
            continue
        for pi, pair in enumerate(pairs):
            if _pair_ok(pair, sig, ts):
                candidates.append((
                    abs(float(pair["entry"]) - float(sig["entry"])),
                    (_ts(pair["open_ts"]) - ts).total_seconds(),
                    si, pi))
    assigned: dict[int, int] = {}
    for _dist, _dt, si, pi in sorted(candidates):
        if si not in assigned and pi not in used:
            assigned[si] = pi
            used.add(pi)

    for si, sig in enumerate(signals):
        if not isinstance(sig, dict):
            chains.append({"playbook": None, "direction": None,
                           "entry": None, "score": None, "ts": None,
                           "live_decision": None, "stages": [],
                           "terminal": "unaccounted"})
            continue
        try:
            sig_ts = _ts(sig.get("ts"))
        except ValueError:
            sig_ts = None
        readable = (
            bool(_plain_str(sig.get("playbook")))
            and type(sig.get("direction")) is int
            and sig.get("direction") in (1, -1)
            and _pos_num(sig.get("entry")) is not None
            and _num(sig.get("score")) is not None
            and 0.0 <= _num(sig.get("score")) <= 101.0
            and sig_ts is not None
            and isinstance(sig.get("decision"), str))
        chain = {"playbook": sig.get("playbook"),
                 "direction": sig.get("direction"),
                 "entry": sig.get("entry"), "score": sig.get("score"),
                 "ts": sig.get("ts"),
                 "live_decision": sig.get("decision"), "stages": []}
        if not readable:
            chain["terminal"] = "unaccounted"
            chains.append(chain)
            continue
        chain["stages"].append(
            ("candidate_detected", sig["ts"], "journal"))
        match = assigned.get(si) \
            if sig["decision"] == "accepted" else None
        if sig["decision"] == "accepted" and match is not None:
            pair = pairs[match]
            chain["stages"] += [
                ("trigger_fired", sig["ts"], "journal"),
                ("filled", str(pair.get("open_ts")), "journal"),
                ("closed", str(pair.get("close_ts")), "journal")]
            chain["terminal"] = "filled"
            chain["outcome"] = {
                "exit": float(pair["exit"]),
                "r_net": float(pair["r_net"]),
                "pnl_money": _num(pair.get("pnl_money")),
                "close_reason": pair.get("close_reason")}
            detail = (f"journal chain completed: filled "
                      f"{pair.get('open_ts')}, closed "
                      f"{pair.get('close_ts')} at {pair.get('exit')} "
                      f"({pair.get('close_reason')}), r_net "
                      f"{pair.get('r_net')}")
        elif sig["decision"] == "accepted":
            chain["stages"] += [
                ("trigger_fired", sig["ts"], "journal"),
                ("execution_evaluated", sig["ts"], "journal")]
            chain["terminal"] = "accepted_unfilled"
            detail = ("live decision 'accepted'; the journal "
                      "carries no open (fill) record for this "
                      "signal — evaluated, never filled, and no "
                      "fill is claimed")
        elif sig["decision"] in ("gated", "below_floor", "rejected"):
            code = classify_reason(
                sig.get("reason")
                if isinstance(sig.get("reason"), str) else "")
            category = category_for_code(code, sig["decision"])
            chain["stages"].append(
                ("rejected", sig["ts"], "journal"))
            chain["terminal"] = "rejected"
            chain["taxonomy"] = {"code": code, "category": category}
            detail = (f"live decision '{sig['decision']}' — refusal "
                      f"re-classified by current funnel taxonomy as "
                      f"{code} (category {category})")
        else:
            chain["terminal"] = "unaccounted"
            detail = (f"live decision '{sig['decision']}' is not a "
                      f"known disposition — chain unaccounted, "
                      f"never re-labelled a rejection")
        chains.append(chain)
        for stage, sts, source in chain["stages"]:
            rows.append(_row(
                ep_name, f"{sig['playbook']} @{str(sig['ts'])[:16]}",
                stage, sts, source,
                detail if stage == chain["stages"][-1][0] else ""))
    facts = {"chains": chains,
             "filled": sum(1 for c in chains
                           if c["terminal"] == "filled"),
             "rejected": sum(1 for c in chains
                             if c["terminal"] == "rejected"),
             "accepted_unfilled": sum(
                 1 for c in chains
                 if c["terminal"] == "accepted_unfilled"),
             "unaccounted": sum(
                 1 for c in chains
                 if c["terminal"] == "unaccounted"),
             "filled_r_sum": round(sum(
                 c["outcome"]["r_net"] for c in chains
                 if c["terminal"] == "filled"), 4)}
    return rows, facts

# ------------------------------------------------------- orchestration

def run_episode(name: str, workdir: Path) -> dict:
    ep = load_episode(name)
    # fixture header must be coherent before any leg runs: a
    # missing/forged title/window used to crash or render junk,
    # and a truthy non-list leg field ran an empty leg whose
    # thin facts could still verdict (bt7b)
    window = _plain_dict(ep.get("window")) or {}
    justification = ep.get("justification")
    try:
        win_start, win_end = _ts(window.get("start")), \
            _ts(window.get("end"))
    except ValueError as exc:
        raise ValueError(
            f"episode {name!r} window is not a coherent "
            "timestamp pair") from exc
    if win_end < win_start or not _plain_str(ep.get("title")) \
            or not (isinstance(justification, str)
                    or (_plain_items(justification) is not None
                        and all(isinstance(j, str) for j in
                                _plain_items(justification)))):
        raise ValueError(
            f"episode {name!r} header is not coherent")
    epdir = Path(workdir) / name
    epdir.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    result: dict = {"name": name, "title": ep["title"],
                    "window": ep["window"],
                    "justification": ep["justification"],
                    "legs": {}}

    def _has(key):
        items = _plain_items(ep.get(key))
        return bool(items)

    if _has("forecasts"):
        r, f = forecast_leg(ep)
        rows += r
        result["legs"]["forecast"] = f
    if _has("thesis_cycles"):
        r, f = thesis_leg(ep)
        rows += r
        result["legs"]["thesis"] = f
    if _has("scan_candidates"):
        r, f = handoff_leg(ep, epdir)
        rows += r
        result["legs"]["handoff"] = f
    if _has("hot_scalp_exhibits"):
        r, f = hot_scalp_leg(ep, epdir)
        rows += r
        result["legs"]["hot_scalp"] = f
    if _has("signals"):
        r, f = signal_chain_leg(ep)
        rows += r
        result["legs"]["signals"] = f
    census = _plain_dict(ep.get("eval_census"))
    eval_total = ep.get("eval_total")
    if census and type(eval_total) is int and eval_total >= 0 \
            and all(_plain_str(k) and type(v) is int and v >= 0
                    for k, v in census.items()) \
            and sum(census.values()) == eval_total:
        rows.append(_row(
            name, "roster scans", "detection_census",
            ep["window"]["start"], "journal",
            f"{eval_total} playbook evaluations in window; "
            f"outcomes {census}"))
        result["legs"]["detection"] = {
            "eval_total": eval_total,
            "eval_census": census,
            "hot_scalp_census": ep.get("hot_scalp_census"),
            "hot_scalp_armed_by_direction":
                ep.get("hot_scalp_armed_by_direction")}
    # chronological by parsed time (journal ts formats mix
    # ' ' and 'T' separators); stable, so same-instant rows
    # keep their leg's own order
    rows.sort(key=lambda r: _ts(r["ts"]))
    result["stage_table"] = rows
    result["verdicts"] = _verdicts(result)
    result["residuals"] = _residuals(result)
    return result


def _verdicts(result: dict) -> dict:
    """Verdicts grade COHERENT leg facts, never thin/forged ones
    (bt7b): a lone thesis_invalidated event, one terminal final,
    exhibit shells, junk chains with invented counts, or a
    forecast leg for any date each minted DEMONSTRATED/ACCOUNTED
    on base.  Every leg must carry the internal arithmetic and
    identity the honest leg produces; anything less is PARTIAL /
    NOT DEMONSTRATED, and missing keys never crash."""
    result = _plain_dict(result) or {}
    legs = _plain_dict(result.get("legs")) or {}
    out: dict[str, dict] = {}
    if "thesis" in legs and _plain_dict(legs["thesis"]):
        thesis = _plain_dict(legs["thesis"])
        events = [_plain_dict(e) for e in
                  (_plain_items(thesis.get("events")) or [])
                  if _plain_dict(e)]

        def _event_ok(e):
            try:
                _ts(e.get("record_ts"))
            except ValueError:
                return False
            return bool(_plain_str(e.get("event"))) \
                and bool(_plain_str(e.get("thesis_id")))

        events = [e for e in events if _event_ok(e)]
        kinds = [e.get("event") for e in events]

        def _revision(kind):
            # a revision verdict needs the thesis CREATED earlier
            # in the same replay, same id, stamps non-decreasing,
            # and a named reason — a lone forged event is thin
            for i, e in enumerate(events):
                if e.get("event") != kind \
                        or not _plain_str(e.get("reason")):
                    continue
                created = [c for c in events[:i]
                           if c.get("event") == "thesis_created"
                           and c.get("thesis_id")
                           == e.get("thesis_id")
                           and _ts(c["record_ts"])
                           <= _ts(e["record_ts"])]
                if created:
                    return e
            return None

        inv = _revision("thesis_invalidated")
        weak = _revision("thesis_weakened")
        orph = next((e for e in events
                     if "orphan" in str(e.get("event"))), None)
        live_kinds = [e.get("event") for e in (
            _plain_dict(x) for x in
            (_plain_items(thesis.get("live_events")) or [])) if e]
        out["WS1 thesis revision"] = {
            "verdict": "DEMONSTRATED" if inv else (
                "PARTIAL" if weak else "NOT DEMONSTRATED"),
            "evidence": (
                f"replay keeper events: {kinds}; live journal events: "
                f"{live_kinds} (three runs, no revision event of any "
                f"kind in 16,509 records)"
                + (f"; invalidation at {inv.get('record_ts')}: "
                   f"{inv.get('reason')}" if inv else "")
                + (f"; orphan cut journaled: {orph.get('event')}"
                   if orph else ""))}
    if "hot_scalp" in legs and _plain_dict(legs["hot_scalp"]):
        hs_leg = _plain_dict(legs["hot_scalp"])
        ex = {}
        for e0 in _plain_items(hs_leg.get("exhibits")) or []:
            e = _plain_dict(e0)
            if e and _plain_str(e.get("id")):
                ex[_plain_str(e["id"])] = e
        a, b = ex.get("A"), ex.get("B")
        geo = _plain_dict(
            hs_leg.get("geometry_blocked_by_direction")) or {}
        geo_ok = all(_plain_str(k) and type(v) is int and v >= 0
                     for k, v in geo.items()) and bool(geo)
        total = hs_leg.get("geometry_blocked_total")
        total_ok = type(total) is int \
            and total >= sum(geo.values())
        census = _plain_dict(hs_leg.get("census")) or {}
        census_ok = bool(census) and all(
            _plain_str(k) and type(v) is int and v >= 0
            for k, v in census.items())
        # Owner order 2026-12-07: 1.50R planned-objective floor.
        # Exhibit A still candidates — its first leg (1.456R) is
        # rejected and the continuation objective (3.03R) is the
        # selected planned target.  Exhibit B's one true
        # objective (1.126R) is below the floor, so it stays
        # blocked with the named geometry reason; no target is
        # invented and the floor is not lowered for the exhibit.
        def _legs(e):
            return [_plain_dict(x) for x in
                    (_plain_items((e or {}).get("legs")) or [])
                    if _plain_dict(x)]

        def _exhibit_ok(e, setup_id):
            if not e or e.get("setup_id") != setup_id \
                    or not _plain_str(e.get("journal_facts")):
                return False
            hierarchy = _plain_items(e.get("hierarchy")) or []
            return bool(hierarchy) and all(
                _pos_num(p) is not None for p in hierarchy) \
                and all(_pos_num(leg.get("price")) is not None
                        and _num(leg.get("net_rr")) is not None
                        and _plain_str(leg.get("verdict"))
                        for leg in _legs(e)) and bool(_legs(e))

        a_hierarchy = _plain_items((a or {}).get("hierarchy")) or []
        ok_a = bool(_exhibit_ok(a, "hs-63dc10ef330c904b42036f37ed9d")
                    and a.get("event") == "candidate"
                    and _plain_str(a.get("plan_kind"))
                    and any(leg.get("verdict") == "selected"
                            and (_num(leg.get("net_rr")) or 0) >= 1.50
                            and _pos_num(leg.get("price"))
                            in [_pos_num(p) for p in a_hierarchy]
                            for leg in _legs(a)))
        b_legs = _legs(b)
        ok_b = bool(_exhibit_ok(b, "hs-ade06913864859add85e251814e6")
                    and b.get("event") == "candidate_blocked"
                    and b.get("reason_code")
                    == "geometry.below_planned_floor"
                    and b_legs
                    and _num(b_legs[0].get("net_rr")) is not None
                    and 0 < _num(b_legs[0]["net_rr"]) < 1.50)
        demonstrated = ok_a and ok_b and geo_ok and total_ok \
            and census_ok
        out["WS2 Hot Scalp targets"] = {
            "verdict": "DEMONSTRATED" if demonstrated else "PARTIAL",
            "evidence": (
                f"window geometry blocks by direction: {geo} (of "
                f"{hs_leg.get('geometry_blocked_total')} across "
                f"Nov 3-4); Exhibit A (hs-63dc10ef): live-blocked at "
                f"net_rr 0.0764 against a spent micro-swing — current "
                f"engine emits {a.get('event') if a else '?'}, plan "
                f"{a.get('plan_kind') if a else '?'}, legs "
                f"{a.get('legs') if a else '?'}; Exhibit B "
                f"(hs-ade06913): current engine blocks it "
                f"({b.get('event') if b else '?'}, "
                f"{b.get('reason_code') if b else '?'}), its one "
                f"true objective pricing "
                f"{(b_legs or [{}])[0].get('net_rr') if b else '?'} "
                f"— below the 1.50R planned floor (owner order "
                f"2026-12-07); the block is named, no target "
                f"invented")}
    if "handoff" in legs and _plain_dict(legs["handoff"]):
        handoff = _plain_dict(legs["handoff"])
        finals_raw = _plain_dict(handoff.get("finals")) or {}
        finals = {k: _plain_dict(v) for k, v in finals_raw.items()}
        terminal_stages = {"filled", "rejected", "expired",
                           "invalidated"}

        def _final_ok(f):
            if f is None or f.get("terminal") is not True \
                    or f.get("stage") not in terminal_stages \
                    or not _plain_str(f.get("playbook")) \
                    or type(f.get("direction")) is not int \
                    or f.get("direction") not in (1, -1):
                return False
            entry = _pos_num(f.get("entry"))
            stop = _pos_num(f.get("invalidation"))
            targets = _plain_items(f.get("targets"))
            history = _plain_items(f.get("history")) or []
            return entry is not None and stop is not None \
                and (stop - entry) * f["direction"] < 0 \
                and targets is not None and bool(targets) \
                and all(_pos_num(t) is not None
                        and (_pos_num(t) - entry)
                        * f["direction"] > 0 for t in targets) \
                and _num(f.get("score")) is not None \
                and bool(history) \
                and history[-1] == f.get("stage") \
                and all(_plain_str(h) for h in history)

        # both journal scan candidates, each a coherent tracked
        # instance ending in a named terminal — one thin final
        # is not the handoff demonstrated
        named = len(finals) >= 2 and all(
            _final_ok(f) for f in finals.values()) \
            and type(handoff.get("orders_placed")) is int \
            and handoff["orders_placed"] >= 0
        stages = {sid: (f or {}).get("stage")
                  for sid, f in finals.items()}
        out["WS3 H1 handoff"] = {
            "verdict": "DEMONSTRATED" if named else "PARTIAL",
            "evidence": (
                f"both journal scan candidates (live disposition: "
                f"observed / not_attempted, then silence) are preserved "
                f"as tracked instances and end in named terminals: "
                f"{stages}; orders placed by the scan path: "
                f"{handoff.get('orders_placed')} (registration is "
                f"not authority — routing still requires a trigger "
                f"fire)")}
    fc_leg = _plain_dict(legs.get("forecast")) or {}
    if fc_leg.get("centerpiece_forecast"):
        fc = fc_leg
        _fc = _plain_dict(fc.get("centerpiece_forecast")) or {}
        operational = _plain_dict(fc.get("operational")) or {}
        as_of = _plain_dict(fc.get("as_of_bar")) or {}
        try:
            bar = _ts(_fc.get("forecast_bar_ts"))
            cutoff = _ts(_fc.get("forecast_input_cutoff_ts"))
            avail = _ts(_fc.get("forecast_available_ts"))
            generated = _ts(_fc.get("forecast_generated_ts"))
            _ordered = bar < cutoff <= avail \
                and generated <= avail
            # the graded fact is THIS episode's forecast, held
            # the computed hours before the 06:00Z scan — any
            # ordered stamps with invented hours mint nothing
            _identity = (
                bar.isoformat() == "2026-11-03T17:00:00+00:00"
                and cutoff.isoformat()
                == "2026-11-03T18:00:00+00:00"
                and _ts("2026-11-03T18:51:56+00:00") <= avail
                < _ts("2026-11-03T18:52:00+00:00"))
            _hours = round((_ts("2026-11-04T06:00:00+00:00")
                            - avail).total_seconds() / 3600.0, 2)
            _hours_val = _num(operational.get(
                "hours_available_before_0600_scan"))
            _hours_ok = _hours_val is not None \
                and abs(_hours_val - _hours) <= 0.1
        except ValueError:
            _ordered = _identity = _hours_ok = False
        _law_ok = _ordered and _identity and _hours_ok \
            and fc.get("visible_at_bar_time") is False \
            and fc.get("visible_at_1852") is True \
            and fc.get("visible_at_scan_0600", True) is True \
            and _num(as_of.get("realized_12h_run_up")) is not None
        out["Timestamp law / forecast availability"] = {
            "verdict": "DEMONSTRATED" if _law_ok else "PARTIAL",
            "evidence": (
                f"the 17:00Z bar's forecast exists in four timestamps "
                f"(bar {_fc.get('forecast_bar_ts')}, "
                f"cutoff {_fc.get('forecast_input_cutoff_ts')}, "
                f"generated as journaled "
                f"{_fc.get('forecast_generated_ts')}, "
                f"available {_fc.get('forecast_available_ts')}); "
                f"not consumable at bar time "
                f"(visible then: {fc.get('visible_at_bar_time')}), "
                f"consumable from availability "
                f"(visible at 18:52Z: {fc.get('visible_at_1852')}), held for "
                f"{operational.get('hours_available_before_0600_scan')}h "
                f"before the 06:00Z scan; as-of-bar it called the rally "
                f"(12h run_up "
                f"{as_of.get('realized_12h_run_up')}pts)")}
    if "signals" in legs and _plain_dict(legs["signals"]):
        s = _plain_dict(legs["signals"])
        chains_raw = _plain_items(s.get("chains"))
        chains = [_plain_dict(c) for c in chains_raw] \
            if chains_raw is not None else None
        # recount from the chains themselves: invented counts
        # over junk chains read ACCOUNTED on base (bt7b)
        recount = {"filled": 0, "rejected": 0,
                   "accepted_unfilled": 0, "unaccounted": 0}
        r_sum = 0.0
        chains_ok = chains is not None and bool(chains)
        if chains_ok:
            for c in chains:
                if c is None or c.get("terminal") not in recount:
                    chains_ok = False
                    break
                recount[c["terminal"]] += 1
                if c["terminal"] == "unaccounted":
                    continue
                if not _plain_str(c.get("playbook")) \
                        or type(c.get("direction")) is not int \
                        or c.get("direction") not in (1, -1) \
                        or _pos_num(c.get("entry")) is None:
                    chains_ok = False
                    break
                if c["terminal"] == "filled":
                    outcome = _plain_dict(c.get("outcome")) or {}
                    r_net = _num(outcome.get("r_net"))
                    if r_net is None \
                            or _pos_num(outcome.get("exit")) is None:
                        chains_ok = False
                        break
                    r_sum += r_net
        if chains_raw is None:
            # legacy counts-only leg (bt5a contract): coherent
            # counts over a non-empty total still account; a
            # PRESENT but junk/empty chain list does not
            _counts = [s.get(k) for k in recount]
            counts_ok = all(type(c) is int and c >= 0
                            for c in _counts) \
                and sum(_counts) > 0 \
                and _num(s.get("filled_r_sum")) is not None
        else:
            counts_ok = chains_ok and all(
                type(s.get(k)) is int and s[k] == recount[k]
                for k in recount) \
                and _num(s.get("filled_r_sum")) is not None \
                and abs(_num(s["filled_r_sum"]) - round(r_sum, 4)) \
                <= 0.0001
        if not counts_ok:
            # an honestly-unnamed leg keeps its counts (PARTIAL
            # either way); only a leg claiming full accounting
            # over incoherent chains is rewritten unaccounted
            _counts = [s.get(k) for k in recount]
            if not (all(type(c) is int and c >= 0
                        for c in _counts)
                    and s.get("unaccounted", 0) > 0
                    and _num(s.get("filled_r_sum")) is not None):
                s = {**s, "filled": 0, "rejected": 0,
                     "accepted_unfilled": 0, "unaccounted": 1,
                     "filled_r_sum": 0.0}
        total = (s["filled"] + s["rejected"]
                 + s["accepted_unfilled"] + s.get("unaccounted", 0))
        unaccounted = s.get("unaccounted", 0)
        out[f"Signal chains ({result.get('name')})"] = {
            # unaccounted chains downgrade the verdict: ACCOUNTED
            # with unnamed chains was the accounting lying
            "verdict": "ACCOUNTED" if not unaccounted else "PARTIAL",
            "evidence": (
                f"{total} journaled signals: {s['filled']} completed "
                f"chains (sum r_net {s['filled_r_sum']}), "
                f"{s['accepted_unfilled']} accepted but never filled "
                f"in the journal, {unaccounted} "
                f"unaccounted, {s['rejected']} refused at the gate "
                f"with reasons the current funnel taxonomy "
                f"classifies"
                + (" — no chain ends unnamed" if not unaccounted
                   else " — unaccounted chains end unnamed"))}
    return out


def _residuals(result: dict) -> list[str]:
    legs = result["legs"]
    out: list[str] = []
    if result["name"] == "centerpiece":
        out.append(
            "Assessment-stream discontinuity: the live journal's "
            "judgment assessments stop at 16:00Z on Nov 3 (restarts "
            "re-created the thesis per run; Nov 4 runs journaled no "
            "thesis records at all). WS1's revision machinery can "
            "only revise on assessments it receives — in replay, "
            "thesis-1 is invalidated at 15:00Z and the same update "
            "creates its scenario-only successor (maintained at "
            "16:00Z), which is still the active thesis at the "
            "06:00Z scan; the gate therefore adopts the "
            "thesis-aligned order_block short as a child (verdict: "
            "child), and what ends that setup is WS3's close-rule "
            "invalidation before any trigger fire — not the gate. "
            "The fix this points at is keeper persistence / "
            "assessment continuity across restarts, which is "
            "outside WS1's shipped scope.")
        out.append(
            "The handoff leg's instances carry thesis_id null: "
            "that leg runs the sweep path without judgment cycles, "
            "so no keeper adoption resolves there. Thesis-link "
            "stamping on scan instances is pinned by WS3's own "
            "suite (test_scan_instance_stamped_with_parent_thesis) "
            "and the keeper-side adoption is demonstrated in this "
            "replay's thesis leg (thesis_child_registered at "
            "13:00Z, cut by thesis_orphaned at 15:00Z).")
        out.append(
            "Weakening is not exercised by this episode's tape: at "
            "the 15:00Z cycle the price fact (3944.595 at/above the "
            "thesis's own invalidation price 3944.42) closes the "
            "thesis structurally in the same update that carries "
            "the erosion (winner_p peak 0.7568 -> 0.5337), and "
            "invalidation is checked before revision. The weakening "
            "path itself is pinned by WS1's own suite; no recorded "
            "assessment in this journal erodes a surviving thesis "
            "without also breaking it.")
        out.append(
            "Trigger binding, traced to the record (follow-up "
            "to this battery): the window's 25 __trigger__ "
            "evaluations decompose as 11 zone-touch armings + 8 "
            "left-zone invalidations of the trigger machine's own "
            "pendings — records that never reach the lifecycle "
            "binder by construction — plus 3 fires with their 3 "
            "execution dispositions.  All three fires were SHORT "
            "(01:30Z and 01:43Z volume_spike, 05:30Z "
            "failed_retest, against the bearish live setup at "
            "~3955), and at each the binder's same-direction "
            "group was empty: the only armed instances were the "
            "inversion LONGS (the 20:00Z and 23:00Z touches), the "
            "one earlier short instance (17:00Z touch) had "
            "expired at 23:00Z on Nov 3, and the next short "
            "(order_block) registered at 06:00Z, after the last "
            "fire — each fire's own disposition record confirms "
            "'armed setups remaining in direction: 0'.  The "
            "02:00Z tape mark (3947.047) crossing the long's "
            "target is a reconciliation price fact, not a "
            "trigger event: a scan instance's target is an exit "
            "level, and routing binds on same-direction trigger "
            "FIRES, of which no long fire occurred in the "
            "instance's life.  Non-binding was therefore correct "
            "behavior, not a binder defect; the bracket / "
            "nearest / oldest selection never had a "
            "same-direction group to select from.  The gap the "
            "trace exposed was evidentiary, and it is closed: "
            "every fire that reaches the selection now journals "
            "one kind=trigger_binding record — the bound "
            "instance and its rule, or the not-bound reason "
            "(no_armed_instances / direction_mismatch / "
            "all_expired / not_selected) with every armed "
            "instance's disposition — so a future episode reads "
            "its answer off one record instead of a forensic "
            "pass.  Capture of that long is still not claimed: "
            "no long trigger fire existed to capture it with.")
        out.append(
            "The forecast was operationally available for ~11.1h "
            "before the 06:00Z scan and the system's posture never "
            "moved: E3 keeps forecasts journal-only until live "
            "calibration earns weight (top-band lift >= 1.25, >= 20 "
            "resolutions), so this is doctrine operating as "
            "designed, recorded here as the standing tension the "
            "owner's calibration program has to resolve — not a "
            "WS1-WS3 defect.")
        hs = legs.get("hot_scalp", {})
        out.append(
            "Hot Scalp repricing is exhibit-deep, not census-deep: "
            "the journal's blocked-candidate records carry risk / "
            "reward / net_rr but not the M5 structure the current "
            "planner prices from, so the other geometry-blocked "
            "setups of the window cannot be re-priced without "
            "inventing bars. The two exhibits are the episode's "
            "journal-exact representatives (one each way); the "
            "census (87 blocks in-window, 78 of them longs) is "
            "reported as journal fact.")
    if result["name"] == "trend_oct29":
        out.append(
            "No thesis or forecast records exist for Oct 29 (the "
            "Judgment Core went live on EC2 on Nov 3): the thesis "
            "and forecast stages are absent from this window's "
            "table by evidence, not by omission. WS1/WS2/WS3 "
            "verdicts rest on the centerpiece; this episode grades "
            "regime behavior of the chain that did exist.")
    if result["name"] == "range_oct28":
        out.append(
            "Range-day selectivity is graded on the journal's own "
            "decisions (5 of 6 signals gated, the sleeve's 101 "
            "armed setups filling nothing): the replay confirms "
            "every chain ends named under the current taxonomy, "
            "but does not re-derive the weighed judgments — the "
            "confluence engine's inputs (frames) are not in the "
            "journal, and re-scoring from journal facts alone "
            "would be a parallel decision path, which this "
            "program does not build.")
    return out


def run_all(workdir: Path) -> list[dict]:
    return [run_episode(name, Path(workdir)) for name in EPISODE_NAMES]



# ------------------------------------------------------------- report

def _md(value) -> str:
    """One-line markdown-safe text: forged titles/evidence cannot
    inject headings, rows, table breaks or raw HTML into the
    report (bt7b: unicode line separators and <img onerror>
    rode through the old escape)."""
    text = _plain_str(value) if isinstance(value, str) \
        else str(value)
    for ch in ("\\", "|", "<", ">", "`"):
        text = text.replace(ch, "/")
    return "".join(
        " " if ord(ch) < 32 or ord(ch) in (0x7f, 0x85, 0x2028,
                                           0x2029)
        else ch for ch in text)


def render_markdown(results: list[dict]) -> str:
    lines: list[str] = []
    lines.append("# GoldenSwing — Episode Replay (WS4 acceptance battery)")
    lines.append("")
    lines.append("Owner-approved missed-move program, workstream 4 of 4: "
                 "history re-run through the CURRENT engine code "
                 "(WS1 thesis revision `ff13855`, WS2 Hot Scalp targets "
                 "`041fbbc`, WS3 H1 handoff `e76b40e`) using only "
                 "information available at each moment, graded against "
                 "the live journal (16,509 records, 2026-10-14 -> "
                 "2026-11-04). Offline: no orders, no broker, no paper "
                 "loop. Every stage transition is traceable to a "
                 "journaled fact or stamped replay-derived.")
    lines.append("")
    lines.append("**Timestamp law** — every forecast is four facts: "
                 "`forecast_bar_ts`, `forecast_input_cutoff_ts`, "
                 "`forecast_generated_ts`, `forecast_available_ts`. A "
                 "forecast counts only from its available time; as-of-bar "
                 "and operationally-available results are reported "
                 "separately throughout.")
    lines.append("")
    lines.append("## Program verdicts")
    lines.append("")
    lines.append("| Workstream | Verdict | Evidence |")
    lines.append("|---|---|---|")
    seen: set[str] = set()
    results = [_plain_dict(r) or {} for r in
               (_plain_items(results) or [])]
    for res in results:
        verdicts = _plain_dict(res.get("verdicts")) or {}
        for name, v0 in verdicts.items():
            v = _plain_dict(v0) or {}
            if name in seen:
                continue
            seen.add(name)
            lines.append(f"| {_md(name)} | **{_md(v.get('verdict'))}** | "
                         f"{_md(v.get('evidence'))} |")
    lines.append("")
    for res in results:
        window = _plain_dict(res.get("window")) or {}
        lines.append(f"## Episode: {_md(res.get('title'))}")
        lines.append("")
        lines.append(f"Window: {_md(window.get('start'))} -> "
                     f"{_md(window.get('end'))}")
        lines.append("")
        lines.append("Why this episode (journal evidence):")
        justification = res.get("justification")
        items = _plain_items(justification) \
            if not isinstance(justification, str) else [justification]
        for j in items or []:
            lines.append(f"- {_md(j)}")
        lines.append("")
        legs = _plain_dict(res.get("legs")) or {}
        fc = _plain_dict(legs.get("forecast")) or {}
        c = _plain_dict(fc.get("centerpiece_forecast")) or {}
        if c:
            as_of = _plain_dict(fc.get("as_of_bar")) or {}
            operational = _plain_dict(fc.get("operational")) or {}
            lines.append("### The forecast, in four timestamps")
            lines.append("")
            lines.append("| Fact | Value |")
            lines.append("|---|---|")
            lines.append(f"| forecast_bar_ts | "
                         f"{_md(c.get('forecast_bar_ts'))} |")
            lines.append(f"| forecast_input_cutoff_ts | "
                         f"{_md(c.get('forecast_input_cutoff_ts'))} |")
            lines.append(f"| forecast_generated_ts (as journaled) | "
                         f"{_md(c.get('forecast_generated_ts'))} |")
            lines.append(f"| forecast_available_ts | "
                         f"{_md(c.get('forecast_available_ts'))} |")
            lines.append(f"| as-of-bar (hindsight grading) | "
                         f"{_md(as_of.get('claim'))}; realized 12h "
                         f"run_up {_md(as_of.get('realized_12h_run_up'))}"
                         f"pts, ret "
                         f"{_md(as_of.get('realized_12h_ret_pct'))}% |")
            lines.append(f"| operationally available | from "
                         f"{_md(operational.get('available_from'))}; "
                         f"{_md(operational.get('hours_available_before_0600_scan'))}h "
                         f"before the 06:00Z scan |")
            lines.append("")
        thesis = _plain_dict(legs.get("thesis"))
        if thesis is not None:
            events = [_plain_dict(e) for e in
                      (_plain_items(thesis.get("events")) or [])
                      if _plain_dict(e)]
            lines.append("### Thesis leg (WS1) — replay events vs live journal")
            lines.append("")
            lines.append("| When | Replay (current code) | Live journal |")
            lines.append("|---|---|---|")
            lines.append(f"| Nov 3 cycles | "
                         f"{_md([e.get('event') for e in events])} "
                         f"| thesis_created x3 across restarts, "
                         f"thesis_maintained x1, revision events: none |")
            lines.append("")
        handoff = _plain_dict(legs.get("handoff"))
        if handoff is not None:
            finals = _plain_dict(handoff.get("finals")) or {}
            lines.append("### Handoff leg (WS3) — scan candidates")
            lines.append("")
            lines.append("| Setup | Replay terminal | History |")
            lines.append("|---|---|---|")
            for sid, f0 in finals.items():
                f = _plain_dict(f0) or {}
                history = _plain_items(f.get("history")) or []
                lines.append(
                    f"| {_md(sid)} | **{_md(f.get('stage'))}** | "
                    f"{_md(' -> '.join(str(h) for h in history))} |")
            lines.append("")
        hot = _plain_dict(legs.get("hot_scalp"))
        if hot is not None:
            lines.append("### Hot Scalp leg (WS2) — exhibits")
            lines.append("")
            for ex0 in _plain_items(hot.get("exhibits")) or []:
                ex = _plain_dict(ex0) or {}
                lines.append(
                    f"- Exhibit {_md(ex.get('id'))} "
                    f"(`{_md(ex.get('setup_id'))}`): "
                    f"{_md(ex.get('journal_facts'))} — current "
                    f"engine: **{_md(ex.get('event'))}**, plan "
                    f"{_md(ex.get('plan_kind'))}, legs "
                    f"{_md(ex.get('legs'))}"
                    + (f", legacy comparison reproduced: "
                       f"{_md(ex.get('legacy'))}"
                       if ex.get("legacy") else ""))
            lines.append("")
        lines.append("### Stage table")
        lines.append("")
        lines.append("| Time (UTC) | Subject | Stage | Source | Detail |")
        lines.append("|---|---|---|---|---|")
        for r0 in _plain_items(res.get("stage_table")) or []:
            r = _plain_dict(r0) or {}
            detail = _md(r.get("detail"))[:200]
            lines.append(f"| {_md(r.get('ts'))} | "
                         f"{_md(r.get('subject'))} | "
                         f"{_md(r.get('stage'))} "
                         f"| {_md(r.get('source'))} | {detail} |")
        lines.append("")
        lines.append("### Honest residuals")
        lines.append("")
        for item in _plain_items(res.get("residuals")) or []:
            lines.append(f"- {_md(item)}")
        lines.append("")
    lines.append("## Method notes")
    lines.append("")
    lines.append("- Fixtures: `goldenswing/backtest/episodes/*.json`, "
                 "extracted from the owner's live journal; each fixture "
                 "carries its justification with journal timestamps.")
    lines.append("- The handoff leg's frames are flat scaffolding "
                 "anchored on journaled closes (the WS3 fixture "
                 "pattern): the graded facts are the candidates' "
                 "journaled identity and their dispositions, which "
                 "do not depend on bar shape beyond the evaluated "
                 "close — itself a journal fact.")
    lines.append("- Safeguards were inputs, never tuned: the 1.20 "
                 "net-R/R floor, the friction gate and the min-lot "
                 "rule are exactly as shipped.")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import tempfile
    repo = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix="episode-replay-") as td:
        results = run_all(Path(td))
    (repo / "EPISODE_REPLAY.md").write_text(render_markdown(results), encoding="utf-8")
    payload = {"program": "missed-move WS4 episode replay",
               "episodes": results}
    (repo / "data" / "episode_replay_results.json").write_text(
        json.dumps(payload, indent=1, default=str), encoding="utf-8")
    for res in results:
        for name, v in res["verdicts"].items():
            print(f"{res['name']} · {name}: {v['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
