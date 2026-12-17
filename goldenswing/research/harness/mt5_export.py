"""Wiring: MT5 export bars + GS playbook candidates -> harness inputs.

The export (``~/workspace/gs-mt5-export-20261211/`` shape) carries
``time,open,high,low,close,volume,real_volume,spread`` with spread
in MT5 points (240 pts median = $0.24/oz; XAUUSDm is quoted to
3 decimals, so 1 point = $0.001).  ``load_mt5_export``
returns the GS bar shape (UTC DatetimeIndex, lowercase OHLC) plus
``spread_usd`` so friction is charged from measured per-bar spread,
never assumed away.

``samples_from_candidates`` adapts playbook ``Candidate`` objects
(the batch replay path's output) into ``TradeSample``s: decision at
the SIGNAL bar (when the decision was knowable — the entry/touch
bar can be later, and stamping the decision there understated the
outcome horizon every purge downstream measures), outcome at the
exit bar, gross R from the playbook's own simulator, risk =
|entry_ref - invalidation| with the invalidation on the correct
side of entry for the direction, and the entry bar's measured
spread.  A signal stamped after its entry bar is lookahead and is
skipped, as is any candidate whose geometry cannot price friction
(zero/wrong-side risk); skips are counted in the return's second
element — never silently zero-costed.
"""
from __future__ import annotations

import csv
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .samples import XAUUSD_POINT_USD, TradeSample, finite_number

_TIMEFRAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_REQUIRED = ("time", "open", "high", "low", "close", "volume",
             "real_volume", "spread")
_GOLD_TOKENS = {"XAUUSD", "XAUUSDM", "GOLD", "XAU"}
_SECRET_TEXT_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[_-]?key|"
    r"authorization|bearer)\s*[:=]\s*\S+")


def _canon_label(value: str) -> str:
    text = unicodedata.normalize("NFKC", str.__str__(value))
    text = "".join(ch for ch in text
                   if ch not in "\u200b\u200c\u200d\ufeff\u00ad")
    return " ".join(text.split()).casefold()


def _plain_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if type(value).__module__.startswith("numpy"):
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _plain_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, int):
        try:
            return float(int.__int__(value))
        except OverflowError:
            return None
    return finite_number(value) if type(value).__module__ \
        .startswith("numpy") else None


def load_mt5_export(export_dir: str | Path, timeframe: str) -> pd.DataFrame:
    """Load one timeframe CSV from an MT5 export directory.

    The timeframe is an exact token, never a glob ("*" read
    whatever file sorted last); duplicate/non-monotonic
    timestamps, negative/inf spread, and corrupt prices raise
    instead of entering the harness as measured data."""
    if not isinstance(timeframe, str) \
            or not _TIMEFRAME_RE.match(timeframe):
        raise ValueError(f"timeframe must be an exact token, got "
                         f"{timeframe!r}")
    if not isinstance(export_dir, (str, Path)):
        raise ValueError("export_dir must be a path")  # noqa: TRY004 - domain validation
    timeframe = str.__str__(timeframe)
    export_dir = Path(str.__str__(export_dir)) \
        if isinstance(export_dir, str) else Path(export_dir)
    _absolute = export_dir if export_dir.is_absolute() \
        else Path.cwd() / export_dir
    if any(p.is_symlink() for p in _absolute.parents):
        raise ValueError(
            f"export dir {export_dir} is under a symlink; "
            "refusing to read through it")
    if export_dir.is_symlink():
        raise ValueError(
            f"export dir {export_dir} is a symlink; refusing "
            "to read through it")
    if not export_dir.is_dir():
        raise FileNotFoundError(f"export dir {export_dir} not found")
    matches = sorted(
        f for f in export_dir.glob(f"mt5-{timeframe}-*.csv")
        if f.is_file() and not f.is_symlink())
    if not matches:
        raise FileNotFoundError(
            f"no mt5-{timeframe}-*.csv in {export_dir}")
    # A foreign-symbol file in the export dir is not gold
    # history relabelled by the harness; a date tag (the
    # /export_all shape) carries no symbol claim.  Hardlinked
    # members pack whatever inode was linked into the slot.
    gold_matches = []
    for f in matches:
        token = f.name[len(f"mt5-{timeframe}-"):-len(".csv")]
        head = token.split("-")[0]
        if head.isalpha() and len(head) >= 6 \
                and head.upper() not in _GOLD_TOKENS:
            raise ValueError(
                f"{f.name}: foreign symbol {head} in a gold "
                "export dir; refusing to relabel it")
        if f.stat().st_nlink > 1:
            raise ValueError(
                f"{f.name}: hardlinked export file; refusing")
        gold_matches.append(f)
    path = gold_matches[-1]
    with path.open(newline="", encoding="utf-8") as fh:
        header = next(csv.reader(fh), [])
    if len(header) != len(set(header)) or len(
            {_canon_label(h) for h in header}) != len(header):
        raise ValueError(f"{path.name}: duplicate columns {header}")
    missing = [c for c in _REQUIRED if c not in header]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    df = pd.read_csv(path, dtype={"time": str})
    if df.empty:
        raise ValueError(f"{path.name}: no bars")
    # Full date+time instants only: a date-only stamp guessed
    # midnight and an epoch number guessed 1970.  Extra columns
    # are dropped, never handed downstream as measured data.
    if not df["time"].map(
            lambda v: isinstance(v, str) and ":" in v).all():
        raise ValueError(f"{path.name}: timestamps must carry a time")
    df = df[list(_REQUIRED)]
    times = pd.to_datetime(df["time"], utc=True, errors="coerce")
    # A future bar is not measured data (2099 stamps entered
    # the harness as history); one day of clock slack only.
    horizon = pd.Timestamp(
        datetime.now(timezone.utc) + timedelta(days=1))
    if times.isna().any() or (times.dt.year < 2000).any() \
            or (times > horizon).any():
        raise ValueError(f"{path.name}: unparseable timestamps")
    index = pd.DatetimeIndex(times)
    if index.has_duplicates:
        raise ValueError(f"{path.name}: duplicate timestamps")
    if not index.is_monotonic_increasing:
        raise ValueError(f"{path.name}: timestamps not increasing")
    for col in ("open", "high", "low", "close", "volume",
                "real_volume", "spread"):
        series = df[col]
        if series.dtype == bool \
                or not pd.api.types.is_numeric_dtype(series):
            raise ValueError(f"{path.name}: {col} must be numeric")
        values = series.to_numpy(dtype=float)
        if not np.all(np.isfinite(values)):
            raise ValueError(f"{path.name}: {col} not finite")
        if col in ("open", "high", "low", "close") \
                and (np.any(values < 1e-4)
                     or np.any(values > 1e7)):
            # An epsilon price (1e-300) is not a gold quote.
            raise ValueError(f"{path.name}: {col} out of band")
        if col in ("volume", "real_volume", "spread") \
                and np.any(values != np.round(values)):
            raise ValueError(
                f"{path.name}: {col} is fractional — "
                "counts/points are integral")
        if col in ("volume", "real_volume") \
                and (np.any(values < 0) or np.any(values > 1e15)):
            raise ValueError(f"{path.name}: {col} out of band")
        # Spread in points: gold medians 240; 1e15 points is
        # $1e12/oz of fabricated friction, not a measurement.
        if col == "spread" and (np.any(values < 0)
                                or np.any(values > 1e6)):
            raise ValueError(f"{path.name}: {col} out of band")
    o, h, lo, c = (df[k].to_numpy(dtype=float)
                   for k in ("open", "high", "low", "close"))
    if np.any(h < lo) or np.any(o < lo) or np.any(o > h) \
            or np.any(c < lo) or np.any(c > h):
        raise ValueError(f"{path.name}: OHLC geometry impossible")
    df = df.rename(columns={"volume": "tick_volume"})
    df.index = index
    df = df.drop(columns=["time"])
    df["spread_usd"] = df["spread"] * XAUUSD_POINT_USD
    if not np.all(np.isfinite(df["spread_usd"].to_numpy(dtype=float))):
        raise ValueError(f"{path.name}: spread_usd not finite")
    df.attrs["source"] = str(path)
    df.attrs["timeframe"] = timeframe
    df.attrs["symbol"] = "XAUUSD"
    return df


def samples_from_candidates(candidates, bars: pd.DataFrame,
                            ) -> tuple[list[TradeSample], int]:
    """Adapt playbook candidates to TradeSamples.

    Returns ``(samples, skipped)``.  ``bars`` is the frame the
    candidates were scanned on (entry/exit indices address it).
    Junk candidates are skipped and counted — one corrupt
    candidate never aborts the batch, a negative index never
    wraps to the last bar, and a negative measured spread
    never fabricates a profitable r_net."""
    if not isinstance(bars, pd.DataFrame) \
            or not isinstance(bars.index, pd.DatetimeIndex) \
            or bars.index.tz is None or bars.index.hasnans \
            or bars.index.has_duplicates \
            or not bars.index.is_monotonic_increasing \
            or bars.columns.duplicated().any() \
            or (len(bars) and (
                bars.index.min() < pd.Timestamp(
                    "1980-01-01", tz="UTC")
                or bars.index.max() > pd.Timestamp(
                    datetime.now(timezone.utc)
                    + timedelta(days=1)))):
        raise ValueError(
            "bars must be a DataFrame with a valid DatetimeIndex")
    if not isinstance(candidates, (list, tuple)):
        raise ValueError("candidates must be a list")  # noqa: TRY004 - domain validation
    _sym = bars.attrs.get("symbol") if hasattr(bars, "attrs") \
        else None
    foreign = _sym is not None and (
        not isinstance(_sym, str)
        or _canon_label(_sym).upper().replace(" ", "")
        not in _GOLD_TOKENS)
    samples: list[TradeSample] = []
    skipped = 0
    seen_ids: set[str] = set()
    has_spread = "spread_usd" in bars.columns
    for cand in candidates:
        try:
            outcome = cand.outcome
            sig = outcome.signal
            entry_i = _plain_int(outcome.entry_index)
            exit_i = _plain_int(outcome.exit_index)
            direction = _plain_int(sig.direction)
            entry_ref = _plain_number(sig.entry_ref)
            invalidation = _plain_number(sig.invalidation)
            r_gross = _plain_number(outcome.r_net)
            playbook = cand.playbook
            if isinstance(playbook, str):
                playbook = str.__str__(playbook)
            if foreign or entry_i is None or exit_i is None \
                    or not (0 <= entry_i <= exit_i < len(bars)) \
                    or direction not in (1, -1) \
                    or entry_ref is None \
                    or not 0 < entry_ref <= 1e7 \
                    or invalidation is None \
                    or not 0 < invalidation <= 1e7 \
                    or r_gross is None or abs(r_gross) > 1e6 \
                    or not isinstance(playbook, str) \
                    or not playbook.strip() \
                    or len(playbook) > 200 \
                    or any(not ch.isprintable()
                           or ch in "\u2028\u2029"
                           for ch in playbook):
                skipped += 1
                continue
            # Stop side: a long's invalidation sits BELOW entry,
            # a short's ABOVE.  abs() priced a wrong-side stop as
            # honest risk and minted samples no simulator ran.
            if (direction == 1 and not invalidation < entry_ref) \
                    or (direction == -1
                        and not invalidation > entry_ref):
                skipped += 1
                continue
            risk = abs(entry_ref - invalidation)
            # Sub-point risk (epsilon) prices friction at
            # spread/epsilon — a fabricated sample, not a trade.
            if risk < 0.001 or not math.isfinite(risk) \
                    or risk > 1e7:
                skipped += 1
                continue
            # Signal causality + decision_ts: the decision was
            # made at the signal bar.  A signal index after the
            # entry bar decided with future bars; a junk index
            # is not a decision time.  Candidates carrying no
            # signal index (legacy fixtures) decide at entry.
            decision_i = entry_i
            if hasattr(sig, "index"):
                sig_i = _plain_int(sig.index)
                if sig_i is None or not 0 <= sig_i <= entry_i:
                    skipped += 1
                    continue
                decision_i = sig_i
            spread = None
            if has_spread:
                spread = _plain_number(
                    bars["spread_usd"].iloc[entry_i])
                if spread is None or not 0 <= spread <= 1e7:
                    skipped += 1
                    continue
            sample_id = f"{_canon_label(playbook)}-{entry_i}"
            if sample_id in seen_ids:
                skipped += 1
                continue
            sample = TradeSample(
                sample_id=sample_id,
                playbook=playbook,
                direction=direction,
                decision_ts=bars.index[decision_i].to_pydatetime(),
                outcome_ts=bars.index[exit_i].to_pydatetime(),
                r_gross=r_gross,
                risk_usd=risk,
                entry_index=entry_i,
                exit_index=exit_i,
                exit_reason=_SECRET_TEXT_RE.sub(
                    r"\1=<redacted>",
                    str.__str__(outcome.exit_reason))[:200]
                if isinstance(outcome.exit_reason, str) else "",
                spread_usd=spread)
        except Exception:  # noqa: BLE001 - junk candidate = skip
            skipped += 1
            continue
        seen_ids.add(sample.sample_id)
        samples.append(sample)
    samples.sort(key=lambda s: (s.decision_ts, s.sample_id))
    return samples, skipped
