"""One ATR for the whole repo: Wilder's ATR(14), the ``ta`` definition.

RULE: in this repo, "ATR" means Wilder's ATR with period 14 — the
textbook definition (first value = mean of the first 14 true ranges,
then ``out[i] = (out[i-1]*(n-1) + tr[i])/n``).  It matches the ``ta``
library's ``AverageTrueRange`` to float noise (max abs diff ~6e-14 on
the full M15 export; see ``gs-atr-unify-verify/prove/parity_ta.py``).

There used to be a second ruler — a simple 14-bar mean true range
(``playbooks/qm_m5._atr``, ``playbooks/common.atr``) — which measured
up to 31% higher than Wilder on the same bars (24.132 vs 18.390 at
the 2026-12-10 16:30 check bar).  "0.25 ATR stop" and "1.00x ATR
floor" in different units is a bug factory; the simple-mean is gone
from every stop-sizing and engine consumer (see
``gs-atr-unify-verify/LANE_RECORD.md``: the switch was measured
first — stop sizing + engine gates move by at most 0.028 expectancy,
inside the pre-declared 0.05 tolerance — while the full switch
breached it through the H4 level-classification tolerance only).
Do not add another ATR definition: route through here.

Two uses ran on the OLD simple-mean scale, deliberately, on
the renamed legacy helpers below (``mean_true_range_*`` — never
called "ATR"): (1) the volatility-regime baseline
(``live/atr_regime``) and (2) the H4 level-classification tolerance
in the levels_qm replay.  Both were re-calibrated under Wilder
2026-12-11 (see ``gs-atr-recalib-verify/LANE_RECORD.md``) and no
live code uses the legacy scale anymore.  The legacy helpers remain
ONLY so the ATR unification lane's historical replay scripts stay
runnable — never call them from live code.

Seeding note: the EWM-seeded variant (``out[0] = tr[0]``, as in the
old ``live/levels.atr`` and ``live/multitf.atr14``) converges to this
one — the difference is < 3e-3 after bar 100 and < 2e-6 after bar
200 — but it is NOT identical in the first ~100 bars, so this module
uses the textbook seeding everywhere for one exact ruler.

Deliberate exception (do not "fix"): ``live/urgency._atr_series``
keeps a simple moving average on purpose — the velocity ratio
compares current speed to its own mean, and Wilder would change
the ratio's meaning.  See its docstring.

``atr_at`` is a convenience for one-off reads (tests, scripts).  It
costs O(i) per call; code that reads ATR bar after bar must hold a
:class:`FrameAtr` and call ``.at()`` — O(1) amortized, correct after
any jump or frame swap.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

ATR_N = 14


def true_range(high, low, close) -> np.ndarray:
    """True range series: max(high-low, |high-prev_close|,
    |low-prev_close|).  First bar uses its own close as prev_close."""
    h = np.asarray(high, dtype=float)
    l = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = min(len(h), len(l), len(c))
    if n == 0:
        return np.zeros(0)
    h, l, c = h[:n], l[:n], c[:n]
    prev = np.empty_like(c)
    prev[0] = c[0]
    prev[1:] = c[:-1]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    # A corrupt bar (non-finite / non-positive / inverted) has no
    # true range — NaN, so the Wilder recursion can skip it instead
    # of poisoning every later ATR.  Clean frames are identical.
    sound = (np.isfinite(h) & np.isfinite(l) & np.isfinite(c)
             & (h > 0) & (l > 0) & (c > 0) & (h >= l)
             & np.isfinite(prev) & (prev > 0))
    tr = np.where(sound, tr, np.nan)
    return tr


def _wilder_from_tr(tr: np.ndarray, n: int = ATR_N) -> np.ndarray:
    """Textbook Wilder smoothing of a true-range series.

    ``out[n-1] = mean(tr[:n])``, then the Wilder recursion.  Bars
    before ``n-1`` are 0.0 (unmeasured — the repo's convention for
    "not enough bars", same as the old scalar helpers returned).
    C-speed via a prepended EWM: the seed element is held fixed as
    the first EWM value, so the recursion is exactly Wilder's.
    """
    out = np.zeros(len(tr), dtype=float)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n < 1 or len(tr) < n:
        return out
    # Textbook Wilder on clean data (identical values); a corrupt
    # bar (NaN TR) is absent — it neither seeds nor updates the
    # recursion, the last honest ATR carries.  Seeding waits for
    # the first ``n`` finite true ranges.
    finite = np.isfinite(tr)
    if finite.all():
        # perf17b clean-frame path: identical seed/recursion
        # values, no finite-mask indexing copies.  A corrupt
        # bar takes the original path below unchanged.
        seed_idx = n - 1
        seed = float(tr[:n].mean())
        x = tr[seed_idx:].astype(float, copy=True)
        x[0] = seed
        out[seed_idx:] = pd.Series(x).ewm(
            alpha=1.0 / n, adjust=False,
            ignore_na=True).mean().to_numpy()
        return out
    if finite.sum() < n:
        return out
    seed_idx = int(np.flatnonzero(finite)[n - 1])
    seed = float(tr[finite][:n].mean())
    # perf16: the EWM form the docstring always claimed.  The
    # seed element is the first EWM value (held fixed), alpha
    # 1/n adjust=False is exactly Wilder's recursion, and
    # ignore_na=True carries the last honest ATR over a corrupt
    # (non-finite -> NaN) bar without updating it.  Values match
    # the textbook loop to float noise (~1e-14 on the export).
    x = np.where(finite[seed_idx:], tr[seed_idx:], np.nan)
    x = x.astype(float, copy=True)
    x[0] = seed
    out[seed_idx:] = pd.Series(x).ewm(
        alpha=1.0 / n, adjust=False, ignore_na=True).mean().to_numpy()
    return out


def atr_series(high, low, close, n: int = ATR_N) -> np.ndarray:
    """Wilder ATR(n) series over the frame.  Matches ``ta`` exactly."""
    return _wilder_from_tr(true_range(high, low, close), n)


def atr_at(high, low, close, i: int, n: int = ATR_N) -> float:
    """Wilder ATR(n) at closed bar ``i`` (0.0 when ``i < n - 1``).

    Convenience only — O(i) per call.  Per-bar loops must use
    :class:`FrameAtr` instead.
    """
    if isinstance(i, bool) or not isinstance(i, (int, np.integer)) \
            or i < n - 1:
        return 0.0
    series = _wilder_from_tr(true_range(high, low, close)[: i + 1], n)
    return float(series[i]) if i < len(series) else 0.0


# ------------------------------------------------------------------
# LEGACY scale (NOT ATR) — held uses only, see the module docstring.
# ------------------------------------------------------------------

def mean_true_range_series(high, low, close, n: int = ATR_N) -> np.ndarray:
    """Simple ``n``-bar mean true range — the OLD ruler, NOT Wilder ATR.

    No live code uses this anymore: the two held uses (volatility-
    regime baseline, H4 level-classification tolerance) were
    re-calibrated under Wilder 2026-12-11 (see
    ``gs-atr-recalib-verify/LANE_RECORD.md``).  Kept ONLY so the ATR
    unification lane's historical replay scripts stay runnable
    (``gs-atr-unify-verify/prove/replay_post_switch.py`` imports
    ``mean_true_range_at``).  Never use this for stop sizing, floors,
    or any other place that says "ATR" — that is ``atr_series``.
    """
    tr = true_range(high, low, close)
    out = np.zeros(len(tr), dtype=float)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n < 1 or len(tr) < n:
        return out
    out[n - 1:] = pd.Series(tr).rolling(n).mean().to_numpy(dtype=float)[n - 1:]
    return out


def mean_true_range_at(high, low, close, i: int, n: int = ATR_N) -> float:
    """Simple ``n``-bar mean true range at closed bar ``i`` (0.0 when
    ``i < n - 1``).  Legacy scale — see :func:`mean_true_range_series`."""
    if i < n - 1:
        return 0.0
    return float(mean_true_range_series(high, low, close, n)[i])


class FrameAtr:
    """Per-frame Wilder ATR series, computed once and indexed per bar.

    Streaming engines hold one of these and call ``.at(h, l, c, t)``.
    The series is (re)computed only when the frame changes, so a
    sequential stream pays O(1) amortized per bar and a jump or
    frame swap stays correct (the series is rebuilt from the new
    frame).

    Change detection (cache-identity lane): the old fingerprint
    (length + edge values) served the previous frame's ATR to a
    different frame sharing those edges.  Now: identity fast
    path — the same array objects, held by strong reference so
    their ids cannot recycle, with the same length — else an
    exact content hash of h/l/c.  An explicit ``n`` never
    rewrites the constructor default.
    """

    def __init__(self, n: int = ATR_N) -> None:
        self.n = n
        self._series: np.ndarray | None = None
        self._refs: tuple | None = None
        self._lens: tuple | None = None
        self._hash: str | None = None
        self._nn: int | None = None
        self._edges: tuple | None = None

    def at(self, high, low, close, t: int, n: int | None = None) -> float:
        """Wilder ATR at closed bar ``t`` (0.0 when ``t`` is too early)."""
        nn = self.n if n is None else n
        if isinstance(t, bool) or not isinstance(t, (int, np.integer)) \
                or isinstance(nn, bool) \
                or not isinstance(nn, (int, np.integer)) or nn < 1 \
                or t < nn - 1:
            return 0.0
        nn = int(nn)
        try:
            lens = (len(high), len(low), len(close))
        except TypeError:
            return 0.0
        # Edge values ride the identity path so an in-place
        # forming-bar update of the same arrays still misses.
        try:
            edges = tuple(
                repr(float(a[i])) for a in (high, low, close)
                for i in (0, -1)) if all(lens) else None
        except Exception:  # noqa: BLE001 — degenerate: hash path
            edges = None
        hit = (
            self._series is not None and self._nn == nn
            and self._refs is not None
            and self._refs[0] is high and self._refs[1] is low
            and self._refs[2] is close and self._lens == lens
            and edges is not None and edges == self._edges)
        if not hit:
            from ..frame_identity import arrays_content_key
            content = arrays_content_key(high, low, close)
            hit = (self._series is not None and self._nn == nn
                   and content is not None
                   and content == self._hash)
            if not hit:
                self._series = atr_series(high, low, close, nn)
                self._hash = content
            self._refs = (high, low, close)
            self._lens = lens
            self._nn = nn
            self._edges = edges
        series = self._series
        if t >= len(series):
            return 0.0
        return float(series[t])

    def reset(self) -> None:
        """Drop the cached series (e.g. the engine is being reused)."""
        self._series = None
        self._refs = None
        self._lens = None
        self._hash = None
        self._nn = None
        self._edges = None
