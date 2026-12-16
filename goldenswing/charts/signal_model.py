"""Shared signal-view truth: the ONE model behind the PNG chart and
the HTML page.

Both renderers take the same inputs — the decision score recorded
for the signal (never the sleeve-base placeholder that lives on the
signal object), the structural invalidation AND the broker stop when
one is known — and both derive the same panel roles, the same
effective R, and the same label de-collision from this module. The
renderers differ only in medium (pixels vs DOM); they never differ
in what the trade was.

Honesty rules, enforced here so neither renderer can drift:
- a missing decision score renders as "Score unavailable", never as
  a placeholder number;
- a missing broker stop renders as "pending at placement", never as
  the structural stop relabeled;
- a panel's role comes from the placing route + entry clock, never
  from a hardcoded "H1 is the trigger" label.
"""

from __future__ import annotations

import math
import re as _re
from dataclasses import dataclass, field

_NATIVE_PLAYBOOKS = ("qm_m5", "qm_d1")


def _fin(x):
    """Finite non-bool, non-string float, else None.

    A string price ("3700") is corrupt data, not a price; a huge
    int (10**400) overflows float() and is likewise absent.
    Absurd magnitude (1e308) is corrupt too: drawn, it destroys
    every axis it touches."""
    if isinstance(x, bool) or x is None \
            or isinstance(x, (str, bytes)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


_EPOCH_CAP = 4102444800.0  # 2100-01-01 UTC; beyond is corrupt


def _epoch(x):
    v = _fin(x)
    return v if v is not None and 0 <= v <= _EPOCH_CAP else None


def _price(x):
    v = _fin(x)
    return v if v is not None and v > 0 else None


def _direction(x):
    """Exactly +/-1, else 0 (unknown — never a fabricated side)."""
    if isinstance(x, (bool, str, bytes)):
        return 0
    try:
        v = int(x)
    except (TypeError, ValueError, OverflowError):
        return 0
    return v if v == x and v in (1, -1) else 0


def _bias(x):
    if isinstance(x, (bool, str, bytes)):
        return 0
    try:
        v = int(x)
    except (TypeError, ValueError, OverflowError):
        return 0
    return v if v == x and v in (1, -1) else 0


def _text(x):
    return x.strip() if isinstance(x, str) else ""


def _price_list(values):
    """Finite positive prices from a real sequence; a string is
    never iterated into per-character targets."""
    if isinstance(values, (str, bytes, dict)) or values is None:
        return []
    out = []
    try:
        for i, t in enumerate(values):
            if i >= 10000:  # bounded scan; a ladder is not 10k legs
                break
            v = _price(t)
            if v is not None:
                out.append(v)
    except TypeError:
        return []
    return out



#: Clocks a chart role may name (the nine-ladder plus W1/MN1,
#: mirroring the registry's KNOWN_TFS — charts sits below
#: execution, so the vocabulary is restated, not imported).
_KNOWN_TFS = frozenset({
    "M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1",
    "W1", "MN1"})


def panel_role(tf: str, *, playbook: str, entry_clock: str) -> str:
    """Role of one timeframe panel for this signal's route.

    The entry clock is the entry panel. On native routes (qm_m5 /
    qm_d1) H1 is context, not the trigger — the trigger lives on the
    entry clock. On H1-roster routes H1 is the trigger. H4/D1 are
    structure on every route; anything else is context.
    """
    tf, playbook, entry_clock = _text(tf), _text(playbook), \
        _text(entry_clock)
    # Junk vocabulary is not a clock: "EVIL" == "EVIL" named a
    # fabricated entry panel.
    if tf not in _KNOWN_TFS:
        return "context"
    if entry_clock not in _KNOWN_TFS:
        entry_clock = ""
    if tf and tf == entry_clock:
        return "entry"
    if playbook in _NATIVE_PLAYBOOKS:
        return "structure" if tf in ("H4", "D1") else "context"
    if tf == "H1":
        return "trigger"
    if tf in ("H4", "D1"):
        return "structure"
    return "context"


def score_value(x) -> float | None:
    """A plausible decision score or None: 1e14 rendered as a
    measured score is corrupt data wearing a number."""
    v = _fin(x)
    return v if v is not None and abs(v) <= 10000.0 else None


def score_text(decision_score: float | None, *,
               fallback: float | None = None) -> str:
    """Score line for a page: the decision score, or the honest gap."""
    v = score_value(decision_score)
    if v is None:
        v = score_value(fallback)
    if v is None:
        return "Score unavailable"
    return f"Score {v:.0f}"


# ------------------------------------------------------------ chart clocks
# SPEC §8.1: every chart role renders on the clock the SCENARIO
# declares, never on a timeframe a renderer chose privately.
# Role A renders on the management clock (the position's truth),
# role B on the context clock (formation clock for scenario-born
# setups), role C on the entry clock.  The resolver below is the
# ONE place that decision is made; renderers take a ChartClocks
# and draw what it says.  Route names are the registry's route
# strings (execution.playbook_registry) — charts sits below
# execution, so the runner passes them in as plain strings.
_FAMILY_ROUTES = frozenset({
    "volatility_expansion", "trend_momentum", "auction_value",
    "mean_reversion", "session_range",
})



def _tf(x) -> str:
    """An exact known clock name, else "" (junk TF vocabulary
    is absent, never a rendered clock)."""
    v = _text(x)
    return v if v in _KNOWN_TFS else ""


@dataclass(frozen=True)
class ChartClocks:
    """The resolved clocks one chart render must use (SPEC §8.1).

    ``source`` records where the answer came from so a chart's
    provenance is auditable: ``scenario_clocks`` (the scenario
    declared them), ``route_default`` (the §8.1 table row for the
    route), ``registry_native`` (the playbook registry's declared
    native TF), ``standing_default`` (the runner's standing
    fallback — stamped, never silent) or ``legacy_entry_clock``
    (a direct renderer call that passed no clocks: the pre-Pass-10
    frame choice, preserved for non-runner callers)."""

    management_tf: str          # role A
    context_tf: str             # role B
    entry_tf: str               # role C
    formation_tf: str = ""      # formation clock (role B's source)
    source: str = "route_default"
    context_hold: bool = False  # qm_d1: W1 unavailable → D1 hold

    def __post_init__(self):
        for name, default in (("management_tf", "H1"),
                              ("context_tf", "H4"),
                              ("entry_tf", "M15"),
                              ("formation_tf", "")):
            object.__setattr__(
                self, name, _tf(getattr(self, name)) or default)
        # Provenance is a closed vocabulary: a forged source
        # ("LIVE") stamps the standing fallback, never itself.
        object.__setattr__(
            self, "source",
            self.source if self.source in (
                "scenario_clocks", "route_default",
                "registry_native", "standing_default",
                "legacy_entry_clock") else "standing_default")
        object.__setattr__(self, "context_hold",
                           self.context_hold is True)

    def as_dict(self) -> dict:
        return {
            "management_tf": self.management_tf,
            "context_tf": self.context_tf,
            "entry_tf": self.entry_tf,
            "formation_tf": self.formation_tf,
            "source": self.source,
            "context_hold": bool(self.context_hold),
        }


def chart_clocks_for(*, playbook: str = "", route: str = "",
                     horizon: str = "", entry_clock: str = "",
                     clocks: dict | None = None,
                     native_tf: str | None = None,
                     available=None) -> ChartClocks:
    """Resolve the SPEC §8.1 clocks for one chart.

    Resolution order: the scenario's declared clocks win per role;
    unfilled roles fall to the §8.1 route row; a family/native
    playbook without declared clocks falls to the registry's
    native TF; anything unknown falls to the standing default
    (H1 management / H4 context / the recorded entry clock) with
    the fallback stamped in ``source`` — never a silent guess."""
    pb = _text(playbook)
    rt = _text(route)
    ec = _tf(entry_clock)
    horizon = _text(horizon)
    native_tf = _tf(native_tf) or None
    declared: dict = {}
    if isinstance(clocks, dict):
        declared = {k: _tf(v) for k, v in clocks.items()
                    if isinstance(k, str) and _tf(v)}
    if available is not None and not isinstance(
            available, (list, tuple, set, frozenset)):
        available = ()  # junk availability proves nothing is up

    hold = False
    if pb == "hot_scalp" or rt == "hot_scalp":
        row = {"management_tf": "M15", "context_tf": "H1",
               "entry_tf": "M1", "formation_tf": "H1"}
        row_source = "route_default"
    elif pb == "qm_m5":
        row = {"management_tf": "M5", "context_tf": "H1",
               "entry_tf": "M5", "formation_tf": "H4"}
        row_source = "route_default"
    elif pb == "qm_d1":
        w1 = "W1" if (available is None or "W1" in available) \
            else "D1"
        hold = w1 == "D1"
        row = {"management_tf": "D1", "context_tf": w1,
               "entry_tf": "D1", "formation_tf": "D1"}
        row_source = "route_default"
    elif rt == "range_h4_h1":
        row = {"management_tf": "H1", "context_tf": "D1",
               "entry_tf": "H1", "formation_tf": "H4"}
        row_source = "route_default"
    elif rt == "h1_roster":
        row = {"management_tf": "H1", "context_tf": "H4",
               "entry_tf": ec or "M15", "formation_tf": "H4"}
        row_source = "route_default"
    elif rt == "native" or rt in _FAMILY_ROUTES:
        base = native_tf or ec or "H1"
        row = {"management_tf": base, "context_tf": base,
               "entry_tf": ec or base, "formation_tf": base}
        row_source = "registry_native"
    else:
        row = {"management_tf": "H1", "context_tf": "H4",
               "entry_tf": ec or "M15", "formation_tf": "H4"}
        row_source = "standing_default"

    mgmt = declared.get("management_tf") or row["management_tf"]
    formation = declared.get("formation_tf") or row["formation_tf"]
    entry = declared.get("entry_tf") or row["entry_tf"] or ec \
        or "M15"
    # Role B is the formation clock whenever the scenario declared
    # one; the route row's context otherwise (H4 zones for the
    # roster, D1 for range, W1/D1-hold for qm_d1).
    context = declared.get("context_tf") or (
        formation if declared.get("formation_tf")
        else row["context_tf"])
    source = "scenario_clocks" if (
        declared.get("management_tf") or declared.get("entry_tf")
        or declared.get("formation_tf")
        or declared.get("context_tf")) else row_source
    return ChartClocks(
        management_tf=mgmt, context_tf=context, entry_tf=entry,
        formation_tf=formation, source=source, context_hold=hold)


def effective_r(*, entry: float, broker_stop: float | None,
                targets, direction: int = 0,
                spread: float = 0.0) -> float | None:
    """Reward/risk to the nearest target on the BROKER stop.

    Direction-aware: the stop must sit on the loss side and the
    target on the profit side of entry — a wrong-side target is
    not a reward, however far away it sits (the old abs() read
    it as one). ``direction`` exact +/-1 when the caller knows
    it; 0/None means unknown and the side is read from the
    broker stop itself — but a CORRUPT direction (2, "1", True)
    is refused, never silently inferred over.  ``spread`` (price
    units, when the caller measured it) makes the R net: the
    attainable entry pays half the spread, so a gross-1.50R
    target nets below the floor; the default 0.0 is the gross
    figure and must not be compared to a net floor.  Bounded:
    an R beyond 1000 (a near-zero risk distance) is corrupt
    geometry, not a stated reward. None when no broker stop is
    known yet — the structural distance is not a substitute.
    """
    entry = _price(entry)
    broker_stop = _price(broker_stop)
    legs = _price_list(targets)
    if entry is None or broker_stop is None or not legs:
        return None
    if direction is None or direction == 0 \
            and not isinstance(direction, (bool, str, bytes)):
        d = 0
    else:
        d = _direction(direction)
        if d == 0:
            return None  # corrupt direction: refuse, don't infer
    if d == 0:
        d = 1 if broker_stop < entry else -1 \
            if broker_stop > entry else 0
    spread_v = _fin(spread)
    if spread_v is None or spread_v < 0:
        return None
    attainable = entry + d * spread_v / 2.0
    if d == 0 or (attainable - broker_stop) * d <= 0:
        return None
    ahead = [t for t in legs if (t - attainable) * d > 0]
    if not ahead:
        return None
    risk = abs(attainable - broker_stop)
    r = min(abs(t - attainable) for t in ahead) / risk
    return r if math.isfinite(r) and r <= 1000.0 else None


def admit_level_bounds(lo: float, hi: float, values, *,
                       mult: float = 1.6) -> tuple[float, float]:
    """Expand ``(lo, hi)`` to admit level values NEAR the range.

    Admission is tested against the ORIGINAL bounds only. The
    renderer loops this replaces re-tested each candidate against
    the GROWING bounds, so a staircase of levels (a hot_scalp
    target ladder ascending in small steps) ratcheted the axis
    up without bound and crushed the candles into the bottom of
    the panel — the 2026-11-05 live fill charts for ticket
    540791314, where 20+ planned legs walked the axis ~300 points
    above the market. A level farther than ``mult`` x the candle
    span from the original range is drawn (it clips) but never
    admitted to the axis.
    """
    lo, hi = _fin(lo), _fin(hi)
    if lo is None or hi is None:
        return (0.0, 1.0)
    if hi < lo:
        lo, hi = hi, lo
    mult = _fin(mult)
    if mult is None or mult < 0 or mult > 100.0:
        mult = 1.6
    span = max(hi - lo, 1e-9)
    out_lo, out_hi = lo, hi
    if isinstance(values, (str, bytes, dict)) or values is None:
        values = ()
    try:
        iterator = iter(values)
    except TypeError:
        return out_lo, out_hi
    for i, raw in enumerate(iterator):
        if i >= 10000:
            break
        v = _fin(raw)
        if v is None:
            continue
        if lo - mult * span <= v <= hi + mult * span:
            out_lo, out_hi = min(out_lo, v), max(out_hi, v)
    return out_lo, out_hi


def chart_targets(targets, *, entry: float, direction: int,
                  cap: int = 3) -> tuple[list[tuple[int, float]], int]:
    """The targets a CHART draws, from the signal's full list.

    A hot_scalp signal carries every planned hierarchy leg (20+
    prices in two clusters on live state). Drawing each as its
    own dashed line tiles the panel into green bands and buries
    the market. The chart draws the first ``cap`` targets in
    trade order (nearest the entry first) plus — when more
    exist — the farthest leg, so the ladder's extent stays
    truthful. Returns ``(shown, total)``: shown is a list of
    ``(rank, price)`` with rank the leg's 1-based position in
    trade order, so a label can name its true rank (``T24`` is
    the ladder top, never a renumbered ``T4``).
    """
    entry = _price(entry)
    direction = _direction(direction)
    if entry is None or direction == 0:
        return [], 0
    if isinstance(cap, (bool, str, bytes)):
        cap = 3
    try:
        cap_i = int(cap)
    except (TypeError, ValueError, OverflowError):
        cap_i = 3
    cap = cap_i if cap_i == cap else 3
    cap = min(max(cap, 0), 100)
    legs = _price_list(targets)
    # Wrong-side legs are NOT planned targets for this trade:
    # the old fallback drew them anyway when no right-side leg
    # existed, labeling the loss side as the plan.
    if direction > 0:
        legs = sorted({t for t in legs if t > entry})
    else:
        legs = sorted({t for t in legs if t < entry}, reverse=True)
    # Duplicate rungs are one level, not three: deduped above so
    # total/ranks count distinct planned prices (geo4).
    total = len(legs)
    if cap == 0:
        return [], total
    if total <= cap:
        return [(i + 1, t) for i, t in enumerate(legs)], total
    shown = [(i + 1, legs[i]) for i in range(cap)]
    shown.append((total, legs[-1]))
    return shown, total


# ------------------------------------------------------------------ roles
# The three alert-chart roles (owner spec, 2026-11-05): every alert
# PNG has ONE job. The studies below are the canonical per-role
# data: the PNG role renderers and the HTML signal view both read
# them, so the two mediums can never disagree about the trade.

ROLE_TRADE = "trade"
ROLE_CONTEXT = "context"
ROLE_ENTRY = "entry"
ROLE_ORDER = (ROLE_TRADE, ROLE_CONTEXT, ROLE_ENTRY)
ROLE_TITLES = {
    ROLE_TRADE: "Trade — fill overview",
    ROLE_CONTEXT: "H1 — context",
    ROLE_ENTRY: "Entry timeframe — entry precision",
}

#: The standing overlay law: at most four study families on a
#: role panel. Trade levels (entry / stops / targets / fill) are
#: the trade itself, not overlays; each study below counts the
#: families it asks the renderer to draw.
MAX_ROLE_OVERLAYS = 4


# ------------------------------------------------------------ study specs
# SPEC §8.4: the studies a chart draws are DECLARED (per playbook /
# family, via the registry's ``chart_studies``) and resolved
# through this registry — study name → pane + the clock role it
# draws on.  A study draws on ITS OWN clock, resolved through
# ChartClocks: a volume profile belongs to the formation clock,
# entry markers to the entry clock.  An undeclared study name
# fails loudly here, at resolution time — never silently skipped
# by a renderer.


def _deep_copy(obj, depth=0, budget=None):
    """Bounded deep copy of plain containers (aliasing guard)."""
    if budget is None:
        budget = [10000]
    if depth > 8 or budget[0] <= 0:
        return None
    budget[0] -= 1
    if isinstance(obj, dict):
        return {k: _deep_copy(v, depth + 1, budget)
                for k, v in list(obj.items())[:256]
                if isinstance(k, str)}
    if isinstance(obj, (list, tuple)):
        copied = [_deep_copy(v, depth + 1, budget)
                  for v in obj[:1000]]
        return copied if isinstance(obj, list) else tuple(copied)
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    return obj


@dataclass(frozen=True)
class StudySpec:
    """One declared chart study (SPEC §8.4).

    ``clock_tf`` is the resolved stamp (filled by
    :func:`resolve_study_specs`); a bare declaration leaves it
    empty and renderers fall back to the panel's own frame."""

    kind: str        # "ema_pair" | "qm" | "bollinger" | "vwap" |
                     # "volume_profile" | "atr_band" | "ao" | …
    pane: str        # "price" | "sub"
    params: dict = field(default_factory=dict)
    label: str = ""
    clock_tf: str = ""

    def __post_init__(self):
        object.__setattr__(self, "kind", _text(self.kind)[:64])
        object.__setattr__(
            self, "pane",
            self.pane if self.pane in ("price", "sub") else "price")
        params = self.params if isinstance(self.params, dict) else {}
        # Deep copy: a shallow copy aliased nested levels lists,
        # so a caller mutating its dict after construction
        # rewrote the frozen spec's geometry.
        object.__setattr__(self, "params", {
            k: _deep_copy(v) for k, v in list(params.items())[:64]
            if isinstance(k, str)})
        object.__setattr__(self, "label", _text(self.label)[:128])
        object.__setattr__(self, "clock_tf",
                           _text(self.clock_tf)[:32])


@dataclass(frozen=True)
class StudyKind:
    """The registry row for one study kind."""

    kind: str
    pane: str        # the pane the kind renders on
    clock_role: str  # "entry" | "formation" | "context" |
                     # "management" — resolved via ChartClocks
    label: str       # display label


STUDY_KINDS: dict = {
    "ema_pair": StudyKind("ema_pair", "price", "entry",
                          "EMA pair"),
    "qm": StudyKind("qm", "price", "entry", "QM geometry"),
    "bollinger": StudyKind("bollinger", "price", "formation",
                           "Bollinger bands"),
    "volume_profile": StudyKind("volume_profile", "price",
                                "formation", "Volume profile"),
    "atr_band": StudyKind("atr_band", "price", "entry",
                          "ATR band"),
    "vwap": StudyKind("vwap", "price", "entry", "VWAP"),
    # Slice S4 (audit §3(j)/§4(j)): the trend family's own
    # geometry study — the impulse origin/extreme, defended
    # swing and turn swing (pullback) / the broken swing and
    # origin (acceleration) drawn from the signal's
    # live_context on the formation clock.  Levels studies
    # (study_levels) take their levels from the spec's
    # params; the levels are injected by
    # charts/engine.py:build_entry_study.
    "trend_geometry": StudyKind(
        "trend_geometry", "price", "formation",
        "Trend geometry"),
    "ao": StudyKind("ao", "sub", "entry", "Awesome Oscillator"),
}

#: The study kinds the pre-Pass-10 ``overlays`` field could name;
#: the EntryStudy sync derives overlays from studies (and back)
#: through these so legacy constructions stay exact.
_LEGACY_OVERLAY_KINDS = ("ema_pair", "qm")


def study_kind(name: str) -> StudyKind:
    """The registry row for a study name — ValueError when the
    name was never declared (fail loudly, never skip silently)."""
    row = STUDY_KINDS.get(_text(name))
    if row is None:
        raise ValueError(
            f"undeclared chart study {name!r}: not in the "
            f"StudySpec registry ({sorted(STUDY_KINDS)})")
    return row


def study_spec(name: str, *, params: dict | None = None,
               label: str | None = None) -> StudySpec:
    """A StudySpec for a declared study name (registry-stamped
    pane + default label)."""
    row = study_kind(name)
    return StudySpec(kind=row.kind, pane=row.pane,
                     params=dict(params) if isinstance(params, dict)
                     else {},
                     label=_text(label) or row.label)


def study_clock_tf(spec: StudySpec, clocks: ChartClocks) -> str:
    """The timeframe a study draws on, from its registry clock
    role resolved through the chart's clocks."""
    role = study_kind(spec.kind).clock_role
    if role == "formation":
        return clocks.formation_tf or clocks.context_tf
    if role == "context":
        return clocks.context_tf
    if role == "management":
        return clocks.management_tf
    return clocks.entry_tf


def resolve_study_specs(declared, clocks: ChartClocks) -> tuple:
    """Resolve declared study names/specs against the registry,
    stamping each with the clock it draws on.  Accepts strings
    (registry declarations) and StudySpec objects (per-signal
    overrides from recorded evidence).  Undeclared names raise."""
    from dataclasses import replace as _replace
    out = []
    if isinstance(declared, (str, bytes)):
        declared = (declared,)
    if not isinstance(declared, (list, tuple)):
        declared = ()
    for item in declared[:64]:
        spec = item if isinstance(item, StudySpec) \
            else study_spec(item)
        out.append(_replace(
            spec, clock_tf=study_clock_tf(spec, clocks)))
    return tuple(out)


@dataclass(frozen=True)
class StopEvent:
    """One broker-confirmed stop modification, as journaled."""

    ts: float            # epoch seconds (wall clock of the apply)
    level: float
    reason: str = ""     # "profit_lock" | "breakeven" | "trail" | ...


@dataclass(frozen=True)
class PartialExit:
    """One executed partial leg, at its executed price."""

    ts: float            # epoch seconds; 0.0 when only the leg book
                         # survives (adopted positions) — the chart
                         # then lists it in the ledger, unmarked
    price: float
    volume: float
    reason: str = ""


@dataclass(frozen=True)
class LifecycleStudy:
    """Role A truth: the position, planned vs actual, kept apart.

    ``targets`` are PLANNED levels from the signal — the renderer
    labels them "(planned)" and never draws one as an exit. The
    actuals are ``fill_price``, ``stop_events``, ``partials`` and
    the ``exit_*`` fields. ``state`` is "planned" (signal only),
    "open" (filled, running) or "closed".
    """

    direction: int
    entry_ref: float | None          # planned entry (None: corrupt)
    structural_stop: float | None    # invalidation — never relabeled
    targets: tuple = ()
    entry_zone: tuple | None = None  # (low, high) the setup was born in
    state: str = "planned"
    ticket: int | None = None
    volume: float | None = None
    fill_price: float | None = None
    fill_ts: float | None = None     # epoch seconds
    initial_broker_stop: float | None = None
    stop_events: tuple = ()          # StopEvent, chronological
    partials: tuple = ()             # PartialExit, chronological
    exit_price: float | None = None
    exit_ts: float | None = None
    exit_reason: str = ""            # display string from the close
                                     # classifier ("SL hit (profit_lock)")

    def __post_init__(self):
        # Corrupt recorded values are absent, never drawn: a NaN
        # entry is None, not 0.0 on the axis; a string stop is
        # absent, not parsed into a level nobody recorded.
        object.__setattr__(self, "direction",
                           _direction(self.direction))
        object.__setattr__(self, "entry_ref",
                           _price(self.entry_ref))
        object.__setattr__(self, "structural_stop",
                           _price(self.structural_stop))
        object.__setattr__(self, "targets",
                           tuple(_price_list(self.targets)[:1000]))
        zone = _price_list(self.entry_zone)
        object.__setattr__(
            self, "entry_zone",
            (min(zone[:2]), max(zone[:2]))
            if len(zone) >= 2 and zone[0] != zone[1] else None)
        # Wrong-side geometry is corrupt, never drawn as the
        # plan: a long's structural invalidation above entry, an
        # initial broker stop on the profit side, a target on
        # the loss side. (A CURRENT stop profit-side is a
        # profit lock and stays — that is stop_events, below.)
        d, ref = self.direction, self.entry_ref
        if d and ref is not None:
            if self.structural_stop is not None and \
                    (self.structural_stop - ref) * d >= 0:
                object.__setattr__(self, "structural_stop", None)
            object.__setattr__(self, "targets", tuple(
                t for t in self.targets if (t - ref) * d > 0))
        object.__setattr__(
            self, "state",
            self.state if self.state in ("planned", "open", "closed")
            else "planned")
        ticket = self.ticket
        object.__setattr__(
            self, "ticket",
            ticket if isinstance(ticket, int)
            and not isinstance(ticket, bool)
            and 0 < ticket < 10 ** 15 else None)
        v = _fin(self.volume)
        object.__setattr__(
            self, "volume",
            v if v is not None and 0 < v < 1e9 else None)
        for name in ("fill_price", "initial_broker_stop",
                     "exit_price"):
            object.__setattr__(self, name,
                               _price(getattr(self, name)))
        fill_ts = _epoch(self.fill_ts)
        exit_ts = _epoch(self.exit_ts)
        if fill_ts is not None and exit_ts is not None \
                and exit_ts < fill_ts:
            exit_ts = None  # an exit before the fill is corrupt
        object.__setattr__(self, "fill_ts", fill_ts)
        object.__setattr__(self, "exit_ts", exit_ts)
        stops = []
        raw_stops = self.stop_events \
            if isinstance(self.stop_events, (list, tuple)) else ()
        for e in raw_stops[:1000]:
            if isinstance(e, StopEvent) and _price(e.level) \
                    and _epoch(e.ts) is not None:
                stops.append(StopEvent(
                    ts=_epoch(e.ts), level=_price(e.level),
                    reason=_text(e.reason)[:128]))
        # Chronological by construction, whoever built the tuple:
        # current_broker_stop is the LAST event, so an unsorted
        # tuple named a stale stop as current.
        stops.sort(key=lambda e: e.ts)
        object.__setattr__(self, "stop_events", tuple(stops))
        legs = []
        raw_legs = self.partials \
            if isinstance(self.partials, (list, tuple)) else ()
        for leg in raw_legs[:1000]:
            vol = _fin(getattr(leg, "volume", None))
            if isinstance(leg, PartialExit) and _price(leg.price) \
                    and _epoch(leg.ts) is not None \
                    and vol is not None and 0 < vol < 1e9:
                legs.append(PartialExit(
                    ts=_epoch(leg.ts), price=_price(leg.price),
                    volume=vol, reason=_text(leg.reason)[:128]))
        legs.sort(key=lambda e: e.ts)
        object.__setattr__(self, "partials", tuple(legs))
        object.__setattr__(self, "exit_reason",
                           _text(self.exit_reason)[:256])
        if self.direction and self.initial_broker_stop is not None:
            anchor = self.fill_price if self.fill_price is not None \
                else self.entry_ref
            if anchor is not None and \
                    (self.initial_broker_stop - anchor) \
                    * self.direction >= 0:
                object.__setattr__(self, "initial_broker_stop", None)
        # State follows the actuals, never the label: a fill /
        # stop move / partial is not "planned", an exit is
        # "closed", and "open"/"closed" with no actuals at all
        # is a plan wearing a lifecycle it never lived.
        if self.exit_price is not None or self.exit_ts is not None:
            state = "closed"
        elif self.fill_price is not None or self.stop_events \
                or self.partials:
            state = "open"
        else:
            state = "planned"
        object.__setattr__(self, "state", state)

    @property
    def current_broker_stop(self) -> float | None:
        if self.stop_events:
            return float(self.stop_events[-1].level)
        return self.initial_broker_stop

    def overlay_families(self) -> tuple:
        fams = ["entry_zone"] if self.entry_zone else []
        if self.stop_events:
            fams.append("stop_path")
        return tuple(fams)


@dataclass(frozen=True)
class ZoneBand:
    """One relevant structure zone for the context role."""

    kind: str              # "FVG" | "OB"
    top: float
    bottom: float
    direction: int
    created_bar: int       # bar index IN THE CONTEXT FRAME
    age_bars: int          # context-frame bars since creation


@dataclass(frozen=True)
class ContextStudy:
    """Role B truth: the structure the decision actually read."""

    swings: tuple = ()         # (bar, price, label) HH/HL/LH/LL,
                               # bar index in the context frame
    structure_event: dict | None = None  # {kind, direction, level,
                                         #  bar, age_bars}
    zones: tuple = ()          # ZoneBand — relevant only, capped
    pools: tuple = ()          # (price, "above"|"below", strength)
                               # — nearest each side only
    htf_levels: tuple = ()     # (price, source_tf, tier) cache levels
    trigger: str = ""
    bias_d1: int = 0
    bias_h4: int = 0
    studies: tuple = ()        # StudySpec — declared studies drawn
                               # on the context panel (SPEC §8.4)

    def __post_init__(self):
        swings = []
        raw = self.swings if isinstance(
            self.swings, (list, tuple)) else ()
        for item in raw[:2000]:
            try:
                bar, price, lab = item
            except (TypeError, ValueError):
                continue
            if isinstance(bar, int) and not isinstance(bar, bool) \
                    and 0 <= bar < 10 ** 9 and _price(price) \
                    and lab in ("H", "L", "HH", "LH", "HL", "LL", "EH", "EL"):
                swings.append((bar, _price(price), lab))
        swings.sort(key=lambda x: x[0])
        object.__setattr__(self, "swings", tuple(swings[-500:]))
        ev = self.structure_event
        if isinstance(ev, dict) and _price(ev.get("level")) \
                and _direction(ev.get("direction")) \
                and isinstance(ev.get("bar"), int) \
                and not isinstance(ev.get("bar"), bool) \
                and ev["bar"] >= 0:
            age = ev.get("age_bars")
            object.__setattr__(self, "structure_event", {
                "kind": _text(ev.get("kind"))[:64],
                "direction": _direction(ev.get("direction")),
                "level": _price(ev["level"]), "bar": ev["bar"],
                "age_bars": age if isinstance(age, int)
                and not isinstance(age, bool)
                and 0 <= age < 10 ** 9 else 0})
        else:
            object.__setattr__(self, "structure_event", None)
        zones = []
        raw_z = self.zones if isinstance(
            self.zones, (list, tuple)) else ()
        for z in raw_z[:500]:
            if isinstance(z, ZoneBand) and z.kind in ("FVG", "OB") \
                    and _price(z.top) and _price(z.bottom) \
                    and _price(z.top) > _price(z.bottom) \
                    and _direction(z.direction) \
                    and isinstance(z.created_bar, int) \
                    and not isinstance(z.created_bar, bool) \
                    and 0 <= z.created_bar < 10 ** 9 \
                    and isinstance(z.age_bars, int) \
                    and not isinstance(z.age_bars, bool) \
                    and 0 <= z.age_bars < 10 ** 9:
                zones.append(ZoneBand(
                    z.kind, _price(z.top), _price(z.bottom),
                    _direction(z.direction), z.created_bar,
                    z.age_bars))
        object.__setattr__(self, "zones", tuple(zones[:64]))
        pools = []
        raw_p = self.pools if isinstance(
            self.pools, (list, tuple)) else ()
        for item in raw_p[:500]:
            try:
                price, side, strength = item
            except (TypeError, ValueError):
                continue
            if _price(price) and side in ("above", "below") \
                    and isinstance(strength, int) \
                    and not isinstance(strength, bool) \
                    and 0 <= strength < 10 ** 6:
                pools.append((_price(price), side, strength))
        object.__setattr__(self, "pools", tuple(pools[:64]))
        levels = []
        raw_l = self.htf_levels if isinstance(
            self.htf_levels, (list, tuple)) else ()
        for item in raw_l[:500]:
            try:
                price, tf, tier = item
            except (TypeError, ValueError):
                continue
            if _price(price):
                levels.append((_price(price), _text(tf)[:32],
                               _text(tier)[:32]))
        object.__setattr__(self, "htf_levels", tuple(levels[:64]))
        object.__setattr__(self, "trigger",
                           _text(self.trigger)[:256])
        object.__setattr__(self, "bias_d1", _bias(self.bias_d1))
        object.__setattr__(self, "bias_h4", _bias(self.bias_h4))
        raw_s = self.studies if isinstance(
            self.studies, (list, tuple)) else ()
        object.__setattr__(self, "studies", tuple(
            x for x in raw_s[:64]
            if isinstance(x, StudySpec)
            and x.kind in STUDY_KINDS))

    def overlay_families(self) -> tuple:
        fams = []
        if self.zones:
            fams.append("zones")
        if self.pools:
            fams.append("pools")
        if self.htf_levels:
            fams.append("htf_levels")
        if self.swings:
            fams.append("swings")
        return tuple(fams)


@dataclass(frozen=True)
class EntryStudy:
    """Role C truth: how the entry was formed.

    ``overlays`` names the indicator families the strategy's own
    recorded evidence used — the renderer draws exactly those and
    no others. Formation / first-touch markers exist only when
    the caller supplies their timestamps; they are never inferred
    from the candles.
    """

    entry_zone: tuple | None = None   # (low, high)
    zone_kind: str = ""
    formation_ts: float | None = None  # epoch seconds
    first_touch_ts: float | None = None
    trigger_label: str = ""
    overlays: tuple = ()      # ("ema_pair",) and/or ("qm",)
    qm_pattern: dict | None = None
    reason_lines: tuple = ()  # recorded entry reason / reaction text
    studies: tuple = ()       # StudySpec — the PRIMARY study
                              # declaration (SPEC §8.4); overlays
                              # are derived from it for back-compat

    def __post_init__(self):
        # Keep the two views of the study set in sync: a caller
        # declaring studies gets the legacy overlay names derived;
        # a legacy caller naming overlays gets registry-resolved
        # specs.  Both given → both trusted as declared.
        studies = self.studies
        if isinstance(studies, StudySpec):
            studies = (studies,)
        if not isinstance(studies, (list, tuple)):
            studies = ()
        studies = tuple(s for s in studies[:64]
                        if isinstance(s, StudySpec)
                        and s.kind in STUDY_KINDS)
        overlays = self.overlays
        if isinstance(overlays, str):
            overlays = (overlays,)
        if not isinstance(overlays, (list, tuple)):
            overlays = ()
        # An undeclared overlay name is junk evidence, absent —
        # never a crash out of the study constructor.
        overlays = tuple(dict.fromkeys(
            o for o in overlays[:64]
            if isinstance(o, str) and o in _LEGACY_OVERLAY_KINDS))
        if studies and not overlays:
            overlays = tuple(
                s.kind for s in studies
                if s.kind in _LEGACY_OVERLAY_KINDS)
        elif overlays and not studies:
            studies = tuple(study_spec(k) for k in overlays)
        object.__setattr__(self, "studies", studies)
        object.__setattr__(self, "overlays", overlays)
        zone = _price_list(self.entry_zone)
        object.__setattr__(
            self, "entry_zone",
            (min(zone[:2]), max(zone[:2]))
            if len(zone) >= 2 and zone[0] != zone[1] else None)
        for name in ("formation_ts", "first_touch_ts"):
            object.__setattr__(self, name,
                               _epoch(getattr(self, name)))
        if self.formation_ts is not None \
                and self.first_touch_ts is not None \
                and self.first_touch_ts < self.formation_ts:
            # A touch before the zone formed is corrupt sequence.
            object.__setattr__(self, "first_touch_ts", None)
        object.__setattr__(self, "zone_kind",
                           _text(self.zone_kind)[:64])
        object.__setattr__(self, "trigger_label",
                           _text(self.trigger_label)[:256])
        qm = self.qm_pattern
        if isinstance(qm, dict):
            clean_qm = {}
            for k in ("head", "neckline", "level"):
                v = _price(qm.get(k))
                if v is not None:
                    clean_qm[k] = v
            touch = _epoch(qm.get("touch_ts"))
            if touch is not None:
                clean_qm["touch_ts"] = touch
            qm = clean_qm or None
        else:
            qm = None
        object.__setattr__(self, "qm_pattern", qm)
        lines = self.reason_lines
        if isinstance(lines, str):
            lines = (lines,)
        if not isinstance(lines, (list, tuple)):
            lines = ()
        object.__setattr__(self, "reason_lines", tuple(
            x[:512] for x in lines[:50] if isinstance(x, str)))

    def overlay_families(self) -> tuple:
        fams = ["entry_zone"] if self.entry_zone else []
        for kind in list(self.overlays) + [
                s.kind for s in self.studies]:
            if kind not in fams:
                fams.append(kind)
        return tuple(fams)


def lifecycle_from_events(*, direction: int, entry_ref: float,
                          structural_stop: float, targets=(),
                          entry_zone=None, state: str = "planned",
                          ticket: int | None = None,
                          volume: float | None = None,
                          fill_price: float | None = None,
                          fill_ts: float | None = None,
                          initial_broker_stop: float | None = None,
                          events=(), partials=(),
                          exit_price: float | None = None,
                          exit_ts: float | None = None,
                          exit_reason: str = "") -> LifecycleStudy:
    """Assemble a LifecycleStudy from raw lifecycle records.

    ``events`` are TickManager lifecycle dicts (``{"kind": "sl",
    "ts", "level", "reason"}`` / ``{"kind": "open", ...}``);
    ``partials`` are PartialExit or banked-leg dicts. Anything not
    recorded is left empty — never reconstructed from prices.
    """
    stops = []
    fill_t = _epoch(fill_ts)
    raw_ev = events if isinstance(events, (list, tuple)) else ()
    for ev in raw_ev[:2000]:
        if not isinstance(ev, dict):
            continue
        if ev.get("kind") == "sl":
            level, ts = _price(ev.get("level")), _epoch(ev.get("ts"))
            if level is not None and ts is not None:
                stops.append(StopEvent(
                    ts=ts, level=level,
                    reason=_text(ev.get("reason"))[:128]))
        elif ev.get("kind") == "open" and fill_t is None:
            fill_t = _epoch(ev.get("ts"))
    legs = []
    raw_p = partials if isinstance(partials, (list, tuple)) else ()
    for p in raw_p[:2000]:
        if isinstance(p, PartialExit):
            legs.append(p)
        elif isinstance(p, dict):
            price = _price(p.get("price"))
            vol = _fin(p.get("volume"))
            ts = _epoch(p.get("ts"))
            if price is not None and vol is not None \
                    and 0 < vol < 1e9 and ts is not None:
                legs.append(PartialExit(
                    ts=ts, price=price, volume=vol,
                    reason=_text(p.get("reason"))[:128]))
    return LifecycleStudy(
        direction=_direction(direction),
        entry_ref=_price(entry_ref),
        structural_stop=_price(structural_stop),
        targets=tuple(_price_list(targets)),
        entry_zone=entry_zone, state=state, ticket=ticket,
        volume=volume, fill_price=fill_price, fill_ts=fill_t,
        initial_broker_stop=initial_broker_stop,
        stop_events=tuple(stops), partials=tuple(legs),
        exit_price=exit_price, exit_ts=exit_ts,
        exit_reason=exit_reason)

def context_study_from_state(state, *, entry: float, trigger: str = "",
                             bias_d1: int = 0, bias_h4: int = 0,
                             htf_levels=(),
                             max_zones: int = 4) -> ContextStudy:
    """Build the ContextStudy from a MarketState at the signal bar.

    Relevance is the whole point: of everything the state knows,
    the context panel shows the swings in frame, the LAST
    structure event, the nearest active FVG/OB zones (capped —
    a live accumulated state carries more zones than any panel
    can honestly show), and the nearest liquidity pool on each
    side. Bar indices stay in the state's own frame; the
    renderer offsets them into its window. Swing/zone/event
    indices are causal by construction — the state was built
    only from bars up to its own index, and swing points carry
    their confirmation lag in the reader, never in the chart.
    """
    swings: list[tuple[int, float, str]] = []

    def _labs(points, kind):
        out = []
        prev = None
        raw = points if isinstance(points, (list, tuple)) else ()
        clean = [p for p in raw[:2000]
            if isinstance(getattr(p, "index", None), int)
            and not isinstance(p.index, bool)
            and 0 <= p.index < 10 ** 9
            and _price(getattr(p, "price", None))]
        for p in sorted(clean, key=lambda q: q.index)[-500:]:
            if prev is None:
                lab = "H" if kind == "high" else "L"
            elif kind == "high":
                lab = "HH" if _price(p.price) > prev else "EH" if _price(p.price) == prev else "LH"
            else:
                lab = "HL" if _price(p.price) > prev else "EL" if _price(p.price) == prev else "LL"
            out.append((int(p.index), _price(p.price), lab))
            prev = _price(p.price)
        return out

    _raw_index = getattr(state, "index", None)
    _index_known = isinstance(_raw_index, int) \
        and not isinstance(_raw_index, bool) \
        and 0 <= _raw_index < 10 ** 9
    swings += _labs(getattr(state, "recent_swing_highs", []) or [],
                    "high")
    swings += _labs(getattr(state, "recent_swing_lows", []) or [],
                    "low")
    if _index_known:
        # A swing past the state bar is lookahead, not structure
        # the decision read.
        swings = [sw for sw in swings if sw[0] <= _raw_index]
    ev = getattr(state, "last_structure_event", None)
    event = None
    if ev is not None and _price(getattr(ev, "level", None)) \
            and not (_index_known
                     and isinstance(getattr(ev, "index", None), int)
                     and ev.index > _raw_index) \
            and _direction(getattr(ev, "direction", None)) \
            and isinstance(getattr(ev, "index", None), int) \
            and not isinstance(ev.index, bool) \
            and 0 <= ev.index < 10 ** 9:
        age = getattr(state, "structure_event_age", 0)
        event = {"kind": _text(getattr(ev, "kind", ""))[:64],
                 "direction": _direction(ev.direction),
                 "level": _price(ev.level), "bar": ev.index,
                 "age_bars": age if isinstance(age, int)
                 and not isinstance(age, bool)
                 and 0 <= age < 10 ** 9 else 0}
    state_index = getattr(state, "index", None)
    if not isinstance(state_index, int) \
            or isinstance(state_index, bool) \
            or not 0 <= state_index < 10 ** 9:
        state_index = 0
    zones: list[ZoneBand] = []
    for kind, attr in (("FVG", "active_fvgs"), ("OB", "active_obs")):
        items = getattr(state, attr, []) or []
        raw_items = items if isinstance(items, (list, tuple)) else ()
        for g in raw_items[:2000]:
            top, bottom = _price(getattr(g, "top", None)), \
                _price(getattr(g, "bottom", None))
            created = getattr(g, "created_at", None)
            if top is None or bottom is None or top <= bottom \
                    or (_index_known and isinstance(created, int)
                        and not isinstance(created, bool)
                        and created > _raw_index) \
                    or not _direction(getattr(g, "direction", None)) \
                    or not isinstance(created, int) \
                    or isinstance(created, bool) \
                    or not 0 <= created < 10 ** 9:
                continue
            zones.append(ZoneBand(
                kind=kind, top=top, bottom=bottom,
                direction=_direction(g.direction),
                created_bar=created,
                age_bars=max(0, state_index - created)))
    entry_v = _price(entry)
    if entry_v is not None:
        zones.sort(key=lambda z: abs(0.5 * (z.top + z.bottom)
                                     - entry_v))
    if isinstance(max_zones, bool) or not isinstance(max_zones, int) \
            or max_zones < 0:
        max_zones = 4
    max_zones = min(max_zones, 64)
    zones = zones[:max_zones]
    pools: list[tuple[float, str, int]] = []
    for side, attr, pick in (("above", "pools_above", min),
                             ("below", "pools_below", max)):
        items = getattr(state, attr, []) or []
        raw_items = items if isinstance(items, (list, tuple)) else ()
        clean = [q for q in raw_items[:2000]
            if _price(getattr(q, "price", None))
            and isinstance(getattr(q, "strength", None), int)
            and not isinstance(q.strength, bool)
            and 0 <= q.strength < 10 ** 6
            and (_price(entry) is None
                 or (side == "above"
                     and _price(q.price) > _price(entry))
                 or (side == "below"
                     and _price(q.price) < _price(entry)))]
        if clean:
            p = pick(clean, key=lambda q: _price(q.price))
            pools.append((_price(p.price), side, int(p.strength)))
    levels = []
    raw_l = htf_levels if isinstance(
        htf_levels, (list, tuple)) else ()
    for item in raw_l[:500]:
        try:
            lvl, tf, tier = item
        except (TypeError, ValueError):
            continue
        if _price(lvl):
            levels.append((_price(lvl), _text(tf)[:32],
                           _text(tier)[:32]))
    return ContextStudy(
        swings=tuple(swings), structure_event=event,
        zones=tuple(zones), pools=tuple(pools),
        htf_levels=tuple(levels),
        trigger=_text(trigger), bias_d1=_bias(bias_d1),
        bias_h4=_bias(bias_h4))


_COLOR_RE = _re.compile(
    r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20})$")


def label_spec(value: float, text: str, color: str, *, bold: bool = False,
               size: float = 9.0) -> dict:
    """One right-edge label spec — the renderer's shared currency.

    Every label a role panel draws at the price edge is one of
    these dicts, and ALL of them go through the single
    de-collision pass, so no label set can land on another (the
    whole-surface law). Tests assert on these lists directly.
    """
    size_v = _fin(size)
    price = _price(value)
    # Color is a closed shape (hex or a plain named color): a
    # payload color rides into HTML/CSS sinks downstream.
    if not isinstance(color, str) or not _COLOR_RE.match(color):
        color = "#888888"
    return {"value": price,
            "text": text[:256] if isinstance(text, str) else "",
            "color": color,
            "bold": bold is True,
            "size": size_v if size_v is not None
            and 0 < size_v <= 72 else 9.0}


def trade_label_specs(lc: LifecycleStudy, *, fmt) -> list[dict]:
    """Role A right-edge labels: planned vs actual, kept distinct.

    Planned targets carry "(planned)" and the ladder-aware ranks
    from :func:`chart_targets`; the structural stop and the
    broker stops are separate labels with separate names, always.
    """
    specs: list[dict] = []
    d = _direction(getattr(lc, "direction", 0))

    def fmt(v, _fmt=fmt):
        try:
            out = _fmt(v)
        except Exception:  # noqa: BLE001 — formatter is a sink
            out = None
        if isinstance(out, str) and out:
            return out[:64]
        pv = _price(v)
        return f"{pv:,.1f}" if pv is not None else "—"
    if lc.fill_price is not None:
        specs.append(label_spec(
            lc.fill_price, f" FILL {fmt(lc.fill_price)}", "#7e57c2",
            bold=True))
    elif lc.entry_ref is not None:
        specs.append(label_spec(
            lc.entry_ref, f" ENTRY {fmt(lc.entry_ref)} (planned)",
            "#b8860b", bold=True))
    _anchor = lc.fill_price if lc.fill_price is not None \
        else lc.entry_ref
    if lc.initial_broker_stop is not None and not (
            d and _anchor is not None
            and (lc.initial_broker_stop - _anchor) * d >= 0):
        specs.append(label_spec(
            lc.initial_broker_stop,
            f" BROKER SL {fmt(lc.initial_broker_stop)} (initial)",
            "#e65100", bold=True))
    cur = lc.current_broker_stop
    if cur is not None and lc.stop_events:
        specs.append(label_spec(
            cur, f" BROKER SL {fmt(cur)} (now)", "#ff7043", bold=True))
    if lc.structural_stop is not None and not (
            d and lc.entry_ref is not None
            and (lc.structural_stop - lc.entry_ref) * d >= 0):
        specs.append(label_spec(
            lc.structural_stop,
            f" STOP {fmt(lc.structural_stop)} (structural)",
            "#d32f2f", bold=True))
    # Targets are filtered against the FILL when one exists: a
    # planned leg behind the actual fill is already passed, not
    # a planned exit.  Ranks stay the plan's true ranks (the
    # legs the fill jumped over still count in the numbering).
    ref = lc.fill_price if lc.fill_price is not None else lc.entry_ref
    shown, _total = chart_targets(lc.targets, entry=ref, direction=d)
    offset = 0
    if lc.fill_price is not None and lc.entry_ref is not None and d:
        offset = len({t for t in lc.targets
                      if (t - lc.entry_ref) * d > 0
                      and (t - lc.fill_price) * d <= 0})
    for rank, t in shown:
        rank += offset
        specs.append(label_spec(
            t, f" T{rank} {fmt(t)} (planned)", "#2e7d32"))
    for p in lc.partials:
        specs.append(label_spec(
            p.price,
            f" PARTIAL {p.volume:g} @ {fmt(p.price)}", "#7e57c2"))
    if lc.exit_price is not None:
        specs.append(label_spec(
            lc.exit_price, f" EXIT {fmt(lc.exit_price)}", "#37474f",
            bold=True))
    return specs


def decollide_label_ys(values_px: list[float], *, min_gap: float,
                       top: float | None = None,
                       bottom: float | None = None) -> list[float]:
    """Push stacked label positions apart to at least ``min_gap`` px.

    Positions are pixel coordinates on one axis (either direction
    works — the function only preserves order and enforces gaps).
    Returns positions in the ORIGINAL order. A forward pass pushes
    each label above the previous one; if ``top`` is given and the
    stack overflows it, a backward pass pulls the stack down from
    the top; if ``bottom`` is then violated, a final forward pass
    re-anchors at the bottom (the stack only overflows both bounds
    when more labels than space exist, which the callers avoid by
    capping targets).
    """
    if not isinstance(values_px, (list, tuple)):
        return []
    values = [_fin(v) for v in values_px[:10000]]
    n = len(values)
    if n == 0:
        return []
    gap = _fin(min_gap)
    min_gap = gap if gap is not None and 0 <= gap <= 10000 else 0.0
    top = _fin(top)
    bottom = _fin(bottom)
    if top is not None and bottom is not None and top < bottom:
        top, bottom = bottom, top
    # Corrupt positions are absent: they keep their slot (callers
    # zip by index) at 0.0 but never join the stack — a NaN slot
    # at 0.0 used to push every real label a gap away from a
    # label that does not exist.
    adj = [v if v is not None else 0.0 for v in values]
    order = sorted((i for i in range(n) if values[i] is not None),
                   key=lambda i: adj[i])
    m = len(order)
    if m == 0:
        return adj
    for k in range(1, m):
        prev, cur = order[k - 1], order[k]
        if adj[cur] < adj[prev] + min_gap:
            adj[cur] = adj[prev] + min_gap
    if top is not None and adj[order[-1]] > top:
        adj[order[-1]] = top
        for k in range(m - 2, -1, -1):
            cur, nxt = order[k], order[k + 1]
            if adj[cur] > adj[nxt] - min_gap:
                adj[cur] = adj[nxt] - min_gap
    if bottom is not None and adj[order[0]] < bottom:
        adj[order[0]] = bottom
        for k in range(1, m):
            prev, cur = order[k - 1], order[k]
            if adj[cur] < adj[prev] + min_gap:
                adj[cur] = adj[prev] + min_gap
    return adj
