"""Feature-layer configuration.  Defaults compute every family; the
detector decides independently which families it *scores* with."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class FeatureConfig:
    # compute switches
    bollinger: bool = True
    fib: bool = True
    ichimoku: bool = True
    relstr: bool = True
    patterns: bool = True
    zones: bool = True
    phases: bool = True
    footprints: bool = True
    volume: bool = True
    mtf: bool = True
    trendlines: bool = True
    divergence: bool = True

    # Bollinger
    bb_period: int = 20
    bb_mult: float = 2.0
    bb_pct_window: int = 252
    bb_squeeze_pct: float = 20.0

    # Fibonacci
    fib_at_tol_atr: float = 0.15

    # Ichimoku
    tenkan_period: int = 9
    kijun_period: int = 26
    senkou_b_period: int = 52
    displacement: int = 26          # standard cloud shift

    # Relative strength
    rs_roc_bars: int = 24
    rs_deadband: float = 0.002      # ratio ROC deadband (|roc| below = flat)
    rs_pct_window: int = 252

    # Classical patterns (distances in ATR units, ATR from the reader)
    pat_tol_atr: float = 0.30       # double-top/bottom twin tolerance
    pat_shoulder_tol_atr: float = 0.50
    pat_shoulder_frac: float = 0.35  # of head height above neckline
    pat_min_depth_atr: float = 1.0   # head above neckline, min
    pat_min_valley_atr: float = 0.5  # double-top valley depth, min
    pat_max_age: int = 150          # bars a formed pattern stays live

    # Supply / demand zones
    sd_base_max_bars: int = 3
    sd_base_body_atr: float = 0.5   # max |body|/ATR for a base candle
    sd_depart_body_atr: float = 1.1  # min |body|/ATR for the departure
    sd_pre_bars: int = 5            # context bars for drop/rally into base
    sd_max_age: int = 400
    sd_max_zones: int = 24

    # Phase (AMD) state machine
    amd_range_bars: int = 48
    amd_base_width_atr: float = 5.0   # trailing range width to count as base
    amd_base_drift_atr: float = 2.0   # max net drift across the range
    amd_prior_bars: int = 48
    amd_prior_move_atr: float = 1.5   # min prior move to label accum/dist
    amd_exit_buffer_atr: float = 0.3  # close beyond range extreme to exit
    amd_manip_bars: int = 10          # manipulation episode memory
    amd_expansion_bars: int = 24      # expansion -> trend relabel delay
    # Missed-manipulation fallback (phases.py): when the direct sweep
    # check misses (sweep_age > 0, or the sweep was of an interior
    # pool), BOS + recent same-direction sweep + fresh FVG together
    # infer manipulation. All three legs required — a standing pool
    # alone was measured to fire on noise (72 bars vs 18 sweep-leg
    # bars per 3000 H1 bars), so pools are NOT a fallback leg.
    amd_fallback_bos_age: int = 3     # max age of the BOS/CHoCH event
    amd_fallback_sweep_age: int = 10  # max age of the same-direction sweep
    amd_fallback_fvg_age: int = 10    # max age of the fresh FVG
    amd_fallback_confidence: float = 0.55  # inferred, below direct 0.80
    amd_direct_confidence: float = 0.80    # witnessed sweep
    amd_base_confidence: float = 0.60      # directly observed range
    amd_expansion_confidence: float = 0.70  # exit + displacement

    # Volume
    vol_window: int = 20
    vol_climax_rvol: float = 2.0
    vol_dry_rvol: float = 0.6

    # Footprints
    fp_sweep_window: int = 6
    fp_inst_rvol: float = 1.6       # volume climax at the displacement bar
    fp_inst_max_retrace_atr: float = 0.5
    fp_chase_body_atr: float = 1.2
    fp_chase_momentum_atr: float = 2.5
    fp_chase_rvol: float = 1.5
    fp_trap_bars: int = 3
    fp_cta_lookback: int = 10
    fp_cta_min_side: int = 8        # of lookback closes on one VWAP side

    # Trendlines (Phase 4)
    tl_min_sep: int = 5             # min bars between the two anchors
    tl_tol_atr: float = 0.20        # touch / violation tolerance (ATR)
    tl_slope_min_atr: float = 0.002  # per-bar slope bounds (ATR units):
    tl_slope_max_atr: float = 0.35   # near-flat and near-vertical excluded
    tl_max_age: int = 300           # bars a line may live
    tl_max_drift_atr: float = 6.0   # expire when line is this far away
    tl_max_lines: int = 6           # live lines kept per direction
    tl_rearm_bars: int = 2          # bars price must spend away (> tol)
                                    # before another touch can register

    # AOC — area of concentration (Phase 4.5)
    aoc: bool = True                # compute switch (engine)
    aoc_tol_atr: float = 0.35       # cluster band: levels this close
                                    # (in ATR) belong to one AOC
    aoc_min_families: int = 2       # distinct families for an AOC
    aoc_major_families: int = 3     # distinct families for a MAJOR
                                    # pivot zone (patterns major test)
    aoc_max_zones: int = 8          # top-N clusters kept per bar
    aoc_recency_half_life: float = 96.0   # bars for the recency decay
                                          # to halve (floored at 0.5)

    # RSI divergence (mined 2026-10-11, TradingLab video)
    div_rsi_period: int = 14       # video uses 9; 14 is the classic
    div_pivot_left: int = 3        # fractal left bars
    div_pivot_right: int = 2       # fractal right bars = confirmation lag
    div_min_sep: int = 5           # min bars between the two pivots
    div_max_sep: int = 120         # max bars between the two pivots
    div_min_drsi: float = 2.0      # min |RSI_b - RSI_a| in RSI points
    div_max_age: int = 30          # bars a confirmed divergence stays live

    def __setattr__(self, name, value):
        # Post-construction mutation sanitizes like
        # construction: ``cfg.bb_period = -5`` /
        # ``cfg.bollinger = "false"`` used to stand raw and
        # reach consumers (lookahead / truthy switch).  A
        # typo'd field refuses instead of silently no-oping
        # (config6a).
        from dataclasses import fields as _fields
        if name not in {f.name for f in _fields(self)}:
            raise AttributeError(
                f"FeatureConfig has no field {name!r}")
        object.__setattr__(self, name, value)
        if len(self.__dict__) >= len(_fields(self)):
            self._sanitize()

    def __setstate__(self, state):
        # Pickle/copy bypass __post_init__: a forged state
        # (negative displacement = lookahead) sanitizes on
        # revival, unknown keys dropped (config6a).
        from dataclasses import fields as _fields
        known = {f.name: f.default for f in _fields(self)}
        state = state if isinstance(state, dict) else {}
        for name, default in known.items():
            object.__setattr__(self, name,
                               state.get(name, default))
        self._sanitize()

    def validated(self) -> FeatureConfig:
        """Rebuild from stored fields (object.__setattr__
        forgery sanitized at the seam that uses it)."""
        from dataclasses import fields as _fields
        return FeatureConfig(**{
            f.name: self.__dict__.get(f.name, f.default)
            for f in _fields(self)})

    def __post_init__(self):
        self._sanitize()

    def _sanitize(self):
        """Degenerate config is sanitized, never a crash and never a
        lookahead: a negative displacement / ROC / pre-bar count
        indexed FUTURE bars, a zero period crashed rolling windows,
        and ``"false"`` as a switch string read truthy.  Invalid
        values fall back to the field default; ranges clamp."""
        import math
        from dataclasses import fields as _fields

        defaults = {f.name: f.default for f in _fields(self)}
        _TRUE = {"1", "true", "yes", "on"}
        _FALSE = {"0", "false", "no", "off", ""}
        for name in ("bollinger", "fib", "ichimoku", "relstr", "patterns",
                     "zones", "phases", "footprints", "volume", "mtf",
                     "trendlines", "divergence", "aoc"):
            v = getattr(self, name)
            if isinstance(v, str):
                lv = str.__str__(v).strip().lower()
                v = True if lv in _TRUE else False if lv in _FALSE \
                    else defaults[name]
            # Exact bool or a known string spelling only: 2, None
            # and junk objects read truthy/falsy by accident.
            object.__setattr__(self, name,
                    v if isinstance(v, bool) else defaults[name])

        def _int(name, lo, hi=100_000):
            # Exact int only: True, "20", 20.9 and 1e308 (an int
            # with 309 digits) all coerced into counts upstream.
            v = getattr(self, name)
            # Stored int value: a lying subclass's __abs__/
            # comparisons must not smuggle a negative period.
            v = int.__int__(v) if isinstance(v, int) and not \
                isinstance(v, bool) else None
            if v is None or abs(v) > 10 ** 7:
                v = defaults[name]
            # Upper cap too: a 10**7-bar period/window is a
            # memory sink, a 10**7-bar age cap never expires.
            object.__setattr__(self, name, min(hi, max(lo, v)))

        def _float(name, lo=None, hi=None):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                v = float(defaults[name])
            else:
                try:
                    # Stored value, not lying __float__.
                    v = float.__float__(v) if isinstance(
                        v, float) else float(int.__int__(v))
                except (TypeError, ValueError, OverflowError):
                    # 10**400 raised OverflowError out of __post_init__.
                    v = float(defaults[name])
            if not math.isfinite(v):
                v = float(defaults[name])
            if lo is not None:
                v = max(lo, v)
            if hi is not None:
                v = min(hi, v)
            object.__setattr__(self, name, v)

        for name in ("bb_period", "bb_pct_window", "tenkan_period",
                     "kijun_period", "senkou_b_period", "rs_pct_window",
                     "amd_range_bars", "amd_prior_bars", "vol_window",
                     "fp_cta_lookback", "tl_min_sep", "aoc_min_families",
                     "aoc_major_families"):
            _int(name, 1)
        _int("div_rsi_period", 2)
        # clamped: negatives here indexed future bars or sliced
        # from the wrong end.  Age caps are NOT clamped — a negative
        # cap is the established "family disabled" spelling and every
        # consumer's age comparison already honours it.
        for name in ("displacement", "rs_roc_bars",
                     "sd_base_max_bars", "sd_pre_bars",
                     "sd_max_zones", "amd_manip_bars",
                     "amd_expansion_bars", "fp_cta_min_side",
                     "tl_max_lines", "tl_rearm_bars",
                     "aoc_max_zones", "div_pivot_left", "div_pivot_right"):
            _int(name, 0)
        for name in ("pat_max_age", "sd_max_age", "amd_fallback_bos_age",
                     "amd_fallback_sweep_age", "amd_fallback_fvg_age",
                     "fp_sweep_window", "fp_trap_bars", "tl_max_age",
                     "div_min_sep", "div_max_sep", "div_max_age"):
            _int(name, -10**9, hi=1_000_000)
        if 0 <= self.div_max_sep < self.div_min_sep:
            object.__setattr__(self, "div_max_sep",
                               self.div_min_sep)
        for name in ("fib_at_tol_atr", "rs_deadband",
                     "pat_tol_atr", "pat_shoulder_tol_atr",
                     "pat_shoulder_frac", "pat_min_depth_atr",
                     "pat_min_valley_atr", "sd_base_body_atr",
                     "sd_depart_body_atr", "amd_base_width_atr",
                     "amd_base_drift_atr", "amd_prior_move_atr",
                     "amd_exit_buffer_atr", "vol_climax_rvol",
                     "vol_dry_rvol", "fp_inst_rvol",
                     "fp_inst_max_retrace_atr", "fp_chase_body_atr",
                     "fp_chase_momentum_atr", "fp_chase_rvol",
                     "tl_tol_atr", "tl_slope_min_atr", "tl_slope_max_atr",
                     "tl_max_drift_atr", "aoc_tol_atr"):
            # 1e308 ATR tolerances matched everything / drove
            # bands to inf downstream; cap at a meaningless-
            # but-finite ceiling (config6a).
            _float(name, lo=0.0, hi=1000.0)
        # RVOL climax gates are ``rv >= threshold``: clamping a
        # mutated negative to 0.0 made EVERY bar a climax /
        # institutional / chase print.  A non-positive gate is
        # not a gate; it falls back to the field default (the
        # aoc half-life shape below), never to always-pass.
        for name in ("vol_climax_rvol", "fp_inst_rvol",
                     "fp_chase_rvol"):
            if getattr(self, name) <= 0.0:
                object.__setattr__(self, name,
                                   float(defaults[name]))
        _float("bb_mult", lo=0.0, hi=100.0)
        _float("div_min_drsi", lo=0.0, hi=100.0)
        _float("bb_squeeze_pct", lo=0.0, hi=100.0)
        for name in ("amd_fallback_confidence", "amd_direct_confidence",
                     "amd_base_confidence", "amd_expansion_confidence"):
            _float(name, lo=0.0, hi=1.0)
        _float("aoc_recency_half_life", hi=10_000_000.0)
        if self.aoc_recency_half_life < 0.5:
            # Denormal half-life decayed every level to the
            # floor instantly; <0.5 bars is not a half-life.
            object.__setattr__(
                self, "aoc_recency_half_life",
                float(defaults["aoc_recency_half_life"]))
        object.__setattr__(
            self, "tl_slope_max_atr",
            max(self.tl_slope_max_atr, self.tl_slope_min_atr))
