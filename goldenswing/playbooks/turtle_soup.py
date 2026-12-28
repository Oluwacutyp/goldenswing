"""TurtleSoupPlaybook — failed breakout of a 20-bar extreme (ICT/SMC).

Definition (precise, causal, no repainting):

Bearish soup (bullish is the exact mirror):
  1. EXTREME — the highest high of the last 20 closed bars.
  2. SWEEP — a bar wicks beyond the extreme by >= 0.10 ATR but
     CLOSES back inside (close < extreme).  A bar that closes beyond
     is a real break, not a sweep.  A bar that sweeps BOTH extremes
     (a full-range expansion bar) is not a sweep setup at all.
  3. TRIGGER — within 5 bars after the sweep, a bar closes inside
     AND below the sweep bar's close (the fade begins).
  4. CONFIRMATION — within 10 bars after the sweep, price trades
     through the sweep bar's OPPOSITE extreme (low < sweep-bar low):
     the breakout traders are trapped.  A close beyond the sweep
     extreme (wick) at any point voids the setup (the break was real).
  5. FVG — at confirmation, the most recently formed FVG of the
     rejection direction (bearish FVG for a short), formed strictly
     after the sweep bar and not FILLED, is FROZEN (top / bottom /
     entry / stop / invalidation / target / ATR).  The rejection leg
     is the displacement move that trades through the opposite
     extreme — NOT the sweep leg.  No FVG -> no setup.
  6. ENTRY — armed for 12 bars after confirmation: the first bar
     whose range touches the frozen FVG AND whose close is back on
     the fade side of the near edge (short: close <= FVG bottom)
     enters at the near edge on that bar's close.  A touch whose
     close does NOT hold (close inside/through the FVG) is not a
     rejection: the setup stays armed and waits for a later holding
     retest or expiry.  Price never retraces -> no trade (expiry).
  7. STOP = sweep extreme (wick) +/- 0.25 ATR buffer.
     INVALIDATION = a close through the FVG far edge (against you).
     Target = 1.5R fixed (shared exit discipline, playbooks/common.py).

One trade per sweep.  Levels are frozen at confirmation, never
recomputed.  State is one dataclass per sweep, keyed by sweep bar
index, serializable for warm resume.

Why this is not retracement_trap: the trap needs a CLOSE beyond a
confirmed swing level; the soup needs a WICK beyond a 20-bar extreme
with the close back inside (trap and sweep are mutually exclusive by
construction).  Why not sweep_reversal: that sleeve fades the sweep
itself; the soup waits for the trigger + trade-through of the sweep
bar's opposite extreme + an FVG retracement — a strictly later,
strictly stronger structure.

Exits: shared discipline (common.py) — stop = invalidation +/- 0.25
ATR, target 1.5R, invalidation exit at close, 48-bar max hold.

VALIDATION (scripts/validate_new_playbooks.py, OANDA XAUUSD H1
2024-10 -> 2026-10, 11987 bars): 78 trades, 27% win, total R +2.1,
PF 1.07, avg +0.03R, maxDD -6.6R, halves -0.0 / +2.1.  That is the
historical MAP, kept as measured: under the old bar it read
MARGINAL (PF 1.07 vs the 1.10 reference line) — the rejection-leg
FVG retracement barely broke even on H1; the 3-bar imbalance did
not hold as reliably as a session pool (cf. Judas PF 1.93 on the
same window).  STATUS: LIVE on the demo (owner directive
2026-10-22).  The map reading does not gate execution; forward
live-demo performance is the verdict.

WAVE-2 GROUP D VERDICT (2026-12-10, audit §8): the entry-level
re-scope experiment on the same window could not restore the
edge (PF >= 1.10 on both halves, >= 30 trades each —
pre-registered in tests/test_gs_roster_inversion_turtle.py).
Primary arm either (rejection-leg FVG at a session pool — frozen
Asia edge — OR at a fresh HTF zone — H4 swing level within 100
bars of confirmation, 0.5 ATR tolerance): 28 trades, -6.8R,
PF 0.47, H1 9 trades -4.4R PF 0.00 / H2 19 trades -2.5R PF 0.71.
Diagnostics: session-only 19 trades, -5.9R, PF 0.34 (H1 6 trades
PF 0.00); htf-only 17 trades, -0.9R, PF 0.86 (H1 6 trades PF 0.00
/ H2 11 trades +1.8R PF 1.44 — H2 alone is not a restoration).
The level was the failure and re-scoping it made the book worse
— the level re-scope is still the open fix work — but the
playbook is LIVE (no-shadow owner order 2026-12-10: no playbook
is turned off for failing a bar; a failing playbook is fixed,
not ruled off), not laddered — no ladder was tested, none adopted
(LADDER_ADOPTED = False).  The score was never calibrated OOS
(SCORE_CALIBRATED = False).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..backtest.harness import Outcome
from ..v2_confluence.fvg import FVGTracker
from .base import Candidate, EngineContext, Playbook
from .common import (STOP_BUFFER_ATR, TARGET_R,
                     simulate_exit_stamped)
from ..live.atr import FrameAtr
from .signal_sanity import (
    append_unique_setup, bar_index, context_of, direction_of,
    facts_keys_ok, facts_match_signal, fin, fin_pos,
    geometry_facts_ok, instrument_ok, signal_sane,
    snapshot_signal)
from .live_band import frame_spacing_ok
from .sweep_reversal import (
    facts_bound_r12, facts_clean_r12, strict_band_ok)

#: Validated instruments (XAUUSD H1, like the other sleeves).
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")
#: Base score is a documented placeholder, NOT a measured score — the
#: sleeve is validated by R totals, not by scoring (fvg_limit rule).
SLEEVE_BASE_SCORE = 60.0
#: 20-bar extreme lookback (closed bars, excluding the sweep bar).
LOOKBACK_BARS = 20
#: A sweep must wick beyond the extreme by this x ATR (dust wicks
#: are not manipulation — same margin as live/manipulation.py).
SWEEP_MARGIN_ATR = 0.10
#: Trigger window after the sweep bar (bars).
TRIGGER_BARS = 5
#: Confirmation window after the sweep bar (bars).
CONFIRM_BARS = 10
#: Armed window after the confirmation bar (bars): price must
#: retrace into the frozen FVG within this, or the setup expires.
ARMED_BARS = 12
#: Level tolerance (x ATR): a rejection-leg FVG "sits at" a session
#: pool / HTF zone when the pool/zone level lies within this of the
#: FVG band.  Repo number, not a new one: killzone_open's
#: RETEST_TOLERANCE_ATR = 0.5.
LEVEL_TOL_ATR = 0.5
#: Fresh-HTF-zone window (bars): an H4 swing level counts as fresh
#: only when available within this many H1 bars of confirmation.
#: Repo number: the FVG tracker's max age (100 bars).
HTF_ZONE_FRESH_BARS = 100
#: Wave-2 Group D (audit §8): the level re-scope below was an
#: EXPERIMENT, run 2026-12-10 — it did NOT restore the edge, so
#: the re-scope stays an experiment helper, never the live entry.
#: ``LADDER_ADOPTED`` stays False (no ladder without a restored
#: edge); ``SCORE_CALIBRATED`` stays False — the placeholder 60.0
#: was never calibrated OOS and must not rank against the anchor.
#: The playbook stays LIVE (no-shadow owner order 2026-12-10)
#: while the level fix work runs.
LADDER_ADOPTED = False
SCORE_CALIBRATED = False


def _band_distance(bottom: float, top: float, level: float) -> float:
    """Distance from a price level to a [bottom, top] band (0 inside)."""
    if bottom <= level <= top:
        return 0.0
    return min(abs(level - top), abs(level - bottom))


def asia_pool_context(df) -> tuple[list, list]:
    """Frozen Asia session pool per H1 bar: (asia_high, asia_low).

    Same shape as judas_swing's Asia bookkeeping: the Asia block's
    high/low, frozen at the first London bar and carried until the
    next Asia block starts.  ``None`` before the first freeze.
    ``session_of`` is the repo's DST-aware session labeller
    (``reader/session_timeframes.py``).  Pure function of closed
    bars — no repainting.
    """
    from ..reader.session_timeframes import session_of

    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df) \
                or not isinstance(df.index, pd.DatetimeIndex) \
                or df.index.has_duplicates \
                or not df.index.is_monotonic_increasing \
                or (len(df) >= 2
                    and not frame_spacing_ok(df, 60)):
            return [None] * (len(df) if hasattr(df, "__len__") else 0), \
                [None] * (len(df) if hasattr(df, "__len__") else 0)
    except Exception:  # noqa: BLE001 - corrupt is absent
        return [], []
    h = df["high"].to_numpy(dtype=float)
    l = df["low"].to_numpy(dtype=float)
    hi: list = [None] * len(df)
    lo: list = [None] * len(df)
    cur_hi: float | None = None
    cur_lo: float | None = None
    frozen: tuple[float, float] | None = None
    asia_session: str | None = None
    frozen_at = None
    for t in range(len(df)):
        if frozen is not None and frozen_at is not None \
                and (df.index[t] - frozen_at).total_seconds() \
                > 4 * 24 * 3600:
            frozen = None  # stale Asia pool, days old
            frozen_at = None
        sess = session_of(df.index[t])[0]
        if sess == "asia":
            if asia_session != "asia":
                cur_hi = float(h[t])
                cur_lo = float(l[t])
                asia_session = "asia"
            else:
                cur_hi = max(cur_hi, float(h[t]))
                cur_lo = min(cur_lo, float(l[t]))
        elif sess == "london" and asia_session == "asia":
            frozen = (cur_hi, cur_lo)
            frozen_at = df.index[t]
            asia_session = "london"
        elif sess not in ("asia", "london") and asia_session == "london":
            asia_session = sess  # London over; frozen range kept
        hi[t], lo[t] = (frozen if frozen is not None else (None, None))
    return hi, lo


def h4_swing_levels(df) -> list[tuple[int, float]]:
    """Fresh-candidate H4 swing levels: [(h1_idx_available, price)].

    Confirmed fractal swings (n=3) on the resampled H4 frame — the
    same fractal definition the trap/OB sleeves use on H1
    (``common.confirmed_swings``).  A swing at H4 bar ``i`` confirms
    at the close of H4 bar ``i + 3``; it becomes available at the
    first H1 bar after that close.  The list is causal: a level is
    only returned once confirmed.  Freshness is judged by the caller
    (``level_gate``) against the confirmation bar.
    """
    import numpy as np
    import pandas as pd

    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df) \
                or not isinstance(df.index, pd.DatetimeIndex) \
                or df.index.hasnans \
                or not df.index.is_monotonic_increasing \
                or df.index.has_duplicates \
                or (len(df) >= 2
                    and not frame_spacing_ok(df, 60)):
            return []
    except Exception:  # noqa: BLE001 - corrupt is absent
        return []
    h4 = df.resample("4h").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"})
    hh = h4["high"].to_numpy(dtype=float)
    ll = h4["low"].to_numpy(dtype=float)
    n = 3
    out: list[tuple[int, float]] = []
    idx = df.index
    for i in range(n, len(h4) - n):
        # Swing high: strictly greater than every other bar in
        # [i-n, i+n]; swing low is the mirror.
        if float(hh[i]) > float(np.max(hh[i - n:i])) and \
                float(hh[i]) > float(np.max(hh[i + 1:i + n + 1])):
            price = float(hh[i])
        elif float(ll[i]) < float(np.min(ll[i - n:i])) and \
                float(ll[i]) < float(np.min(ll[i + 1:i + n + 1])):
            price = float(ll[i])
        else:
            continue
        # Available at the first H1 bar after the confirming H4 bar
        # (i + n) closes: its bin end is the next H1 bar's open.
        end_ts = h4.index[i + n] + pd.Timedelta(hours=4)
        avail = int(idx.searchsorted(end_ts, side="left"))
        if avail < len(df):
            out.append((avail, price))
    return out


def level_gate(setup: dict, asia_high, asia_low,
               swings: list[tuple[int, float]], *,
               mode: str = "either", atr: float) -> bool:
    """Entry-level re-scope gate for one turtle-soup setup (audit §8).

    ``mode``: ``"session"`` (the rejection-leg FVG sits at the frozen
    Asia pool), ``"htf"`` (it sits at a fresh H4 swing level),
    ``"either"`` (the audit's wording: session pool OR fresh HTF
    zone).  "Sits at" means the level lies within ``LEVEL_TOL_ATR``
    x ATR of the FVG band.  A swing counts as fresh only when
    available within ``HTF_ZONE_FRESH_BARS`` of confirmation and no
    later than confirmation.  Missing setup facts fail closed.
    """
    # Exact facts only (play9b): text/bool coercion and an
    # infinite ATR made every band "at the level".
    if type(setup) is not dict or type(mode) is not str \
            or mode not in ("session", "htf", "either") \
            or not facts_keys_ok(
                setup, ("fvg_top", "fvg_bottom", "confirm_idx")) \
            or not facts_clean_r12(setup):
        return False
    top, bottom = fin_pos(setup.get("fvg_top")), fin_pos(
        setup.get("fvg_bottom"))
    confirm = setup.get("confirm_idx")
    a = fin_pos(atr)
    if top is None or bottom is None or a is None \
            or type(confirm) is not int \
            or not 0 <= confirm <= 10 ** 7:
        return False
    if a <= 0 or a > bottom * 0.05 or not 0 < bottom <= top \
            or top - bottom < bottom * 1e-6 \
            or top - bottom > bottom * 0.10:
        return False
    tol = LEVEL_TOL_ATR * a

    def _at_session() -> bool:
        for level in (asia_high, asia_low):
            lv = fin_pos(level)
            if lv is None:
                continue
            if bottom * 0.5 <= lv <= top * 2.0 \
                    and _band_distance(bottom, top, lv) <= tol:
                return True
        return False

    def _at_htf() -> bool:
        if type(swings) not in (list, tuple):
            return False
        for item in swings[:10000]:
            if type(item) not in (list, tuple) or len(item) != 2:
                continue
            avail, price = item
            price = fin_pos(price)
            if type(avail) is not int or avail < 0 \
                    or price is None:
                continue
            if avail > confirm:
                continue
            if confirm - avail > HTF_ZONE_FRESH_BARS:
                continue
            if bottom * 0.5 <= price <= top * 2.0 \
                    and _band_distance(bottom, top, price) <= tol:
                return True
        return False

    if mode == "session":
        return _at_session()
    if mode == "htf":
        return _at_htf()
    if mode == "either":
        return _at_session() or _at_htf()
    return False  # unknown mode: fail closed, never raise


@dataclass
class SweepRecord:
    """One armed turtle-soup sweep.  Levels frozen at confirmation,
    never recomputed.  JSON-safe (floats / ints / strs / None)."""

    sweep_idx: int
    direction: int          # -1 fades a high sweep (short), +1 fades a low
    phase: str              # "swept" | "triggered" | "armed"
    sweep_level: float      # the 20-bar extreme that was swept
    sweep_high: float       # sweep bar OHLC (frozen)
    sweep_low: float
    sweep_close: float
    sweep_open: float
    sweep_extreme: float    # sweep bar's wick extreme (high for short)
    opp_extreme: float      # sweep bar's opposite extreme (low for short)
    trigger_level: float    # = sweep_close: trigger closes beyond it
    trigger_idx: int | None = None
    confirm_idx: int | None = None
    fvg_top: float | None = None
    fvg_bottom: float | None = None
    fvg_formed_idx: int | None = None
    entry: float | None = None        # frozen FVG near edge
    stop: float | None = None         # frozen: sweep extreme +/- buffer
    invalidation: float | None = None  # frozen: FVG far edge
    target: float | None = None       # frozen: 1.5R
    atr: float | None = None          # frozen: confirmation-bar ATR
    expiry_bar: int = 0               # current phase deadline

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SweepRecord":
        # A corrupt persisted record is absent, never restored
        # verbatim: exact direction/indices, finite positive
        # prices, armed geometry on the trade's sides (the
        # judas_swing record rule — turtle had no validation).
        if type(d) is not dict or not set(d) <= set(
                cls.__dataclass_fields__) or not facts_keys_ok(
                d, tuple(cls.__dataclass_fields__)) \
                or not facts_clean_r12(d):
            raise TypeError("sweep record is not plain facts")
        rec = cls(**{k: v for k, v in d.items()
                     if k in cls.__dataclass_fields__})
        if direction_of(rec.direction) == 0 \
                or rec.phase not in ("swept", "triggered", "armed") \
                or bar_index(rec.sweep_idx) is None \
                or bar_index(rec.expiry_bar) is None:
            raise ValueError("degenerate sweep record")
        rec.direction = direction_of(rec.direction)
        for f in ("sweep_level", "sweep_high", "sweep_low",
                  "sweep_close", "sweep_open", "sweep_extreme",
                  "opp_extreme", "trigger_level"):
            v = fin_pos(getattr(rec, f))
            if v is None:
                raise ValueError("degenerate sweep record")
            setattr(rec, f, v)
        for f in ("entry", "stop", "invalidation", "target", "atr",
                  "fvg_top", "fvg_bottom"):
            v = getattr(rec, f)
            if v is not None:
                v = fin_pos(v)
                if v is None:
                    raise ValueError("degenerate sweep record")
                setattr(rec, f, v)
        for f in ("trigger_idx", "confirm_idx", "fvg_formed_idx"):
            v = getattr(rec, f)
            if v is not None and bar_index(v) is None:
                raise ValueError("degenerate sweep record")
        # Sweep-bar geometry must cohere (the judas rule):
        # trigger is the sweep close, extremes bracket
        # open/close, the swept extreme is beyond the level
        # on the adverse side and is the bar extreme it
        # claims to be.  Without it a forged record with
        # entry 500 points away emitted as-is (round7c).
        d0 = rec.direction
        if rec.trigger_level != rec.sweep_close \
                or rec.sweep_high < max(rec.sweep_open,
                                        rec.sweep_close) \
                or rec.sweep_low > min(rec.sweep_open,
                                       rec.sweep_close) \
                or (rec.sweep_level - rec.sweep_extreme) * d0 <= 0 \
                or rec.sweep_extreme != (rec.sweep_high
                                         if d0 == -1
                                         else rec.sweep_low) \
                or rec.opp_extreme != (rec.sweep_low
                                       if d0 == -1
                                       else rec.sweep_high) \
                or (rec.sweep_close - rec.sweep_level) * d0 <= 0 \
                or rec.expiry_bar < rec.sweep_idx:
            raise ValueError("sweep record geometry degenerate")
        if rec.sweep_high - rec.sweep_low > rec.sweep_high * 0.10 \
                or not rec.sweep_low * 0.9 <= rec.sweep_level \
                <= rec.sweep_high * 1.1:
            raise ValueError("sweep record foreign scale")
        frozen = (rec.fvg_top, rec.fvg_bottom, rec.fvg_formed_idx,
                  rec.entry, rec.stop, rec.invalidation,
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
            if None in (rec.entry, rec.stop, rec.invalidation,
                        rec.target, rec.atr, rec.confirm_idx,
                        rec.fvg_top, rec.fvg_bottom,
                        rec.fvg_formed_idx):
                raise ValueError("armed record without frozen levels")
            d = rec.direction
            if not rec.sweep_idx < rec.trigger_idx < rec.confirm_idx \
                    or not rec.sweep_idx < rec.fvg_formed_idx \
                    <= rec.confirm_idx \
                    or rec.fvg_top <= rec.fvg_bottom \
                    or rec.fvg_top - rec.fvg_bottom \
                    < rec.fvg_bottom * 1e-6 \
                    or rec.fvg_top - rec.fvg_bottom \
                    > rec.fvg_bottom * 0.10 \
                    or rec.entry != (rec.fvg_bottom if d == -1
                                     else rec.fvg_top) \
                    or rec.invalidation != (rec.fvg_top if d == -1
                                            else rec.fvg_bottom) \
                    or (rec.invalidation - rec.stop) * d < 0 \
                    or abs((rec.stop - rec.sweep_extreme) * -d
                           - STOP_BUFFER_ATR * rec.atr) \
                    > rec.entry * 1e-6 \
                    or abs((rec.target - rec.entry) * d
                           - TARGET_R * (rec.entry - rec.stop) * d) \
                    > rec.entry * 1e-6 \
                    or rec.expiry_bar != rec.confirm_idx + ARMED_BARS \
                    or rec.atr > rec.entry * 0.05 \
                    or rec.atr < rec.entry * 1e-5 \
                    or (rec.entry - rec.stop) * d \
                    < rec.entry * 1e-5 \
                    or (rec.entry - rec.stop) * d \
                    > rec.entry * 0.05:
                raise ValueError("armed record geometry degenerate")
        return rec


class _Engine:
    """Streaming turtle-soup detector: sweep -> trigger -> confirm ->
    FVG-armed -> holding retracement.  One dataclass per sweep."""

    def __init__(self) -> None:
        self._frame_atr = FrameAtr()  # one Wilder ATR series per frame
        self._tracker = FVGTracker(max_age_bars=100)
        self.pending: dict[int, SweepRecord] = {}

    def process(self, o, h, l, c, t: int, collect: bool) -> list[dict]:
        out: list[dict] = []
        # The tracker is fed EVERY bar, unconditionally (inversion
        # rule: skipping a bar would leave a gap in its index stream).
        for _z in self._tracker.on_bar(float(h[t]), float(l[t]), t):
            pass
        a = self._frame_atr.at(h, l, c, t)
        if a <= 0:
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
                    armed = self._arm(rec, a, t)
                    if armed is None:
                        del self.pending[key]  # no FVG: no setup
            elif rec.phase == "armed":
                if t - rec.confirm_idx > ARMED_BARS:
                    del self.pending[key]
                    continue
                if (d == -1 and c[t] > rec.sweep_extreme) or \
                        (d == 1 and c[t] < rec.sweep_extreme):
                    del self.pending[key]  # real break: void
                    continue
                if t <= rec.confirm_idx:
                    continue  # touch strictly after confirmation
                touched = float(l[t]) <= rec.fvg_top \
                    and float(h[t]) >= rec.fvg_bottom
                if not touched:
                    continue
                # Retest must HOLD: the touch bar's close back on the
                # fade side of the near edge (killzone_open's retest
                # rule).  A touch that closes inside/through the FVG
                # is not a rejection — stay armed, wait or expire.
                near = rec.fvg_bottom if d == -1 else rec.fvg_top
                if (d == -1 and c[t] > near) or \
                        (d == 1 and c[t] < near):
                    continue
                del self.pending[key]
                if collect:
                    append_unique_setup(out, self._setup(rec, t))
        # --- new sweep on bar t (evaluated from the NEXT bar on).
        if t >= LOOKBACK_BARS:
            hi20 = float(max(h[t - LOOKBACK_BARS:t]))
            lo20 = float(min(l[t - LOOKBACK_BARS:t]))
            hi_sweep = h[t] > hi20 + SWEEP_MARGIN_ATR * a \
                and c[t] < hi20
            lo_sweep = l[t] < lo20 - SWEEP_MARGIN_ATR * a \
                and c[t] > lo20
            if hi_sweep and lo_sweep:
                pass  # both-sweep bar: expansion bar, not a sweep
            elif hi_sweep:
                self.pending[t] = SweepRecord(
                    sweep_idx=t, direction=-1, phase="swept",
                    sweep_level=hi20, sweep_high=float(h[t]),
                    sweep_low=float(l[t]), sweep_close=float(c[t]),
                    sweep_open=float(o[t]), sweep_extreme=float(h[t]),
                    opp_extreme=float(l[t]), trigger_level=float(c[t]),
                    expiry_bar=t + TRIGGER_BARS)
            elif lo_sweep:
                self.pending[t] = SweepRecord(
                    sweep_idx=t, direction=1, phase="swept",
                    sweep_level=lo20, sweep_high=float(h[t]),
                    sweep_low=float(l[t]), sweep_close=float(c[t]),
                    sweep_open=float(o[t]), sweep_extreme=float(l[t]),
                    opp_extreme=float(h[t]), trigger_level=float(c[t]),
                    expiry_bar=t + TRIGGER_BARS)
        return out

    def _arm(self, rec: SweepRecord, a: float, t: int) -> bool | None:
        """Freeze the rejection-leg FVG + levels at confirmation.

        Returns True when armed, None when no FVG (setup dies)."""
        d = rec.direction
        cands = [z for z in self._tracker.zones
                 if z.direction == d
                 and z.formed_idx > rec.sweep_idx
                 and z.formed_idx <= t
                 and z.status != "FILLED"]
        if not cands:
            return None
        # Most recently formed FVG of the rejection leg (the one the
        # displacement left closest to current price).
        z = max(cands, key=lambda zz: zz.formed_idx)
        rec.fvg_top = float(z.top)
        rec.fvg_bottom = float(z.bottom)
        rec.fvg_formed_idx = int(z.formed_idx)
        rec.entry = float(z.bottom) if d == -1 else float(z.top)
        rec.stop = float(rec.sweep_extreme + (-d) * STOP_BUFFER_ATR * a)
        rec.invalidation = float(z.top) if d == -1 else float(z.bottom)
        risk = (rec.entry - rec.stop) * d
        if not np.isfinite(a) or a < rec.entry * 1e-5 \
                or a > rec.entry * 0.05 \
                or risk < rec.entry * 1e-5 \
                or risk > rec.entry * 0.05:
            return None
        rec.target = float(rec.entry + TARGET_R * risk * d)
        rec.atr = float(a)
        rec.phase = "armed"
        rec.confirm_idx = t
        rec.expiry_bar = t + ARMED_BARS
        return True

    @staticmethod
    def _setup(rec: SweepRecord, t: int) -> dict:
        return {
            "direction": rec.direction, "entry": float(rec.entry),
            "stop": float(rec.stop),
            "invalidation": float(rec.invalidation),
            "target": float(rec.target),
            "sweep_idx": rec.sweep_idx,
            "sweep_level": rec.sweep_level,
            "sweep_extreme": rec.sweep_extreme,
            "trigger_idx": rec.trigger_idx,
            "confirm_idx": rec.confirm_idx,
            "retest_idx": t, "atr": float(rec.atr),
            "fvg_top": rec.fvg_top, "fvg_bottom": rec.fvg_bottom,
            "fvg_formed_idx": rec.fvg_formed_idx,
        }

    def to_dict(self) -> dict:
        return {"pending": {str(k): v.to_dict()
                            for k, v in self.pending.items()},
                "tracker": self._tracker.to_dict()}

    @classmethod
    def from_dict(cls, state: dict | None) -> "_Engine":
        eng = cls()
        if type(state) is not dict or not facts_keys_ok(
                state, ("pending", "tracker")) \
                or not facts_clean_r12(state):
            return eng
        pending = state.get("pending")
        if type(pending) is dict and len(pending) <= 64:
            for k, v in pending.items():
                try:
                    if type(k) is not str or str(int(k)) != k:
                        continue
                    key = int(k)
                    rec = SweepRecord.from_dict(v)
                except (TypeError, ValueError, OverflowError):
                    continue  # degenerate record is absent
                # Key IS the sweep bar (judas rule): the same
                # sweep under a mismatched second key emitted
                # twice (round7c).
                if key != rec.sweep_idx or key in eng.pending:
                    continue
                # Epsilon-twin sweep (round11): same extreme
                # respelled a billionth away under a second
                # sweep bar is one sweep, one vote.
                if any(old.direction == rec.direction
                       and abs(old.sweep_level - rec.sweep_level)
                       <= rec.sweep_level * 1e-6
                       for old in eng.pending.values()):
                    continue
                eng.pending[key] = rec
        tracker_state = state.get("tracker")
        if tracker_state is not None:
            try:
                eng._tracker = FVGTracker.from_dict(tracker_state)
            except Exception:  # noqa: BLE001,S110 - corrupt tracker absent
                pass
        return eng


def _to_signal(setup: dict, timestamp) -> GoldenSignal:
    d = setup["direction"]
    sig = GoldenSignal(
        index=setup["retest_idx"], timestamp=timestamp, direction=d,
        score=SLEEVE_BASE_SCORE, kind="turtle_soup",
        factors=["turtle_soup"],
        entry_zone=(setup["entry"], setup["entry"]),
        entry_ref=setup["entry"], invalidation=setup["invalidation"],
        targets=[setup["target"]], atr=setup["atr"])
    sig.live_context = dict(setup)
    return sig


def _arrays(df):
    empty = np.zeros(0)
    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df) or (
                isinstance(df.index, pd.DatetimeIndex) and (
                    df.index.has_duplicates
                    or not df.index.is_monotonic_increasing)):
            return empty, empty, empty, empty
        return tuple(df[k].to_numpy(dtype=float).copy()
                     for k in ("open", "high", "low", "close"))
    except Exception:  # noqa: BLE001 - degenerate absent
        return empty, empty, empty, empty


class TurtleSoupPlaybook(Playbook):
    name = "turtle_soup"
    description = (
        "Failed breakout of a 20-bar extreme: sweep + trigger + "
        "trade-through of the sweep bar's opposite extreme, then a "
        "holding retracement into the rejection-leg FVG — enter at "
        "the FVG near edge"
    )
    live = True  # LIVE (no-shadow owner order 2026-12-10): no
    # re-scoped level restored the edge — the primary either arm
    # (session pool OR fresh HTF zone) is 28 trades, -6.8R,
    # PF 0.47 (H1 9 trades, -4.4R, PF 0.00 / H2 19 trades,
    # -2.5R, PF 0.71); session-only -5.9R PF 0.34, htf-only -0.9R
    # PF 0.86.  The level fix is open work; the playbook trades
    # live while it runs.
    live_threshold = 0.0  # every holding retracement is graded
    context_description = (
        "XAUUSD H1, any session. Entry at the rejection-leg FVG near "
        "edge on a holding retracement; stop beyond the sweep extreme "
        "+/- 0.25 ATR; target 1.5R; invalidation is a close through "
        "the FVG far edge; 48-bar max hold."
    )
    session_scope = "any"
    hunting_ground = HuntingGround()

    def __init__(self) -> None:
        self._engine = _Engine()
        self._processed = -1

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        df = getattr(ctx, "df", None)
        if df is not None and len(df) >= 2 \
                and not frame_spacing_ok(df, 60):
            return []
        o, h, l, c = _arrays(df)
        eng = _Engine()
        out: list[Candidate] = []
        for t in range(len(o)):
            for setup in eng.process(o, h, l, c, t, collect=True):
                sig = _to_signal(setup, df.index[t])
                sim = simulate_exit_stamped(
                    setup["direction"], setup["entry"], setup["stop"],
                    setup["invalidation"], setup["target"],
                    o, h, l, c, t)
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
                thesis = (
                    f"turtle_soup {side} (retest bar {t}): swept "
                    f"20-bar extreme {setup['sweep_level']:.1f} at bar "
                    f"{setup['sweep_idx']} (wick "
                    f"{setup['sweep_extreme']:.1f}), confirmed bar "
                    f"{setup['confirm_idx']}, FVG "
                    f"{setup['fvg_bottom']:.1f}-{setup['fvg_top']:.1f} "
                    f"(formed {setup['fvg_formed_idx']}), entry "
                    f"{setup['entry']:.1f}, stop {setup['stop']:.1f}, "
                    f"target {setup['target']:.1f} ({TARGET_R}R)")
                out.append(Candidate(
                    playbook=self.name, outcome=outcome,
                    base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                    context=dict(setup)))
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
        if snap is None or snap["kind"] != "turtle_soup" \
                or fin(snap["score"]) != SLEEVE_BASE_SCORE:
            return False, "signal is not a turtle_soup setup"
        c = context_of(signal, context)
        if not facts_clean_r12(c) \
                or not facts_bound_r12(c, snap):
            return False, "setup facts carry a secret label"
        need = ("sweep_idx", "trigger_idx", "confirm_idx", "retest_idx",
                "direction", "fvg_formed_idx", "entry", "stop",
                "invalidation", "fvg_top", "fvg_bottom",
                "sweep_level", "sweep_extreme", "target", "atr")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        idx = {k: bar_index(c[k]) for k in
               ("sweep_idx", "trigger_idx", "confirm_idx",
                "retest_idx", "fvg_formed_idx")}
        if any(v is None for v in idx.values()):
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
        if not (idx["sweep_idx"] < idx["fvg_formed_idx"]
                <= idx["confirm_idx"]):
            return False, "FVG must form after the sweep, by confirmation"
        if idx["retest_idx"] != bar_index(snap["index"]):
            return False, "retest bar != signal bar"
        ok, reason = geometry_facts_ok(c, snap["direction"])
        if not ok:
            return ok, reason
        d = snap["direction"]
        top, bottom = fin_pos(c["fvg_top"]), fin_pos(c["fvg_bottom"])
        entry_f, stop_f = fin_pos(c["entry"]), fin_pos(c["stop"])
        inv_f, target_f = fin_pos(c["invalidation"]), \
            fin_pos(c["target"])
        atr_f = fin_pos(c["atr"])
        level_f = fin_pos(c["sweep_level"])
        extreme_f = fin_pos(c["sweep_extreme"])
        near = bottom if d == -1 else top
        far = top if d == -1 else bottom
        if None in (top, bottom, entry_f, stop_f, inv_f,
                    target_f, atr_f, level_f, extreme_f) \
                or top <= bottom \
                or top - bottom < bottom * 1e-6 \
                or top - bottom > bottom * 0.10 \
                or entry_f != near or inv_f != far \
                or (stop_f - extreme_f) * d >= 0 \
                or (level_f - extreme_f) * d <= 0 \
                or (inv_f - stop_f) * d < 0 \
                or abs(inv_f - fin_pos(snap["invalidation"])) \
                > inv_f * 1e-9 \
                or abs(atr_f - fin_pos(snap["atr"])) > atr_f * 1e-9 \
                or abs((target_f - entry_f) * d
                       - TARGET_R * (entry_f - stop_f) * d) \
                > entry_f * 1e-6:
            return False, "FVG facts do not describe this trade"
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
        # The swept level IS the prior LOOKBACK_BARS extreme
        # (round11): a level the bars never printed as their
        # extreme is a forged pool.  Only judged when the
        # sweep bar has a full lookback in frame.
        if idx["sweep_idx"] >= LOOKBACK_BARS:
            try:
                col = "high" if d == -1 else "low"
                prior = [fin_pos(df[col].iloc[i]) for i in range(
                    idx["sweep_idx"] - LOOKBACK_BARS,
                    idx["sweep_idx"])]
            except Exception:  # noqa: BLE001
                prior = [None]
            if any(v is None for v in prior) or level_f != (
                    max(prior) if d == -1 else min(prior)):
                return False, "sweep level is not the prior extreme"
        sweep_ext = bars["high"][0] if d == -1 else bars["low"][0]
        opp = bars["low"][0] if d == -1 else bars["high"][0]
        confirm_hit = bars["low"][2] < opp if d == -1 \
            else bars["high"][2] > opp
        touch = bars["low"][3] <= top and bars["high"][3] >= bottom
        if sweep_ext != extreme_f \
                or (bars["close"][0] - level_f) * d <= 0 \
                or (bars["close"][1] - bars["close"][0]) * d <= 0 \
                or not confirm_hit or not touch \
                or (bars["close"][3] - near) * d < 0:
            return False, "setup bars do not show the turtle chain"
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or type(t) is not int or t < 0 \
                or (len(df) >= 2
                    and not frame_spacing_ok(df, 60)):
            return []
        o, h, l, c = _arrays(df)
        if t >= len(o):
            return []
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            for setup in self._engine.process(
                    o, h, l, c, t2, collect=(t2 == t)):
                out.append(_to_signal(setup, df.index[t2]))
        self._processed = t
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "engine": self._engine.to_dict()}

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        # Exact cursor or reset (round8 slice C): int("99")/
        # int(True) fabricated a skip, junk raised and the base
        # wrapper reset the sane engine beside it.
        _proc = state.get("processed", -1)
        self._processed = _proc if type(_proc) is int \
            and -1 <= _proc <= 10 ** 7 else -1
        self._engine = _Engine.from_dict(state.get("engine"))
        self._engine.pending = {
            k: rec for k, rec in self._engine.pending.items()
            if rec.sweep_idx <= self._processed
            and rec.expiry_bar >= self._processed - 22}
