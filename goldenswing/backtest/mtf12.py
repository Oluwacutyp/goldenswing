"""Multi-timeframe $12 backtest for the structural engine.

Runs :func:`goldenswing.live.multitf.evaluate` per trigger bar on
rolling windows (causal, closed bars only), one position at a time.
Entry is at the NEXT bar's open (harness parity: the signal is known
at the trigger bar's close), but only if that open is still inside the
POI band — a gap out of the POI skips the trade instead of chasing it.
Risk is recomputed from the actual fill.  Exit: stop wins same-bar
ties, then target, then a 72 trigger-TF-bar time stop.  Cost is
charged in R exactly as the harness does it:
``R_net = R_gross - cost_per_oz / risk_per_oz``.

$12 HONESTY (user-explicit, do not paper over)
--------------------------------------------
``start_balance`` defaults to $12.00 (``PAPER_START_BALANCE_12``).
At the default 1% risk the risk budget is $0.12 per trade.

Every trade is reported in TWO ledgers, never mixed:

- fractional-unit R accounting — ``fractional_units`` is the size
  that would risk exactly the budget (``risk_money / stop_distance``).
  It is a MEASUREMENT device for strategy quality (R-multiples, win
  rate, drawdown).  It is NOT a claim that OANDA would fill it.
- ``oanda_1unit_feasible`` — True iff the risk of ONE ounce (the stop
  distance in dollars, since 1 unit = 1 oz) fits inside the risk
  budget.  Feasible trades are aggregated as a separate subset.
  Margin is reported separately as ``margin_50x`` (1 oz at 50:1) and
  is NOT folded into the flag: OANDA leverage varies by jurisdiction,
  so a single margin rule would be a false universal.  Note that at
  50:1, 1 oz of gold at ~$4000 needs ~$80 margin — a further,
  separate blocker on a $12 account.

Dollar P&L is ``total_R * risk_money`` — it will be tiny.  That is
expected and reported as-is, never inflated.

``amd_phase`` is always ``"unknown"``: AMD-phase classification is not
implemented, and a placeholder label is more honest than a faked one.

TIMEFRAME DATA
--------------
The backtest needs one frame per preset TF.  Coarser frames may be
DERIVED from a finer frame by aggregating closed bars
(:func:`resample_bars`) — that is honest aggregation, not invented
data.  A preset that needs a FINER frame than any supplied data is
refused with a clear error: finer bars cannot be reconstructed from
coarser ones.  E.g. with H1-only data, SWING (D1/H4/H1) runs via
resampling, while INTRADAY (needs M15) is refused.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import pandas as pd

from .data import (
    _hardlinked,
    _plain_path,
    _respelled_dup,
    _symlink_ancestor,
    clean_bars,
)
from ..live.multitf import (PAPER_START_BALANCE_12, PRESETS,
                            TimeframeConfig, evaluate, get_preset)
from .harness import _dir_ok, _fin, _frame_arrays, _pos

# minutes per bar, for coarser/finer reasoning
TF_MINUTES: dict[str, float] = {
    "M1": 1.0, "M5": 5.0, "M15": 15.0, "M30": 30.0, "H1": 60.0,
    "H4": 240.0, "D1": 1440.0, "W1": 10080.0,
}
_RESAMPLE_RULE: dict[str, str] = {
    "M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
    "H1": "1h", "H4": "4h", "D1": "1D", "W1": "1W",
}

TIME_STOP_BARS = 72          # trigger-TF bars, harness parity
WINDOW = 300                 # rolling window per TF passed to evaluate

#: Epsilon-risk floor: below one cent / 1e-5 of price a stop is
#: floating dust (cost/risk booked -4.5e8 R).  Friction parity
#: with the harness: round-trip cost may not exceed the risk.
MIN_RISK_ABS = 0.01
MIN_RISK_REL = 1e-5
#: A POI band wider than a quarter of price is not a zone — the
#: gap-out-of-POI check would pass any fill.
MAX_BAND_REL = 0.25
#: R multiples beyond this are forged rows, never aggregates.
MAX_R = 1e6


def _spacing_ok(frame, tf: str) -> bool:
    """Median bar spacing matches the TF label (gaps/weekends
    allowed, finer prints are not): an H1 frame of 1-minute bars
    or a D1 frame of 15-minute bars is a mislabelled clock, and
    every causal slice/hold computed from the label lies."""
    if tf not in TF_MINUTES or not isinstance(frame, pd.DataFrame) \
            or len(frame) < 2 \
            or not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.isna().any() \
            or not frame.index.is_monotonic_increasing \
            or frame.index.has_duplicates:
        return False
    diffs = frame.index.to_series().diff().dropna()
    label = TF_MINUTES[tf]
    median_min = diffs.median().total_seconds() / 60.0
    min_min = diffs.min().total_seconds() / 60.0
    # Tight: regular 54/66-minute bars passed as H1 under the old
    # 0.9-1.1 band — a mislabelled clock whose causal slices and
    # holds all lie.  Real TF tapes (weekend gaps included) have
    # an exact median step.  Sub-label spacing (59-minute "H1"
    # bars) overlaps the labelled period: the bar is still
    # forming when the next opens, so no tolerance below the
    # label is causal (bt8b).
    return label - 1e-9 <= median_min <= 1.02 * label \
        and min_min >= label - 1e-9


def _geometry_ok(frame) -> bool:
    """Every bar geometrically possible (finite positive OHLC,
    body inside [low, high]) — an inverted bar minted fills."""
    arrs = _frame_arrays(frame)
    return arrs is not None and bool(arrs[4].all())


def _check_tf_frame(tf: str, frame) -> None:
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError(f"{tf} frame needs bars on a DatetimeIndex")
    if not _spacing_ok(frame, tf):
        raise ValueError(
            f"{tf} frame spacing does not match its timeframe label")
    if not _geometry_ok(frame):
        raise ValueError(f"{tf} frame has impossible-geometry bars")


def _check_tz(frames: dict) -> None:
    tzs = {str(f.index.tz) for f in frames.values()
           if isinstance(f, pd.DataFrame) and len(f)
           and isinstance(f.index, pd.DatetimeIndex)}
    if len(tzs) > 1:
        raise ValueError(f"frames mix timezones: {sorted(tzs)}")


# ---------------------------------------------------------------- helpers
def session_of(ts: pd.Timestamp) -> str:
    """Rough UTC session label from the bar timestamp (naive stamps
    are treated as UTC).  Boundaries are approximate, not exchange
    definitions: Asia 00-08, London 08-13, Overlap 13-17, NY 17-22,
    Asia again 22-24.  An unreadable stamp is "unknown" — it used to
    fabricate "Asia" (NaT.hour comparisons all read False)."""
    try:
        ts = pd.Timestamp(ts)
    except (ValueError, TypeError, OverflowError):
        return "unknown"
    if pd.isna(ts):
        return "unknown"
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    h = ts.hour
    if h < 8:
        return "Asia"
    if h < 13:
        return "London"
    if h < 17:
        return "Overlap"
    if h < 22:
        return "NY"
    return "Asia"


def regime_of(bias: int) -> str:
    """Trend/range from the HTF bias: biased = trending, flat = range.
    Anything that is not exactly -1/0/+1 is "unknown", never trend."""
    if _dir_ok(bias):
        return "trend"
    if isinstance(bias, int) and not isinstance(bias, bool) and bias == 0:
        return "range"
    return "unknown"


def oanda_1unit_feasible(stop_distance: float, risk_money: float) -> bool:
    """Can ONE OANDA unit (1 oz) take this trade inside the risk budget?

    1-unit risk in dollars IS the stop distance (1 oz x $/oz).  Feasible
    iff ``stop_distance <= risk_money``.  Risk-only by design (see the
    module docstring): margin is reported separately as ``margin_50x``.
    """
    stop_f, risk_f = _pos(stop_distance), _pos(risk_money)
    if stop_f is None or risk_f is None:
        return False
    return stop_f <= risk_f


def _frame_duration(frame: pd.DataFrame):
    """Median bar spacing as a Timedelta, or None when the frame has
    no readable clock (too short, non-datetime, unsorted)."""
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2 \
            or not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.isna().any() \
            or not frame.index.is_monotonic_increasing:
        return None
    diffs = frame.index.to_series().diff().dropna()
    diffs = diffs[diffs > pd.Timedelta(0)]
    if not len(diffs):
        return None
    step = diffs.median()
    return step if step > pd.Timedelta(0) else None


def _closed_pos(frame: pd.DataFrame, decision_close,
                duration=None) -> int:
    """How many bars of ``frame`` had CLOSED by ``decision_close``.

    Stamp convention is explicit, never guessed from the label:
    frames built by :func:`resample_bars` / :func:`build_tf_frames`
    carry ``attrs["stamp"] == "close"`` (stamp IS the close);
    supplied native frames are open-stamped (the repo convention),
    so a bar counts only when open + duration <= decision.  The old
    slice (stamp <= trigger open) included the native HTF bar
    CONTAINING the trigger bar — future bars — while resampled
    frames read a trigger bar stale.  ``duration`` is the frame's
    median spacing (precompute with :func:`_frame_duration`)."""
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or not isinstance(frame.index, pd.DatetimeIndex):
        return 0
    try:
        decision = pd.Timestamp(decision_close)
    except (ValueError, TypeError, OverflowError):
        return 0
    if pd.isna(decision):
        return 0
    if frame.attrs.get("stamp") == "close":
        cutoff = decision
    else:
        if duration is None:
            duration = _frame_duration(frame)
        if duration is None:
            return 0  # cannot prove any bar closed: absent, not guessed
        cutoff = decision - duration
    try:
        return int(frame.index.searchsorted(cutoff, side="right"))
    except TypeError:
        return 0  # tz-naive vs aware mismatch: absent, never guessed


def _clean_resample_source(df: pd.DataFrame) -> pd.DataFrame:
    """Sorted, deduplicated, sound bars only (volume invalid -> 0).

    The shared loader gate: divergent duplicate prints are
    absent (never keep-last), future/epoch stamps absent,
    string/bool prices absent — the old local copy kept the
    last divergent print and localized a naive clock by guess.
    A naive DatetimeIndex here is the resample caller's own
    frame (documented UTC convention in this module), so it
    is localized before the gate; CSV ingest goes through
    load_ohlc_csv's strict clock instead."""
    if not isinstance(df, pd.DataFrame) or not len(df) \
            or not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"])
    out = df.copy()
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC")
    return clean_bars(out)


def resample_bars(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Aggregate a finer frame into coarser ``tf`` bars.

    Input bars are stamped at their OPEN; the output bars are stamped
    at their CLOSE (period end, ``attrs["stamp"] == "close"``), so a
    causal slice selects exactly the bars that had closed by the
    decision instant.  The final partial bucket (if any) carries a
    close stamp in the future and is therefore never selected early
    — no lookahead.  Corrupt bars are absent (blanked before
    aggregation, so an inf high cannot become the HTF high); an
    unsorted/duplicated clock is sorted/deduped, never position-
    guessed; resampling to a FINER tf than the input spacing is
    refused — finer bars cannot be reconstructed from coarser ones.
    """
    if tf not in _RESAMPLE_RULE:
        raise ValueError(f"cannot resample to unknown TF {tf!r}")
    if not isinstance(df, pd.DataFrame) \
            or not isinstance(df.index, pd.DatetimeIndex):
        return df.iloc[0:0].copy() if isinstance(df, pd.DataFrame) \
            else pd.DataFrame(columns=["open", "high", "low", "close"])
    stamp = df.attrs.get("stamp")
    if stamp not in (None, "open"):
        # Re-resampling a close-stamped frame as if open-stamped
        # shifts composition a full source period (the D1 close
        # read the H4 bar that closed 4h before period end).
        # Provenance is explicit: only open-stamped bars compose.
        raise ValueError(
            f"cannot resample {stamp!r}-stamped source bars: "
            "close-stamped frames are already aggregated")
    # Step from the raw clock (sorted/deduped, corrupt bars still
    # stamped): cleaning first could widen gaps and fake a coarser
    # step.  An unsorted clock sorted here never shifts bars
    # BACKWARD in time (lookahead by construction).
    clock = df[~df.index.duplicated(keep="last")].sort_index()
    clock = clock[clock.index.notna()]
    step = _frame_duration(clock)
    if step is None or len(clock) < 2:
        return clock.iloc[0:0].copy()
    step_min = step.total_seconds() / 60.0
    if TF_MINUTES[tf] < step_min - 1e-9:
        raise ValueError(
            f"cannot resample {step} bars down to {tf}: finer bars "
            f"cannot be reconstructed from coarser ones")
    if TF_MINUTES[tf] % step_min > 1e-9:
        raise ValueError(
            f"cannot resample {step} bars to {tf}: source step "
            f"does not divide the target timeframe")
    if step_min < 1440.0:
        epoch_s = clock.index.asi8 // 1_000_000_000
        if (epoch_s % int(step.total_seconds()) != 0).any():
            raise ValueError(
                "resample source bars are off the timeframe grid")
    # Corrupt bar = absent before aggregation, so an inf high
    # cannot become the HTF high.
    df = _clean_resample_source(df)
    if len(df) < 2:
        return df.iloc[0:0].copy()
    shifted = df.copy()
    shifted.index = df.index + step
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    has_volume = "volume" in shifted.columns
    if has_volume:
        # Plain sum + all-NaN mask (perf5): the lambda agg took
        # pandas' slow per-bucket Python path for the identical
        # sum(min_count=1) result.
        agg["volume"] = "sum"
    resampled = shifted.resample(_RESAMPLE_RULE[tf], closed="right",
                                 label="right")
    out = resampled.agg(agg)
    if has_volume:
        out.loc[resampled["volume"].count() == 0, "volume"] = float("nan")
    out = out.dropna(subset=["open", "high", "low", "close"])
    # Partial buckets are dropped: a bucket built from a minority
    # of its bars (1-2 of 4 M15 bars dressed as an H1 bar, a Sunday
    # stub dressed as D1) is not that timeframe's bar — its
    # high/low/close describe half a period.  Three quarters is
    # honest (gold H4 buckets routinely miss the 21:00 break bar;
    # D1 buckets carry 23 of 24 hours).
    expected = TF_MINUTES[tf] / step_min
    if expected > 1:
        counts = resampled["open"].count()
        keep = counts >= math.ceil(0.75 * expected)
        out = out[keep.reindex(out.index, fill_value=False)]
    # A bucket whose surviving bars are geometrically impossible
    # (e.g. open from one bar, close outside the range) is absent.
    arrs = _frame_arrays(out)
    if arrs is not None:
        out = out[arrs[4]]
    out.attrs["stamp"] = "close"
    return out


def _check_preset_order(preset) -> None:
    """Bias >= zone > trigger, veto coarser than trigger: the
    same TF wearing every leg fakes multi-timeframe agreement
    from one tape (scalp_m1's M5 bias = M5 zone is the one
    honest equality)."""
    needed = [getattr(preset, a, None)
              for a in ("bias_tf", "zone_tf", "trigger_tf")]
    veto_tfs = [getattr(preset, a, None)
                for a in ("veto_tf", "veto_tf2")]
    if any(tf not in TF_MINUTES for tf in needed) \
            or any(tf is not None and tf not in TF_MINUTES
                   for tf in veto_tfs):
        raise ValueError("preset names an unknown timeframe")
    bias, zone, trigger = (TF_MINUTES[tf] for tf in needed)
    if not bias >= zone > trigger or any(
            tf is not None and TF_MINUTES[tf] <= trigger
            for tf in veto_tfs):
        raise ValueError(
            "preset timeframes must order bias >= zone > trigger "
            "(veto coarser than trigger)")


def build_tf_frames(frames: dict[str, pd.DataFrame],
                    preset: TimeframeConfig) -> dict[str, pd.DataFrame]:
    """Ensure a frame exists for every TF the preset needs.

    Coarser frames are resampled from the finest available frame;
    a preset needing a FINER frame than supplied raises ValueError.
    Veto TFs (``preset.veto_tf`` / ``preset.veto_tf2``) are
    best-effort: if no finer frame exists to resample from, the veto
    TF is left missing and the run labels the veto OFF (never an
    error, never a false ON).  Junk frames/presets, mislabelled
    spacing, impossible geometry and mixed timezones are named
    refusals — they used to crash with AttributeError or slice
    future bars as HTF context."""
    if not isinstance(frames, dict) or not frames:
        raise ValueError(  # noqa: TRY004 - named refusal
            "frames must be a dict of TF frames")
    _check_preset_order(preset)
    needed = [getattr(preset, a, None)
              for a in ("bias_tf", "zone_tf", "trigger_tf")]
    veto_tfs = [getattr(preset, a, None)
                for a in ("veto_tf", "veto_tf2")]
    have = {}
    seen_ids: set[int] = set()
    for tf, frame in dict(frames).items():
        if id(frame) in seen_ids:
            raise ValueError(
                "same frame object aliased under two timeframes")
        seen_ids.add(id(frame))
        if tf not in TF_MINUTES:
            raise ValueError(f"unknown timeframe frame {tf!r}")
        _check_tf_frame(tf, frame)
        marked = frame.copy()
        # Provenance, not caller assertion: a SUPPLIED frame is
        # native/open-stamped.  Honouring a caller-set
        # attrs["stamp"]="close" on open bars put the future HTF
        # bar containing the trigger into the stack (lookahead).
        # Only frames resampled HERE carry close stamps.
        marked.attrs["stamp"] = "open"
        have[tf] = marked
    _check_tz(have)
    for tf in needed:
        if tf in have:
            continue
        finer = [t for t in have if TF_MINUTES[t] < TF_MINUTES[tf]]
        if not finer:
            raise ValueError(
                f"preset needs {tf} bars (or finer) but only "
                f"{sorted(have)} available — finer bars cannot be "
                f"reconstructed from coarser ones")
        src = min(finer, key=lambda t: TF_MINUTES[t])
        have[tf] = resample_bars(have[src], tf)
        if not len(have[tf]):
            raise ValueError(f"resampling {src} to {tf} left no bars")
    for tf in veto_tfs:
        if not tf or tf in have:
            continue
        finer = [t for t in have if TF_MINUTES[t] < TF_MINUTES[tf]]
        if not finer:
            continue  # veto unavailable -> labelled OFF, not an error
        src = min(finer, key=lambda t: TF_MINUTES[t])
        have[tf] = resample_bars(have[src], tf)
    return have


# ------------------------------------------------------------------ core
def _summarize(trades: list[dict], risk_money: float) -> dict:
    """Aggregate over measurable trades only: a non-finite r_net is
    unmeasured and excluded (it used to poison every total), and a
    degenerate risk budget reports dollar_pnl 0, never sign-flipped."""
    rs = []
    seen_ids: set[int] = set()
    seen_keys: set = set()
    for t in trades or []:
        if not isinstance(t, dict) or id(t) in seen_ids:
            continue           # same trade object listed twice
        seen_ids.add(id(t))
        t = dict(t)            # plain snapshot, no flipping get()
        from .harness import _int_ok
        sig_i, ent_i = (_int_ok(t.get("signal_index")),
                        _int_ok(t.get("entry_index")))
        if sig_i is not None and ent_i is not None:
            if (sig_i, ent_i) in seen_keys:
                continue       # respelled duplicate of one trade
            seen_keys.add((sig_i, ent_i))
        else:
            # No identity: an exact-content copy is the same
            # trade respelled, not a second sample.
            exact = tuple(sorted(
                (str(k), repr(v)) for k, v in t.items()))
            if exact in seen_keys:
                continue
            seen_keys.add(exact)
        r = _fin(t.get("r_net"))
        if r is not None and abs(r) <= MAX_R:
            rs.append(r)       # beyond MAX_R: forged, sums overflow
    if not rs:
        return {"total_trades": 0, "wins": 0, "win_rate": 0.0,
                "total_R": 0.0, "avg_R": 0.0, "max_drawdown_R": 0.0,
                "profit_factor": 0.0, "dollar_pnl": 0.0}
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    if losses and math.fsum(losses) != 0:
        pf = math.fsum(wins) / abs(math.fsum(losses))
    elif wins:
        pf = float("inf")      # no negative trade: honest infinity
    else:
        pf = 0.0
    # max drawdown on the cumulative-R curve (peak-to-trough, in R)
    peak, max_dd, cum = 0.0, 0.0, 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    risk_f = _fin(risk_money)
    total = math.fsum(rs)
    dollar = total * risk_f if risk_f is not None \
        and 0 <= risk_f <= 1e12 else 0.0
    if not math.isfinite(dollar):
        dollar = 0.0
    return {"total_trades": len(rs), "wins": len(wins),
            "win_rate": 100.0 * len(wins) / len(rs),
            "total_R": float(total), "avg_R": float(total / len(rs)),
            "max_drawdown_R": float(max_dd), "profit_factor": float(pf),
            "dollar_pnl": float(dollar)}


def run_mtf12_backtest(df_by_tf: dict[str, pd.DataFrame],
                       preset: TimeframeConfig, *,
                       start_balance: float = PAPER_START_BALANCE_12,
                       cost_per_oz: float = 0.45,
                       risk_pct: float = 0.01,
                       slippage_per_oz: float = 0.0,
                       enable_veto: bool = True) -> dict:
    """Run the multi-TF engine over the trigger frame.

    ``df_by_tf`` must contain a frame for every TF the preset needs
    (use :func:`build_tf_frames` first).  Frames need a DatetimeIndex
    (UTC) — timestamp alignment is what keeps the HTF slices causal.
    Risk is a FIXED fraction of the starting balance per trade (no
    compounding): with a $12 balance the compounding difference is
    negligible and fixed risk keeps R accounting clean.
    ``enable_veto=False`` skips the hard veto (before/after runs).
    The result carries ``veto_blocked`` (signals killed by the hard
    veto) and ``veto_enabled``.
    """
    if not isinstance(enable_veto, bool):
        raise ValueError("enable_veto must be a bool")  # noqa: TRY004
    if not isinstance(df_by_tf, dict):
        raise ValueError(  # noqa: TRY004 - named refusal
            "frames must be a dict of TF frames")
    df_by_tf = dict(df_by_tf)   # plain snapshot of the mapping
    _check_preset_order(preset)
    needed = [getattr(preset, a, None)
              for a in ("bias_tf", "zone_tf", "trigger_tf")]
    veto_tfs = [getattr(preset, a, None)
                for a in ("veto_tf", "veto_tf2")]
    if len({id(f) for f in df_by_tf.values()}) != len(df_by_tf):
        raise ValueError(
            "same frame object aliased under two timeframes")
    unknown = [tf for tf in df_by_tf if tf not in TF_MINUTES]
    if unknown:
        # A respelled TF key riding beside the real frames is a
        # second tape the report never names — refuse, never
        # silently drop it.
        raise ValueError(f"unknown timeframe frame {unknown[0]!r}")
    from .harness import _int_ok as _iok
    if _iok(getattr(preset, "swing_n", None)) is None \
            or preset.swing_n < 1:
        raise ValueError("preset swing_n must be a positive integer")
    missing = [tf for tf in needed if tf not in df_by_tf]
    if missing:
        raise ValueError(f"missing frames for TFs {missing}; call "
                         f"build_tf_frames first")
    # Spacing/geometry/tz are validated against the TF labels:
    # mislabelled or mixed-tz frames sliced future bars as HTF
    # context, and an inverted signal bar still traded.
    for tf in dict.fromkeys(needed):
        _check_tf_frame(tf, df_by_tf[tf])
    trigger = df_by_tf[preset.trigger_tf].sort_index()
    zone = df_by_tf[preset.zone_tf].sort_index()
    bias_df = df_by_tf[preset.bias_tf].sort_index()
    # veto frames, sorted once (not per bar); a supplied veto
    # frame is validated like any other, a missing one labels
    # the veto OFF below — never a false ON.
    veto_dfs: dict[str, pd.DataFrame] = {}
    for vtf in veto_tfs:
        if vtf and vtf in df_by_tf:
            _check_tf_frame(vtf, df_by_tf[vtf])
            veto_dfs[vtf] = df_by_tf[vtf].sort_index()
    _check_tz({preset.trigger_tf: trigger, preset.zone_tf: zone,
               preset.bias_tf: bias_df, **veto_dfs})
    # A veto frame too short to judge (check_hard_veto needs
    # 2*swing_n+5 bars and ATR14) is no veto frame: labelling it
    # ON claimed protection that could never fire.
    veto_min = max(15, 2 * preset.swing_n + 5)
    veto_available = bool(veto_tfs) and all(
        tf is None or (tf in veto_dfs
                       and len(veto_dfs[tf]) >= veto_min)
        for tf in veto_tfs) and any(
        tf is not None for tf in veto_tfs)
    veto_on = enable_veto and veto_available

    n = len(trigger)
    if n < 32:
        # Warmup is 30 bars and entry needs bar i+1: a shorter
        # trigger evaluates nothing and must not report a book.
        raise ValueError("trigger frame too short to evaluate")

    bal, rp = _pos(start_balance), _pos(risk_pct)
    cost_f, slip_f = _fin(cost_per_oz), _fin(slippage_per_oz)
    if bal is None or rp is None or rp > 1 or cost_f is None \
            or cost_f < 0 or slip_f is None or slip_f < 0:
        raise ValueError(
            "start_balance/risk_pct must be positive (risk_pct <= 1) "
            "and costs finite non-negative")
    risk_money = bal * rp
    arrs = _frame_arrays(trigger)
    if arrs is None:
        raise ValueError("trigger frame lacks usable OHLC columns")
    opens, highs, lows, closes, valid = arrs
    times = trigger.index
    # Durations are the TF labels, never the median spacing: a
    # median below the label admitted the still-forming HTF bar,
    # and a median above it (gap-inflated) read closed bars stale.
    # The label IS the bar period the causal slice proves.
    trig_dur = pd.Timedelta(minutes=TF_MINUTES[preset.trigger_tf])
    zone_dur = pd.Timedelta(minutes=TF_MINUTES[preset.zone_tf])
    bias_dur = pd.Timedelta(minutes=TF_MINUTES[preset.bias_tf])
    veto_durs = {vtf: pd.Timedelta(minutes=TF_MINUTES[vtf])
                 for vtf in veto_dfs}

    trades: list[dict] = []
    skipped_gap = 0
    skipped_bad_stop = 0
    veto_blocked = 0
    evaluated = 0
    i = 30  # need a trigger window for ATR / avg-body / swings
    while i <= n - 2:  # need bar i+1 for the next-open entry
        t = times[i]
        decision = t + trig_dur  # signal known at trigger bar close
        zpos = _closed_pos(zone, decision, zone_dur)
        bpos = _closed_pos(bias_df, decision, bias_dur)
        # Copies, not views: a mutation through the evaluated
        # window must not rewrite snapshot bars later bars read.
        trig_win = trigger.iloc[max(0, i - WINDOW + 1):i + 1].copy()
        zone_win = zone.iloc[max(0, zpos - WINDOW):zpos].copy()
        bias_win = bias_df.iloc[max(0, bpos - WINDOW):bpos].copy()
        eval_frames = {preset.bias_tf: bias_win, preset.zone_tf: zone_win,
                       preset.trigger_tf: trig_win}
        for vtf, vdf in veto_dfs.items():
            vpos = _closed_pos(vdf, decision, veto_durs.get(vtf))
            eval_frames[vtf] = vdf.iloc[
                max(0, vpos - WINDOW):vpos].copy()
        res = evaluate(eval_frames, preset, enable_veto=veto_on)
        evaluated += 1
        if not isinstance(res, dict) \
                or not isinstance(res.get("signal"), bool):
            skipped_bad_stop += 1
            i += 1
            continue
        if not res["signal"]:
            if res.get("reason") == "hard_veto":
                veto_blocked += 1
            i += 1
            continue
        # enter at the NEXT bar's open, only if still inside the POI band
        fill = _pos(opens[i + 1]) if valid[i + 1] else None
        band = res.get("zone") if isinstance(
            res.get("zone"), dict) else {}
        band_lo, band_hi = _pos(band.get("bottom")), _pos(band.get("top"))
        band_level = _pos(band.get("level"))
        if fill is None or band_lo is None or band_hi is None \
                or band_level is None or band_lo > band_hi \
                or not band_lo <= band_level <= band_hi \
                or band_hi - band_lo > MAX_BAND_REL * fill \
                or not (band_lo <= fill <= band_hi):
            skipped_gap += 1
            i += 1
            continue
        stop = _pos(res.get("stop"))
        d = res.get("direction")
        if stop is None or not _dir_ok(d):
            skipped_bad_stop += 1
            i += 1
            continue
        d = int(d)
        risk = (fill - stop) * d
        if not math.isfinite(risk) \
                or risk < max(MIN_RISK_ABS, fill * MIN_RISK_REL,
                              cost_f + slip_f) \
                or risk > fill:
            # Epsilon stop / friction eats the risk: unmeasured.
            skipped_bad_stop += 1
            i += 1
            continue
        # target: evaluate()'s pool target, with the 2R floor
        # re-measured from the actual fill (harness rule).  A pool
        # BEHIND the fill means price already ran to target: the
        # setup is spent, never re-armed with a fresh 2R target.
        pool = _pos(res.get("target"))
        if pool is None or (pool - fill) * d <= 0 \
                or (pool - fill) * d > fill:
            skipped_bad_stop += 1
            i += 1
            continue
        if (pool - fill) * d >= 2.0 * risk:
            target = pool
        else:
            target = fill + d * 2.0 * risk

        # exit scan from the entry bar; stop wins same-bar ties.
        last = min(i + TIME_STOP_BARS, n - 1)
        exit_price, exit_idx, reason = float(closes[last]), last, "timeout"
        corrupt_walk = False
        for k in range(i + 1, last + 1):
            if not valid[k]:
                corrupt_walk = True  # outcome unmeasured, never booked
                break
            if d == 1:
                if lows[k] <= stop:
                    exit_price = stop if opens[k] > stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if highs[k] >= target:
                    exit_price = target if opens[k] < target else opens[k]
                    exit_idx, reason = k, "target"
                    break
            else:
                if highs[k] >= stop:
                    exit_price = stop if opens[k] < stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if lows[k] <= target:
                    exit_price = target if opens[k] > target else opens[k]
                    exit_idx, reason = k, "target"
                    break
        if corrupt_walk or not valid[last] and reason == "timeout":
            skipped_bad_stop += 1
            i += 1
            continue
        if reason == "timeout" and last < i + TIME_STOP_BARS:
            skipped_bad_stop += 1  # truncated horizon: unmeasured
            i += 1
            continue
        r_gross = d * (exit_price - fill) / risk
        r_net = r_gross - (cost_f + slip_f) / risk
        if not math.isfinite(r_net):
            skipped_bad_stop += 1
            i += 1
            continue
        trades.append({
            "signal_index": int(i), "entry_index": int(i + 1),
            "exit_index": int(exit_idx), "exit_reason": reason,
            "direction": d, "entry": fill, "stop": stop,
            "target": float(target), "exit_price": float(exit_price),
            "r_gross": float(r_gross), "r_net": float(r_net),
            "fractional_units": float(risk_money / risk),
            "oanda_1unit_feasible": bool(
                oanda_1unit_feasible(risk, risk_money)),
            "margin_50x": float(fill / 50.0),
            "session": session_of(times[i]),
            "regime": regime_of(res.get("bias")),
            "htf_state": int(res["bias"]) if _dir_ok(res.get("bias"))
            or res.get("bias") == 0 else 0,
            "amd_phase": "unknown",
            "hold_bars": int(exit_idx - i),
            "zone_level": float(band_level),
            "trigger": res.get("trigger")
            if isinstance(res.get("trigger"), str) else None,
        })
        # resume at the exit bar: the next signal enters at exit+1,
        # so positions can never overlap.
        i = exit_idx

    if evaluated == 0:
        raise ValueError("no trigger bars evaluated")
    feasible = [t for t in trades if t["oanda_1unit_feasible"]]
    by_session = {}
    for key in ("Asia", "London", "Overlap", "NY"):
        by_session[key] = _summarize(
            [t for t in trades if t["session"] == key], risk_money)
    by_regime = {key: _summarize(
        [t for t in trades if t["regime"] == key], risk_money)
        for key in ("trend", "range")}
    by_direction = {
        "long": _summarize([t for t in trades if t["direction"] == 1],
                           risk_money),
        "short": _summarize([t for t in trades if t["direction"] == -1],
                            risk_money),
    }
    by_half = {
        "first": _summarize(
            [t for t in trades if t["signal_index"] < n // 2],
            risk_money),
        "second": _summarize(
            [t for t in trades if t["signal_index"] >= n // 2],
            risk_money),
    }
    return {
        "preset": {"bias_tf": preset.bias_tf, "zone_tf": preset.zone_tf,
                   "trigger_tf": preset.trigger_tf,
                   "swing_n": preset.swing_n},
        "start_balance": bal,
        "risk_pct": rp,
        "risk_money": risk_money,
        "cost_per_oz": cost_f,
        "slippage_per_oz": slip_f,
        "n_trigger_bars": n,
        "evaluated_bars": evaluated,
        "skipped_gap_out_of_poi": skipped_gap,
        "skipped_bad_stop": skipped_bad_stop,
        "veto_blocked": veto_blocked,
        "veto_enabled": veto_on,
        "veto_available": veto_available,
        "trades": trades,
        "summary": _summarize(trades, risk_money),
        "feasible_1unit": _summarize(feasible, risk_money),
        "by_session": by_session,
        "by_regime": by_regime,
        "by_direction": by_direction,
        "by_half": by_half,
    }


# ------------------------------------------------------------------ report
def _check_summary(s, risk_money=None) -> None:
    """A summary slice that can be printed honestly: typed counts,
    finite R (PF inf is the one honest infinity), win_rate in
    [0, 100], avg = total/trades.  NaN/inf slices used to print
    as results."""
    if not isinstance(s, dict):
        raise ValueError(  # noqa: TRY004 - named refusal
            "report summary is not a summary")
    n = s.get("total_trades")
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise ValueError("report summary trades forged")
    for key in ("win_rate", "total_R", "avg_R", "max_drawdown_R",
                "dollar_pnl"):
        if _fin(s.get(key)) is None:
            raise ValueError(f"report summary {key} is not finite")
    pf = s.get("profit_factor")
    if _fin(pf) is None and pf != float("inf"):
        raise ValueError("report summary profit_factor forged")
    if pf is not None and _fin(pf) is not None and pf < 0:
        raise ValueError("report summary profit_factor forged")
    if not 0.0 <= s["win_rate"] <= 100.0 \
            or s["max_drawdown_R"] < 0 \
            or (n and abs(s["avg_R"] - s["total_R"] / n) > 1e-6) \
            or (not n and (s["total_R"] != 0 or s["avg_R"] != 0)):
        raise ValueError("report summary numbers inconsistent")
    if abs(s["total_R"]) > n * MAX_R or abs(s["avg_R"]) > MAX_R \
            or s["max_drawdown_R"] > n * MAX_R:
        raise ValueError("report summary R beyond per-trade bound")
    if risk_money is not None:
        risk_f = _fin(risk_money)
        if risk_f is None or risk_f < 0 or abs(
                s["dollar_pnl"] - s["total_R"] * risk_f) > 1e-6 * max(
                    1.0, abs(s["dollar_pnl"])):
            raise ValueError(
                "report summary dollar_pnl is not total_R x risk_money")
    if math.isinf(pf) and (s["win_rate"] != 100.0
                           or s["total_R"] <= 0):
        raise ValueError("report summary pf inf with losses")
    if s["win_rate"] == 100.0 and n and not math.isinf(pf):
        raise ValueError("report summary no losses but finite pf")
    if s["win_rate"] == 0.0 and n and pf != 0.0:
        raise ValueError("report summary no wins but nonzero pf")
    wins = s.get("wins")
    if "wins" in s and wins is None:
        raise ValueError("report summary wins forged")
    if wins is not None:
        from .harness import _int_ok
        if _int_ok(wins) is None or not 0 <= wins <= n \
                or (n and abs(s["win_rate"]
                              - 100.0 * wins / n) > 1e-6):
            raise ValueError("report summary wins forged")
        if math.isinf(pf) and wins != n:
            raise ValueError("report summary pf inf with losses")
        if n and wins == n and not math.isinf(pf):
            raise ValueError("report summary no losses but finite pf")
        if n and wins == 0 and pf != 0.0:
            raise ValueError("report summary no wins but nonzero pf")
    if n and _fin(pf) is not None and (
            (pf < 1.0 and s["total_R"] >= 0)
            or (pf > 1.0 and s["total_R"] <= 0)
            or (pf == 1.0 and s["total_R"] != 0)):
        raise ValueError("report summary pf/total inconsistent")
    if wins is not None and n and (
            (wins == 0 and s["total_R"] > 0)
            or (wins == n and s["total_R"] <= 0)):
        raise ValueError("report summary wins/total inconsistent")
    if (s["total_R"] > 0 and s["dollar_pnl"] < 0) \
            or (s["total_R"] < 0 and s["dollar_pnl"] > 0) \
            or (s["total_R"] == 0 and s["dollar_pnl"] != 0):
        raise ValueError("report summary dollar sign forged")


def _row(label: str, s: dict) -> str:
    _check_summary(s)
    pf = "inf" if math.isinf(s["profit_factor"]) else f"{s['profit_factor']:.2f}"
    return (f"| {label} | {s['total_trades']} | {s['win_rate']:.1f} | "
            f"{s['total_R']:+.2f} | {s['avg_R']:+.3f} | "
            f"{s['max_drawdown_R']:.2f} | {pf} | "
            f"${s['dollar_pnl']:+.2f} |")


def format_report(result: dict) -> str:
    if not isinstance(result, dict) \
            or not isinstance(result.get("preset"), dict) \
            or any(result["preset"].get(k) not in TF_MINUTES
                   for k in ("bias_tf", "zone_tf", "trigger_tf")) \
            or any(_fin(result.get(k)) is None for k in
                   ("start_balance", "risk_pct", "risk_money",
                    "cost_per_oz", "slippage_per_oz")) \
            or any(not isinstance(result.get(k), int)
                   or isinstance(result.get(k), bool)
                   or result[k] < 0 for k in
                   ("n_trigger_bars", "evaluated_bars",
                    "skipped_gap_out_of_poi", "skipped_bad_stop",
                    "veto_blocked")) \
            or not isinstance(result.get("veto_enabled"), bool) \
            or not isinstance(result.get("veto_available"), bool):
        raise ValueError("mtf12 report needs a measured result")
    from .harness import _int_ok
    if _int_ok(result["preset"].get("swing_n")) is None \
            or result["preset"]["swing_n"] < 1 \
            or result["evaluated_bars"] == 0 \
            or result["evaluated_bars"] > result["n_trigger_bars"] \
            or result["start_balance"] <= 0 \
            or not 0 < result["risk_pct"] <= 1 \
            or result["cost_per_oz"] < 0 \
            or result["slippage_per_oz"] < 0 \
            or abs(result["risk_money"] - result["start_balance"]
                   * result["risk_pct"]) > 1e-9 * max(
                       1.0, result["risk_money"]) \
            or (result["veto_enabled"]
                and not result["veto_available"]):
        # evaluated==0, absent veto read as ON, and a risk_money
        # that is not balance x pct are forged results.
        raise ValueError("mtf12 report needs a measured result")
    for key in ("summary", "feasible_1unit"):
        _check_summary(result.get(key), result["risk_money"])
    for group, keys in (("by_direction", ("long", "short")),
                        ("by_half", ("first", "second")),
                        ("by_session", ("Asia", "London", "Overlap",
                                        "NY")),
                        ("by_regime", ("trend", "range"))):
        sub = result.get(group)
        if not isinstance(sub, dict) or set(sub) != set(keys):
            raise ValueError(f"mtf12 report missing {group}")
        for k in keys:
            _check_summary(sub[k], result["risk_money"])
    total = result["summary"]["total_trades"]
    if total > result["evaluated_bars"] \
            or result["feasible_1unit"]["total_trades"] > total \
            or sum(result[g][k]["total_trades"] for k in
                   ("long", "short")
                   for g in ("by_direction",)) != total \
            or sum(result["by_half"][k]["total_trades"]
                   for k in ("first", "second")) != total \
            or sum(result["by_session"][k]["total_trades"]
                   for k in ("Asia", "London", "Overlap", "NY")) != total \
            or sum(result["by_regime"][k]["total_trades"]
                   for k in ("trend", "range")) > total:
        raise ValueError("mtf12 report slices do not sum to the book")
    p = result["preset"]
    lines = [
        "# GoldenSwing — Multi-TF $12 Backtest",
        "",
        f"**Preset:** {p['bias_tf']} bias / {p['zone_tf']} zones / "
        f"{p['trigger_tf']} trigger (swing_n={p['swing_n']}). "
        f"Trigger bars: {result['n_trigger_bars']:,}, evaluated: "
        f"{result['evaluated_bars']:,}, skipped (gap out of POI): "
        f"{result['skipped_gap_out_of_poi']}, skipped (bad stop): "
        f"{result['skipped_bad_stop']}, hard-veto blocked: "
        f"{result['veto_blocked']} "
        f"(veto {'ON' if result['veto_enabled'] else 'OFF'}).",
        "",
        f"**Balance:** ${result['start_balance']:.2f} | "
        f"**Risk:** {result['risk_pct']:.1%} = "
        f"${result['risk_money']:.2f}/trade (fixed, no compounding) | "
        f"**Cost:** ${result['cost_per_oz']:.2f}/oz + "
        f"${result['slippage_per_oz']:.2f} slippage.",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("ALL (fractional-unit R)", result["summary"]),
        _row("OANDA 1-unit feasible", result["feasible_1unit"]),
        "",
        "## By direction (shorts are NOT hidden)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Long", result["by_direction"]["long"]),
        _row("Short", result["by_direction"]["short"]),
        "",
        "## Both halves (a one-half edge is a regime artifact)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("First half", result["by_half"]["first"]),
        _row("Second half", result["by_half"]["second"]),
        "",
        "## By session (UTC)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for key in ("Asia", "London", "Overlap", "NY"):
        lines.append(_row(key, result["by_session"][key]))
    lines += [
        "",
        "## By regime (HTF bias)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Trend", result["by_regime"]["trend"]),
        _row("Range", result["by_regime"]["range"]),
        "",
        "## Honesty notes",
        "",
        "- Fractional-unit R measures STRATEGY quality.  It is not a "
        "claim that OANDA would fill those sizes.",
        "- The OANDA 1-unit feasible subset counts only trades whose "
        "1-oz risk fits the $0.12 budget.  Margin is NOT in that flag: "
        "at 50:1, 1 oz of gold at ~$4000 needs ~$80 margin — a further, "
        "separate blocker on a $12 account.",
        "- `amd_phase` is `unknown` throughout: AMD classification is "
        "not implemented, not faked.",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------- CLI
def load_ohlc_csv(path: str | Path) -> pd.DataFrame:
    """Load an OANDA-style CSV (``ts,open,high,low,close,volume``) with
    a UTC DatetimeIndex."""
    path = _plain_path(path)
    if path.is_symlink() or _symlink_ancestor(path) \
            or not path.is_file() or _hardlinked(path):
        raise ValueError(f"{path}: not a regular file")
    import csv as _csv

    with path.open(newline="", encoding="utf-8-sig",
                   errors="replace") as fh:
        header = next(_csv.reader(fh), [])
    lowered = [str(c).lower() for c in header]
    if len(set(lowered)) != len(lowered) or _respelled_dup(header):
        raise ValueError(f"{path}: duplicate columns {header}")
    df = pd.read_csv(path)
    if "ts" not in df.columns:
        raise ValueError(f"{path}: no ts column")
    if any(c not in df.columns
           for c in ("open", "high", "low", "close")):
        raise ValueError(f"{path}: frame lacks usable OHLC columns")
    # Strict loader gate: epoch-int/numeric ts is absent (never
    # a fabricated 1970/2026 bar), divergent duplicate prints
    # absent, future bars absent, clock sorted UTC.
    return clean_bars(df.set_index("ts"))


def infer_tf(df: pd.DataFrame) -> str:
    """TF name from the median bar interval."""
    if not isinstance(df, pd.DataFrame) or len(df) < 2 \
            or not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("cannot infer TF: no bar clock")
    clock = df[~df.index.duplicated(keep="last")].sort_index()
    clock = clock[clock.index.notna()]
    step = _frame_duration(clock)
    if step is None:
        raise ValueError("cannot infer TF: no positive bar interval")
    minutes = step.total_seconds() / 60.0
    best = min(TF_MINUTES, key=lambda t: abs(TF_MINUTES[t] - minutes))
    if abs(TF_MINUTES[best] - minutes) > 0.01 * TF_MINUTES[best]:
        raise ValueError(
            f"cannot infer TF: median bar is {minutes:.1f} minutes")
    return best


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing multi-TF $12 backtest",
        allow_abbrev=False)
    ap.add_argument("--csv", required=True,
                    help="base OHLC CSV (ts,open,high,low,close,volume)")
    ap.add_argument("--preset", default="swing",
                    choices=sorted(PRESETS),
                    help="preset (default: swing)")
    ap.add_argument("--balance", type=float,
                    default=PAPER_START_BALANCE_12)
    ap.add_argument("--risk-pct", type=float, default=0.01)
    ap.add_argument("--cost-per-oz", type=float, default=0.45)
    ap.add_argument("--slippage-per-oz", type=float, default=0.0)
    ap.add_argument("--no-veto", action="store_true",
                    help="disable the hard veto (before/after comparison)")
    for tf in ("d1", "h4", "m15", "m5", "m1"):
        ap.add_argument(f"--{tf}", default=None,
                        help=f"optional extra {tf.upper()} CSV")
    args = ap.parse_args(argv)

    preset = get_preset(args.preset)
    base = load_ohlc_csv(args.csv)
    frames = {infer_tf(base): base}
    for tf, path in (("D1", args.d1), ("H4", args.h4), ("M15", args.m15),
                     ("M5", args.m5), ("M1", args.m1)):
        if path:
            frames[tf] = load_ohlc_csv(path)
    try:
        frames = build_tf_frames(frames, preset)
        result = run_mtf12_backtest(
            frames, preset, start_balance=args.balance,
            cost_per_oz=args.cost_per_oz, risk_pct=args.risk_pct,
            slippage_per_oz=args.slippage_per_oz,
            enable_veto=not args.no_veto)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    print(format_report(result))
    print(f"Frames used: "
          + ", ".join(f"{tf}={len(frames[tf]):,}"
                      for tf in (preset.bias_tf, preset.zone_tf,
                                 preset.trigger_tf)))


if __name__ == "__main__":
    main()
