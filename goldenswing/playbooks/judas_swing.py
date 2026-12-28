"""JudasSwingPlaybook — London-open Judas swing: Asia-edge sweep that
fails, then the real move (ICT).

Definition (precise, causal, no repainting):

Bearish Judas (bullish is the exact mirror):
  1. ASIA RANGE — the high/low of the Asia session block, FROZEN at
     the first London bar (session_of from
     reader/session_timeframes.py — the DST-aware session clock, no
     invented clock).  The Asia block is the level the Judas hunts.
  2. SWEEP (MANIPULATION) — during the London session, a bar wicks
     beyond the Asia high by >= 0.10 ATR but CLOSES back inside
     (close < Asia high): the London open fakes a breakout and fails.
     A bar that sweeps BOTH Asia edges is an expansion bar, not a
     Judas.  A close beyond the sweep extreme (wick) voids.
  3. TRIGGER — within 5 bars after the sweep, a bar closes inside
     AND below the sweep bar's close (the fade begins).
  4. CONFIRMATION (DISPLACEMENT) — within 10 bars after the sweep,
     price trades through the sweep bar's OPPOSITE extreme (low <
     sweep-bar low): the real move begins.  A close beyond the
     sweep extreme at any point voids the setup (the break was real).
  5. ENTRY — armed for 12 bars after confirmation: the first bar
     whose range touches the swept Asia level (high >= Asia high)
     AND whose close HOLDS the fade side (close <= Asia high — the
     killzone_open retest rule: a retracement that closes through
     the level is not a rejection) enters at the Asia level on that
     bar's close.  A touch that closes through stays armed (waits
     for a later holding retest or expiry).  Levels are frozen at
     confirmation (entry / stop / invalidation / target / ATR),
     never recomputed.
  6. STOP = sweep extreme (wick) +/- 0.25 ATR buffer.
     INVALIDATION = a close back beyond the sweep extreme.
     Target = 1.5R fixed (shared exit discipline, playbooks/common.py).

One trade per sweep.  State is one dataclass per sweep, keyed by
sweep bar index, serializable for warm resume.

Why this is not killzone_open: killzone_open trades a REAL break of
the pre-range (close beyond with displacement) + retest.  Judas
trades the FAILED break: the sweep closes back inside, displaces the
other way, and retests the swept level from the other side.  Same
Asia level, opposite premise — the two setups never fire on the same
break.

Why this is not turtle_soup: same fade mechanics, different level
source.  Turtle Soup sweeps a 20-bar extreme in any session and
enters at the rejection-leg FVG; Judas sweeps the Asia edge in the
London session and enters at the swept Asia level itself.  The Asia
edge is the session liquidity pool; the FVG is a 3-bar imbalance —
different levels, different clocks.

Exits: shared discipline (common.py) — stop = invalidation +/- 0.25
ATR, target 1.5R, invalidation exit at close, 48-bar max hold.

ROSTER Wave-1 Group A (audit §7): the fixed 1.5R target is A/B'd
against the Nina ladder (TP1 first opposing pool/structure >= the
1.50R floor, TP2 next structure, TP3 open runner, 50/25/25 — the S1
shared mechanism in ``killzone_open.py``, itself on
``live.shared_mechanisms.declare_ladder``; no second ladder system).
The 1.50R floor is the conservative fallback from hot scalp, NOT a
Paul/Nina number — no record settles one.  The ladder is declared
at the entry bar from swings confirmed by then; the sweep ->
trigger -> displacement -> holding-retest chain and the frozen
levels (entry / stop / invalidation / 1.5R target / ATR) are
byte-identical — the holding filter is load-bearing (PF 1.93 vs
0.99 without it).  The absorption read (Paul §7: volume +
displacement against the swept Asia level on the retest bar) rides
the setup as scored evidence only — never a gate.  See
``tests/test_gs_roster_killzone_judas.py`` for the A/B and the
adoption rule.

VALIDATION (scripts/validate_new_playbooks.py, OANDA XAUUSD H1
2024-10 -> 2026-10, 11987 bars): 98 trades, 65% win, total R +46.2,
PF 1.93, avg +0.47R, maxDD -6.5R, positive in BOTH halves (+20.6 /
+25.6).  PASSES the iron rule cleanly — the holding-retest filter
is load-bearing: without it (any touch enters) the same structure
is breakeven (PF 0.99).  Executes.

ROSTER Wave-1 Group A A/B (tests/test_gs_roster_killzone_judas.py,
same window, halves split at bar 5993): fixed-1.5R control 98
trades +46.2R PF 1.93 (H1 +20.6 / H2 +25.6); Nina ladder 95 trades
+50.5R PF 1.71 (H1 +27.8 / H2 +22.8 PF 1.65).  Full-window R is
+4.3R better but PF is worse, and OOS (H2) REGRESSES on both total
R (-2.8R) and PF (-0.49) — so the pre-registered adoption rule
(OOS must improve on R AND PF) REJECTS the ladder.
DEFAULT_EXIT_MODE stays "control": the fixed 1.5R exit stands; the
ladder arm remains available (exit_mode="ladder") for a future
re-test.  TP1 sits at median 2.65R (p75 3.64R, 36% >= 3R, 0% at
the 1.50R floor) — the 1-2-bar burst (median hold 1 bar, 85% of
MFE reached by bar 1) evaporates before the distant pool pays.
Holding horizon (control arm): median hold 1 bar, p90 4, max 25;
99% of MFE reached by bar 12; 48-bar max hold KEPT (a shorter
hold is a follow-up A/B, not this lane's change).  Absorption on
the window: 75 absorbed / 18 partial / 2 none (scored evidence
only; calibration out of scope).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import FrameAtr
from ..reader.session_timeframes import session_of
from .base import Candidate, EngineContext, Playbook
from .common import STOP_BUFFER_ATR, TARGET_R, simulate_exit_stamped
from .killzone_open import (
    MAX_BAR_GAP_SECONDS,
    LadderDeclaration,
    _bar_sound,
    _clock_ok,
    _fin,
    _stamp_epoch,
    absorption_read,
    declare_nina_ladder,
    nested_facts_ok,
    simulate_ladder_exit,
    structural_levels_ahead,
)
from .live_band import frame_spacing_ok
from .signal_sanity import (
    append_unique_setup,
    bar_index,
    context_of,
    direction_of,
    facts_keys_ok,
    facts_match_signal,
    fin,
    fin_pos,
    geometry_facts_ok,
    instrument_ok,
    signal_sane,
    snapshot_signal,
)
from .sweep_reversal import facts_bound_r12, facts_clean_r12, strict_band_ok

#: Validated instruments (XAUUSD H1, like the other sleeves).
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")
#: Base score is a documented placeholder, NOT a measured score — the
#: sleeve is validated by R totals, not by scoring (fvg_limit rule).
SLEEVE_BASE_SCORE = 60.0
#: A sweep must wick beyond the Asia edge by this x ATR (dust wicks
#: are not manipulation — same margin as live/manipulation.py).
SWEEP_MARGIN_ATR = 0.10
#: Trigger window after the sweep bar (bars).
TRIGGER_BARS = 5
#: Confirmation window after the sweep bar (bars).
CONFIRM_BARS = 10
#: Armed window after the confirmation bar (bars): price must
#: retest the swept Asia level within this, or the setup expires.
ARMED_BARS = 12
#: Default exit arm for candidates(): "control" (fixed 1.5R, the
#: validated exit) or "ladder" (Nina ladder).  Set by the Wave-1
#: Group A A/B in tests/test_gs_roster_killzone_judas.py — the
#: ladder is adopted only on OOS improvement (see the test's
#: pre-registered rule); until then the control stays the default.
#: Independent of killzone_open's default: each playbook's A/B
#: decides its own arm.
DEFAULT_EXIT_MODE = "control"


@dataclass
class SweepRecord:
    """One armed Judas sweep.  Levels frozen at confirmation, never
    recomputed.  JSON-safe (floats / ints / strs / None)."""

    sweep_idx: int
    direction: int          # -1 fades an Asia-high sweep (short)
    phase: str              # "swept" | "triggered" | "armed"
    sweep_level: float      # the Asia edge that was swept
    sweep_high: float       # sweep bar OHLC (frozen)
    sweep_low: float
    sweep_close: float
    sweep_open: float
    sweep_extreme: float    # sweep bar's wick extreme (high for short)
    opp_extreme: float      # sweep bar's opposite extreme (low for short)
    trigger_level: float    # = sweep_close: trigger closes beyond it
    sweep_session: str      # session of the sweep bar ("london")
    trigger_idx: int | None = None
    confirm_idx: int | None = None
    entry: float | None = None        # frozen: swept Asia level
    stop: float | None = None         # frozen: sweep extreme +/- buffer
    invalidation: float | None = None  # frozen: sweep extreme
    target: float | None = None       # frozen: 1.5R
    atr: float | None = None          # frozen: confirmation-bar ATR
    expiry_bar: int = 0               # current phase deadline

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SweepRecord":
        if type(d) is not dict or not set(d) <= set(
                cls.__dataclass_fields__) or not facts_keys_ok(
                d, tuple(cls.__dataclass_fields__)) \
                or not facts_clean_r12(d):
            raise TypeError("sweep record is not plain facts")
        rec = cls(**{k: v for k, v in d.items()
                     if k in cls.__dataclass_fields__})
        if direction_of(rec.direction) == 0 \
                or rec.phase not in ("swept", "triggered", "armed") \
                or rec.sweep_session != "london" \
                or bar_index(rec.sweep_idx) is None \
                or bar_index(rec.expiry_bar) is None:
            raise ValueError("degenerate sweep record")
        rec.direction = direction_of(rec.direction)
        for f in ("trigger_idx", "confirm_idx"):
            v = getattr(rec, f)
            if v is not None and bar_index(v) is None:
                raise ValueError("degenerate sweep record")
        for f in ("sweep_level", "sweep_high", "sweep_low",
                  "sweep_close", "sweep_open", "sweep_extreme",
                  "opp_extreme", "trigger_level"):
            v = _fin(getattr(rec, f))
            if v is None or v <= 0:
                raise ValueError("degenerate sweep record")
            setattr(rec, f, v)
        for f in ("entry", "stop", "invalidation", "target", "atr"):
            v = getattr(rec, f)
            if v is not None:
                v = _fin(v)
                if v is None or v <= 0:
                    raise ValueError("degenerate sweep record")
                setattr(rec, f, v)
        # Sweep-bar geometry must cohere (geo5c): trigger is the
        # sweep close, extremes bracket open/close, the swept
        # extreme is beyond the level on the adverse side and is
        # the bar extreme it claims to be.
        d0 = rec.direction
        if rec.trigger_level != rec.sweep_close \
                or rec.sweep_high < max(rec.sweep_open, rec.sweep_close) \
                or rec.sweep_low > min(rec.sweep_open, rec.sweep_close) \
                or (rec.sweep_level - rec.sweep_extreme) * d0 <= 0 \
                or rec.sweep_extreme != (rec.sweep_high if d0 == -1
                                         else rec.sweep_low) \
                or rec.opp_extreme != (rec.sweep_low if d0 == -1
                                       else rec.sweep_high) \
                or (rec.sweep_close - rec.sweep_level) * d0 <= 0 \
                or rec.expiry_bar < rec.sweep_idx:
            raise ValueError("sweep record geometry degenerate")
        if rec.sweep_high - rec.sweep_low > rec.sweep_high * 0.10 \
                or not rec.sweep_low * 0.9 <= rec.sweep_level \
                <= rec.sweep_high * 1.1:
            raise ValueError("sweep record foreign scale")
        # Phase dressing (round10): a swept record carrying
        # frozen entry levels, or a triggered record carrying
        # confirmation levels, trades geometry its phase never
        # froze.  Expiry is the phase's own exact deadline.
        frozen = (rec.entry, rec.stop, rec.invalidation,
                  rec.target, rec.atr)
        if rec.phase == "swept":
            if rec.trigger_idx is not None \
                    or rec.confirm_idx is not None \
                    or any(v is not None for v in frozen) \
                    or rec.expiry_bar != rec.sweep_idx + TRIGGER_BARS:
                raise ValueError("swept record phase dressing")
        elif rec.phase == "triggered" and (
                rec.confirm_idx is not None
                or any(v is not None for v in frozen)
                or rec.expiry_bar != rec.sweep_idx + CONFIRM_BARS):
            raise ValueError("triggered record phase dressing")
        if rec.phase in ("triggered", "armed") \
                and rec.trigger_idx is None:
            raise ValueError("triggered record without trigger bar")
        # Phase windows are the engine's own (round11): a
        # trigger before the sweep or past its window, and an
        # armed chain confirmed past the confirm window, are
        # records the machine could never have produced.
        if rec.phase in ("triggered", "armed") and not (
                rec.sweep_idx < rec.trigger_idx
                <= rec.sweep_idx + TRIGGER_BARS):
            raise ValueError("trigger bar outside its window")
        if rec.phase == "armed" and (
                rec.confirm_idx is None
                or rec.confirm_idx - rec.sweep_idx > CONFIRM_BARS):
            raise ValueError("confirm bar outside its window")
        if rec.phase == "armed":
            if (rec.entry is None or rec.stop is None
                    or rec.invalidation is None or rec.target is None
                    or rec.atr is None or rec.confirm_idx is None):
                raise ValueError("armed record without frozen levels")
            d = rec.direction
            if not rec.sweep_idx < rec.trigger_idx < rec.confirm_idx \
                    or rec.entry != rec.sweep_level \
                    or (rec.entry - rec.stop) * d <= 0 \
                    or (rec.entry - rec.invalidation) * d <= 0 \
                    or (rec.target - rec.entry) * d <= 0 \
                    or (rec.entry - rec.sweep_extreme) * d <= 0 \
                    or rec.expiry_bar != rec.confirm_idx + ARMED_BARS \
                    or rec.invalidation != rec.sweep_extreme \
                    or abs((rec.stop - rec.sweep_extreme) * -d
                           - 0.25 * rec.atr) > rec.entry * 1e-6 \
                    or abs((rec.target - rec.entry) * d
                           - TARGET_R * (rec.entry - rec.stop) * d) \
                    > rec.entry * 1e-6 \
                    or rec.atr > rec.entry * 0.05 \
                    or rec.atr < rec.entry * 1e-5 \
                    or (rec.entry - rec.stop) * d \
                    < rec.entry * 1e-5 \
                    or (rec.entry - rec.stop) * d \
                    > rec.entry * 0.05:
                raise ValueError("armed record geometry degenerate")
        return rec


class _Engine:
    """Streaming Judas detector: Asia range -> London sweep -> trigger
    -> displacement -> holding retest of the swept Asia level."""

    def __init__(self) -> None:
        self._frame_atr = FrameAtr()  # one Wilder ATR series per frame
        self.pending: dict[int, SweepRecord] = {}
        self.asia_high: float | None = None
        self.asia_low: float | None = None
        self.asia_session: str | None = None
        self.frozen_asia: tuple[float, float] | None = None
        self._last_epoch: float | None = None

    def process(self, o, h, l, c, t: int, collect: bool,
                ts=None, v=None) -> list[dict]:
        out: list[dict] = []
        if ts is None:
            return out
        epoch = _stamp_epoch(ts[t])
        if epoch is None:
            return out  # junk stamp: absent bar, no session fact
        if self._last_epoch is not None and (
                epoch <= self._last_epoch
                or epoch - self._last_epoch > MAX_BAR_GAP_SECONDS):
            # Weekend/holiday gap or replayed stamp: pending
            # sweeps and the frozen Asia range are stale (geo5c).
            self.pending = {}
            self.asia_high = self.asia_low = None
            self.asia_session = None
            self.frozen_asia = None
        self._last_epoch = epoch
        sess = session_of(ts[t])[0]
        sound = _bar_sound(o, h, l, c, t)
        # --- Asia-range bookkeeping (runs on EVERY bar, ATR or not —
        # killzone_open rule: the session block must not depend on
        # whether ATR is warm yet).  A corrupt bar contributes no
        # extreme — an inf Asia high must not freeze as the level.
        if sess == "asia":
            if self.asia_session != "asia":
                self.asia_high = float(h[t]) if sound else None
                self.asia_low = float(l[t]) if sound else None
                self.asia_session = "asia"
            elif sound:
                self.asia_high = float(h[t]) if self.asia_high is None \
                    else max(self.asia_high, float(h[t]))
                self.asia_low = float(l[t]) if self.asia_low is None \
                    else min(self.asia_low, float(l[t]))
        elif sess == "london" and self.asia_session == "asia":
            # First London bar: freeze the Asia range (only a
            # measured, positive-width range freezes).
            if self.asia_high is not None and self.asia_low is not None \
                    and self.asia_high > self.asia_low > 0:
                self.frozen_asia = (self.asia_high, self.asia_low)
            else:
                self.frozen_asia = None
            self.asia_session = "london"
        elif sess not in ("asia", "london") \
                and self.asia_session == "london":
            self.asia_session = sess  # London over; frozen range kept
        a = self._frame_atr.at(h, l, c, t)
        if not sound or not math.isfinite(a) or a <= 0:
            # Corrupt bar: pending sweeps neither trigger, confirm,
            # void nor retest on unknown data (expiry still runs
            # on the next sound bar's bar-count check).
            return out
        # --- advance pending sweeps (one phase step per bar each).
        for key in list(self.pending):
            rec = self.pending[key]
            d = rec.direction
            if rec.phase == "swept":
                if t - rec.sweep_idx > TRIGGER_BARS:
                    del self.pending[key]
                    continue
                if (d == -1 and c[t] > rec.sweep_extreme) or \
                        (d == 1 and c[t] < rec.sweep_extreme):
                    del self.pending[key]  # real break: void
                    continue
                if (d == -1 and c[t] < rec.trigger_level) or \
                        (d == 1 and c[t] > rec.trigger_level):
                    rec.phase = "triggered"
                    rec.trigger_idx = t
                    rec.expiry_bar = rec.sweep_idx + CONFIRM_BARS
            elif rec.phase == "triggered":
                if t - rec.sweep_idx > CONFIRM_BARS:
                    del self.pending[key]
                    continue
                if (d == -1 and c[t] > rec.sweep_extreme) or \
                        (d == 1 and c[t] < rec.sweep_extreme):
                    del self.pending[key]  # real break: void
                    continue
                hit = (d == -1 and l[t] < rec.opp_extreme) or \
                    (d == 1 and h[t] > rec.opp_extreme)
                if hit:
                    self._arm(rec, a, t)
            elif rec.phase == "armed":
                if t - rec.confirm_idx > ARMED_BARS:
                    del self.pending[key]
                    continue
                if (d == -1 and c[t] > rec.sweep_extreme) or \
                        (d == 1 and c[t] < rec.sweep_extreme):
                    del self.pending[key]  # real break: void
                    continue
                if t <= rec.confirm_idx:
                    continue  # retest strictly after confirmation
                touched = (d == -1 and h[t] >= rec.sweep_level) or \
                    (d == 1 and l[t] <= rec.sweep_level)
                if not touched:
                    continue
                # Retest must HOLD: the touch bar's close on the fade
                # side of the swept level (killzone_open's retest
                # rule).  A touch that closes through the level is
                # not a rejection — stay armed, wait or expire.
                if (d == -1 and c[t] > rec.sweep_level) or \
                        (d == 1 and c[t] < rec.sweep_level):
                    continue
                del self.pending[key]
                if collect:
                    append_unique_setup(
                        out, self._setup(rec, t, o, h, l, c, v))
        # --- new sweep on bar t: London session only, of the frozen
        # Asia edge (evaluated from the NEXT bar on).
        if sess == "london" and self.frozen_asia is not None:
            ah, al = self.frozen_asia
            hi_sweep = h[t] > ah + SWEEP_MARGIN_ATR * a and c[t] < ah
            lo_sweep = l[t] < al - SWEEP_MARGIN_ATR * a and c[t] > al
            if hi_sweep and lo_sweep:
                pass  # both-sweep bar: expansion bar, not a Judas
            elif hi_sweep:
                self.pending[t] = SweepRecord(
                    sweep_idx=t, direction=-1, phase="swept",
                    sweep_level=float(ah), sweep_high=float(h[t]),
                    sweep_low=float(l[t]), sweep_close=float(c[t]),
                    sweep_open=float(o[t]), sweep_extreme=float(h[t]),
                    opp_extreme=float(l[t]), trigger_level=float(c[t]),
                    sweep_session=sess, expiry_bar=t + TRIGGER_BARS)
            elif lo_sweep:
                self.pending[t] = SweepRecord(
                    sweep_idx=t, direction=1, phase="swept",
                    sweep_level=float(al), sweep_high=float(h[t]),
                    sweep_low=float(l[t]), sweep_close=float(c[t]),
                    sweep_open=float(o[t]), sweep_extreme=float(l[t]),
                    opp_extreme=float(h[t]), trigger_level=float(c[t]),
                    sweep_session=sess, expiry_bar=t + TRIGGER_BARS)
        return out

    @staticmethod
    def _arm(rec: SweepRecord, a: float, t: int) -> None:
        """Freeze entry / stop / invalidation / target at confirmation."""
        d = rec.direction
        rec.entry = float(rec.sweep_level)
        rec.stop = float(rec.sweep_extreme + (-d) * STOP_BUFFER_ATR * a)
        rec.invalidation = float(rec.sweep_extreme)
        risk = (rec.entry - rec.stop) * d
        rec.target = float(rec.entry + TARGET_R * risk * d)
        if not math.isfinite(risk) \
                or risk < rec.entry * 1e-5 \
                or risk > rec.entry * 0.05 \
                or not math.isfinite(a) \
                or a < rec.entry * 1e-5 \
                or a > rec.entry * 0.05:
            rec.phase = "triggered"
            return
        rec.atr = float(a)
        rec.phase = "armed"
        rec.confirm_idx = t
        rec.expiry_bar = t + ARMED_BARS

    @staticmethod
    def _setup(rec: SweepRecord, t: int, o, h, l, c,
               v=None) -> dict:
        # Nina ladder, declared at the ENTRY bar from swings
        # confirmed by then (first opposing pool/structure >= the
        # 1.50R floor, next structure, open runner).  The frozen
        # levels (entry / stop / invalidation / 1.5R target / ATR)
        # and the whole sweep -> trigger -> displacement ->
        # holding-retest chain are untouched by the declaration.
        levels = structural_levels_ahead(h, l, float(rec.entry),
                                         rec.direction, t - 3)
        ladder = declare_nina_ladder(entry=float(rec.entry),
                                     stop=float(rec.stop),
                                     direction=rec.direction,
                                     levels_ahead=levels)
        # Absorption read at the swept Asia level (Paul §7): volume
        # + displacement against the level on the retest bar —
        # scored evidence only, never a gate.
        absorption = absorption_read(o, h, l, c, v, t,
                                     float(rec.sweep_level),
                                     rec.direction, float(rec.atr))
        return {
            "direction": rec.direction, "entry": float(rec.entry),
            "stop": float(rec.stop),
            "invalidation": float(rec.invalidation),
            "target": float(rec.target),
            "sweep_idx": rec.sweep_idx,
            "sweep_level": rec.sweep_level,
            "sweep_extreme": rec.sweep_extreme,
            "sweep_session": rec.sweep_session,
            "trigger_idx": rec.trigger_idx,
            "confirm_idx": rec.confirm_idx,
            "retest_idx": t, "atr": float(rec.atr),
            "ladder": ladder.journal(),
            "absorption": absorption,
        }

    def to_dict(self) -> dict:
        return {"pending": {str(k): v.to_dict()
                            for k, v in self.pending.items()},
                "asia_high": self.asia_high,
                "asia_low": self.asia_low,
                "asia_session": self.asia_session,
                "frozen_asia": self.frozen_asia,
                "last_epoch": self._last_epoch}

    @classmethod
    def from_dict(cls, state: dict | None) -> "_Engine":
        eng = cls()
        if type(state) is not dict or not facts_keys_ok(
                state, ("pending", "asia_high", "asia_low",
                        "asia_session", "frozen_asia",
                        "last_epoch")) \
                or not facts_clean_r12(state):
            return eng
        pending = state.get("pending")
        if isinstance(pending, dict) and len(pending) <= 64:
            for k, v in pending.items():
                try:
                    if type(k) is not str or str(int(k)) != k:
                        continue  # respelled duplicate key
                    key = int(k)
                    rec = SweepRecord.from_dict(v)
                except (TypeError, ValueError, OverflowError):
                    continue  # degenerate record is absent
                # Key IS the sweep bar; a mismatched/duplicate key
                # double-counts one sweep as two setups (geo5c).
                if key != rec.sweep_idx or key in eng.pending:
                    continue
                # Epsilon-twin sweep (round11): same Asia edge
                # respelled a billionth away under a second
                # sweep bar is one sweep, one vote.
                if any(old.direction == rec.direction
                       and abs(old.sweep_level - rec.sweep_level)
                       <= rec.sweep_level * 1e-6
                       for old in eng.pending.values()):
                    continue
                eng.pending[key] = rec
        for attr in ("asia_high", "asia_low"):
            v = _fin(state.get(attr))
            setattr(eng, attr, v if v is not None and v > 0 else None)
        if eng.asia_high is not None and eng.asia_low is not None \
                and (not eng.asia_high > eng.asia_low
                     or eng.asia_high - eng.asia_low
                     > eng.asia_low * 0.10):
            # Inverted/foreign-width Asia range is absent
            # (round11): it freezes as the swept level.
            eng.asia_high = eng.asia_low = None
        le = _fin(state.get("last_epoch"))
        eng._last_epoch = le if le is not None \
            and 946684800.0 <= le <= 4102444800.0 else None
        sess = state.get("asia_session")
        eng.asia_session = sess if sess in (
            "asia", "london", "overlap", "newyork", "off") else None
        frozen = state.get("frozen_asia")
        if type(frozen) in (list, tuple) and len(frozen) == 2:
            fh, fl = _fin(frozen[0]), _fin(frozen[1])
            eng.frozen_asia = (fh, fl) if fh is not None \
                and fl is not None and fh > fl > 0 \
                and fh <= 1e7 and fh - fl <= fh * 0.10 else None
        # Restored ranges coherent with each other and with
        # pending sweeps (round12): a foreign frozen Asia
        # beside honest pending/asia ranges sweeps a level
        # this instrument never printed.
        ranges = [(eng.asia_high, eng.asia_low),
                  eng.frozen_asia or (None, None)]
        levels = [v for pair in ranges for v in pair
                  if v is not None]
        levels += [rec.sweep_level for rec in eng.pending.values()]
        if levels and max(levels) > min(levels) * 1.2:
            eng.asia_high = eng.asia_low = None
            eng.frozen_asia = None
            eng.pending = {}
        if eng.asia_session is None:
            eng.asia_high = eng.asia_low = None
            eng.frozen_asia = None
        return eng


def _facts_for_mode(setup: dict, exit_mode: str) -> dict:
    """Setup facts describing the arm actually traded.

    In ladder mode the signal's targets are the ladder legs, so
    the declared ``target`` fact must name TP1 — leaving the
    frozen fixed-1.5R target there stapled control geometry
    onto a ladder trade, and the emission/live fact gate
    (correctly) dropped every ladder candidate.  The fixed
    target stays on the record as ``control_target``.
    """
    facts = dict(setup)
    if exit_mode == "ladder" and setup.get("ladder"):
        tp1 = setup["ladder"].get("tp1")
        if tp1 is not None:
            facts["control_target"] = setup["target"]
            facts["target"] = tp1
    return facts


def _to_signal(setup: dict, timestamp, exit_mode: str = "control"
               ) -> GoldenSignal:
    d = setup["direction"]
    if exit_mode == "ladder" and setup.get("ladder"):
        lad = setup["ladder"]
        targets = [t for t in (lad.get("tp1"), lad.get("tp2"))
                   if t is not None]
    else:
        targets = [setup["target"]]
    sig = GoldenSignal(
        index=setup["retest_idx"], timestamp=timestamp, direction=d,
        score=SLEEVE_BASE_SCORE, kind="judas_swing",
        factors=["judas_swing"],
        entry_zone=(setup["entry"], setup["entry"]),
        entry_ref=setup["entry"], invalidation=setup["invalidation"],
        targets=targets, atr=setup["atr"])
    sig.live_context = _facts_for_mode(setup, exit_mode)
    return sig


def _arrays(df):
    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df):
            raise ValueError("unsound frame")
        cols = [df[k].to_numpy(dtype=float)
                for k in ("open", "high", "low", "close")]
        if len({len(a) for a in cols}) != 1:
            raise ValueError("ragged frame")
        return tuple(a.copy() for a in cols)
    except Exception:  # noqa: BLE001 — degenerate frame is absent
        empty = np.zeros(0)
        return empty, empty, empty, empty


def _volumes(df):
    """Volume column as a float array, or None when the frame has
    none (the absorption read then reports "unavailable")."""
    try:
        if df is None or "volume" not in df.columns:
            return None
        return df["volume"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — unreadable volume is absent
        return None


class JudasSwingPlaybook(Playbook):
    name = "judas_swing"
    description = (
        "London-open Judas swing: Asia-edge sweep that closes back "
        "inside + trigger + displacement through the sweep bar's "
        "opposite extreme, then a holding retest of the swept Asia "
        "level — enter at the Asia level"
    )
    live = True  # validated: PF 1.93, +46.2R, both halves positive
    live_threshold = 0.0  # every holding retest is graded
    context_description = (
        "XAUUSD H1, sweep in the London session only (retest may run "
        "into later sessions). Entry at the swept Asia level on a "
        "holding retest; stop beyond the sweep extreme +/- 0.25 ATR; "
        "target 1.5R (control arm) or the Nina ladder TP1/TP2/open "
        "runner (ladder arm — see DEFAULT_EXIT_MODE); invalidation is "
        "a close back beyond the sweep extreme; 48-bar max hold."
    )
    # The gate's single-session field cannot express "sweep in
    # London, retest anywhere": "any" passes the gate, and
    # check_live_signal enforces the London sweep from the signal's
    # own sweep_session fact (killzone_open pattern).
    session_scope = "any"
    hunting_ground = HuntingGround()

    def __init__(self) -> None:
        self._engine = _Engine()
        self._processed = -1

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None) -> list[Candidate]:
        """Batch scan.  ``exit_mode`` selects the exit arm:
        "control" (fixed 1.5R — the validated exit) or "ladder"
        (Nina ladder, TP1/TP2/runner).  The default is
        ``DEFAULT_EXIT_MODE``; the A/B in
        tests/test_gs_roster_killzone_judas.py compares the arms on
        the same window and the default follows its rule.  The entry
        chain (sweep -> trigger -> displacement -> holding retest)
        is identical in both arms — only the exit differs."""
        mode = DEFAULT_EXIT_MODE if exit_mode is None else exit_mode
        if type(mode) is not str or mode not in ("control", "ladder"):
            raise ValueError(
                f"judas_swing: exit_mode must be 'control' or "
                f"'ladder', got {mode!r}")
        df = getattr(ctx, "df", None)
        if not _clock_ok(df) or (len(df) >= 2
                and not frame_spacing_ok(df, 60)):
            return []
        o, h, l, c = _arrays(df)
        v = _volumes(ctx.df)
        eng = _Engine()
        out: list[Candidate] = []
        for t in range(len(o)):
            for setup in eng.process(o, h, l, c, t, collect=True,
                                     ts=df.index, v=v):
                sig = _to_signal(setup, df.index[t],
                                 exit_mode=mode)
                if mode == "ladder":
                    lad = LadderDeclaration(
                        tp1=setup["ladder"].get("tp1"),
                        tp2=setup["ladder"].get("tp2"),
                        runner=setup["ladder"].get("runner"),
                        legs=setup["ladder"].get("legs") or [])
                    sim = simulate_ladder_exit(
                        setup["direction"], setup["entry"],
                        setup["stop"], setup["invalidation"], lad,
                        o, h, l, c, t)
                else:
                    sim = simulate_exit_stamped(
                        setup["direction"], setup["entry"],
                        setup["stop"], setup["invalidation"],
                        setup["target"], o, h, l, c, t)
                if sim is None:
                    continue
                r, exit_idx, reason, r_gross, risk, spread = sim
                outcome = Outcome(
                    signal=sig, entry_index=t, exit_index=exit_idx,
                    exit_reason=reason, r_net=r,
                    hold_bars=exit_idx - t,
                    r_gross=r_gross, r_risk_usd=risk,
                    precharged_spread_usd=spread)
                side = "long" if setup["direction"] == 1 else "short"
                lad = setup["ladder"]
                ab = setup["absorption"]
                vol_txt = ("n/a" if ab["volume_ratio"] is None else
                           f"{ab['volume_ratio']:.2f}x median")
                thesis = (
                    f"judas_swing {side} (retest bar {t}): swept Asia "
                    f"edge {setup['sweep_level']:.1f} at bar "
                    f"{setup['sweep_idx']} (wick "
                    f"{setup['sweep_extreme']:.1f}, "
                    f"{setup['sweep_session']} session), confirmed bar "
                    f"{setup['confirm_idx']}, holding retest entry "
                    f"{setup['entry']:.1f}, stop {setup['stop']:.1f}, "
                    f"target {setup['target']:.1f} ({TARGET_R}R); "
                    f"ladder TP1 {lad['tp1']:.1f} "
                    f"({lad['legs'][0]['r_multiple']:.2f}R, "
                    f"{lad['legs'][0]['source']}) / TP2 "
                    f"{lad['tp2']:.1f} "
                    f"({lad['legs'][1]['r_multiple']:.2f}R, "
                    f"{lad['legs'][1]['source']}) / runner open; "
                    f"absorption at the swept level: {ab['read']} "
                    f"(vol {vol_txt}, "
                    f"rejection {ab['rejection_atr']:.2f} ATR, "
                    f"score {ab['score']}); exit arm: {mode}")
                out.append(Candidate(
                    playbook=self.name, outcome=outcome,
                    base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                    context=_facts_for_mode(setup, mode)))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD H1")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return False, reason
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return False, reason
        snap = snapshot_signal(signal)
        if snap is None or snap["kind"] != "judas_swing" \
                or fin(snap["score"]) != SLEEVE_BASE_SCORE:
            return False, "signal is not a judas_swing setup"
        c = context_of(signal, context)
        if not facts_clean_r12(c) \
                or not facts_bound_r12(c, snap):
            return False, "setup facts carry a secret label"
        need = ("sweep_idx", "trigger_idx", "confirm_idx", "retest_idx",
                "direction", "sweep_session", "sweep_level",
                "sweep_extreme", "entry", "stop", "invalidation",
                "target", "atr")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        if c["sweep_session"] != "london":
            return False, (
                f"judas_swing sweeps in the London session only, got "
                f"{c['sweep_session']!r}")
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        idx = {k: bar_index(c[k]) for k in
               ("sweep_idx", "trigger_idx", "confirm_idx",
                "retest_idx")}
        if any(v is None for v in idx.values()) or any(
                fin_pos(c[k]) is None
                for k in ("sweep_level", "sweep_extreme", "entry",
                          "stop", "invalidation")):
            return False, "degenerate setup facts"
        if not (idx["sweep_idx"] < idx["trigger_idx"]
                < idx["confirm_idx"] < idx["retest_idx"]):
            return False, "sweep < trigger < confirm < retest ordering"
        if idx["trigger_idx"] - idx["sweep_idx"] > TRIGGER_BARS:
            return False, "trigger outside the 5-bar window"
        if idx["confirm_idx"] - idx["sweep_idx"] > CONFIRM_BARS:
            return False, "confirmation outside the 10-bar window"
        if idx["retest_idx"] - idx["confirm_idx"] > ARMED_BARS:
            return False, "retest outside the 12-bar armed window"
        if idx["retest_idx"] != bar_index(snap["index"]):
            return False, "retest bar != signal bar"
        if fin_pos(c["entry"]) != fin_pos(c["sweep_level"]):
            return False, "entry must be the swept Asia level"
        # The sweep extreme sits beyond the swept level on the
        # adverse side; a same-side extreme is not a sweep.
        if (fin_pos(c["entry"]) - fin_pos(c["sweep_extreme"])) \
                * snap["direction"] <= 0:
            return False, "sweep extreme on the wrong side"
        ok, reason = geometry_facts_ok(c, snap["direction"])
        if not ok:
            return ok, reason
        # Facts bound to signal + bars (round10): invalidation
        # is the sweep extreme, stop beyond it, target the
        # frozen 1.5R, ATR the signal's own; the named bars
        # show sweep/trigger/confirm/holding-retest.
        d = snap["direction"]
        entry_f, stop_f = fin_pos(c["entry"]), fin_pos(c["stop"])
        inv_f, target_f = fin_pos(c["invalidation"]), \
            fin_pos(c["target"])
        atr_f = fin_pos(c["atr"])
        extreme_f = fin_pos(c["sweep_extreme"])
        if None in (entry_f, stop_f, inv_f, target_f, atr_f,
                    extreme_f) \
                or inv_f != extreme_f \
                or (inv_f - stop_f) * d < 0 \
                or abs(atr_f - fin_pos(snap["atr"])) > atr_f * 1e-9 \
                or abs((target_f - entry_f) * d
                       - TARGET_R * (entry_f - stop_f) * d) \
                > entry_f * 1e-6:
            return False, "setup facts do not describe this trade"
        if not nested_facts_ok(c, d, entry_f, stop_f, target_f):
            return False, "nested setup facts incoherent"
        df = getattr(ctx, "df", None)
        if df is not None and len(df) >= 2 \
                and not frame_spacing_ok(df, 60):
            return False, "signal frame is not the H1 clock"
        order = [idx["sweep_idx"], idx["trigger_idx"],
                 idx["confirm_idx"], idx["retest_idx"]]
        try:
            cols = list(df.columns)
            bars = {k: [fin_pos(df[k].iloc[i]) for i in order]
                    for k in ("high", "low", "close")}
        except Exception:  # noqa: BLE001 - unreadable bars
            return False, "setup bars unreadable"
        if any(cols.count(k) != 1
               for k in ("high", "low", "close")) \
                or any(v is None for vs in bars.values()
                       for v in vs):
            return False, "setup bars unreadable"
        sweep_bar_extreme = bars["high"][0] if d == -1 \
            else bars["low"][0]
        opp = bars["low"][0] if d == -1 else bars["high"][0]
        confirm_hit = bars["low"][2] < opp if d == -1 \
            else bars["high"][2] > opp
        retest_touch = bars["high"][3] >= entry_f if d == -1 \
            else bars["low"][3] <= entry_f
        if sweep_bar_extreme != extreme_f \
                or (bars["close"][0] - entry_f) * d <= 0 \
                or (bars["close"][1] - bars["close"][0]) * d <= 0 \
                or not confirm_hit or not retest_touch \
                or (bars["close"][3] - entry_f) * d < 0:
            return False, "setup bars do not show the judas chain"
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or isinstance(t, bool) \
                or not isinstance(t, (int, np.integer)) or t < 0 \
                or not _clock_ok(df) or (len(df) >= 2
                    and not frame_spacing_ok(df, 60)):
            return []
        o, h, l, c = _arrays(df)
        v = _volumes(df)
        if t >= len(o):
            return []
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            for setup in self._engine.process(
                    o, h, l, c, t2, collect=(t2 == t), ts=df.index,
                    v=v):
                out.append(_to_signal(setup, df.index[t2],
                                      exit_mode=DEFAULT_EXIT_MODE))
        self._processed = t
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "engine": self._engine.to_dict()}

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        # Exact cursor or reset (round8 slice C): int("99")/
        # int(99.9) fabricated a skip the machine never made.
        _proc = state.get("processed", -1)
        self._processed = _proc if type(_proc) is int \
            and -1 <= _proc <= 10 ** 7 else -1
        self._engine = _Engine.from_dict(state.get("engine"))
        self._engine.pending = {
            k: rec for k, rec in self._engine.pending.items()
            if rec.sweep_idx <= self._processed
            and rec.expiry_bar >= self._processed - 22}
