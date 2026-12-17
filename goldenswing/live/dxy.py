"""DXY correlation as live signal context — never a gate.

The owner's bot tracks the XAUUSD vs DXYm correlation two ways: a
50-bar Pearson on returns (``calculate_correlation``) and the Ghost
Correlation Sentinel (strong inverse < -0.8 rewards trend following;
toxic positive > -0.2 penalises).  This module is that behaviour in
this engine's shape:

- :func:`dxy_correlation` — Pearson on returns over the last
  ``period`` H1 closes (the old bot's formula, min 20 bars, NaN/inf
  -> 0.0).  Gold and DXY frames are inner-joined on timestamp so a
  missing DXY bar never fabricates alignment.
- :func:`dxy_bonus` — the Ghost Sentinel bands translated to this
  engine's confluence scale: strong inverse -> +0.5 (healthy regime),
  toxic positive -> -0.5, else 0.  Bounded, direction-agnostic
  (regime health, not a signal-quality claim), and NEVER a gate —
  the confluence scorer adds it the same way it adds the volume
  bonus.  ``None`` (DXY unavailable) -> 0.0.
- :class:`DXYTracker` — fetches DXY H1 bars through the MT5 feed
  (``bars_for``), refreshes on H1 closes, degrades to
  ``available=False`` with a status string on any failure.  A dead
  DXY feed must never fail the gold path: the tracker keeps the last
  known state and the scorer treats unavailable as 0.0.

DXY bias (price vs EMA200, the MacroTrend formula) is reported for
the reasoning text and /status, but it does NOT feed the bonus —
the bonus is the correlation regime only, exactly the Sentinel's
semantics.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..finite import finite_or

#: Correlation window (the old bot's period=50).
CORR_PERIOD = 50
#: Minimum bars for a measured correlation (the old bot's floor).
CORR_MIN_BARS = 20
#: Ghost Sentinel bands (the old bot's thresholds).
SENTINEL_STRONG_INVERSE = -0.8
SENTINEL_TOXIC_POSITIVE = -0.2
#: Bounded confluence nudge (same scale as the volume bonus).
DXY_BONUS = 0.5
#: DXY bars fetched per refresh (covers the correlation window).
DXY_FETCH_BARS = 300


_SECRET_RE = re.compile(
    r"(?i)\b(?:sk[-_][A-Za-z0-9_-]{6,}|ghp_[A-Za-z0-9]{6,}"
    r"|AKIA[A-Z0-9]{6,}|bearer\s+[A-Za-z0-9._-]{6,})")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b.")


def _clean_text(value, cap: int = 200) -> str:
    """Status/detail text rendered to journals/Telegram: plain,
    ANSI/control/markdown/secret payload stripped, capped
    (intel9a — a fetch exception rode verbatim into status)."""
    if isinstance(value, bytes):
        text = value.decode("utf-8", "replace")
    elif isinstance(value, str):
        text = str.__str__(value)
    elif isinstance(value, BaseException):
        try:
            text = str(value)[:1000]
        except Exception:  # noqa: BLE001 — lying __str__
            return ""
    else:
        return ""
    text = _ANSI_RE.sub(" ", text)
    text = "".join(
        ch if unicodedata.category(ch) not in
        ("Cc", "Cf", "Zl", "Zp") else " " for ch in text)
    text = _SECRET_RE.sub("[redacted]", text)
    text = re.sub(r"[\[\](){}<>`\\*_~#|]", " ", text)
    return " ".join(text.split())[:cap].strip()


def _safe_close(value) -> float:
    if isinstance(value, (bool, str, bytes, bytearray)):
        return -1.0
    return finite_or(value, -1.0)


def _close_series(frame):
    """Canonical close series (respelled column, duplicate
    timestamps deduped keep-last, sorted) or None.  Duplicate
    exact close columns that disagree are incoherent."""
    try:
        columns = list(frame.columns)
    except Exception:  # noqa: BLE001 — not a frame
        return None

    def _canon(name) -> str:
        if isinstance(name, (str, bytes)):
            text = name.decode("utf-8", "replace") \
                if isinstance(name, bytes) else str.__str__(name)
            return "".join(ch for ch in text.lower()
                           if ch.isalnum())
        return ""

    matches = [i for i, name in enumerate(columns)
               if _canon(name) in ("close", "closeprice")]
    if not matches:
        return None
    try:
        work = frame.iloc[:, matches]
        if len(matches) > 1:
            first = [_safe_close(v) for v in work.iloc[:, 0]]
            for j in range(1, len(matches)):
                if [_safe_close(v)
                        for v in work.iloc[:, j]] != first:
                    return None
        series = work.iloc[:, 0]
        if series.index.has_duplicates:
            series = series[~series.index.duplicated(keep="last")]
        if not series.index.is_monotonic_increasing:
            series = series.sort_index()
        return pd.Series(
            [_safe_close(v) for v in series],
            index=series.index)
    except Exception:  # noqa: BLE001 — degenerate, absent
        return None


@dataclass
class DXYState:
    corr: float | None = None
    bias: int = 0  # +1 DXY above EMA200, -1 below, 0 flat/unavailable
    available: bool = False
    status: str = "no DXY data yet"
    n_bars: int = 0

    def __post_init__(self) -> None:
        # Incoherent claimed state sanitizes (intel9a):
        # available=True with no measured corr described a
        # regime nobody measured (and crashed describe()).
        if isinstance(self.corr, (bool, str, bytes)) \
                or self.corr is None:
            self.corr = None
        else:
            corr = finite_or(self.corr, 2.0)
            self.corr = corr if -1.0 <= corr <= 1.0 else None
        bias = finite_or(self.bias, 0.0) \
            if not isinstance(self.bias, bool) else 0.0
        self.bias = int(bias) if bias in (1.0, 0.0, -1.0) else 0
        self.available = self.available is True \
            and self.corr is not None
        self.status = _clean_text(self.status) \
            or "no DXY data yet"
        n = finite_or(self.n_bars, 0.0) \
            if not isinstance(self.n_bars, bool) else 0.0
        self.n_bars = max(0, int(n)) if n == int(n) else 0

    def describe(self) -> str:
        if not self.available:
            return f"DXY: unavailable ({self.status})"
        return (f"DXY: corr {self.corr:+.2f} "
                f"bias {self.bias:+d} ({self.status})")


def dxy_correlation(gold_h1: pd.DataFrame | None,
                    dxy_h1: pd.DataFrame | None,
                    period: int = CORR_PERIOD) -> tuple[float, str]:
    """Pearson correlation of H1 returns over the last ``period``
    closes.  Returns (corr, status); insufficient/misaligned data
    returns (0.0, reason) — never a fabricated number."""
    period_num = finite_or(period, -1.0)
    if isinstance(period, (bool, str, bytes)) or period_num < CORR_MIN_BARS \
            or period_num != int(period_num):
        # period=0 sliced iloc[-0:] = the WHOLE frame and
        # measured a window nobody asked for (intel9a).
        return 0.0, "invalid period"
    period = int(period_num)
    if gold_h1 is None or dxy_h1 is None:
        return 0.0, "missing frame"
    gold_close = _close_series(gold_h1)
    dxy_close = _close_series(dxy_h1)
    if gold_close is None or dxy_close is None:
        return 0.0, "missing close column"
    if len(gold_close) < CORR_MIN_BARS \
            or len(dxy_close) < CORR_MIN_BARS:
        return 0.0, "insufficient bars"
    try:
        joined = pd.DataFrame({
            "gold": gold_close,
            "dxy": dxy_close,
        }).dropna()
        # Non-positive closes fabricate returns (a negative
        # price series correlated -1.0 on base — intel9a);
        # bool/string closes already read -1 in _safe_close.
        joined = joined[(joined["gold"] > 0)
                        & (joined["dxy"] > 0)]
        if len(joined) < CORR_MIN_BARS:
            return 0.0, "insufficient aligned bars"
        sub = joined.iloc[-period:]
        gold_ret = sub["gold"].pct_change().dropna().to_numpy(float)
        dxy_ret = sub["dxy"].pct_change().dropna().to_numpy(float)
        if len(gold_ret) < 5 or len(dxy_ret) < 5:
            return 0.0, "insufficient returns"
        corr = float(np.corrcoef(gold_ret, dxy_ret)[0, 1])
        if not np.isfinite(corr):
            return 0.0, "non-finite correlation"
        return corr, f"measured ({len(sub)} bars)"
    except Exception as exc:
        return 0.0, f"correlation failed: {_clean_text(exc)}"


def dxy_bonus(corr: float | None) -> tuple[float, str]:
    """Ghost Sentinel bands as a bounded confluence nudge."""
    if corr is None or isinstance(corr, (bool, str, bytes)):
        return 0.0, ""
    # Stored-value numeric only (intel9a): a lying __float__
    # object paid itself the +0.5 bonus on base; Decimal /
    # Fraction / numpy corr are honest measurements.
    corr = finite_or(corr, 2.0)
    if not -1.0 <= corr <= 1.0:
        return 0.0, ""
    if corr < SENTINEL_STRONG_INVERSE:
        return DXY_BONUS, (
            f"+{DXY_BONUS:g} DXY strong inverse ({corr:+.2f}) — "
            "healthy regime")
    if corr > SENTINEL_TOXIC_POSITIVE:
        return -DXY_BONUS, (
            f"-{DXY_BONUS:g} DXY toxic positive ({corr:+.2f}) — "
            "gold moving with the dollar")
    return 0.0, ""


class DXYTracker:
    """DXY H1 fetch + correlation, refreshed on H1 closes."""

    def __init__(self, feed, *, symbol: str = "DXYm",
                 enabled: bool = True) -> None:
        self._feed = feed
        self.symbol = _clean_text(symbol, cap=32) or "DXYm"
        # Type-dress config (intel9a): enabled="false" is a
        # truthy string that ran the tracker on base.
        self.enabled = enabled is True or (
            isinstance(enabled, int)
            and not isinstance(enabled, bool) and enabled == 1)
        self.state = DXYState()
        #: P3: the last fetched CLOSED DXY frame, retained so the
        #: SMT event read (live/smt.py) computes from the bars the
        #: tracker already pulled — no second fetch.  None until
        #: the first successful refresh; kept (stale-marked by
        #: state.available) across failures.
        self.frame: pd.DataFrame | None = None

    def refresh(self, gold_h1: pd.DataFrame | None) -> DXYState:
        """Fetch DXY H1, recompute correlation + bias.  Any failure
        keeps the last state and marks it unavailable — the gold
        path never depends on this."""
        if not self.enabled:
            self.state = DXYState(
                available=False, status="disabled")
            return self.state
        try:
            from ..feed.mt5 import MT5Feed
            from ..live.macrotrend import ema_bias

            dxy = self._feed.bars_for(self.symbol, "H1", DXY_FETCH_BARS)
            dxy_closed = MT5Feed._closed_only(
                dxy, "H1", pd.Timestamp.now(tz="UTC"))
            # Gold comes from the stack (closed bars only) — never
            # drop its last row.  Only the DXY frame (raw bars(),
            # forming bar included) needs the closed-only cut.
            corr, status = dxy_correlation(gold_h1, dxy_closed)
            bias = ema_bias(dxy_closed)
            self.frame = dxy_closed
            measured = status.startswith("measured")
            # Relative staleness (intel9a): DXY ending days
            # before gold ends measured an old overlap and read
            # available.  >7d of lag is a dead feed, not a read.
            if measured and gold_h1 is not None:
                try:
                    gold_last = gold_h1.index.max()
                    dxy_last = dxy_closed.index.max()
                    lag_days = (gold_last - dxy_last).days
                    if lag_days > 7 or lag_days < -7:
                        measured = False
                        status = (f"stale DXY frame "
                                  f"({lag_days}d vs gold)")
                except Exception:  # noqa: BLE001,S110 — no clock
                    pass  # proof either way; measured stands
            self.state = DXYState(
                corr=corr if measured else None,
                bias=int(bias), available=measured,
                status=status, n_bars=len(dxy_closed))
        except Exception as exc:
            # Keep the last known correlation for the record, but
            # mark it unavailable so the scorer treats it as 0.0.
            # A forged/mutated state object must not raise here.
            prev = getattr(self.state, "corr", None)
            self.state = DXYState(
                corr=prev,
                bias=getattr(self.state, "bias", 0),
                available=False,
                status=f"fetch failed: {_clean_text(exc)}",
                n_bars=getattr(self.state, "n_bars", 0))
        return self.state
