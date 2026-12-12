"""Inter-timeframe communication — the reader (Paul reader, slice 3).

One object owns what the hierarchy never had:

1. **Per-TF reads + TF agreement** — every TF analyzed on its own
   chart (``live/chart_read.py``), then one read saying which TFs
   agree with the setup's direction, which conflict, which are
   absent.  Agreement is EVIDENCE in the verdict, never a veto.
2. **Birth TF + descent routing** — every armed setup records the
   TF it was born on; the reader routes it to an entry-hunt TF
   (D1-born -> H4 / H1 / M30 / M15 / M5 as the confluence
   dictates; H4-born -> H1 / M30 / M15; H1-born -> M15 / M5).
   The fixed route pairs baked into playbook routes stay working;
   this is the general mechanism that subsumes them.
3. **Entry-source decision** — per setup, journaled: "use the entry
   from the setup itself" or "hunt down" (enter on the lower TF's
   confirmation at the confluence zone).
4. **Re-read at fire time** — the verdict re-reads the higher TFs
   at the moment of firing instead of reusing the arming-time bias
   stamp.
5. **The validity state** (the conviction aspect, direction update
   2026-12-01): the setup carries ONE living object — zone intact?
   thesis intact? entry moved where? stop belongs where? — journaled
   and visible.  Hold / move-stop / re-enter all read that one
   object, so the reason for a re-entry or a stop move is readable,
   not silent.  This is the aspect of the conviction idea that
   belongs in the reader, not a standalone conviction engine.

Monitor cadence: the runner re-reads all frames together on closes
(each TF's close) and at every trigger evaluation — the closest the
engine gets to "constantly monitored" without a tick-level re-read
of every frame.
"""
from __future__ import annotations

from dataclasses import dataclass

from .chart_read import READER_TFS, atr_of, read_chart

#: Descent targets per birth TF, slowest first.  The reader walks
#: this order and takes the first TF whose read confirms at the
#: confluence zone; when none confirms, the setup's own entry is
#: used.  M1 stays context, never a descent target.
DESCENT: dict[str, tuple[str, ...]] = {
    "D1": ("H4", "H1", "M30", "M15", "M5"),
    "H4": ("H1", "M30", "M15"),
    "H1": ("M15", "M5"),
    "M30": ("M15", "M5"),
    "M15": ("M5",),
    "M5": (),
}

#: Confluence votes when at least this many pieces meet at the zone.
CONFLUENCE_MIN_PIECES = 2

#: A fresh zone: active and tested at most this many times.
FRESH_MAX_TOUCHES = 2

#: Re-entry attempts allowed per idea (the cap; justified in
#: live/reentry.py — two hunts is the evidence the zone is being
#: defended; a third is chasing).
MAX_REENTRY_ATTEMPTS = 2


@dataclass
class SetupValidity:
    """One setup's living validity state — the conviction aspect.

    The setup carries this object from arming to close.  Zone
    intact?  Thesis intact?  Entry moved where?  Stop belongs
    where?  Hold / move-stop / re-enter all read THIS object, so
    the reason for any of those moves is readable in the journal,
    not silent.  It is a state record, not an engine: it tracks
    whether the idea is still valid and whether the entry moved —
    it never decides a trade on its own (judgment still does).
    """

    setup_id: str
    playbook: str
    direction: int
    zone_top: float | None = None
    zone_bottom: float | None = None
    zone_tf: str | None = None
    entry_level: float | None = None
    stop_level: float | None = None
    invalidation: float | None = None
    zone_intact: bool = True
    thesis_intact: bool = True
    entry_moved_to: float | None = None
    stop_belongs_at: float | None = None
    reentry_attempts: int = 0
    max_reentry_attempts: int = MAX_REENTRY_ATTEMPTS
    reason: str = ""
    updated_ts: str | None = None

    @property
    def holds(self) -> bool:
        """The idea is still valid: zone and thesis both intact."""
        return bool(self.zone_intact and self.thesis_intact)

    @property
    def reentry_left(self) -> int:
        """Re-entry attempts remaining for this idea."""
        return max(0, self.max_reentry_attempts - self.reentry_attempts)

    def to_dict(self) -> dict:
        """Plain data for the journal — the validity, verbatim."""
        return {
            "setup_id": self.setup_id,
            "playbook": self.playbook,
            "direction": self.direction,
            "zone": {"top": self.zone_top, "bottom": self.zone_bottom,
                     "tf": self.zone_tf},
            "entry_level": self.entry_level,
            "stop_level": self.stop_level,
            "invalidation": self.invalidation,
            "zone_intact": self.zone_intact,
            "thesis_intact": self.thesis_intact,
            "holds": self.holds,
            "entry_moved_to": self.entry_moved_to,
            "stop_belongs_at": self.stop_belongs_at,
            "reentry_attempts": self.reentry_attempts,
            "reentry_left": self.reentry_left,
            "reason": self.reason,
            "updated_ts": self.updated_ts,
        }


class TFReader:
    """The inter-TF communication object.  Stateless per read:
    it holds the current frames and measures from them; the
    runner owns the cadence (re-read on closes + at triggers)."""

    def __init__(self, frames: dict | None = None):
        self.frames: dict = dict(frames or {})

    def refresh(self, frames: dict | None) -> None:
        """Point the reader at the current frames (after appends)."""
        if frames:
            self.frames = dict(frames)

    def read_all(self, *, direction: int = 0,
                 level: float | None = None,
                 stop: float | None = None) -> dict:
        """One ChartRead per TF (None when that TF is absent).

        ``direction``/``level``/``stop`` are the candidate's own:
        each TF's reaction is measured AT the level, so a lower
        TF can answer at the confluence zone while the entry
        clock has not.  A TF with no frame reads absent.
        """
        out = {}
        for tf in READER_TFS:
            frame = self.frames.get(tf)
            try:
                out[tf] = read_chart(
                    frame, tf=tf, direction=direction,
                    level=level, stop=stop)
            except Exception:  # noqa: BLE001 — one TF's failed
                # read reads absent, never invented
                out[tf] = None
        return out

    def summary(self) -> dict:
        """Standing reader state for /status + dashboard surfaces.

        Per-TF bias/phase from each TF's own chart read, the
        majority direction of the measured biases, and one plain
        line.  A TF with no frame (or a failed read) is named
        missing — never invented, never silently dropped.  This
        is the same read the trigger path measures candidates
        against; surfaces show it standing, not only at fire time.
        """
        reads = self.read_all()
        per_tf: dict[str, dict] = {}
        votes = {1: 0, -1: 0}
        for tf in READER_TFS:
            read = reads.get(tf)
            if read is None:
                per_tf[tf] = {"available": False}
                continue
            per_tf[tf] = {"available": True, "bias": int(read.bias),
                          "phase": read.phase,
                          "bias_detail": read.bias_detail}
            if read.bias in votes:
                votes[read.bias] += 1
        majority = (1 if votes[1] > votes[-1]
                    else -1 if votes[-1] > votes[1] else 0)
        word = {1: "LONG", -1: "SHORT", 0: "no majority"}[majority]
        bits = []
        for tf in READER_TFS:
            entry = per_tf[tf]
            if not entry["available"]:
                bits.append(f"{tf} missing")
            else:
                b = {1: "up", -1: "down", 0: "flat"}[entry["bias"]]
                bits.append(f"{tf} {b}/{entry['phase']}")
        available = any(e["available"] for e in per_tf.values())
        line = (f"reader: {word} majority · " + " · ".join(bits)
                if available else
                "reader: no timeframe readable — no frames yet")
        return {"available": available, "per_tf": per_tf,
                "majority": majority, "votes": votes, "line": line}

    # ------------------------------------------------------- agreement
    def tf_agreement(self, reads: dict, direction: int) -> dict:
        """Which TFs agree with the setup's direction.

        One read: the majority direction of the measured TF
        biases.  A strict majority votes; a tie, or no measured
        bias at all, votes nothing (direction 0).  It is evidence
        in the verdict, never a veto.
        """
        agree: list[str] = []
        conflict: list[str] = []
        absent: list[str] = []
        neutral: list[str] = []
        missing: list[str] = []
        votes: dict[int, int] = {1: 0, -1: 0}
        for tf in READER_TFS:
            read = reads.get(tf)
            if read is None:
                # No frame for this TF, or its read failed — the
                # TF is missing, not merely neutral.
                missing.append(tf)
                absent.append(tf)
                continue
            if read.bias == 0:
                # Read fine, but no direction measured — the TF
                # is flat/neutral.  NOT missing: its bars are
                # there, they just vote nothing.
                neutral.append(tf)
                absent.append(tf)
                continue
            votes[read.bias] = votes.get(read.bias, 0) + 1
            if read.bias == direction:
                agree.append(tf)
            else:
                conflict.append(tf)
        majority = 0
        if votes.get(1, 0) > votes.get(-1, 0):
            majority = 1
        elif votes.get(-1, 0) > votes.get(1, 0):
            majority = -1
        return {
            "agree": agree, "conflict": conflict, "absent": absent,
            "neutral": neutral, "missing": missing,
            "majority": majority,
            "note": (f"{len(agree)} TFs agree ({','.join(agree) or 'none'}), "
                     f"{len(conflict)} conflict "
                     f"({','.join(conflict) or 'none'}), "
                     f"{len(neutral)} no direction "
                     f"({','.join(neutral) or 'none'} — read, flat), "
                     f"{len(missing)} missing "
                     f"({','.join(missing) or 'none'} — no data)"),
        }

    # ------------------------------------------------------- confluence
    def confluence_read(self, reads: dict, *, direction: int,
                        zone: dict | None) -> dict:
        """The confluence read: where trendline + fib 0.5 flip +
        POC + a fresh zone meet.

        Pieces (each measured, never assumed):
        - ``trendline``: a TF read whose HL/LH structure runs with
          the direction (rising lows for longs, falling highs for
          shorts).
        - ``fib_flip``: the zone's mid sits within 0.5 ATR of a
          fib 0.5 / OTE level on the zone's own TF read.
        - ``poc``: a TF read's POC sits within 0.5 ATR of the zone.
        - ``fresh_zone``: the zone is active and tested at most
          FRESH_MAX_TOUCHES times.
        The read votes the direction when at least
        CONFLUENCE_MIN_PIECES pieces meet; fewer is a note, not a
        vote.  Paul's 3627/28 buy is the reference shape: the
        reader must be able to NAME such a zone (level, TFs,
        pieces) in the journal — not just take the trade.
        """
        pieces: list[str] = []
        zone_top = zone_bottom = None
        zone_tf = None
        if zone:
            try:
                zone_top = float(zone.get("top"))
                zone_bottom = float(zone.get("bottom"))
                zone_tf = str(zone.get("tf") or "")
            except (TypeError, ValueError):
                zone_top = zone_bottom = None
        zone_mid = None
        if zone_top is not None and zone_bottom is not None:
            zone_mid = (zone_top + zone_bottom) / 2.0
        atr = None
        if zone_tf and reads.get(zone_tf) is not None:
            atr = atr_of(self.frames.get(zone_tf))
        tol = 0.5 * atr if atr else None
        # Trendline: HL structure running with the direction.
        for tf in READER_TFS:
            read = reads.get(tf)
            if read is None:
                continue
            if direction > 0 and read.trendline_low is not None:
                (_i0, p0), (_i1, p1) = read.trendline_low
                if p1 > p0:
                    pieces.append(f"trendline:{tf}")
                    break
            if direction < 0 and read.trendline_high is not None:
                (_i0, p0), (_i1, p1) = read.trendline_high
                if p1 < p0:
                    pieces.append(f"trendline:{tf}")
                    break
        # Fib flip: the zone mid near a 0.5 / OTE level.
        if zone_mid is not None and tol is not None:
            for tf in READER_TFS:
                read = reads.get(tf)
                if read is None or not read.fib_levels:
                    continue
                by_frac = dict(read.fib_levels)
                for frac in (0.5, 0.618, 0.786):
                    lvl = by_frac.get(frac)
                    if lvl is not None and abs(zone_mid - lvl) <= tol:
                        pieces.append(f"fib_flip:{tf}@{frac}")
                        break
                if any(p.startswith("fib_flip") for p in pieces):
                    break
        # POC: a TF's POC near the zone.
        if zone_mid is not None and tol is not None:
            for tf in READER_TFS:
                read = reads.get(tf)
                if read is None or read.poc is None:
                    continue
                if abs(read.poc - zone_mid) <= tol:
                    pieces.append(f"poc:{tf}")
                    break
        # Fresh zone: active and lightly tested.
        if zone:
            status = str(zone.get("status") or "active")
            touches = zone.get("touches")
            try:
                touches = int(touches) if touches is not None else 0
            except (TypeError, ValueError):
                touches = 0
            if status in ("active", "tested") \
                    and touches <= FRESH_MAX_TOUCHES:
                pieces.append("fresh_zone")
        direction_out = direction if len(pieces) >= CONFLUENCE_MIN_PIECES else 0
        where = (f"{zone_mid:.1f} ({zone_tf})"
                 if zone_mid is not None else "no zone")
        return {
            "zone": {"top": zone_top, "bottom": zone_bottom,
                     "tf": zone_tf},
            "pieces": pieces,
            "score": len(pieces),
            "direction": direction_out,
            "note": (f"confluence at {where}: "
                     f"{', '.join(pieces) or 'no pieces met'}"),
        }

    # --------------------------------------------------- descent routing
    def descent_route(self, birth_tf: str, reads: dict, *,
                      direction: int, confluence: dict,
                      first_touch_declared: bool = False,
                      first_touch_validated: bool = False) -> tuple:
        """Route a setup born on ``birth_tf`` to its entry hunt.

        Walks the descent targets slowest-first and takes the
        first TF whose read CONFIRMS at the confluence zone —
        displacement weak/strong in the direction with acceptance
        accepted or forming on that TF.  When no lower TF
        confirms, the setup WAITS FOR CONFIRMATION — it does NOT
        fall back to the setup's own entry.  The immediate-entry
        fallback is available ONLY when the originating strategy
        explicitly declares first-touch execution AND that
        declaration is validated (measured expectancy > 0 for the
        cell — see goldenswing/execution/conviction.py).
        (Owner case 2026-12-11: the old default — "no lower TF
        confirms, use the entry from the setup itself" — entered
        the Dec 2-3 OB long without confirmation and was swept.)
        One exception: when NO lower TF could be read at all
        (absent frames — a partial stack), the reader has no
        measurement, so there is nothing to wait for; the setup's
        own entry is used (degraded-data fallback, never a block
        on missing data).  "Wait" means the reads exist and none
        confirms.
        Returns (hunt_tf, decision, reason) where decision is
        "hunt", "setup" or "wait".
        """
        saw_read = False
        for hunt_tf in DESCENT.get(birth_tf, ()):
            read = reads.get(hunt_tf)
            if read is None:
                continue
            saw_read = True
            if read.bias not in (0, direction):
                continue
            if read.displacement in ("weak", "strong") \
                    and read.displacement_direction == direction \
                    and read.acceptance in ("accepted", "forming"):
                return (hunt_tf, "hunt",
                        (f"{hunt_tf} confirms at the confluence "
                         f"zone ({read.displacement} displacement, "
                         f"{read.acceptance} acceptance) — hunt "
                         f"down from {birth_tf}"))
        if not saw_read:
            return (birth_tf, "setup",
                    ("no lower TF readable at the confluence zone "
                     "(absent frames) — use the entry from the "
                     "setup itself"))
        if first_touch_declared and first_touch_validated:
            return (birth_tf, "setup",
                    ("first-touch execution declared and validated "
                     "for this strategy — use the entry from the "
                     "setup itself"))
        return (birth_tf, "wait",
                ("no lower TF confirms at the confluence zone — "
                 "WAIT FOR CONFIRMATION (first-touch execution "
                 "neither declared nor validated)"))

    def entry_source_decision(self, setup: dict, reads: dict,
                              confluence: dict) -> dict:
        """Per-setup entry-source decision, journaled.

        ``setup`` carries birth_tf (default H1), direction, and
        its id/playbook — plus ``first_touch_declared`` and
        ``first_touch_validated`` (the strategy's declaration and
        its measurement).  The decision names the hunt TF (or the
        setup's own TF, or "wait"), the reason, and the TFs that
        agreed — a journaled field, never a silent branch.
        """
        birth_tf = str(setup.get("birth_tf") or "H1")
        direction = int(setup.get("direction") or 0)
        hunt_tf, decision, reason = self.descent_route(
            birth_tf, reads, direction=direction,
            confluence=confluence,
            first_touch_declared=bool(
                setup.get("first_touch_declared")),
            first_touch_validated=bool(
                setup.get("first_touch_validated")))
        return {
            "setup_id": setup.get("setup_id"),
            "playbook": setup.get("playbook"),
            "birth_tf": birth_tf,
            "direction": direction,
            "decision": decision,
            "hunt_tf": hunt_tf,
            "reason": reason,
            "zone": (confluence or {}).get("zone"),
            "confluence_pieces": (confluence or {}).get("pieces", []),
        }

    # ------------------------------------------------- re-read at fire time
    def reread_at_fire(self, frames: dict | None = None, *,
                       direction: int = 0, level: float | None = None,
                       stop: float | None = None) -> dict:
        """Re-read the higher TFs at the moment of firing.

        The verdict re-reads instead of reusing the arming-time
        bias stamp: if H4 flipped between arming and firing, the
        verdict knows.  Absent TFs read absent, never the stamp.
        """
        if frames is not None:
            self.refresh(frames)
        return self.read_all(direction=direction, level=level,
                             stop=stop)

    # ------------------------------------------------------ validity state
    def validity_for(self, setup: dict, reads: dict, *, frames=None,
                     direction: int = 0, entry: float | None = None,
                     stop: float | None = None,
                     invalidation: float | None = None,
                     zone: dict | None = None,
                     reentry_attempts: int = 0,
                     reason: str = "") -> SetupValidity:
        """Build (or refresh) one setup's validity state.

        - zone_intact: no close through the zone's far edge on the
          zone TF's last closed bar (the PullbackWatch kill rule:
          a close through the far edge + 0.25 ATR buffer means the
          idea is dead, not late).
        - thesis_intact: the confluence still holds (>=
          CONFLUENCE_MIN_PIECES pieces) and the D1/H4 bias has
          not flipped against the direction.
        - stop_belongs_at: the reader-named structure the stop
          trails under — the higher (more protective) of the
          confluence zone's far edge and the last HL trendline
          extreme, for the direction.
        - entry_moved_to: the hunt TF's confirmed entry (the
          confluence zone's proximal edge) when the entry-source
          decision is "hunt".
        """
        if frames is not None:
            self.refresh(frames)
        zone_top = zone_bottom = None
        zone_tf = None
        if zone:
            try:
                zone_top = float(zone.get("top"))
                zone_bottom = float(zone.get("bottom"))
                zone_tf = str(zone.get("tf") or "")
            except (TypeError, ValueError):
                zone_top = zone_bottom = None
        zone_intact = True
        if zone_top is not None and zone_bottom is not None \
                and zone_tf:
            frame = self.frames.get(zone_tf)
            atr = atr_of(frame)
            buf = 0.25 * atr if atr else 0.0
            try:
                last_close = float(frame["close"].iloc[-1])
                if direction > 0:
                    zone_intact = not (
                        last_close < zone_bottom - buf)
                elif direction < 0:
                    zone_intact = not (
                        last_close > zone_top + buf)
            except Exception:  # noqa: BLE001 — a failed
                # validity read holds the last state, never invents one
                zone_intact = True
        confluence = self.confluence_read(
            reads, direction=direction, zone=zone)
        thesis_intact = confluence["score"] >= CONFLUENCE_MIN_PIECES
        if thesis_intact:
            for tf in ("D1", "H4"):
                read = reads.get(tf)
                if read is not None and read.bias not in (0, direction):
                    thesis_intact = False
                    break
        # The stop belongs under the reader-named structure: the
        # more protective of the zone's far edge and the last HL
        # trendline extreme, for the direction.
        stop_belongs_at = None
        if direction > 0:
            cands = [c for c in (zone_bottom,) if c is not None]
            for tf in ("H4", "H1"):
                read = reads.get(tf)
                if read is not None and read.trendline_low is not None:
                    cands.append(read.trendline_low[-1][1])
            if cands:
                stop_belongs_at = max(cands)
        elif direction < 0:
            cands = [c for c in (zone_top,) if c is not None]
            for tf in ("H4", "H1"):
                read = reads.get(tf)
                if read is not None and read.trendline_high is not None:
                    cands.append(read.trendline_high[-1][1])
            if cands:
                stop_belongs_at = min(cands)
        decision = self.entry_source_decision(
            {**setup, "direction": direction}, reads, confluence)
        entry_moved_to = None
        if decision["decision"] == "hunt" and zone is not None:
            # The hunted entry is the confluence zone's proximal
            # edge (the edge price meets first).
            try:
                if direction > 0:
                    entry_moved_to = float(zone.get("top"))
                elif direction < 0:
                    entry_moved_to = float(zone.get("bottom"))
            except (TypeError, ValueError):
                entry_moved_to = None
        return SetupValidity(
            setup_id=str(setup.get("setup_id") or ""),
            playbook=str(setup.get("playbook") or ""),
            direction=int(direction),
            zone_top=zone_top, zone_bottom=zone_bottom,
            zone_tf=zone_tf,
            entry_level=(float(entry) if entry is not None else None),
            stop_level=(float(stop) if stop is not None else None),
            invalidation=(float(invalidation)
                          if invalidation is not None else None),
            zone_intact=bool(zone_intact),
            thesis_intact=bool(thesis_intact),
            entry_moved_to=entry_moved_to,
            stop_belongs_at=stop_belongs_at,
            reentry_attempts=int(reentry_attempts),
            reason=reason or (
                "zone intact, thesis intact" if
                (zone_intact and thesis_intact) else
                "zone broken" if not zone_intact else
                "thesis broken"),
        )
