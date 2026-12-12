"""Re-entry after a stop hunt (Paul reader, slice 5).

The lifecycle today is one-way: a setup arms -> fires -> fills ->
the position is managed -> it closes -> the idea is over.  A
stop-out ends the idea even when the stop-out was a manipulation
wick — the close rule already knows a wick beyond invalidation
is a stop-hunt, but that knowledge is used only to *not kill the
setup pre-entry*, never to *re-enter post-exit*.

This module is the post-exit counterpart of PullbackWatch
(pre-entry runaway park — the two are not the same state):
stop-out detected as a hunt -> zone-intact check -> re-arm the
same idea -> re-enter through the normal trigger + judgment seam
(a re-entry is a new candidate with its own verdict, not a bypass
around judgment).

Caps (justified, tested): MAX_ATTEMPTS = 2 per idea.  Two hunts
is the evidence the zone is being defended and the idea deserves
another entry; a third hunt at the same stop is chasing, not
trading.  A re-entry NEVER re-enters after a close through
invalidation — the idea is dead, not late (the PullbackWatch
rule).  Re-entry sizing follows the risk rule alone (no silent
multipliers — the funnel ship's rule).
"""
from __future__ import annotations

from dataclasses import dataclass, field

#: Re-entry attempts allowed per idea.
MAX_ATTEMPTS = 2
#: Bars back to scan for the hunt wick (entry-clock bars).
HUNT_LOOKBACK_BARS = 6
#: A hunt wick must push beyond the stop by at least this
#: fraction of ATR to count as manipulation, not noise.
HUNT_MIN_ATR = 0.25


def detect_stop_hunt(frame, *, direction: int, stop: float,
                     atr: float | None = None,
                     lookback: int = HUNT_LOOKBACK_BARS) -> dict:
    """Was the stop hunted?  A wick beyond the stop with the
    close back inside — the close rule's own definition.

    For a LONG: some bar in the lookback wicked BELOW the stop
    (low < stop) while its close stayed ABOVE it (close > stop).
    For a SHORT: the mirror (high > stop, close < stop).  A
    close beyond the stop is NOT a hunt — the idea is dead.
    Returns {"hunted": bool, "wick": float|None, "bar_ts": str|None,
    "reason": str}.  A missing frame, or too few bars, is never
    a hunt — absent, never invented.
    """
    if frame is None or len(frame) < 2 or stop is None \
            or direction not in (1, -1):
        return {"hunted": False, "wick": None, "bar_ts": None,
                "reason": "no frame or no stop to hunt"}
    try:
        bars = frame.iloc[-lookback:]
    except Exception:  # noqa: BLE001 — an unreadable frame
        # is never a hunt
        return {"hunted": False, "wick": None, "bar_ts": None,
                "reason": "frame unreadable"}
    # A close beyond the stop on any lookback bar kills the
    # idea outright — that is a real break, not a hunt.
    for _ts, bar in bars.iterrows():
        close = float(bar["close"])
        if direction > 0 and close < stop:
            return {"hunted": False, "wick": None, "bar_ts": None,
                    "reason": "close through the stop — the idea "
                              "is dead, not late"}
        if direction < 0 and close > stop:
            return {"hunted": False, "wick": None, "bar_ts": None,
                    "reason": "close through the stop — the idea "
                              "is dead, not late"}
    hunted = False
    wick = None
    bar_ts = None
    for ts, bar in bars.iterrows():
        if direction > 0:
            low = float(bar["low"])
            close = float(bar["close"])
            # The deepest wick is the hunt's reach — the last
            # wick is just the latest.
            if (low < stop < close
                    and (atr is None
                         or stop - low >= HUNT_MIN_ATR * atr)
                    and (wick is None or low < wick)):
                hunted = True
                wick = low
                bar_ts = str(ts)
        else:
            high = float(bar["high"])
            close = float(bar["close"])
            if (high > stop > close
                    and (atr is None
                         or high - stop >= HUNT_MIN_ATR * atr)
                    and (wick is None or high > wick)):
                hunted = True
                wick = high
                bar_ts = str(ts)
    return {
        "hunted": hunted,
        "wick": wick,
        "bar_ts": bar_ts,
        "reason": ("stop hunted: wick beyond the stop, close back "
                   "inside" if hunted else
                   "no wick beyond the stop in the lookback"),
    }


def zone_intact(frame, *, direction: int, zone_top: float,
                zone_bottom: float, atr: float | None = None) -> bool:
    """Does the confluence zone still hold?

    The PullbackWatch kill rule: a CLOSE through the zone's far
    edge (+ 0.25 ATR buffer) means the idea is dead.  Anything
    short of that — wicks included — leaves the zone intact.
    A missing frame cannot prove intactness, so it reads False
    (fail closed: no re-entry on unproven ground).

    This is the anchor-intact check with the zone as the
    anchor (see :func:`anchor_intact`).
    """
    return anchor_intact(frame, direction=direction,
                         anchor_top=zone_top,
                         anchor_bottom=zone_bottom, atr=atr)


def anchor_intact(frame, *, direction: int, anchor_top: float,
                  anchor_bottom: float,
                  atr: float | None = None) -> bool:
    """Does a structural anchor still hold?

    The zone-intact rule, generalized: a CLOSE through the
    anchor's far edge (+ 0.25 ATR buffer) means the idea is
    dead.  Anything short of that — wicks included — leaves
    the anchor intact.  The anchor may be a confluence zone,
    a session range, a QM level, a coil, a value area, or the
    setup's own invalidation zone (see
    ``live/shared_mechanisms.resolve_reentry_anchor``) — the
    check is the same for all of them: the structure the
    thesis stands on has not closed through.  A missing frame
    cannot prove intactness, so it reads False (fail closed:
    no re-entry, no hold, on unproven ground).
    """
    if frame is None or len(frame) < 1:
        return False
    try:
        last_close = float(frame["close"].iloc[-1])
    except Exception:  # noqa: BLE001 — an unreadable close
        # cannot kill the anchor
        return False
    buf = 0.25 * atr if atr else 0.0
    if direction > 0:
        return not (last_close < anchor_bottom - buf)
    if direction < 0:
        return not (last_close > anchor_top + buf)
    return False


@dataclass
class ReentrySlot:
    """One idea parked for re-entry after a stop hunt."""

    key: tuple
    playbook: str
    direction: int
    zone_top: float
    zone_bottom: float
    zone_tf: str
    invalidation: float
    entry_level: float
    # Slice S1: the structural anchor this slot stands on — a
    # confluence zone ("zone") or a non-zone anchor
    # ("session_range" / "qm_level" / "vol_coil" /
    # "value_area" / "entry_zone" / "invalidation_zone").
    # The top/bottom ARE the anchor's band either way; the
    # kind names which structure it is, for the journal.
    anchor_kind: str = "zone"
    attempts: int = 0
    max_attempts: int = MAX_ATTEMPTS
    bar0: int = 0
    parent_alert_id: str = ""
    hunt_wick: float | None = None
    # The original candidate's record, carried so the re-armed
    # setup is the SAME idea (score / targets / ATR ride the
    # rebuilt signal — the re-entry is re-judged at fire time,
    # not re-scored from nothing).
    score: float = 0.0
    targets: list = field(default_factory=list)
    atr: float = 0.0


@dataclass
class ReentryBook:
    """The re-entry slots, one per idea — the post-exit
    counterpart of PullbackWatch's pre-entry slots.

    A slot is armed by a hunted stop-out, lives until the price
    comes back into the zone (arrival -> the idea re-arms through
    the normal trigger machinery) or dies on a close through the
    zone's far edge.  It never lapses by bar count (owner
    2026-12-12: a valid idea can wait days for price to return;
    ``expiry_bars`` is kept as declared-horizon evidence only)
    and never exceeds its attempt cap — the cap is a risk
    control (repeated re-entry into a defended zone is chasing),
    not a validity judgment.  The book itself never places
    an order: re-arming registers a normal armed setup, and the
    trigger + judgment seam decides the entry like any other.
    """

    slots: list = field(default_factory=list)
    expiry_bars: int = 24

    def arm(self, *, playbook: str, direction: int,
            zone_top: float, zone_bottom: float, zone_tf: str,
            invalidation: float, entry_level: float,
            bar0: int, parent_alert_id: str,
            hunt_wick: float | None = None,
            attempts: int = 0,
            score: float = 0.0, targets: list | None = None,
            atr: float = 0.0,
            anchor_kind: str = "zone") -> ReentrySlot | None:
        """Park one hunted idea for re-entry.  Returns None when
        the idea already has a slot (refresh, don't stack) or
        the attempt cap is reached.  ``anchor_kind`` names the
        structure the slot stands on (a confluence zone, or a
        non-zone anchor resolved by the shared mechanisms)."""
        key = (playbook, int(direction),
               round(float(zone_bottom), 1),
               round(float(zone_top), 1))
        for slot in self.slots:
            if slot.key == key:
                slot.bar0 = bar0
                return slot
        if attempts >= MAX_ATTEMPTS:
            return None
        slot = ReentrySlot(
            key=key, playbook=playbook, direction=int(direction),
            zone_top=float(zone_top), zone_bottom=float(zone_bottom),
            zone_tf=str(zone_tf), invalidation=float(invalidation),
            entry_level=float(entry_level), attempts=int(attempts),
            bar0=int(bar0), parent_alert_id=str(parent_alert_id),
            hunt_wick=hunt_wick, score=float(score),
            targets=list(targets or []), atr=float(atr),
            anchor_kind=str(anchor_kind or "zone"))
        self.slots.append(slot)
        return slot

    def maintain(self, *, mid: float, frame_h1,
                 current_h1_bar: int) -> list:
        """Per-tick upkeep.  Returns the slots whose price has
        ARRIVED back inside the zone (the caller re-arms those);
        kills slots whose zone died or whose budget lapsed.
        A filled position clears every slot — the watches were
        alternatives to being in.
        """
        arrived: list[ReentrySlot] = []
        survivors: list[ReentrySlot] = []
        for slot in self.slots:
            if float(slot.zone_bottom) <= mid <= float(slot.zone_top):
                arrived.append(slot)
                continue
            dead = False
            try:
                if frame_h1 is not None and len(frame_h1):
                    last_close = float(frame_h1["close"].iloc[-1])
                    if slot.direction > 0:
                        dead = last_close < slot.zone_bottom
                    else:
                        dead = last_close > slot.zone_top
            except Exception:  # noqa: BLE001 — an unreadable
                # slot cannot be declared dead
                dead = False
            if dead:
                continue
            # No bar-count lapse: age (current_h1_bar - bar0) is
            # evidence on the slot, never a kill.
            survivors.append(slot)
        self.slots = survivors
        return arrived

    def clear(self) -> None:
        """A filled position clears every slot."""
        self.slots = []
