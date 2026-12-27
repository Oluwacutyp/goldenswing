"""Playbook migration into the intelligence interfaces (blueprint
§5/§6, Phase 5 start).

Every registered playbook declares its own blueprint §6
timeframe-role map and is evaluated through the independent
timeframe frames/states — not through the old H1-centred warming
loop.  The evaluation runs each playbook's OWN detection
(``candidates``) on its own formation/trigger frames, with the
formation frame threaded for the two-clock families, the H4 frame
threaded for the range family, and the slice's frames attached for
narrative — the same threading the runner performs, on the same
frames the readers produced.

A playbook that cannot be evaluated through the intelligence
interfaces is recorded as BLOCKED with a named reason; it is never
reported as "0 candidates" when it could not scan at all.

States-gated (3) — the ``needs_states`` playbooks.  Their scan paths
require featurized MarketState objects, so the migration threads the
engine's own reader for their formation frame:
``market_states_for`` calls ``read_and_featurize`` — the runner's
``_scan_states`` shape, cached per clock keyed by (tf, last bar,
len) so the three share one featurization.  A featurization failure
is a BLOCKED result naming the exception, never a silent skip.

Vol (2) — the volatility-expansion family is vol-state-defined on
H4/H1/M15, so it is evaluated across all three clocks (one role map
per clock, one record per clock) with the slice's own situation
(``intelligence.situation.situation_from_slice``) threaded for the
multi-timeframe corroboration read.

Role-map derivation (from the registry spec + the families' own
``scenario_clocks``):
- formation = spec.native_tf (the generation clock)
- refinement = spec.refinement_tf (only the range family declares
  one; qm_m5's M15 is the bundle's established map, preserved)
- trigger = spec.trigger_tf or native_tf (the playbook's own entry
  clock, never an H1 default)
- entry = trigger
- management = formation (the trend/auction/mean-reversion/session
  families' own scenario_clocks declare the trade managed against
  the structure that formed it; vol agrees; the QM natives agree)
- invalidation = formation (the structure that formed the setup
  invalidates it)
- context = one step above formation on the nine-ladder (D1 is its
  own context — W1 is not in the slice)
- expected_horizon = the spec's declared management horizon on the
  trigger clock (qm_m5 keeps the bundle's exact "M5 scalp,
  30-120 min"; qm_d1 keeps "D1 swing, multi-day")

No strategy rule is changed: the playbooks run unmodified, on real
frames, and the migration only reads their candidates.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

import pandas as pd

from ..charts.safe_json import redact_secret_text
from ..execution.playbook_registry import (
    PLAYBOOK_NAMES,
    _b85_readings,
    _canonical_decodings,
    _label_readings,
    _morse_runs_digits,
    _puny_readings,
    _seam_joined,
    _uu_readings,
    spec_for,
    trigger_tf_of,
)
from .data import (
    ABOVE_TF,
    NINE_TFS,
    TF_MINUTES,
    clean_text,
    closed_bars,
    exact_int,
    finite_number,
    grid_defects,
    is_stale,
    plain_dict,
    plain_list,
    plain_str,
    plain_tf,
    redact_secrets,
    safe_text,
    sound_bars,
    symbol_scale_ok,
    tape_coherent,
    to_utc,
)
from .roles import TimeframeRoleMap
from .setup import Setup, copy_setup
from .situation import situation_from_slice

_SECRET_STEMS16 = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "token", "secret", "apikey",
    "sessionid", "credential", "credentials"})


def _redact_text(v):
    # Both redactors (reader12c): data's synonym/plain-
    # English dress rode reasons/theses verbatim.
    text = redact_secret_text(redact_secrets(v))
    if type(text) is not str:
        return text
    # Round16 dress (play16c): a uu/morse secret payload
    # and a punycode/base85/uu/morse secret label assigned
    # a value rode the record verbatim past both redactors.
    # Canonical readings only (registry helpers), so
    # pass_rate / true_range / xn--mnchen-3ya /
    # official_volume stand whole.
    whole = text.strip()
    # Round17: chunked (seam-joined) and double-encoded
    # payloads decode one layer deeper before judging.
    _whole_readings = set(_canonical_decodings(whole)) \
        | _uu_readings(whole) | _b85_readings(whole)
    for joined in _seam_joined(whole):
        _whole_readings |= set(
            _canonical_decodings(joined)) \
            | _uu_readings(joined) | _b85_readings(joined)
    for reading in list(_whole_readings):
        _whole_readings |= set(
            _canonical_decodings(reading)) \
            | _uu_readings(reading) \
            | _b85_readings(reading)
    for reading in _whole_readings:
        plain = re.sub(r"[^a-z0-9=]", "", reading.casefold())
        if any(plain.startswith((stem + "=", stem + ":"))
               for stem in _SECRET_STEMS16):
            return "[redacted]"
    for reading, start, end in _morse_runs_digits(text):
        glued = reading.casefold()
        if any(glued.startswith(stem)
               and len(glued) > len(stem) + 5
               and any(ch.isdigit()
                       for ch in glued[len(stem):])
               for stem in _SECRET_STEMS16):
            text = text[:start] + "[redacted]" + text[end:]
            continue
        if reading in _SECRET_STEMS16:
            tail = re.match(r"\s*[:=]\s*\S+", text[end:])
            if tail:
                text = text[:start] + "[redacted]" \
                    + text[end + tail.end():]
    out = []
    for seg in re.split(r"(\s+)", text):
        redacted = seg
        for i, ch in enumerate(seg):
            if ch not in "=:" or i < 2 \
                    or not seg[i + 1:].strip("=:;,"):
                continue
            label = seg[:i].strip(".,;()[]{}\"'")
            # Round17: double/chunked/transformed label
            # readings beside the single-layer dress.
            readings = _puny_readings(label) \
                | _uu_readings(label) \
                | _b85_readings(label) \
                | _label_readings(label)
            if any(re.sub(r"[^a-z]", "", r.casefold())
                   in _SECRET_STEMS16 for r in readings):
                redacted = "[redacted]"
                break
        out.append(redacted)
    return "".join(out)

#: Playbooks whose scan path requires featurized MarketState
#: objects (``needs_states = True`` on the class) — the migration
#: threads real featurized states for their formation frame (see
#: ``market_states_for``), never [].
STATES_GATED: tuple[str, ...] = (
    "fvg_midline", "sweep_reversal", "trendline_retest")

#: The vol family's formation clocks (SPEC §6.2 / registry): the
#: family is vol-state-defined on H4/H1/M15, and is evaluated
#: across all three, one role map per clock.
VOL_CLOCKS: tuple[str, ...] = ("H4", "H1", "M15")
VOL_PLAYBOOKS: tuple[str, ...] = (
    "vol_expansion_escape", "vol_failed_expansion")
#: The vol coil-sequence phase vocabulary (live.vol_expansion);
#: a homoglyph/unknown phase key is a fabricated count.
VOL_PHASES: tuple[str, ...] = (
    "coil", "triggered", "accepted", "rejected")

#: Cache for featurized formation frames, keyed by (clock,
#: content hash) so the three gated playbooks share one
#: featurization per frame.  The old (clock, last bar, length)
#: key collided for a revised interior on the same edges and
#: grew one entry per close forever (cache-identity lane).
_MARKET_STATES_CACHE: dict = {}
_MARKET_STATES_CACHE_MAX = 8

#: The bundle's established role maps for the two QM natives
#: (blueprint §6, exact names).  qm_m5's M15 refinement is the
#: bundle's map — the registry declares no refinement for it.
_QM_ROLE_MAPS: dict[str, TimeframeRoleMap] = {
    "qm_m5": TimeframeRoleMap(
        context_tf="H4", formation_tf="M5", refinement_tf="M15",
        trigger_tf="M5", entry_tf="M5", management_tf="M5",
        invalidation_tf="M5",
        expected_horizon="M5 scalp, 30-120 min"),
    "qm_d1": TimeframeRoleMap(
        context_tf="D1", formation_tf="D1", refinement_tf=None,
        trigger_tf="D1", entry_tf="D1", management_tf="D1",
        invalidation_tf="D1",
        expected_horizon="D1 swing, multi-day"),
}

#: The slice's repo state, for the per-playbook version stamp.
PLAYBOOK_VERSION = "slice a535b517"


def _exact_name(name) -> str | None:
    """A playbook name is an exact string or absent — never
    ``str(name)`` (an object spelling a registered name is not
    that playbook) and never an unhashable lookup crash."""
    return plain_str(name)


def _as_of_ts(as_of) -> pd.Timestamp | None:
    """The decision instant as an aware UTC Timestamp, or None
    when unreadable.  A naive stamp is read as UTC (the repo
    convention); NaT/text/junk/numeric-epoch is absent, never
    guessed."""
    try:
        return to_utc(as_of)
    except (ValueError, TypeError):
        return None


def _aware(ts) -> pd.Timestamp | None:
    """A candidate timestamp normalised for comparison with
    ``_as_of_ts`` (naive = UTC), or None when unreadable."""
    return _as_of_ts(ts)


def _candidate_list(cands) -> list | None:
    """A playbook's candidates as a list, or None when the
    playbook broke its contract (a string would iterate its
    characters as candidates and read as honest no-signal)."""
    out = plain_list(cands)
    if out is None or len(out) > 200000:
        return None
    return out


def market_states_for(tf: str, frame: pd.DataFrame) -> list:
    """Featurized MarketStates for one formation frame — the runner's
    ``_scan_states`` shape: ``read_and_featurize`` on the frame,
    cached per (clock, content hash) so the three gated
    playbooks share one featurization.  Raises on featurization
    failure; the caller records that as BLOCKED with the reason."""
    tf = plain_tf(tf)
    if tf is None:
        raise ValueError(f"unknown timeframe {tf!r}")
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or len(sound_bars(frame)) != len(frame):
        raise ValueError(f"no sound {tf} frame to featurize")
    from ..frame_identity import frame_content_key
    content = frame_content_key(frame)
    key = (tf, content) if content is not None else None
    if key is not None:
        cached = _MARKET_STATES_CACHE.get(key)
        if cached is not None:
            # Deep copy: a caller mutating a returned state
            # object used to poison the cache for every later
            # playbook (list copy alone shared the objects).
            return copy.deepcopy(cached)
    from ..features import read_and_featurize
    # Owned copy: featurization mutating the caller's frame
    # would poison every later scan of the same clock.
    states = read_and_featurize(frame.copy(deep=True), None)
    if not isinstance(states, list):
        raise ValueError("featurization did not return a list")  # noqa: TRY004
    if key is not None:
        if len(_MARKET_STATES_CACHE) >= _MARKET_STATES_CACHE_MAX:
            _MARKET_STATES_CACHE.clear()
        _MARKET_STATES_CACHE[key] = copy.deepcopy(states)
    return copy.deepcopy(states)


def _frame_health(raw, closed, tf, as_of) -> str | None:
    """Why a formation/trigger frame cannot be scanned, or
    None.  Empty/corrupt/future-only/stale/off-grid frames are
    an error, never an honest no_signal: the playbook did not
    scan a real clock, so "no candidate" would be fabricated."""
    if not isinstance(raw, pd.DataFrame):
        return f"missing frame: {tf} not in the slice frames"
    if not len(raw):
        return f"empty frame: {tf} carries no bars"
    if not isinstance(closed, pd.DataFrame) or not len(closed):
        return (f"no sound closed {tf} bars at or before {as_of} "
                "(corrupt, future-only, or unreadable clock)")
    if is_stale(closed.index[-1], tf, as_of):
        return (f"stale frame: last closed {tf} bar "
                f"{closed.index[-1]} vs as_of {as_of}")
    # Foreign-scale bars (an FX frame filed as gold) were
    # scanned and reported no_signal: the playbook never
    # scanned a gold clock, so that is an error, never an
    # honest absence of candidates (reader11c).
    closes = closed["close"].tolist()
    median = sorted(closes)[len(closes) // 2]
    # Any foreign print, not only median/last close: a
    # foreign segment or extreme mid-tape (closes gold)
    # was scanned as gold, as was a scale splice inside
    # the gold band (reader12c).
    if any(not symbol_scale_ok("XAUUSD", v)
           for c in ("open", "high", "low", "close")
           for v in closed[c].tolist()) \
            or not tape_coherent(closed, "XAUUSD"):
        return (f"foreign-scale {tf} bars for XAUUSD "
                f"(median close {median}) — not gold tape")
    defects = grid_defects(closed, tf)
    if defects:
        return (f"off-grid/overlapping {tf} bars ({defects} "
                "defect(s)) — not bars of that clock")
    # Corrupt bars dropped inside the closed window: the scan
    # would read compressed time as adjacency.
    if isinstance(raw.index, pd.DatetimeIndex) \
            and raw.index.tz is not None \
            and raw.index.is_monotonic_increasing \
            and not raw.index.has_duplicates:
        try:
            idx = raw.index.tz_convert("UTC")
        except Exception:  # noqa: BLE001
            return f"unreadable {tf} clock"
        due = idx[idx + pd.Timedelta(minutes=TF_MINUTES[tf])
                  <= as_of]
        dropped = due.difference(closed.index)
        if len(dropped):
            recent = due[-min(64, len(due)):]
            if int((dropped >= recent[0]).sum()):
                return (f"corrupt {tf} bar(s) dropped in the "
                        "recent closed window — time compressed")
    return None


def _vol_sequence_phases(frame: pd.DataFrame) -> dict[str, int]:
    """The vol coil-sequence phases present in one clock's frame
    (``live/vol_expansion.sequence_at`` over every bar): how many
    bars read coil / triggered / accepted / rejected.  The
    measurement core, run on the frame itself — what the clock
    reads, before any corroboration."""
    from collections import Counter

    from ..live import vol_expansion as _vol
    prep = _vol.PreparedFrame(frame)
    phases: Counter = Counter()
    for j in range(len(frame)):
        seq = _vol.sequence_at(prep, j)
        if seq is not None:
            plain = plain_dict(seq)
            phase = plain_str(plain.get("phase")) \
                if plain is not None else None
            if phase not in VOL_PHASES:
                # A homoglyph/unknown phase is a fabricated
                # count, never a phase record.
                raise ValueError(
                    f"vol sequence phase {phase!r} unknown")
            phases[phase] += 1
    return dict(phases)


def _vol_clock_role_map(clock: str) -> TimeframeRoleMap:
    """The vol family's role map for ONE formation clock: the clock
    is its own formation, trigger, entry, management and
    invalidation (the coil that formed on the clock is managed
    against that clock); context is one step up the ladder; the
    registry horizon is intraday on every clock."""
    return TimeframeRoleMap(
        context_tf=ABOVE_TF.get(clock, clock),
        formation_tf=clock, refinement_tf=None, trigger_tf=clock,
        entry_tf=clock, management_tf=clock, invalidation_tf=clock,
        expected_horizon=f"{clock} intraday")


def role_map_for(name: str) -> TimeframeRoleMap:
    """The blueprint §6 role map for ``name`` (immutable).
    Raises ValueError for anything unregistered, junk included."""
    exact = _exact_name(name)
    if exact is not None and exact in _QM_ROLE_MAPS:
        # A copy, never the shared canonical object: forging
        # the returned map must not rewrite every later map.
        return TimeframeRoleMap(**_QM_ROLE_MAPS[exact].as_dict())
    spec = spec_for(exact) if exact is not None else None
    if spec is None:
        raise ValueError(f"unregistered playbook {name!r}")
    formation = spec.native_tf
    trigger = trigger_tf_of(exact) or formation
    horizon = spec.management_horizon
    return TimeframeRoleMap(
        context_tf=ABOVE_TF.get(formation, formation),
        formation_tf=formation,
        refinement_tf=spec.refinement_tf,
        trigger_tf=trigger,
        entry_tf=trigger,
        management_tf=formation,
        invalidation_tf=formation,
        expected_horizon=f"{trigger} {horizon}")


def _clean_thesis(v) -> str:
    """A candidate thesis that may ride the record, or absent:
    bounded clean text (the bundle Thesis cap), never a
    megabyte/control-bearing string from a candidate object."""
    plain = safe_text(v, 4000, allow_empty=True, multiline=True)
    return _redact_text(plain) if plain is not None else ""


def _clean_reason(v) -> str:
    """Diagnostic reason as bounded plain text: controls/format
    characters become spaces, length capped with a marker —
    an exception message must never crash the evaluation that
    is trying to report it, nor render as another message."""
    plain = plain_str(v)
    if plain is None:
        return ""
    plain = plain[:20050]
    cleaned = "".join(
        c if (ord(c) >= 32 or c in "\n\t") and ord(c) != 127
        else " " for c in plain)
    # Format/bidi characters too (clean_text's rule, sanitized).
    cleaned = "".join(
        c if clean_text(c, 1, allow_empty=True,
                        multiline=True) is not None else " "
        for c in cleaned)
    # Markdown/HTML injection is inert in escaped HTML and
    # live in any markdown consumer of the record: strip the
    # construct, keep the words (a reason must never crash).
    cleaned = re.sub(r"!?\[([^\]]*)\]\s*\([^)]*\)", r"\1",
                     cleaned)
    cleaned = re.sub(r"<https?://[^>]*>", "", cleaned)
    cleaned = re.sub(r"<[a-zA-Z/!][^>]*>", " ", cleaned)
    cleaned = _redact_text(cleaned)
    if len(cleaned) > 20000:
        cleaned = cleaned[:20000] + "…[truncated]"
    return cleaned


@dataclass
class PlaybookResult:
    """One playbook's evaluation through the intelligence interfaces."""
    name: str
    status: str            # evaluated | no_signal | blocked | error
    role_map: TimeframeRoleMap | None
    setup: Setup | None = None
    n_candidates: int = 0
    reason: str = ""
    thesis: str = ""       # the evaluated candidate's own thesis
    clocks: dict = field(default_factory=dict)  # vol only: per-clock
    # records {role_map, status, n_candidates, setup, phases, reason}

    def __post_init__(self):
        if type(self) is not PlaybookResult:
            raise ValueError(
                f"not a PlaybookResult: {type(self).__name__}")
        self.name = clean_text(self.name, 128)
        if self.name is None or not self.name:
            raise ValueError("result name must be non-empty text")
        # Redact at storage like setup identity; a homoglyph /
        # markdown name renders as one playbook and compares
        # as another (or injects into record consumers).
        self.name = _redact_text(self.name)
        if not self.name.isascii() \
                or safe_text(self.name, 128) is None:
            raise ValueError(
                "result name is a respelled playbook identity")
        self.status = plain_str(self.status)
        if self.status not in ("evaluated", "no_signal", "blocked",
                               "error"):
            raise ValueError(f"unknown result status {self.status!r}")
        if self.role_map is not None:
            if type(self.role_map) is not TimeframeRoleMap:
                raise ValueError("result role_map malformed")
            # Owned copy: forging/mutating the caller's map
            # afterwards must not rewrite this record.
            self.role_map = TimeframeRoleMap(
                **self.role_map.as_dict())
        if self.name != self.name.strip():
            raise ValueError(
                "result name is a respelled playbook identity")
        if self.setup is not None:
            # Owned copy, same reason: a caller mutating its
            # setup to different valid geometry after
            # evaluation rewrote the evaluated record.
            self.setup = copy_setup(self.setup)
            if plain_str(self.setup.playbook) != self.name:
                raise ValueError(
                    "result setup playbook != result name")
        if self.status == "evaluated":
            # Identity (intel8c): only a registered playbook
            # evaluates, on its own canonical clocks.  A setup
            # trading under a registered name on forged clocks
            # (qm_m5 geometry on a D1 map) is a shadow trade.
            if self.name not in PLAYBOOK_NAMES:
                raise ValueError(
                    f"unregistered playbook {self.name!r} "
                    "cannot be evaluated")
            if self.role_map is None or self.role_map \
                    != role_map_for(self.name):
                raise ValueError(
                    "evaluated result role_map is not the "
                    "playbook's canonical map")
            if self.setup is not None and self.name \
                    not in VOL_PLAYBOOKS and self.setup.role_map \
                    != role_map_for(self.name):
                raise ValueError(
                    "evaluated setup clocks are not the "
                    "playbook's canonical map")
        if self.status == "evaluated":
            if self.setup is None:
                raise ValueError("evaluated result must carry a setup")
            if plain_str(self.setup.playbook) != self.name:
                raise ValueError(
                    "evaluated setup playbook != result name")
            if plain_str(self.setup.state) in (
                    "closed", "invalidated", "expired", "rejected",
                    "filled", "managed"):
                # Already executed is not a candidate either:
                # a filled setup counting as evaluated/migrated
                # dresses a past trade as a current signal.
                raise ValueError(
                    "evaluated setup is terminal, not a candidate")
            if exact_int(self.n_candidates, 1, 10**9) is None:
                raise ValueError(
                    "evaluated result must count its candidate")
        if self.status in ("no_signal",) and self.setup is not None:
            raise ValueError("no_signal result carries a setup")
        n = exact_int(self.n_candidates, 0, 10**9)
        if n is None:
            raise ValueError("result n_candidates must be exact")
        self.n_candidates = n
        if plain_str(self.reason) is None:
            raise ValueError("result reason must be text")
        self.reason = _clean_reason(self.reason)
        thesis = clean_text(self.thesis, 4000, allow_empty=True,
                            multiline=True)
        if thesis is None:
            raise ValueError(
                "result thesis must be bounded clean text")
        if safe_text(thesis, 4000, allow_empty=True,
                     multiline=True) is None:
            thesis = ""  # markdown thesis is absent, never live
        self.thesis = _redact_text(thesis)
        # Per-clock records are validated like the top level: a
        # fabricated evaluated clock (junk setup, invented
        # count/phases) is not a vol record (intel6a).
        clocks = plain_dict(self.clocks)
        if clocks is None:
            raise ValueError("result clocks must be a dict")
        if clocks and self.name not in VOL_PLAYBOOKS:
            raise ValueError(
                "result clocks are vol-only records")
        clean_clocks = {}
        for clock, raw_rec in clocks.items():
            clock = plain_tf(clock)
            rec = plain_dict(raw_rec)
            if clock not in VOL_CLOCKS or rec is None \
                    or set(rec) != {
                        "role_map", "status", "n_candidates",
                        "setup", "phases", "reason"}:
                raise ValueError("result clock record malformed")
            status = plain_str(rec["status"])
            if status not in ("evaluated", "no_signal", "blocked",
                              "error"):
                raise ValueError("result clock status malformed")
            role_map = rec["role_map"]
            if type(role_map) is not TimeframeRoleMap:
                raise ValueError("result clock role_map malformed")
            role_map = TimeframeRoleMap(**role_map.as_dict())
            if role_map != _vol_clock_role_map(clock):
                # Formation alone is not the clock contract:
                # an H4 record on M1 trigger/entry clocks is
                # a shadow clock (intel8c).
                raise ValueError(
                    "result clock role_map is not the clock's "
                    "canonical map")
            setup = rec["setup"]
            if setup is not None:
                setup = copy_setup(setup)
                if plain_str(setup.playbook) != self.name:
                    raise ValueError(
                        "result clock setup playbook != name")
                if setup.role_map != _vol_clock_role_map(clock):
                    raise ValueError(
                        "result clock setup clocks are not the "
                        "clock's canonical map")
            count = exact_int(rec["n_candidates"], 0, 10**9)
            if count is None:
                raise ValueError("result clock count malformed")
            if status == "evaluated" and (
                    setup is None or count < 1 or plain_str(
                        setup.state) in ("closed", "invalidated",
                                         "expired", "rejected",
                                         "filled", "managed")):
                raise ValueError(
                    "evaluated clock must carry its candidate")
            if status != "evaluated" and setup is not None:
                raise ValueError(
                    f"{status} clock carries a setup")
            phases = plain_dict(rec["phases"])
            if phases is None or any(
                    plain_str(k) not in VOL_PHASES
                    or exact_int(v, 0, 10**9) is None
                    for k, v in phases.items()):
                raise ValueError("result clock phases malformed")
            if plain_str(rec["reason"]) is None:
                raise ValueError("result clock reason malformed")
            clean_clocks[clock] = {
                "role_map": role_map, "status": status,
                "n_candidates": count, "setup": setup,
                "phases": {plain_str(k): exact_int(v, 0, 10**9)
                           for k, v in phases.items()},
                "reason": _clean_reason(rec["reason"])}
        self.clocks = clean_clocks
        if clean_clocks:
            # The top record is the sum of its clocks, never a
            # fabricated count stapled to honest clock records;
            # an evaluated clock under a no_signal top is two
            # truths for one evaluation.
            if self.n_candidates != sum(
                    rec["n_candidates"]
                    for rec in clean_clocks.values()):
                raise ValueError(
                    "result n_candidates != sum of clock counts")
            if self.status == "no_signal" and any(
                    rec["status"] == "evaluated"
                    for rec in clean_clocks.values()):
                raise ValueError(
                    "no_signal result carries an evaluated clock")
        if self.status == "evaluated" \
                and self.name in VOL_PLAYBOOKS:
            # The top setup IS one clock's evaluated setup
            # (the latest across clocks), never a different
            # trade stapled to the clock records.
            top = self.setup
            matched = top is not None and any(
                rec["status"] == "evaluated"
                and rec["setup"] is not None
                and rec["setup"].role_map == top.role_map
                and rec["setup"].direction == top.direction
                and rec["setup"].entry == top.entry
                and rec["setup"].stop == top.stop
                and rec["setup"].targets == top.targets
                and rec["setup"].formed_ts == top.formed_ts
                for rec in clean_clocks.values())
            if not matched:
                raise ValueError(
                    "vol evaluated setup matches no evaluated "
                    "clock record")

    def as_dict(self) -> dict:
        # Serialize ONE revalidated record (intel8c): fields
        # forged past construction (terminal setup under an
        # evaluated status, shadow clocks, junk clock records)
        # serialize as an error, never as the claim.  The
        # defensive tail only shapes that error record.
        try:
            clean = PlaybookResult(
                name=self.name, status=self.status,
                role_map=self.role_map, setup=self.setup,
                n_candidates=self.n_candidates,
                reason=self.reason, thesis=self.thesis,
                clocks=self.clocks)
        except (ValueError, TypeError, AttributeError):
            clean = None
        if clean is not None:
            return {
                "playbook": _redact_text(clean.name),
                "status": clean.status,
                "role_map": (clean.role_map.as_dict()
                             if clean.role_map is not None
                             else None),
                "setup": (clean.setup.as_dict()
                          if clean.setup is not None
                          and clean.status in (
                              "evaluated", "blocked", "error")
                          else None),
                "n_candidates": clean.n_candidates,
                "reason": clean.reason,
                "thesis": clean.thesis,
                "clocks": {
                    clock: {
                        "role_map": rec["role_map"].as_dict(),
                        "status": rec["status"],
                        "n_candidates": rec["n_candidates"],
                        "setup": (rec["setup"].as_dict()
                                  if rec["setup"] is not None
                                  else None),
                        "phases": dict(rec["phases"]),
                        "reason": rec["reason"]}
                    for clock, rec in clean.clocks.items()},
            }
        clocks = plain_dict(getattr(self, "clocks", None)) or {}

        def _role(v):
            if not isinstance(v, TimeframeRoleMap):
                return None
            try:
                return TimeframeRoleMap(**v.as_dict()).as_dict()
            except (ValueError, TypeError, AttributeError):
                return None

        def _phases(v):
            plain = plain_dict(v)
            if plain is None:
                return {}
            return {plain_str(k): exact_int(val, 0, 10**9)
                    for k, val in plain.items()
                    if plain_str(k) in VOL_PHASES
                    and exact_int(val, 0, 10**9) is not None}

        def _count(v):
            n = exact_int(v, 0, 10**9)
            return n if n is not None else 0

        clean_clocks = {}
        for clock, raw_rec in clocks.items():
            clock = plain_tf(clock)
            rec = plain_dict(raw_rec)
            if clock not in VOL_CLOCKS or rec is None:
                continue
            clean_clocks[clock] = {
                "role_map": _role(rec.get("role_map")),
                "status": "error",
                "n_candidates": _count(rec.get("n_candidates")),
                "setup": None,
                "phases": _phases(rec.get("phases")),
                "reason": _clean_reason(rec.get("reason"))}
        name = plain_str(getattr(self, "name", None))
        return {
            "playbook": _redact_text(
                name if name is not None
                else repr(getattr(self, "name", None))[:128]),
            "status": "error",
            "role_map": _role(getattr(self, "role_map", None)),
            "setup": None,
            "n_candidates": _count(
                getattr(self, "n_candidates", None)),
            "reason": _clean_reason(getattr(self, "reason", "")),
            "thesis": _clean_thesis(getattr(self, "thesis", "")),
            "clocks": clean_clocks,
        }

def _signal_ts(sig, trig_frame: pd.DataFrame) -> pd.Timestamp:
    """A candidate signal's formed time: the signal's own timestamp
    when it carries one (the signal bar's real time on the frame it
    was built on), else the trigger frame's bar at its index.
    Narrative's signal index points into its M15 entry frame, not
    the trigger frame — the timestamp is the frame-independent
    fact, so it is the primary source."""
    ts = getattr(sig, "timestamp", None)
    if ts is not None:
        return to_utc(ts)  # numeric/NaT/junk refused, not guessed
    # Exact bar index only: -1 wrapped to the last bar, True read
    # as bar 1, 1.9 truncated — all fabricated a formed time.
    if not isinstance(trig_frame, pd.DataFrame) \
            or not isinstance(trig_frame.index, pd.DatetimeIndex) \
            or trig_frame.index.tz is None:
        raise ValueError("candidate trigger frame has no aware clock")
    idx = exact_int(getattr(sig, "index", None),
                    0, len(trig_frame) - 1)
    if idx is None:
        raise ValueError(
            f"candidate index {getattr(sig, 'index', None)!r} is "
            "not an exact bar index")
    return to_utc(trig_frame.index[idx])


def _candidate_ts(cand, trig_frame: pd.DataFrame) -> pd.Timestamp | None:
    """A candidate's signal time, or None when the signal carries
    no usable time (no timestamp and no index into the trigger
    frame) — such a candidate cannot be placed at or before as_of
    and is skipped by the caller."""
    try:
        return _signal_ts(cand.outcome.signal, trig_frame)
    except Exception:  # noqa: BLE001
        return None


def _distinct_candidates(cands, trig_frame) -> list:
    """Candidates with aliases collapsed: the same object (or
    the same signal facts) repeated is ONE candidate, never
    many earners inflating the count.  Unreadable signals key
    by identity only — they are skipped downstream anyway."""
    seen_ids = set()
    seen_facts = []
    out = []
    for cand in cands:
        facts = None
        try:
            sig = cand.outcome.signal
            ts = _candidate_ts(cand, trig_frame)
            targets = plain_list(sig.targets) \
                if sig.targets is not None else []
            raw = (ts, exact_int(sig.direction, -1, 1),
                   finite_number(sig.entry_ref),
                   finite_number(sig.invalidation),
                   tuple(finite_number(t) for t in targets)
                   if targets is not None else None)
            if ts is not None and None not in raw[1:] \
                    and raw[4] is not None and all(
                        t is not None for t in raw[4]):
                facts = raw
        except Exception:  # noqa: BLE001 - identity key stands
            facts = None
        if facts is None:
            if id(cand) in seen_ids:
                continue
            seen_ids.add(id(cand))
        else:
            # Sub-tick twins (entry +0.001) are one
            # candidate stated twice, never two votes
            # inflating the count (reader12c).
            if any(f[0] == facts[0] and f[1] == facts[1]
                   and abs(f[2] - facts[2]) <= 0.01
                   and abs(f[3] - facts[3]) <= 0.01
                   and len(f[4]) == len(facts[4])
                   and all(abs(a - b) <= 0.01 for a, b
                           in zip(f[4], facts[4],
                                  strict=True))
                   for f in seen_facts):
                continue
            seen_facts.append(facts)
        out.append(cand)
    return out


def _fresh_candidate(ts, frame, as_of, tf=None) -> bool:
    """A candidate must come from the frame that was scanned:
    its signal bar lies inside the trigger frame's span and
    at or before as_of.  A candidate stamped a year before
    the frame begins was not found in this scan — evaluating
    it as the current setup is a stale signal dressed as a
    live one.  (The latest candidate inside a long frame is
    the slice's setup, however old within that frame.)  A
    candidate at/after the scanned frame's last bar CLOSE
    likewise was never in the scan — its bar had not closed
    into the frame (intel6a forming-bar candidate)."""
    if not len(frame) or not frame.index[0] <= ts <= as_of:
        return False
    # Bar opens are minute-aligned (M1 is the finest clock);
    # a sub-minute signal time is intrabar/fabricated, never
    # a bar the scan produced.
    if getattr(ts, "second", 1) or getattr(ts, "microsecond", 1) \
            or getattr(ts, "nanosecond", 0):
        return False
    tf = plain_tf(tf)
    if tf is not None:
        last_close = frame.index[-1] + pd.Timedelta(
            minutes=TF_MINUTES[tf])
        if ts >= last_close:
            return False
    return True


def _candidate_to_setup(name: str, cand, trig_frame: pd.DataFrame,
                        as_of: pd.Timestamp,
                        role_map: TimeframeRoleMap | None = None,
                        expected_ts: pd.Timestamp | None = None) -> Setup:
    """Convert the latest candidate into a Setup with its role map.
    The setup is the playbook's own signal — entry/stop/targets are
    its geometry, not invented — and it walks the lifecycle to
    ``candidate``, as the bundle's QM setup does.  ``role_map`` is
    the per-clock map for multi-clock playbooks (vol); otherwise
    the playbook's own map."""
    name = clean_text(name, 128)
    if name is None or not name:
        raise ValueError(f"candidate playbook name {name!r}")
    sig = cand.outcome.signal
    formed_ts = _signal_ts(sig, trig_frame)
    if expected_ts is not None and formed_ts != expected_ts:
        # Flipping signal: the timestamp that passed the
        # freshness check is not the one being converted.
        raise ValueError(
            "candidate timestamp changed during evaluation")
    as_of_ts = _as_of_ts(as_of)
    if as_of_ts is None:
        raise ValueError(f"candidate as_of {as_of!r} unreadable")
    as_of = as_of_ts
    direction = exact_int(getattr(sig, "direction", None), -1, 1)
    if direction not in (1, -1):
        raise ValueError(f"candidate direction {sig.direction!r}")
    def _price(v):
        f = finite_number(v)
        if f is None:
            raise ValueError(
                f"candidate price {v!r} is not finite")
        return f
    raw_targets = plain_list(sig.targets) \
        if sig.targets is not None else []
    if raw_targets is None:
        # A string target list would iterate its characters
        # into fabricated prices ("123" -> 1, 2, 3); a lying
        # list invents targets its storage does not hold.
        raise ValueError(
            f"candidate targets {sig.targets!r}")
    if role_map is not None and not isinstance(
            role_map, TimeframeRoleMap):
        raise ValueError("candidate role_map malformed")
    role_map = role_map or role_map_for(name)
    if not isinstance(trig_frame, pd.DataFrame) \
            or not _fresh_candidate(formed_ts, trig_frame, as_of,
                                    role_map.trigger_tf):
        # An ancient/future/sub-minute candidate was not found
        # in this scan; converting it dresses a stale signal
        # as the current setup (intel8c).
        raise ValueError(
            f"candidate formed {formed_ts} is not fresh in "
            f"the scanned frame at {as_of}")
    setup = Setup(
        setup_id=(f"{name}-{formed_ts.strftime('%Y%m%d-%H%M')}-"
                  f"{'long' if direction > 0 else 'short'}"),
        playbook=name,
        playbook_version=f"{name} v1 ({PLAYBOOK_VERSION})",
        direction=direction,
        entry=_price(sig.entry_ref),
        stop=_price(sig.invalidation),
        targets=[_price(t) for t in raw_targets],
        role_map=role_map, formed_ts=formed_ts)
    setup.transition("formed", f"{name} pattern formed", formed_ts)
    setup.transition("refined", "structural context checked", formed_ts)
    setup.transition("armed", f"{name} level armed", formed_ts)
    setup.transition("triggered", f"price reached the {name} level",
                     formed_ts)
    setup.transition("candidate", "evaluated as a candidate", as_of)
    return setup


def _evaluate_vol(name: str, frames: dict[str, pd.DataFrame],
                    states: dict, as_of: pd.Timestamp,
                    raw_frames: dict | None = None) -> PlaybookResult:
    """Evaluate a vol playbook across its full H4/H1/M15 contract.

    One fresh instance per clock, the clock threaded with
    ``set_formation_tf`` and the slice's own situation threaded with
    ``set_situation`` (the multi-timeframe corroboration read comes
    from the slice's independent frames, never a single-indicator
    read).  Each clock's record names what that clock read:
    sequence phases in the frame, candidates, and why no signal.
    The top-level setup is the latest candidate across clocks."""
    role_map = role_map_for(name)
    spec = spec_for(name)
    frames = plain_dict(frames) or {}
    raw_frames = plain_dict(raw_frames) or {}
    try:
        sit = situation_from_slice(states, frames, as_of)
    except Exception as e:  # noqa: BLE001
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"situation read failed: {type(e).__name__}: {e}")
    if plain_dict(sit) is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason="situation read did not return a record")
    sit = plain_dict(sit)
    clocks: dict[str, dict] = {}
    latest: tuple | None = None  # (ts, cand, clock)
    total_cands = 0
    for clock in VOL_CLOCKS:
        clock_rm = _vol_clock_role_map(clock)
        frame = frames.get(clock)
        health = _frame_health(
            (raw_frames or {}).get(clock, frame), frame, clock,
            as_of)
        if health is not None:
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": {},
                "reason": health}
            continue
        try:
            phases = _vol_sequence_phases(frame)
        except Exception as e:  # noqa: BLE001
            # A failed phase read is not "no sequence in the
            # frame": that claim would be fabricated.
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": {},
                "reason": f"{clock}: sequence phase read "
                          f"failed: {type(e).__name__}: {e}"}
            continue
        try:
            pb = spec.playbook_class()
            pb.set_formation_tf(clock)
            pb.set_situation(sit)
            from ..playbooks.base import EngineContext
            ctx = EngineContext(df=frame, states=[], years=1.0,
                                instrument="XAUUSD")
            cands = pb.candidates(ctx)
        except Exception as e:  # noqa: BLE001
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": phases,
                "reason": f"{type(e).__name__}: {e}"}
            continue
        cand_list = _candidate_list(cands)
        if cand_list is None:
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": phases,
                "reason": f"{clock}: candidates() returned "
                          f"{type(cands).__name__}, not a list"}
            continue
        cands = _distinct_candidates(cand_list, frame)
        total_cands += len(cands)
        at_or_before = []
        for cand in cands:
            ts = _aware(_candidate_ts(cand, frame))
            if ts is not None and _fresh_candidate(
                    ts, frame, as_of, clock):
                at_or_before.append((ts, cand))
        at_or_before.sort(key=lambda pair: pair[0])
        # Why no signal, in the clock's own words: no sequence at
        # all, or sequences that died on corroboration (no other
        # timeframe contracting at as_of — the nearest ratios ride
        # on the reason so the claim is checkable).
        reason = (f"{clock}: {len(cands)} candidates in the frame, "
                  f"{len(at_or_before)} at or before {as_of}; "
                  f"sequence phases {phases}")
        if not at_or_before:
            resolved = phases.get("accepted", 0) + phases.get("rejected", 0)
            if resolved:
                per_tf = plain_dict(sit.get("per_tf")) or {}
                ratios = []
                for tf, raw_rec in per_tf.items():
                    rec = plain_dict(raw_rec)
                    vol = plain_dict(rec.get("volatility")) \
                        if rec else None
                    ratio = finite_number(vol.get("atr_ratio")) \
                        if vol else None
                    if ratio is not None and plain_tf(tf):
                        ratios.append((ratio, plain_tf(tf)))
                ratios.sort()
                nearest = ", ".join(
                    f"{tf} {ratio:.2f}" for ratio, tf in ratios[:2])
                reason += (f"; {resolved} resolved escape(s) found but "
                           f"none corroborated — no other timeframe's "
                           f"ATR state reads contracting at as_of "
                           f"(nearest: {nearest}; threshold 0.75)")
            elif not phases:
                reason += "; no coil/triggered/accepted/rejected " \
                    "sequence in the frame at all"
        if at_or_before:
            latest_ts, latest_cand = at_or_before[-1]
            try:
                clock_setup = _candidate_to_setup(
                    name, latest_cand, frame, as_of,
                    role_map=clock_rm, expected_ts=latest_ts)
            except ValueError as e:
                # Degenerate geometry (wrong-side stop/target) is
                # not a tradeable setup and not an engine error:
                # the live geometry floor refuses it the same way.
                clocks[clock] = {
                    "role_map": clock_rm, "status": "no_signal",
                    "n_candidates": len(cands), "setup": None,
                    "phases": phases,
                    "reason": (reason + f"; latest candidate geometry "
                               f"refused: {e}")}
                continue
            except Exception as e:  # noqa: BLE001
                clocks[clock] = {
                    "role_map": clock_rm, "status": "error",
                    "n_candidates": len(cands), "setup": None,
                    "phases": phases,
                    "reason": (reason + f"; setup conversion failed: "
                               f"{type(e).__name__}: {e}")}
                continue
            clocks[clock] = {
                "role_map": clock_rm, "status": "evaluated",
                "n_candidates": len(cands), "setup": clock_setup,
                "phases": phases,
                "reason": (reason + f"; latest candidate formed "
                           f"{latest_ts}")}
            if latest is None or latest_ts > latest[0]:
                latest = (latest_ts, latest_cand, clock)
        else:
            clocks[clock] = {
                "role_map": clock_rm, "status": "no_signal",
                "n_candidates": len(cands), "setup": None,
                "phases": phases, "reason": reason}
    error_clocks = [c for c in VOL_CLOCKS
                    if clocks[c]["status"] == "error"]
    if error_clocks:
        # The vol contract is all three clocks; a missing/errored
        # clock is an error (like a non-vol missing frame), never
        # an honest-looking no_signal.
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            n_candidates=total_cands,
            reason=(f"vol clock(s) {error_clocks} could not be "
                    f"evaluated; per-clock: " + "; ".join(
                        f"{c}: {clocks[c]['reason']}"
                        for c in VOL_CLOCKS)),
            clocks=clocks)
    if latest is not None:
        latest_ts, latest_cand, latest_clock = latest
        thesis = _clean_thesis(getattr(latest_cand, "thesis", ""))
        setup = clocks[latest_clock]["setup"]
        return PlaybookResult(
            name=name, status="evaluated", role_map=role_map,
            setup=setup, n_candidates=total_cands,
            reason=(f"latest candidate formed {latest_ts} on "
                    f"{latest_clock} ({total_cands} across "
                    f"H4/H1/M15)"),
            thesis=thesis,
            clocks=clocks)
    return PlaybookResult(
        name=name, status="no_signal", role_map=role_map,
        n_candidates=total_cands,
        reason=(f"no {name} candidate at or before {as_of} on any "
                f"of H4/H1/M15 ({total_cands} in the frames); "
                f"per-clock: " + "; ".join(
                    f"{c}: {clocks[c]['reason']}" for c in VOL_CLOCKS)),
        clocks=clocks)


def evaluate_playbook(name: str, frames: dict[str, pd.DataFrame],
                      states: dict, as_of: pd.Timestamp) -> PlaybookResult:
    """Evaluate one playbook through the intelligence interfaces.

    ``frames``/``states`` are the slice's independent nine-timeframe
    frames/states; ``as_of`` is the decision instant.  The playbook
    runs its own ``candidates`` on its own formation/trigger frames
    and the latest candidate at or before ``as_of`` becomes the
    setup — or an honest no-signal / blocked / error result.  The
    vol family is evaluated across its full H4/H1/M15 contract
    (see ``_evaluate_vol``); the states-gated playbooks scan on
    real featurized MarketStates for their formation frame."""
    exact = _exact_name(name)
    spec = spec_for(exact) if exact is not None else None
    if spec is None:
        # Honest error, no fabricated role map: an unregistered
        # playbook has no declared clocks to report.
        safe_name = exact if exact is not None \
            and exact == exact.strip() and exact \
            and exact.isascii() \
            and safe_text(exact, 128) is not None else "unregistered"
        return PlaybookResult(
            name=safe_name,
            status="error", role_map=None,
            reason=f"unregistered playbook {name!r}")
    name = exact
    role_map = role_map_for(name)
    frames = plain_dict(frames) or {}
    states = plain_dict(states) or {}
    as_of_ts = _as_of_ts(as_of)
    if as_of_ts is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"unreadable as_of {as_of!r}")
    as_of = as_of_ts
    # A junk frame value is an honest error, never a silent
    # no_signal: closed_bars would empty it and the total
    # playbook seams (play3) no longer raise to report it.
    for tf in list(frames) + list(states):
        if isinstance(tf, str) and plain_tf(tf) is None \
                and plain_str(tf).strip().upper() in TF_MINUTES:
            return PlaybookResult(
                name=name, status="error", role_map=role_map,
                reason=f"respelled timeframe key {tf!r}")
    for tf, f in frames.items():
        if plain_tf(tf) and not isinstance(f, pd.DataFrame):
            return PlaybookResult(
                name=name, status="error", role_map=role_map,
                reason=f"junk frame for {tf}: {type(f).__name__}")
    # Decision reads closed bars only: a frame carrying future
    # bars must not let the scan itself look ahead (candidate
    # timestamps alone do not undo a future-informed detection).
    raw_frames = frames
    frames = {tf: closed_bars(f, tf, as_of) if plain_tf(tf) else f
              for tf, f in frames.items()}
    if name in VOL_PLAYBOOKS:
        return _evaluate_vol(name, frames, states, as_of,
                             raw_frames=raw_frames)
    formation_tf = spec.native_tf
    trigger_tf = trigger_tf_of(name) or formation_tf
    form_frame = frames.get(formation_tf)
    trig_frame = frames.get(trigger_tf)
    for tf in dict.fromkeys((formation_tf, trigger_tf)):
        health = _frame_health(raw_frames.get(tf), frames.get(tf),
                               tf, as_of)
        if health is not None:
            return PlaybookResult(
                name=name, status="error", role_map=role_map,
                reason=health)
    # States-gated playbooks scan on real featurized MarketStates
    # for their formation frame (the runner's _scan_states shape);
    # every other playbook ignores the argument and keeps [].
    mstates: list = []
    if name in STATES_GATED:
        try:
            mstates = market_states_for(formation_tf, form_frame)
        except Exception as e:  # noqa: BLE001
            return PlaybookResult(
                name=name, status="blocked", role_map=role_map,
                reason=(f"{name} needs_states: featurization of the "
                        f"{formation_tf} formation frame failed "
                        f"({type(e).__name__}: {e}) — cannot scan "
                        f"without featurized MarketStates."))
    try:
        pb = spec.playbook_class()
        # Aux frames actually threaded must be healthy clocks:
        # a stale/corrupt H4/M5/H1/D1 handed to set_h4_frame /
        # set_frames (or narrative's attrs) silently informed
        # the scan with a 2020 read.  Absent aux stays absent
        # (optional threading); present-but-unhealthy is error.
        aux_tfs = []
        if hasattr(pb, "set_h4_frame"):
            aux_tfs.append("H4")
        if hasattr(pb, "set_frames"):
            aux_tfs += ["M5", "H1", "H4", "D1"]
        if name == "narrative":
            aux_tfs += [tf for tf in NINE_TFS if tf in frames]
        for tf in dict.fromkeys(aux_tfs):
            if tf in (formation_tf, trigger_tf) \
                    or tf not in raw_frames:
                continue
            health = _frame_health(raw_frames.get(tf),
                                   frames.get(tf), tf, as_of)
            if health is not None:
                return PlaybookResult(
                    name=name, status="error", role_map=role_map,
                    reason=f"aux frame unhealthy: {health}")
        # Thread the family's own frame APIs (the runner's shape):
        # two-clock families get their formation frame; the range
        # family gets its H4 frame; vol gets its formation clock.
        if hasattr(pb, "set_formation"):
            pb.set_formation(form_frame, formation_tf)
        if hasattr(pb, "set_h4_frame"):
            pb.set_h4_frame(frames.get("H4")
                            if isinstance(frames.get("H4"),
                                          pd.DataFrame) else None)
        if hasattr(pb, "set_formation_tf"):
            pb.set_formation_tf(formation_tf)
        if hasattr(pb, "set_frames"):
            try:
                pb.set_frames(frames.get("M5"), frames.get("H1"),
                              frames.get("H4"), frames.get("D1"))
            except TypeError:
                pb.set_frames(frames.get("M5"), frames.get("H1"),
                              frames.get("H4"))
        # Narrative reads the slice's frames from the trigger
        # frame's attrs (real M15/M5, never fabricated).  Copy so
        # the shared frame is not mutated.
        scan_frame = trig_frame
        if name == "narrative":
            scan_frame = trig_frame.copy()
            scan_frame.attrs["frames"] = {
                tf: frames[tf] for tf in NINE_TFS if tf in frames}
        from ..playbooks.base import EngineContext
        ctx = EngineContext(df=scan_frame, states=mstates, years=1.0,
                            instrument="XAUUSD")
        cands = pb.candidates(ctx)
    except Exception as e:  # noqa: BLE001
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"{type(e).__name__}: {e}")
    # Latest candidate at or before as_of (by the signal's own
    # timestamp — the frame-independent fact).  A candidate with no
    # usable time is skipped, not placed.
    cand_list = _candidate_list(cands)
    if cand_list is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=(f"candidates() returned "
                    f"{type(cands).__name__}, not a list"))
    cands = _distinct_candidates(cand_list, trig_frame)
    at_or_before = []
    for cand in cands:
        ts = _aware(_candidate_ts(cand, trig_frame))
        if ts is None:
            continue
        if _fresh_candidate(ts, trig_frame, as_of, trigger_tf):
            at_or_before.append((ts, cand))
    if not at_or_before:
        return PlaybookResult(
            name=name, status="no_signal", role_map=role_map,
            n_candidates=0,
            reason=(f"no fresh {name} candidate at or before "
                    f"{as_of} ({len(cands)} in the full frame; "
                    "stale candidates are not current setups)"))
    at_or_before.sort(key=lambda pair: pair[0])
    latest_ts, latest = at_or_before[-1]
    thesis = _clean_thesis(getattr(latest, "thesis", ""))
    try:
        setup = _candidate_to_setup(
            name, latest, trig_frame, as_of,
            expected_ts=latest_ts)
    except ValueError as e:
        # Degenerate geometry (e.g. range_qm neckline break closing
        # past mid, target behind entry — battery 2026-12-13) is
        # not a tradeable setup and not an engine error: the live
        # geometry floor refuses it the same way. Named no_signal.
        return PlaybookResult(
            name=name, status="no_signal", role_map=role_map,
            n_candidates=0,
            reason=(f"latest {name} candidate formed {latest_ts} "
                    f"geometry refused: {e} "
                    f"({len(cands)} in the frame)"))
    except Exception as e:  # noqa: BLE001
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            n_candidates=len(cands),
            reason=f"setup conversion failed: {type(e).__name__}: {e}")
    return PlaybookResult(
        name=name, status="evaluated", role_map=role_map, setup=setup,
        n_candidates=len(cands),
        reason=(f"latest candidate formed {latest_ts} "
                f"({len(cands)} in the frame)"),
        thesis=thesis)


def evaluate_all(frames: dict[str, pd.DataFrame], states: dict,
                 as_of: pd.Timestamp) -> dict[str, PlaybookResult]:
    """Evaluate every registered playbook (PLAYBOOK_NAMES).
    A playbook that errors is reported as an error result, never an exception
    escaping the evaluation."""
    results: dict[str, PlaybookResult] = {}
    for name in PLAYBOOK_NAMES:
        try:
            results[name] = evaluate_playbook(
                name, frames, states, as_of)
        except Exception as e:  # noqa: BLE001
            results[name] = PlaybookResult(
                name=name, status="error", role_map=None,
                reason=f"evaluation failed: {type(e).__name__}: {e}")
    return results


def migration_status(results: dict[str, PlaybookResult]) -> dict:
    """The migration record: which playbooks are migrated (evaluated
    or honest no-signal through the intelligence interfaces) and
    which remain (blocked / error, with reasons).  Junk entries
    remain, named — never a crash, never counted migrated."""
    results = plain_dict(results) or {}
    migrated: list[str] = []
    remaining: dict[str, str] = {}
    evaluated: list[str] = []
    no_signal: list[str] = []
    for name, result in results.items():
        raw_key = plain_str(name) if isinstance(name, str) \
            else repr(name)
        # A secret-shaped key never rides the record verbatim.
        key = _redact_text(raw_key[:128])
        status = plain_str(getattr(result, "status", None))
        setup = getattr(result, "setup", None)
        # Honest = a REGISTERED playbook, filed under its exact
        # name, whose whole record revalidates (intel8c: an
        # unregistered/respelled name counted as migrated, and
        # forged clock records under an honest top level were
        # never looked at).  Reconstruction re-checks identity,
        # canonical clocks, setup/clock coherence and counts.
        honest = False
        if raw_key in PLAYBOOK_NAMES \
                and type(result) is PlaybookResult \
                and plain_str(result.name) == raw_key \
                and status in ("evaluated", "no_signal"):
            try:
                clean = PlaybookResult(
                    name=result.name, status=result.status,
                    role_map=result.role_map, setup=result.setup,
                    n_candidates=result.n_candidates,
                    reason=result.reason, thesis=result.thesis,
                    clocks=result.clocks)
                honest = clean.role_map is not None \
                    and clean.role_map == role_map_for(raw_key) \
                    and (status != "evaluated" or (
                        clean.setup is not None
                        and plain_str(clean.setup.state) not in (
                            "closed", "invalidated", "expired",
                            "rejected", "filled", "managed")
                        and clean.n_candidates >= 1))
            except (ValueError, TypeError, AttributeError):
                honest = False
        if honest:
            migrated.append(key)
            (evaluated if status == "evaluated"
             else no_signal).append(key)
        else:
            reason = _clean_reason(getattr(result, "reason", ""))
            if key in remaining:
                # Redacted/truncated keys must not merge two
                # remaining entries into one record line.
                suffix = 2
                while f"{key}#{suffix}" in remaining:
                    suffix += 1
                key = f"{key}#{suffix}"
            remaining[key] = (
                reason if reason
                and status not in ("evaluated", "no_signal") else
                f"invalid result (status {status!r}, "
                f"setup {'present' if setup is not None else 'absent'})")
    return {
        "total": len(results),
        "migrated": sorted(migrated),
        "n_migrated": len(migrated),
        "remaining": dict(sorted(remaining.items())),
        "n_remaining": len(remaining),
        "evaluated": sorted(evaluated),
        "no_signal": sorted(no_signal),
    }
