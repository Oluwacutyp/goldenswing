"""Unregistered intelligence, wired to a surface (wiring lane
2026-12-12).

Five measured playbook families live in the repo but are NOT in
the playbook registry — registration is the owner's call on the
measured numbers, never a wiring lane's.  Before this module,
four of the five were unreachable from the live path entirely:
built, measured, shipped, and invisible to the running engine.
That is the disconnect this module closes: every unregistered
family now has a standing live read on /status (evidence only —
nothing here can place, block, or size an order), its measured
verdict attached, and registration stays one PlaybookSpec line
in playbook_registry.py when the owner calls it.

Verdicts are from the lane records named in each entry; numbers
are copied, not recomputed.  Live reads are bounded tails and
fail honest ("nothing read"), never invented.
"""
from __future__ import annotations

import math
import re
import threading
import unicodedata
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

# name -> (measured verdict, lane record, registration shape)
UNREGISTERED_CATALOG = MappingProxyType({
    "macd_momentum": (
        ("owner method primary n=316 exp -0.046R PF 0.89, grade "
         "inverted; dashboard already on /status"),
        "gs-macd-engine-verify",
        "register only on owner call against those numbers",
    ),
    "owner_method": (
        ("all-align SMA + break-retest/breaker + confirmation + "
         "M5 structure +0.102R PF 1.19 n=520 both halves +; "
         "fade-H4 rejected on gold"),
        "gs-owner-method-verify",
        "adoptable shape desk-ready; registration owner's call",
    ),
    "sweep_reclaim": (
        ("+0.079R n=407 PF 1.13; A+ +0.105 both halves +, "
         "B -0.23; strict A+-only n=212 +0.085"),
        "gs-tradingview-mining-verify",
        "strict A+-only is the live shape if registered",
    ),
    "sequence_composition": (
        ("conviction-sequenced: breaker +0.170 n=70, two_touch "
         "+0.179 n=62, ob_retest rescued -0.066 solo -> +0.076 "
         "n=88 both halves +; break_retest dies composed"),
        "gs-sequence-verify",
        "breaker / two_touch conviction-seq are candidates",
    ),
    "market_maker": (
        ("displacement entry +0.390R PF 2.01 n=34 both halves + "
         "(draw-on-liquidity bias); retest entry gives it back"),
        "gs-sequence-verify",
        "displacement-entry shape only; retest is the add",
    ),
})

_TAILS = {"M15": 3000, "M5": 9000, "H1": 800, "H4": 300, "D1": 120}

#: Confusable column twins (census13b): a cl\u043ese /
#: cl\u056fse column beside close is a second identity
#: claiming the close slot; the tail read one and ignored
#: the other.
_COL_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03bf": "o",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p",
    "\u03c4": "t", "\u03c7": "x",
    # Census13b confusable scripts beyond Cyrillic/Greek:
    # Armenian/Cherokee/Canadian/IPA/Coptic/accented twins
    # of verdict/outcome/eligible keys and refusal labels
    # minted ordered beside a fill (vեrdict, outcᐅme,
    # ⲁbstain, rեfused).  Curated shape mirrors the
    # judge13a/geo13 tables.
    "\u0561": "a", "\u0565": "e", "\u056b": "i",
    "\u056f": "k", "\u0570": "h", "\u0574": "m",
    "\u0575": "y", "\u0576": "n", "\u0578": "n",
    "\u057a": "p", "\u057c": "r", "\u057e": "v",
    "\u057f": "t", "\u0580": "r", "\u0581": "c",
    "\u0582": "u", "\u0583": "p", "\u0585": "o",
    "\u0586": "f", "\u057d": "u",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a",
    "\u13b3": "w", "\u13bb": "h", "\u13cc": "s",
    "\u13cd": "s", "\u13d2": "r", "\u13d6": "t",
    "\u13de": "l",
    "\u1401": "e", "\u1405": "a", "\u140c": "l",
    "\u1410": "o", "\u141f": "t", "\u1426": "b",
    "\u1429": "p", "\u1438": "k", "\u144e": "n",
    "\u1455": "c", "\u146d": "d", "\u1483": "s",
    "\u1490": "y", "\u14aa": "m", "\u14c7": "n",
    "\u14d0": "o", "\u1505": "w", "\u1515": "w",
    "\u1526": "x", "\u1546": "z",
    "\u0251": "a", "\u0252": "a", "\u0254": "o",
    "\u0259": "e", "\u025b": "e", "\u0261": "g",
    "\u0269": "i", "\u0275": "o", "\u0280": "r",
    "\u0282": "s", "\u0283": "s", "\u0288": "t",
    "\u028a": "u", "\u028c": "v", "\u0299": "b",
    "\u029c": "h", "\u029f": "l", "\u01a5": "p",
    "\u2c80": "a", "\u2c81": "a", "\u2c82": "b",
    "\u2c83": "b", "\u2c88": "e", "\u2c89": "e",
    "\u2c8e": "h", "\u2c8f": "h", "\u2c92": "i",
    "\u2c93": "i", "\u2c94": "k", "\u2c95": "k",
    "\u2c98": "m", "\u2c99": "m", "\u2c9a": "n",
    "\u2c9b": "n", "\u2c9e": "o", "\u2c9f": "o",
    "\u2ca0": "p", "\u2ca1": "p", "\u2ca2": "p",
    "\u2ca3": "p", "\u2ca4": "c", "\u2ca5": "c",
    "\u2ca6": "t", "\u2ca7": "t", "\u2ca8": "y",
    "\u2ca9": "y", "\u2cac": "x", "\u2cad": "x",
    "\u2cb0": "w", "\u2cb1": "w",
    "\u00f8": "o", "\u00e6": "ae", "\u0153": "oe",
    "\u00f0": "d", "\u00fe": "p", "\u0142": "l",
    "\u0111": "d", "\u0127": "h", "\u0167": "t",
    "\u0192": "f", "\u017f": "s"})


def _fold_col(name) -> str:
    if type(name) is not str:
        return ""
    out = unicodedata.normalize("NFKD", name)
    out = "".join(
        ch for ch in out
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
        and not 0xFE00 <= ord(ch) <= 0xFE0F
        and not 0xE0000 <= ord(ch) <= 0xE007F)
    return out.translate(_COL_CONFUSABLES).casefold()


def _tail(frames: dict, tf: str):
    """The sound tail a standing read may consume, or None.

    NaN/string/unsorted/duplicate-clock bars read as a live
    bias ("flat" off an all-NaN frame, "long" off string
    closes and a reversed clock) — corrupt evidence is
    absent evidence (census5a).  Frames without a clock
    column/index keep their existing shape; a clock that is
    present must be real and strictly increasing."""
    import numpy as np
    import pandas as pd

    # Exact plain containers only (census6a): a dict subclass
    # can claim a frame it does not store, an evil key can
    # claim the "M15" slot it does not spell, and a DataFrame
    # subclass can lie about its stored bars.
    if type(frames) is not dict or len(frames) > 64 \
            or any(type(k) is not str for k in frames):
        return None
    df = dict.get(frames, tf)
    if type(df) is not pd.DataFrame or len(df) == 0:
        return None
    cols = list(df.columns)
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return None
    if any(type(c) is str and c not in (
            "open", "high", "low", "close", "time")
            and _fold_col(c) in (
                "open", "high", "low", "close", "time")
            for c in cols):
        return None
    # Deep copy: the tail must not alias the caller's frame
    # (mutation after the cache key is computed would poison
    # the cached lines; a detector must not mutate live bars).
    out = df.iloc[-_TAILS[tf]:].reset_index(
        drop=True).copy(deep=True)
    arrays = {}
    for c in ("open", "high", "low", "close"):
        dtype = out[c].dtype
        if not pd.api.types.is_numeric_dtype(dtype) \
                or pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype):
            return None
        arrays[c] = out[c].to_numpy(dtype=float)
    o, h, l, c = (arrays[k] for k in ("open", "high", "low",
                                      "close"))
    tol = 1e-6 * np.maximum(h, 1.0)
    if not (np.isfinite(o).all() and np.isfinite(h).all()
            and np.isfinite(l).all() and np.isfinite(c).all()
            and (o > 0).all() and (h > 0).all()
            and (l >= 1e-4).all() and (c > 0).all()
            and (h >= l).all() and (h <= 1e12).all()
            and (h <= 10.0 * l).all()
            and (o >= l - tol).all() and (o <= h + tol).all()
            and (c >= l - tol).all()
            and (c <= h + tol).all()):
        return None
    clock = None
    if "time" in cols:
        if cols.count("time") != 1:
            return None
        clock = pd.DatetimeIndex(pd.to_datetime(
            out["time"], errors="coerce", utc=True))
    if isinstance(df.index, pd.DatetimeIndex):
        # Evil tz judged before conversion (census13b):
        # tz_convert laundered a 100h offset into UTC.
        if df.index.tz is not None:
            try:
                _off = df.index[0].utcoffset()
            except Exception:  # noqa: BLE001 - evil tz
                return None
            if _off is None or abs(
                    _off.total_seconds()) > 14 * 3600:
                return None
        index_clock = df.index[-len(out):]
        if index_clock.tz is not None:
            index_clock = index_clock.tz_convert("UTC")
        else:
            index_clock = index_clock.tz_localize("UTC")
        if clock is not None and not clock.equals(index_clock):
            # Two clocks naming different bars: identity spoof.
            return None
        clock = index_clock
    if clock is not None and (clock.hasnans
                              or not clock.is_monotonic_increasing
                              or clock.has_duplicates
                              or clock[0].year < 2000):
        return None
    if clock is not None and clock.tz is not None:
        # Evil tz (census13b): a tzinfo claiming a 100h
        # offset read as a live bias; real zones sit
        # within +/-14h and answer consistently.
        try:
            offsets = [clock[0].utcoffset(),
                       clock[-1].utcoffset(),
                       clock[0].utcoffset()]
        except Exception:  # noqa: BLE001 - evil tz
            return None
        if any(o is None or abs(o.total_seconds()) > 14 * 3600
               for o in offsets) \
                or offsets[0] != offsets[2]:
            return None
    if clock is not None:
        # No future bars (census8b): a 2099 frame read as a
        # live bias; +2d covers broker server-clock lead.
        last = clock[-1]
        last_utc = last.tz_convert("UTC").tz_localize(None) \
            if clock.tz is not None else last
        if last_utc > pd.Timestamp(
                datetime.now(timezone.utc).replace(tzinfo=None)
                + timedelta(days=2)):
            return None
    return out


def _exact_np_int(v):
    """Stored value of an exact plain/numpy integer, or None.
    Bool dress (True / np.bool_) and evil __index__ callbacks
    are junk (census7b: np.bool_(True) read as index 1 and a
    long direction; a forged __index__ could mutate the
    frame mid-count)."""
    if type(v) is int:
        return v
    if type(v).__module__ == "numpy":
        try:
            import numpy as _np
            if type(v) in {_np.dtype(t).type
                           for t in "bBhHiIlLqQ"}:
                return int(v)
        except Exception:  # noqa: BLE001
            return None
    return None


def _exact_index(v, hi=None):
    out = _exact_np_int(v)
    if out is None or out < 0 or (hi is not None and out >= hi):
        return None
    return out


def _dir_word(d: int) -> str:
    """Exact direction word: True/1.9/"1" are corrupt, never
    coerced into a long read."""
    exact = _exact_np_int(d)
    if exact not in (1, -1, 0):
        raise TypeError("junk direction")
    return {1: "long", -1: "short", 0: "flat"}[exact]


def _fail_line(label: str, exc: Exception) -> str:
    """A read-failed line that cannot inject /status lines:
    exception text (and a dynamic class name) can carry
    newlines and fake ordered/PASS text (census6a)."""
    raw = type(exc).__name__
    name = raw[:64] if re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_.]*", raw) else "Error"
    return f"{label}: read failed ({name})"


def _bounded_rows(v, cap=10000) -> list:
    """Exact list/tuple of bounded size from a detector: a
    generator/evil container raising mid-iteration, or an
    unbounded dump, is no read."""
    if type(v) not in (list, tuple) or len(v) > cap:
        raise TypeError("detector produced no usable rows")
    return list(v)


_CACHE: dict = {}
#: Guards check/compute/publish as one step (conc4c): publishing
#: key-then-lines let a concurrent reader be served the previous
#: lines under the new key, and a cold cache stampeded the ~2s
#: read once per concurrent /status.
_CACHE_LOCK = threading.RLock()


def _globals_snapshot():
    return {
        "tails": dict(_TAILS),
        "catalog": UNREGISTERED_CATALOG,
        "cache": dict(_CACHE),
        "helpers": {n: globals().get(n) for n in (
            "_tail", "_dir_word", "_bounded_rows",
            "_fail_line", "_exact_index", "_exact_np_int")},
    }


def _globals_restore(snap) -> None:
    # Callback TOCTOU (census13b): a detector rebinding
    # _TAILS/helpers/cache mid-read forged the next
    # /status read; judged and left with the snapshot.
    globals()["_TAILS"] = dict(snap["tails"])
    globals()["UNREGISTERED_CATALOG"] = snap["catalog"]
    # Restore through dict primitives, not the cache object's
    # own methods (conc4c/battery90): a dict subclass whose
    # update() only accepts the publication shape
    # (key=/lines=) raised TypeError here, killing the writer
    # before it ever reached publication.  Invariant repair
    # must not invoke possibly-overridden container methods.
    dict.clear(_CACHE)
    dict.update(_CACHE, snap["cache"])
    for name, value in snap["helpers"].items():
        globals()[name] = value


def unregistered_lines(frames: dict) -> list[str]:
    with _CACHE_LOCK:
        return _unregistered_lines(frames)


def _unregistered_lines(frames: dict) -> list[str]:
    """Standing live reads for the unregistered families.

    Evidence only.  Each family degrades to an honest
    "nothing read" line on missing/short frames or read
    failure — a surface must never crash /status and never
    invent a read.
    """
    # Cache on the content of every tail the reads consume:
    # /status is a hub and the read costs ~2s on real frames.
    # The old key (M15 length + last close) served stale lines
    # when H1/H4/D1/M5 moved under an unchanged M15 close, and
    # crashed /status outright on a frame without a close
    # column — the key path sat outside the families' guards
    # (cache-identity lane).
    _snap_globals = _globals_snapshot()
    tails: dict = {}
    key = None
    try:
        tails = {tf: _tail(frames, tf) for tf in _TAILS}
        from ..frame_identity import frames_content_key
        key = frames_content_key(tails)
    except Exception:  # noqa: BLE001 — surface, never crash
        tails = {}
        key = None
    if key is not None and _CACHE.get("key") == key:
        return list(_CACHE["lines"])
    lines: list[str] = []
    m15, h1 = tails.get("M15"), tails.get("H1")

    # Owner-method bias: all-align SMA direction per timeframe.
    try:
        from ..playbooks.owner_method import direction_series
        parts = []
        for tf in ("H4", "H1", "M15"):
            df = tails.get(tf)
            if df is None or len(df) < 200:
                parts.append(f"{tf} ?")
            else:
                # Producer shape (census8b): an exact 1-D
                # integer array aligned to the frame — a
                # dict/list dress claiming [-1] is no read.
                import numpy as _np
                series = direction_series(df)
                if type(series) is not _np.ndarray \
                        or series.ndim != 1 \
                        or len(series) != len(df) \
                        or series.dtype.kind not in "iu":
                    raise TypeError("junk direction series")
                parts.append(
                    f"{tf} {_dir_word(series[-1])}")
        lines.append("owner-method bias (SMA 50/200): "
                     + " · ".join(parts)
                     + " — unregistered, +0.102R measured")
    except Exception as exc:  # noqa: BLE001 — surface, never crash
        lines.append(_fail_line("owner-method bias", exc))
    _globals_restore(_snap_globals)

    # Sweep-reclaim: latest scored signal on the M15 tail.
    try:
        if m15 is None or len(m15) < 400:
            lines.append("sweep-reclaim: no M15 frame yet — "
                         "nothing read")
        else:
            from ..playbooks.sweep_reclaim import detect
            # Snapshot each field exactly once and render the
            # snapshot (census6a): a flipping property passed
            # the filter as grade A+/score 88, then rendered
            # grade-with-newline / score inf / a future index.
            sigs = []
            for sig in _bounded_rows(detect(m15, h1)):
                index = _exact_index(
                    getattr(sig, "index", None), len(m15))
                direction = getattr(sig, "direction", None)
                grade = getattr(sig, "grade", None)
                score = getattr(sig, "score", None)
                if index is not None \
                        and type(direction) is int \
                        and direction in (1, -1) \
                        and type(grade) is str \
                        and grade in ("A+", "A", "B") \
                        and type(score) in (int, float) \
                        and math.isfinite(score) \
                        and 0.0 <= score <= 100.0:
                    sigs.append((index, direction, grade,
                                 float(score)))
            if not sigs:
                lines.append("sweep-reclaim: no signal on "
                             f"{len(m15)} M15 bars — unregistered")
            else:
                index, direction, grade, score = sigs[-1]
                age = len(m15) - 1 - index
                lines.append(
                    f"sweep-reclaim: last {_dir_word(direction)} "
                    f"grade {grade} score {score:.0f} "
                    f"{age} M15 bars ago — unregistered, "
                    "+0.079R measured")
    except Exception as exc:  # noqa: BLE001 — surface, never crash
        lines.append(_fail_line("sweep-reclaim", exc))
    _globals_restore(_snap_globals)

    # Sequence composition + market-maker displacement: recent
    # conviction-sequenced entries on the bounded tail.  These
    # are the registration candidates; the read shows whether
    # the sequence is completing lately, not a trade call.
    try:
        m5, h4, d1 = (tails.get("M5"), tails.get("H4"),
                      tails.get("D1"))
        if m15 is None or m5 is None or h1 is None or h4 is None \
                or len(m15) < 400:
            lines.append("sequence/MM: frames incomplete — "
                         "nothing read")
        else:
            from ..playbooks.market_maker import build_context, gen_pools, gen_triggers
            from ..playbooks.sequence_composition import (
                conviction_sequence_triggers,
                mm2_triggers,
            )
            ctx = build_context(m15, m5, h1, h4)
            # Kind/index snapshot once per trigger; counts read
            # the snapshot, never a flipping property twice.
            trig = []
            seen_trig = set()
            for t in _bounded_rows(gen_triggers(m15)):
                if id(t) in seen_trig:
                    continue  # one object xN is one trigger
                seen_trig.add(id(t))
                index = _exact_index(
                    getattr(t, "index", None), len(m15))
                kind = getattr(t, "kind", None)
                direction = _exact_np_int(
                    getattr(t, "direction", None))
                # Identity dedupe (census8b): distinct objects
                # spelling one (kind, bar, direction) trigger
                # double-voted the sequence; junk direction
                # is no trigger.
                identity = (kind, index, direction)
                if index is not None and type(kind) is str \
                        and direction in (1, -1) \
                        and identity not in seen_trig:
                    seen_trig.add(identity)
                    trig.append((kind, t))
            recent = len(m15) - 96  # last ~day of M15

            def _recent_count(rows) -> int:
                count = 0
                seen = set()
                for t in _bounded_rows(rows):
                    if id(t) in seen:
                        continue  # aliased row, one vote
                    seen.add(id(t))
                    index = _exact_index(
                        getattr(t, "index", None), len(m15))
                    identity = (
                        getattr(t, "kind", None), index,
                        _exact_np_int(
                            getattr(t, "direction", None)))
                    if identity in seen:
                        continue
                    seen.add(identity)
                    if index is not None and index >= recent:
                        count += 1
                return count

            parts = []
            for kind in ("breaker", "two_touch"):
                ts = [t for k, t in trig if k == kind]
                seq, _funnel, _journal = \
                    conviction_sequence_triggers(m15, ctx, ts)
                n_recent = _recent_count(seq)
                parts.append(f"{kind}-seq {n_recent} in last 96 "
                             "M15 bars")
            if d1 is not None and len(d1) >= 20:
                pools = gen_pools(m15, d1)
                mm, _f = mm2_triggers(
                    m15, ctx, pools, entry_mode="displacement")
                n_mm = _recent_count(mm)
                parts.append(f"MM-displacement {n_mm} in last 96")
            lines.append("sequence/MM: " + " · ".join(parts)
                         + " — unregistered, breaker +0.170 / "
                           "MM +0.390R measured")
    except Exception as exc:  # noqa: BLE001 — surface, never crash
        lines.append(_fail_line("sequence/MM", exc))
    _globals_restore(_snap_globals)

    if key is not None:
        _CACHE.update(key=key, lines=list(lines))
    return lines
