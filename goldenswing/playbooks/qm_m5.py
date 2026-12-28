"""QMM5Playbook — Quasimodo reversal on M5 (LIVE on demo, unvalidated).

Mined definition (practitioner QM, ICT/SMC reversal variant — NOT
head-and-shoulders: a QM has no second shoulder):

Bearish QM (reversal at the top of an uptrend), pivots in order:
  1. HEAD — swing high H0 (the higher high).
  2. NECKLINE — pullback swing low L1 (the higher low).
  3. QM LEVEL — rally swing high H2 that FAILS below the head
     (the lower high; H2 < H0 by a genuine margin, not an equal high).
     Late buyers are trapped at H2.
  4. BREAK — a CLOSE below the neckline L1 (break of structure).
  5. RETRACEMENT — price returns to the QM level H2.  Entry is the
     resting LIMIT at H2: no retracement, no trade (doctrine:
     "entry AT POI only, never above it").

Bullish QM is the mirror: lower low (head) -> lower high (neckline)
-> higher low that fails (QM level) -> close above the neckline ->
retracement down to the QM level, long.

Utilization (QM as an entry pattern inside the house doctrine
sweep -> displacement -> retracement -> LIMIT AT POI, NOT a separate
system):
  - Entry: resting limit at the QM level on the FIRST touch after the
    break (one trade per pattern).
  - Stop: head extreme +/- 0.25 ATR (the repo's standard structural
    buffer; the raw head is the invalidation).
  - Invalidation: a CLOSE beyond the head before the touch (pattern
    dead), or a close beyond the head while working the trade.
  - Target: the broken neckline level (the practitioner target: "the
    structural level that price broke").  The setup only qualifies if
    the neckline sits >= 1.50R from the QM level — a compressed pattern
    that cannot pay is skipped, not re-targeted (the S1 R floor:
    live already refuses a neckline under 1.50R net on the fill).
  - Validity (owner 2026-12-12, replaces every clock expiry): a
    formed triple, a broken pattern awaiting retracement, and a
    working trade are each re-judged every bar by the validity
    organ (``execution/validity.py``) — conviction from structure
    integrity, distance/approach character, momentum and progress
    evidence, age weight exactly 0.0.  A setup dies the bar its
    conviction collapses, whenever that is; it never dies because
    N bars passed.  Deaths journal their movers.  The old bar
    counts survive only as ``clock_expiry=True``, a replay A/B
    reference the live path never sets.
  - Confluence TAGS (never gates, never vetoes): ``sweep_head`` when
    the head wicked above the prior swing high (the head leg itself
    was the sweep); ``displacement_break`` when the break bar's body
    is >= 1.0x ATR (the repo's Phase-2 displacement definition).

Pivot machinery: confirmed fractal pivots, swing_n = 3 — the repo's M5
trigger swing_n (SCALP: H1 bias / M15 zones / M5 trigger, swing_n=3).
A pivot at bar i is only usable once bar i+3 has closed (no
lookahead).  Consecutive same-side pivots keep only the more extreme
one (the MQL5 zig-zag rule); the QM level freezes at the break bar.

STATUS: LIVE on the demo (owner directive 2026-10-22).  QM has NO
measured validation in this repo — no backtest, no win rate, no
context map; that absence is the historical MAP, recorded honestly,
and under the owner's doctrine it is not a gate: the playbook now
executes on the live demo and forward live-demo performance is the
measurement.  The base score is a documented placeholder like the
other sleeves, NOT a measured score.

PARAMETERIZATION: this module owns the ONE QM state machine
(:class:`_QMEngine`) behind every QM timeframe.  Timeframe-specific
behaviour lives in :class:`QMParams` — the M5 values below
(:data:`M5_PARAMS`) and the D1 values in ``playbooks/qm_d1.py``
(:data:`QM_D1_PARAMS <goldenswing.playbooks.qm_d1.D1_PARAMS>`) — and
in the thin :class:`QMPlaybookBase` subclasses.  There is exactly one
engine, one simulator, one gate; a new QM timeframe adds a params
row, never a copied engine.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import FrameAtr
from ..live.atr import atr_at as _atr_canonical
from ..live.shared_mechanisms import declare_ladder
from .base import Candidate, EngineContext, Playbook, sound_ohlc_frame
from .qm_checklist import checklist_evidence, conviction_score_delta
from .signal_sanity import (
    bar_index,
    context_of,
    direction_of,
    facts_keys_ok,
    fin,
    fin_pos,
    frame_meta_ok,
    instrument_ok,
    signal_sane,
    snapshot_signal,
)
from .sweep_reversal import strict_band_ok

#: M5 trigger swing_n (SCALP config: M5 trigger, swing_n=3).
SWING_N = 3
#: 14-bar mean true range, same formula as fvg_limit.
ATR_N = 14
#: Each QM leg must span >= 0.5 ATR — a smaller "leg" is noise, not
#: structure.
MIN_LEG_ATR = 0.5
#: The failed rally must fall short of the head by >= 0.25 ATR — a
#: genuine failure, not an equal high.
MIN_FAIL_ATR = 0.25
#: Structural stop buffer beyond the head (repo standard).
STOP_BUFFER_ATR = 0.25
#: The neckline target must pay >= 1.50R or the setup is skipped.
#: The S1 R floor (shared_mechanisms.R_FLOOR, the hot-scalp
#: standard — a conservative fallback, NOT a measured Paul/Nina
#: number): the live order path already refuses a neckline under
#: 1.50R net on the actual fill, so a batch floor of 1.0R counted
#: trades live never takes.  The batch gate is a gross proxy —
#: live enforces the floor net of half-spread on the fill.
MIN_TARGET_R = 1.50
#: Legacy clock expiries (formation / retracement / hold bar
#: counts).  NOT live kills any more — validity is conviction
#: re-judgment (see module docstring).  Kept only so the replay
#: A/B (``clock_expiry=True``) can measure the old shape against
#: the new one on the same export.
MAX_PATTERN_BARS = 120
MAX_RETRACE_BARS = 48
MAX_HOLD_BARS = 24
#: Break-bar body >= 1.0x ATR counts as displacement (Phase-2 rule).
DISPLACEMENT_BODY_ATR = 1.0
#: Stop-distance band re-verified by check_live_signal (trendline
#: precedent: 0.25–3.5 ATR).
MIN_STOP_ATR, MAX_STOP_ATR = 0.25, 3.5

#: Base score is a documented placeholder, NOT a measured score — QM
#: has no validation yet.  OOS promotion must calibrate it; until then
#: it only ranks sleeve-vs-sleeve.
SLEEVE_BASE_SCORE = 60.0

#: Spread charged per outcome, $/oz (export H1 median, the
#: replay-parity constant common.simulate_exit charges).  The QM
#: simulator charged NOTHING before the qmlevels lane — every QM
#: r_net was gross while levels_qm claimed net.
SPREAD = 0.24

#: Engine universe (XAUUSD M5 bars).  This is the feed universe, NOT
#: a validation claim — QM is unvalidated on every instrument.
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")


@dataclass(frozen=True)
class QMParams:
    """One QM timeframe's numbers.  The ATR-relative thresholds
    (legs, failure margin, stop buffer, target floor, stop band,
    displacement body) are scale-free — identical on every
    timeframe.  Validity is conviction re-judgment on every
    timeframe (age weight 0.0); the bar-count fields are the
    legacy clock-expiry shape kept for replay A/B only."""

    swing_n: int = SWING_N
    atr_n: int = ATR_N
    min_leg_atr: float = MIN_LEG_ATR
    min_fail_atr: float = MIN_FAIL_ATR
    stop_buffer_atr: float = STOP_BUFFER_ATR
    min_target_r: float = MIN_TARGET_R
    max_pattern_bars: int = MAX_PATTERN_BARS
    max_retrace_bars: int = MAX_RETRACE_BARS
    max_hold_bars: int = MAX_HOLD_BARS
    #: Legacy bar-count expiry shape, replay A/B only.  Live is
    #: always conviction validity (False).
    clock_expiry: bool = False
    displacement_body_atr: float = DISPLACEMENT_BODY_ATR
    min_stop_atr: float = MIN_STOP_ATR
    max_stop_atr: float = MAX_STOP_ATR
    base_score: float = SLEEVE_BASE_SCORE
    kind: str = "qm_m5"
    name: str = "qm_m5"

    def __post_init__(self):
        # Degenerate params fall back to the M5 defaults
        # (round10): a forged swing/score/kind row traded
        # another shape under this playbook's name.  The
        # identity gate then refuses a kind/name that is not
        # the playbook's own.
        import math as _math
        defaults = {"swing_n": SWING_N, "atr_n": ATR_N,
                    "min_leg_atr": MIN_LEG_ATR,
                    "min_fail_atr": MIN_FAIL_ATR,
                    "stop_buffer_atr": STOP_BUFFER_ATR,
                    "min_target_r": MIN_TARGET_R,
                    "max_pattern_bars": MAX_PATTERN_BARS,
                    "max_retrace_bars": MAX_RETRACE_BARS,
                    "max_hold_bars": MAX_HOLD_BARS,
                    "clock_expiry": False,
                    "displacement_body_atr":
                        DISPLACEMENT_BODY_ATR,
                    "min_stop_atr": MIN_STOP_ATR,
                    "max_stop_atr": MAX_STOP_ATR,
                    "base_score": SLEEVE_BASE_SCORE,
                    "kind": "qm_m5", "name": "qm_m5"}
        for field_name, lo, hi in (
                ("swing_n", 1, 20), ("atr_n", 1, 200),
                ("max_pattern_bars", 1, 100000),
                ("max_retrace_bars", 1, 100000),
                ("max_hold_bars", 1, 100000)):
            v = getattr(self, field_name)
            if type(v) is not int or not lo <= v <= hi:
                object.__setattr__(self, field_name,
                                   defaults[field_name])
        for field_name, lo, hi in (
                ("min_leg_atr", 0.0, 100.0),
                ("min_fail_atr", 0.0, 100.0),
                ("stop_buffer_atr", 0.0, 10.0),
                ("min_target_r", 0.01, 100.0),
                ("displacement_body_atr", 0.0, 100.0),
                ("min_stop_atr", 0.0, 100.0),
                ("max_stop_atr", 0.01, 1000.0),
                ("base_score", 0.0, 100.0)):
            v = getattr(self, field_name)
            try:
                fv = float(v) if type(v) in (int, float) else None
            except (OverflowError, ValueError):
                fv = None
            if fv is None or not _math.isfinite(fv) \
                    or not lo <= fv <= hi:
                object.__setattr__(self, field_name,
                                   defaults[field_name])
            else:
                object.__setattr__(self, field_name, fv)
        if self.min_stop_atr > self.max_stop_atr:
            object.__setattr__(self, "min_stop_atr",
                               defaults["min_stop_atr"])
            object.__setattr__(self, "max_stop_atr",
                               defaults["max_stop_atr"])
        if type(self.clock_expiry) is not bool:
            object.__setattr__(self, "clock_expiry", False)
        for field_name in ("kind", "name"):
            v = getattr(self, field_name)
            if type(v) is not str or not v or len(v) > 64 \
                    or any(ord(ch) < 32 or ord(ch) == 127
                           for ch in v) \
                    or v != v.strip() \
                    or not all(ch.isascii() and (ch.isalnum()
                               or ch in "_-") for ch in v) \
                    or not v[0].isalpha():
                object.__setattr__(self, field_name,
                                   defaults[field_name])


#: The M5 parameter row (the values above, as one frozen object).
M5_PARAMS = QMParams()


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray,
         i: int, n: int = ATR_N) -> float:
    """Wilder ATR(n) at closed bar ``i`` (0.0 when ``i < n - 1``).

    Canonical: ``goldenswing.live.atr.atr_at``.  Convenience only —
    O(i) per call; the engine holds a :class:`FrameAtr` instead.
    """
    return _atr_canonical(high, low, close, i, n)


@dataclass
class _Pivot:
    index: int
    price: float
    side: int  # +1 swing high | -1 swing low

    def to_dict(self) -> dict:
        return {"index": self.index, "price": self.price, "side": self.side}

    @classmethod
    def from_dict(cls, d: dict) -> _Pivot | None:
        # Exact or absent (round6): int("10")/float("3700")/
        # side=True fabricated pivots; NaN prices and side 7
        # restored verbatim into the streaming machine.
        if not isinstance(d, dict):
            return None
        from .signal_sanity import facts_keys_ok
        if not facts_keys_ok(d, ("index", "price", "side")):
            return None  # contradictory twin fact (round12)
        index = bar_index(d.get("index"))
        price = fin_pos(d.get("price"))
        side = direction_of(d.get("side"))
        if index is None or price is None or side == 0:
            return None
        return cls(index=index, price=price, side=side)


@dataclass
class _Triple:
    """A formed H-L-H / L-H-L pivot triple awaiting its neckline break.

    Bearish (direction -1): p0 = head high, p1 = neckline low,
    p2 = QM-level high.  Bullish (direction +1): mirrored.
    """
    direction: int
    p0: _Pivot
    p1: _Pivot
    p2: _Pivot
    sweep_head: bool = False
    #: Living validity conviction (execution/validity.py state,
    #: serialized as plain floats so StateStore JSON survives).
    validity_log_odds: float | None = None
    validity_bars: int = 0
    validity_movers: list = field(default_factory=list)

    def to_dict(self) -> dict:
        # bool() coercion: exported state is JSON-persisted by the
        # StateStore — a numpy bool_ here crashes the save.
        return {"direction": self.direction,
                "p0": self.p0.to_dict(), "p1": self.p1.to_dict(),
                "p2": self.p2.to_dict(),
                "sweep_head": bool(self.sweep_head),
                "validity_log_odds": self.validity_log_odds,
                "validity_bars": int(self.validity_bars)}

    @classmethod
    def from_dict(cls, d: dict) -> _Triple | None:
        if not isinstance(d, dict):
            return None
        from .signal_sanity import facts_keys_ok
        if not facts_keys_ok(d, (
                "direction", "p0", "p1", "p2", "sweep_head",
                "validity_log_odds", "validity_bars")):
            return None
        direction = direction_of(d.get("direction"))
        p0 = _Pivot.from_dict(d.get("p0"))
        p1 = _Pivot.from_dict(d.get("p1"))
        p2 = _Pivot.from_dict(d.get("p2"))
        sweep = d.get("sweep_head", False)
        log_odds = d.get("validity_log_odds")
        bars = bar_index(d.get("validity_bars", 0))
        if direction == 0 or None in (p0, p1, p2) \
                or max(p0.price, p1.price, p2.price) \
                > 2.0 * min(p0.price, p1.price, p2.price) \
                or not isinstance(sweep, bool) or bars is None \
                or (log_odds is not None and fin(log_odds) is None) \
                or not p0.index < p1.index < p2.index \
                or p0.side != -direction or p1.side != direction \
                or p2.side != -direction \
                or (p1.price - p0.price) * direction <= 0 \
                or (p1.price - p2.price) * direction <= 0 \
                or (p2.price - p0.price) * direction <= 0 \
                or (log_odds is not None
                    and not -20.0 <= fin(log_odds) <= 20.0):
            return None
        return cls(direction=direction, p0=p0, p1=p1, p2=p2,
                   sweep_head=sweep,
                   validity_log_odds=(None if log_odds is None
                                      else fin(log_odds)),
                   validity_bars=bars)

    @property
    def head(self) -> float:
        return self.p0.price

    @property
    def neckline(self) -> float:
        return self.p1.price

    @property
    def qm_level(self) -> float:
        return self.p2.price


@dataclass
class _Broken:
    """A triple whose neckline broke, awaiting retracement to the QM
    level.  The QM level is FROZEN at the break bar."""
    triple: _Triple
    break_index: int
    displacement: bool = False
    validity_log_odds: float | None = None
    validity_bars: int = 0
    validity_movers: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"triple": self.triple.to_dict(),
                "break_index": self.break_index,
                "displacement": bool(self.displacement),
                "validity_log_odds": self.validity_log_odds,
                "validity_bars": int(self.validity_bars)}

    @classmethod
    def from_dict(cls, d: dict) -> _Broken | None:
        if not isinstance(d, dict):
            return None
        from .signal_sanity import facts_keys_ok
        if not facts_keys_ok(d, (
                "triple", "break_index", "displacement",
                "validity_log_odds", "validity_bars")):
            return None
        triple = _Triple.from_dict(d.get("triple"))
        break_index = bar_index(d.get("break_index"))
        displacement = d.get("displacement", False)
        log_odds = d.get("validity_log_odds")
        bars = bar_index(d.get("validity_bars", 0))
        if triple is None or break_index is None \
                or break_index < triple.p2.index \
                or not isinstance(displacement, bool) \
                or bars is None \
                or (log_odds is not None and (
                    fin(log_odds) is None
                    or not -20.0 <= fin(log_odds) <= 20.0)):
            return None
        return cls(triple=triple, break_index=break_index,
                   displacement=displacement,
                   validity_log_odds=(None if log_odds is None
                                      else fin(log_odds)),
                   validity_bars=bars)


@dataclass
class _Touch:
    """A completed QM setup: price touched the QM level after the
    neckline break.  The batch path simulates it; the live path emits
    it as a signal.  The timeframe's params travel ON the touch so
    the simulator and the signal builder can never drift from the
    engine that found it."""
    direction: int
    touch_index: int
    qm_level: float
    head: float
    neckline: float
    break_index: int
    p0_index: int
    p1_index: int
    p2_index: int
    atr: float
    tags: list[str] = field(default_factory=list)
    stop_buffer_atr: float = STOP_BUFFER_ATR
    max_hold_bars: int = MAX_HOLD_BARS
    min_target_r: float = MIN_TARGET_R
    clock_expiry: bool = False
    validity_conviction: float | None = None
    validity_movers: list = field(default_factory=list)

    @property
    def stop(self) -> float:
        buf = self.stop_buffer_atr * self.atr
        return self.head - self.direction * buf

    @property
    def risk(self) -> float:
        return (self.qm_level - self.stop) * self.direction

    @property
    def target_r(self) -> float:
        if self.risk <= 0:
            return 0.0
        return (self.neckline - self.qm_level) * self.direction / self.risk


# ------------------------------------------------- validity (conviction)
# QM setups live/die by continuous conviction re-judgment through
# the validity organ — never by bar count (owner 2026-12-12).
# Evidence names map onto the organ's default weights; age enters
# with value and weight exactly 0.0 forever.

_VALIDITY_MOD = None


def _validity():
    # perf20b: the import ran per setup per bar (evidence
    # builders + rejudge).  Cache the MODULE and read its
    # attributes each call, so a patched validity.rejudge
    # is still the judge QM calls.
    global _VALIDITY_MOD
    if _VALIDITY_MOD is None:
        from ..execution import validity
        _VALIDITY_MOD = validity
    mod = _VALIDITY_MOD
    return (mod.Evidence, mod.EvidenceWeights,
            mod.ValidityState, mod.rejudge)


def _clamp(x: float) -> float:
    # Exact-float fast path: clamp_finite(x, -1, 1, 0) on a
    # finite float is this clamp, bit for bit.
    if type(x) is float and math.isfinite(x):
        return max(-1.0, min(1.0, x))
    from ..finite import clamp_finite
    return clamp_finite(x, -1.0, 1.0, 0.0)


#: perf22a: QM's own evidence vocabulary + detail templates.
#: Every name is canonical/clean in the validity organ and
#: every detail below is a QM literal or numeric f-string —
#: secret-free, clean, phrase-dissent-free — so the
#: validating Evidence constructor is the identity on these
#: fields (pinned field-for-field in test_perf22a).  Minting
#: directly skips re-proving that per alive setup per bar
#: (240k constructions / 10k M5 scan); anything outside the
#: whitelist takes the constructor whole.
_QM_EVIDENCE_NAMES = frozenset({
    "age", "level_integrity", "invalidation_breach",
    "distance_approach", "structure",
    "opposing_displacement", "rescore"})
_QM_DETAIL_HEADS = (
    "close beyond head", "close back beyond QM level",
    "head/QM structure intact", "neckline ",
    "bar body vs setup direction",
    "close beyond QM level before touch",
    "retracement structure intact", "QM level ",
    "displacement against retracement",
    "displacement toward QM level",
    "bar body vs retracement direction",
    "bar body vs trade direction", "unrealized ")
#: perf23b: same head whitelist dispatched by first
#: character — startswith over all 13 heads per evidence
#: mint (120k mints / 3000-bar scan) mostly proved the
#: other 12 heads absent.
_QM_DETAIL_HEADS_BY_FIRST: dict = {}
for _head in _QM_DETAIL_HEADS:
    _QM_DETAIL_HEADS_BY_FIRST.setdefault(
        _head[0], []).append(_head)
_QM_DETAIL_HEADS_BY_FIRST = {
    k: tuple(v) for k, v in _QM_DETAIL_HEADS_BY_FIRST.items()}
del _head


def _evidence(cls, name, value, detail, force=0.0):
    if cls.__module__ == "goldenswing.execution.validity" \
            and cls.__name__ == "Evidence" \
            and name in _QM_EVIDENCE_NAMES \
            and type(value) is float \
            and -1.0 <= value <= 1.0 \
            and type(force) is float \
            and -4.0 <= force <= 0.0 \
            and not (name == "age" and (value or force)) \
            and type(detail) is str and len(detail) <= 80 \
            and "=" not in detail \
            and (detail[0].isdigit()
                 or detail.startswith(
                     _QM_DETAIL_HEADS_BY_FIRST.get(
                         detail[0], ()))):
        ev = object.__new__(cls)
        object.__setattr__(ev, "name", name)
        object.__setattr__(ev, "value", value)
        object.__setattr__(ev, "detail", detail)
        object.__setattr__(ev, "force", force)
        return ev
    return cls(name, value, detail, force)


def _validity_state(cls, prior, log_odds=None, bars_judged=0):
    """ValidityState mint for the exact QM shape (perf22a):
    prior already inside the organ's clamp band, log-odds
    absent or already inside its cap, bars in range — the
    constructor's sanitizers are the identity there (the
    absent-log-odds logit is its exact expression).
    Anything else takes the constructor whole."""
    if cls.__module__ == "goldenswing.execution.validity" \
            and cls.__name__ == "ValidityState" \
            and type(prior) is float \
            and 0.05 <= prior <= 0.95 \
            and (log_odds is None
                 or (type(log_odds) is float
                     and math.isfinite(log_odds)
                     and -3.0 <= log_odds <= 3.0)) \
            and type(bars_judged) is int \
            and 0 <= bars_judged <= 10 ** 9:
        state = object.__new__(cls)
        object.__setattr__(state, "prior", prior)
        object.__setattr__(
            state, "log_odds",
            math.log(prior / (1.0 - prior))
            if log_odds is None else log_odds)
        object.__setattr__(state, "bars_judged", bars_judged)
        object.__setattr__(state, "last_evidence", [])
        object.__setattr__(state, "last_movers", [])
        object.__setattr__(state, "history", [])
        return state
    return cls(prior=prior, log_odds=log_odds,
               bars_judged=bars_judged)


def _rejudge_setup(holder, prior: float, evidence: list,
                   weights) -> object:
    """One bar's re-judgment for a pending/broken QM setup.

    ``holder`` carries validity_log_odds/validity_bars/movers;
    the verdict's movers are journaled on the holder."""
    _, _, ValidityState, rejudge = _validity()
    state = _validity_state(
        ValidityState, prior,
        log_odds=holder.validity_log_odds,
        bars_judged=holder.validity_bars)
    verdict = rejudge(state, evidence, weights)
    holder.validity_log_odds = float(state.log_odds)
    holder.validity_bars = int(state.bars_judged)
    holder.validity_movers = list(verdict.movers)
    return verdict


def _pending_evidence(tr: _Triple, o, c, t: int, atr: float) -> list:
    Evidence, _, _, _ = _validity()
    d, close = tr.direction, float(c[t])
    ev = [_evidence(Evidence, "age", 0.0,
                   f"{t - tr.p0.index} bars since head "
                   f"(evidence only)")]
    beyond_head = close > tr.head if d == -1 else close < tr.head
    beyond_qm = close > tr.qm_level if d == -1 else close < tr.qm_level
    if beyond_head:
        ev.append(_evidence(Evidence, "level_integrity", -1.0,
                           "close beyond head — structure dead",
                           force=-4.0))
    elif beyond_qm:
        ev.append(_evidence(Evidence, "level_integrity", -0.7,
                           "close back beyond QM level"))
    else:
        ev.append(_evidence(Evidence, "level_integrity", 0.2,
                           "head/QM structure intact"))
    if atr > 0:
        dist_atr = -d * (close - tr.neckline) / atr
        ev.append(_evidence(Evidence,
            "distance_approach", _clamp(1.0 - dist_atr / 2.0),
            f"neckline {dist_atr:.2f} ATR away"))
        ev.append(_evidence(Evidence,
            "structure",
            _clamp(d * (close - float(o[t])) / atr) * 0.7,
            "bar body vs setup direction"))
    return ev


def _broken_evidence(br: _Broken, o, c, t: int, atr: float) -> list:
    Evidence, _, _, _ = _validity()
    tr = br.triple
    d, close = tr.direction, float(c[t])
    ev = [_evidence(Evidence, "age", 0.0,
                   f"{t - br.break_index} bars since break "
                   f"(evidence only)")]
    beyond_head = close > tr.head if d == -1 else close < tr.head
    beyond_qm = close > tr.qm_level if d == -1 else close < tr.qm_level
    if beyond_head:
        ev.append(_evidence(Evidence, "invalidation_breach", -1.0,
                           "close beyond head — pattern dead",
                           force=-4.0))
    elif beyond_qm:
        ev.append(_evidence(Evidence, "level_integrity", -0.8,
                           "close beyond QM level before touch"))
    else:
        ev.append(_evidence(Evidence, "level_integrity", 0.2,
                           "retracement structure intact"))
    if atr > 0:
        dist_atr = -d * (tr.qm_level - close) / atr
        ev.append(_evidence(Evidence,
            "distance_approach", _clamp(1.0 - dist_atr / 2.0),
            f"QM level {dist_atr:.2f} ATR away"))
        against = -d * (close - float(o[t])) / atr
        if against >= 1.0:
            ev.append(_evidence(Evidence, "opposing_displacement", -0.9,
                               "displacement against retracement"))
        elif against <= -1.0:
            ev.append(_evidence(Evidence, "opposing_displacement", 0.4,
                               "displacement toward QM level"))
        else:
            ev.append(_evidence(Evidence,
                "structure", _clamp(-against) * 0.5,
                "bar body vs retracement direction"))
    return ev


def _simulate(touch: _Touch, o: np.ndarray, h: np.ndarray,
              l: np.ndarray, c: np.ndarray) -> tuple | None:
    """The QM trade machine.  Returns (entry, stop, target, r,
    exit_index, exit_reason) or None when the trade is untradeable
    (target pays < min_target_r — checked again here so the batch path
    can never drift from the live gate).

    Entry is the QM level (resting limit, fills on touch).  The
    trade works the DECLARED ladder — the same
    ``shared_mechanisms.declare_ladder`` the live order path
    declares on the executed geometry, so batch and live bank the
    same legs: TP1 is the neckline itself (50%), TP2 the next R
    rung (25%), the runner the rung after that (25%, the broker
    TP).  Walk forward from the touch bar: buffered stop first
    (harness convention — stop wins same-bar ties), then
    close-beyond-head invalidation at the close, then the TP legs
    in order (a leg banks when the bar's extreme reaches its
    level; a leg that banks never banks twice).  The remainder
    exits at the stop, at the invalidation close, or at the
    timeout close; when every leg has banked the exit reason is
    "target".  Timeout exits at the close, booked (not dropped).
    Replay parity (qmlevels lane): spread charged once
    (``SPREAD``/risk), a gap through the stop fills at the open,
    a gap through a ladder leg fills at the open — live fills,
    never the level the market jumped over.
    """
    # Exact numeric arrays only (round12): string/masked/
    # lying bars coerced or crashed the walk.
    try:
        raw = [np.asarray(a) for a in (o, h, l, c)]
    except (TypeError, ValueError):
        return None
    if any(isinstance(a, np.ma.MaskedArray)
           for a in (o, h, l, c)) or any(
            a.dtype.kind not in "fiu" or a.ndim != 1
            for a in raw):
        return None
    # perf23b: astype(float) copies the whole frame per
    # touch; float64 arrays are already the exact values
    # and the walk never mutates them.
    o, h, l, c = [a if a.dtype == np.float64
                  else a.astype(float) for a in raw]
    n = len(c)
    # Forged touch / corrupt walk fabricates R (play7b).
    if touch.direction not in (1, -1) \
            or type(touch.direction) is not int \
            or type(touch.touch_index) is not int \
            or not 0 <= touch.touch_index < n \
            or len(o) != n or len(h) != n or len(l) != n \
            or fin_pos(touch.qm_level) is None \
            or fin_pos(touch.head) is None \
            or fin_pos(touch.neckline) is None \
            or fin_pos(touch.atr) is None \
            or fin(touch.min_target_r) is None \
            or touch.min_target_r <= 0 \
            or fin(touch.stop_buffer_atr) is None \
            or touch.stop_buffer_atr < 0 \
            or type(getattr(touch, "max_hold_bars", None)) \
            is not int \
            or not 1 <= touch.max_hold_bars <= 100_000:
        return None
    if touch.risk < touch.qm_level * 1e-5 \
            or touch.atr < touch.qm_level * 1e-5 \
            or touch.target_r < touch.min_target_r:
        return None  # epsilon risk/atr (round13)
    entry, stop, target = touch.qm_level, touch.stop, touch.neckline
    d = touch.direction
    ladder = declare_ladder(entry=entry, stop=stop, direction=d,
                            targets=[target])
    legs = list(ladder.legs) if ladder is not None else []
    if not legs:
        # A ladder that cannot be declared falls back to the old
        # single-target trade (unreachable with a valid risk and
        # direction, but never silently empty).
        legs = [{"role": "tp1", "price": target, "fraction": 1.0,
                 "r_multiple": touch.target_r}]
    banked, remaining = 0.0, 1.0
    banked_roles: set[str] = set()
    r, exit_idx, reason = None, None, None
    # Hold validity: conviction re-judgment every bar (age weight
    # 0.0), never a timeout.  clock_expiry is the legacy replay
    # A/B shape only.
    last = (min(touch.touch_index + touch.max_hold_bars, n - 1)
            if touch.clock_expiry else n - 1)
    Evidence, EvidenceWeights, ValidityState, rejudge = _validity()
    hold_state = _validity_state(ValidityState, 0.62)
    hold_weights = EvidenceWeights()
    for k in range(touch.touch_index + 1, last + 1):
        # perf20b: scalar finite checks, identical verdict
        # to the list-built np.isfinite(...).all().
        if not (math.isfinite(o[k]) and math.isfinite(h[k])
                and math.isfinite(l[k])
                and math.isfinite(c[k])) \
                or min(o[k], h[k], l[k], c[k]) <= 0 \
                or h[k] < max(o[k], c[k]) \
                or l[k] > min(o[k], c[k]) \
                or not 0.5 * entry <= o[k] <= 2.0 * entry:
            # Corrupt/inverted/foreign-scale bar in the
            # walk: unmeasured, never a gap booking.
            return None
        if d == 1:
            if l[k] <= stop:
                fill = min(float(o[k]), stop)
                r = banked + remaining * (fill - entry) / touch.risk
                exit_idx, reason = k, "stop"
                break
            if c[k] < touch.head:
                r = banked + remaining * (c[k] - entry) / touch.risk
                exit_idx, reason = k, "invalidation"
                break
            extreme = h[k]
        else:
            if h[k] >= stop:
                fill = max(float(o[k]), stop)
                r = banked + remaining * (entry - fill) / touch.risk
                exit_idx, reason = k, "stop"
                break
            if c[k] > touch.head:
                r = banked + remaining * (entry - c[k]) / touch.risk
                exit_idx, reason = k, "invalidation"
                break
            extreme = l[k]
        for leg in legs:
            role = leg["role"]
            if role in banked_roles:
                continue
            reached = (extreme >= leg["price"] if d == 1
                       else extreme <= leg["price"])
            if not reached:
                continue
            # Gap through the leg fills at the open (better),
            # never worse than the leg price.
            fill = (max(float(o[k]), leg["price"]) if d == 1
                    else min(float(o[k]), leg["price"]))
            banked += (leg["fraction"]
                       * d * (fill - entry) / touch.risk)
            remaining -= leg["fraction"]
            banked_roles.add(role)
        if remaining <= 0:
            r, exit_idx, reason = banked, k, "target"
            break
        if not touch.clock_expiry:
            # Re-judge the working trade: progress, momentum,
            # structure.  Conviction collapse exits at the close
            # with the movers as the reason — whenever it happens.
            r_now = d * (c[k] - entry) / touch.risk
            ev = [_evidence(Evidence, "age", 0.0,
                           f"{k - touch.touch_index} bars held "
                           f"(evidence only)"),
                  _evidence(Evidence, "rescore", _clamp(r_now),
                           f"unrealized {r_now:+.2f}R")]
            if touch.atr > 0:
                ev.append(_evidence(Evidence,
                    "structure",
                    _clamp(d * (c[k] - o[k]) / touch.atr) * 0.7,
                    "bar body vs trade direction"))
            verdict = rejudge(hold_state, ev, hold_weights)
            if not verdict.alive:
                r = banked + remaining * r_now
                exit_idx, reason = k, "conviction_exit"
                break
    if r is None:
        close_r = d * (c[last] - entry) / touch.risk
        r = banked + remaining * close_r
        exit_idx = last
        reason = "timeout" if touch.clock_expiry else "data_end"
    r -= SPREAD / touch.risk
    return entry, stop, target, r, exit_idx, reason


class _QMEngine:
    """The single QM state machine behind BOTH paths and EVERY QM
    timeframe (M5, D1, ...).  Batch runs it over all bars with
    collect=True; live advances it bar-by-bar with collect only on
    the latest bar.  One machine, no drift, parity by construction.
    """

    def __init__(self, params: QMParams = M5_PARAMS) -> None:
        self.p = params
        self._frame_atr = FrameAtr()  # one Wilder ATR series per frame
        self.pivots: list[_Pivot] = []
        self.pending: list[_Triple] = []    # formed, awaiting break
        self.broken: list[_Broken] = []     # broken, awaiting touch
        _, EvidenceWeights, _, _ = _validity()
        self._weights = EvidenceWeights()
        #: Conviction deaths with their movers (journal; capped).
        self.deaths: list[dict] = []
        self.deaths_total = 0

    # ---------------------------------------------------------- pivots
    def _add_pivot(self, piv: _Pivot, atr: float) -> None:
        """Insert a confirmed pivot, keeping the alternating zig-zag.

        Same-side repeats keep only the more extreme one.  A
        replacement of a pending triple's QM pivot re-validates the
        triple against the new pivot (a rally that reaches the head
        un-forms the QM); broken patterns keep their frozen QM level.
        """
        if self.pivots and self.pivots[-1].side == piv.side:
            last = self.pivots[-1]
            more_extreme = (piv.price > last.price if piv.side == 1
                            else piv.price < last.price)
            if not more_extreme:
                return  # weaker repeat: ignore
            old_index = last.index
            self.pivots[-1] = piv
            for tr in list(self.pending):
                if tr.p2.index == old_index:
                    tr.p2 = piv
                    if not _triple_valid(tr, atr, self.p):
                        self.pending.remove(tr)
            # A replacement can also complete a triple that was never
            # formed (the old pivot failed validation); the pending
            # guard inside _maybe_form_triple prevents duplicates.
            self._maybe_form_triple(atr)
            return
        self.pivots.append(piv)
        self._maybe_form_triple(atr)

    def _maybe_form_triple(self, atr: float) -> None:
        if len(self.pivots) < 3 or atr <= 0:
            return
        a, b, c = self.pivots[-3], self.pivots[-2], self.pivots[-1]
        if not (a.index < b.index < c.index):
            return
        if not (a.side == -b.side == c.side):
            return  # not alternating: not a triple
        if any(tr.p2.index == c.index for tr in self.pending):
            return  # already pending for this QM pivot: no duplicate
        direction = -a.side  # H-L-H -> short (-1); L-H-L -> long (+1)
        sweep = False
        if len(self.pivots) >= 5:
            prior = self.pivots[-5]
            if prior.side == a.side:
                if direction == -1 and prior.price < a.price:
                    sweep = True  # head wicked above the prior swing high
                elif direction == 1 and prior.price > a.price:
                    sweep = True  # head wicked below the prior swing low
        tr = _Triple(direction=direction, p0=a, p1=b, p2=c,
                     sweep_head=sweep)
        if _triple_valid(tr, atr, self.p):
            self.pending.append(tr)

    def _journal_death(self, stage: str, tr: _Triple, t: int,
                       verdict) -> None:
        self.deaths_total += 1
        self.deaths.append({
            "stage": stage, "bar": int(t),
            "direction": int(tr.direction),
            "conviction": round(float(verdict.conviction), 4),
            "detail": verdict.kill_detail(),
            "movers": list(verdict.movers)[:4],
        })
        if len(self.deaths) > 500:
            self.deaths = self.deaths[-500:]

    # ---------------------------------------------------------- one bar
    def process(self, o, h, l, c, t: int, collect: bool) -> list[_Touch]:
        """Advance the machine through closed bar ``t``.

        Pivot at t-swing_n confirms on this bar; breaks and touches
        are evaluated on this bar's close.  Touch events on past bars
        still advance state but are only returned when ``collect``.
        """
        out: list[_Touch] = []
        p = self.p
        atr = self._frame_atr.at(h, l, c, t, p.atr_n)
        # 1. confirm the pivot at t - swing_n (strictly extreme over
        #    [i-swing_n, i+swing_n] — ties are never pivots).  Pivot
        #    confirmation is price-only: it must NOT wait for the
        #    ATR warmup (a pivot confirming on an early bar would
        #    otherwise be lost forever — only triple validation
        #    needs ATR, and it gates on atr <= 0 itself).
        i = t - p.swing_n
        if i >= p.swing_n:
            lo_i, hi_i = i - p.swing_n, i + p.swing_n
            if h[i] > max(h[k] for k in range(lo_i, hi_i + 1) if k != i):
                self._add_pivot(_Pivot(index=i, price=float(h[i]), side=1),
                                atr)
            if l[i] < min(l[k] for k in range(lo_i, hi_i + 1) if k != i):
                self._add_pivot(_Pivot(index=i, price=float(l[i]), side=-1),
                                atr)
        # 2. neckline breaks.  Validity first: each formed triple
        # is re-judged on current evidence; conviction collapse
        # kills it with movers journaled — bar count never does
        # (clock_expiry is the legacy replay A/B shape only).
        kept: list[_Triple] = []
        for tr in self.pending:
            if p.clock_expiry:
                if t - tr.p0.index > p.max_pattern_bars:
                    continue  # legacy: stale, never broke in time
            else:
                verdict = _rejudge_setup(
                    tr, 0.65 if tr.sweep_head else 0.58,
                    _pending_evidence(tr, o, c, t, atr),
                    self._weights)
                if not verdict.alive:
                    self._journal_death("pending", tr, t, verdict)
                    continue
            d = tr.direction
            broke = (c[t] < tr.neckline) if d == -1 \
                else (c[t] > tr.neckline)
            if broke:
                body_atr = (abs(c[t] - o[t]) / atr) if atr > 0 else 0.0
                self.broken.append(_Broken(
                    triple=tr, break_index=t,
                    displacement=bool(
                        body_atr >= p.displacement_body_atr)))
            else:
                kept.append(tr)
        self.pending = kept
        # 3. retracement touches (expiry, then invalidation, then touch;
        #    a pattern broken ON this bar cannot touch on the same bar —
        #    the retracement must come after the break).
        kept_b: list[_Broken] = []
        for br in self.broken:
            tr = br.triple
            d = tr.direction
            if br.break_index >= t:
                kept_b.append(br)
                continue
            if p.clock_expiry:
                if t - br.break_index > p.max_retrace_bars:
                    continue  # legacy: expired before retracement
                invalidated = (c[t] > tr.head) if d == -1 \
                    else (c[t] < tr.head)
                if invalidated:
                    continue  # close beyond the head: pattern dead
            else:
                prior = 0.60 + (0.08 if br.displacement else 0.0) \
                    + (0.05 if tr.sweep_head else 0.0)
                verdict = _rejudge_setup(
                    br, prior,
                    _broken_evidence(br, o, c, t, atr),
                    self._weights)
                if not verdict.alive:
                    self._journal_death("broken", tr, t, verdict)
                    continue
            touched = (h[t] >= tr.qm_level) if d == -1 \
                else (l[t] <= tr.qm_level)
            if not touched:
                kept_b.append(br)
                continue
            if (float(o[t]) - tr.head) * d <= 0:
                continue  # gapped through head: no limit fill
            touch = _Touch(
                direction=d, touch_index=t, qm_level=tr.qm_level,
                head=tr.head, neckline=tr.neckline,
                break_index=br.break_index, p0_index=tr.p0.index,
                p1_index=tr.p1.index, p2_index=tr.p2.index, atr=atr,
                tags=(["sweep_head"] if tr.sweep_head else [])
                + (["displacement_break"] if br.displacement else []),
                stop_buffer_atr=p.stop_buffer_atr,
                max_hold_bars=p.max_hold_bars,
                min_target_r=p.min_target_r,
                clock_expiry=p.clock_expiry,
                validity_conviction=(
                    None if br.validity_log_odds is None else
                    round(1.0 / (1.0 + pow(2.718281828,
                                           -br.validity_log_odds)), 4)),
                validity_movers=list(br.validity_movers),
            )
            # The live gate, applied here so batch and live can never
            # diverge: a compressed pattern that cannot pay >= min R is
            # dropped, not emitted.
            if touch.risk > 0 and touch.target_r >= p.min_target_r \
                    and collect:
                out.append(touch)
            # One trade per pattern, gated or not.
        self.broken = kept_b
        return out


def _triple_valid(tr: _Triple, atr: float, p: QMParams) -> bool:
    """Structural inequalities for one pivot triple, in ATR units."""
    if atr <= 0:
        return False
    if tr.direction == -1:  # bearish: H0 head, L1 neckline, H2 QM level
        leg1 = tr.p0.price - tr.p1.price
        leg2 = tr.p2.price - tr.p1.price
        fail = tr.p0.price - tr.p2.price
    else:                   # bullish mirror
        leg1 = tr.p1.price - tr.p0.price
        leg2 = tr.p1.price - tr.p2.price
        fail = tr.p2.price - tr.p0.price
    return (leg1 >= p.min_leg_atr * atr
            and leg2 >= p.min_leg_atr * atr
            and fail >= p.min_fail_atr * atr)


def _arrays(df):
    return (
        df["open"].to_numpy(dtype=float),
        df["high"].to_numpy(dtype=float),
        df["low"].to_numpy(dtype=float),
        df["close"].to_numpy(dtype=float),
    )


def _to_signal(touch: _Touch, timestamp, p: QMParams,
               checklist: dict | None = None) -> GoldenSignal:
    score = p.base_score
    if checklist is not None:
        score += conviction_score_delta(checklist["conviction"])
    sig = GoldenSignal(
        index=touch.touch_index, timestamp=timestamp,
        direction=touch.direction, score=score,
        kind=p.kind,
        factors=[p.kind] + list(touch.tags),
        entry_zone=(touch.qm_level, touch.qm_level),
        entry_ref=touch.qm_level,
        invalidation=touch.stop,
        targets=[touch.neckline],
        atr=touch.atr,
    )
    sig.live_context = {
        "touch_index": touch.touch_index,
        "qm_level": touch.qm_level, "head": touch.head,
        "neckline": touch.neckline, "break_index": touch.break_index,
        "p0_index": touch.p0_index, "p1_index": touch.p1_index,
        "p2_index": touch.p2_index, "direction": touch.direction,
        "target_r": touch.target_r, "tags": list(touch.tags),
        "qm_checklist": checklist,
        "validity_conviction": touch.validity_conviction,
        "validity_movers": list(touch.validity_movers),
    }
    return sig



def _prune_restored(engine, processed: int, swing_n: int) -> None:
    """Restored state must be a state the machine could have
    reached by ``processed`` (play7b): no future pivots, no
    duplicates voting twice, no pending+broken twin, pivots
    alternating in bar order."""
    pivots, seen_idx = [], set()
    for piv in engine.pivots:
        if piv.index > processed or piv.index in seen_idx:
            continue
        if pivots and (piv.index <= pivots[-1].index
                       or piv.side == pivots[-1].side):
            continue
        seen_idx.add(piv.index)
        pivots.append(piv)
    # Bounded restore (round11): unbounded pivots/pending/
    # broken lists were a memory/DoS seam; the machine only
    # reads the recent tail (last 5 pivots form triples), so
    # keep the most recent, never the first junk.
    engine.pivots = pivots[-1000:]
    pending, seen_p2 = [], set()
    for tr in engine.pending:
        if tr.p2.index + swing_n > processed \
                or tr.p2.index in seen_p2:
            continue
        # Triple prices must share one scale (round11): a
        # foreign-scale leg beside gold legs is not a QM.
        prices = (tr.p0.price, tr.p1.price, tr.p2.price)
        if max(prices) > 2.0 * min(prices):
            continue
        seen_p2.add(tr.p2.index)
        pending.append(tr)
    engine.pending = pending[-1000:]
    broken = []
    for br in engine.broken:
        if br.break_index > processed \
                or br.triple.p2.index + swing_n > br.break_index \
                or br.triple.p2.index in seen_p2:
            continue
        prices = (br.triple.p0.price, br.triple.p1.price,
                  br.triple.p2.price)
        if max(prices) > 2.0 * min(prices):
            continue
        seen_p2.add(br.triple.p2.index)
        broken.append(br)
    engine.broken = broken[-1000:]


def duplicates_exact(df, times) -> bool:
    """True when every duplicated stamp is the SAME bar replayed.

    The real MT5 export stitches month files with the
    month-start bar duplicated EXACTLY (identical stamp AND
    identical OHLC — battery45: 7 such bars on the M15 export,
    11 on D1).  Rejecting the whole frame for that shape
    dead-lives every QM clock on real data; the measured basis
    ran on this export as-is, indices included.  An exact
    duplicate is never a second opinion: tolerate it.  A
    CONFLICTING duplicate (same stamp, different OHLC) is two
    truths for one bar — corrupt, refuse (the feed layer drops
    divergent stamps the same way)."""
    if not times.has_duplicates:
        return True
    cols = [c for c in ("open", "high", "low", "close")
            if list(df.columns).count(c) == 1]
    if "close" not in cols:
        return False
    try:
        ohlc = df[cols].to_numpy(dtype=float)
    except (TypeError, ValueError):
        return False
    seen: dict = {}
    for i, stamp in enumerate(times):
        prev = seen.get(stamp)
        if prev is not None and not (ohlc[i] == ohlc[prev]).all():
            return False
        seen.setdefault(stamp, i)
    return True


class QMPlaybookBase(Playbook):
    """One QM playbook for one timeframe.  Subclasses supply
    :attr:`params` (the timeframe's numbers), :attr:`name`,
    :attr:`description` and :attr:`context_description` — the engine,
    simulator, gate, and streaming cursor are shared, never copied."""

    params: QMParams = M5_PARAMS
    live = True  # LIVE on the demo (owner directive 2026-10-22):
    # QM is unmeasured on every timeframe (the map is empty, not
    # negative) — forward live-demo performance is the measurement.
    live_threshold = 0.0  # every qualifying touch is graded
    session_scope = "any"
    hunting_ground = HuntingGround(excluded=set(), bonuses={})

    def __init__(self) -> None:
        self._engine = _QMEngine(self.params)
        self._processed = -1  # last bar run through the machine

    def _identity_ok(self) -> bool:
        # Mutated params/name trade another QM clock's shape
        # under this name (play7b).
        return bool(
            ("params" not in self.__dict__
             or self.__dict__["params"] == type(self).params)
            and ("name" not in self.__dict__
                 or self.__dict__["name"] == type(self).name)
            and self.params.name == self.name
            and self.params.kind == self.name)

    def _frame_ok(self, df) -> bool:
        if not self._identity_ok() or not sound_ohlc_frame(df):
            return False
        # Frame-meta dissent (round14): attrs/columns
        # naming a foreign symbol or another clock mint
        # nothing, however sound the bars.
        tf_label = {"qm_m5": "M5", "qm_m15": "M15",
                    "qm_m15_daily": "M15", "levels_qm": "M15",
                    "qm_d1": "D1"}.get(self.name)
        if not frame_meta_ok(df, tf_label):
            return False
        tf_min = {"qm_m5": 5, "qm_m15": 15, "qm_m15_daily": 15,
                  "levels_qm": 15, "qm_d1": 1440}.get(self.name)
        if tf_min is None:
            return False
        if isinstance(df.index, pd.DatetimeIndex):
            times = df.index
        elif "time" in df.columns:
            try:
                times = pd.DatetimeIndex(
                    pd.to_datetime(df["time"], utc=True))
            except (TypeError, ValueError):
                return False
        else:
            return True  # synthetic bar-index frame
        if times.hasnans \
                or not times.is_monotonic_increasing or len(times) < 3:
            return len(times) < 3 and not times.hasnans
        if not duplicates_exact(df, times):
            return False
        diffs = np.diff(times.asi8) / 60e9
        # Zero diffs are the exact duplicates above; every real
        # step must still be at least half a bar (a finer clock
        # wearing this timeframe's name refuses).
        steps = diffs[diffs > 0]
        return bool(len(steps)
                    and 0.98 * tf_min <= np.median(diffs)
                    <= 1.02 * tf_min
                    and steps.min() >= 0.5 * tf_min)

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        # Generation binds the validated universe too
        # (round14): QM minted gold candidates on an
        # EURUSD context; only the live gate refused.
        # The frame is read once: a flipping ctx.df
        # answered gold to the gate and foreign bars to
        # the scan.
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD")
        if not ok:
            self.last_error = reason
            return []
        df = getattr(ctx, "df", None)
        if not self._frame_ok(df):
            return []
        o, h, l, c = _arrays(df)
        engine = _QMEngine(self.params)
        out: list[Candidate] = []
        _n = len(o)
        _t0 = time.monotonic()
        for t in range(_n):
            # Warmup progress (audit 2026-12-08): the full-history
            # scan runs silently for minutes — print a line every
            # 2000 bars so a slow scan is visibly moving, not dead.
            if t and t % 2000 == 0:
                print(f"qm_m5 candidates: bar {t}/{_n} "
                      f"({time.monotonic() - _t0:.0f}s, "
                      f"{len(out)} touches so far)", flush=True)
            for touch in engine.process(o, h, l, c, t, collect=True):
                sim = _simulate(touch, o, h, l, c)
                if sim is None:
                    continue
                entry, stop, target, r, exit_idx, reason = sim
                sig = _to_signal(
                    touch, df.index[touch.touch_index], self.params,
                    checklist=checklist_evidence(
                        touch, o, h, l, c,
                        timestamp=df.index[touch.touch_index]))
                outcome = Outcome(
                    signal=sig, entry_index=touch.touch_index,
                    exit_index=exit_idx, exit_reason=reason, r_net=r,
                    hold_bars=exit_idx - touch.touch_index,
                    # _simulate charged SPREAD/touch.risk once;
                    # stamp gross per trade so harness adapters
                    # never restore via a guessed scalar.
                    r_gross=r + SPREAD / touch.risk,
                    r_risk_usd=float(touch.risk),
                    precharged_spread_usd=SPREAD,
                )
                side = "long" if touch.direction == 1 else "short"
                ladder = declare_ladder(
                    entry=entry, stop=stop, direction=touch.direction,
                    targets=[target])
                thesis = (
                    f"{self.name} {side} (touch bar {touch.touch_index}): "
                    f"head {touch.head:.1f} (bar {touch.p0_index}) -> "
                    f"neckline {touch.neckline:.1f} (bar "
                    f"{touch.p1_index}) -> failed rally to QM level "
                    f"{touch.qm_level:.1f} (bar {touch.p2_index}) -> "
                    f"close through neckline (bar {touch.break_index}) "
                    f"-> limit at QM level {entry:.1f}, stop {stop:.1f}, "
                    f"target neckline {target:.1f} "
                    f"({touch.target_r:.2f}R)"
                    f", ladder TP1 {ladder.tp1:.1f} (50%) / TP2 "
                    f"{ladder.tp2:.1f} (25%) / runner "
                    f"{ladder.runner:.1f} (25%)"
                    + (f", tags: {','.join(touch.tags)}"
                       if touch.tags else "")
                )
                out.append(Candidate(
                    playbook=self.name, outcome=outcome,
                    base_score=self.params.base_score, thesis=thesis,
                    context=dict(sig.live_context)))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        # Round8 slice C: this gate layered NO owner band and
        # never bound its facts to the signal — entry 500 points
        # from the bar, facts describing a different trade,
        # epsilon risk under a forged epsilon ATR, another
        # clock's kind and a direction flipping after signal_sane
        # all verified (levels_qm inherited it).  One snapshot,
        # the strict band, and the producer's own identities:
        # entry IS the QM level, first target IS the neckline,
        # invalidation IS head - direction*buffer*ATR.
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD")
        if not ok:
            return False, reason
        if not self._identity_ok():
            return False, "playbook identity mutated"
        snap = snapshot_signal(signal)
        if snap is None:
            return False, "signal answers differently per read"
        frozen = SimpleNamespace(**snap)
        ok, reason = signal_sane(frozen, ctx)
        if not ok:
            return False, reason
        ok, reason = strict_band_ok(frozen, ctx)
        if not ok:
            return False, reason
        p = self.params
        if snap["kind"] != p.kind:
            return False, f"signal kind {snap['kind']!r} != {p.kind!r}"
        score = fin(snap["score"])
        base = fin(getattr(p, "base_score", None))
        if score is None or base is None \
                or not base - 6.0 <= score <= base + 6.0:
            return False, "signal score outside QM base +- checklist"
        c = context_of(signal, context)
        need = ("touch_index", "qm_level", "head", "neckline",
                "break_index", "direction")
        if not facts_keys_ok(c, need):
            return False, "setup facts carry a respelled key"
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        d = direction_of(snap["direction"])
        if direction_of(c["direction"]) != d:
            return False, "setup facts describe the opposite trade"
        touch = bar_index(c["touch_index"])
        brk = bar_index(c["break_index"])
        qm_level = fin_pos(c["qm_level"])
        head = fin_pos(c["head"])
        neckline = fin_pos(c["neckline"])
        if touch is None or brk is None or None in (
                qm_level, head, neckline):
            return False, "degenerate setup facts"
        if brk >= touch:
            return False, "touch must come strictly after the break"
        if touch != bar_index(snap["index"]):
            return False, "touch bar != signal bar"
        if (qm_level - head) * d <= 0:
            return False, "head on the wrong side of the QM level"
        if (neckline - qm_level) * d <= 0:
            return False, "neckline not ahead of the QM level"
        for key in ("p0_index", "p1_index", "p2_index"):
            if key in c and bar_index(c[key]) is None:
                return False, "degenerate pivot facts"
        if all(k in c for k in ("p0_index", "p1_index", "p2_index")):
            p0, p1, p2 = (bar_index(c[k]) for k in
                          ("p0_index", "p1_index", "p2_index"))
            swing = getattr(p, "swing_n", 3)
            if not p0 < p1 < p2 or p2 + swing > brk:
                return False, "pivot facts out of causal order"
        entry = fin_pos(snap["entry_ref"])
        invalidation = fin_pos(snap["invalidation"])
        atr = fin_pos(snap["atr"])
        band = [fin(getattr(p, k, None)) for k in
                ("min_stop_atr", "max_stop_atr", "min_target_r",
                 "stop_buffer_atr")]
        if None in (entry, invalidation, atr) \
                or any(v is None for v in band):
            return False, "signal ATR / params unmeasured"
        tol = max(1e-6, entry * 1e-9)
        if abs(entry - qm_level) > tol:
            return False, "entry is not the QM level"
        targets = snap["targets"] or []
        if not targets or fin_pos(targets[0]) is None \
                or abs(fin_pos(targets[0]) - neckline) > tol:
            return False, "first target is not the neckline"
        if abs(invalidation - (head - d * band[3] * atr)) > tol:
            return False, "invalidation is not head - buffer*ATR"
        stop_atr = abs(entry - invalidation) / atr
        if not (band[0] <= stop_atr <= band[1]):
            return False, (
                f"stop {stop_atr:.2f} ATR outside the validated "
                f"{band[0]}-{band[1]} band")
        risk = (entry - invalidation) * d
        target_r = (fin_pos(targets[0]) - entry) * d / risk
        if target_r < band[2]:
            return False, (
                f"neckline target {target_r:.2f}R below the "
                f"{band[2]}R qualification floor")
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental QM check at closed bar ``t``.

        Returns the signal(s) whose QM level was touched on bar ``t``
        — the same signal the batch path books the trade from.
        """
        if df is None or isinstance(t, bool) \
                or not isinstance(t, (int, np.integer)) or t < 0 \
                or not self._frame_ok(df):
            return []
        t = int(t)
        o, h, l, c = _arrays(df)
        if t >= len(o):
            return []
        # Never rewind the cursor (see fvg_limit: rebase fresh loop
        # re-calls the tail; rewinding re-emits duplicates and can
        # corrupt the streaming machine).
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            for touch in self._engine.process(o, h, l, c, t2,
                                              collect=(t2 == t)):
                out.append(_to_signal(
                    touch, df.index[t2], self.params,
                    checklist=checklist_evidence(
                        touch, o, h, l, c, timestamp=df.index[t2])))
        self._processed = t
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "pivots": [p.to_dict() for p in self._engine.pivots],
                "pending": [tr.to_dict()
                            for tr in self._engine.pending],
                "broken": [br.to_dict()
                           for br in self._engine.broken]}

    def import_state(self, state: dict) -> None:
        # {} means RESET (fresh load / rebase fast-forward): build a
        # FRESH engine, never keep stale streaming state.
        state = state if isinstance(state, dict) else {}
        proc = state.get("processed", -1)
        self._processed = proc if type(proc) is int \
            and -1 <= proc <= 10 ** 7 else -1
        self._engine = _QMEngine(self.params)
        for attr, cls in (("pivots", _Pivot), ("pending", _Triple),
                          ("broken", _Broken)):
            raw = state.get(attr, [])
            setattr(self._engine, attr,
                    [r for r in map(cls.from_dict, raw[-100_000:])
                     if r is not None]
                    if isinstance(raw, (list, tuple)) else [])
        _prune_restored(self._engine, self._processed,
                        self.params.swing_n)


class QMM5Playbook(QMPlaybookBase):
    params = M5_PARAMS
    name = "qm_m5"
    description = (
        "Quasimodo reversal on M5: head -> neckline pullback -> failed "
        "rally (QM level) -> close through the neckline -> limit at the "
        "QM level, stop beyond the head, target the broken neckline"
    )
    live = True  # LIVE on the demo (owner directive 2026-10-22):
    # unmeasured — forward live-demo performance is the measurement.
    live_threshold = 0.0  # every qualifying touch is graded
    context_description = (
        "MEASURED qmlevels lane 2026-12-12 on the real MT5 export "
        "(spread charged): base +0.265R n=775 halves "
        "+0.287/+0.243; D1+H4 EMA200 hierarchy +0.371R n=325 "
        "(qm_m5_hier). "
        "M5 Quasimodo reversal: confirmed fractal pivots (swing_n=3), "
        "both legs >= 0.5 ATR, failed rally short of the head by "
        ">= 0.25 ATR, close through the neckline, first "
        "retracement touch of the QM level while conviction "
        "validity holds (no bar-count expiry; age weight 0.0), "
        "neckline target >= 1.50R. Session-agnostic UNTIL "
        "measured — timezone/session mapping is a separate task and "
        "must not be assumed here. "
        "EXECUTION (funnel §2, 2026-10-23): the MT5 runner evaluates "
        "this playbook on its native M5 route (_run_qm_m5) over the "
        "real M5 frame — it is NOT fed H1 bars by the roster — and a "
        "qualifying touch reaches the shared order path through a "
        "judgment-shaped decision step (evidence weighed, hard stops "
        "only for trade-existence facts)."
    )
    #: Session-agnostic until measured (timezone mapping is Task 2).
    session_scope = "any"
    #: No measured context map yet — fires everywhere, no map bonuses.
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
