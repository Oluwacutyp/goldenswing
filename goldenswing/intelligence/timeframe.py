"""Independent per-timeframe market intelligence (blueprint §4.1).

Each timeframe owns its own reader and market state, computed from
ITS OWN closed bars only.  A timeframe must be intelligible on its
own: H4 does not need H1 to tell it what its own swing structure
is, and an M5 structure break never rewrites H4 structure.

Interfaces (blueprint §4.1):
- ``get_timeframe_snapshot(symbol, timeframe, as_of)``
- ``evaluate_timeframe(symbol, timeframe, as_of, requested_analyses)``
- ``get_timeframe_chart_spec(symbol, timeframe, as_of, overlays)``

No lookahead: every read uses only bars closed by ``as_of`` (the
frames passed in are already closed-bars-only; the snapshot asserts
its last close is closed by ``as_of``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import pandas as pd

from .data import (
    MAX_PRICE,
    MIN_PRICE,
    NINE_TFS,
    canonical_symbol,
    clean_text,
    closed_bars,
    dropped_closed,
    exact_frame,
    exact_int,
    finite_number,
    grid_defects,
    is_stale,
    plain_dict,
    plain_list,
    plain_seq,
    plain_str,
    plain_tf,
    redact_secrets,
    safe_text,
    sound_bars,
    symbol_scale_ok,
    tape_coherent,
    to_utc,
)

STRUCTURES = ("uptrend", "downtrend", "range", "unclear")
REGIMES = ("trend", "range", "compression", "transition", "unclear")

# The ladder, top first; each timeframe's context is the one above
# it (D1 is its own context — W1 is not in the slice).
LADDER = NINE_TFS

SOURCE_BY_TF = {
    "D1": "derived:closed-H1 (oanda)",
    "H4": "derived:closed-H1 (oanda)",
    "H2": "derived:closed-H1 (oanda)",
    "H1": "oanda XAUUSD H1",
    "M30": "derived:closed-M15 (oanda)",
    "M15": "oanda XAUUSD M15",
    "M5": "oanda XAUUSD M5",
    "M3": "derived:closed-M1 (dukascopy)",
    "M1": "dukascopy XAUUSD bid M1",
}


@dataclass(frozen=True)
class TimeframeState:
    """One timeframe's independent market state at one ``as_of``."""
    symbol: str
    timeframe: str
    as_of: pd.Timestamp
    last_close_ts: pd.Timestamp
    last_close: float
    structure: str
    regime: str
    atr: float
    swings: tuple = ()       # [{"ts", "price", "kind": "high"|"low"}]
    levels: tuple = ()       # [{"price", "kind": "support"|"resistance", "ts"}]
    n_bars: int = 0
    data_quality: str = "ok"  # ok | stale | missing | gap
    source: str = ""
    provenance: str = ""     # feature parameters + data version

    def __post_init__(self):
        # Stored plain: lying subclasses claiming a symbol /
        # timeframe / structure over another underlying value
        # serialized as that other fact (intel6a).
        symbol = clean_text(self.symbol, 64)
        if symbol is None or not symbol.strip():
            raise ValueError("state symbol must be bounded clean text")
        object.__setattr__(self, "symbol", redact_secrets(symbol))
        timeframe = plain_tf(self.timeframe)
        if timeframe is None:
            raise ValueError(f"unknown timeframe {self.timeframe!r}")
        object.__setattr__(self, "timeframe", timeframe)
        object.__setattr__(self, "as_of", to_utc(self.as_of))
        object.__setattr__(self, "last_close_ts",
                           to_utc(self.last_close_ts))
        object.__setattr__(self, "structure",
                           plain_str(self.structure))
        object.__setattr__(self, "regime", plain_str(self.regime))
        object.__setattr__(self, "data_quality",
                           plain_str(self.data_quality))
        if self.structure not in STRUCTURES:
            raise ValueError(f"unknown structure {self.structure!r}")
        if self.regime not in REGIMES:
            raise ValueError(f"unknown regime {self.regime!r}")
        atr = finite_number(self.atr)
        if atr is None or not 0 <= atr <= MAX_PRICE:
            raise ValueError("state atr must be finite, >= 0")
        object.__setattr__(self, "atr", atr)
        if self.data_quality not in ("ok", "stale", "missing", "gap"):
            raise ValueError(
                f"unknown data_quality {self.data_quality!r}")
        lc = finite_number(self.last_close)
        if self.data_quality == "missing":
            if lc is not None and not 0 < lc <= MAX_PRICE:
                raise ValueError("state last_close must be positive")
        elif lc is None or not 0 < lc <= MAX_PRICE:
            raise ValueError("state last_close must be finite positive")
        if lc is not None:
            object.__setattr__(self, "last_close", lc)
        if exact_int(self.n_bars, 0, 10**9) is None:
            raise ValueError("state n_bars must be an exact count")
        if self.data_quality == "missing":
            # Missing is exactly one shape: no bars, no price,
            # no structure claim.  A "missing" state carrying
            # an uptrend, swings and a price is a fabricated
            # read wearing an absent label.
            if self.n_bars != 0 or self.structure != "unclear" \
                    or self.regime != "unclear" or self.atr != 0 \
                    or self.swings or self.levels \
                    or (lc is not None and 0 < lc <= MAX_PRICE):
                raise ValueError(
                    "missing state carries a fabricated read")
        elif self.n_bars == 0:
            raise ValueError(
                f"{self.data_quality} state with no bars")
        for name, kinds in (("swings", ("high", "low")),
                            ("levels", ("support", "resistance"))):
            v = plain_list(getattr(self, name))
            if v is None or len(v) > 64:
                raise ValueError(f"state {name} must be a bounded tuple")
            cleaned = []
            for raw_item in v:
                item = plain_dict(raw_item)
                # Exact shape: a string ts / junk extra keys
                # stored verbatim crashed or rode downstream.
                if item is None \
                        or set(item) != {"ts", "price", "kind"} \
                        or plain_str(item.get("kind")) not in kinds:
                    raise ValueError(f"state {name} entry malformed")
                item = {**item, "kind": plain_str(item["kind"])}
                price = finite_number(item.get("price"))
                if price is None or not 0 < price <= MAX_PRICE:
                    raise ValueError(f"state {name} price malformed")
                if not isinstance(item["ts"], pd.Timestamp) \
                        and not hasattr(item["ts"], "tzinfo"):
                    raise ValueError(f"state {name} ts must be aware")
                ts = to_utc(item["ts"])
                if ts > self.as_of:
                    raise ValueError(
                        f"state {name} ts after as_of (lookahead)")
                if ts > self.last_close_ts:
                    # After the last closed bar: future evidence
                    # wearing a closed read's label (intel7b).
                    raise ValueError(
                        f"state {name} ts after last_close_ts")
                if any(c["ts"] == ts
                       and c["kind"] == item["kind"]
                       for c in cleaned):
                    raise ValueError(
                        f"state {name} duplicate/conflicting "
                        "entry at one stamp")
                cleaned.append({"ts": ts, "price": price,
                                "kind": item["kind"]})
            # Normalized copies: caller mutation must not
            # rewrite the frozen state's swings/levels.
            object.__setattr__(self, name, tuple(cleaned))
        for name in ("source", "provenance"):
            v = safe_text(getattr(self, name), 2000,
                          allow_empty=True, multiline=True)
            if v is None:
                raise ValueError(f"state {name} must be bounded text")
            object.__setattr__(self, name, v)

    def summary(self) -> str:
        # Re-validate: forged fields are refused by name, and
        # a last close after as_of is future evidence, never
        # summarized as a read.
        # Read once into a normalized copy: a forged flip
        # subclass must not validate as one fact and summarize
        # as another (intel7b).
        clean = TimeframeState(
            symbol=self.symbol, timeframe=self.timeframe,
            as_of=self.as_of, last_close_ts=self.last_close_ts,
            last_close=self.last_close, structure=self.structure,
            regime=self.regime, atr=self.atr, swings=self.swings,
            levels=self.levels, n_bars=self.n_bars,
            data_quality=self.data_quality, source=self.source,
            provenance=self.provenance)
        if clean.last_close_ts > clean.as_of:
            raise ValueError(
                "state last_close_ts after as_of (future evidence)")
        if clean.data_quality != "missing" and not state_claim_ok(
                clean):
            raise ValueError(
                "state claim impossible/unclosed; not a read")
        last = finite_number(clean.last_close)
        if last is None:
            return (f"{clean.timeframe}: "
                    f"{clean.data_quality} — "
                    "no sound closed bars")
        return (f"{clean.timeframe}: "
                f"{clean.structure}/"
                f"{clean.regime}, "
                f"last {last:.2f} @ {clean.last_close_ts}, "
                f"ATR {clean.atr:.2f}, "
                f"{len(clean.swings)} swings")


def state_claim_ok(clean) -> bool:
    """A normalized state may ground a claim (intel8b/9b): not
    an unclosed bar claimed fresh (last stamp inside the
    forming window), stamps ON this clock's grid (a D1
    stamped midday or an H4 stamped on the H1 grid is another
    clock's bar filed as this one), structure/regime the
    reader could mint at this bar count and in combination,
    no flat-ATR claim, ATR not above price, and swings/levels
    that are geometrically possible (a swing high below its
    own bar's swing low, support above resistance at one
    stamp, a pivot at the last bar with no confirming bars
    after it, same-kind pivots too close to both be strict
    pivots, or swings contradicting the claimed structure,
    are forged evidence)."""
    from .data import TF_MINUTES
    if clean.data_quality == "missing":
        return True
    mins = TF_MINUTES[clean.timeframe]
    dur = pd.Timedelta(minutes=mins)
    if clean.as_of - dur < clean.last_close_ts < clean.as_of:
        return False
    step_ns = mins * 60 * 1_000_000_000
    if clean.last_close_ts.value % step_ns != 0:
        return False
    if clean.structure != "unclear" and clean.n_bars < 7:
        return False
    if clean.regime != "unclear" and clean.n_bars < 30:
        return False
    if (clean.structure != "unclear"
            or clean.regime != "unclear") and clean.atr == 0:
        return False
    # Regime/structure pairs _regime cannot mint: "trend"
    # needs a trending structure, "range" a ranging one.
    if clean.regime == "trend" and clean.structure not in (
            "uptrend", "downtrend"):
        return False
    if clean.regime == "range" and clean.structure != "range":
        return False
    last_close = finite_number(clean.last_close)
    if last_close is not None and clean.atr > last_close:
        return False
    # Canonical instrument at its own scale (reader10c): a
    # claim word as symbol, a respelled xauusd, FX/BTC-scale
    # prices under XAUUSD, an epsilon price/ATR, a bar count
    # spanning more than the clock band, or evidence stamped
    # impossibly before the counted bars grounds nothing.
    if canonical_symbol(clean.symbol) != plain_str(clean.symbol):
        return False
    if last_close is None or last_close < MIN_PRICE \
            or not symbol_scale_ok(clean.symbol, last_close):
        return False
    if clean.atr and clean.atr < MIN_PRICE:
        return False
    if clean.n_bars * mins > max(
            (clean.as_of - pd.Timestamp("2000-01-01", tz="UTC")
             ).total_seconds() / 60, 0):
        return False
    span = pd.Timedelta(minutes=max(
        30 * 1440, clean.n_bars * mins * 30))
    for item in (*clean.swings, *clean.levels):
        if item["price"] < MIN_PRICE or not symbol_scale_ok(
                clean.symbol, item["price"]) \
                or item["ts"] < clean.last_close_ts - span:
            return False
    for items, hi_kind, lo_kind in (
            (clean.swings, "high", "low"),
            (clean.levels, "resistance", "support")):
        by_ts = {}
        for item in items:
            if item["ts"].value % step_ns != 0:
                return False
            by_ts.setdefault(item["ts"], {})[item["kind"]] = \
                item["price"]
        for pair in by_ts.values():
            if hi_kind in pair and lo_kind in pair \
                    and pair[hi_kind] < pair[lo_kind]:
                return False
    # Pivot geometry (window 3): a swing needs three bars
    # after it, and same-kind strict pivots sit at least four
    # bars apart — closer, each is inside the other's window
    # and neither can be strictly beyond the other.
    for kind in ("high", "low"):
        stamps = sorted(item["ts"] for item in clean.swings
                        if item["kind"] == kind)
        if stamps and stamps[-1] > clean.last_close_ts - 3 * dur:
            return False
        if any(b - a < 4 * dur
               for a, b in pairwise(stamps)):
            return False
    # Structure is the swings' own read when both sides have
    # two pivots (_structure): a claim contradicting its own
    # swings is forged, however fresh it is dressed.
    highs = sorted((item for item in clean.swings
                    if item["kind"] == "high"),
                   key=lambda item: item["ts"], reverse=True)
    lows = sorted((item for item in clean.swings
                   if item["kind"] == "low"),
                  key=lambda item: item["ts"], reverse=True)
    if len(highs) >= 2 and len(lows) >= 2:
        # Epsilon pivot progress is noise, not structure:
        # the same materiality _structure mints with.
        def _beyond(a, b):
            return a - b > max(0.01, abs(b) * 1e-6)
        hh = _beyond(highs[0]["price"], highs[1]["price"])
        hl = _beyond(lows[0]["price"], lows[1]["price"])
        lh = _beyond(highs[1]["price"], highs[0]["price"])
        ll = _beyond(lows[1]["price"], lows[0]["price"])
        expected = ("uptrend" if hh and hl else
                    "downtrend" if lh and ll else "range")
        if clean.structure != expected:
            return False
    return True


def _dropped_ok(dropped) -> bool:
    return dropped is None or (
        type(dropped) is pd.DatetimeIndex
        and dropped.tz is not None
        and dropped.is_monotonic_increasing
        and not dropped.has_duplicates
        and not dropped.hasnans)


def _atr(frame: pd.DataFrame, n: int = 14, _clean: bool = False,
         dropped=None) -> float:
    n = exact_int(n, 1, 10000)
    if not _dropped_ok(dropped):
        return 0.0
    if not _clean:
        frame = sound_bars(frame)
    elif not exact_frame(frame):
        return 0.0
    if not len(frame) or n is None:
        return 0.0
    high, low, close = frame["high"], frame["low"], frame["close"]
    prev = close.shift(1)
    tr = pd.concat([(high - low).abs(), (high - prev).abs(),
                    (low - prev).abs()], axis=1).max(axis=1)
    if dropped is not None and len(dropped):
        # A corrupt bar dropped between prev and this bar: the
        # prev close is not this bar's predecessor, so the true
        # range is the bar's own range, never a jump across the
        # compressed gap.
        idx = frame.index.asi8
        d = dropped.asi8
        spans = np.searchsorted(d, idx, side="left") \
            > np.searchsorted(d, np.r_[idx[:1], idx[:-1]],
                              side="right")
        spans[0] = False
        if spans.any():
            tr = tr.copy()
            tr.iloc[spans] = (high - low).abs().iloc[spans]
    val = float(tr.tail(n).mean())
    return val if math.isfinite(val) else 0.0


def _swings(frame: pd.DataFrame, window: int = 3,
            limit: int = 8, _clean: bool = False,
            dropped=None) -> list[dict]:
    """Pivot swings: a bar whose high (low) is strictly beyond
    every other bar ``window`` either side.  Strictness matters:
    a flat frame has no swings, not both sides at one price.
    Exact bar time + price; junk window/limit = absent.

    Vectorized (reader4 slice C): the per-bar pandas concat loop
    cost ~10s on an 8000-bar M1 frame.  Strictly beyond every
    other bar in the window == the unique window extremum at the
    centre, so sliding-window max/min + extremum count is exact
    parity, ties included.  A window spanning a dropped corrupt
    bar (``dropped`` timestamps) mints nothing: dropping the bar
    must not compress its neighbours into adjacency."""
    window = exact_int(window, 1, 1000)
    limit = exact_int(limit, 1, 1000)
    if not _dropped_ok(dropped):
        return []
    if not _clean:
        frame = sound_bars(frame)
    elif not exact_frame(frame):
        return []
    if window is None or limit is None or len(frame) < 2 * window + 1:
        return []
    from numpy.lib.stride_tricks import sliding_window_view
    highs = frame["high"].to_numpy(dtype=float)
    lows = frame["low"].to_numpy(dtype=float)
    width = 2 * window + 1
    hw = sliding_window_view(highs, width)
    lw = sliding_window_view(lows, width)
    h_max = hw.max(axis=1)
    l_min = lw.min(axis=1)
    centre_h = highs[window:-window]
    centre_l = lows[window:-window]
    is_high = (centre_h == h_max) \
        & ((hw == h_max[:, None]).sum(axis=1) == 1)
    is_low = (centre_l == l_min) \
        & ((lw == l_min[:, None]).sum(axis=1) == 1)
    if dropped is not None and len(dropped):
        idx = frame.index.asi8
        d = dropped.asi8
        left = idx[:len(idx) - 2 * window]
        right = idx[2 * window:]
        spans = np.searchsorted(d, right, side="right") \
            > np.searchsorted(d, left, side="left")
        is_high &= ~spans
        is_low &= ~spans
    out: list[dict] = []
    for j in np.where(is_high | is_low)[0]:
        i = int(j) + window
        if is_high[j]:
            out.append({"ts": frame.index[i],
                        "price": float(highs[i]), "kind": "high"})
        if is_low[j]:
            out.append({"ts": frame.index[i],
                        "price": float(lows[i]), "kind": "low"})
    # Most recent first, cap the count.
    out.sort(key=lambda s: s["ts"], reverse=True)
    return out[:limit]


def _structure(frame: pd.DataFrame, swings: list[dict],
               _clean: bool = False) -> str:
    """Structure from the timeframe's OWN swings: rising swing highs
    + rising swing lows = uptrend; falling = downtrend; else range
    or unclear."""
    clean = []
    seen = {}
    conflicted = set()
    for raw in plain_list(swings) or []:
        s = plain_dict(raw)
        if s is None or plain_str(s.get("kind")) not in (
                "high", "low"):
            continue
        price = finite_number(s.get("price"))
        if price is None or not 0 < price <= MAX_PRICE:
            continue
        try:
            ts = to_utc(s["ts"]) if "ts" in s else None
        except ValueError:
            continue
        key = (plain_str(s["kind"]), ts)
        if ts is not None and key in seen:
            if seen[key] != price:
                # Conflicting duplicates at one bar: both are
                # absent — list order must not decide the read
                # (intel7b).
                conflicted.add(key)
            continue
        seen[key] = price
        clean.append({"kind": plain_str(s["kind"]),
                      "price": price, "ts": ts})
    if conflicted:
        clean = [c for c in clean
                 if (c["kind"], c["ts"]) not in conflicted]
    # A swing high below its own bar's swing low is forged
    # evidence: both sides of that stamp are absent, never a
    # structure read (intel9b).
    by_ts: dict = {}
    for c in clean:
        if c["ts"] is not None:
            by_ts.setdefault(c["ts"], {})[c["kind"]] = c["price"]
    impossible = {ts for ts, pair in by_ts.items()
                  if "high" in pair and "low" in pair
                  and pair["high"] < pair["low"]}
    if impossible:
        clean = [c for c in clean if c["ts"] not in impossible]
    if clean and all(s["ts"] is not None for s in clean):
        # Order is time, not list position: chronological input
        # read inverted (rising swings called downtrend) when
        # position was guessed as most-recent-first (intel6a).
        clean.sort(key=lambda s: s["ts"], reverse=True)
    highs = [s for s in clean if s["kind"] == "high"]
    lows = [s for s in clean if s["kind"] == "low"]
    if len(highs) >= 2 and len(lows) >= 2:
        # Epsilon pivot progress is noise, not structure:
        # the same materiality _structure mints with.
        def _beyond(a, b):
            return a - b > max(0.01, abs(b) * 1e-6)
        hh = _beyond(highs[0]["price"], highs[1]["price"])
        hl = _beyond(lows[0]["price"], lows[1]["price"])
        lh = _beyond(highs[1]["price"], highs[0]["price"])
        ll = _beyond(lows[1]["price"], lows[0]["price"])
        if hh and hl:
            return "uptrend"
        if lh and ll:
            return "downtrend"
        return "range"
    # Fall back to the slope of recent closes.
    if not _clean:
        frame = sound_bars(frame)
    elif not exact_frame(frame):
        return "unclear"
    closes = frame["close"].tail(20) if len(frame) else frame.get("close", [])
    if len(closes) >= 10:
        slope = float(np.polyfit(np.arange(len(closes)), closes, 1)[0])
        atr = _atr(frame, _clean=_clean)
        if not math.isfinite(slope) or atr <= 0:
            return "unclear"
        if slope > 0.15 * atr:
            return "uptrend"
        if slope < -0.15 * atr:
            return "downtrend"
    return "unclear"


def _regime(frame: pd.DataFrame, atr: float, structure: str,
            _clean: bool = False) -> str:
    """Regime from the timeframe's OWN volatility + displacement."""
    if not _clean:
        frame = sound_bars(frame)
    elif not exact_frame(frame):
        return "unclear"
    atr_f = finite_number(atr)
    structure = plain_str(structure)
    if not len(frame) or atr_f is None or atr_f <= 0 \
            or structure not in STRUCTURES:
        return "unclear"
    atr = atr_f
    closes = frame["close"]
    if len(closes) < 30:
        return "unclear"
    disp = abs(float(closes.iloc[-1] - closes.iloc[-21]))
    rng = float(frame["high"].tail(20).max()
                - frame["low"].tail(20).min())
    if disp > 1.5 * atr and structure in ("uptrend", "downtrend"):
        return "trend"
    if rng < 1.2 * atr:
        return "compression"
    if structure == "range":
        return "range"
    return "transition"


def _levels(swings: list[dict]) -> list[dict]:
    levels: list[dict] = []
    seen = {}
    conflicted = set()
    for raw in plain_list(swings) or []:
        s = plain_dict(raw)
        if s is None or plain_str(s.get("kind")) not in (
                "high", "low"):
            continue
        price = finite_number(s.get("price"))
        if price is None or not 0 < price <= MAX_PRICE \
                or "ts" not in s:
            continue
        try:
            ts = to_utc(s["ts"])
        except ValueError:
            continue  # junk ts never rides downstream
        kind = ("resistance" if plain_str(s["kind"]) == "high"
                else "support")
        key = (kind, ts)
        if key in seen:
            if seen[key] != price:
                conflicted.add(key)
            continue
        seen[key] = price
        levels.append({"price": price, "kind": kind, "ts": ts})
    levels = [lv for lv in levels
              if (lv["kind"], lv["ts"]) not in conflicted]
    # Support above resistance at one stamp is forged: both
    # sides absent, never a level (intel9b).
    by_ts: dict = {}
    for lv in levels:
        by_ts.setdefault(lv["ts"], {})[lv["kind"]] = lv["price"]
    impossible = {ts for ts, pair in by_ts.items()
                  if "resistance" in pair and "support" in pair
                  and pair["resistance"] < pair["support"]}
    return [lv for lv in levels if lv["ts"] not in impossible]


def _dropped_closed(raw, frame: pd.DataFrame, timeframe: str,
                    as_of: pd.Timestamp):
    """See data.dropped_closed — one owner for the rule."""
    return dropped_closed(raw, frame, timeframe, as_of)


def get_timeframe_snapshot(
        symbol: str, timeframe: str, as_of: pd.Timestamp,
        frames: dict[str, pd.DataFrame] | None = None,
        data_dir=None, m1_dir=None) -> TimeframeState:
    """Independent snapshot of one timeframe at ``as_of`` (blueprint
    §4.1).  Reads ONLY that timeframe's own closed bars."""
    as_of = to_utc(as_of)
    symbol = canonical_symbol(symbol)
    if symbol is None:
        raise ValueError(
            f"symbol must be a canonical instrument: {symbol!r}")
    timeframe = plain_tf(timeframe)
    if timeframe is None:
        raise ValueError(f"unknown timeframe {timeframe!r}")
    if frames is None:
        from .data import load_frames
        frames = load_frames(as_of, data_dir=data_dir, m1_dir=m1_dir)
    plain_frames = plain_dict(frames)
    raw = plain_frames.get(timeframe) \
        if plain_frames is not None else None
    # Lookahead dead by construction: bars not closed by as_of are
    # excluded, never read and never an assert crash.  A naive or
    # corrupt clock is absent (sound_bars), not a TypeError here.
    frame = closed_bars(raw, timeframe, as_of)
    if not len(frame):
        return TimeframeState(
            symbol=symbol, timeframe=timeframe, as_of=as_of,
            last_close_ts=as_of, last_close=float("nan"),
            structure="unclear", regime="unclear", atr=0.0,
            n_bars=0, data_quality="missing",
            source=SOURCE_BY_TF[timeframe],
            provenance="no sound closed bars at or before as_of")
    last_ts = frame.index[-1]
    dropped, corrupt_recent = _dropped_closed(
        raw, frame, timeframe, as_of)
    # sound_bars runs once (inside closed_bars): every reader
    # below works on the already-sound frame.
    atr = _atr(frame, _clean=True, dropped=dropped)
    swings = _swings(frame, _clean=True, dropped=dropped)
    structure = _structure(frame, swings, _clean=True)
    regime = _regime(frame, atr, structure, _clean=True)
    # Stale is reported, never dressed as ok: a 2020 frame read at
    # a 2026 as_of is a stale read (relationships then claim
    # nothing from it), however clean its bars are.
    stale = is_stale(last_ts, timeframe, as_of)
    # Off-grid / overlapping bars are not bars of this clock
    # (M5 at :03, 1-minute bars filed as M5): a gap read,
    # never ok.
    defects = grid_defects(frame, timeframe)
    # Any foreign-scale print (an FX tail, or a foreign
    # high/low/open beside gold closes) poisons the read;
    # the median alone dressed it ok while last_close
    # printed 1.08 (reader11c), and close-only checks let a
    # BTC-scale high mint ATR 96075 as an ok read, as did a
    # mid-tape scale splice inside the gold band (reader12c).
    foreign = any(
        not symbol_scale_ok(symbol, v)
        for c in ("open", "high", "low", "close")
        for v in frame[c].tolist()) \
        or not tape_coherent(frame, symbol)
    gap = corrupt_recent > 0 or defects > 0 or foreign
    provenance = (f"atr14, pivot-window 3, structure from own swings; "
                  f"bars {len(frame)}, source {SOURCE_BY_TF[timeframe]}"
                  + (f"; STALE last bar {last_ts} vs as_of {as_of}"
                     if stale else "")
                  + (f"; GAP {corrupt_recent} corrupt bar(s) dropped "
                     f"in last 64 closed bars, time compressed"
                     if corrupt_recent else "")
                  + (f"; GAP {defects} off-grid/overlapping bar(s) "
                     f"for {timeframe}" if defects else "")
                  + ("; GAP foreign-scale bars for "
                     f"{symbol}" if foreign else ""))
    return TimeframeState(
        symbol=symbol, timeframe=timeframe, as_of=as_of,
        last_close_ts=last_ts, last_close=float(frame["close"].iloc[-1]),
        structure=structure, regime=regime, atr=atr,
        swings=tuple(swings), levels=tuple(_levels(swings)),
        n_bars=len(frame),
        data_quality="stale" if stale else "gap" if gap else "ok",
        source=SOURCE_BY_TF[timeframe], provenance=provenance)


def evaluate_timeframe(
        symbol: str, timeframe: str, as_of: pd.Timestamp,
        requested_analyses: list[str] | None = None,
        frames: dict[str, pd.DataFrame] | None = None,
        data_dir=None, m1_dir=None) -> TimeframeState:
    """Evaluate one timeframe, optionally restricting the analyses
    run (blueprint §4.1).  ``requested_analyses`` names the analyses
    wanted (structure, regime, swings, levels, volatility); None
    runs all.  The state is the same object a snapshot returns —
    one reader, one state owner per timeframe."""
    if requested_analyses is not None:
        # A bare string iterated its characters ("structure" ->
        # no analysis kept); junk containers crashed.  Exact list
        # of known analysis names, or a named error.
        known = ("structure", "regime", "swings", "levels",
                 "volatility")
        requested = plain_seq(requested_analyses)
        if requested is None or len(requested) != len(
                {plain_str(a) for a in requested}) or not all(
                plain_str(a) in known for a in requested):
            raise ValueError(
                f"requested_analyses must name analyses from "
                f"{known}, got {requested_analyses!r}")
        requested_analyses = [plain_str(a) for a in requested]
    state = get_timeframe_snapshot(symbol, timeframe, as_of, frames,
                                   data_dir, m1_dir)
    if requested_analyses is None:
        return state
    # Analyses are computed together by the reader; a restricted
    # request returns the same state with only the requested parts
    # populated (the rest are honest empties, never another
    # timeframe's values).
    keep = set(requested_analyses)
    return TimeframeState(
        symbol=state.symbol, timeframe=state.timeframe, as_of=state.as_of,
        last_close_ts=state.last_close_ts, last_close=state.last_close,
        structure=state.structure if "structure" in keep else "unclear",
        regime=state.regime if "regime" in keep else "unclear",
        atr=state.atr if "volatility" in keep else 0.0,
        swings=state.swings if "swings" in keep else (),
        levels=state.levels if "levels" in keep else (),
        n_bars=state.n_bars, data_quality=state.data_quality,
        source=state.source, provenance=state.provenance)


def get_timeframe_chart_spec(
        symbol: str, timeframe: str, as_of: pd.Timestamp,
        overlays=None, frames: dict[str, pd.DataFrame] | None = None,
        data_dir=None, m1_dir=None):
    """Chart spec for one timeframe (blueprint §4.1, §7.3).  The
    spec is built from the same canonical snapshot the reader
    produced — the renderer never invents a fact."""
    from .charts import build_chart_spec
    if frames is None:
        # Load once: state and frame from two loads could be
        # two different data versions (TOCTOU, intel7b).
        from .data import load_frames
        frames = load_frames(to_utc(as_of), data_dir=data_dir,
                             m1_dir=m1_dir)
    state = get_timeframe_snapshot(symbol, timeframe, as_of, frames,
                                   data_dir, m1_dir)
    plain_frames = plain_dict(frames)
    timeframe = plain_tf(timeframe)
    frame = plain_frames.get(timeframe) \
        if plain_frames is not None and timeframe else None
    return build_chart_spec(symbol, timeframe, as_of, frame, state,
                            overlays)
