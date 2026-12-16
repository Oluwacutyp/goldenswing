"""Per-bar feature vectors for the forecaster.

Every feature is a pure function of the ``MarketState`` (and its
attached ``FeatureSet``) at bar ``t`` — the reader and the feature
engine are causal by construction (their own truncation tests prove
prefix stability), so a feature row cannot change when the series is
truncated after ``t``.  No full-sample statistics are computed here:
no global means, no global normalisation.  (Fold-local imputation /
scaling happens inside the model pipelines in walkforward.py.)

The detector's own per-bar opinion (Combo A config — the +25.62%
book from VALIDATION.md) is included as three features: score,
direction, signed score.  ``evaluate()`` is used directly (not
``scan()``), so the opinion is the detector's raw view at the bar,
unfiltered by the scan gap rule.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from ..golden.detector import DetectorConfig, GoldenSwingDetector
from ..reader.state import MarketState
from ._guard import fin as _fin

#: The validated detector configuration (VALIDATION.md): Phase-2
#: flags + combo A families {relstr, volume, phases}.
COMBO_A = frozenset({"relstr", "volume", "phases"})
P2_FLAGS = dict(require_sweep_confirmation=True, daily_veto=True)

_PHASES = ("accumulation", "distribution", "consolidation",
           "manipulation", "expansion_up", "expansion_down",
           "trend_up", "trend_down", "unknown")
_SESSIONS = ("asia", "london", "overlap", "newyork", "off")


def combo_a_config() -> DetectorConfig:
    return DetectorConfig(emit_floor=35.0, golden_threshold=60.0,
                          feature_families=COMBO_A, **P2_FLAGS)


def detector_opinions(states: list[MarketState],
                      detector: GoldenSwingDetector | None = None
                      ) -> pd.DataFrame:
    """The detector's raw per-bar opinion: score (0 when it emits
    nothing at the bar), direction (+1/-1/0), sweep-reversal flag."""
    det = detector or GoldenSwingDetector(combo_a_config())
    n = len(states)
    score = np.zeros(n)
    direction = np.zeros(n, dtype=int)
    is_sweep = np.zeros(n)
    for t, s in enumerate(states):
        try:
            sig = det.evaluate(s)
        except Exception:  # noqa: BLE001,S112 — corrupt state
            continue
        if sig is not None:
            # Bool direction (True in (1, -1)) read as +1 with a
            # sweep flag; an unbounded score passed through.
            # Corrupt opinion = no opinion.
            d = _dir(getattr(sig, "direction", None))
            sc = _clip_fin(getattr(sig, "score", None), 0.0, 100.0)
            if d != 0.0 and np.isfinite(sc):
                score[t] = sc
                direction[t] = int(d)
                is_sweep[t] = 1.0 if getattr(
                    sig, "kind", None) == "sweep_reversal" else 0.0
    return pd.DataFrame({"det_score": score, "det_dir": direction,
                         "det_sweep": is_sweep})


def _age(age: int | None, cap: float) -> float:
    """Normalised age in [0, 1]; unknown age saturates at 1."""
    v = _fin(age)
    if v is None or v < 0:
        return 1.0
    return min(v, cap) / cap


def _clip_fin(value, lo, hi):
    v = _fin(value)
    return float(np.clip(v, lo, hi)) if v is not None else np.nan


def _dir(value) -> float:
    return float(value) if value in (1, -1) \
        and not isinstance(value, (bool, np.bool_)) else 0.0


def _ord(mapping: dict, value, default: float) -> float:
    """Ordinal for a categorical field; unhashable/junk values
    (a list trend crashed dict.get) read as the default."""
    return mapping.get(value, default) \
        if isinstance(value, str) else default


def _pct100(value) -> float:
    """Percentile 0-100 -> [0, 1]; corrupt is absent (NaN),
    never a str-division crash or an unbounded magnitude."""
    v = _fin(value)
    return float(np.clip(v, 0.0, 100.0)) / 100.0 \
        if v is not None else np.nan


def _flag(value) -> float:
    """Exact True only: "yes"/1 are not a reader flag."""
    return 1.0 if value is True else 0.0


def _zone_dist(close, bottom, top) -> float:
    c, b, tp = _fin(close), _fin(bottom), _fin(top)
    if c is None or b is None or tp is None or tp < b \
            or b <= 0 or tp <= 0 or c <= 0:
        return np.inf
    if c > tp:
        return c - tp
    if c < b:
        return b - c
    return 0.0


def _nearest_dist_atr(state: MarketState, direction: int, which: str,
                      cap: float = 5.0) -> float:
    """Distance in ATRs from close to the nearest FVG/OB of the given
    direction (0 when inside it); ``cap`` when none is active."""
    items = state.active_fvgs if which == "fvg" else state.active_obs
    if not isinstance(items, (list, tuple)):
        items = []
    state_idx = _fin(getattr(state, "index", None))
    best = np.inf
    for it in items:
        d = getattr(it, "direction", None)
        # True == 1: a bool direction is not a bullish zone.
        if isinstance(d, (bool, np.bool_)) or d != direction:
            continue
        created = _fin(getattr(it, "created_at", None))
        if created is not None and state_idx is not None \
                and created > state_idx:
            continue  # zone from a future bar: look-ahead
        best = min(best, _zone_dist(
            state.close, getattr(it, "bottom", None),
            getattr(it, "top", None)))
    atr_v = _fin(state.atr)
    if not np.isfinite(best) or atr_v is None or atr_v <= 0:
        return cap
    return min(best / atr_v, cap)


def _nearest_pool(pools, close_v, side):
    """Nearest pool actually ON its named side: a "pool above"
    priced below close read -6 ATR (saturated wrong-side
    distance), and [0] trusted list order over price."""
    if close_v is None or not isinstance(pools, (list, tuple)) \
            or not pools:
        return None
    prices = [_fin(getattr(pl, "price", None)) for pl in pools]
    valid = [v for v in prices if v is not None and (
        v > close_v if side > 0 else v < close_v)]
    return (min(valid) if side > 0 else max(valid)) \
        if valid else None


def build_feature_frame(states: list[MarketState],
                        opinions: pd.DataFrame | None = None,
                        *, as_of=None
                        ) -> pd.DataFrame:
    """One feature row per state.  Row ``t`` aligns with bar ``t``
    (``states[t].index == t`` — the reader's contract).

    ``as_of`` is the decision instant; when given, any state
    dated after it is refused with ValueError (audit P5
    look-ahead guard) — a feature row built from a later state
    must not score as if it were the decision instant.
    """
    if not isinstance(states, (list, tuple)) or any(
            s is None or not hasattr(s, "close")
            or not hasattr(s, "features") for s in states):
        raise ValueError(
            "build_feature_frame: states carry a corrupt entry")
    if as_of is not None:
        from .lookahead import states_cutoff

        states_cutoff(states, as_of)
    if opinions is None:
        opinions = detector_opinions(states)
    if not isinstance(opinions, pd.DataFrame) \
            or len(opinions) != len(states) \
            or opinions.columns.duplicated().any() or not {
            "det_score", "det_dir", "det_sweep"} <= set(
                opinions.columns):
        raise ValueError(
            "detector opinions do not align with states")
    if not opinions.index.equals(pd.RangeIndex(len(states))):
        # Opinions are aligned by their index, never read
        # positionally under shuffled stamps.
        if opinions.index.has_duplicates or set(
                opinions.index) != set(range(len(states))):
            raise ValueError(
                "detector opinions do not align with states")
        opinions = opinions.sort_index()
    rows: list[dict] = []
    for t, s in enumerate(states):
        fs = s.features
        atr_v = _fin(s.atr)
        atr = atr_v if atr_v is not None and atr_v > 0 else np.nan
        r: dict[str, float] = {}

        # ---- reader: structure / trend
        # bias/daily_bias are exactly -1/0/+1 (reader/state);
        # 10**9 passed through as a feature magnitude.
        r["bias"] = _dir(s.bias) if _fin(s.bias) in (-1.0, 0.0, 1.0) \
            else 0.0
        r["trend_ord"] = _ord({"up": 1.0, "down": -1.0}, s.trend, 0.0)
        r["struct_age"] = _age(s.structure_event_age, 150.0)
        ev = s.last_structure_event
        r["last_event_dir"] = _dir(getattr(ev, "direction", None))
        r["last_event_choch"] = 1.0 if getattr(
            ev, "kind", None) == "CHOCH" else 0.0
        since_v = _fin(s.trend_since)
        r["trend_age"] = _age(
            None if since_v is None else t - since_v, 300.0)

        # ---- reader: liquidity / sweeps
        r["sweep_age"] = _age(s.sweep_age, 50.0)
        r["sweep_dir"] = _dir(getattr(s.last_sweep, "direction", None))
        close_v = _fin(s.close)
        if close_v is not None and close_v <= 0:
            close_v = None  # a negative close is no price

        above = _nearest_pool(s.pools_above, close_v, 1)
        below = _nearest_pool(s.pools_below, close_v, -1)
        r["pool_above_atr"] = (
            float(np.clip((above - close_v) / atr, 0.0, 6.0))
            if above is not None and atr == atr else 6.0)
        r["pool_below_atr"] = (
            float(np.clip((close_v - below) / atr, 0.0, 6.0))
            if below is not None and atr == atr else 6.0)

        # ---- reader: displacement
        r["bull_disp_3"] = _clip_fin(s.bull_disp_3, 0.0, 3.0)
        r["bear_disp_3"] = _clip_fin(s.bear_disp_3, 0.0, 3.0)
        r["bull_disp_age"] = _age(s.bull_disp_age, 50.0)
        r["bear_disp_age"] = _age(s.bear_disp_age, 50.0)

        # ---- reader: ICT level proximity
        r["fvg_up_dist"] = _nearest_dist_atr(s, 1, "fvg")
        r["fvg_dn_dist"] = _nearest_dist_atr(s, -1, "fvg")
        r["ob_up_dist"] = _nearest_dist_atr(s, 1, "ob")
        r["ob_dn_dist"] = _nearest_dist_atr(s, -1, "ob")

        # ---- reader: premium/discount + regime
        r["eq_position"] = _clip_fin(s.eq_position, -1.0, 2.0)
        r["zone_premium"] = 1.0 if s.zone == "premium" else 0.0
        r["zone_discount"] = 1.0 if s.zone == "discount" else 0.0
        rh, rl = _fin(s.range_high), _fin(s.range_low)
        # Inverted/non-positive range clipped to range_atr=0 —
        # a fabricated tight range. Corrupt range is absent.
        rng = (rh - rl) / atr if rh is not None \
            and rl is not None and rh > rl > 0 \
            and atr == atr else np.nan
        r["range_atr"] = _clip_fin(rng, 0.0, 30.0)
        r["atr_pct"] = _pct100(s.atr_percentile)
        # Unknown vol regime is absent (imputer), never the
        # fabricated "normal" ordinal.
        r["vol_regime_ord"] = _ord(
            {"compressed": 0.0, "normal": 1.0, "expanded": 2.0},
            s.vol_regime, np.nan)
        r["momentum"] = _clip_fin(s.momentum, -3.0, 3.0)
        r["body_ratio"] = _clip_fin(s.body_ratio, -2.0, 2.0)

        # ---- reader: higher timeframe + sessions
        r["daily_bias"] = _dir(s.daily_bias) \
            if _fin(s.daily_bias) in (-1.0, 0.0, 1.0) else 0.0
        r["daily_trend_ord"] = _ord({"up": 1.0, "down": -1.0}, s.daily_trend, 0.0)
        for sess in _SESSIONS:
            r[f"sess_{sess}"] = 1.0 if s.session == sess else 0.0
        r["killzone"] = 1.0 if s.killzone is True else 0.0
        sh, sl = _fin(s.session_high), _fin(s.session_low)
        if sh is not None and sl is not None and sh > sl > 0 \
                and close_v is not None:
            r["session_pos"] = float(np.clip(
                (close_v - sl) / (sh - sl), -0.5, 1.5))
        else:
            r["session_pos"] = 0.5

        # ---- detector opinion (Combo A)
        r["det_score"] = _clip_fin(opinions["det_score"].iloc[t], 0.0, 100.0)
        r["det_dir"] = _dir(opinions["det_dir"].iloc[t])
        r["det_signed"] = r["det_score"] * r["det_dir"]
        sweep_v = opinions["det_sweep"].iloc[t]
        r["det_sweep"] = 1.0 if _fin(sweep_v) == 1.0 else 0.0

        if fs is not None:
            # Nested feature groups may be None on a corrupt
            # state: absent group = absent features, not a
            # crash that kills the whole frame.
            def _g(name, _fs=fs):
                grp = getattr(_fs, name, None)
                return grp if grp is not None else NS()
            # ---- phases (AMD) — one-hot + age + event direction
            ph = getattr(_g("phase"), "phase", None)
            for p in _PHASES:
                r[f"phase_{p}"] = 1.0 if ph == p else 0.0
            if ph not in _PHASES:
                r["phase_unknown"] = 1.0
            r["phase_age"] = _age(
                getattr(_g("phase"), "phase_age", None), 200.0)
            r["phase_event_dir"] = _dir(
                getattr(_g("phase"), "event_direction", None))

            # ---- combo A: relative strength
            rs = _g("relstr")
            r["rs_available"] = 1.0 if getattr(
                rs, "available", None) is True else 0.0
            r["rs_score"] = _clip_fin(
                getattr(rs, "score", None), -100.0, 100.0) \
                if r["rs_available"] else np.nan
            _silver = getattr(rs, "silver", None) or NS()
            _dollar = getattr(rs, "dollar", None) or NS()
            r["rs_silver_pct"] = _pct100(
                getattr(_silver, "percentile", None))
            r["rs_silver_trend"] = _dir(
                getattr(_silver, "trend", None))
            r["rs_dollar_pct"] = _pct100(
                getattr(_dollar, "percentile", None))
            r["rs_dollar_trend"] = _dir(
                getattr(_dollar, "trend", None))

            # ---- combo A: volume
            v = _g("volume")
            r["vol_available"] = 1.0 if getattr(
                v, "available", None) is True else 0.0
            r["rvol"] = _clip_fin(getattr(v, "rvol", None),
                                  0.0, 5.0) \
                if r["vol_available"] else np.nan
            r["climax"] = _flag(getattr(v, "climax", None))
            r["climax_reversal"] = _dir(
                getattr(v, "climax_reversal", None))
            r["dry_up"] = _flag(getattr(v, "dry_up", None))
            vwap_v = _fin(getattr(v, "vwap", None))
            r["vwap_dist_atr"] = (
                float(np.clip((close_v - vwap_v) / atr, -5.0, 5.0))
                if r["vol_available"] and vwap_v is not None
                and close_v is not None and atr == atr else np.nan)

            # ---- bollinger state
            b = _g("bollinger")
            r["bb_pct_b"] = _clip_fin(
                getattr(b, "pct_b", None), -0.5, 1.5)
            r["bb_bw_pct"] = _pct100(
                getattr(b, "bw_percentile", None))
            r["bb_squeeze"] = _flag(getattr(b, "squeeze", None))
            r["bb_walk"] = _dir(getattr(b, "walk", None))
            r["bb_rejection"] = _dir(getattr(b, "rejection", None))

            # ---- fib / OTE
            f = _g("fib")
            r["in_ote_long"] = _flag(getattr(f, "in_ote_long", None))
            r["in_ote_short"] = _flag(
                getattr(f, "in_ote_short", None))
            r["at_fib"] = _flag(getattr(f, "at_fib", None))
            fib_v = _fin(getattr(f, "nearest_dist_atr", None))
            r["fib_dist_atr"] = (float(np.clip(fib_v, 0.0, 3.0))
                                 if fib_v is not None else 3.0)

            # ---- ichimoku
            i = _g("ichimoku")
            r["ichi_pos"] = _ord(
                {"above": 1.0, "below": -1.0},
                getattr(i, "position", None), 0.0)
            r["ichi_tk"] = _dir(getattr(i, "tk_cross", None))
            r["ichi_cloud_bull"] = _flag(
                getattr(i, "cloud_bullish", None))

            # ---- MTF alignment
            m = _g("mtf")
            r["mtf_alignment"] = _clip_fin(
                getattr(m, "alignment", None), -1.0, 1.0)
            r["mtf_h4_bias"] = _clip_fin(
                getattr(m, "h4_bias", None), -1.0, 1.0)
            r["mtf_d1_bias"] = _clip_fin(
                getattr(m, "d1_bias", None), -1.0, 1.0)

        rows.append(r)

    X = pd.DataFrame(rows)
    X.index = pd.RangeIndex(len(states))
    # Corrupt magnitudes are absent (imputer's job), never an
    # infinite feature the scaler turns into NaN-everywhere.
    return X.replace([np.inf, -np.inf], np.nan)
