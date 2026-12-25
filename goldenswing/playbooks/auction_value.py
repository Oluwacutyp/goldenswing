"""Auction / value family (MarketSituation Pass 7c,
SPEC §6.3) — the three hypotheses of the auction:

- ``auction_value_acceptance``: price probes beyond the
  developing value area and is ACCEPTED — closes hold
  outside the probed value while developing value
  migrates toward price (the auction re-pricing).
  Entry on the M15 retest that holds outside the probed
  edge; targets the next zone beyond (the situation's
  zones when threaded, else the value-height
  projection); stop beyond the probed edge.
- ``auction_value_rejection``: the probe is REJECTED —
  a close back inside the probed value before
  acceptance (a failed auction).  Entry at the first
  M15 close after the rejection, rotation toward the
  POC, then the opposite edge; stop beyond the probe's
  extreme.  The classic rotation-completion rate (the
  "80% rule") is carried as a STATED hypothesis this
  family's own shadow book must validate — it is never
  assumed in the detector (SPEC §6.3).
- ``auction_lvn_traversal``: price enters a low-volume
  node between two high-volume shelves → fast traversal
  to the far shelf.  Entry on the M15 close that crosses
  into the node; tight invalidation beyond the near
  shelf.

The measurement core is ``live/auction_value.py`` over
``live/developing_value.py`` — the §6.3 developing-value
extension the MarketSituation itself carries in
``location.value`` (one implementation of developing
value: the situation's current state and this family's
per-bar history are the same computation on the same
bars, so they cannot disagree).  The situation snapshot
the runner threads in contributes what the snapshot
owns: the situation_id stamp, the zones the acceptance
continuation targets, and the session VWAP context —
all recorded on the signal's context, source stated.

The runner threads two facts in per scan, in the
``set_h4_frame`` idiom:

- ``set_formation(frame, tf)`` — the formation clock
  (H1) and its frame (the scan itself runs on the
  TRIGGER clock, M15: the retest hold and the rejection
  read are M15 events);
- ``set_situation`` — the current MarketSituation
  snapshot.

``live = True``: the family's candidates are live on demo —
the scheduled route governs by declaration since the
owner's 2026-11-25 order (everything goes live directly;
the promotion evaluation is measurement only now, and the
separate owner decision this flag waited for is that
order).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..backtest.harness import ExitConfig, simulate_signal_v2
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live import auction_value as _av
from ..live import developing_value as _dv
from ..live import trend_momentum as _tm
from ..live.shared_mechanisms import (
    assess_r_floor,
    declare_ladder,
)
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

FAMILY = "auction_value"

FORMATION_TF = "H1"
TRIGGER_TF = "M15"

#: Expected hold is one validity window (16 management bars) —
#: the progress expectation the hold policy judges against.
#: Slice S5 (audit §1(e)/§2/§3(e)).  Provenance: the family's
#: EXISTING staleness number (live/auction_value.py:140) — not
#: a Paul/Nina number, and not a bar; it is declared on the
#: signal context (expected_hold_bars), never enforced as a
#: refusal.
EXPECTED_HOLD_BARS = 16

#: LVN fast expiry (audit §3(c)): the traversal thesis is fast —
#: stale if the far shelf is not reached within 8 M15 bars
#: (2 hours) after entry.  Conservative-fallback — PROVISIONAL,
#: not a Paul/Nina number, declared only and never enforced,
#: to be replaced by the family's measured traversal-duration
#: distribution.  (Owner correction 2026-12-11: a
#: conservative-fallback number is never a rule to enforce.)
LVN_FAST_EXPIRY_BARS = 8


_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)


def _fin(v) -> float | None:
    """Exact finite float or None — string/bool/subclass
    geometry is absent, never coerced into a level
    (round10)."""
    if type(v) not in _EXACT_NUMBERS:
        return None
    try:
        v = float(v)
    except OverflowError:  # huge int absent (round12)
        return None
    return v if math.isfinite(v) else None


def _clean_id(v):
    if type(v) is not str or not 1 <= len(v) <= 128 \
            or secret_text_r12(v) or any(
                ch.isspace() for ch in v):
        return None
    return v


def _zone_near(entry, direction, zones):
    entry_f = _fin(entry)
    if entry_f is None or entry_f <= 0 or type(direction) \
            not in (int, np.int64, np.int32) \
            or int(direction) not in (1, -1) \
            or type(zones) not in (list, tuple) \
            or len(zones) > 1000:
        return None
    direction = int(direction)
    best = None
    for z in zones:
        if type(z) is not dict:
            continue
        bottom, top = _fin(z.get("bottom")), _fin(z.get("top"))
        near = bottom if direction > 0 else top
        far = top if direction > 0 else bottom
        if near is None or near <= 0 or (
                far is not None and (
                    far <= 0 or (far - near) * direction < 0
                    or abs(far - near) > near)):
            continue
        if (near - entry_f) * direction <= 0 \
                or abs(near - entry_f) > entry_f * 0.05:
            continue
        if best is None or (near - best) * direction < 0:
            best = near
    return best


def _bar_ok(o, h, l, c) -> bool:
    # _fin per value, inlined (perf4): identical verdicts
    # — bool/non-numeric/non-finite/non-positive absent.
    vals = [_fin(o), _fin(h), _fin(l), _fin(c)]
    if any(v is None for v in vals):
        return False
    o, h, l, c = vals
    return (math.isfinite(o) and math.isfinite(h)
            and math.isfinite(l) and math.isfinite(c)
            and o > 0 and h > 0 and l > 0 and c > 0
            and l <= min(o, c) and max(o, c) <= h)


def _trigger_arrays(df):
    """(open, high, low, close) float arrays or None when
    the trigger frame cannot carry a read (missing /
    duplicated / non-numeric columns)."""
    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df) or (
                isinstance(df.index, pd.DatetimeIndex) and (
                    df.index.has_duplicates
                    or not df.index.is_monotonic_increasing)):
            return None
        return tuple(df[k].to_numpy(dtype=float).copy()
                     for k in ("open", "high", "low", "close"))
    except Exception:  # noqa: BLE001 - degenerate absent
        return None


def _ts(frame, k):
    try:
        return str(frame.index[k])
    except Exception:
        return None


def _value_block(state: dict | None) -> dict | None:
    """The developing-value summary carried on contexts
    and arm records: levels, day, migration — and the
    volume basis, named on every record (tick volume,
    never dressed as traded volume)."""
    if type(state) is not dict or state.get("status") != "ok" \
            or not facts_clean_r12(state):
        return None
    poc, vah, val = (_fin(state.get("poc")), _fin(state.get("vah")),
                     _fin(state.get("val")))
    bars = state.get("bars")
    if None in (poc, vah, val) or min(poc, vah, val) <= 0 \
            or not val <= poc <= vah \
            or vah - val > val \
            or _clean_id(state.get("day_key")) is None \
            or type(bars) is not int or not 0 <= bars <= 48 \
            or state.get("volume_basis") != "tick_volume" \
            or not (state.get("migration") is None
                    or type(state.get("migration")) in (str, dict)):
        return None
    return {"poc": poc, "vah": vah, "val": val,
            "day_key": state.get("day_key"), "bars": bars,
            "volume_basis": "tick_volume",
            "migration": state.get("migration")}


class _AuctionValueBase(Playbook):
    """Shared plumbing for the three hypotheses.  The
    scan frame is the TRIGGER frame (M15); the formation
    frame (H1) + its clock are threaded per scan."""

    regime_scope = "both"
    session_scope = "any"
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
    live = True  # LIVE on demo (owner order 2026-11-25).
    live_threshold = 60.0
    # Slice S5 (audit §1(a)/§2/§3(a)): the production exit arm.
    # "control" is the v2 partial+trail exit; "ladder" is the S1
    # Nina ladder (1.50R floor on the actual fill + the named
    # structural ladder).  The A/B in tests/test_gs_auction.py
    # compares the arms on the same window and the default follows
    # its rule, per playbook.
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
        # Fact gate (round10): this family's own kind/score
        # and the value facts it claims, at the entry scale.
        snap = snapshot_signal(signal)
        hypothesis = {
            "auction_value_acceptance": "value_acceptance",
            "auction_value_rejection":
                "value_rejection_rotation",
            "auction_lvn_traversal": "lvn_traversal",
        }.get(self.name)
        if snap is None or snap["kind"] != self.name \
                or fin(snap["score"]) is None \
                or not 62.0 <= fin(snap["score"]) <= 68.0:
            return False, "signal is not this auction setup"
        c = context_of(signal, context)
        entry = fin_pos(snap["entry_ref"])
        value = c.get("value") if type(c) is dict else None
        probe = c.get("probe") if type(c) is dict else None
        if not facts_clean_r12(c) \
                or not facts_bound_r12(c, snap) \
                or c.get("family") != FAMILY \
                or c.get("hypothesis") != hypothesis \
                or c.get("formation_tf") != FORMATION_TF \
                or c.get("trigger_tf") != TRIGGER_TF \
                or c.get("entry_tf") != TRIGGER_TF \
                or type(c.get("expected_hold_bars")) is not int \
                or c.get("expected_hold_bars") != EXPECTED_HOLD_BARS \
                or c.get("volume_basis") != "tick_volume" \
                or not (c.get("situation_id") is None
                        or _clean_id(c.get("situation_id"))) \
                or type(value) is not dict or type(probe) is not dict:
            return False, "missing auction setup facts"
        block = _value_block({**value, "status": "ok"})
        extreme = _fin(probe.get("extreme_price"))
        terms = c.get("invalidation_terms")
        outside = probe.get("outside_closes")
        # Facts bound to this trade (round11): value/probe at
        # the entry's own scale (not merely within 2x), a
        # measured value area (bars >= 1, real width), and an
        # exact outside-close count the probe actually made.
        if block is None or entry is None \
                or block["bars"] < 1 \
                or not block["vah"] > block["val"] \
                or block["vah"] - block["val"] > block["val"] * 0.10 \
                or any(not entry * 0.9 <= block[k] <= entry * 1.1
                       for k in ("poc", "vah", "val")) \
                or extreme is None \
                or not entry * 0.9 <= extreme <= entry * 1.1 \
                or type(outside) is not int \
                or not 1 <= outside <= 1000 \
                or type(probe.get("probe_ts")) is not str \
                or not probe.get("probe_ts") \
                or len(probe.get("probe_ts")) > 64 \
                or secret_text_r12(probe.get("probe_ts")) \
                or type(probe.get("ref")) is not dict \
                or type(terms) not in (list, tuple) \
                or len(terms) > 32 or any(
                    type(t) is not str or secret_text_r12(t)
                    for t in terms) \
                or not stamp_window_ok_r12(
                    probe.get("probe_ts"), snap["timestamp"]) \
                or not stamp_window_ok_r12(
                    block["day_key"], snap["timestamp"]) \
                or not nested_levels_ok_r12(
                    value.get("migration"), entry) \
                or not nested_levels_ok_r12(
                    probe.get("ref"), entry):
            return False, "auction facts foreign/incoherent"
        return True, ""

    def __init__(self) -> None:
        self._processed = -1  # last TRIGGER bar scanned
        # Threaded by the runner per scan (see the module
        # docstring).  Defaults are the bare/research path:
        # formation on the family's only clock, no
        # formation frame, no snapshot.
        self._formation_tf = FORMATION_TF
        self._formation_frame = None
        self._situation = None
        # The trend family's momentum read (audit §1(d)/§2(d):
        # contradicting evidence) needs a trend PreparedFrame
        # on the formation frame — built once per formation
        # frame, lazily, only when a signal fires.
        self._trend_prep = None

    # -- threading (the set_h4_frame idiom) -------------------

    def set_formation(self, frame, tf) -> None:
        """The formation clock + its frame for the scan
        about to run (the scan's own frame is the trigger
        clock's)."""
        if type(tf) is str and tf in _av.TRIGGER_TF_DOWN \
                and frame_spacing_ok(frame, 60):
            self._formation_tf = tf
            self._formation_frame = frame
        else:
            # Respelled clock (round10): frame absent, never
            # silently read on the default clock.
            self._formation_frame = None
        # A new formation frame invalidates the cached trend
        # momentum read (it is a read ON that frame).
        self._trend_prep = None

    def set_situation(self, snapshot) -> None:
        """Thread the current MarketSituation snapshot (a
        dict in live/situation.py's schema, or None)."""
        self._situation = snapshot if type(snapshot) is dict \
            else None

    @property
    def _trigger_tf(self) -> str:
        return _av.TRIGGER_TF_DOWN[self._formation_tf]

    @property
    def _horizon(self) -> str:
        """SPEC §6.3: intraday, for every instance (the
        registry spec carries the same declaration; the
        family's sequences are day-bound by
        construction)."""
        return "intraday"

    # -- contradicting evidence (audit §1(d)/§2(d)/§3) ----------

    def _momentum_at(self, bar: int, direction: int) -> dict:
        """The trend family's sustained/decaying/absorbed read
        at formation bar ``bar`` in ``direction`` — the
        contradicting-evidence leg the audit asks for (the
        sibling reversion family already imports this read).
        Recorded as evidence, never a gate: no threshold is
        invented here, and the family's shadow book measures
        it before any gate is set from it.

        battery91: the read's direction rides as
        ``probe_direction``, never ``direction`` — on the
        rejection fade it is opposite the signal's own
        direction, and the emission facts-match read the
        nested ``direction`` as dissent and dropped every
        rejection signal as junk."""
        if direction not in (1, -1) \
                or isinstance(direction, bool) \
                or not isinstance(bar, (int, np.integer)) \
                or isinstance(bar, bool):
            return {"state": "decaying", "net_atr": None,
                    "efficiency": None, "probe_direction": 0}
        if self._formation_frame is None:
            return {"state": "decaying", "net_atr": None,
                    "efficiency": None,
                    "probe_direction": int(direction)}
        if self._trend_prep is None:
            self._trend_prep = _tm.PreparedFrame(
                self._formation_frame)
        mom = self._trend_prep.momentum_at(int(bar),
                                           int(direction)) or {}
        return {"state": mom.get("state", "decaying"),
                "net_atr": mom.get("net_atr"),
                "efficiency": mom.get("efficiency"),
                "probe_direction": int(direction)}

    def _value_anchor(self, state) -> dict | None:
        """The value area band (VAH/VAL) as the setup's
        re-entry anchor — the zone this family offers,
        stamped explicitly so the S1 shared anchor resolves
        it (precedence 1) and the shared hold can judge it."""
        if type(state) is not dict \
                or state.get("status") != "ok":
            return None
        top, bottom = _fin(state.get("vah")), _fin(state.get("val"))
        if top is None or bottom is None or bottom <= 0 \
                or top < bottom or top - bottom > bottom:
            return None
        return {"top": top,
                "bottom": bottom,
                "tf": self._formation_tf,
                "kind": "value_area"}

    # -- situation reads ---------------------------------------

    def _situation_id(self):
        snap = self._situation
        if type(snap) is dict:
            return _clean_id(snap.get("situation_id"))
        return None

    def _next_zone(self, entry: float, direction: int):
        """The nearest situation zone beyond ``entry`` in
        ``direction`` (its near edge) — the acceptance
        continuation's first target when the snapshot is
        threaded.  None when no snapshot / no zone lies
        beyond (the caller falls back to the measured
        projection and says so)."""
        snap = self._situation
        if type(snap) is not dict:
            return None
        location = snap.get("location")
        if type(location) is not dict:
            return None
        zones = location.get(
            "zones_above" if direction == 1 else "zones_below") \
            if type(direction) in (int, np.int64, np.int32) \
            and int(direction) in (1, -1) else None
        return _zone_near(entry, direction, zones)

    # -- arming (the runner's detection journal) --------------

    def pending_state(self, df) -> dict | None:
        """The family's live ARM as of the trigger frame's
        last closed bar: the auction sequence's phase
        (probing / accepted / rejected / invalidated)
        with its geometry and the developing-value read
        attached.  None when no sequence is live or
        resolved-and-standing.  Pure.

        Corroboration: the sequence stands on a MEASURED
        developing value area (status ok — a sequence
        cannot exist otherwise), and when a snapshot is
        threaded its location block must carry a value
        read for the same trading day; a snapshot that
        cannot see value does not corroborate an arm
        (the scans' no_setup records carry the unarmed
        reads).  With no snapshot threaded the frame read
        stands alone (the research path)."""
        if type(df) is not pd.DataFrame \
                or self._formation_frame is None \
                or len(df) < 2 \
                or not frame_spacing_ok(df, 15):
            return None
        m = len(df) - 1
        prep = _av.PreparedAuction(self._formation_frame)
        f_idx = _av.last_formation_bar(
            df, m, self._formation_frame,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if f_idx < 0:
            return None
        seq = _av.auction_sequence_at(prep, f_idx)
        if seq is None or seq["phase"] not in (
                _av.PHASE_PROBING, _av.PHASE_ACCEPTED,
                _av.PHASE_REJECTED, _av.PHASE_INVALIDATED):
            return None
        state = prep.value_at(f_idx)
        corroborated = state.get("status") == "ok"
        snap = self._situation
        if corroborated and isinstance(snap, dict):
            location = snap.get("location")
            snap_value = location.get("value") \
                if isinstance(location, dict) else None
            if not isinstance(snap_value, dict):
                snap_value = {}
            developing = snap_value.get("developing_state")
            if not isinstance(developing, dict):
                developing = {}
            if developing.get("day_key") not in (
                    None, state.get("day_key")) or not snap_value:
                corroborated = False
        return {
            "phase": seq["phase"],
            "formation_tf": self._formation_tf,
            "trigger_tf": self._trigger_tf,
            "direction": seq["direction"],
            "probe": {
                "probe_ts": seq["probe_ts"],
                "extreme_price": seq["extreme_price"],
                "ref": dict(seq["ref"])},
            "resolution_ts": seq["resolution_ts"],
            "death_ts": seq["death_ts"],
            "value": _value_block(state),
            "corroborated": corroborated,
            "situation_id": self._situation_id(),
            "identity": "|".join([
                seq["identity"], seq["phase"]]),
        }

    # -- detection -------------------------------------------

    def _detect_at(self, prep, df, m: int,
                   f_idx: int, arrays=None) -> GoldenSignal | None:
        raise NotImplementedError

    def _scan(self, df, start: int, end: int):
        """Yield (m, signal) for trigger bars start..end.
        One causal code path for live_signal and
        candidates: each trigger bar's read sees
        formation bars closed by that trigger bar's
        close, and trigger bars <= itself."""
        # Trigger arrays extracted once per scan (perf4):
        # each _detect_at used to re-extract the whole
        # trigger frame's columns through pandas per bar.
        arrays = _trigger_arrays(df)
        if self._formation_frame is None or arrays is None \
                or (len(df) >= 2
                    and not frame_spacing_ok(df, 15)):
            return
        prep = _av.PreparedAuction(self._formation_frame)
        for m in range(start, end + 1):
            f_idx = _av.last_formation_bar(
                df, m, self._formation_frame,
                formation_tf=self._formation_tf,
                trigger_tf=self._trigger_tf)
            if f_idx < 0:
                continue
            sig = self._detect_at(prep, df, m, f_idx, arrays)
            if sig is not None:
                yield m, sig

    def live_signal(self, states: list, t: int, df=None) -> list:
        if not isinstance(df, pd.DataFrame) \
                or not isinstance(t, (int, np.integer)) \
                or isinstance(t, bool) or t < 0 or t >= len(df):
            return []
        if t <= self._processed:
            return []  # replayed bar: never rewind (fvg_limit rule)
        out = [sig for _m, sig in
               self._scan(df, self._processed + 1, t)]
        self._processed = t
        return out

    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None) -> list[Candidate]:
        """The research path: ctx.df is the TRIGGER frame
        and the formation frame must be threaded via
        set_formation (the family is a two-clock detector;
        unthreaded, it honestly produces nothing).

        ``exit_mode`` selects the exit arm (Slice S5,
        audit §1(a)/§2/§3(a)):

        - "control" (default): ``simulate_signal_v2`` as
          today — the partial+trail exit.
        - "ladder": the S1 Nina ladder
          (``simulate_signal_v2`` with
          ``ExitConfig(nina_ladder=True)``) — the 1.50R
          floor on the actual fill (refuse when no
          structural target clears it) plus the named
          structural ladder (TP1/TP2 at the family's own
          targets, the runner on v2's trail).

        The default is ``default_exit_mode``; the A/B in
        tests/test_gs_auction.py compares the arms on the
        same window and the default follows its rule.
        The entry set is identical in both arms — only
        the exit differs (the ladder may refuse sub-floor
        setups and drop unresolved ones; it never invents
        a trade)."""
        df = getattr(ctx, "df", None)
        if not isinstance(df, pd.DataFrame) or len(df) < 30 \
                or self._formation_frame is None:
            return []
        mode = self.default_exit_mode if exit_mode is None \
            else exit_mode
        if type(mode) is not str or mode not in ("control", "ladder"):
            raise ValueError(
                f"unknown exit_mode {mode!r} (want 'control' "
                "or 'ladder')")
        exits = (ExitConfig(nina_ladder=True)
                 if mode == "ladder" else None)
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
        raw = state.get("processed", -1) \
            if isinstance(state, dict) else -1
        self._processed = raw if type(raw) is int \
            and -1 <= raw <= 10 ** 7 else -1

    # -- shared signal construction ---------------------------

    def _context(self, *, hypothesis, seq, state, terms,
                 extra) -> dict:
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
            # family's management clock is its formation
            # clock — the auction thesis is managed
            # against the value area it formed on (Pass
            # 6's own-clock rule).  Horizon is the
            # registry's intraday for every instance, so
            # no horizon key is carried (the 7b key exists
            # because that family's horizon VARIES per
            # instance; this one's cannot).
            "management_context_timeframe": formation_tf,
            "management_horizon": self._horizon,
            # Slice S5 (audit §1(e)/§2/§3(e)): the holding
            # horizon is a property of the setup — intraday
            # for every instance of this family — and the
            # expected hold is one validity window (16
            # management bars), the progress expectation the
            # hold policy judges against.
            "holding_horizon": self._horizon,
            "expected_hold_bars": EXPECTED_HOLD_BARS,
            "scenario_clocks": {
                "formation_tf": formation_tf,
                "refinement_tf": None,
                "trigger_tf": trigger_tf,
                "entry_tf": trigger_tf,
                "management_tf": formation_tf},
            "situation_id": self._situation_id(),
            "volume_basis": _dv.VOLUME_BASIS,
            "value": _value_block(state),
            "probe": {
                "probe_ts": seq["probe_ts"],
                "extreme_price": seq["extreme_price"],
                "ref": dict(seq["ref"]),
                "outside_closes": seq["outside_closes"]},
            "invalidation_terms": list(terms),
        }
        if type(extra) is dict and facts_clean_r12(extra):
            for key, value in extra.items():
                if key not in ctx:
                    ctx[key] = value
        return ctx

    def _signal(self, *, index, timestamp, direction, score,
                factors, entry_ref, entry_zone, invalidation,
                targets, atr, context) -> GoldenSignal | None:
        # A corrupt geometry never becomes a signal:
        # direction exactly +-1, every level finite.
        import copy as _copy
        import datetime as _dt
        if type(direction) not in (int, np.int64, np.int32) \
                or int(direction) not in (1, -1) \
                or type(index) is not int or index < 0 \
                or not isinstance(timestamp, (_dt.datetime,
                                              pd.Timestamp)) \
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
        direction = int(direction)
        levels = [_fin(entry_ref), _fin(invalidation),
                  _fin(atr), _fin(score),
                  _fin(entry_zone[0]), _fin(entry_zone[1])]
        targets = [_fin(t) for t in targets]
        if any(v is None for v in levels) or not targets \
                or any(t is None for t in targets):
            return None
        entry_f, inv_f, atr_f, score_f = levels[:4]
        zlo, zhi = levels[4], levels[5]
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
                       for t in targets):
            return None
        # Targets ride nearest-first, strictly ordered — the
        # universal signal contract (Setup, declare_ladder and
        # assess_r_floor all sort; the live band refuses
        # unordered targets as corruption).  Acceptance named
        # the situation zone first even when a measured
        # projection sat nearer, so every zone-threaded
        # acceptance signal died at the band (battery45 C).
        # Sorting preserves every level; exact duplicates are
        # one level stated twice.
        targets = sorted(set(targets),
                         key=lambda t: (t - float(entry_ref))
                         * direction)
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


class AuctionValueAcceptancePlaybook(_AuctionValueBase):
    name = "auction_value_acceptance"
    # Slice S5 verdict (OANDA H1/M15, 2024-10-01 ->
    # 2026-10-12, halves by signal bar): STAYS LIVE on
    # the ladder, adopted by the pre-registered rule
    # (H2 R -0.70 vs -18.69, H2 PF 0.98 vs 0.74, full
    # R +5.25 vs -19.55).  PF is reported as measured
    # data, not enforced as a bar (owner correction
    # 2026-12-11: the demotion rule is gone — no
    # playbook is turned off for failing a bar).  What
    # is NOT known: what makes this playbook
    # profitable.  The dip gate and the momentum gate
    # were both tried and measured (dip: ladder+no-dip
    # H1 PF 1.38 / H2 PF 1.23; momentum: PF 0.81) but
    # neither ships — both rules came from the lane's
    # own view of trading, not from a Paul/Nina
    # record.  The fix for the remaining gap (ladder
    # H2 PF 0.98) must come from real trader evidence
    # (Paul's value-area reads, Nina's calls), not
    # from my head.  The 1.50R floor and the 0.5/0.25/
    # 0.25 banking are the audit's conservative-
    # fallbacks (hot-scalp standard / desk's own
    # ladder, NOT Paul/Nina) — provisional, kept as
    # the S1 shared mechanism and justified here by
    # the A/B measurement, not by a trader record.
    default_exit_mode = "ladder"
    description = (
        "Auction value acceptance: price probes beyond "
        "the developing value area and is ACCEPTED — at "
        "least two closes hold outside the probed value "
        "while developing value migrates toward the probe "
        "(the auction re-pricing).  Entry on the M15 "
        "retest that holds outside the probed edge; stop "
        "beyond the probed edge; target the next zone "
        "beyond, then the value-height projection."
    )
    context_description = (
        "Developing value from the shared extension "
        "(live/developing_value.py — the situation's own "
        "value layer, tick-volume basis, named): a probe "
        "is a close beyond the pre-probe VAH/VAL after a "
        "close inside it; acceptance is >= 2 closes "
        "holding beyond the probed edge with the POC or "
        "the probed edge migrated toward the probe beyond "
        "the migration dead-band.  The retest: an M15 bar "
        "that comes back within tolerance of the probed "
        "edge and closes outside it, before any M15 close "
        "back inside and while the accepted sequence is "
        "still the day's latest.  A formation close back "
        "inside with the POC no longer migrating "
        "invalidates the sequence."
    )

    def _detect_at(self, prep, df, m, f_idx, arrays=None):
        seq = _av.auction_sequence_at(prep, f_idx)
        if seq is None or seq["phase"] != _av.PHASE_ACCEPTED:
            return None
        d = int(seq["direction"])
        acc_bar = seq["resolution_bar"]
        if acc_bar is None:
            return None
        # The retest window opens at the first trigger
        # bar after the acceptance close.
        m0 = _av.first_bar_after(
            self._formation_frame, acc_bar, df,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if m < m0 or m - m0 > _av.RETEST_MAX_TRIGGER_BARS:
            return None
        edge = float(seq["accept_edge"])
        atr_f = prep.atr(acc_bar)
        if not atr_f:
            return None
        tol = _av.RETEST_TOL_ATR * atr_f
        if arrays is None:
            arrays = _trigger_arrays(df)
        if arrays is None:
            return None
        opens, highs, lows, closes = arrays
        # A corrupt trigger bar inside the retest window
        # voids the read: whether it closed back inside
        # is unknowable, and unknown is not a hold.
        if any(not _bar_ok(opens[k], highs[k], lows[k],
                           closes[k])
               for k in range(m0, m + 1)):
            return None

        def _touched(k: int) -> bool:
            # The bar's range came back to the probed
            # edge (within tolerance): from above for a
            # long acceptance (the low reaches down to
            # the edge), from below for a short.
            return lows[k] <= edge + tol if d > 0 \
                else highs[k] >= edge - tol

        # Any trigger close back inside the probed edge
        # before this bar voids the retest (the hold
        # failed before it formed); the FIRST touch-and-
        # hold bar is the entry — later bars are the
        # trade running, not new entries.
        for k in range(m0, m):
            if (closes[k] - edge) * d < 0:
                return None
            if _touched(k) and (closes[k] - edge) * d > 0:
                return None  # an earlier bar already held
        if not _touched(m) or (closes[m] - edge) * d <= 0:
            return None
        entry = float(closes[m])
        stop = edge - d * _av.STOP_BUFFER_ATR * atr_f
        zone = self._next_zone(entry, d)
        poc = float(seq["accept_poc"])
        height = abs(edge - poc)
        # Targets are LEVELS beyond the entry: a measured
        # projection the retest fill has already passed
        # is consumed, not a target — if every projection
        # is behind the entry the move is spent and there
        # is no signal (an honest abstention, not a stale
        # target list).
        # Slice S5 (audit §1(b)): the signal names the whole
        # ladder — the first level (zone or 1x height), the
        # second (2x height or next zone), and the runner
        # (the 3x height projection the code already computes
        # but used to discard).  The shared declare_ladder
        # names TP1/TP2/runner from these levels with its
        # 1.0R step rule; the harness ladder arm re-declares
        # the same way, so research, management and order
        # all bank the same levels.
        projections = [edge + d * k * height
                       for k in (1.0, 2.0, 3.0)]
        # battery91: a projection a hair past the entry
        # (0.07 on a 2003 entry) is degenerate geometry —
        # the emission band's epsilon floor (entry*5e-5)
        # dropped the WHOLE signal as junk instead of the
        # one untradeable rung.  Drop sub-epsilon rungs at
        # the producer, keep every real level.
        projections = [t for t in projections
                       if (t - entry) * d > entry * 5e-5]
        if zone is not None:
            targets = [zone] + projections
            target_source = "situation_zone"
        else:
            targets = projections
            target_source = "measured_projection"
        if not targets:
            return None
        score = 64.0 + (4.0 if _av.body_dominated(
            float(opens[m]), float(highs[m]),
            float(lows[m]), entry, d) else 0.0)
        terms = [
            f"{self._formation_tf} close back inside the "
            f"probed edge {edge:.2f} with the POC no "
            "longer migrating toward the probe — the "
            "re-pricing did not hold (thesis exit, "
            "Pass 6 plan)",
            f"{self._trigger_tf} close back inside "
            f"{edge:.2f} before the retest voids the "
            "entry read",
        ]
        state = prep.value_at(acc_bar)
        # Slice S5 (audit §1(a)/(b)/(c)): the R-floor
        # assessment on the entry reference rides the signal
        # (the harness re-measures it on the actual fill at
        # order time); the ladder is named; the re-entry zone
        # is the value area band, stamped explicitly so the
        # S1 shared anchor resolves it (precedence 1).
        ladder = declare_ladder(entry=entry, stop=stop,
                                direction=d, targets=targets)
        # Slice S5 (audit §1(d)): contradicting evidence —
        # the H1 momentum state at the acceptance bar, and
        # whether the retest bar dipped back inside value
        # intrabar (its range crossed the probed edge while
        # its close held outside it).  Evidence ONLY, never
        # a gate: the audit prescribes "record as evidence
        # first, gate only after the family's shadow book
        # measures it", and the shadow book has not measured
        # it.  (Owner correction 2026-12-11: a dip gate was
        # tried in this lane and measured on the A/B window
        # — ladder+no-dip H1 PF 1.38 / H2 PF 1.23 — but it
        # is NOT enforced: the rule came from the lane's
        # own view of trading, not from a Paul/Nina record,
        # and filling the gap with my own judgment only
        # makes the system worse.  The measurement stays
        # in the lane record; the gate does not ship.)
        dipped_inside = (lows[m] < edge if d > 0
                         else highs[m] > edge)
        context = self._context(
            hypothesis="value_acceptance", seq=seq,
            state=state, terms=terms,
            extra={
                "acceptance": {
                    "bar_ts": seq["resolution_ts"],
                    "edge": edge,
                    "poc_at_acceptance": poc,
                    "outside_closes": seq["outside_closes"]},
                "retest": {
                    "bar_ts": _ts(df, m),
                    "edge": edge,
                    "tolerance": tol},
                "target_source": target_source,
                "r_floor": assess_r_floor(
                    entry_fill=entry, stop=stop, direction=d,
                    targets=targets, spread=0.0),
                "ladder": ladder.journal(),
                "runner_rule": (
                    "the runner rides while the acceptance "
                    "thesis holds: the formation still closes "
                    "outside the probed edge with the POC "
                    "migrating toward the probe — an H1 close "
                    "back inside with the POC no longer "
                    "migrating ends it"),
                "reentry_anchor": self._value_anchor(state),
                "contradicting": {
                    "momentum": self._momentum_at(acc_bar, d),
                    "retest_dipped_inside_intrabar":
                        bool(dipped_inside)},
                "setup_expiry": {
                    "condition": (
                        f"a {self._formation_tf} close back "
                        f"inside the probed edge {edge:.2f} "
                        "with the POC no longer migrating "
                        "voids it earlier"),
                    "void_level": edge,
                    "void_side": "long" if d > 0 else "short",
                }})
        return self._signal(
            index=m, timestamp=df.index[m], direction=d,
            score=score,
            factors=["auction_value_acceptance",
                     "probe_accepted", "value_migrated",
                     "retest_held_outside"],
            entry_ref=entry,
            entry_zone=(min(edge, entry), max(edge, entry)),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


class AuctionValueRejectionPlaybook(_AuctionValueBase):
    name = "auction_value_rejection"
    # Slice S5 verdict (OANDA H1/M15, 2024-10-01 ->
    # 2026-10-12, halves by signal bar): STAYS LIVE on
    # control — the ladder is NOT adopted (the full
    # window regresses, R -15.36 vs -6.14) and the
    # playbook is NOT demoted.  Owner correction
    # 2026-12-11: the demotion rule is gone — no
    # playbook is turned off for failing a bar; a
    # failing playbook is fixed, and the fix comes
    # from real trader evidence, not from my head.
    # Measured (reported, not a bar): control H1 PF
    # 0.92 / H2 PF 0.93; ladder H1 PF 0.25 / H2 PF
    # 1.12.  Re-scopes tried and measured (none
    # ships): ladder+momentum-not-sustained (H1 PF
    # 0.55), ladder+extreme-not-retested (H1 PF 0.27),
    # control+momentum-not-sustained (H2 PF 0.87),
    # control+extreme-not-retested (PF 0.91 both).
    # What is NOT known: what makes this rotation
    # profitable.  The 80% rule (audit §2(d)) is still
    # unmeasured, and the fix path needs Paul/Nina
    # evidence on the probe itself — I do not have it,
    # and I do not invent it.
    description = (
        "Auction value rejection (the failed auction): a "
        "probe beyond the developing value area is "
        "REJECTED — a close back inside the probed value "
        "before acceptance forms.  Entry at the first "
        "M15 close after the rejection close, while price "
        "is still inside value; rotation targets the POC, "
        "then the opposite edge; stop beyond the probe's "
        "extreme."
    )
    context_description = (
        "The probe and its reference value are the "
        "acceptance hypothesis's own reads (one sequence "
        "machine, two resolutions — the pair cannot "
        "double-fire: acceptance needs two outside closes "
        "plus migration, rejection is the first close "
        "back inside before that).  A formation close "
        "beyond the probe extreme after rejection means "
        "the auction re-accepted the probe's ground — "
        "the rotation thesis is invalidated.  The "
        "rotation-completion rate is a stated hypothesis "
        "for this family's shadow book to validate, "
        "never an assumption in the detector."
    )

    def _detect_at(self, prep, df, m, f_idx, arrays=None):
        seq = _av.auction_sequence_at(prep, f_idx)
        if seq is None or seq["phase"] != _av.PHASE_REJECTED:
            return None
        d = int(seq["direction"])
        rej_bar = seq["resolution_bar"]
        if rej_bar is None:
            return None
        # Entry is read at the FIRST trigger close after
        # the rejection formation close (the trend
        # family's acceleration arrangement: the formation
        # close is the fact, the first trigger close
        # after it is the entry read) — and only while
        # price is still inside the rejection bar's value
        # (rotation ground; a first read already beyond
        # the POC has missed the rotation's premise).
        m0 = _av.first_bar_after(
            self._formation_frame, rej_bar, df,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if m != m0:
            return None
        state = prep.value_at(rej_bar)
        if state.get("status") != "ok":
            return None
        if arrays is None:
            arrays = _trigger_arrays(df)
        if arrays is None or not _bar_ok(
                arrays[0][m], arrays[1][m], arrays[2][m],
                arrays[3][m]):
            return None
        entry = float(arrays[3][m])
        if not (state["val"] <= entry <= state["vah"]):
            return None
        atr_f = prep.atr(rej_bar)
        if not atr_f:
            return None
        extreme = float(seq["extreme_price"])
        stop = extreme + d * _av.STOP_BUFFER_ATR * atr_f
        # Rotation: against the probe's direction — POC
        # first, then the opposite edge of the probed
        # value.
        # Slice S5 (audit §2(a) — fix first, it is a
        # correctness gap, not a tuning choice): the
        # reversion family's _targets filter verbatim — keep
        # only levels strictly beyond the entry in the fade
        # direction; a target the entry has already passed
        # is consumed, not a target.  When POC itself is
        # behind the entry the rotation already ran without
        # us and there is no signal.
        poc = float(state["poc"])
        far_edge = float(seq["ref"]["val"] if d > 0
                         else seq["ref"]["vah"])
        targets = [t for t in (poc, far_edge)
                   if (t - entry) * -d > 0]
        if poc not in targets:
            return None
        # Slice S5 (audit §2(c)): the runner is the next
        # situation zone beyond the opposite edge in the
        # fade direction when the snapshot threads one —
        # else no structural runner, stated in the ladder
        # declaration's sources.
        runner_zone = self._next_zone(far_edge, -d)
        if runner_zone is not None:
            targets = targets + [runner_zone]
        score = 63.0 + (4.0 if _av.body_dominated(
            float(arrays[0][m]), float(arrays[1][m]),
            float(arrays[2][m]), entry, -d) else 0.0)
        terms = [
            f"{self._formation_tf} close beyond the "
            f"probe extreme {extreme:.2f} — the auction "
            "re-accepted the probe's ground; the rotation "
            "thesis is dead (thesis exit, Pass 6 plan)",
        ]
        # Slice S5 (audit §2(b)/(c)): the R-floor assessment
        # on the entry reference rides the signal; the ladder
        # is named (TP1 = POC, TP2 = opposite edge, runner =
        # the next zone beyond it when threaded); the re-entry
        # zone is the value area band, stamped explicitly.
        ladder = declare_ladder(entry=entry, stop=stop,
                                direction=-d, targets=targets)
        # Slice S5 (audit §2(d)): contradicting evidence —
        # the momentum state at the rejection bar in the
        # PROBE direction (sustained probe momentum
        # contradicts the fade), and whether the probe
        # extreme was re-tested intrabar (the entry bar's
        # range reached the extreme).  Evidence first, gate
        # only after measurement.
        highs, lows = arrays[1], arrays[2]
        extreme_retested = (highs[m] >= extreme if d > 0
                            else lows[m] <= extreme)
        context = self._context(
            hypothesis="value_rejection_rotation", seq=seq,
            state=state, terms=terms,
            extra={
                "rejection": {
                    "bar_ts": seq["resolution_ts"],
                    "extreme_price": extreme,
                    "poc_at_rejection": poc},
                "rotation": {
                    "first_target": "poc",
                    "second_target": "opposite_edge",
                    "runner_zone": runner_zone,
                    "completion_rate": "stated hypothesis "
                                       "— validated by "
                                       "this family's "
                                       "shadow book, "
                                       "never assumed"},
                "r_floor": assess_r_floor(
                    entry_fill=entry, stop=stop, direction=-d,
                    targets=targets, spread=0.0),
                "ladder": ladder.journal(),
                "runner_rule": (
                    "the runner rides while the rotation "
                    "thesis holds — an H1 close beyond the "
                    "probe extreme ends it (the auction "
                    "re-accepted the probe's ground)"),
                "reentry_anchor": self._value_anchor(state),
                "contradicting": {
                    "momentum": self._momentum_at(rej_bar, d),
                    "probe_extreme_retested_intrabar":
                        bool(extreme_retested)},
                "setup_expiry": {
                    "condition": (
                        f"a {self._formation_tf} close beyond "
                        f"the probe extreme {extreme:.2f} "
                        "voids it earlier"),
                    "void_level": extreme,
                    "void_side": "long" if d > 0 else "short",
                }})
        return self._signal(
            index=m, timestamp=df.index[m], direction=-d,
            score=score,
            factors=["auction_value_rejection",
                     "failed_auction", "probe_rejected",
                     "rotation_to_value"],
            entry_ref=entry,
            entry_zone=(min(entry, poc), max(entry, poc)),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


class AuctionLVNTraversalPlaybook(_AuctionValueBase):
    name = "auction_lvn_traversal"
    # Slice S5 verdict (OANDA H1/M15, 2024-10-01 ->
    # 2026-10-12, halves by signal bar): STAYS LIVE on
    # the ladder, adopted by the pre-registered rule
    # (H2 R +7.27 vs -8.46, H2 PF 1.22 vs 0.90, full
    # R -17.66 vs -36.12), and NOT demoted.  Owner
    # correction 2026-12-11: the demotion rule is gone
    # — no playbook is turned off for failing a bar;
    # a failing playbook is fixed, and the fix comes
    # from real trader evidence, not from my head.
    # Measured (reported, not a bar): control H1 PF
    # 0.69 / H2 PF 0.90; ladder H1 PF 0.30 / H2 PF
    # 1.22.  Re-scopes tried and measured (none ships):
    # ladder+momentum-sustained (n=2 total — the read
    # almost never fires for traversals), ladder+frac
    # <0.5 (H1 PF 0.27), control+momentum-sustained
    # (PF 0.55), control+frac<0.5 (PF 0.67).  What is
    # NOT known: what makes this traversal profitable.
    # The fix path needs Paul/Nina evidence plus the
    # family's measured traversal-duration distribution
    # (the 8-M15-bar fast expiry is the audit's
    # conservative-fallback — provisional, declared
    # only, never enforced — to be replaced by that
    # measurement).  I do not have the trader evidence,
    # and I do not invent it.
    default_exit_mode = "ladder"
    description = (
        "Auction LVN traversal: price enters a low-volume "
        "node between two high-volume shelves (the "
        "developing profile's thin air) → fast traversal "
        "to the far shelf.  Entry on the M15 close that "
        "crosses into the node; stop beyond the near "
        "shelf (tight invalidation at the near node); "
        "target the far shelf."
    )
    context_description = (
        "Nodes are the developing profile's own (local "
        "extrema of the tick-volume histogram, plateau-"
        "merged): an LVN is a local-minimum bin at or "
        "below the stated share of the POC bin, flanked "
        "by HVN shelves on both sides.  The crossing is "
        "an M15 close entering the node's span from "
        "outside it, read against the formation value "
        "state at the last closed H1 bar — a close that "
        "jumps the whole span is the traversal already "
        "done and is never chased."
    )

    def _detect_at(self, prep, df, m, f_idx, arrays=None):
        if m < 1:
            return None
        if arrays is None:
            arrays = _trigger_arrays(df)
        if arrays is None or not _bar_ok(
                arrays[0][m - 1], arrays[1][m - 1],
                arrays[2][m - 1], arrays[3][m - 1]) \
                or not _bar_ok(arrays[0][m], arrays[1][m],
                               arrays[2][m], arrays[3][m]):
            return None
        prev_close = float(arrays[3][m - 1])
        cross = _av.lvn_crossing_at(
            prep, f_idx, prev_close,
            float(arrays[3][m]))
        if cross is None:
            return None
        # One traversal per contiguous visit to the thin
        # region: adjacent LVN bins between the same two
        # shelves are ONE thin region split by binning,
        # so a descent that crosses two of them in
        # consecutive bars is one event, not two entries.
        # The previous close must have been OUTSIDE every
        # LVN span (in a shelf / thick region, or outside
        # value entirely) for this crossing to be a new
        # traversal.
        for other in cross["value"].get("lvns") or []:
            if not isinstance(other, dict) \
                    or other is cross["lvn"]:
                continue
            o_low, o_high = _fin(other.get("low")), \
                _fin(other.get("high"))
            if o_low is not None and o_high is not None \
                    and o_low <= prev_close <= o_high:
                return None
        d = int(cross["direction"])
        lvn = cross["lvn"]
        atr_f = prep.atr(f_idx)
        if not atr_f:
            return None
        entry = float(arrays[3][m])
        near = _fin(lvn.get("below_hvn") if d > 0
                    else lvn.get("above_hvn"))
        far = _fin(lvn.get("above_hvn") if d > 0
                   else lvn.get("below_hvn"))
        if near is None or far is None \
                or _fin(lvn.get("low")) is None \
                or _fin(lvn.get("high")) is None:
            return None
        stop = near - d * _av.STOP_BUFFER_ATR * atr_f
        # Slice S5 (audit §3(b)): TP1 = far shelf; TP2 = the
        # next HVN shelf beyond the far shelf when the
        # developing profile carries one; the runner is the
        # next situation zone beyond TP2 when threaded.  When
        # no further shelf/zone exists the signal carries TP1
        # only and says so — no invented level.
        state = cross["value"]
        hvns = [v for v in (_fin(x) for x in
                (state.get("hvns") or [])
                if not isinstance(state.get("hvns"), str))
                if v is not None] \
            if isinstance(state.get("hvns"), (list, tuple)) \
            else []
        beyond = [v for v in hvns if (v - far) * d > 0]
        next_hvn = min(beyond, key=lambda v: (v - far) * d) \
            if beyond else None
        tp2_level = next_hvn if next_hvn is not None else far
        runner_zone = self._next_zone(tp2_level, d)
        targets = [far]
        if next_hvn is not None:
            targets.append(next_hvn)
        if runner_zone is not None:
            targets.append(runner_zone)
        score = 62.0 + (4.0 if _av.body_dominated(
            float(arrays[0][m]), float(arrays[1][m]),
            float(arrays[2][m]), entry, d) else 0.0)
        terms = [
            f"{self._trigger_tf} close back beyond the "
            f"near shelf {near:.2f} — the node rejected "
            "the traversal at its near node (thesis "
            "exit, Pass 6 plan)",
        ]
        # Slice S5 (audit §3(a)/(b)/(d)): the R-floor
        # assessment on the entry reference rides the signal;
        # the ladder is named (TP1 = far shelf, TP2 = next
        # shelf, runner = next zone — R rungs where no
        # structural level exists, stated in the
        # declaration's sources); the shelf-strength evidence
        # rides the context; the re-entry zone is the value
        # area band, stamped explicitly.
        ladder = declare_ladder(entry=entry, stop=stop,
                                direction=d, targets=targets)
        near_share = _fin(lvn.get("below_hvn_share") if d > 0
                          else lvn.get("above_hvn_share"))
        far_share = _fin(lvn.get("above_hvn_share") if d > 0
                         else lvn.get("below_hvn_share"))
        if near_share is None or far_share is None:
            return None
        # How far into the node the entry close already sits
        # (0 = at the near edge, 1 = at the far edge): the
        # traversal is partly consumed at the fill when this
        # is high — evidence, never a gate.
        span = float(lvn["high"] - lvn["low"])
        if span > 0:
            frac = ((entry - lvn["low"]) / span if d > 0
                    else (lvn["high"] - entry) / span)
        else:
            frac = 0.0
        from ..finite import clamp_finite
        frac = clamp_finite(frac, 0.0, 1.0, 0.0)
        context = self._context(
            hypothesis="lvn_traversal",
            seq={"probe_ts": _ts(df, m), "extreme_price":
                 entry, "ref": {
                     "poc": state["poc"], "vah": state["vah"],
                     "val": state["val"],
                     "day_key": state.get("day_key"),
                     "bars": state.get("bars")},
                 "outside_closes": 0},
            state=state, terms=terms,
            extra={
                "lvn": {"price": lvn["price"],
                        "low": lvn["low"],
                        "high": lvn["high"],
                        "near_hvn": near,
                        "far_hvn": far,
                        "next_hvn": next_hvn,
                        "runner_zone": runner_zone},
                "shelf_strength": {
                    "near_hvn": near,
                    "far_hvn": far,
                    "near_share": near_share,
                    "far_share": far_share,
                    "basis": "fraction of POC-bin volume"},
                "r_floor": assess_r_floor(
                    entry_fill=entry, stop=stop, direction=d,
                    targets=targets, spread=0.0),
                "ladder": ladder.journal(),
                "runner_rule": (
                    "the runner rides while the traversal "
                    "thesis holds — an M15 close back beyond "
                    "the near shelf ends it (the node rejected "
                    "the traversal)"),
                "reentry_anchor": self._value_anchor(state),
                "contradicting": {
                    "momentum": self._momentum_at(f_idx, d),
                    "close_into_node_frac": frac},
                "setup_expiry": {
                    "condition": (
                        "the traversal thesis is fast — stale "
                        "if the far shelf is not reached within "
                        f"{LVN_FAST_EXPIRY_BARS} M15 bars "
                        "(2 hours) after entry; "
                        "conservative-fallback — provisional, "
                        "declared only and never enforced, to "
                        "be replaced by the family's measured "
                        "traversal-duration distribution"),
                    "max_trigger_bars": LVN_FAST_EXPIRY_BARS,
                }})
        return self._signal(
            index=m, timestamp=df.index[m], direction=d,
            score=score,
            factors=["auction_lvn_traversal",
                     "thin_value_node", "shelf_to_shelf"],
            entry_ref=entry,
            entry_zone=(lvn["low"], lvn["high"]),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


AUCTION_PLAYBOOKS = (
    AuctionValueAcceptancePlaybook,
    AuctionValueRejectionPlaybook,
    AuctionLVNTraversalPlaybook,
)
