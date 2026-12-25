"""Paul-bot setup types composed as hierarchy shapes (setups lane
2026-12-14).

Owner shared the Goldhunter Paul bot's setup taxonomy as INPUT
(seed, not orders): M15 RBS + H4, M15 QM + DAILY, Fresh levels
HTF + POC, M15 leftshoulder + H4, RETEST leftshoulder + HTF,
Fresh levels HTF, QM H4/D.  QM M15+daily already exists
(qm_m15_daily / qm_m15_daily_hier); the rest are built here as
setup collectors on the measured hierarchy pipeline (HTF bias ->
setup -> LTF trigger, sequenced; scripts/paul_setups_variants.py
is the predeclared measurement).  Only shapes meeting the wire
rule (exp > 0, both halves > 0, n >= 30) are registered live;
dead shapes stay named in the lane record, never wired.

Definitions (causal, fractal swings w=2 confirmed +2 bars):
- RBS/SBR flip: M15 swing level broken by a close beyond
  level +/- 0.1 ATR, first retest touch of the flipped level
  holding (close back on the break side) = setup; stop beyond
  level -/+ 0.5 ATR.
- Fresh HTF level: H4/D1 swing level never touched since
  formation; first M15 touch with rejection close = setup
  against the level; stop beyond level +/- 0.5 M15 ATR.
  POC variant additionally requires the level within 0.5 M15
  ATR of the trailing 200-bar M15 volume POC at the touch.
- Left shoulder: H&S sequence LS -> neck -> head beyond LS ->
  neck2; first return touch of the LS level = short setup
  (inverse mirror long); stop beyond LS +/- 0.5 ATR.  Retest
  variant = the SECOND touch after a first rejection.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..live.atr import atr_series
from .hierarchy import _F, _frame_sound, _HierarchyBase
from .owner_method import swings
from .signal_sanity import (
    bar_index,
    context_of,
    fin,
    fin_pos,
    snapshot_signal,
)
from .sweep_reversal import facts_bound_r12, facts_clean_r12, secret_text_r12


def _sound(f, want_tf=None) -> bool:
    """A Paul collector frame: sound OHLC arrays that ARE
    the df bars, strictly increasing times, median spacing
    actually the labelled TF (a mislabelled HTF level frame
    is lookahead; forged arrays disagreeing with the df
    minted levels from bars never contained, round8)."""
    # Exact frame type (reader14c): a subclass property could
    # answer honest arrays to the sound check and forged
    # arrays to the collector (callback TOCTOU).
    if type(f) is not _F or not _frame_sound(f, want_tf):
        return False
    return len(f.c) > 60


_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)


def _setup_ok(end, d, stop, price) -> bool:
    if type(end) is not pd.Timestamp or pd.isna(end) \
            or end.tzinfo is None \
            or type(d) not in _EXACT_NUMBERS:
        return False
    try:
        d_f = float(d)
    except OverflowError:  # huge int absent (round12)
        return False
    if d_f not in (1.0, -1.0):
        return False
    d = int(d_f)
    vals = []
    for v in (stop, price):
        if type(v) not in _EXACT_NUMBERS:
            return False
        try:
            fv = float(v)
        except OverflowError:
            return False
        if not math.isfinite(fv) or not 0 < fv <= 10 ** 7:
            return False
        vals.append(fv)
    # Gold-scale, bounded stop distance (round10/reader14c):
    # a foreign-scale price (150 JPY/silver scale, 610000
    # XAUJPY scale) or a stop at 1.0 under a 4000 entry
    # fabricated the setup geometry on a gold desk.
    return bool(vals[0] and 250.0 <= vals[1] <= 25000.0
                and (vals[1] - vals[0]) * d >= vals[1] * 1e-5
                and abs(vals[1] - vals[0]) <= vals[1] * 0.2)


def rbs_setups(m15):
    """M15 resistance-becomes-support / support-becomes-
    resistance flip retests."""
    if not _sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    out, used = [], set()
    for idx, level, kind in swings(h, lo):
        d = int(kind)  # swing high broken up = long RBS
        start = idx + 2
        if start >= len(c) or not np.isfinite(atr[start]):
            continue
        brk = None
        for k in range(start, min(len(c), start + 96)):
            if not np.isfinite(atr[k]) or atr[k] <= 0:
                brk = None
                break  # corrupt bar: flip state unknowable
            if (c[k] - level) * d > 0.1 * atr[k]:
                brk = k
                break
            if (c[k] - level) * d < -1.0 * atr[k]:
                break  # level defended, no flip
        if brk is None:
            continue
        for k in range(brk + 1, min(len(c), brk + 97)):
            if not np.isfinite(atr[k]) or atr[k] <= 0:
                break
            if (c[k] - level) * d < -0.5 * atr[k]:
                break  # flip failed before retest
            touched = lo[k] <= level + 0.25 * atr[k] if d > 0 \
                else h[k] >= level - 0.25 * atr[k]
            if touched and (c[k] - level) * d > 0:
                key = (round(float(level), 2), d)
                stop = float(level - d * 0.5 * atr[k])
                if key not in used and np.isfinite(atr[k]) \
                        and atr[k] > 0 \
                        and _setup_ok(m15.end[k], d, stop, c[k]):
                    used.add(key)
                    out.append((m15.end[k], d, stop, float(c[k])))
                break
    return sorted(out)


def _poc_series(m15):
    c = m15.c
    vol = None
    if any(list(m15.df.columns).count(col) > 1
           for col in ("tick_volume", "volume")):
        # Duplicate volume columns (reader14c): ambiguous
        # volume is absent POC, never the other column and
        # never fabricated unit volume.
        return np.full(len(c), np.nan)
    for col in ("tick_volume", "volume"):
        if list(m15.df.columns).count(col) != 1:
            continue
        raw = m15.df[col]
        if pd.api.types.is_bool_dtype(raw.dtype) \
                or pd.api.types.is_complex_dtype(raw.dtype) \
                or not pd.api.types.is_numeric_dtype(raw.dtype):
            # Junk volume present is absent POC, never
            # fabricated unit volume (round8).
            return np.full(len(c), np.nan)
        vol = raw.to_numpy(float)
        if vol.shape != c.shape or not np.isfinite(vol).all() \
                or (vol < 0).any():
            return np.full(len(c), np.nan)
        break
    if vol is None:
        vol = np.ones(len(c))
    poc = np.full(len(c), np.nan)
    for i in range(200, len(c)):
        seg_c, seg_v = c[i - 200:i], vol[i - 200:i]
        if not (np.isfinite(seg_c).all()
                and np.isfinite(seg_v).all()) \
                or (seg_v < 0).any() or float(seg_v.sum()) <= 0 \
                or float(seg_c.max()) <= float(seg_c.min()):
            continue
        bins = np.linspace(seg_c.min(), seg_c.max(), 51)
        idx = np.clip(np.digitize(seg_c, bins) - 1, 0, 49)
        w = np.bincount(idx, weights=seg_v, minlength=50)
        if np.isfinite(w).all():
            poc[i] = (bins[w.argmax()] + bins[w.argmax() + 1]) / 2
    return poc


def fresh_level_setups(fr, poc_confluence: bool = False,
                       poc_magnet: bool = False):
    """First touch of a fresh (untouched since formation) H4/D1
    swing level on M15, rejection close, trade against level."""
    if type(poc_confluence) is not bool \
            or type(poc_magnet) is not bool \
            or type(fr) is not dict:
        return []
    fr = {k: fr[k] for k in ("M15", "H4", "D1") if k in fr}
    m15 = fr.get("M15")
    if m15 is None or not _sound(m15, "M15"):
        return []
    atr = atr_series(m15.h, m15.lo, m15.c)
    poc = _poc_series(m15) if (poc_confluence or poc_magnet) \
        else None
    out, used = [], set()
    for tf in ("H4", "D1"):
        f = fr.get(tf)
        if f is None or not _sound(f, tf):
            continue
        for idx, level, kind in swings(f.h, f.lo):
            # resistance (swing high) -> short on first touch
            d = -int(kind)
            confirm_end = f.end[idx + 2] if idx + 2 < len(f.c) \
                else None
            if confirm_end is None:
                continue
            a = int(np.searchsorted(m15.end, confirm_end,
                                    side="right"))
            if a >= len(m15.c):
                continue
            # A touch between the swing bar and its
            # confirmation already spent the level: searching
            # only after confirmation called it fresh (play6b).
            pre = int(np.searchsorted(m15.end, f.end[idx],
                                      side="right"))
            pre_h, pre_lo = m15.h[pre:a], m15.lo[pre:a]
            pre_atr = atr[pre:a]
            if len(pre_atr) and not np.isfinite(pre_atr).all():
                continue
            if len(pre_h) and ((pre_h >= level - 0.1 * pre_atr)
                               if d < 0 else
                               (pre_lo <= level
                                + 0.1 * pre_atr)).any():
                continue
            # Freshness is only knowable if M15 coverage starts
            # at/before the level confirmed: a frame starting
            # later cannot prove the level was never touched.
            if m15.end[0] - pd.Timedelta(minutes=15) > confirm_end:
                continue
            seg_h, seg_lo = m15.h[a:], m15.lo[a:]
            if d < 0:
                hit = np.argmax(seg_h >= level - 0.1 * atr[a:])
                touched = bool(len(seg_h)
                               and seg_h[hit] >= level
                               - 0.1 * atr[a + hit])
            else:
                hit = np.argmax(seg_lo <= level + 0.1 * atr[a:])
                touched = bool(len(seg_lo)
                               and seg_lo[hit] <= level
                               + 0.1 * atr[a + hit])
            if not touched:
                continue
            k = a + int(hit)
            if not np.isfinite(atr[a:k + 1]).all() \
                    or not np.isfinite(atr[k]) or atr[k] <= 0:
                continue  # an earlier touch may have been spent
            # rejection: close back away from the level, in the
            # trade-direction half of the bar
            rng = max(m15.h[k] - m15.lo[k], 1e-12)
            pos = (m15.c[k] - m15.lo[k]) / rng
            if (m15.c[k] - level) * d <= 0:
                continue  # closed through: break, not rejection
            if d < 0 and pos > 0.5:
                continue
            if d > 0 and pos < 0.5:
                continue
            if poc_magnet:
                # Approach 2 (declared after approach 1 produced
                # n=1: level within 0.5 ATR of POC is near-empty
                # in our data, median distance 5.2 ATR): POC as
                # magnet — trailing POC in the trade direction
                # within 3 ATR of the level.
                if not np.isfinite(poc[k]) \
                        or not 0 < (poc[k] - level) * d \
                        <= 3.0 * atr[k]:
                    continue
            elif poc is not None and (not np.isfinite(poc[k])
                                      or abs(level - poc[k])
                                      > 0.5 * atr[k]):
                continue
            # Same level on H4 and D1 is one level, one vote.
            key = (round(float(level), 2), d)
            stop = float(level - d * 0.5 * atr[k])
            if key in used or not _setup_ok(m15.end[k], d, stop,
                                            m15.c[k]):
                continue
            used.add(key)
            out.append((m15.end[k], d, stop, float(m15.c[k])))
    return sorted(out)


def left_shoulder_setups(m15, retest: bool = False):
    """H&S left-shoulder level return (first touch, or second
    touch after a first rejection for the retest variant)."""
    if not _sound(m15, "M15") or type(retest) is not bool:
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out, used = [], set()
    for s in range(len(sw) - 3):
        (i_ls, ls, k_ls), (_i_n1, _n1, k_n1), (i_hd, hd, k_hd), \
            (i_n2, _n2, k_n2) = sw[s:s + 4]
        if not (k_ls == k_hd == -k_n1 == -k_n2):
            continue
        d = -int(k_ls)  # LS high -> short on return
        if not np.isfinite(atr[i_hd]) or atr[i_hd] <= 0 \
                or (hd - ls) * (-d) < 0.25 * atr[i_hd]:
            continue  # head must exceed left shoulder
        if i_n2 - i_ls > 160:
            continue
        touches = []
        for k in range(i_n2 + 2, min(len(c), i_n2 + 130)):
            if (c[k] - hd) * (-d) > 0:
                break  # head taken out: structure dead
            touched = h[k] >= ls - 0.25 * atr[k] if d < 0 \
                else lo[k] <= ls + 0.25 * atr[k]
            if touched and (c[k] - ls) * d > 0:
                # A retest is a second ARRIVAL: price must
                # leave the level between touches, not merely
                # sit on it for three bars (play6b).
                left = not touches or any(
                    not (h[j] >= ls - 0.25 * atr[j] if d < 0
                         else lo[j] <= ls + 0.25 * atr[j])
                    for j in range(touches[-1] + 1, k))
                if left and (not touches
                             or k > touches[-1] + 2):
                    touches.append(k)
                if len(touches) >= 2:
                    break
        want = 2 if retest else 1
        if len(touches) < want:
            continue
        k = touches[want - 1]
        key = (round(float(ls), 2), d, want)
        stop = float(ls - d * 0.5 * atr[k]) \
            if np.isfinite(atr[k]) else float("nan")
        if key in used or not np.isfinite(atr[k]) \
                or atr[k] <= 0 \
                or not _setup_ok(m15.end[k], d, stop, c[k]):
            continue
        used.add(key)
        out.append((m15.end[k], d, stop, float(c[k])))
    return sorted(out)


class _PaulBase(_HierarchyBase):
    """Hierarchy pipeline with a Paul setup collector."""

    paul_shape = ""

    def _setups(self, fr):
        if type(fr) is not dict or fr.get("M15") is None \
                or type(self.paul_shape) is not str:
            return []
        if self.paul_shape == "rbs":
            return rbs_setups(fr["M15"])
        if self.paul_shape == "fresh":
            return fresh_level_setups(fr)
        if self.paul_shape == "fresh_poc":
            return fresh_level_setups(fr, poc_confluence=True)
        if self.paul_shape == "left_shoulder":
            return left_shoulder_setups(fr["M15"])
        if self.paul_shape == "left_shoulder_retest":
            return left_shoulder_setups(fr["M15"], retest=True)
        return []

    def candidates(self, ctx):
        if self._fr.get("M15") is None:
            return []
        return super().candidates(ctx)

    def check_live_signal(self, signal, ctx, context=None):
        """Paul gate (round11): the hierarchy gate binds
        kind/direction/geometry/evidence but never read the
        signal's score, ATR, bar or stamp — a score-999,
        atr-0, future-bar signal verified as a Paul setup.
        Sleeve score is the documented 60.0 placeholder, on
        the signal and in its facts."""
        if signal is None:
            return super().check_live_signal(signal, ctx, context)
        snap = snapshot_signal(signal)
        if snap is None or fin(snap["score"]) != 60.0:
            return False, "signal is not a paul sleeve setup"
        entry = fin_pos(snap["entry_ref"])
        atr = fin_pos(snap["atr"])
        index = bar_index(snap["index"])
        factors = snap["factors"]
        zone = snap["entry_zone"]
        if entry is None or atr is None or index is None \
                or atr > entry * 0.05 or atr < entry * 1e-5 \
                or snap["timestamp"] is None \
                or type(factors) not in (list, tuple) \
                or len(factors) > 32 or any(
                    type(f) is not str or secret_text_r12(f)
                    for f in factors) \
                or type(zone) not in (list, tuple) \
                or len(zone) != 2 \
                or fin_pos(zone[0]) is None \
                or fin_pos(zone[1]) is None \
                or not zone[0] <= entry <= zone[1]:
            return False, "paul signal bar/geometry degenerate"
        df = getattr(ctx, "df", None) if ctx is not None else None
        if df is not None:
            try:
                if index >= len(df) \
                        or df.index[index] != snap["timestamp"]:
                    return False, "paul signal bar != chart bar"
            except Exception:  # noqa: BLE001 - unreadable chart
                return False, "paul signal bar unreadable"
        facts = context_of(signal, context)
        if not facts_clean_r12(facts) \
                or not facts_bound_r12(facts, snap):
            return False, "paul setup facts carry a secret/twin"
        if "score" in facts and fin(facts["score"]) != 60.0:
            return False, "paul score fact != sleeve score"
        if "score_kind" in facts and facts["score_kind"] \
                != "sleeve_placeholder":
            return False, "paul score kind degenerate"
        return super().check_live_signal(signal, ctx, context)


class RbsHaHierPlaybook(_PaulBase):
    name = "rbs_ha_hier"
    shape = "paul_rbs"
    paul_shape = "rbs"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = ("hierarchy HA +0.232R PF 1.48 n=51 halves "
                "+0.392/+0.078; solo -0.039R (setups lane)")
    description = ("M15 RBS/SBR flip retest in H4 Heikin Ashi "
                   "bias + M5 HA trigger sequence")
    context_description = (
        "M5 clock. Without threaded M15/H4/D1 frames it "
        "produces nothing.")


class LeftShoulderH4M1Playbook(_PaulBase):
    name = "left_shoulder_h4_m1"
    shape = "paul_left_shoulder"
    paul_shape = "left_shoulder"
    bias_kind = "h4_ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.028R PF 1.047 n=66 halves +0.018/+0.039 wire=pass (stale-fill number superseded)'
    description = ("M15 H&S left-shoulder level return in H4 "
                   "EMA200 bias + M1 BOS trigger sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class FreshLevelH4Playbook(_PaulBase):
    name = "fresh_level_h4"
    shape = "paul_fresh"
    paul_shape = "fresh"
    bias_kind = "h4_ema"
    trigger_kind = "setup_close"
    measured = ("hierarchy H4 EMA200 causal remeasure "
                "2026-12-16 +0.055R PF 1.094 n=28 halves "
                "-0.122/+0.232 wire=FAIL (pre-play6b +0.155R "
                "superseded: 4 trades were levels touched "
                "before confirmation, not fresh)")
    description = ("Fresh HTF (H4/D1) level first-touch "
                   "rejection on M15 inside H4 EMA200 bias")
    context_description = (
        "M5 clock. Without threaded M15/H4/D1 frames it "
        "produces nothing.")


class LeftShoulderRetestCounterM1Playbook(_PaulBase):
    name = "left_shoulder_retest_counter_m1"
    shape = "paul_left_shoulder_retest"
    paul_shape = "left_shoulder_retest"
    bias_kind = "ema_counter"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.148R PF 0.773 n=38 halves -0.063/-0.234 wire=FAIL (stale-fill number superseded)'
    description = ("M15 left-shoulder retest (second touch) "
                   "against D1+H4 EMA200 bias + M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")
