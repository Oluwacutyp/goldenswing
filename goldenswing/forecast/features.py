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
        sig = det.evaluate(s)
        if sig is not None:
            # Bool direction (True in (1, -1)) read as +1 with a
            # sweep flag; an unbounded score passed through.
            # Corrupt opinion = no opinion.
            d = _dir(getattr(sig, "direction", None))
            sc = _clip_fin(getattr(sig, "score", None), 0.0, 100.0)
            if d != 0.0 and np.isfinite(sc):
                score[t] = sc
                direction[t] = int(d)
                is_sweep[t] = 1.0 \
                    if sig.kind == "sweep_reversal" else 0.0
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
    if c is None or b is None or tp is None or tp < b:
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
    best = np.inf
    for it in items or []:
        if getattr(it, "direction", None) != direction:
            continue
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
    if close_v is None or not pools:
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
    if as_of is not None:
        from .lookahead import states_cutoff

        states_cutoff(states, as_of)
    if opinions is None:
        opinions = detector_opinions(states)
    if len(opinions) != len(states) \
            or opinions.columns.duplicated().any() or not {
            "det_score", "det_dir", "det_sweep"} <= set(
                opinions.columns):
        raise ValueError(
            "detector opinions do not align with states")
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
        r["last_event_dir"] = _dir(ev.direction) if ev else 0.0
        r["last_event_choch"] = 1.0 if ev and ev.kind == "CHOCH" else 0.0
        since_v = _fin(s.trend_since)
        r["trend_age"] = _age(
            None if since_v is None else t - since_v, 300.0)

        # ---- reader: liquidity / sweeps
        r["sweep_age"] = _age(s.sweep_age, 50.0)
        r["sweep_dir"] = _dir(s.last_sweep.direction) if s.last_sweep else 0.0
        close_v = _fin(s.close)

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
        rng = (rh - rl) / atr if rh is not None \
            and rl is not None and atr == atr else np.nan
        r["range_atr"] = _clip_fin(rng, 0.0, 30.0)
        r["atr_pct"] = _pct100(s.atr_percentile)
        r["vol_regime_ord"] = _ord(
            {"compressed": 0.0, "normal": 1.0, "expanded": 2.0},
            s.vol_regime, 1.0)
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
        if sh is not None and sl is not None and sh > sl \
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
            # ---- phases (AMD) — one-hot + age + event direction
            ph = fs.phase.phase
            for p in _PHASES:
                r[f"phase_{p}"] = 1.0 if ph == p else 0.0
            if ph not in _PHASES:
                r["phase_unknown"] = 1.0
            r["phase_age"] = _age(fs.phase.phase_age, 200.0)
            r["phase_event_dir"] = _dir(fs.phase.event_direction)

            # ---- combo A: relative strength
            rs = fs.relstr
            r["rs_available"] = 1.0 if rs.available is True else 0.0
            r["rs_score"] = _clip_fin(rs.score, -100.0, 100.0) \
                if rs.available is True else np.nan
            r["rs_silver_pct"] = _pct100(rs.silver.percentile)
            r["rs_silver_trend"] = _dir(rs.silver.trend)
            r["rs_dollar_pct"] = _pct100(rs.dollar.percentile)
            r["rs_dollar_trend"] = _dir(rs.dollar.trend)

            # ---- combo A: volume
            v = fs.volume
            r["vol_available"] = 1.0 if v.available is True else 0.0
            r["rvol"] = _clip_fin(v.rvol, 0.0, 5.0) \
                if v.available is True else np.nan
            r["climax"] = _flag(v.climax)
            r["climax_reversal"] = _dir(v.climax_reversal)
            r["dry_up"] = _flag(v.dry_up)
            vwap_v = _fin(v.vwap)
            r["vwap_dist_atr"] = (
                float(np.clip((close_v - vwap_v) / atr, -5.0, 5.0))
                if v.available is True and vwap_v is not None
                and close_v is not None and atr == atr else np.nan)

            # ---- bollinger state
            b = fs.bollinger
            r["bb_pct_b"] = _clip_fin(b.pct_b, -0.5, 1.5)
            r["bb_bw_pct"] = _pct100(b.bw_percentile)
            r["bb_squeeze"] = _flag(b.squeeze)
            r["bb_walk"] = _dir(b.walk)
            r["bb_rejection"] = _dir(b.rejection)

            # ---- fib / OTE
            f = fs.fib
            r["in_ote_long"] = _flag(f.in_ote_long)
            r["in_ote_short"] = _flag(f.in_ote_short)
            r["at_fib"] = _flag(f.at_fib)
            fib_v = _fin(f.nearest_dist_atr)
            r["fib_dist_atr"] = (float(np.clip(fib_v, 0.0, 3.0))
                                 if fib_v is not None else 3.0)

            # ---- ichimoku
            i = fs.ichimoku
            r["ichi_pos"] = _ord(
                {"above": 1.0, "below": -1.0}, i.position, 0.0)
            r["ichi_tk"] = _dir(i.tk_cross)
            r["ichi_cloud_bull"] = _flag(i.cloud_bullish)

            # ---- MTF alignment
            m = fs.mtf
            r["mtf_alignment"] = _clip_fin(m.alignment, -1.0, 1.0)
            r["mtf_h4_bias"] = _clip_fin(m.h4_bias, -1.0, 1.0)
            r["mtf_d1_bias"] = _clip_fin(m.d1_bias, -1.0, 1.0)

        rows.append(r)

    X = pd.DataFrame(rows)
    X.index = pd.RangeIndex(len(states))
    # Corrupt magnitudes are absent (imputer's job), never an
    # infinite feature the scaler turns into NaN-everywhere.
    return X.replace([np.inf, -np.inf], np.nan)
