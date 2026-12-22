"""Session / opening range family (MarketSituation
Pass 7e, SPEC §6.5) — the day's opening structures:

- ``session_opening_breakout``: the frozen Initial
  Balance breaks and the break is ACCEPTED — closes
  holding beyond the edge with follow-through (a
  displacement close among them, or closes
  progressing beyond the probe close) → continuation
  toward the measured extension (the IB height
  projected from the broken edge), then the next
  situation zone beyond it.  Entry at the first
  trigger close after the accepting formation close,
  while that close still holds beyond the edge.
- ``session_opening_failure``: a probe beyond the IB
  edge that closes back inside before acceptance —
  the failed auction at the session's own scale →
  rotation to the IB mid first, then the opposite
  edge (staged); entry at the first trigger close
  after the rejection close, while price is still
  inside the range; stop beyond the probe extreme.
- ``session_drive_reversal``: the day OPENED outside
  prior value (the drive premise — Dalton's open
  drive ground) and London swept the overnight
  (Asia) extreme and rejected → fade toward the IB
  mid, then the prior value edge the drive left.
- ``session_asia_sweep``: on a day that did NOT open
  outside prior value, London's raid of the Asia
  range (the day's first value) closes back inside →
  rotation to the Asia mid, then the opposite Asia
  edge.  The drive playbook owns the sweep when the
  drive premise stands; this one owns every other
  day's raid — the two can never double-fire.

TIME HONESTY is the family's declared rule, enforced
here at the entry read: an entry may print only in
the day's tradable sessions (London / overlap / New
York, ``live/session_range.ENTRY_SESSIONS`` — the
DST-aware labels the situation's activity block
carries).  A formation fact that confirms in the
day's off hours (or in Asia) is journaled by the arm
stream as the fact it is and refused here as an
entry — a breakout accepted at 21:00 is a different
bet from the morning acceptance, and this family
does not silently trade it as the morning shape.  A
day that forms no range abstains the same way, with
the reason on the arm record.

The measurement core is ``live/session_range.py``
over the engine's own session organs (day_context's
NY day + IB, session_timeframes' DST-aware session
partition, volume_profile's prior-day value — a
TICK-VOLUME profile, named on every record that
carries it, never dressed as traded volume).

Boundary (SPEC §6.5): ``killzone_open`` stays where
it is — a pre-session range break at the London / NY
opens on the H1 clock, entered on the RETEST.  This
family's references are the day's own frozen objects
(IB / Asia range / prior value), its formation clock
is H1 with entries on M15, its breakout enters on
acceptance rather than a retest, and its failure /
sweep / drive hypotheses trade rejections
killzone_open never takes.  7c's auction family
reads probes against MIGRATING developing value;
these references never migrate.

The runner threads two facts in per scan, in the
``set_h4_frame`` idiom:

- ``set_formation(frame, tf)`` — the formation clock
  (H1) and its frame (the scan itself runs on the
  TRIGGER clock: the first read after a formation
  fact is a trigger-clock event);
- ``set_formation_tf(tf)`` — the scan's own clock,
  which for this family IS its trigger clock (M15);
- ``set_situation`` — the current MarketSituation
  snapshot (zones for the breakout's second target,
  day levels for arm corroboration, the opening type
  as recorded evidence).

``live = True``: the family's candidates are live on demo —
the scheduled route governs by declaration since the
owner's 2026-11-25 order (everything goes live directly;
the promotion evaluation is measurement only now, and the
separate owner decision this flag waited for is that
order).
"""
from __future__ import annotations

import math

import pandas as pd

from ..backtest.harness import ExitConfig, simulate_signal_v2
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live import session_range as _sr
from ..live.shared_mechanisms import (
    assess_tp1_qualification,
    declare_ladder,
    resolve_reentry_anchor,
)
from ..reader.session_timeframes import session_of
from .base import Candidate, EngineContext, Playbook
from .live_band import frame_spacing_ok
from .signal_sanity import (
    context_of,
    fin,
    fin_pos,
    instrument_ok,
    signal_sane,
    snapshot_signal,
)
from .sweep_reversal import (
    facts_bound_r12,
    facts_clean_r12,
    nested_levels_ok_r12,
    secret_text_r12,
    stamp_window_ok_r12,
    strict_band_ok,
)

FAMILY = "session_range"

FORMATION_TF = "H1"
TRIGGER_TF = "M15"

#: Minimum remaining-R on the first structural target, on the
#: entry reference — the conservative fallback borrowed from
#: qm_m5's MIN_TARGET_R (``qm_m5.py:90``), explicitly NOT
#: Paul's / Nina's number: no record settles a session-family
#: R floor.  A setup whose TP1 cannot pay this is skipped, not
#: re-targeted (the qm_m5 doctrine, ``qm_m5.py`` docstring).
SESSION_MIN_TARGET_R = 1.0

SESSION_MIN_R_NOTE = (
    "1.0R is the conservative fallback borrowed from qm_m5's "
    "MIN_TARGET_R (qm_m5.py:90) — explicitly NOT Paul's/Nina's "
    "number: no record settles a session-family R floor.")

#: Research-path horizon, in M15 trigger bars: the live
#: validity window (16 H1 bars — the trend profile's two
#: progress windows, ``management_profiles.py``) expressed in
#: trigger bars, so batch and live time out together.
SESSION_HORIZON_M15_BARS = 64


def _ts(frame, k):
    try:
        return str(frame.index[k])
    except Exception:  # noqa: BLE001 — unreadable index
        return None


_EXACT_NUMBERS = (int, float)
_OPENING_TYPES = ("open_drive", "open_test_drive",
                  "open_rejection_reverse", "open_auction",
                  "unknown")


def _fin(v):
    if type(v) not in _EXACT_NUMBERS:
        return None
    try:
        v = float(v)
    except OverflowError:  # huge int absent (round12)
        return None
    return v if math.isfinite(v) else None


def _clean_id(v):
    if type(v) is not str or not 1 <= len(v) <= 128 \
            or secret_text_r12(v) or any(ch.isspace() for ch in v):
        return None
    return v


def _band(high, low, width, mid):
    high, low, width, mid = (_fin(high), _fin(low), _fin(width),
                             _fin(mid))
    if None in (high, low, width, mid) or low <= 0 \
            or high < low or high - low > low \
            or abs(width - (high - low)) > max(1e-9, low * 1e-9) \
            or abs(mid - (high + low) / 2) > max(1e-9, low * 1e-9):
        return None
    return high, low, width, mid


def _range_block(ib: dict | None) -> dict | None:
    if type(ib) is not dict or not facts_clean_r12(ib):
        return None
    band = _band(ib.get("high"), ib.get("low"), ib.get("width"),
                 ib.get("mid"))
    ts = ib.get("ts", ib.get("bar_ts"))
    if band is None or type(ts) is not str or not ts \
            or len(ts) > 64 or secret_text_r12(ts):
        return None
    high, low, width, mid = band
    return {"high": high, "low": low, "width": width,
            "mid": mid, "bar_ts": ts}


def _asia_block(asia: dict | None) -> dict | None:
    if type(asia) is not dict or not facts_clean_r12(asia):
        return None
    band = _band(asia.get("high"), asia.get("low"),
                 asia.get("width"), asia.get("mid"))
    bars = asia.get("bars")
    if band is None or type(bars) is not int \
            or not 1 <= bars <= 48:
        return None
    high, low, width, mid = band
    return {"high": high, "low": low, "mid": mid,
            "width": width, "bars": bars}


class _SessionRangeBase(Playbook):
    """Shared plumbing for the four hypotheses.  The
    scan frame is the TRIGGER frame (M15); the
    formation frame (H1) + its clock are threaded per
    scan."""

    regime_scope = "both"
    session_scope = "any"
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
    live = True  # LIVE on demo (owner order 2026-11-25).
    live_threshold = 60.0

    #: Slice S6: the research-path exit arm.  "control" is
    #: ``simulate_signal_v2`` as today (partial+trail, on the
    #: aligned exits); "ladder" is the S1 Nina ladder
    #: (``ExitConfig(nina_ladder=True)`` — the 1.50R floor on
    #: the actual fill + TP1/TP2 at the family's own targets
    #: + the runner on v2's trail).  The default follows the
    #: pre-registered A/B in tests/test_gs_session.py; the
    #: entry set is identical in both arms — the ladder may
    #: only refuse/drop, never invent.
    default_exit_mode = "control"


    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        # No fact gate of its own: the signal must still be a
        # tradable shape (exact direction/bar, invalidation on
        # the loss side, targets ahead) — a scanner regression
        # minting wrong-side geometry dies here, not at the desk.
        ok, reason = instrument_ok(
            ctx, ("XAUUSD", "GC=F"), "XAUUSD")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return ok, reason
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return ok, reason
        snap = snapshot_signal(signal)
        hypothesis = {
            "session_opening_breakout": "opening_range_breakout",
            "session_opening_failure": "opening_range_failure",
            "session_drive_reversal": "opening_drive_reversal",
            "session_asia_sweep": "asia_range_play",
        }.get(self.name)
        if snap is None or snap["kind"] != self.name \
                or fin(snap["score"]) is None \
                or not 62.0 <= fin(snap["score"]) <= 68.0:
            return False, "signal is not this session setup"
        c = context_of(signal, context)
        entry = fin_pos(snap["entry_ref"])
        day = c.get("day") if type(c) is dict else None
        if not facts_clean_r12(c) \
                or not facts_bound_r12(c, snap) \
                or c.get("family") != FAMILY \
                or c.get("hypothesis") != hypothesis \
                or c.get("formation_tf") != FORMATION_TF \
                or c.get("trigger_tf") != TRIGGER_TF \
                or c.get("entry_tf") != TRIGGER_TF \
                or not (c.get("situation_id") is None
                        or _clean_id(c.get("situation_id"))) \
                or not (c.get("opening_type") is None
                        or c.get("opening_type")
                        in _OPENING_TYPES) \
                or type(day) is not dict:
            return False, "missing session setup facts"
        rng = day.get("range")
        asia = day.get("asia")
        blocks = []
        if rng is not None:
            blocks.append(_range_block(
                {**rng, "ts": rng.get("bar_ts")}
                if type(rng) is dict else rng))
        if asia is not None:
            blocks.append(_asia_block(asia))
        terms = c.get("invalidation_terms")
        # Facts bound to this trade (round11): the day is a
        # clean day identity and every range/asia level sits
        # at the entry's own scale with a real session width,
        # not merely a mid within 2x of entry.
        if entry is None or not blocks \
                or any(b is None for b in blocks) \
                or _clean_id(day.get("day_key")) is None \
                or any(not entry * 0.9 <= b[k] <= entry * 1.1
                       for b in blocks
                       for k in ("high", "low", "mid")) \
                or any(b["width"] > b["low"] * 0.10
                       for b in blocks) \
                or type(terms) not in (list, tuple) \
                or len(terms) > 32 or any(
                    type(t) is not str or secret_text_r12(t)
                    for t in terms) \
                or not stamp_window_ok_r12(
                    day.get("day_key"), snap["timestamp"]) \
                or (type(day.get("range")) is dict
                    and not stamp_window_ok_r12(
                        day["range"].get("bar_ts"),
                        snap["timestamp"])) \
                or day.get("opened_outside_value") not in (
                    None, True, False) \
                or not nested_levels_ok_r12(
                    day.get("prior_value"), entry):
            return False, "session facts foreign/incoherent"
        return True, ""

    def __init__(self) -> None:
        self._processed = -1  # last TRIGGER bar scanned
        # Threaded by the runner per scan (see the module
        # docstring).  Defaults are the bare/research
        # path: formation H1, trigger M15, no formation
        # frame, no snapshot.
        self._formation_tf = FORMATION_TF
        self._formation_frame = None
        self._trigger_tf = TRIGGER_TF
        self._situation = None

    # -- threading (the set_h4_frame idiom) -------------------

    def set_formation(self, frame, tf) -> None:
        """The formation clock + its frame for the scan
        about to run (the scan's own frame is the
        trigger clock's)."""
        if type(tf) is str and tf == FORMATION_TF \
                and frame_spacing_ok(frame, 60):
            self._formation_tf = tf
            self._formation_frame = frame
        else:
            self._formation_frame = None  # respelled clock

    def set_formation_tf(self, tf) -> None:
        """The scan's own clock.  For this family the
        scan runs on the TRIGGER clock, so this names
        the instance's trigger (M15)."""
        self._trigger_tf = tf if type(tf) is str \
            and tf == TRIGGER_TF else ""

    def set_situation(self, snapshot) -> None:
        """Thread the current MarketSituation snapshot
        (a dict in live/situation.py's schema, or
        None)."""
        self._situation = snapshot if type(snapshot) is dict \
            else None

    # -- situation reads ---------------------------------------

    def _situation_id(self):
        snap = self._situation
        if type(snap) is dict:
            return _clean_id(snap.get("situation_id"))
        return None

    def _opening_type(self):
        """The day's opening type as the SITUATION
        recorded it (regime.day — the day object's
        Dalton classification at the London / NY
        checkpoints): recorded evidence on the family's
        signals, never re-derived and never a gate."""
        snap = self._situation
        if type(snap) is not dict:
            return None
        regime = snap.get("regime")
        day = regime.get("day") if type(regime) is dict else None
        value = day.get("opening_type") \
            if type(day) is dict else None
        return value if value in _OPENING_TYPES else None

    def _zone_beyond(self, entry: float,
                     direction: int) -> float | None:
        """The nearest situation zone level strictly
        beyond ``entry`` in ``direction`` (its proximal
        edge — the edge price meets first), from the
        snapshot's location block.  None when no
        snapshot / no such zone: absent stays absent,
        the measured projection stands alone."""
        entry_f = _fin(entry)
        if entry_f is None or entry_f <= 0 \
                or type(direction) is not int \
                or direction not in (1, -1):
            return None
        snap = self._situation
        if type(snap) is not dict:
            return None
        location = snap.get("location")
        if type(location) is not dict:
            return None
        zones = location.get(
            "zones_above" if direction > 0 else "zones_below")
        if type(zones) not in (list, tuple) or len(zones) > 1000:
            return None
        best = None
        for z in zones:
            if type(z) is not dict:
                continue
            bottom, top = _fin(z.get("bottom")), _fin(z.get("top"))
            near = bottom if direction > 0 else top
            far = top if direction > 0 else bottom
            if near is None or near <= 0 or (
                    far is not None and (
                        far <= 0
                        or (far - near) * direction < 0
                        or abs(far - near) > near)):
                continue
            if (near - entry_f) * direction <= 0 \
                    or abs(near - entry_f) > entry_f * 0.05:
                continue
            if best is None or (near - best) * direction < 0:
                best = near
        return best

    # -- the cutoff (the family's declared time rule) --------

    def _entry_session(self, df, m: int) -> str | None:
        """The entry bar's session label (session_of —
        the same DST-aware partition the situation's
        activity block carries), or None when it cannot
        be read.  Entries exist only in ENTRY_SESSIONS;
        every hypothesis checks this before it exists
        as a signal."""
        try:
            return session_of(df.index[m])[0]
        except Exception:  # noqa: BLE001 — unreadable clock
            return None

    def _entry_allowed(self, df, m: int) -> bool:
        return self._entry_session(df, m) in _sr.ENTRY_SESSIONS

    # -- arming (the runner's detection journal) --------------

    def pending_state(self, df) -> dict | None:
        """The family's live ARM as of the trigger
        frame's last closed bar (read off the BREAKOUT
        playbook — the day machine is shared by all four
        hypotheses, so one arm stream serves the
        family): the day's standing session fact —
        a live probe (``probing``), a resolution
        (``accepted`` / ``failed`` / ``swept`` /
        ``drive_rejected``), a death (``invalidated``),
        or one of the family's two standing ABSTENTIONS
        (``no_range`` — the day formed no range, with
        its reason; ``past_cutoff`` — the range stands
        but the day's entry window has closed with no
        resolution taken).  None when the day is still
        inside its opening window with nothing to say.
        Pure.

        Corroboration: the frozen range the machine
        read must be the range the SITUATION's day
        levels carry (location.day_levels — the same
        day object, read by the runner); a snapshot
        whose day levels name a different range does
        not corroborate the arm.  With no snapshot
        threaded the frame read stands alone (the
        research path).  Abstentions carry the flag
        but journal regardless — they are the family's
        refusals, and Pass 9 grades refusals."""
        if type(df) is not pd.DataFrame \
                or self._formation_frame is None \
                or len(df) < 2 \
                or not frame_spacing_ok(df, 15):
            return None
        m = len(df) - 1
        prep = _sr.PreparedSession(self._formation_frame)
        f_idx = _sr.last_formation_bar(
            df, m, self._formation_frame,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if f_idx < 0:
            return None
        day = _sr.session_day_at(prep, f_idx)
        if day is None:
            return None
        phase: str | None = None
        direction: int | None = None
        seq: dict | None = None
        seq_kind: str | None = None
        brk = day.get("breakout")
        sweep = day.get("sweep")
        drive = day.get("drive")
        candidates = [
            (brk, "breakout"), (sweep, "sweep"),
            (drive, "drive")]
        dead = None
        for s, kind in candidates:
            if s and s["phase"] == _sr.PHASE_INVALIDATED:
                dead = (s, kind)
                break
        if dead is not None:
            seq, seq_kind = dead
            phase = "invalidated"
            direction = int(seq["direction"])
        else:
            for s, kind in candidates:
                if s and s["phase"] in (
                        _sr.PHASE_ACCEPTED, _sr.PHASE_REJECTED,
                        _sr.PHASE_SWEPT,
                        _sr.PHASE_DRIVE_REJECTED):
                    seq, seq_kind = s, kind
                    phase = ("failed"
                             if s["phase"] == _sr.PHASE_REJECTED
                             else s["phase"])
                    direction = int(s["direction"])
                    break
            if phase is None:
                for s, kind in candidates:
                    if s and s["phase"] == _sr.PHASE_PROBING:
                        seq, seq_kind = s, kind
                        phase = "probing"
                        direction = int(s["direction"])
                        break
        if phase is None:
            if day.get("no_range") is not None:
                if day["no_range"]["reason"] == "window_open":
                    return None
                phase = "no_range"
            elif day.get("past_cutoff"):
                phase = "past_cutoff"
            elif day.get("ib") is not None:
                phase = "range_set"
            else:
                return None
        corroborated = False
        if day.get("ib") is not None:
            corroborated = True
            snap = self._situation
            if isinstance(snap, dict):
                location = snap.get("location")
                levels = location.get("day_levels") \
                    if isinstance(location, dict) else None
                if not isinstance(levels, dict):
                    corroborated = False
                else:
                    try:
                        snap_high = float(levels.get("ib_high"))
                        snap_low = float(levels.get("ib_low"))
                    except (TypeError, ValueError, OverflowError):
                        corroborated = False
                    else:
                        if not (math.isfinite(snap_high)
                                and math.isfinite(snap_low)) \
                                or abs(snap_high
                                       - day["ib"]["high"]) > 1e-6 \
                                or abs(snap_low
                                       - day["ib"]["low"]) > 1e-6:
                            corroborated = False
        identity_seq = (seq or {}).get("identity") or "|".join(
            ["H1", day["day_key"], "day"])
        return {
            "phase": phase,
            "seq_phase": (seq or {}).get("phase"),
            "seq_kind": seq_kind,
            "formation_tf": self._formation_tf,
            "trigger_tf": self._trigger_tf,
            "direction": direction,
            "day": {
                "day_key": day["day_key"],
                "open_ts": day["open_ts"],
                "range": _range_block(day.get("ib")),
                "asia": _asia_block(day.get("asia")),
                "opened_outside_value":
                    day.get("opened_outside_value"),
                "no_range": day.get("no_range"),
                "last_session": day.get("last_session"),
                "past_cutoff": bool(day.get("past_cutoff"))},
            "sequence": seq,
            "corroborated": corroborated,
            "situation_id": self._situation_id(),
            "identity": f"{identity_seq}|{phase}",
        }

    # -- detection -------------------------------------------

    def _detect_at(self, prep_f, prep_t, df, m: int,
                   f_idx: int):
        raise NotImplementedError

    def _scan(self, df, start: int, end: int):
        if type(df) is not pd.DataFrame or (
                len(df) >= 2 and not frame_spacing_ok(df, 15)):
            return
        """Yield (m, signal) for trigger bars start..end.
        One causal code path for live_signal and
        candidates: each trigger bar's read sees
        formation bars closed by that trigger bar's
        close, and trigger bars <= itself."""
        if self._formation_frame is None:
            return
        prep_f = _sr.PreparedSession(self._formation_frame)
        prep_t = _sr._tm.PreparedFrame(
            df, swing_n=_sr._tm.TRIGGER_SWING_N)
        for m in range(start, end + 1):
            f_idx = _sr.last_formation_bar(
                df, m, self._formation_frame,
                formation_tf=self._formation_tf,
                trigger_tf=self._trigger_tf)
            if f_idx < 0:
                continue
            sig = self._detect_at(prep_f, prep_t, df, m, f_idx)
            if sig is not None:
                yield m, sig

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or isinstance(t, bool) \
                or not isinstance(t, int) or t < 0 or t >= len(df):
            return []
        if t <= self._processed:
            return []  # replayed bar: never rewind (fvg_limit rule)
        out = [sig for _m, sig in
               self._scan(df, self._processed + 1, t)]
        self._processed = t
        return out

    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None,
                   cost: float | None = None) -> list[Candidate]:
        """The research path: ctx.df is the TRIGGER frame
        and the formation frame must be threaded via
        set_formation (the family is a two-clock
        detector; unthreaded, it honestly produces
        nothing).

        ``exit_mode`` selects the exit arm — "control"
        (default) is ``simulate_signal_v2`` as today, the
        partial+trail exit; "ladder" is the S1 Nina ladder
        (``ExitConfig(nina_ladder=True)``).  Both arms run
        on the ALIGNED exits (slice S6, audit shared gap 5):
        the playbook's own stop (``stop_buffer_atr=0.0`` —
        the stop already carries its 0.25 ATR buffer, the
        harness must not add a second one) over
        ``SESSION_HORIZON_M15_BARS`` (64 M15 bars — the live
        validity window, 16 H1 bars, in trigger bars).
        ``cost`` overrides the harness's round-trip cost for
        measurement on a known spread (the fresh-export A/B
        passes $0.24); None keeps the harness default.  The
        entry set is identical in both arms — only the exit
        differs (the ladder may refuse sub-floor setups and
        drop unresolved ones; it never invents a trade)."""
        mode = self.default_exit_mode if exit_mode is None \
            else exit_mode
        if type(mode) is not str or mode not in ("control", "ladder"):
            raise ValueError(
                f"{self.name}: exit_mode must be 'control' or "
                f"'ladder', got {mode!r}")
        if cost is not None and (type(cost) not in (int, float)
                                 or _fin(cost) is None
                                 or not 0 <= _fin(cost) <= 100.0):
            raise ValueError(
                f"{self.name}: cost must be finite and >= 0, "
                f"got {cost!r}")
        df = getattr(ctx, "df", None)
        if type(df) is not pd.DataFrame or len(df) < 30 \
                or self._formation_frame is None \
                or not {"open", "high", "low", "close"} <= set(
                    getattr(df, "columns", [])):
            return []
        exits = ExitConfig(
            horizon=SESSION_HORIZON_M15_BARS,
            stop_buffer_atr=0.0,
            nina_ladder=(mode == "ladder"))
        if cost is not None:
            exits.cost = float(cost)
        out: list[Candidate] = []
        for m, sig in self._scan(df, 0, len(df) - 1):
            oc = simulate_signal_v2(df, sig, exits=exits)
            if oc is None:
                continue
            side = "long" if sig.direction > 0 else "short"
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=float(sig.score),
                thesis=(f"{self.name} {side} @ "
                        f"{sig.entry_ref:.1f} (bar {m}): "
                        f"{'; '.join(sig.factors)}; "
                        f"exit arm: {mode}"),
                context=dict(sig.live_context or {})))
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed}

    def import_state(self, state: dict) -> None:
        v = state.get("processed", -1) if isinstance(state, dict) else -1
        self._processed = v if type(v) is int \
            and -1 <= v <= 10 ** 7 else -1

    # -- shared signal construction ---------------------------

    @staticmethod
    def _tp1_gate(*, entry: float, stop: float,
                  direction: int, targets) -> dict:
        """Slice S6 (audit §1(a)/§2(a)/§3(a)/§4(a)): the
        minimum-R qualification on the FIRST structural
        target, on the entry reference, against the
        playbook's own stop.  The gate passes ONLY when the
        first target clears ``SESSION_MIN_TARGET_R`` — a
        further target clearing it does NOT save the setup
        ("plan_further" is refused here): a compressed
        pattern that cannot pay to its own first target is
        skipped, not re-targeted (the qm_m5 doctrine).
        This is a QUALIFICATION floor below the 1.50R
        invariant — it goes through
        ``assess_tp1_qualification``, never
        ``assess_r_floor(floor=1.0)`` (geo5 refuses a
        sub-invariant floor there, correctly: that door is
        order authorization).  The ladder and the order
        path still enforce 1.50R on the actual fill.  The
        assessment rides the signal context as ``r_floor``
        (the harness re-measures it on the actual fill at
        order time)."""
        res = assess_tp1_qualification(
            entry=entry, stop=stop, direction=direction,
            targets=targets, floor=SESSION_MIN_TARGET_R)
        return {**res, "floor": SESSION_MIN_TARGET_R,
                "note": SESSION_MIN_R_NOTE}

    def _context(self, *, hypothesis, day, terms,
                 extra, entry=None, stop=None, direction=None,
                 targets=None, gate=None) -> dict:
        formation_tf = self._formation_tf
        trigger_tf = self._trigger_tf
        ctx = {
            "family": FAMILY,
            "hypothesis": hypothesis,
            "formation_tf": formation_tf,
            "trigger_tf": trigger_tf,
            "entry_tf": trigger_tf,
            # The additive wiring facts the runner's shared
            # builders read (management_block_for's context
            # clock; the book's per-scenario clocks).  The
            # family's horizon is CONSTANT (intraday,
            # SPEC §6.5 — every sequence is a session
            # object), so no management_horizon key is
            # carried: the registry default resolves it,
            # and the management clock is the formation
            # clock — the day thesis is managed against
            # the session it formed in.
            "management_context_timeframe": formation_tf,
            "scenario_clocks": {
                "formation_tf": formation_tf,
                "refinement_tf": None,
                "trigger_tf": trigger_tf,
                "entry_tf": trigger_tf,
                "management_tf": formation_tf},
            "situation_id": self._situation_id(),
            "opening_type": self._opening_type(),
            "day": {
                "day_key": day["day_key"],
                "range": _range_block(day.get("ib")),
                "asia": _asia_block(day.get("asia")),
                "opened_outside_value":
                    day.get("opened_outside_value"),
                "prior_value": day.get("prior_value")},
            "invalidation_terms": list(terms),
        }
        if type(extra) is dict and facts_clean_r12(extra):
            for key, value in extra.items():
                if key not in ctx:
                    ctx[key] = value
        # Slice S6: the S1 wiring rides the signal — the
        # R-floor assessment on the entry reference, the
        # declared TP ladder (TP1/TP2 at the playbook's own
        # structural targets + an open runner, 50/25/25),
        # and the re-entry anchor stamped explicitly (the
        # session range — the IB the family already carries —
        # so the offer is visible and wins the resolver's
        # precedence 1).  All three need the geometry, so
        # they are stamped here, never re-derived downstream.
        if entry is not None and stop is not None \
                and direction is not None \
                and targets is not None:
            # The gate assessment is computed once by the
            # caller (it is the refusal decision) and rides
            # here — never recomputed downstream.
            if gate is not None:
                ctx["r_floor"] = gate
            ctx["ladder"] = declare_ladder(
                entry=float(entry), stop=float(stop),
                direction=int(direction),
                targets=targets).journal()
            anchor = resolve_reentry_anchor(
                playbook=self.name, signal=None,
                ctx={"live_context": ctx})
            if anchor is not None:
                ctx["reentry_anchor"] = anchor
        return ctx

    def _signal(self, *, index, timestamp, direction, score,
                factors, entry_ref, entry_zone, invalidation,
                targets, atr, context) -> GoldenSignal | None:
        import copy as _copy
        import datetime as _dt
        if type(direction) is not int or direction not in (1, -1) \
                or type(index) is not int or index < 0 \
                or not isinstance(timestamp, _dt.datetime) \
                or type(factors) not in (list, tuple) \
                or len(factors) > 32 or any(
                    type(f) is not str or secret_text_r12(f)
                    for f in factors) \
                or type(entry_zone) not in (list, tuple) \
                or len(entry_zone) != 2 \
                or type(targets) not in (list, tuple) \
                or not 1 <= len(targets) <= 32 \
                or type(context) is not dict \
                or not facts_clean_r12(context):
            return None
        vals = [_fin(x) for x in
                (entry_ref, entry_zone[0], entry_zone[1],
                 invalidation, atr, score, *targets)]
        if any(v is None for v in vals):
            return None
        entry_f, zlo, zhi, inv_f, atr_f, score_f = vals[:6]
        target_vals = vals[6:]
        risk = (entry_f - inv_f) * direction
        if min(entry_f, inv_f, atr_f) <= 0 \
                or not 62.0 <= score_f <= 68.0 \
                or atr_f < entry_f * 1e-5 \
                or atr_f > entry_f * 0.05 \
                or not entry_f * 1e-5 <= risk <= entry_f * 0.05 \
                or not zlo <= entry_f <= zhi \
                or zhi - zlo > entry_f \
                or any(t <= 0
                       or (t - entry_f) * direction
                       < entry_f * 1e-5
                       or abs(t - entry_f) > entry_f
                       for t in target_vals):
            return None
        entry_ref, invalidation, atr, score = (
            entry_f, inv_f, atr_f, score_f)
        entry_zone = (zlo, zhi)
        targets = sorted(set(target_vals),
                         key=lambda t: (t - entry_f) * direction)
        sig = GoldenSignal(
            index=index, timestamp=timestamp,
            direction=direction, score=float(score),
            kind=self.name, factors=list(factors),
            entry_zone=(float(entry_zone[0]),
                        float(entry_zone[1])),
            entry_ref=float(entry_ref),
            invalidation=float(invalidation),
            targets=[float(t) for t in targets],
            atr=float(atr))
        sig.live_context = _copy.deepcopy(context)
        return sig

    def _first_trigger_after(self, df, formation_bar: int) -> int:
        return _sr.first_bar_after(
            self._formation_frame, formation_bar, df,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)


class SessionOpeningBreakoutPlaybook(_SessionRangeBase):
    name = "session_opening_breakout"
    description = (
        "Session opening-range breakout: the day's "
        "frozen Initial Balance (first H1 bar) breaks "
        "and the break is ACCEPTED — at least two "
        "formation closes beyond the edge with "
        "follow-through (a displacement close among "
        "them, or closes progressing beyond the probe "
        "close).  Entry at the first trigger close "
        "after the accepting close, while that close "
        "still holds beyond the edge and prints in a "
        "tradable session; stop back inside the range "
        "beyond the broken edge; targets the measured "
        "extension (the IB height projected), then the "
        "next situation zone beyond it."
    )
    context_description = (
        "The range is the day object's IB (live/"
        "day_context.py — the trading day's first H1 "
        "bar), frozen when the day's second bar prints; "
        "later bars never widen it.  A single close "
        "beyond the edge is a probe, not a breakout: "
        "acceptance needs the second holding close AND "
        "follow-through — the reaction doctrine's "
        "acceptance-by-closes read, never the first "
        "poke.  Distinct from killzone_open (a "
        "pre-session range break entered on the RETEST, "
        "H1 clock): this entry is the acceptance itself, "
        "on the M15 read after it."
    )

    def _detect_at(self, prep_f, prep_t, df, m, f_idx):
        day = _sr.session_day_at(prep_f, f_idx)
        if day is None or day.get("ib") is None:
            return None
        seq = day.get("breakout")
        if seq is None or seq["phase"] != _sr.PHASE_ACCEPTED:
            return None
        accept_bar = seq["resolution_bar"]
        if accept_bar is None:
            return None
        # Entry at the FIRST trigger close after the
        # accepting formation close — one acceptance,
        # one entry read; later trigger bars are the
        # trade running, not new entries.
        if m != self._first_trigger_after(df, accept_bar):
            return None
        if not self._entry_allowed(df, m):
            return None
        d = int(seq["direction"])
        ib = day["ib"]
        edge = ib["high"] if d > 0 else ib["low"]
        entry = float(df["close"].iloc[m])
        if not math.isfinite(entry) or entry <= 0 \
                or (entry - edge) * d <= 0:
            return None
        atr_f = prep_f.atr(accept_bar)
        if not atr_f:
            return None
        stop = edge - d * _sr.STOP_BUFFER_ATR * atr_f
        # Targets: the measured extension first (the IB
        # height projected from the broken edge), then
        # the next situation zone beyond it — filtered
        # to levels strictly beyond the entry (an entry
        # that already ran past the projection has
        # consumed it; nothing left = no signal, the
        # honest abstention).
        measured = edge + d * ib["width"]
        targets = [t for t in (measured,)
                   if (t - entry) * d > 0]
        zone = self._zone_beyond(entry, d)
        if zone is not None and all(
                (zone - t) * d > 0 for t in targets):
            targets.append(zone)
        if not targets:
            return None
        # Slice S6 (audit §1(a)): the measured extension
        # must pay >= 1.0R from the entry — a breakout whose
        # entry already ran most of the IB height still
        # fires with the projection a few ticks away, while
        # the stop sits a full 0.25 ATR inside the range.
        gate = self._tp1_gate(entry=entry, stop=stop,
                              direction=d, targets=targets)
        if gate["decision"] != "trade":
            return None
        score = 64.0 + (4.0 if prep_t.body_dominated(
            m, d) else 0.0)
        terms = [
            (f"{self._formation_tf} close back inside the "
             f"opening range (beyond {edge:.2f}) — the "
             "acceptance failed; the breakout thesis is "
             "dead (thesis exit, Pass 6 plan)"),
            ("the day's entry window closing (the off "
             "hours) ends the session thesis by its own "
             "clock"),
        ]
        context = self._context(
            hypothesis="opening_range_breakout", day=day,
            terms=terms,
            extra={
                "breakout": {
                    "probe_ts": seq["probe_ts"],
                    "accept_ts": seq["resolution_ts"],
                    "outside_closes": seq["outside_closes"],
                    "displacement": seq["displacement"],
                    "progressed": seq["progressed"],
                    "extreme_price": seq["extreme_price"]},
                "entry_session": self._entry_session(df, m)},
            entry=entry, stop=stop, direction=d,
            targets=targets, gate=gate)
        return self._signal(
            index=m, timestamp=df.index[m], direction=d,
            score=score,
            factors=["session_opening_breakout",
                     "ib_break_accepted",
                     "follow_through_closes"],
            entry_ref=entry,
            entry_zone=(min(entry, edge), max(entry, edge)),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


class SessionOpeningFailurePlaybook(_SessionRangeBase):
    name = "session_opening_failure"
    description = (
        "Session opening-range failure: a probe beyond "
        "the frozen IB edge that closes back inside "
        "before acceptance — the failed auction at the "
        "session's own scale.  Entry at the first "
        "trigger close after the rejection close, while "
        "price is still inside the range; rotation "
        "targets the IB mid first, then the opposite "
        "edge (staged); stop beyond the probe extreme "
        "(acceptance forming beyond it is the failure "
        "failing)."
    )
    context_description = (
        "The rejection is the probe sequence's own "
        "fact (live/session_range.py): the probe close "
        "left the frozen range and a later formation "
        "close returned inside BEFORE the acceptance "
        "read (two holding closes + follow-through) "
        "could form.  The rotation is the thesis — mid "
        "first because the traverse pays there if it "
        "pays at all, the far edge as the full traverse "
        "(the day's 80%-style completion is a stated "
        "expectation for the shadow book to grade, "
        "never assumed in the detector).  Distinct "
        "from 7c's value rejection: that reference is "
        "migrating developing value; this one is the "
        "frozen session range."
    )

    def _detect_at(self, prep_f, prep_t, df, m, f_idx):
        day = _sr.session_day_at(prep_f, f_idx)
        if day is None or day.get("ib") is None:
            return None
        seq = day.get("breakout")
        if seq is None or seq["phase"] != _sr.PHASE_REJECTED:
            return None
        resolution_bar = seq["resolution_bar"]
        if resolution_bar is None:
            return None
        if m != self._first_trigger_after(df, resolution_bar):
            return None
        if not self._entry_allowed(df, m):
            return None
        d = int(seq["direction"])       # the probe's side
        fade_d = -d
        ib = day["ib"]
        entry = float(df["close"].iloc[m])
        if not math.isfinite(entry) \
                or not (ib["low"] <= entry <= ib["high"]):
            return None
        targets = [t for t in (ib["mid"],
                               ib["low"] if d > 0
                               else ib["high"])
                   if (t - entry) * fade_d > 0]
        if not targets:
            return None
        atr_f = prep_f.atr(resolution_bar)
        if not atr_f:
            return None
        extreme = float(seq["extreme_price"])
        stop = extreme + d * _sr.STOP_BUFFER_ATR * atr_f
        # Slice S6 (audit §2(a)): the IB-mid target
        # routinely cannot pay 1R on a narrow IB, and the
        # opposite edge is the second target, not the
        # first — a failed auction whose first target
        # already sits inside the stop is not a trade.  A
        # further target clearing the floor does NOT save
        # it.
        gate = self._tp1_gate(entry=entry, stop=stop,
                              direction=fade_d, targets=targets)
        if gate["decision"] != "trade":
            return None
        score = 63.0 + (4.0 if prep_t.body_dominated(
            m, fade_d) else 0.0)
        terms = [
            (f"{self._formation_tf} close beyond the probe "
             f"extreme {extreme:.2f} — the auction accepted "
             "beyond the probe after all; the failure "
             "thesis is dead (thesis exit, Pass 6 plan)"),
            (f"{self._formation_tf} close beyond the probed "
             "edge and holding (acceptance forming) ends "
             "the rotation premise"),
        ]
        context = self._context(
            hypothesis="opening_range_failure", day=day,
            terms=terms,
            extra={
                "failure": {
                    "probe_ts": seq["probe_ts"],
                    "rejection_ts": seq["resolution_ts"],
                    "extreme_price": extreme},
                "rotation": {
                    "first_target": "ib_mid",
                    "second_target": "opposite_edge"},
                "entry_session": self._entry_session(df, m)},
            entry=entry, stop=stop, direction=fade_d,
            targets=targets, gate=gate)
        return self._signal(
            index=m, timestamp=df.index[m], direction=fade_d,
            score=score,
            factors=["session_opening_failure",
                     "probe_rejected_at_range_edge",
                     "rotation_to_mid"],
            entry_ref=entry,
            entry_zone=(min(entry, ib["mid"]),
                        max(entry, ib["mid"])),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


class SessionDriveReversalPlaybook(_SessionRangeBase):
    name = "session_drive_reversal"
    description = (
        "Session opening-drive reversal (SPEC §6.5's "
        "opening_drive_reversal): the day OPENED "
        "outside prior value — the drive premise — and "
        "London's opening bars swept the overnight "
        "(Asia) extreme in the drive's direction and "
        "rejected (extreme beyond, close back inside "
        "the Asia range).  Entry at the first trigger "
        "close after the rejection close; fade toward "
        "the IB mid first, then the prior value edge "
        "the drive left; stop beyond the sweep extreme."
    )
    context_description = (
        "The premise is the day object's own account: "
        "the open vs the PRIOR day's value area (live/"
        "volume_profile.py over the prior day's H1 "
        "bars — a tick-volume profile, named on the "
        "record) and Dalton's opening-type vocabulary "
        "(the situation's regime.day opening_type rides "
        "as recorded evidence).  The sweep is of the "
        "OVERNIGHT extreme — the day's Asia range, the "
        "situation's overnight levels — inside London's "
        "first two bars: an opening drive that gets "
        "rejected at the overnight extreme is the "
        "open-rejection-reverse shape, and the fade is "
        "its trade.  This playbook owns the Asia sweep "
        "whenever the drive premise stands (the sweep "
        "playbook abstains on those days) — one event, "
        "one owner."
    )

    def _detect_at(self, prep_f, prep_t, df, m, f_idx):
        day = _sr.session_day_at(prep_f, f_idx)
        if day is None or day.get("ib") is None \
                or day.get("asia") is None \
                or day.get("prior_value") is None:
            return None
        seq = day.get("drive")
        if seq is None or seq["phase"] != _sr.PHASE_DRIVE_REJECTED:
            return None
        sweep_bar = seq["sweep_bar"]
        if m != self._first_trigger_after(df, sweep_bar):
            return None
        if not self._entry_allowed(df, m):
            return None
        d = int(seq["direction"])       # the drive's side
        fade_d = -d
        asia = day["asia"]
        ib = day["ib"]
        entry = float(df["close"].iloc[m])
        if not math.isfinite(entry) \
                or not (asia["low"] <= entry <= asia["high"]):
            return None
        prior_edge = (day["prior_value"]["vah"] if d > 0
                      else day["prior_value"]["val"])
        targets = [t for t in (ib["mid"], prior_edge)
                   if (t - entry) * fade_d > 0]
        if not targets:
            return None
        atr_f = prep_f.atr(sweep_bar)
        if not atr_f:
            return None
        extreme = float(seq["extreme_price"])
        stop = extreme + d * _sr.STOP_BUFFER_ATR * atr_f
        # Slice S6 (audit §3(a)): the fade's first target
        # is the IB mid — it must pay >= 1.0R from the
        # entry.  TP2 keeps the prior value edge (audit
        # §3(b) KEEP verdict: measured on the fresh export
        # it pays 2.27R when reached, 3/6, EV 1.137 vs the
        # 2R rung's 1/6, EV 0.333 — a tick-volume profile
        # edge, named as such, never dressed as traded
        # volume).
        gate = self._tp1_gate(entry=entry, stop=stop,
                              direction=fade_d, targets=targets)
        if gate["decision"] != "trade":
            return None
        score = 63.0 + (4.0 if prep_t.body_dominated(
            m, fade_d) else 0.0)
        terms = [
            (f"{self._formation_tf} close beyond the sweep "
             f"extreme {extreme:.2f} — the drive was "
             "accepted after all; the reversal thesis is "
             "dead (thesis exit, Pass 6 plan)"),
            (f"{self._formation_tf} close back beyond the "
             "overnight edge and holding — the drive "
             "resumes; the fade's premise is gone"),
        ]
        context = self._context(
            hypothesis="opening_drive_reversal", day=day,
            terms=terms,
            extra={
                "drive": {
                    "opened_outside_value":
                        day.get("opened_outside_value"),
                    "sweep_ts": seq["sweep_ts"],
                    "extreme_price": extreme,
                    "overnight_edge": seq["edge"]},
                "entry_session": self._entry_session(df, m)},
            entry=entry, stop=stop, direction=fade_d,
            targets=targets, gate=gate)
        return self._signal(
            index=m, timestamp=df.index[m], direction=fade_d,
            score=score,
            factors=["session_drive_reversal",
                     "opened_outside_prior_value",
                     "overnight_sweep_rejected"],
            entry_ref=entry,
            entry_zone=(min(entry, ib["mid"]),
                        max(entry, ib["mid"])),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


class SessionAsiaSweepPlaybook(_SessionRangeBase):
    name = "session_asia_sweep"
    description = (
        "Session Asia-range play (SPEC §6.5's "
        "asia_range_play): the Asia range is the day's "
        "first value; London's opening bars sweep one "
        "edge (extreme beyond, close back inside) on a "
        "day that did NOT open outside prior value → "
        "rotation to the Asia mid first, then the "
        "opposite Asia edge (staged).  Entry at the "
        "first trigger close after the sweep close; "
        "stop beyond the sweep extreme."
    )
    context_description = (
        "A sweep is a raid, not a repricing: the "
        "London bar's extreme takes the Asia edge and "
        "its close comes home.  A London close BEYOND "
        "the edge is acceptance territory — the raid "
        "read dies for that side (the breakout family "
        "and killzone_open read breaks; this playbook "
        "reads only rejections).  Days that opened "
        "outside prior value belong to the drive "
        "reversal playbook (the same event under a "
        "stronger premise) — this one abstains there, "
        "so the family never double-fires one sweep."
    )

    def _detect_at(self, prep_f, prep_t, df, m, f_idx):
        day = _sr.session_day_at(prep_f, f_idx)
        if day is None or day.get("asia") is None:
            return None
        # The drive premise owns the day when it stands:
        # opened outside prior value -> the drive
        # reversal playbook's ground, never this one's.
        if day.get("opened_outside_value") in (1, -1):
            return None
        seq = day.get("sweep")
        if seq is None or seq["phase"] != _sr.PHASE_SWEPT:
            return None
        sweep_bar = seq["sweep_bar"]
        # Slice S6 (audit §4(a)): the second-close
        # rejection rule — one close is not a rejection.
        # The bar AFTER the sweep bar must close back
        # INSIDE the swept edge (in the raid's direction:
        # a close beyond the edge is acceptance territory
        # — the day machine's death watch only fires on a
        # close beyond the sweep EXTREME, so a confirming
        # close beyond the edge but inside the extreme
        # leaves the sweep SWEPT; this rule refuses
        # exactly those).  No confirming close printed yet
        # (m still at/before the sweep bar) means no
        # signal — the rule waits, it never guesses.
        confirm_bar = sweep_bar + 1
        if f_idx <= sweep_bar:
            return None
        d0 = int(seq["direction"])       # the raid's side
        edge = float(seq["edge"])
        confirm_close = float(prep_f.c[confirm_bar])
        if not math.isfinite(confirm_close) \
                or (confirm_close - edge) * d0 > 0:
            return None
        if m != self._first_trigger_after(df, confirm_bar):
            return None
        if not self._entry_allowed(df, m):
            return None
        d = d0
        fade_d = -d
        asia = day["asia"]
        entry = float(df["close"].iloc[m])
        if not math.isfinite(entry) \
                or not (asia["low"] <= entry <= asia["high"]):
            return None
        far_edge = asia["low"] if d > 0 else asia["high"]
        targets = [t for t in (asia["mid"], far_edge)
                   if (t - entry) * fade_d > 0]
        if not targets:
            return None
        atr_f = prep_f.atr(sweep_bar)
        if not atr_f:
            return None
        extreme = float(seq["extreme_price"])
        stop = extreme + d * _sr.STOP_BUFFER_ATR * atr_f
        # Slice S6 (audit §4(a)): the Asia-mid target must
        # pay >= 1.0R from the entry — the thinnest
        # evidence in the family earns its 62.0 only past
        # this gate and the second-close rule above.
        gate = self._tp1_gate(entry=entry, stop=stop,
                              direction=fade_d, targets=targets)
        if gate["decision"] != "trade":
            return None
        score = 62.0 + (4.0 if prep_t.body_dominated(
            m, fade_d) else 0.0)
        terms = [
            (f"{self._formation_tf} close beyond the sweep "
             f"extreme {extreme:.2f} — the raid was "
             "accepted after all; the rotation thesis is "
             "dead (thesis exit, Pass 6 plan)"),
            (f"{self._formation_tf} close beyond the Asia "
             "edge and holding — the sweep becomes a "
             "break; the fade's premise is gone"),
        ]
        context = self._context(
            hypothesis="asia_range_play", day=day,
            terms=terms,
            extra={
                "sweep": {
                    "sweep_ts": seq["sweep_ts"],
                    "extreme_price": extreme,
                    "edge": seq["edge"],
                    "confirm_bar": confirm_bar},
                "rotation": {
                    "first_target": "asia_mid",
                    "second_target": "opposite_edge"},
                "entry_session": self._entry_session(df, m)},
            entry=entry, stop=stop, direction=fade_d,
            targets=targets, gate=gate)
        return self._signal(
            index=m, timestamp=df.index[m], direction=fade_d,
            score=score,
            factors=["session_asia_sweep",
                     "london_sweep_of_asia_edge",
                     "rotation_to_mid"],
            entry_ref=entry,
            entry_zone=(min(entry, asia["mid"]),
                        max(entry, asia["mid"])),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


SESSION_PLAYBOOKS = (
    SessionOpeningBreakoutPlaybook,
    SessionOpeningFailurePlaybook,
    SessionDriveReversalPlaybook,
    SessionAsiaSweepPlaybook,
)
