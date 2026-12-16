"""Bedrock regime engine for XAUUSD — honest, early, no circular logic.

Bedrock answers ONE question: "What is the market's current personality?"

It does NOT decide entries, does NOT use FVG / Order Block / Fibonacci /
any entry tool, does NOT score trades, and does NOT grant trade
permission.  Router, context, entry, and process score live on top of it.

Inputs are OHLC bars only, plus the bar timestamp for session:
- market structure (swings: HH/HL vs LH/LL vs equal/overlapping)
- candle character over the last 10-20 bars (bodies vs dojis vs wicks)
- volatility (ATR behaviour: expanding / stable / contracting / spike)
- two windows: short (last 40 bars) = current personality,
  long (last 80 bars) = is this a real shift or just noise.
  Candle character uses the last 20 bars (freshest personality).

Honesty rules (user-explicit, do not weaken):
1. Structure leads.  If swing structure is unclear, regime is Unclear.
2. Short window and long window must agree on direction.  Disagreement
   defaults to Transition / Unclear — never pick the window you like.
3. Volatility must confirm structure.  Trend + compressed ATR is
   suspicious.  Range + very low ATR is Compression, not a tradeable Range.
4. Candle character is the truth serum.  Strong bodies one way support
   Trend.  Dojis / small bodies / long opposing wicks argue against it.
5. Permission to say "I don't know".  Transition / Unclear is a
   successful decision, not a failure.  Forcing a label when mixed is
   how bedrock starts lying.
6. No circular logic.  Regime is readable with FVGs, OBs, Fibs, and all
   entry concepts removed.  Those tools live upstairs as context /
   confirmation, never inside bedrock.
7. Early, not late.  First break in structure behaviour, candle
   character change before displacement, ATR starting to expand /
   contract, HTF/LTF divergence — whispers, not shouts.  Waiting for
   multiple confirmed swings / completed patterns / aligned indicators
   is late and useless.

Regime is a COMBINATION, not one of 5 buckets (user-explicit: no
capping at 5, no laziness):
    Regime = Direction x Structure x Volatility x Phase x Session
- Direction: up / down / flat
- Structure: clean_trend / range / compression / breakout / reversal /
  choppy / unclear
- Volatility: low / normal / high / spike / unclear
- Phase (AMD): accumulation / manipulation / distribution /
  transition / unclear
- Session: asia / london / ny / overlap / offhours / unknown

Every real combination gets a routing, or an explicit SIT OUT with a
reason.  Unlisted combinations default to SIT OUT / Unclear — never a
forced label.

Tools are dual-role (user-explicit): the SAME tool is a SENSOR in
bedrock and CONFIRMATION in the trigger stage.  Engulfing candles
everywhere = trending/expansion sensor.  Engulfing at a pre-marked POI
after sweep + displacement = entry confirmation.  Locking a tool to
one job is as dumb as locking it to entry only.

Veto stays OFF (2026-10-13 backtest: hard veto mostly hurt, removed
winners, did not reduce blow-ups).  Bedrock does not implement veto.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .multitf import atr14, evaluate_bias, find_swings

SHORT_WINDOW = 40  # structure needs ~2 confirmed swings each side (n=3)
LONG_WINDOW = 80
CANDLE_WINDOW = 20  # candle character: last 20 bars (current personality)
SWING_N = 3

# ATR ratio thresholds: short-window ATR vs long-window ATR.
ATR_EXPANDING = 1.25
ATR_CONTRACTING = 0.75
ATR_SPIKE = 1.80

# Candle-character thresholds (fractions over the short window).
STRONG_BODY_MIN = 0.55  # |close-open| / range >= this counts as strong body
DOJI_MAX = 0.15  # body ratio <= this counts as doji / indecision


@dataclass(frozen=True)
class Regime:
    """One bedrock classification.  Frozen: bedrock never mutates state."""

    direction: str  # "up" | "down" | "flat"
    structure: str  # clean_trend | range | compression | breakout |
    # reversal | choppy | unclear
    volatility: str  # low | normal | high | spike | unclear
    phase: str  # accumulation | manipulation | distribution |
    # transition | unclear
    session: str  # asia | london | ny | overlap | offhours | unknown
    confidence: float  # 0.0 - 1.0, low means "do not trust this label"
    reason: str
    route: str  # core name or "SIT_OUT"
    tradeable: bool = False
    short_bias: int = 0
    long_bias: int = 0

    def __post_init__(self):
        # Exact types only: a selective-equality str subclass
        # whose value is "banana" but which claims equality
        # with "up"/"clean_trend"/... manufactured a
        # TRADEABLE Regime storing junk axes (intel6b).
        # A Regime is bedrock's word: junk vocabulary, a
        # confidence outside [0, 1], or a route/tradeable pair
        # the router would never emit (unclear structure
        # marked TRADEABLE) is a forged label, refused at
        # construction rather than described as fact.
        vocab = {
            "direction": ("up", "down", "flat"),
            "structure": ("clean_trend", "range", "compression",
                          "breakout", "reversal", "choppy",
                          "unclear"),
            "volatility": ("low", "normal", "high", "spike",
                           "unclear"),
            "phase": ("accumulation", "manipulation",
                      "distribution", "transition", "unclear"),
            "session": ("asia", "london", "ny", "overlap",
                        "offhours", "unknown"),
        }
        for name, allowed in vocab.items():
            if type(getattr(self, name)) is not str \
                    or getattr(self, name) not in allowed:
                raise ValueError(
                    f"Regime {name} {getattr(self, name)!r} "
                    "is not bedrock vocabulary")
        conf = self.confidence
        if type(conf) not in (int, float) and not (
                isinstance(conf, (np.integer, np.floating))
                and type(conf).__module__ == "numpy") \
                or not np.isfinite(conf) \
                or not 0.0 <= float(conf) <= 1.0:
            raise ValueError(
                f"Regime confidence {conf!r} is not in [0, 1]")
        if type(self.reason) is not str \
                or type(self.route) is not str \
                or not isinstance(self.tradeable, bool):
            raise ValueError(
                "Regime reason/tradeable malformed")
        for name in ("short_bias", "long_bias"):
            v = getattr(self, name)
            if not (type(v) is int or (
                    isinstance(v, np.integer)
                    and type(v).__module__ == "numpy")) \
                    or int(v) not in (-1, 0, 1):
                raise ValueError(f"Regime {name} {v!r} invalid")
        route, tradeable, _ = route_for_regime(
            self.direction, self.structure, self.volatility,
            self.phase, self.session)
        if self.route != route or self.tradeable != tradeable:
            raise ValueError(
                f"Regime route {self.route!r}/tradeable "
                f"{self.tradeable} incoherent with its axes "
                f"(router: {route!r}/{tradeable})")

    def label(self) -> str:
        return (
            f"{self.direction}/{self.structure}/{self.volatility}/"
            f"{self.phase}/{self.session}"
        )


# ---------------------------------------------------------------------------
# Helpers — all pure, OHLC-only, no entry tools.
# ---------------------------------------------------------------------------

def session_of(ts) -> str:
    """Session from a timestamp, DST-aware via the engine's
    session authority (reader.session_timeframes), in this
    module's vocabulary (ny/offhours).  The old fixed-UTC
    buckets were an hour wrong all summer (11:30Z July read
    "london" an hour into the NY overlap).  Unknown when no
    timestamp."""
    if ts is None:
        return "unknown"
    try:
        from ..reader.session_timeframes import _as_utc
        if _as_utc(ts) is None:
            return "unknown"  # garbage clock, not "offhours"
        from ..reader.session_timeframes import session_of as _dst
        name, _kz = _dst(ts)
    except Exception:
        return "unknown"
    return {"newyork": "ny", "off": "offhours"}.get(name, name)


def _candle_stats(bars: pd.DataFrame) -> dict:
    """Body / doji / wick fractions over the given bars."""
    if len(bars) == 0:
        return {"strong": 0.0, "doji": 0.0, "wicky": 0.0, "avg_body": 0.0}
    o = bars["open"].to_numpy(dtype=float)
    h = bars["high"].to_numpy(dtype=float)
    l = bars["low"].to_numpy(dtype=float)
    c = bars["close"].to_numpy(dtype=float)
    rng = np.maximum(h - l, 1e-9)
    body = np.abs(c - o) / rng
    upper_wick = (h - np.maximum(o, c)) / rng
    lower_wick = (np.minimum(o, c) - l) / rng
    strong = float(np.mean(body >= STRONG_BODY_MIN))
    doji = float(np.mean(body <= DOJI_MAX))
    wicky = float(np.mean((upper_wick >= 0.45) | (lower_wick >= 0.45)))
    return {
        "strong": strong,
        "doji": doji,
        "wicky": wicky,
        "avg_body": float(np.mean(body)),
    }


def _sweep_in_window(bars: pd.DataFrame, swing_n: int = SWING_N) -> bool:
    """True if a wick swept beyond a prior confirmed swing extreme and
    closed back inside, in the given window.  Wick-only detection:
    no FVG, no OB, no entry logic."""
    if len(bars) < 2 * swing_n + 3:
        return False
    highs, lows = find_swings(bars["high"], bars["low"], swing_n)
    if not highs or not lows:
        return False
    # Use the earliest confirmed extremes in the window as the levels
    # that could be swept by later bars.
    first_high = highs[0][1]
    first_low = lows[0][1]
    first_high_i = highs[0][0]
    first_low_i = lows[0][0]
    hi = bars["high"].to_numpy(dtype=float)
    lo = bars["low"].to_numpy(dtype=float)
    cl = bars["close"].to_numpy(dtype=float)
    for i in range(max(first_high_i, first_low_i) + 1, len(bars)):
        swept_high = hi[i] > first_high and cl[i] < first_high
        swept_low = lo[i] < first_low and cl[i] > first_low
        if swept_high or swept_low:
            return True
    return False


def _displacement_in_window(bars: pd.DataFrame) -> bool:
    """True if at least one strong-body candle moved decisively in the
    window (body >= 0.55 of range and range >= 0.8x ATR).  Displacement
    is a candle fact, not an entry signal."""
    if len(bars) < 2:
        return False
    atr = atr14(bars)
    if atr <= 0:
        return False
    o = bars["open"].to_numpy(dtype=float)
    h = bars["high"].to_numpy(dtype=float)
    l = bars["low"].to_numpy(dtype=float)
    c = bars["close"].to_numpy(dtype=float)
    rng = h - l
    body = np.abs(c - o)
    return bool(np.any((body / np.maximum(rng, 1e-9) >= STRONG_BODY_MIN) & (rng >= 0.8 * atr)))


def _range_width(bars: pd.DataFrame) -> float:
    if len(bars) == 0:
        return 0.0
    return float(bars["high"].max() - bars["low"].min())


def _structure_of(bars: pd.DataFrame) -> tuple[str, int]:
    """Structure label + bias for one window.  Returns (label, bias)."""
    bias = evaluate_bias(bars, swing_n=SWING_N)
    highs, lows = find_swings(bars["high"], bars["low"], SWING_N)
    if len(highs) < 2 or len(lows) < 2:
        return "unclear", 0
    # Equal / overlapping extremes: highs and lows both flat.
    h_flat = abs(highs[-1][1] - highs[-2][1]) <= 1e-9
    l_flat = abs(lows[-1][1] - lows[-2][1]) <= 1e-9
    if bias != 0:
        return "clean_trend", bias
    # No directional bias: distinguish range / compression / choppy by
    # width vs ATR and candle character (caller refines with volatility).
    width = _range_width(bars)
    atr = atr14(bars)
    if atr > 0 and width <= 6.0 * atr:
        return "compression", 0
    return "range", 0


def _volatility_of(short_bars: pd.DataFrame, long_bars: pd.DataFrame) -> str:
    """Volatility from ATR behaviour, not from price direction."""
    atr_s = atr14(short_bars)
    atr_l = atr14(long_bars)
    if atr_s <= 0 or atr_l <= 0:
        return "unclear"
    ratio = atr_s / atr_l
    # Spike: last bar range far above long ATR (news / shock).
    last_range = float(short_bars["high"].iloc[-1] - short_bars["low"].iloc[-1])
    if last_range >= 2.5 * atr_l or ratio >= ATR_SPIKE:
        return "spike"
    if ratio >= ATR_EXPANDING:
        return "high"
    if ratio <= ATR_CONTRACTING:
        return "low"
    return "normal"


def _phase_of(short_bars: pd.DataFrame, swept: bool, displaced: bool,
               structure: str, volatility: str) -> str:
    """AMD phase from sweep / displacement / structure facts."""
    if swept and displaced:
        return "distribution"
    if swept and not displaced:
        return "manipulation"
    if structure in ("range", "compression") and volatility in ("low", "normal"):
        return "accumulation"
    if structure == "clean_trend" and displaced:
        return "distribution"
    if structure == "unclear":
        return "transition"
    return "transition"


# ---------------------------------------------------------------------------
# Routing — regime combination -> core or SIT OUT.
# Every real combination is covered by these rules; anything not matched
# defaults to SIT OUT / Unclear.  No forced labels.
# ---------------------------------------------------------------------------

def route_for_regime(direction: str, structure: str, volatility: str,
                     phase: str, session: str) -> tuple[str, bool, str]:
    """Return (route, tradeable, reason).  Pure function, no I/O."""
    # 0. Unknown vocabulary is not a regime: junk axes
    # ("sideways"/"banana"/"mars") routed TREND_PULLBACK
    # tradeable because only exact sit-out labels matched.
    if type(direction) is not str \
            or type(structure) is not str \
            or type(volatility) is not str \
            or type(phase) is not str \
            or type(session) is not str \
            or direction not in ("up", "down", "flat") \
            or structure not in ("clean_trend", "range",
                                 "compression", "breakout",
                                 "reversal", "choppy", "unclear") \
            or volatility not in ("low", "normal", "high",
                                  "spike", "unclear") \
            or phase not in ("accumulation", "manipulation",
                             "distribution", "transition",
                             "unclear") \
            or session not in ("asia", "london", "ny", "overlap",
                               "offhours", "unknown"):
        return "SIT_OUT", False, "unknown regime vocabulary"
    # Unclear volatility/phase/session is "I don't know" on an
    # axis routing depends on — never "healthy vol".
    if volatility == "unclear":
        return "SIT_OUT", False, "volatility unclear"
    if phase == "unclear":
        return "SIT_OUT", False, "phase unclear"
    if session == "unknown":
        return "SIT_OUT", False, "session unknown"
    # 1. Unclear structure always sits out.
    if structure == "unclear":
        return "SIT_OUT", False, "structure unclear"
    # 2. Spike / news volatility: sit out or tiny size.  Bedrock never
    #    grants normal size in a spike.
    if volatility == "spike":
        return "SIT_OUT", False, "spike/news volatility — sit out"
    # 3. Choppy: no core fits.
    if structure == "choppy":
        return "SIT_OUT", False, "choppy — no core fits"
    # 4. Compression: wait for expansion, do not trade the coil.
    if structure == "compression":
        return "SIT_OUT", False, "compression — wait for expansion"
    # 5. Clean trend: trend + pullback core, in trend direction.
    if structure == "clean_trend":
        if direction == "flat":
            return "SIT_OUT", False, "trend structure without direction"
        if phase == "manipulation":
            return "SIT_OUT", False, "trend + manipulation — wait for displacement"
        if volatility == "low":
            return "SIT_OUT", False, "trend + compressed ATR — suspicious trap"
        return "TREND_PULLBACK", True, "clean trend + healthy vol"
    # 6. Range: sweep / rejection at edges.
    if structure == "range":
        if direction != "flat":
            return "SIT_OUT", False, "range with a direction"
        if phase == "accumulation":
            return "SIT_OUT", False, "range + accumulation — wait for sweep"
        if phase == "manipulation":
            return "SWEEP_DISPLACEMENT_RETRACEMENT", True, "range + sweep — wait displacement + retracement"
        if phase == "distribution":
            return "SWEEP_DISPLACEMENT_RETRACEMENT", True, "range + distribution after sweep"
        return "RANGE_EDGES", True, "range edges"
    # 7. Breakout: breakout + retest core, only after expansion.
    if structure == "breakout":
        if direction == "flat":
            return "SIT_OUT", False, "breakout without direction"
        if volatility == "low":
            return "SIT_OUT", False, "breakout + low vol — false break likely"
        return "BREAKOUT_RETEST", True, "breakout + expansion — wait retest"
    # 8. Reversal: sweep + displacement + retracement, counter prior move.
    if structure == "reversal":
        if direction == "flat":
            return "SIT_OUT", False, "reversal without direction"
        if phase == "manipulation":
            return "SIT_OUT", False, "reversal + manipulation — wait displacement"
        return "SWEEP_DISPLACEMENT_RETRACEMENT", True, "reversal after displacement"
    return "SIT_OUT", False, "unmatched combination — sit out"


# ---------------------------------------------------------------------------
# Main entry point.
# ---------------------------------------------------------------------------

def _bars_sound(bars) -> bool:
    """Every bar bedrock reads must be finite, positive and
    geometrically possible — corrupt bars measured a confident
    label (NaN closes: range conf 0.65; negative/inverted:
    compression 0.75).  Corrupt evidence is no evidence:
    unclear, confidence 0.

    The frame itself must be readable as a time series:
    duplicate OHLC columns crashed the seam, bool/string
    columns coerced (open=True read as 1.0), a reversed or
    same-timestamp or RangeIndex frame classified a confident
    trend off bars in no order, and year-2200 bars were
    tradeable.  Index: DatetimeIndex, strictly increasing, no
    NaT, last bar not in the future (1d clock skew)."""
    try:
        if bars.columns.duplicated().any():
            return False
        for col in ("open", "high", "low", "close"):
            if bars[col].dtype.kind not in "fiu":
                return False
        idx = bars.index
        if not isinstance(idx, pd.DatetimeIndex) or idx.hasnans \
                or not idx.is_monotonic_increasing \
                or idx.duplicated().any():
            return False
        if len(idx) > 1 and (idx[1:] - idx[:-1]).max() \
                > pd.Timedelta(days=14):
            # A spliced / monthly-spaced clock is not the
            # contiguous intraday tape bedrock reads: two
            # segments years apart classified a confident
            # trend across the seam (intel6b). Weekend and
            # holiday gaps sit far inside 14 days.
            return False
        last = idx[-1]
        aware = last if last.tzinfo is not None \
            else last.tz_localize("UTC")
        if aware < pd.Timestamp("2000-01-01", tz="UTC") \
                or aware > pd.Timestamp.now(tz="UTC") \
                + pd.Timedelta(days=1):
            return False
        o = bars["open"].to_numpy(dtype=float)
        h = bars["high"].to_numpy(dtype=float)
        l = bars["low"].to_numpy(dtype=float)
        c = bars["close"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — absent evidence
        return False
    return bool(
        np.all(np.isfinite(o)) and np.all(np.isfinite(h))
        and np.all(np.isfinite(l)) and np.all(np.isfinite(c))
        and np.all(o > 0) and np.all(h > 0)
        and np.all(l > 0) and np.all(c > 0)
        # Absurd scale (1e300 / 1e-12 gold) is corrupt data,
        # not a trend: ratios alone read it tradeable.
        and np.all(o >= 0.01) and np.all(h <= 1e7)
        and np.all(l >= 0.01) and np.all(c <= 1e7)
        and np.all(h >= l) and np.all(h >= c)
        and np.all(l <= c)
        # Open outside the range by >1% of price is corrupt
        # (open=high+500 classified tradeable); a small
        # excursion is resampling/synthetic-bar shape.
        and np.all(o <= h + 0.01 * c)
        and np.all(o >= l - 0.01 * c))


def classify_regime(bars: pd.DataFrame, *, now=None,
                    max_age_hours: float = 6.0) -> Regime:
    """Classify the regime of the last bars.  Pure, OHLC-only.

    ``bars`` must have open/high/low/close columns and a DatetimeIndex
    (for session).  Returns Transition/Unclear with low confidence
    whenever the evidence is mixed, short/long windows disagree, or
    there is not enough data.  Never forces a label.

    ``now`` is the LIVE freshness gate: when stated, the last
    bar must sit within ``max_age_hours`` before it (and not
    materially after it) or the read is stale/future-dated
    and sits out. Default None keeps historical/backtest
    slicing exact — a 2020 slice classifies as it did then;
    live callers pass the wall clock.
    """
    if bars is None or not hasattr(bars, "iloc") \
            or len(bars) < SHORT_WINDOW + 5 \
            or not _bars_sound(bars.iloc[-LONG_WINDOW:]):
        return Regime(
            direction="flat", structure="unclear", volatility="unclear",
            phase="unclear", session="unknown", confidence=0.0,
            reason="not enough sound bars",
            route="SIT_OUT", tradeable=False,
        )
    if now is not None:
        try:
            if isinstance(now, (bool, int, float, np.bool_,
                                np.integer, np.floating)) \
                    or (isinstance(now, str)
                        and type(now) is not str):
                raise ValueError("now is not a timestamp")
            # A corrupt freshness bound (NaN/inf/"9999"/True)
            # disabled the stale gate: age > NaN is False, so
            # month-old bars read live (intel6b).
            if type(max_age_hours) not in (int, float) and not (
                    isinstance(max_age_hours,
                               (np.integer, np.floating))
                    and type(max_age_hours).__module__ == "numpy"):
                raise ValueError("max_age_hours is not a number")
            if not np.isfinite(float(max_age_hours)) \
                    or not 0.0 <= float(max_age_hours) <= 24.0 * 366:
                raise ValueError("max_age_hours out of bounds")
            now_ts = pd.Timestamp(now)
            last = bars.index[-1]
            last_ts = last if last.tzinfo is not None \
                else last.tz_localize("UTC")
            if now_ts.tzinfo is None:
                now_ts = now_ts.tz_localize("UTC")
            age_h = (now_ts - last_ts).total_seconds() / 3600.0
            max_age = float(max_age_hours)
        except Exception:  # noqa: BLE001 — junk clock sits out
            age_h, max_age = None, None
        # Future tolerance covers broker server-time offsets
        # (bars stamped ahead of UTC); beyond it the frame is
        # future-dated, not live.
        if age_h is None or not np.isfinite(age_h) \
                or age_h > max_age or age_h < -4.0:
            return Regime(
                direction="flat", structure="unclear",
                volatility="unclear", phase="transition",
                session=session_of(bars.index[-1]),
                confidence=0.0,
                reason="stale or future-dated bars — no live read",
                route="SIT_OUT", tradeable=False,
            )
    short_bars = bars.iloc[-SHORT_WINDOW:]
    long_bars = bars.iloc[-LONG_WINDOW:] if len(bars) >= LONG_WINDOW else bars
    session = session_of(bars.index[-1])

    short_struct, short_bias = _structure_of(short_bars)
    long_struct, long_bias = _structure_of(long_bars)

    # Two-window disagreement on DIRECTION -> usually Unclear, EXCEPT
    # the reversal case: long trend + short sweep + short displacement
    # in the OPPOSITE direction.  That is a genuine reversal forming,
    # not noise.  It gets a reversal label with modest confidence, and
    # routes to sweep->displacement->retracement (counter prior move).
    # Without sweep + displacement, disagreement stays Unclear.
    if short_bias != 0 and long_bias != 0 and short_bias != long_bias:
        _swept_early = _sweep_in_window(short_bars)
        _disp_early = _displacement_in_window(short_bars)
        if _swept_early and _disp_early:
            _rev_dir = "up" if short_bias == 1 else "down"
            _vol_early = _volatility_of(short_bars, long_bars)
            _route, _trad, _rr = route_for_regime(
                _rev_dir, "reversal", _vol_early, "distribution", session)
            return Regime(
                direction=_rev_dir, structure="reversal",
                volatility=_vol_early, phase="distribution",
                session=session, confidence=0.45,
                reason="reversal: long trend + short sweep + displacement opposite",
                route=_route, tradeable=_trad,
                short_bias=short_bias, long_bias=long_bias,
            )
        return Regime(
            direction="flat", structure="unclear", volatility="unclear",
            phase="transition", session=session, confidence=0.15,
            reason="short/long direction disagree",
            route="SIT_OUT", tradeable=False,
            short_bias=short_bias, long_bias=long_bias,
        )

    # Structure: short window leads (current personality).  Long window
    # confirms or downgrades.  If short is unclear, regime is unclear
    # even if long looks clean — current personality is what matters.
    if short_struct == "unclear":
        return Regime(
            direction="flat", structure="unclear", volatility="unclear",
            phase="transition", session=session, confidence=0.2,
            reason="short-window structure unclear",
            route="SIT_OUT", tradeable=False,
            short_bias=short_bias, long_bias=long_bias,
        )

    structure = short_struct
    direction = "up" if short_bias == 1 else ("down" if short_bias == -1 else "flat")

    # Volatility from ATR behaviour.
    volatility = _volatility_of(short_bars, long_bars)
    # Compression refinement: range + very low ATR = compression.
    if structure == "range" and volatility == "low":
        structure = "compression"
    # Breakout refinement: range width expanding fast + displacement.
    if structure == "range" and volatility in ("high", "spike"):
        width_s = _range_width(short_bars)
        width_l = _range_width(long_bars)
        if width_l > 0 and width_s / width_l >= 0.55:
            # Short window already covers >55% of long range: expanding.
            structure = "breakout"
    # Reversal refinement: bias flipped vs long window.
    if short_bias != 0 and long_bias != 0 and short_bias != long_bias:
        # Handled above as Unclear for direction; unreachable.
        pass
    if short_bias == 0 and long_bias != 0:
        # Was trending, now flat: possible reversal forming, but not
        # confirmed — keep as range/compression, not reversal.
        pass

    # Candle character truth serum: freshest 20 bars.
    stats = _candle_stats(bars.iloc[-CANDLE_WINDOW:])
    swept = _sweep_in_window(short_bars)
    displaced = _displacement_in_window(short_bars)
    # Choppy: flat structure + many wicks + many dojis = liquidity
    # hunting, no core fits.  Distinct from clean range.
    if structure == "range" and stats["wicky"] >= 0.55 and stats["doji"] >= 0.30:
        structure = "choppy"
    phase = _phase_of(short_bars, swept, displaced, structure, volatility)

    # Confidence: start 0.5, adjust on agreement / disagreement.
    conf = 0.5
    if short_struct == long_struct or long_struct == "unclear":
        conf += 0.1
    else:
        conf -= 0.15
    if structure == "clean_trend":
        if stats["strong"] >= 0.4 and stats["doji"] <= 0.25:
            conf += 0.15
        elif stats["doji"] >= 0.4 or stats["wicky"] >= 0.5:
            conf -= 0.2
    if structure in ("range", "compression"):
        if stats["doji"] >= 0.3 or stats["wicky"] >= 0.4:
            conf += 0.1
    if volatility in ("low", "normal", "high"):
        conf += 0.05
    if phase == "transition":
        conf -= 0.1
    from ..finite import clamp_finite
    conf = clamp_finite(conf, 0.0, 1.0, 0.0)

    # Low confidence -> Unclear, even if a label was computed.  This is
    # the "permission to say I don't know" rule.
    if conf < 0.35:
        return Regime(
            direction="flat", structure="unclear", volatility=volatility,
            phase="transition", session=session, confidence=conf,
            reason="low confidence — mixed evidence",
            route="SIT_OUT", tradeable=False,
            short_bias=short_bias, long_bias=long_bias,
        )

    route, tradeable, route_reason = route_for_regime(
        direction, structure, volatility, phase, session)
    # If routing says sit out, keep the computed structure but mark
    # tradeable False.  The label is still honest; the decision is sit out.
    reason = f"{structure} / {volatility} / {phase} — {route_reason}"
    return Regime(
        direction=direction, structure=structure, volatility=volatility,
        phase=phase, session=session, confidence=conf,
        reason=reason, route=route, tradeable=tradeable,
        short_bias=short_bias, long_bias=long_bias,
    )


def describe(regime: Regime) -> str:
    """One-line human summary for logs / paper journal."""
    if type(regime) is not Regime:
        return "[SIT_OUT] unknown regime — no bedrock read"
    flag = "TRADEABLE" if regime.tradeable else "SIT_OUT"
    return (
        f"[{flag}] {regime.label()} conf={regime.confidence:.2f} "
        f"route={regime.route} — {regime.reason}"
    )
