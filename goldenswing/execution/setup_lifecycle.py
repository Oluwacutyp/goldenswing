"""Persistent setup lifecycle (owner rulings 2026-10-30 §1).

Before this module, a candidate found by a scheduled scan was
journaled and DISCARDED: the record said "observed, never routed"
and nothing anywhere remembered the setup.  The trigger path —
the only route with order authority — evaluates patterns fresh
on the closing bar, so a scan setup that did not coincide with a
brand-new pattern at fire time could never be evaluated for
execution.  On 2026-10-30 the inversion playbook found valid
shorts at 01:00 and 06:00 UTC and fvg_limit at 16:00; all three
died as observations while the market cascaded.

The contract this module owns:

- PERSISTENCE: every roster candidate a live scan
  detects is registered here with its formation, trigger,
  invalidation and expiry facts, and survives restarts (atomic
  JSON beside the journal).  A registered setup is never
  silently dropped: it leaves the active set only through a
  journaled terminal transition (filled / rejected / expired /
  invalidated).

- LIFECYCLE: candidate_detected -> setup_armed -> trigger_fired
  -> execution_evaluated -> order_submitted -> filled, with
  rejected / expired / invalidated as terminal exits from the
  states where they apply.  Every transition is an event the
  runner journals with the setup's stable ID and parent ID.

- IDENTITY: the setup ID is candidate_lifecycle.instance_key —
  keyed on the pattern's touch timestamp, direction and level,
  invariant across rescans, restarts and frame-window slides.
  Re-detection of an active instance is a no-op, never a
  duplicate setup.

- AUTHORITY: this module grants none.  Registration is not an
  order; routing happens only when the declared trigger fires
  (the playbook's own trigger clock, same direction), and the
  routed candidate passes through the same decision flow and
  shared order path as any fresh candidate — every gate intact.
  Every registered setup is live (owner order 2026-11-25/27:
  nothing shadowed).

WS3 ADDENDUM (owner approval 2026-11-04, workstream 3 — H1
trigger handoff; runner flag ``h1_trigger_handoff_enabled``):

- THESIS LINK: a registered setup now also carries its parent
  thesis link (``thesis_id`` / ``thesis_version``), resolved
  through the Judgment Core's own child registration (the WS1
  linkage — same playbook/direction/entry/stop identity), so
  the journal chain reads parent thesis -> child setup ->
  armed -> trigger -> judgment -> execution -> broker outcome
  from the records alone.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..state_io import atomic_write_json

#: Lifecycle stages (the journaled event names).
STAGE_DETECTED = "candidate_detected"
STAGE_ARMED = "setup_armed"
STAGE_TRIGGER_FIRED = "trigger_fired"
STAGE_EVALUATED = "execution_evaluated"
STAGE_SUBMITTED = "order_submitted"
STAGE_FILLED = "filled"
STAGE_REJECTED = "rejected"
STAGE_EXPIRED = "expired"
STAGE_INVALIDATED = "invalidated"

#: Stages after which a setup leaves the active set.
TERMINAL_STAGES = frozenset(
    {STAGE_FILLED, STAGE_REJECTED, STAGE_EXPIRED, STAGE_INVALIDATED})

#: Stages in which a setup can still be routed / resolved.
ACTIVE_STAGES = frozenset(
    {STAGE_DETECTED, STAGE_ARMED, STAGE_SUBMITTED})

#: The trigger kind for a setup, derived from its own trigger
#: clock — ``<tf>_trigger_fire``.  There is no H1 default: the
#: kind always names the playbook's own declared trigger clock
#: (owner order 2026-11-27).
def trigger_kind_for(trigger_tf: str) -> str:
    return f"{str(trigger_tf or 'H1').lower()}_trigger_fire"


@dataclass
class TrackedSetup:
    """One setup instance and its lifecycle facts.

    The signal fields mirror GoldenSignal so the runner can
    rebuild the exact candidate the detector emitted when the
    trigger fires — the persisted candidate is evaluated, not a
    fresh re-detection."""

    setup_id: str
    parent_setup_id: str
    playbook: str
    route: str
    direction: int
    kind: str = ""
    score: float = 0.0
    factors: list = field(default_factory=list)
    entry_zone: list = field(default_factory=list)  # [lo, hi]
    entry_ref: float = 0.0
    invalidation: float = 0.0
    targets: list = field(default_factory=list)
    atr: float = 0.0
    sweep_index: int | None = None
    live_context: dict = field(default_factory=dict)
    #: Step 18 (owner rulings 2026-10-30 §4): the setup's
    #: declared management block (management_horizon,
    #: management_policy_id, management_policy_version,
    #: management_context_timeframe, management_invalidation,
    #: management_target) — resolved at registration from the
    #: registry declaration + the signal, persisted with the
    #: setup, and carried into the position at fill.
    management: dict = field(default_factory=dict)
    formation_ts: str | None = None
    touch_ts: str | None = None
    created_ts: str | None = None
    #: Origination (family own-trigger path): the entry-clock bar
    #: ts of this setup's last own-trigger fire.  One fire per
    #: setup per entry-clock bar — mirrors _breakout_attempt_key
    #: for the hierarchy path.  Set by
    #: MT5Runner._evaluate_store_setup_triggers on fire; the
    #: check skips a setup whose last_fired_bar equals the
    #: just-closed entry-clock bar.
    last_fired_bar: str | None = None
    #: WS3 (owner approval 2026-11-04): the parent thesis link,
    #: resolved through the Judgment Core's child registration
    #: (WS1 linkage) at registration time — None when no live
    #: thesis had adopted this candidate as its child.
    thesis_id: str | None = None
    thesis_version: int | None = None
    #: The trigger kind names the setup's own trigger clock
    #: (derived in __post_init__ when not given explicitly).
    trigger_kind: str = ""
    trigger_tf: str = "H1"
    # Declared horizon evidence (owner 2026-12-12): validity_bars
    # / expiry_ts no longer expire the setup.  Conviction under
    # continuous re-judgment (execution/validity.py) decides;
    # the state below persists it across restarts.
    validity_bars: int = 6
    expiry_ts: str | None = None
    conviction_prior: float = 0.6
    conviction_log_odds: float | None = None
    conviction_bars_judged: int = 0
    conviction_detail: str = ""
    stage: str = STAGE_DETECTED
    alert_id: str | None = None
    ticket: int | None = None
    history: list = field(default_factory=list)

    def __post_init__(self) -> None:
        # The trigger kind always names the setup's own trigger
        # clock — never a hardcoded H1 default.  An explicit
        # kind (from the registry spec) is kept; an empty one
        # is derived from trigger_tf.
        if not self.trigger_kind:
            self.trigger_kind = trigger_kind_for(self.trigger_tf)

    @property
    def active(self) -> bool:
        return self.stage in ACTIVE_STAGES

    @property
    def armed(self) -> bool:
        return self.stage in (STAGE_DETECTED, STAGE_ARMED)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TrackedSetup":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


def sanitize_context(ctx) -> tuple[dict, int]:
    """JSON-safe subset of a signal's live_context.

    Returns (clean_dict, dropped_key_count).  Values that are
    not plain data (frames, objects) are dropped and COUNTED —
    the count rides on the setup record so a lossy rebuild is a
    journaled fact, never a silent one."""

    def clean(v):
        if v is None or isinstance(v, (bool, int, float, str)):
            return True, v
        if isinstance(v, (list, tuple)):
            out = []
            for item in v:
                ok, cv = clean(item)
                if not ok:
                    return False, None
                out.append(cv)
            return True, out
        if isinstance(v, dict):
            out = {}
            for k, item in v.items():
                ok, cv = clean(item)
                if not ok:
                    return False, None
                out[str(k)] = cv
            return True, out
        return False, None

    if not isinstance(ctx, dict):
        return {}, 0
    out: dict = {}
    dropped = 0
    for k, v in ctx.items():
        ok, cv = clean(v)
        if ok:
            out[str(k)] = cv
        else:
            dropped += 1
    return out, dropped


class SetupLifecycleStore:
    """The active + recently-terminal setups, persisted.

    Persistence is an atomic JSON write (tmp + rename) beside
    the journal, so a crash mid-write never leaves a torn file.
    A store that cannot be read raises: the runner logs the
    failure loudly and starts empty (the journal still holds
    every candidate_detected event, so the audit trail survives
    even when the live set does not)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._setups: dict[str, TrackedSetup] = {}
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict) or not isinstance(
                    raw.get("setups", []), list):
                raise TypeError(
                    "setup lifecycle state is not a setup map")
            for d in raw.get("setups", []):
                if not isinstance(d, dict):
                    raise TypeError(
                        "setup record is not an object")
                s = TrackedSetup.from_dict(d)
                self._setups[s.setup_id] = s

    # -- persistence -------------------------------------------------
    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"setups": [s.to_dict() for s in
                              self._setups.values()]}
        atomic_write_json(self.path, payload)

    # -- registration --------------------------------------------------
    def register(self, setup: TrackedSetup, *, ts: str) -> bool:
        """Register a newly detected setup.  Returns False (and
        changes nothing) when an ACTIVE setup with the same ID
        already exists — re-detection is the same setup, not a
        new one.  A terminal setup with the same ID is replaced
        only when the new detection is a genuinely new instance
        (a later touch at the same level is the same instance
        key by construction, so a terminal record stays as the
        audit of the first life; the caller journals the
        re-detection on the scan record itself)."""
        if setup.setup_id in self._setups:
            return False
        setup.stage = STAGE_DETECTED
        setup.history.append(
            {"stage": STAGE_DETECTED, "ts": ts, "detail": ""})
        self._setups[setup.setup_id] = setup
        self.save()
        return True

    # -- transitions ---------------------------------------------------
    def transition(self, setup_id: str, stage: str, *, ts: str,
                   detail: str = "", alert_id: str | None = None,
                   ticket: int | None = None) -> dict | None:
        """Move one setup to a new stage; returns the event dict
        for the runner to journal (None when the setup is unknown
        or already terminal — a terminal setup never moves
        again)."""
        s = self._setups.get(setup_id)
        if s is None or s.stage in TERMINAL_STAGES:
            return None
        s.stage = stage
        if alert_id is not None:
            s.alert_id = alert_id
        if ticket is not None:
            s.ticket = int(ticket)
        event = {"stage": stage, "ts": ts, "detail": detail}
        s.history.append(event)
        self.save()
        return {"setup_id": s.setup_id,
                "parent_setup_id": s.parent_setup_id,
                "playbook": s.playbook, **event}

    # -- thesis link ---------------------------------------------------
    def stamp_thesis(self, setup_id: str, thesis_id: str,
                     thesis_version: int | None) -> bool:
        """Record the parent thesis link on a registered setup
        (WS3: the link can resolve just after registration when
        the judgment cycle inside the scan's own record adopts
        the candidate).  Returns False for an unknown setup.
        Not a lifecycle transition — no history entry; the
        runner journals the link on the setup-event chain."""
        s = self._setups.get(setup_id)
        if s is None:
            return False
        s.thesis_id = thesis_id
        s.thesis_version = thesis_version
        self.save()
        return True

    # -- lookups -------------------------------------------------------
    def get(self, setup_id: str) -> TrackedSetup | None:
        return self._setups.get(setup_id)

    def active(self, *, direction: int | None = None,
               armed_only: bool = False) -> list[TrackedSetup]:
        out = [s for s in self._setups.values() if s.active]
        if armed_only:
            out = [s for s in out if s.armed]
        if direction is not None:
            out = [s for s in out if int(s.direction) == int(direction)]
        out.sort(key=lambda s: (s.created_ts or "", s.setup_id))
        return out

    def by_ticket(self, ticket: int) -> TrackedSetup | None:
        for s in self._setups.values():
            if s.ticket is not None and int(s.ticket) == int(ticket):
                return s
        return None

    def by_alert_id(self, alert_id: str) -> TrackedSetup | None:
        for s in self._setups.values():
            if s.alert_id is not None and s.alert_id == alert_id:
                return s
        return None
