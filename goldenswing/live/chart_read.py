"""Per-timeframe chart read — one read object per TF (Paul reader, slice 2).

Each timeframe gets its own chart read, analyzed on its own chart:
bias from swing structure, phase, swings + HL/LH trendline points,
fib retracement levels (0 through the 1.2 extension) from the last
swing range, zones on that TF, POC / value area, and the reaction at
the candidate's level — all measured with the repo's own tools
(``live.multitf``, ``live.displacement``, ``live.volume_profile``),
never rebuilt beside them.

A TF with insufficient bars, or a missing frame, yields ``None``
(absent) — never a fabricated read.  The verdict already applies
the same rule to a missing bias; the reader extends it to every
per-TF read.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..finite import sanitize_finite
from .displacement import measure_reaction
from .multitf import (
    OTE_BAND,
    atr14,
    evaluate_bias_detail,
    fib_levels_from_range,
    find_swings,
    swing_range,
    zones_by_side,
)
from .volume_profile import volume_profile

#: Timeframes the reader analyzes, slowest -> fastest.  M1 is
#: read and votes like every other clock (the surface shows it);
#: urgency/velocity context is measured elsewhere.
READER_TFS: tuple[str, ...] = (
    "D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1")

#: POC profile span: ~10 trading days on every clock.  A fixed
#: 200-bar window profiled ~10 months on D1 (a stale level the
#: confluence POC piece could never meet) and 200 minutes on M1
#: (POC trivially at price, the piece firing on noise).  Bounded
#: [20, 3000] bars for profile cost on the fastest clocks.
_TF_MINUTES = {"D1": 1440, "H4": 240, "H2": 120, "H1": 60,
               "M30": 30, "M15": 15, "M5": 5, "M3": 3, "M1": 1}


def poc_window_bars(tf: str) -> int:
    """Bars spanning ~10 trading days on ``tf`` (bounded)."""
    minutes = _TF_MINUTES.get(str(tf).upper(), 60)
    return max(20, min(3000, int(10 * 1440 / minutes)))

#: Minimum closed bars for a chart read: swings need two confirmed
#: pairs per side (swing_n=3) and the reaction needs 2 bars.
MIN_BARS = 20

#: The flip fraction: a level that was resistance-turned-support
#: (or the reverse) at the fib 0.5 / OTE confluence.
FLIP_FRACTION = 0.5


def _price(value) -> float | None:
    """A finite positive price, or None (absent, never invented)."""
    if isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def _direction(value) -> int:
    return value if value in (1, -1) and not isinstance(value, bool) else 0


def _frame_ok(frame) -> bool:
    """Closed bars the reader may measure: OHLC present, finite,
    positive, and geometrically possible on EVERY bar.  One
    corrupt bar (NaN close, inf high, negative/inverted prices)
    poisons swings/fib/POC alike — the read is absent, never a
    bias measured through corruption (feed bars are cleaned
    upstream; this is the reader's own floor)."""
    try:
        cols = {c: frame[c].to_numpy(dtype=float)
                for c in ("open", "high", "low", "close")}
    except Exception:  # noqa: BLE001 — unmeasurable frame
        return False
    o, h, lo, c = cols["open"], cols["high"], cols["low"], cols["close"]
    import numpy as np
    if not all(bool(np.isfinite(arr).all()) and bool((arr > 0).all())
               for arr in cols.values()):
        return False
    return bool((h >= lo).all()
                and (h >= o).all() and (h >= c).all()
                and (lo <= o).all() and (lo <= c).all())


@dataclass
class ChartRead:
    """One timeframe's chart, read on its own clock."""

    tf: str
    # Swing-structure bias: +1 / -1 / 0 (flat/mixed — no direction).
    bias: int = 0
    bias_detail: str = "no bars"
    # Phase from the structure: trend | range | unknown.
    phase: str = "unknown"
    # Last two confirmed swings per side, [(bar_index, price)].
    swings_high: list = field(default_factory=list)
    swings_low: list = field(default_factory=list)
    # Trendline points: the last two swing highs (resistance line)
    # and the last two swing lows (support line), as ((i, price),
    # (i, price)) — None when fewer than two swings per side.
    trendline_high: tuple | None = None
    trendline_low: tuple | None = None
    # Fib retracement for the last swing range: [(frac, price)].
    fib_levels: list = field(default_factory=list)
    # The swing range the fib is drawn on: (high, low).
    fib_range: tuple | None = None
    # OTE band prices: (0.618 level, 0.786 level).
    ote_band: tuple | None = None
    # Volume profile on this TF: POC / VAH / VAL (None when unmeasured).
    poc: float | None = None
    vah: float | None = None
    val: float | None = None
    # Zones on this TF (zones_by_side shape), as plain dicts.
    zones: list = field(default_factory=list)
    # Reaction at the candidate's level, on this TF's bars (the one
    # reaction measure — live/displacement.measure_reaction).
    displacement: str = "absent"
    displacement_direction: int = 0
    displacement_atr: float | None = None
    acceptance: str = "absent"
    acceptance_direction: int = 0
    acceptance_closes: int = 0
    follow_through: str = "absent"
    follow_through_direction: int = 0
    retracement_frac: float | None = None
    bars_count: int = 0
    # Open time of the last closed bar (ISO, UTC) — the read's
    # clock.  Without it confluence could not tell a live read
    # from a days-old frame and voted stale pieces as fresh.
    last_bar_time: str | None = None

    def to_dict(self) -> dict:
        """Plain data for the journal — the read, verbatim."""
        return sanitize_finite({
            "tf": self.tf,
            "bias": self.bias,
            "bias_detail": self.bias_detail,
            "phase": self.phase,
            "swings_high": [[int(i), float(p)]
                            for i, p in self.swings_high],
            "swings_low": [[int(i), float(p)]
                           for i, p in self.swings_low],
            "trendline_high": ([[int(i), float(p)] for i, p in
                                self.trendline_high]
                               if self.trendline_high else None),
            "trendline_low": ([[int(i), float(p)] for i, p in
                               self.trendline_low]
                              if self.trendline_low else None),
            "fib_levels": [[float(f), float(p)]
                           for f, p in self.fib_levels],
            "fib_range": ([float(self.fib_range[0]),
                           float(self.fib_range[1])]
                          if self.fib_range else None),
            "ote_band": ([float(self.ote_band[0]),
                          float(self.ote_band[1])]
                         if self.ote_band else None),
            "poc": self.poc,
            "vah": self.vah,
            "val": self.val,
            "zones": self.zones,
            "displacement": self.displacement,
            "displacement_direction": self.displacement_direction,
            "displacement_atr": self.displacement_atr,
            "acceptance": self.acceptance,
            "acceptance_direction": self.acceptance_direction,
            "acceptance_closes": self.acceptance_closes,
            "follow_through": self.follow_through,
            "follow_through_direction": self.follow_through_direction,
            "retracement_frac": self.retracement_frac,
            "bars_count": self.bars_count,
            "last_bar_time": self.last_bar_time,
        })


def _last_bar_time(frame) -> str | None:
    try:
        idx = frame.index
        if not len(idx):
            return None
        ts = idx[-1]
        # Only a real datetime index is a clock.
        import pandas as _pd
        ts = _pd.Timestamp(ts)
        if _pd.isna(ts):
            return None
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert("UTC").isoformat()
    except Exception:  # noqa: BLE001 — no clock, named absent
        return None


def read_chart(frame, *, tf: str, direction: int = 0,
               level: float | None = None,
               stop: float | None = None) -> ChartRead | None:
    """Read one timeframe's chart.

    ``frame`` is the TF's CLOSED bars (the forming bar never
    counts — the caller slices it, as the hierarchy does).
    ``direction``/``level``/``stop`` are the candidate's own:
    when given, the reaction at the level is measured on THIS
    TF's bars; when absent, the reaction reads stay absent.
    Returns None when the frame is missing or too short to
    read — absent, never invented.
    """
    try:
        n_bars = len(frame)
    except TypeError:
        return None
    if frame is None or n_bars < MIN_BARS or not _frame_ok(frame):
        return None
    direction = _direction(direction)
    level, stop = _price(level), _price(stop)
    try:
        highs, lows = find_swings(frame["high"], frame["low"], 3)
    except Exception:  # noqa: BLE001 — no confirmed swings
        # means no read, never an invented one
        return None
    detail = evaluate_bias_detail(frame, swing_n=3)
    bias = _direction(detail.get("bias"))
    phase = ("trend" if bias != 0 else
             "range" if (highs and lows) else "unknown")
    # Trendline points: the last two confirmed swings per side.
    tl_high = None
    tl_low = None
    if len(highs) >= 2:
        tl_high = (tuple(highs[-2]), tuple(highs[-1]))
    if len(lows) >= 2:
        tl_low = (tuple(lows[-2]), tuple(lows[-1]))
    # Fib from the last swing range: the highest of the last
    # two swing highs to the lowest of the last two swing lows.
    fib_levels: list = []
    fib_range = None
    ote_band = None
    rng = swing_range(frame)
    if rng is not None:
        hi, lo = rng
        fib_levels = [(float(f), float(p)) for f, p in
                      fib_levels_from_range(hi, lo)
                      if _price(p) is not None]
        if fib_levels and _price(hi) and _price(lo) and hi > lo:
            fib_range = (hi, lo)
            by_frac = dict(fib_levels)
            if OTE_BAND[0] in by_frac and OTE_BAND[1] in by_frac:
                ote_band = (by_frac[OTE_BAND[0]],
                            by_frac[OTE_BAND[1]])
    # POC / value area on this TF.
    try:
        prof = volume_profile(frame, window=poc_window_bars(tf))
    except Exception:  # noqa: BLE001 — no volume profile
        # means no POC, never an invented one
        prof = {"poc": None, "vah": None, "val": None}
    # Zones on this TF (zones_by_side returns a dict of
    # support / resistance / nearest zone dicts).
    try:
        zb = zones_by_side(frame)
        zones = [z for z in (zb.get("support"), zb.get("resistance"))
                 if z is not None] if isinstance(zb, dict) else []
    except Exception:  # noqa: BLE001 — no zones measured
        # means no zones, never invented ones
        zones = []
    read = ChartRead(
        tf=tf, bias=bias, bias_detail=str(detail.get("detail") or ""),
        phase=phase,
        swings_high=[(int(i), float(p)) for i, p in highs],
        swings_low=[(int(i), float(p)) for i, p in lows],
        trendline_high=tl_high, trendline_low=tl_low,
        fib_levels=fib_levels, fib_range=fib_range,
        ote_band=ote_band,
        poc=_price(prof.get("poc")), vah=_price(prof.get("vah")),
        val=_price(prof.get("val")),
        zones=[sanitize_finite(z) for z in zones
               if isinstance(z, dict)],
        bars_count=len(frame),
        last_bar_time=_last_bar_time(frame))
    # Reaction at the level, on this TF's bars — only when the
    # candidate's geometry is given; otherwise absent.
    if level is not None and stop is not None and direction in (1, -1):
        try:
            reaction = measure_reaction(
                frame, entry=float(level), stop=float(stop),
                direction=int(direction))
        except Exception:  # noqa: BLE001 — no reaction measured
            # means the read carries none, never a faked one
            reaction = None
        if reaction:
            read.displacement = reaction["displacement"]
            read.displacement_direction = _direction(reaction["displacement_direction"])
            _atr = reaction["displacement_atr"]
            read.displacement_atr = (
                float(_atr) if _atr is not None
                and math.isfinite(float(_atr)) else None)
            read.acceptance = reaction["acceptance"]
            read.acceptance_direction = _direction(reaction["acceptance_direction"])
            read.acceptance_closes = reaction["acceptance_closes"]
            read.follow_through = reaction["follow_through"]
            read.follow_through_direction = _direction(reaction["follow_through_direction"])
            _frac = reaction["retracement_frac"]
            read.retracement_frac = (
                float(_frac) if _frac is not None
                and math.isfinite(float(_frac)) else None)
    return read


def atr_of(frame) -> float | None:
    """ATR14 at the frame's last bar (the buffer scale), or None."""
    try:
        if frame is None or len(frame) < 2 or not _frame_ok(frame):
            return None
        value = float(atr14(frame))
        return value if math.isfinite(value) and value > 0 else None
    except Exception:  # noqa: BLE001 — no ATR means no buffer,
        # never an invented one
        return None
