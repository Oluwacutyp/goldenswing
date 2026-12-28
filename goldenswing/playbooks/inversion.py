"""InversionPlaybook — FVG inversion retest (ICT/SMC).

Definition (precise, causal, no repainting):

A Fair Value Gap is a support/resistance zone while it holds.  When
price CLOSES through the whole gap, the gap INVERTS: support becomes
resistance (bullish FVG broken down) or resistance becomes support
(bearish FVG broken up).  The entry is the retest of the inverted gap.

Bullish FVG inverted (bearish is the exact mirror):
  1. FVG — a bullish gap [bottom, top] from the FVGTracker (3-bar
     pattern, confirmed on close — the tracker's own detection).
  2. INVERSION — a bar CLOSES below the gap's bottom (through the
     whole gap, not a wick).  The gap is now resistance.  A close
     back above the top before any retest VOIDS the inversion (the
     break failed) — no trade.
  3. RETEST — a LATER bar (strictly after the inversion bar) trades
     into the inverted zone from below (high >= bottom) while its
     close stays below the top (no reclaim).  The retest is the
     entry: price came back to the broken support and was rejected.
  4. ENTRY — on the retest bar's close, at the near edge (the zone
     bottom for the short).  Stop = zone top + 0.25 ATR.
     Invalidation = a close above the zone top (reclaim — the
     inversion failed).  Target = 1.5R fixed (shared exit
     discipline, playbooks/common.py).

One trade per inverted zone.  Zones expire 100 bars after formation
(the tracker's max age).  The registry is the playbook's own: it
snapshots zones from the tracker on confirmation, so inversion /
retest detection never depends on the tracker's lifecycle semantics
(whether a broken zone stays ACTIVE, MITIGATED, or FILLED).

Why this is not fvg_limit: fvg_limit trades the FIRST TOUCH of a
holding gap (limit at the near edge, fill on penetration).  Inversion
trades the RETEST of a BROKEN gap — the opposite condition (the gap
failed first).  A gap is either holding or broken; the two setups
never fire on the same zone state.

Exits: shared discipline (common.py) — stop = invalidation +/- 0.25
ATR, target 1.5R, invalidation exit at close, 48-bar max hold.

VALIDATION (scripts/validate_new_playbooks.py, OANDA XAUUSD H1
2024-10 -> 2026-10, 11987 bars): 1282 trades, 49% win, total R +97.1,
PF 1.11, maxDD -45.3R.  PASSES the iron rule mechanically (PF >=
1.10, R > 0, >= 30 trades) — but MARGINAL and DECAYING: first half
+95.5R, second half +1.6R.  The edge is thin, high-frequency (~1
trade per 9 bars), and fading.  Executes with the standard gate;
treat as the weakest live sleeve and re-validate on the next window
before trusting it further.

WAVE-2 GROUP D VERDICT (2026-12-10, audit §5): the HTF-context
experiment on the same window could not restore H2 (PF >= 1.10 on
both halves, >= 30 trades each — pre-registered in
tests/test_gs_roster_inversion_turtle.py).  Primary arm htf_fresh
(D1+H4 bias agreement + inversion within 24 bars of formation):
313 trades, +21.7R, PF 1.10, H1 +22.8R PF 1.22 / H2 -1.1R PF 0.99.
Diagnostics: htf-only 388 trades, +31.3R, PF 1.12, H2 -9.9R PF 0.93;
fresh-only 1036 trades, +79.1R, PF 1.11, H2 +13.1R PF 1.04; d1-only
569 trades, +24.3R, PF 1.06, H2 -10.9R PF 0.95.  Every gated arm
still fails H2 — the edge is thin and fading, and the HTF-gate fix
is still the open work — but the playbook is LIVE (no-shadow owner
order 2026-12-10: no playbook is turned off for failing a bar;
a failing playbook is fixed, not ruled off), not laddered — no
ladder was tested, none adopted (LADDER_ADOPTED = False).
Per-family measurement on the control (family_measurement): mean
MFE 1.80R, mean MAE 0.80R, target reach 66.3% at 1.0R / 55.4% at
1.5R, median hold 1 bar.  The score was never calibrated OOS
(SCORE_CALIBRATED = False).

FLOOR-AWARE SELECTION (2026-12-12, scripts/floor_repair_replay.py,
real MT5 export 2025-12-01 -> 2026-12-11, $0.24 spread, halves):
the invalidation distance is the gap width (median 0.33x ATR),
so most produced setups die at the geometry floor — 199/624
passed, floor-passing subset +0.143R (n=199, PF 1.24).  Repair
at production: when the gap is inside 0.50x ATR, select the
nearest confirmed swing behind the entry in [0.50, 1.50]x ATR
(common.floor_aware_invalidation), stop beyond it, target 1.5R
of the repaired risk; abstain when no swing qualifies.
Repaired population: 529 produced, all floor-pass, +0.177R
PF 1.30 total +93.8R, halves +0.030/+0.304 — expectancy above
the old floor-passing subset, no dilution.  Entry-at-close was
measured and rejected (-0.078R).  The floor is untouched.
"""
from __future__ import annotations

import numpy as np

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import FrameAtr
from ..v2_confluence.fvg import FVGTracker
from .base import Candidate, EngineContext, Playbook
from .common import (
    FLOOR_MIN_INVALIDATION_ATR,
    STOP_BUFFER_ATR,
    TARGET_R,
    floor_aware_invalidation,
    simulate_exit_stamped,
)
from .killzone_open import nested_facts_ok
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
#: Zone lifetime after formation (bars) — the tracker's max age.
ZONE_MAX_AGE = 100
#: HTF-gate freshness (bars): an inversion counts as "fresh-zone"
#: confluence only when it fires within this many bars of the FVG's
#: formation.  Repo number, not a new one: fvg_midline's
#: CHOCH_FRESH_BARS = 24.
HTF_FRESH_BARS = 24
#: Wave-2 Group D (audit §5): the HTF gate below was an EXPERIMENT,
#: run 2026-12-10 — it did NOT restore H2, so the gate stays an
#: experiment helper, never the live entry.  ``LADDER_ADOPTED``
#: stays False (no ladder without a restored edge);
#: ``SCORE_CALIBRATED`` stays False — the placeholder 60.0 was
#: never calibrated OOS and must not rank against the anchor.
#: The playbook stays LIVE (no-shadow owner order 2026-12-10)
#: while the HTF-gate fix work runs.
LADDER_ADOPTED = False
SCORE_CALIBRATED = False


def _restored_zone(key, v) -> dict | None:
    """A restored registry zone, coherent or absent (round6):
    key IS the formed bar, exact direction, finite positive
    top > bottom, state exactly holding/inverted with the
    inversion bar present iff inverted and after formation.
    Junk restored verbatim bricked live; a key/formed mismatch
    consumed the wrong zone."""
    if type(v) is not dict or not set(v) <= {
            "top", "bottom", "direction", "formed_idx", "state",
            "inversion_idx"} or not facts_keys_ok(
            v, ("top", "bottom", "direction", "formed_idx",
                "state", "inversion_idx")) \
            or not facts_clean_r12(v):
        return None
    formed = bar_index(v.get("formed_idx"))
    try:
        key_i = int(key)
    except (TypeError, ValueError, OverflowError):
        return None
    if isinstance(key, bool) or formed is None or key_i != formed \
            or str(key) != str(formed):
        return None
    d = direction_of(v.get("direction"))
    top, bottom = fin_pos(v.get("top")), fin_pos(v.get("bottom"))
    state = v.get("state")
    inv = v.get("inversion_idx")
    if d == 0 or top is None or bottom is None or top <= bottom \
            or top - bottom < bottom * 1e-6 \
            or top - bottom > bottom * 0.10:
        # Epsilon/foreign-width zone (round10): no FVG is a
        # billionth or a thousand times the price wide.
        return None
    if state == "holding":
        if inv is not None:
            return None
    elif state == "inverted":
        inv = bar_index(inv)
        if inv is None or inv <= formed \
                or inv - formed > ZONE_MAX_AGE:
            return None
    else:
        return None
    return {"top": top, "bottom": bottom, "direction": d,
            "formed_idx": formed, "state": state,
            "inversion_idx": inv}


class _Engine:
    """Streaming inversion detector: own zone registry + inversion state."""

    def __init__(self) -> None:
        self._frame_atr = FrameAtr()  # one Wilder ATR series per frame
        self._tracker = FVGTracker(max_age_bars=ZONE_MAX_AGE)
        # formed_idx -> zone record.  Own registry: never depends on
        # the tracker's lifecycle (a broken gap may leave ACTIVE).
        self.registry: dict[int, dict] = {}
        self.consumed: set[int] = set()  # formed_idx, traded or voided

    def process(self, o, h, l, c, t: int, collect: bool) -> list[dict]:
        out: list[dict] = []
        # The tracker is fed EVERY bar, unconditionally: skipping a
        # bar would leave the tracker with a gap in its index stream
        # (it raises on out-of-order/duplicate indices and marks
        # gap-crossed zones suspect).  Only the inversion/retest
        # evaluation needs ATR.
        for z in self._tracker.on_bar(float(h[t]), float(l[t]), t):
            self.registry[z.formed_idx] = {
                "top": float(z.top), "bottom": float(z.bottom),
                "direction": int(z.direction), "formed_idx": z.formed_idx,
                "state": "holding", "inversion_idx": None}
        for key in list(self.registry):
            if t - self.registry[key]["formed_idx"] > ZONE_MAX_AGE:
                del self.registry[key]
        self.consumed = {k for k in self.consumed
                         if t - k <= ZONE_MAX_AGE}
        a = self._frame_atr.at(h, l, c, t)
        if a <= 0:
            return out
        # Inversion / void / retest, in causal order.
        for key, rec in list(self.registry.items()):
            if key in self.consumed:
                continue
            if rec["state"] == "holding":
                if rec["direction"] == 1 and c[t] < rec["bottom"]:
                    rec["state"] = "inverted"
                    rec["inversion_idx"] = t
                elif rec["direction"] == -1 and c[t] > rec["top"]:
                    rec["state"] = "inverted"
                    rec["inversion_idx"] = t
            elif rec["state"] == "inverted":
                if t <= rec["inversion_idx"]:
                    continue  # retest must come strictly after inversion
                if rec["direction"] == 1:
                    # Broken support is now resistance: retest from
                    # below (touch) without reclaim (close above top).
                    if c[t] > rec["top"]:
                        self.consumed.add(key)  # reclaim: inversion void
                    elif h[t] >= rec["bottom"]:
                        self.consumed.add(key)
                        if collect:
                            setup = self._setup(rec, a, t, -1, h, l)
                            if setup is not None:
                                append_unique_setup(out, setup)
                else:
                    if c[t] < rec["bottom"]:
                        self.consumed.add(key)
                    elif l[t] <= rec["top"]:
                        self.consumed.add(key)
                        if collect:
                            setup = self._setup(rec, a, t, 1, h, l)
                            if setup is not None:
                                append_unique_setup(out, setup)
        return out

    @staticmethod
    def _setup(rec: dict, a: float, t: int, direction: int,
               h, l) -> dict | None:
        # Entry at the near edge (the side price retests from);
        # stop beyond the far edge; invalidation = reclaim close.
        if direction == -1:  # inverted bullish FVG -> short
            entry = rec["bottom"]
            invalidation = rec["top"]
        else:  # inverted bearish FVG -> long
            entry = rec["top"]
            invalidation = rec["bottom"]
        # Floor-aware selection (2026-12-12, measured — see
        # module docstring): the invalidation distance is the
        # gap width, median 0.33x ATR, so most produced setups
        # die at the geometry floor (199/624 passed).  When the
        # gap is too thin, select the nearest confirmed swing
        # behind the entry that clears the floor; abstain when
        # none qualifies.  The floor itself is untouched.
        floor_repair = None
        if (entry - invalidation) * direction \
                < FLOOR_MIN_INVALIDATION_ATR * a:
            structural = floor_aware_invalidation(
                h, l, entry, direction, a, t)
            if structural is None:
                return None
            floor_repair = {
                "invalidation_orig": float(invalidation),
                "invalidation_orig_atr": round(
                    (entry - invalidation) * direction / a, 3),
                "invalidation_structural": float(structural),
                "invalidation_structural_atr": round(
                    (entry - structural) * direction / a, 3),
                "source": "structural_level"}
            invalidation = structural
        stop = invalidation - direction * STOP_BUFFER_ATR * a
        risk = (entry - stop) * direction
        if not np.isfinite(a) or a < entry * 1e-5 \
                or a > entry * 0.05 \
                or risk < entry * 1e-5 \
                or risk > entry * 0.05:
            return None
        return {
            "direction": direction, "entry": float(entry),
            "stop": float(stop), "invalidation": float(invalidation),
            "target": float(entry + TARGET_R * risk * direction),
            "zone_top": rec["top"], "zone_bottom": rec["bottom"],
            "zone_formed_idx": rec["formed_idx"],
            "inversion_idx": rec["inversion_idx"],
            "retest_idx": t, "atr": a,
            "floor_repair": floor_repair,
        }

    def to_dict(self) -> dict:
        return {"registry": {str(k): dict(v)
                             for k, v in self.registry.items()},
                "consumed": sorted(self.consumed),
                "tracker": self._tracker.to_dict()}

    @classmethod
    def from_dict(cls, state: dict | None) -> "_Engine":
        eng = cls()
        if type(state) is not dict or not facts_keys_ok(
                state, ("registry", "consumed", "tracker")) \
                or not facts_clean_r12(state):
            return eng
        raw = state.get("registry", {})
        eng.registry = {}
        if type(raw) is dict and len(raw) <= 512:
            for k, v in raw.items():
                rec = _restored_zone(k, v)
                if rec is None:
                    continue
                # Epsilon-twin zones (round11): the same gap
                # respelled a billionth wider under a second
                # formed bar is one zone, one vote.
                if any(old["direction"] == rec["direction"]
                       and abs(old["top"] - rec["top"])
                       <= rec["top"] * 1e-6
                       and abs(old["bottom"] - rec["bottom"])
                       <= rec["bottom"] * 1e-6
                       for old in eng.registry.values()):
                    continue
                eng.registry[rec["formed_idx"]] = rec
        consumed = state.get("consumed", [])
        eng.consumed = {i for i in map(bar_index, consumed)
                        if i is not None} \
            if type(consumed) in (list, tuple, set) \
            and len(consumed) <= 512 else set()
        tracker_state = state.get("tracker")
        if tracker_state is not None:
            try:
                eng._tracker = FVGTracker.from_dict(tracker_state)
            except Exception:  # noqa: BLE001 - corrupt absent
                eng._tracker = FVGTracker(max_age_bars=ZONE_MAX_AGE)
        return eng


def _to_signal(setup: dict, timestamp) -> GoldenSignal:
    d = setup["direction"]
    sig = GoldenSignal(
        index=setup["retest_idx"], timestamp=timestamp, direction=d,
        score=SLEEVE_BASE_SCORE, kind="inversion",
        factors=["inversion"],
        entry_zone=(setup["entry"], setup["entry"]),
        entry_ref=setup["entry"], invalidation=setup["invalidation"],
        targets=[setup["target"]], atr=setup["atr"])
    sig.live_context = dict(setup)
    return sig


def _arrays(df):
    # Forged/aliased bars absent (round10): string prices,
    # impossible bars, respelled twins or a duplicated clock
    # replaying one bar as new bars never reach the tracker.
    empty = np.zeros(0)
    try:
        import pandas as pd

        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df):
            return empty, empty, empty, empty
        if isinstance(df.index, pd.DatetimeIndex) and (
                df.index.has_duplicates or not df.index.is_monotonic_increasing):
            return empty, empty, empty, empty
        return tuple(df[k].to_numpy(dtype=float).copy()
                     for k in ("open", "high", "low", "close"))
    except Exception:  # noqa: BLE001 - degenerate absent
        return empty, empty, empty, empty


def _htf_bias_series(df, rule: str) -> np.ndarray:
    """Causal HTF bias aligned to the H1 frame: +1 / -1 / 0.

    Bias is the sign of (last completed HTF close - its 20-bar SMA).
    Only COMPLETED HTF bars are used: the bias series is shifted by
    one HTF bar, so the HTF bar containing H1 bar ``t`` (still open
    at ``t``) never informs the bias at ``t``.  Bars before the SMA
    is warm read 0 (no bias), never a forced direction.  Pure
    function of closed bars — no repainting.
    """
    import pandas as pd
    # Close-series read: exact frame/clock and numeric finite
    # closes (a respelled twin or string close is absent);
    # bar-shape soundness is the scan's gate, not bias's.
    try:
        cols = list(df.columns)
        ok = type(df) is pd.DataFrame \
            and cols.count("close") == 1 \
            and df["close"].dtype.kind in "fiu" \
            and bool(np.all(np.isfinite(
                df["close"].to_numpy(dtype=float))))
    except Exception:  # noqa: BLE001 - junk frame
        ok = False
    if type(rule) is not str or rule not in ("1D", "4h") \
            or not ok \
            or not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.has_duplicates \
            or not df.index.is_monotonic_increasing \
            or df.index.hasnans \
            or (len(df) >= 2 and not frame_spacing_ok(df, 60)):
        return np.zeros(0, dtype=int)
    closes = df["close"].resample(rule).last()
    # Calendar gaps (weekends: no H1 bars) resample to NaN HTF closes;
    # a single NaN poisons every 20-bar SMA window it sits in, so the
    # bias would read 0 forever.  Drop empty HTF bars first: the SMA
    # runs over the last 20 TRADING bars of that timeframe.
    closes = closes.dropna()
    sma = closes.rolling(20).mean()
    bias = (closes - sma).apply(
        lambda x: 1 if x > 0 else (-1 if x < 0 else 0))
    bias = bias.shift(1)  # completed bars only
    aligned = bias.reindex(df.index, method="ffill")
    out = aligned.fillna(0).to_numpy(dtype=int)
    # Stale bias (round12): a gap beyond a long weekend means
    # the last completed HTF bar is history, not bias — bars
    # after the gap read 0 until a fresh HTF bar completes.
    if len(df) >= 2:
        gaps = df.index[1:] - df.index[:-1]
        stale = np.flatnonzero(
            gaps > pd.Timedelta(days=4)) + 1
        for start in stale:
            out[start:start + 24] = 0
    return out


def htf_bias_context(df) -> tuple[np.ndarray, np.ndarray]:
    """(D1 bias, H4 bias) per H1 bar, causal (see ``_htf_bias_series``).

    D1/H4 bias agreement with the trade direction is the HTF-context
    half of the audit §5 gate (Paul §7); the H4 clock is the repo's
    bias clock (``reader/session_timeframes.py``: "bias_tf = H4
    always").  The 20-bar SMA is the plain trend read — no record
    settles a bias lookback for this sleeve, so the conservative
    standard window is used and named as such.
    """
    try:
        d1 = _htf_bias_series(df, "1D")
        h4 = _htf_bias_series(df, "4h")
    except Exception:  # noqa: BLE001 - junk frame, no bias
        return np.zeros(0, dtype=int), np.zeros(0, dtype=int)
    try:
        n = len(df)
    except Exception:  # noqa: BLE001 - junk frame
        return np.zeros(0, dtype=int), np.zeros(0, dtype=int)
    if len(d1) != n or len(h4) != n:
        return np.zeros(0, dtype=int), np.zeros(0, dtype=int)
    return d1, h4


def htf_gate(setup: dict, d1_bias: int, h4_bias: int,
             *, mode: str = "htf_fresh") -> bool:
    """HTF-context gate for one inversion setup (audit §5).

    ``mode``: ``"htf"`` (D1 and H4 bias agree with the direction),
    ``"d1"`` (D1 agrees), ``"fresh"`` (inversion within
    ``HTF_FRESH_BARS`` of the zone's formation), ``"htf_fresh"``
    (both — the audit's gate).  Missing setup facts fail closed
    (no gate, no trade).  A zero bias (SMA not warm) never agrees.
    """
    # Exact facts only (play9b): bool/text coercion forged a
    # direction and bias agreement; unknown mode fails closed.
    if type(setup) is not dict or type(mode) is not str \
            or mode not in ("htf", "d1", "fresh", "htf_fresh") \
            or not facts_keys_ok(
                setup, ("direction", "zone_formed_idx",
                        "inversion_idx")) \
            or not facts_clean_r12(setup):
        return False
    d = setup.get("direction")
    _ints = (int, np.int64, np.int32)
    if type(d) not in _ints or int(d) not in (1, -1):
        return False
    d = int(d)
    biases_ok = type(d1_bias) in _ints and type(h4_bias) in _ints \
        and int(d1_bias) in (1, -1, 0) and int(h4_bias) in (1, -1, 0)
    if biases_ok:
        d1_bias, h4_bias = int(d1_bias), int(h4_bias)
    else:
        d1_bias = h4_bias = 0
    if mode == "htf":
        return biases_ok and d1_bias == d and h4_bias == d
    if mode == "d1":
        return biases_ok and d1_bias == d
    formed = setup.get("zone_formed_idx")
    inv = setup.get("inversion_idx")
    if type(formed) not in _ints or type(inv) not in _ints \
            or formed < 0 or inv < 0:
        return False
    fresh = 0 < inv - formed <= HTF_FRESH_BARS
    if mode == "fresh":
        return fresh
    return fresh and biases_ok and d1_bias == d and h4_bias == d


def family_measurement(df, candidates: list) -> dict:
    """Per-family measurement (audit §5c): MFE/MAE + target reach.

    For each resolved candidate, MFE/MAE are the max favourable /
    adverse excursions in R between entry and exit (risk from the
    candidate's own entry/stop), and target reach is the share of
    trades whose MFE reached 1.0R / 1.5R.  The next decay is caught
    by this measurement, not by a trader noticing H2 went flat.
    """
    import numpy as np

    _, h, l, c = _arrays(df)
    if len(c) == 0:
        return {"trades": 0, "mean_mfe_r": 0.0,
                "median_mfe_r": 0.0, "mean_mae_r": 0.0,
                "median_mae_r": 0.0, "target_reach_1r": 0.0,
                "target_reach_1_5r": 0.0, "mean_hold_bars": 0.0,
                "median_hold_bars": 0.0}
    mfes: list[float] = []
    maes: list[float] = []
    holds: list[int] = []
    reach_1r = 0
    reach_1_5r = 0
    if type(candidates) not in (list, tuple):
        candidates = []
    seen_ids, seen_keys = set(), set()
    for cand in candidates[:10000]:
        if id(cand) in seen_ids:
            continue  # aliased candidate is one trade
        seen_ids.add(id(cand))
        s = getattr(cand, "context", None)
        if type(s) is not dict or not facts_clean_r12(s):
            continue
        entry, stop = fin_pos(s.get("entry")), fin_pos(
            s.get("stop"))
        d = s.get("direction")
        if entry is None or stop is None \
                or type(d) is not int or d not in (1, -1):
            continue
        risk = (entry - stop) * d
        if risk < entry * 1e-5 or risk > entry * 0.05:
            continue
        t = getattr(cand, "entry_index", None)
        e = getattr(cand, "exit_index", None)
        if type(t) is not int or type(e) is not int or t < 0:
            continue
        if e <= t or e >= len(c):
            continue
        key = (t, e, d, entry, stop)
        if key in seen_keys or not c[t] * 0.5 <= entry <= c[t] * 2.0:
            continue
        seen_keys.add(key)
        seg_h = h[t + 1:e + 1]
        seg_l = l[t + 1:e + 1]
        if d == 1:
            mfe = (float(np.max(seg_h)) - entry) / risk
            mae = (entry - float(np.min(seg_l))) / risk
        else:
            mfe = (entry - float(np.min(seg_l))) / risk
            mae = (float(np.max(seg_h)) - entry) / risk
        mfes.append(mfe)
        maes.append(mae)
        holds.append(e - t)
        if mfe >= 1.0:
            reach_1r += 1
        if mfe >= 1.5:
            reach_1_5r += 1
    n = len(mfes)
    return {
        "trades": n,
        "mean_mfe_r": float(np.mean(mfes)) if n else 0.0,
        "median_mfe_r": float(np.median(mfes)) if n else 0.0,
        "mean_mae_r": float(np.mean(maes)) if n else 0.0,
        "median_mae_r": float(np.median(maes)) if n else 0.0,
        "target_reach_1r": reach_1r / n if n else 0.0,
        "target_reach_1_5r": reach_1_5r / n if n else 0.0,
        "mean_hold_bars": float(np.mean(holds)) if n else 0.0,
        "median_hold_bars": float(np.median(holds)) if n else 0.0,
    }


class InversionPlaybook(Playbook):
    name = "inversion"
    description = (
        "Broken FVG flips support <-> resistance; enter on the first "
        "retest of the inverted gap"
    )
    live = True  # LIVE (no-shadow owner order 2026-12-10): the
    # HTF gate did not restore H2 — the primary htf_fresh arm is
    # 313 trades, +21.7R, PF 1.10 full but H2 -1.1R PF 0.99
    # (H1 +22.8R PF 1.22); htf-only H2 -9.9R PF 0.93; fresh-only H2
    # +13.1R PF 1.04; d1-only H2 -10.9R PF 0.95.  Control H2 was
    # +1.6R PF 1.00.  The fix work (HTF gate) is open; the
    # playbook trades live while it runs.
    live_threshold = 0.0  # every inversion retest is graded
    context_description = (
        "XAUUSD H1, any session. Entry at the inverted gap's near edge; "
        "stop beyond the far edge +/- 0.25 ATR; target 1.5R; "
        "invalidation is a reclaim close through the far edge; "
        "48-bar max hold."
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
                    f"inversion {side} (retest bar {t}): gap "
                    f"{setup['zone_bottom']:.1f}-{setup['zone_top']:.1f} "
                    f"(formed {setup['zone_formed_idx']}) inverted at "
                    f"bar {setup['inversion_idx']}, retest entry "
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
        if snap is None or snap["kind"] != "inversion" \
                or fin(snap["score"]) != SLEEVE_BASE_SCORE:
            return False, "signal is not an inversion setup"
        c = context_of(signal, context)
        if not facts_clean_r12(c) \
                or not facts_bound_r12(c, snap):
            return False, "setup facts carry a secret label"
        need = ("zone_formed_idx", "inversion_idx", "retest_idx",
                "direction", "zone_top", "zone_bottom", "entry",
                "stop", "invalidation", "target", "atr")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        formed = bar_index(c["zone_formed_idx"])
        inversion = bar_index(c["inversion_idx"])
        retest = bar_index(c["retest_idx"])
        if None in (formed, inversion, retest):
            return False, "degenerate setup facts"
        # Strict ordering + zone max age (round11): the engine
        # inverts strictly after formation and deletes zones
        # past ZONE_MAX_AGE — a formed==inversion or stale
        # retest fact describes a zone that never lived.
        if not formed < inversion < retest \
                or inversion - formed > ZONE_MAX_AGE \
                or retest - formed > ZONE_MAX_AGE:
            return False, "zone < inversion < retest ordering"
        if retest != bar_index(snap["index"]):
            return False, "retest bar != signal bar"
        ok, reason = geometry_facts_ok(c, snap["direction"])
        if not ok:
            return ok, reason
        # Zone facts bound to signal + bars (round10): entry
        # the near edge, invalidation at/beyond the far edge,
        # stop beyond it, target 1.5R, ATR the signal's own;
        # inversion bar closed through, retest touched the
        # near edge without reclaiming the far.
        d = snap["direction"]
        top, bottom = fin_pos(c["zone_top"]), fin_pos(c["zone_bottom"])
        entry_f, stop_f = fin_pos(c["entry"]), fin_pos(c["stop"])
        inv_f, target_f = fin_pos(c["invalidation"]), \
            fin_pos(c["target"])
        atr_f = fin_pos(c["atr"])
        near = bottom if d == -1 else top
        far = top if d == -1 else bottom
        if None in (top, bottom, entry_f, stop_f, inv_f,
                    target_f, atr_f) or top <= bottom \
                or top - bottom < bottom * 1e-6 \
                or top - bottom > bottom * 0.10 \
                or entry_f != near or (inv_f - far) * d > 0 \
                or (inv_f - stop_f) * d < 0 \
                or abs(inv_f - fin_pos(snap["invalidation"])) \
                > inv_f * 1e-9 \
                or abs(atr_f - fin_pos(snap["atr"])) > atr_f * 1e-9 \
                or abs((target_f - entry_f) * d
                       - TARGET_R * (entry_f - stop_f) * d) \
                > entry_f * 1e-6:
            return False, "zone facts do not describe this trade"
        if not nested_facts_ok(c, d, entry_f, stop_f, target_f):
            return False, "nested setup facts incoherent"
        df = getattr(ctx, "df", None)
        if df is not None and len(df) >= 2 \
                and not frame_spacing_ok(df, 60):
            return False, "signal frame is not the H1 clock"
        try:
            cols = list(df.columns)
            bars = {k: [fin_pos(df[k].iloc[i])
                        for i in (inversion, retest)]
                    for k in ("high", "low", "close")}
        except Exception:  # noqa: BLE001 - unreadable bars
            return False, "setup bars unreadable"
        if any(cols.count(k) != 1
               for k in ("high", "low", "close")) \
                or any(v is None for vs in bars.values()
                       for v in vs) \
                or (bars["close"][0] - near) * d <= 0 \
                or (bars["close"][1] - far) * d < 0 \
                or (d == -1 and bars["high"][1] < near) \
                or (d == 1 and bars["low"][1] > near):
            return False, "setup bars do not show inversion/retest"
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
        self._engine.registry = {
            k: rec for k, rec in self._engine.registry.items()
            if rec["formed_idx"] <= self._processed
            and (rec["inversion_idx"] is None
                 or rec["inversion_idx"] <= self._processed)
            and self._processed - rec["formed_idx"]
            <= ZONE_MAX_AGE}
        self._engine.consumed = {
            k for k in self._engine.consumed
            if k <= self._processed}
