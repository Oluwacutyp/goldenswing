"""Auto-trendlines from CONFIRMED fractal swings (Phase 4).

A support line is drawn through two HIGHER swing lows, a resistance
line through two LOWER swing highs — the geometry a trader draws by
hand.  A line becomes *known* on the confirmation bar of its second
anchor, so everything downstream is causal: anchors are confirmed
swings, the between-anchor validation only inspects bars up to the
second anchor, and touches/breaks are evaluated bar-by-bar from the
creation bar onward.

Lifecycle (one state machine per line)::

    FORMING --(retest touch)--> ACTIVE --(close through)--> BROKEN
       |                          |
       +----(age / drift)---------+----> EXPIRED

- **FORMING**: two anchors, never retested.  Two points are a guess.
- **ACTIVE**: at least one retest touch since creation — the third
  contact is what validates a line in trader practice.
- **Touch / bounce**: the bar's wick reaches the line (within
  ``tl_tol_atr``) and the close stays on the live side.  A touch whose
  close decisively rejects the line (>= 0.25 ATR back on the live
  side) is a **bounce**.  Touches re-arm only after price spends
  ``tl_rearm_bars`` away from the line, so one approach = one touch.
- **BROKEN**: a close through the line by more than the tolerance.
  Terminal; the break is an EVENT on that bar (with displacement it
  is a structure event — see gating.py).
- **EXPIRED**: older than ``tl_max_age`` bars, or the line has
  drifted more than ``tl_max_drift_atr`` from price.  Silent.

Near-parallel duplicates are suppressed at creation (same direction,
line price within 0.25 ATR at the creation bar and slope within 25%):
the older line keeps ownership of that geometry.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .common import finite_positive, ohlcv_arrays
from .config import FeatureConfig
from .state import Trendline, TrendlineEvent, TrendlinesState

# Config is sanitized at construction, but a mutated field must
# not crash the live builder or mint touches: junk reads as the
# field default, exactly as FeatureConfig.__post_init__ rules.
_TL_DEFAULTS = {
    name: FeatureConfig.__dataclass_fields__[name].default
    for name in ("tl_min_sep", "tl_tol_atr", "tl_slope_min_atr",
                 "tl_slope_max_atr", "tl_max_age", "tl_max_drift_atr",
                 "tl_max_lines", "tl_rearm_bars")}


def _cfg_int(cfg, name: str, lo: int) -> int:
    v = getattr(cfg, name, None)
    if isinstance(v, bool) or not isinstance(v, int) \
            or abs(v) > 10 ** 7:
        v = _TL_DEFAULTS[name]
    return max(lo, v)


def _cfg_float(cfg, name: str) -> float:
    v = getattr(cfg, name, None)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return float(_TL_DEFAULTS[name])
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return float(_TL_DEFAULTS[name])
    return max(0.0, f) if math.isfinite(f) \
        else float(_TL_DEFAULTS[name])


@dataclass(slots=True)
class _Line:
    direction: int
    i1: int
    p1: float
    i2: int
    p2: float
    slope: float
    created_at: int
    touches: int = 0
    last_touch_at: int | None = None
    state: str = "FORMING"
    bars_away: int = 10 ** 9     # bars since price was last near

    def price_at(self, t: int) -> float:
        return self.p1 + self.slope * (t - self.i1)

    def snapshot(self, state: str | None = None) -> Trendline:
        return Trendline(
            self.direction, self.i1, self.p1, self.i2,
            self.p2, self.slope, self.created_at,
            self.touches, self.last_touch_at,
            state or self.state)


class _Builder:
    """Streaming trendline builder/manager (creation and lifecycle
    kept separate, mirroring the MQL5 builder/manager split)."""

    def __init__(self, df: pd.DataFrame, cfg: FeatureConfig):
        self.cfg = cfg if cfg is not None else FeatureConfig()
        self.stream: list[tuple] = []        # (kind, price, index, conf)
        # Perf6: per-kind streams (append order preserved) so
        # _try_create scans only its own kind, backwards.
        self._stream_by_kind: dict[str, list[tuple]] = {
            "high": [], "low": []}
        self.seen: set[tuple] = set()
        # Perf6: per-kind seen-index sets (the tuple set stays
        # authoritative for subclasses; rebuilt if it drifts).
        self._seen_by_kind: dict[str, set] = {"high": set(), "low": set()}
        self.lines: list[_Line] = []
        self._index_key = None
        self._last_t = -1
        self._now = -1
        self._adopt(df)

    def _adopt(self, df) -> None:
        """Point the OHLC arrays at ``df``; junk is absent data
        (empty arrays), never a crash or stale bars."""
        if isinstance(df, pd.DataFrame) \
                and not df.columns.has_duplicates \
                and not (isinstance(df.index, pd.DatetimeIndex)
                         and not df.index.is_monotonic_increasing):
            # Duplicate columns are a respelled price series and
            # a reversed timestamp index reads row order as time
            # backwards: absent data.  (Exact duplicate rows in
            # real exports keep position identity — tolerated,
            # as every position-based reader here does.)
            a = ohlcv_arrays(df)
            self.high, self.low, self.close = \
                a["high"], a["low"], a["close"]
            idx = df.index
            self._index_key = idx.asi8.copy() \
                if isinstance(idx, pd.DatetimeIndex) \
                else np.asarray(idx).copy()
        else:
            empty = np.full(0, np.nan)
            self.high = self.low = self.close = empty
            self._index_key = None
        self._point_arrays()
        if hasattr(self, "open"):
            self.open = ohlcv_arrays(df)["open"] \
                if isinstance(df, pd.DataFrame) \
                else np.full(0, np.nan)

    def _reset(self) -> None:
        self.stream = []
        self._stream_by_kind = {"high": [], "low": []}
        self.seen = set()
        self._seen_by_kind = {"high": set(), "low": set()}
        self.lines = []
        self._last_t = -1
        self._now = -1

    def _point_arrays(self) -> None:
        # Perf6 derived views of the OHLC arrays: python-float
        # lists for the small-span loop, a finite mask, and a
        # shared index arange for the vectorised span.  Identical
        # values/arithmetic everywhere they are read.
        self._high_l = self.high.tolist()
        self._low_l = self.low.tolist()
        self._close_l = self.close.tolist()
        self._finite = np.isfinite(self.high) \
            & np.isfinite(self.low) & np.isfinite(self.close)
        self._idx = np.arange(len(self.close))

    # ------------------------------------------------------------- ingest
    def _ingest(self, s) -> list[tuple]:
        """Newly confirmed swings at state ``s`` (returned so the
        builder can try to anchor lines on them).  A junk state,
        list or swing object is absent, never a crash; an anchor
        priced where price never printed on its bar is absent,
        never a line (the body-anchor subclass overrides this
        ingest and prices anchors from the bar itself)."""
        new = []
        try:
            s_index = getattr(s, "index", None)
        except Exception:  # noqa: BLE001 - lying state is absent
            return new
        if type(s_index) is not int:
            return new
        seen = self.seen
        by_kind = self._seen_by_kind
        if len(by_kind["high"]) + len(by_kind["low"]) != len(seen):
            by_kind = {"high": set(), "low": set()}
            for _k, _i in seen:
                if _k in by_kind:
                    by_kind[_k].add(_i)
            self._seen_by_kind = by_kind
        for attr, want_kind in (("recent_swing_highs", "high"),
                                ("recent_swing_lows", "low")):
            try:
                lst = getattr(s, attr, None)
            except Exception:  # noqa: BLE001, S112 - lying state absent
                continue
            if not isinstance(lst, (list, tuple)):
                continue
            for sp in lst[-256:]:
                # Seen-first fast path (perf3): a known anchor is
                # never re-added whatever its other fields read —
                # the full validation below reaches the same skip.
                try:
                    kind = getattr(sp, "kind", None)
                    sp_index = getattr(sp, "index", None)
                except Exception:  # noqa: BLE001, S112 - lying swing absent
                    continue
                if kind != want_kind:
                    continue        # misfiled swing is absent
                if kind in ("high", "low") \
                        and type(sp_index) is int \
                        and sp_index in by_kind[kind]:
                    continue
                try:
                    price = getattr(sp, "price", None)
                    conf = getattr(sp, "confirmed_at", None)
                except Exception:  # noqa: BLE001, S112 - lying swing absent
                    continue
                if not finite_positive(price):
                    continue
                # Capture once: a lying float subclass must not
                # attest one price and store another.
                price = float(price)
                # Exact int stamps only: int("30"), int(True) and
                # int(30.9) all coerced junk into an anchor.
                if type(sp_index) is not int or type(conf) is not int:
                    continue
                idx_i, conf_i = sp_index, conf
                key = (kind, idx_i)
                # Anchor must exist by now: a future anchor with a
                # past confirmation stamp is lookahead, absent.
                # An anchor at/past the frame end (idx >= len(df))
                # is a bar that does not exist, whatever the
                # state's clock claims.
                if idx_i < 0 or conf_i < idx_i \
                        or idx_i >= len(self.close) \
                        or conf_i >= len(self.close):
                    continue
                # The frame itself must attest the anchor price:
                # it IS that bar's high/low (reader swings are
                # fractal extremes), on a sound bar.
                printed = self.high[idx_i] if kind == "high" \
                    else self.low[idx_i]
                if not math.isfinite(printed) or abs(
                        float(price) - printed) > max(
                        1e-9, abs(printed) * 1e-12):
                    continue
                # The state's clock may not run ahead of the bar
                # being updated: an anchor confirmed after ``t``
                # is future knowledge however the state stamps it.
                horizon = min(s_index, self._now) \
                    if self._now >= 0 else s_index
                if key not in seen and conf_i <= horizon \
                        and idx_i <= horizon:
                    seen.add(key)
                    by_kind[kind].add(idx_i)
                    entry = (kind, price, idx_i, conf_i)
                    self.stream.append(entry)
                    self._stream_by_kind[kind].append(entry)
                    new.append(entry)
        return new

    def extend(self, df: pd.DataFrame) -> None:
        """Point the OHLC arrays at a longer frame (live loop).

        The builder snapshots numpy arrays at construction; a growing
        live frame needs them re-pointed before ``update`` is called
        for the new bars.  Purely additive — batch construction is
        untouched.

        Only a frame whose prefix IS the bars already read keeps
        the builder's anchors/lines (the last old bar may revise —
        the forming bar).  A shifted rolling window, a revised
        history or a junk frame resets: carried anchor indices
        would otherwise point at bars that never held them, and
        stale bars would keep minting touches."""
        old_len = len(self.close)
        old_open = getattr(self, "open", None)
        old = (self.high, self.low, self.close, self._index_key)
        self._adopt(df)
        if old_len == 0:
            return
        keep = len(self.close) >= old_len
        if keep and old[3] is not None:
            new_key = self._index_key
            keep = new_key is not None \
                and len(new_key) >= old_len \
                and bool((new_key[:old_len] == old[3]).all())
        if keep and old_open is not None:
            # The body-anchor subclass prices anchors from opens:
            # a revised open history is a revised history.
            new_open = getattr(self, "open", None)
            keep = new_open is not None \
                and len(new_open) >= old_len
            if keep:
                a = new_open[:old_len - 1]
                b = old_open[:old_len - 1]
                keep = bool(((a == b)
                             | (np.isnan(a) & np.isnan(b))).all())
        if keep:
            # Prefix bars identical (NaN-aware), last old bar exempt.
            for new_arr, old_arr in zip(
                    (self.high, self.low, self.close), old[:3]):
                a = new_arr[:old_len - 1]
                b = old_arr[:old_len - 1]
                if not bool(((a == b)
                             | (np.isnan(a) & np.isnan(b))).all()):
                    keep = False
                    break
        if not keep:
            self._reset()

    # ----------------------------------------------------------- creation
    def _try_create(self, t: int, swing: tuple, atr: float) -> None:
        cfg = self.cfg
        kind, p2, i2, _conf = swing
        d = 1 if kind == "low" else -1
        # Perf6: the last 12 same-kind priors before i2, collected
        # backwards — exactly the filtered list's tail, reversed
        # (the loop below walks newest first either way).
        priors = []
        by_kind = self._stream_by_kind
        if len(by_kind["high"]) + len(by_kind["low"]) \
                == len(self.stream):
            for x in reversed(by_kind.get(kind, ())):
                if x[2] < i2:
                    priors.append(x)
                    if len(priors) == 12:
                        break
        else:
            # A subclass fed ``stream`` directly (experiments'
            # body-anchor builder) — the original scan, verbatim.
            priors = [x for x in self.stream
                      if x[0] == kind and x[2] < i2][-12:]
            priors.reverse()
        min_sep = _cfg_int(cfg, "tl_min_sep", 1)
        slope_min = _cfg_float(cfg, "tl_slope_min_atr")
        slope_lo = slope_min * atr
        slope_hi = max(_cfg_float(cfg, "tl_slope_max_atr"),
                       slope_min) * atr
        tol = _cfg_float(cfg, "tl_tol_atr") * atr
        for _k, p1, i1, _c in priors:
            if i2 - i1 < min_sep:
                continue
            if d == 1 and not p2 > p1:
                continue                    # support needs HIGHER lows
            if d == -1 and not p2 < p1:
                continue                    # resistance needs LOWER highs
            slope = (p2 - p1) / (i2 - i1)
            if not math.isfinite(slope) \
                    or not (slope_lo <= abs(slope) <= slope_hi):
                continue
            # Validation runs to the creation bar, not just the
            # second anchor: a line price already cut through
            # between anchor confirmation and now was dead when
            # first known, and a close through on the creation
            # bar itself is not a break event for a line that
            # never lived.
            if not self._valid_between(i1, p1, slope, d, t, atr):
                continue
            close_t = self._close_l[t] if 0 <= t < len(self.close) \
                else float("nan")
            lp_t = p1 + slope * (t - i1)
            if not math.isfinite(close_t) \
                    or (d == 1 and close_t < lp_t - tol) \
                    or (d == -1 and close_t > lp_t + tol):
                continue
            if self._is_duplicate(t, d, i1, p1, slope, atr):
                continue
            self.lines.append(_Line(
                direction=d, i1=i1, p1=p1, i2=i2, p2=p2, slope=slope,
                created_at=t))
            self._cap_lines(d)
            return                          # one line per new swing

    def _valid_between(self, i1: int, p1: float, slope: float, d: int,
                       end: int, atr: float) -> bool:
        """No close (and no extreme) may violate the line from the
        first anchor to ``end`` (exclusive) — a line price already
        cut through was never a line."""
        tol = _cfg_float(self.cfg, "tl_tol_atr") * atr
        if end - i1 > 24:
            # Vectorised span (perf3): identical elementwise
            # arithmetic/comparisons; any unknown or violating
            # bar refuses, as the loop's first refusal did.
            seg = slice(i1 + 1, end)
            low, high, close = self.low[seg], self.high[seg], \
                self.close[seg]
            if not self._finite[seg].all():
                return False
            lp = p1 + slope * (self._idx[seg] - i1)
            if d == 1:
                return not bool(((low < lp - tol)
                                 | (close < lp - tol)).any())
            return not bool(((high > lp + tol)
                             | (close > lp + tol)).any())
        low_l, high_l, close_l = self._low_l, self._high_l, self._close_l
        finite = self._finite
        for k in range(i1 + 1, end):
            if not finite[k]:
                return False            # unknown bar: no validation
            lp = p1 + slope * (k - i1)
            if d == 1 and (low_l[k] < lp - tol
                           or close_l[k] < lp - tol):
                return False
            if d == -1 and (high_l[k] > lp + tol
                            or close_l[k] > lp + tol):
                return False
        return True

    def _is_duplicate(self, t: int, d: int, i1: int, p1: float,
                      slope: float, atr: float) -> bool:
        """Near-parallel check: an existing live line in the same
        direction whose price at bar ``t`` is within 0.25 ATR of the
        candidate's AND whose slope is within 25% owns that geometry
        already — the candidate is suppressed."""
        cand_price = p1 + slope * (t - i1)
        for ln in self.lines:
            if ln.direction != d:
                continue
            if abs(ln.p1 + ln.slope * (t - ln.i1) - cand_price) \
                    <= 0.25 * atr \
                    and abs(ln.slope - slope) \
                    <= 0.25 * max(abs(slope), 1e-12):
                return True
        return False

    def _cap_lines(self, d: int) -> None:
        cap = _cfg_int(self.cfg, "tl_max_lines", 0)
        same = [ln for ln in self.lines if ln.direction == d]
        if len(same) <= cap:
            return
        same.sort(key=lambda ln: (ln.touches, ln.created_at),
                  reverse=True)
        keep = {id(ln) for ln in same[:cap]}
        self.lines = [ln for ln in self.lines
                      if ln.direction != d or id(ln) in keep]

    # ---------------------------------------------------------- lifecycle
    def update(self, t: int, s) -> TrendlinesState:
        if isinstance(t, bool) or not isinstance(t, int) \
                or not 0 <= t < len(self.close) \
                or t <= self._last_t:
            # A replayed / out-of-order bar is not a new bar:
            # it must not re-mint touches, breaks or rearm time.
            return TrendlinesState(active=(), events=())
        self._last_t = t
        self._now = t
        close_t, low_t, high_t = \
            self._close_l[t], self._low_l[t], self._high_l[t]
        try:
            atr_raw = getattr(s, "atr", None)
        except Exception:  # noqa: BLE001
            atr_raw = None
        if finite_positive(atr_raw):
            atr_raw = float(atr_raw)   # capture once (lying float)
        # An ATR larger than price itself (or a tolerance that
        # swallows price) makes every bar "near" the line and
        # mints touches: absent measurement, ingest only.
        atr_ok = finite_positive(atr_raw) \
            and finite_positive(close_t) \
            and float(atr_raw) <= close_t
        atr = float(atr_raw) if atr_ok else float("nan")
        tol = _cfg_float(self.cfg, "tl_tol_atr") * atr
        if atr_ok and not (math.isfinite(tol) and tol < close_t):
            atr_ok = False
            atr = float("nan")
            tol = float("nan")
        if atr_ok:
            for swing in self._ingest(s):
                self._try_create(t, swing, atr)
        else:
            self._ingest(s)

        events: list[TrendlineEvent] = []
        snapshot: list[Trendline] = []
        survivors: list[_Line] = []
        max_age = _cfg_int(self.cfg, "tl_max_age", -10 ** 9)
        max_drift = _cfg_float(self.cfg, "tl_max_drift_atr") * atr
        rearm = _cfg_int(self.cfg, "tl_rearm_bars", 0)
        bounce_at = 0.25 * atr
        known = atr_ok and math.isfinite(close_t) \
            and math.isfinite(low_t) and math.isfinite(high_t)
        for ln in self.lines:
            lp = ln.p1 + ln.slope * (t - ln.i1)
            if t - ln.created_at > max_age:
                continue                    # EXPIRED, silently
            if not known:
                # Unknown bar / measurement: the line is neither
                # touched, broken, drift-expired nor re-armed.
                # Corrupt bars are not bars spent away.
                survivors.append(ln)
                snapshot.append(Trendline(
                    ln.direction, ln.i1, ln.p1, ln.i2, ln.p2,
                    ln.slope, ln.created_at, ln.touches,
                    ln.last_touch_at, ln.state))
                continue
            if abs(close_t - lp) > max_drift:
                continue                    # EXPIRED, silently
            if ln.direction == 1:
                broken = close_t < lp - tol
                near = low_t <= lp + tol and not broken
            else:
                broken = close_t > lp + tol
                near = high_t >= lp - tol and not broken
            if broken:
                events.append(TrendlineEvent(
                    kind="break", direction=ln.direction, line_price=lp,
                    touches=ln.touches))
                snapshot.append(Trendline(
                    ln.direction, ln.i1, ln.p1, ln.i2, ln.p2,
                    ln.slope, ln.created_at, ln.touches,
                    ln.last_touch_at, "BROKEN"))
                continue
            if near:
                if ln.bars_away >= rearm \
                        and t > ln.created_at:
                    ln.touches += 1
                    ln.last_touch_at = t
                    ln.state = "ACTIVE"
                    rejection = (close_t - lp) * ln.direction
                    kind = "bounce" if rejection >= bounce_at else "touch"
                    events.append(TrendlineEvent(
                        kind=kind, direction=ln.direction,
                        line_price=lp, touches=ln.touches))
                ln.bars_away = 0
            else:
                ln.bars_away += 1
            survivors.append(ln)
            snapshot.append(Trendline(
                ln.direction, ln.i1, ln.p1, ln.i2, ln.p2, ln.slope,
                ln.created_at, ln.touches, ln.last_touch_at, ln.state))
        self.lines = survivors
        return TrendlinesState(active=tuple(snapshot),
                               events=tuple(events))


def compute(df: pd.DataFrame, states, cfg: FeatureConfig
            ) -> list[TrendlinesState]:
    if states is None or isinstance(states, (str, bytes, dict)):
        return []
    try:
        iterator = iter(states)
    except TypeError:
        return []
    try:
        materialised = list(iterator)
    except Exception:  # noqa: BLE001 - a raising state stream
        return []               # is absent, never a partial read
    builder = _Builder(df, cfg)
    return [builder.update(t, s)
            for t, s in enumerate(materialised)]
