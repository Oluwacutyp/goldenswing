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
the entry/touch bar, outcome at the exit bar, gross R from the
playbook's own simulator, risk = |entry_ref - invalidation|, and
the entry bar's measured spread.  Candidates whose geometry cannot
price friction (zero risk) are skipped and counted in the return's
second element — never silently zero-costed.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .samples import XAUUSD_POINT_USD, TradeSample


def load_mt5_export(export_dir: str | Path, timeframe: str) -> pd.DataFrame:
    """Load one timeframe CSV from an MT5 export directory."""
    export_dir = Path(export_dir)
    matches = sorted(export_dir.glob(f"mt5-{timeframe}-*.csv"))
    if not matches:
        raise FileNotFoundError(
            f"no mt5-{timeframe}-*.csv in {export_dir}")
    df = pd.read_csv(matches[-1], parse_dates=["time"])
    df = df.rename(columns={"volume": "tick_volume"})
    df.index = pd.DatetimeIndex(df["time"]).tz_convert("UTC") \
        if str(df["time"].dtype).endswith("tz]") else \
        pd.to_datetime(df["time"], utc=True)
    df = df.drop(columns=["time"]).sort_index()
    df["spread_usd"] = df["spread"] * XAUUSD_POINT_USD
    df.attrs["source"] = str(matches[-1])
    df.attrs["timeframe"] = timeframe
    return df


def samples_from_candidates(candidates, bars: pd.DataFrame,
                            ) -> tuple[list[TradeSample], int]:
    """Adapt playbook candidates to TradeSamples.

    Returns ``(samples, skipped)``.  ``bars`` is the frame the
    candidates were scanned on (entry/exit indices address it).
    """
    samples: list[TradeSample] = []
    skipped = 0
    has_spread = "spread_usd" in bars.columns
    for cand in candidates:
        outcome = cand.outcome
        sig = outcome.signal
        risk = abs(float(sig.entry_ref) - float(sig.invalidation))
        if risk <= 0 or outcome.entry_index >= len(bars) \
                or outcome.exit_index >= len(bars):
            skipped += 1
            continue
        spread = (float(bars["spread_usd"].iloc[outcome.entry_index])
                  if has_spread else None)
        samples.append(TradeSample(
            sample_id=f"{cand.playbook}-{outcome.entry_index}",
            playbook=cand.playbook,
            direction=int(sig.direction),
            decision_ts=bars.index[outcome.entry_index].to_pydatetime(),
            outcome_ts=bars.index[outcome.exit_index].to_pydatetime(),
            r_gross=float(outcome.r_net),   # playbook r_net is gross
            risk_usd=risk,
            entry_index=int(outcome.entry_index),
            exit_index=int(outcome.exit_index),
            exit_reason=str(outcome.exit_reason),
            spread_usd=spread))
    samples.sort(key=lambda s: (s.decision_ts, s.sample_id))
    return samples, skipped
