"""Census-evidence consumer — the live MT5 path's read of the
capabilities the Phase 2 census found implemented but UNWIRED
(or, for the named candlestick taxonomy, absent).

One snapshot per evaluation bar, computed from CAUSAL inputs
only (the frames exactly as the runner holds them at emit
time; every detector below is trailing-only) and recorded on
the funnel evaluation record as ``evidence["census"]``:

- ``chart_patterns`` — features/patterns.py double top/bottom
  + head & shoulders, run on the record frame's reader states
  (the batch detector, consumed live at last);
- ``premium_discount`` — live/patterns.py ``premium_discount``
  (dealing-range EQ / premium-discount / OTE), consumed live;
- ``breaker_blocks`` / ``mitigation_blocks`` — live/patterns.py
  block helpers, consumed live;
- ``relative_strength`` — features/relstrength.py vs the DXY
  tracker's H1 frame (the peer the engine actually fetches;
  silver has no live feed and reports unavailable, never a
  fabricated value);
- ``candles.engulfing`` — live/revival.py ``has_engulfing``
  (the experiments/candles.py definition), which until now
  reached only the legacy paper loop;
- ``candles.taxonomy`` — live/candle_taxonomy.py named
  patterns (hammer / doji family / engulfing-by-name / …).

This is RECORDED EVIDENCE, surfaced truthfully in assessments.
No family currently carries a judgment read: premium/discount
and the named-candle taxonomy earned one in 6688404 but failed
confirmation on the full inversion population in the
2026-12-12 re-measure (execution/census_reads.py); every family
carries no decision weight, and their markers say so with the
measured reason.  Promotion of any further detector to the decision path
is the owner's measurement gate, not this consumer's business.
Every section degrades to an explicit ``unavailable`` with its
reason — never zeros, never invented values.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..features import patterns as _feat_patterns
from ..features import relstrength as _relstrength
from ..features.config import FeatureConfig
from ..reader.reader import MarketReader
from . import patterns as _live_patterns
from .candle_taxonomy import PATTERN_NAMES, detect_named_patterns
from .revival import has_engulfing as _has_engulfing

#: How many of the freshest blocks of each kind ride the record
#: (the full lists stay reproducible from the frame; the record
#: carries the actionable head, not an unbounded dump).
_MAX_BLOCKS = 3
#: Named-pattern lookback window, in bars, on each record.
_TAXONOMY_WINDOW = 10
#: The consumer's evidence window: detectors read at most this
#: many trailing bars of a frame.  Every wired detector's
#: memory is shorter — classical patterns die 150 bars after
#: forming (pat_max_age), the RS percentile spans 252 + a
#: 24-bar ROC, premium_discount looks back 120, the block
#: helpers 60 — so the window changes no last-bar read; it
#: bounds the per-bar cost of the read on long frames.
_EVIDENCE_WINDOW = 600


def _num(v):
    """JSON-safe float or None.  Bool/string are corrupt, never
    coerced into a recorded number; NaN/inf collapse to None."""
    if isinstance(v, (bool, str, bytes, complex)) \
            or type(v).__name__ == "bool_":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if np.isfinite(f) and abs(f) <= 1e15 else None


def _bounded(v, lo, hi):
    f = _num(v)
    if f is None or f < lo or (hi is not None and f > hi) \
            or (hi is None and f == lo):
        return None
    return f


def _exact_int(v, allowed=None):
    """Exact integer or None: bool/float-fraction/string junk is
    absent, never truncated into a direction or bar index."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, np.integer)) or (
            isinstance(v, float) and np.isfinite(v)
            and float(v).is_integer()):
        out = int(v)
    else:
        return None
    if abs(out) > 10 ** 9:
        return None
    if allowed is not None and out not in allowed:
        return None
    return out


def _str_or_none(v):
    """Clean one-line text or None: control characters,
    surrogates and unbounded strings never ride the record
    (a forged tf/detail could inject fake card lines)."""
    if not isinstance(v, str) or not v or len(v) > 200:
        return None
    if v != v.strip() or not all(ch.isprintable() for ch in v):
        return None
    return v


def _sound_frame(frame):
    """The frame as census evidence may read it, or None.

    A census read is stamped with its last bar: the index must
    be a real, monotonic clock (an unsorted frame's last row is
    an old bar; a RangeIndex stamp is fabricated), OHLC must be
    present once, and corrupt bars (non-numeric / non-finite /
    non-positive / high<low) are absent — dropped, never read
    as evidence.  Clean frames pass through unchanged."""
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2:
        return None
    if not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.hasnans \
            or not frame.index.is_monotonic_increasing:
        return None
    cols = list(frame.columns)
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return None
    out = frame[~frame.index.duplicated(keep="last")].copy()
    for c in ("open", "high", "low", "close"):
        dtype = out[c].dtype
        # String prices coerced and complex prices silently
        # discarded their imaginary part into recorded reads;
        # only real numeric dtypes are bars.
        if not pd.api.types.is_numeric_dtype(dtype) \
                or pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype):
            return None
        out[c] = pd.to_numeric(out[c], errors="coerce")
    o, h, l, c = (out[k].to_numpy(dtype=float)
                  for k in ("open", "high", "low", "close"))
    tol = 1e-6 * np.maximum(h, 1.0)
    sound = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
             & np.isfinite(c) & (o > 0) & (h > 0) & (l > 0)
             & (c > 0) & (h >= l) & (h <= 1e12)
             & (o >= l - tol) & (o <= h + tol)
             & (c >= l - tol) & (c <= h + tol))
    if sound.sum() < 2:
        return None
    if not sound.all():
        out = out[sound]
    return out


def _unavailable(reason):
    return {"status": "unavailable", "reason": reason}


def _section(fn, *args):
    """Sections fail independently and say so (module contract):
    one detector's crash is its own unavailable, never the
    whole snapshot silently swallowed by the runner."""
    try:
        out = fn(*args)
    except Exception as exc:  # noqa: BLE001 — benign: recorded evidence only
        return _unavailable(
            f"detector failed ({type(exc).__name__})")
    if not isinstance(out, dict) \
            or out.get("status") not in ("recorded",
                                         "unavailable"):
        return _unavailable("detector produced no usable read")
    return out


def _pattern_dict(inst, frame: pd.DataFrame) -> dict:
    formed = _exact_int(getattr(inst, "formed_at", None))
    return {
        "kind": _str_or_none(getattr(inst, "kind", None)),
        "direction": _exact_int(
            getattr(inst, "direction", None), allowed=(-1, 1)),
        "status": _str_or_none(getattr(inst, "status", None)),
        "formed_bar_ts": (str(frame.index[formed])
                          if formed is not None
                          and 0 <= formed < len(frame) else None),
        "neckline": _num(getattr(inst, "neckline", None)),
        "extreme": _num(getattr(inst, "extreme", None)),
        "target": _num(getattr(inst, "target", None))}


def _block_dict(b: dict, frame: pd.DataFrame,
                offset: int = 0) -> dict:
    idx = _exact_int(b.get("bar_index"))
    pos = idx + offset if idx is not None else None
    return {
        "kind": _str_or_none(b.get("kind")),
        "direction": _exact_int(b.get("direction"),
                                allowed=(-1, 1)),
        "top": _num(b.get("top")), "bottom": _num(b.get("bottom")),
        "level": _num(b.get("level")),
        "bar_ts": (str(frame.index[pos])
                   if pos is not None and 0 <= pos < len(frame)
                   else None)}


def chart_patterns_snapshot(frame: pd.DataFrame,
                            cfg: FeatureConfig) -> dict:
    """features/patterns.py at the frame's last bar: the active
    classical patterns + the pattern event (if any) on that bar."""
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable("no sound bars to evaluate")
    if not isinstance(cfg, FeatureConfig):
        cfg = FeatureConfig()
    states = MarketReader().read(frame)
    series = _feat_patterns.compute(frame, states, cfg)
    last = series[-1] if series else None
    if last is None:
        return _unavailable("no bars to evaluate")
    active = getattr(last, "active", None)
    event = getattr(last, "event", None)

    def _sound_pattern(inst):
        # A counted pattern is a real producer shape: known
        # kind/direction/status, positive levels.  Junk rows
        # (direction 0, forged kind, negative neckline) were
        # recorded and counted as active patterns.
        d = _pattern_dict(inst, frame)
        kinds = {"head_shoulders": -1, "double_top": -1,
                 "inv_head_shoulders": 1, "double_bottom": 1}
        if kinds.get(d["kind"]) != d["direction"] \
                or d["status"] not in ("active", "broken") \
                or any(d[k] is None or d[k] <= 0 for k in
                       ("neckline", "extreme", "target")):
            return None
        return d

    rows, seen = [], set()
    if isinstance(active, (list, tuple)):
        for inst in active:
            d = _sound_pattern(inst)
            if d is None:
                continue
            # Identity is kind/direction/status/formed bar: the
            # same pattern respelled with different levels is
            # one pattern, never two active counts.
            key = tuple(d[k] for k in (
                "kind", "direction", "status", "formed_bar_ts"))
            if key in seen:  # same pattern counted twice
                continue
            seen.add(key)
            rows.append(d)
    return {
        "status": "recorded",
        "active": rows,
        "event": (_sound_pattern(event)
                  if event is not None else None)}


def premium_discount_snapshot(frame: pd.DataFrame) -> dict:
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable("no sound bars to evaluate")
    pd_read = _live_patterns.premium_discount(frame)
    if not isinstance(pd_read, dict):
        return _unavailable("premium_discount produced no read")
    eq = _num(pd_read.get("eq"))
    if eq is None or eq <= 0:
        # An inf/NaN EQ is no read — recording it fabricated a
        # zone + allowed_direction off a corrupt range.
        return _unavailable(
            _str_or_none(pd_read.get("detail"))
            or "premium_discount produced no read")
    ote = pd_read.get("ote")
    if not isinstance(ote, dict):
        ote = {}
    zone = pd_read.get("zone")
    range_high = _num(pd_read.get("range_high"))
    range_low = _num(pd_read.get("range_low"))
    ote_low, ote_high = _num(ote.get("low")), _num(ote.get("high"))
    # Producer invariants (live/patterns.premium_discount):
    # positive range, zone and allowed_direction are one fact
    # stated twice, the OTE band and its midpoint lie inside
    # the dealing range.  A row breaking them is forged/corrupt
    # evidence, not a read (census5a).
    if range_high is None or range_low is None \
            or range_low <= 0 \
            or not range_low <= eq <= range_high \
            or (zone, _exact_int(
                pd_read.get("allowed_direction"),
                allowed=(-1, 1))) not in (("premium", -1),
                                          ("discount", 1)) \
            or (ote_low is not None and ote_high is not None
                and not range_low <= ote_low <= ote_high
                <= range_high) \
            or (_num(pd_read.get("ote_50")) is not None
                and not range_low
                <= _num(pd_read.get("ote_50")) <= range_high):
        return _unavailable("premium_discount produced no read")
    if ote_low is None or ote_high is None:
        # Auxiliary band absent/junk: nulled, never half-shown.
        ote_low = ote_high = None
    return {
        "status": "recorded",
        "zone": zone,
        "eq": eq,
        "range_high": range_high,
        "range_low": range_low,
        "ote_low": ote_low,
        "ote_high": ote_high,
        "ote_50": _num(pd_read.get("ote_50")),
        "allowed_direction": _exact_int(
            pd_read.get("allowed_direction"), allowed=(-1, 1)),
        "detail": _str_or_none(pd_read.get("detail"))}


def blocks_snapshot(frame: pd.DataFrame) -> tuple[dict, dict]:
    """Breaker + mitigation blocks (live/patterns.py helpers):
    counts + the freshest few of each kind.

    The legacy helpers index bars POSITIONALLY (``int(sub.index
    [i])`` is their bar_index) — they were written against the
    batch layer's integer-indexed frames and raise on a live
    datetime-indexed frame.  The consumer therefore feeds them
    a positional view of the same bars and maps bar_index back
    to the live frame's timestamps: the detectors run exactly
    as written, on exactly the live bars."""
    frame = _sound_frame(frame)
    if frame is None:
        un = _unavailable("no sound bars to evaluate")
        return dict(un), dict(un)
    positional = frame.reset_index(drop=True)

    # The helpers tail(lookback=60) internally, so their
    # bar_index is relative to that tail — mapping it straight
    # onto a longer frame stamped every freshest block with a
    # bar up to (len-60) bars too old.
    window = min(len(frame), 60)
    offset = len(frame) - window

    def _snap(blocks, kinds) -> dict:
        if not isinstance(blocks, (list, tuple)):
            return _unavailable("block detector produced no read")
        valid, seen = [], set()
        for b in blocks:
            if not isinstance(b, dict):
                continue
            top, bottom = _num(b.get("top")), _num(b.get("bottom"))
            level = _num(b.get("level"))
            kind = b.get("kind")
            direction = _exact_int(b.get("direction"),
                                   allowed=(-1, 1))
            idx = _exact_int(b.get("bar_index"))
            if top is None or bottom is None or bottom <= 0 \
                    or top < bottom or kind not in kinds \
                    or direction is None \
                    or kinds[kind] not in (None, direction) \
                    or idx is None or not 0 <= idx < window \
                    or (level is not None
                        and not bottom <= level <= top):
                continue
            # Identity is the band on its bar: a level-respelled
            # or opposite-direction twin is the same block
            # counted twice (census5a).
            key = (kind, top, bottom, idx)
            if key in seen:  # duplicate row, counted once
                continue
            seen.add(key)
            valid.append(b)
        valid.sort(key=lambda b: _exact_int(b.get("bar_index")),
                   reverse=True)
        return {"status": "recorded", "count": len(valid),
                "freshest": [_block_dict(b, frame, offset)
                             for b in valid[:_MAX_BLOCKS]]}
    return (_section(lambda: _snap(
                _live_patterns.breaker_blocks(positional),
                {"breaker": None})),
            _section(lambda: _snap(
                _live_patterns.mitigation_blocks(positional),
                {"bullish_ob": 1, "bearish_ob": -1})))


def relative_strength_snapshot(gold_h1: pd.DataFrame | None,
                               dxy_frame: pd.DataFrame | None,
                               cfg: FeatureConfig) -> dict:
    """features/relstrength.py at the last H1 bar, gold vs the
    DXY tracker's frame (the engine's one live peer)."""
    gold_h1 = _sound_frame(gold_h1)
    if gold_h1 is None:
        return _unavailable(
            "no sound H1 frame in scope for the RS read")
    if not isinstance(cfg, FeatureConfig):
        cfg = FeatureConfig()
    states = MarketReader().read(gold_h1)
    dxy_frame = _sound_frame(dxy_frame)
    peers = {"dollar": dxy_frame} if dxy_frame is not None \
        else None
    series = _relstrength.compute(gold_h1, states, cfg, peers)
    last = series[-1] if series else None
    if last is None:
        return _unavailable(
            "relative strength produced no state")

    def _peer(p) -> dict:
        # Exactly True is available; "false"/1 is corrupt, never
        # a fabricated peer read.
        available = getattr(p, "available", None) is True
        return {"available": available,
                "trend": _exact_int(getattr(p, "trend", None),
                                    allowed=(-1, 0, 1))
                if available else None,
                "percentile": _bounded(
                    getattr(p, "percentile", None), 0.0, 100.0)
                if available else None,
                "ratio": _bounded(
                    getattr(p, "ratio", None), 0.0, None)
                if available else None}

    dollar = _peer(getattr(last, "dollar", None))
    # Silver has no live feed (module contract): a producer row
    # claiming it available is forged, never recorded.  Score
    # is a mean of peer trends, so it lives in [-1, 1] and
    # exists only when a peer actually read (census5a).
    out = {"frame": "H1",
           "dollar": dollar,
           "silver": {"available": False, "trend": None,
                      "percentile": None, "ratio": None},
           "score": _bounded(getattr(last, "score", None),
                             -1.0, 1.0)
           if dollar["available"] else None}
    if dollar["available"]:
        out["status"] = "recorded"
    else:
        out["status"] = "unavailable"
        out["reason"] = ("no peer series usable at the last H1 "
                         "bar (DXY frame missing or fewer than "
                         "60 causally-aligned bars; silver has "
                         "no live feed)")
    return out


def candles_snapshot(frame: pd.DataFrame) -> dict:
    """Engulfing (revival/experiments definition, last two
    closed bars) + the named-pattern taxonomy (last
    ``_TAXONOMY_WINDOW`` bars) on the record frame."""
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable("no sound bars to evaluate")
    o = frame["open"].to_numpy(dtype=float)
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    c = frame["close"].to_numpy(dtype=float)
    t = len(frame) - 1
    direction = 0
    if _has_engulfing(o, h, l, c, t, 1):
        direction = 1
    elif _has_engulfing(o, h, l, c, t, -1):
        direction = -1
    return {
        "status": "recorded",
        "engulfing": {
            "direction": direction,
            "checked": "last two bars (t, t-1)",
            "detector": "live/revival.has_engulfing "
                        "(experiments/candles.engulfing)"},
        "taxonomy": _taxonomy(frame)}


def _taxonomy(frame) -> list:
    hits = detect_named_patterns(frame, window=_TAXONOMY_WINDOW)
    if not isinstance(hits, (list, tuple)):
        return []
    out, seen = [], set()
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        name = _str_or_none(hit.get("name"))
        direction = _exact_int(hit.get("direction"),
                               allowed=(-1, 0, 1))
        bar_index = _exact_int(hit.get("bar_index"))
        bars_ago = _exact_int(hit.get("bars_ago"))
        # Producer bounds: completing bar inside the frame,
        # age inside the taxonomy window.  Negative/huge ages
        # and duplicate hits inflated the recorded census.
        # Declared names only (a homoglyph/zero-width respell
        # or an invented pattern is not census evidence), and
        # age must agree with the completing bar — a forged
        # bars_ago made an old pattern read fresh (census5a).
        if name not in PATTERN_NAMES or direction is None \
                or bar_index is None \
                or not 0 <= bar_index < len(frame) \
                or bars_ago is None \
                or bars_ago != len(frame) - 1 - bar_index \
                or not 0 <= bars_ago < _TAXONOMY_WINDOW:
            continue
        key = (name, bar_index)
        if key in seen:
            continue
        seen.add(key)
        # Only the producer's own fields ride the record; a
        # junk extra field (inf/object) must not leak into
        # the journaled snapshot.
        out.append({
            "name": name, "direction": direction,
            "bar_index": bar_index,
            # Stamp derived from the frame, never trusted from
            # the producer row.
            "bar_ts": str(frame.index[bar_index]),
            "bars_ago": bars_ago})
    return out


def census_snapshot(*, frame: pd.DataFrame | None, tf: str,
                    h1_frame: pd.DataFrame | None = None,
                    dxy_frame: pd.DataFrame | None = None,
                    cfg: FeatureConfig | None = None) -> dict:
    """The full census-evidence snapshot for ONE evaluation
    record.  Frame-derived sections read the record's own
    frame; relative strength reads the H1/DXY pair the engine
    tracks.  Sections fail independently and say so."""
    if not isinstance(cfg, FeatureConfig):
        cfg = FeatureConfig()
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable(
            "no sound evaluation frame in scope at emit time")
    if len(frame) > _EVIDENCE_WINDOW:
        frame = frame.iloc[-_EVIDENCE_WINDOW:]
    if isinstance(h1_frame, pd.DataFrame) \
            and len(h1_frame) > _EVIDENCE_WINDOW:
        h1_frame = h1_frame.iloc[-_EVIDENCE_WINDOW:]
    breakers, mitigation = blocks_snapshot(frame)
    return {
        "status": "recorded",
        "frame": _str_or_none(tf) or "unknown",
        "bar_ts": str(frame.index[-1]),
        "basis": "detector reads on the frame as held at emit "
                 "time; recorded evidence only — no census "
                 "family carries decision weight "
                 "(execution/census_reads.py, measured)",
        "chart_patterns": _section(
            chart_patterns_snapshot, frame, cfg),
        "premium_discount": _section(
            premium_discount_snapshot, frame),
        "breaker_blocks": breakers,
        "mitigation_blocks": mitigation,
        "relative_strength": _section(
            relative_strength_snapshot, h1_frame, dxy_frame, cfg),
        "candles": _section(candles_snapshot, frame)}


def census_unavailable(reason: str) -> dict:
    """The explicit not-recorded shape (warmup/replay
    evaluations, or no live frame in scope): the consumer is
    wired, this record carries no snapshot — a marked absence,
    never a fabricated read."""
    return {"status": "not_recorded",
            "reason": _str_or_none(reason)
            or "census evidence not recorded"}
