"""Session variants, predeclared before measuring (2026-12-12).

Question: does session context earn as evidence? Variants:
V1 killzone (London 02-05 ET / NY 07-10 ET) vs non-killzone,
   M15 momentum continuation (close vs EMA50 direction), 8-bar
   forward, $0.24 spread, ATR-normalized R (stop 1xATR proxy).
V2 same, hierarchy: only when H4 EMA200 bias agrees.
V3 Asia (18-02 ET) vs killzone under V2.
Wire rule: exp>0 both halves n>=100 and beats comparator.

Causality: the H4 bias for an M15 bar is the last H4 bar CLOSED
by that M15 bar's close.  The original merge_asof on bar-open
times read the forming H4 bar's close/EMA — up to 4h of
lookahead in every hierarchy cell.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import named_row

import pandas as pd

E = "/home/hatch/workspace/gs-mt5-export-20261211"
SPREAD = 0.24


def stat(x):
    """Expectancy cell.  Zero/one sample and non-finite R are
    named (None / invalid count), never NaN expectancy."""
    vals = []
    invalid = 0
    for v in list(x.r) if len(x) and "r" in x else []:
        # Exact plain/numpy numbers only: a float subclass lies
        # through __float__; |R|>1e6 overflowed the sum to inf.
        if type(v).__module__ not in ("builtins", "numpy") \
                or type(v).__name__ not in (
                    "int", "float", "int64", "int32",
                    "float64", "float32"):
            invalid += 1
            continue
        f = float(v)
        if math.isfinite(f) and abs(f) <= 1e6:
            vals.append(f)
        else:
            invalid += 1
    n = len(vals)
    if not n:
        out = {"n": 0, "exp": None, "h1": None, "h2": None}
    else:
        h = n // 2
        out = {"n": n,
               "exp": round(sum(vals) / n, 4),
               "h1": round(sum(vals[:h]) / h, 4) if h else None,
               "h2": round(sum(vals[h:]) / (n - h), 4)}
    if invalid:
        out["invalid"] = invalid
    return out


def _bias_asof(m15: pd.DataFrame, h4: pd.DataFrame) -> pd.Series:
    """H4 bias known at each M15 bar's close (open + 15m): only
    H4 bars whose close (open + 4h) is at or before that."""
    left = pd.DataFrame(
        {"t": pd.DatetimeIndex(m15["t"]) + pd.Timedelta(minutes=15)})
    right = pd.DataFrame(
        {"t": pd.DatetimeIndex(h4["t"]) + pd.Timedelta(hours=4),
         "bias": list(h4["bias"])})
    # scripts9b: merge_asof needs sorted keys, but the result
    # must align to the CALLER's row order — shuffled M15 rows
    # used to receive the sorted bias sequence on wrong bars.
    # Duplicate H4 stamps are ambiguous (last-wins), refuse.
    if right["t"].duplicated().any() or right["t"].isna().any():
        raise ValueError("duplicate/NaT H4 bias stamps")
    left = left.assign(_pos=range(len(left)))
    merged = pd.merge_asof(left.sort_values("t"),
                           right.sort_values("t"),
                           on="t", direction="backward")
    return merged.sort_values("_pos")["bias"].reset_index(drop=True)


def _validate(df: pd.DataFrame, tf: str) -> None:
    if not len(df):
        raise ValueError(f"{tf}: empty frame")
    # scripts9b: duplicate header mangled to close.1, respelled
    # twin, secret extra, foreign scale, wrong spacing and a
    # forming last bar all measured as gold session tape.
    if not set(df.columns) <= {
            "time", "t", "open", "high", "low", "close", "volume",
            "real_volume", "spread"}:
        raise ValueError(f"{tf}: duplicate/extra columns")
    for col in ("open", "high", "low", "close"):
        vals = pd.to_numeric(df[col], errors="coerce")
        if vals.isna().any() or not vals.map(math.isfinite).all() \
                or (vals < 50).any() or (vals > 20000).any():
            raise ValueError(f"{tf}: corrupt {col} values")
    if (df["high"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any() \
            or (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any():
        raise ValueError(f"{tf}: impossible OHLC")
    if df["t"].isna().any() or df["t"].duplicated().any() \
            or not df["t"].is_monotonic_increasing:
        raise ValueError(f"{tf}: times not strictly increasing")
    _tf_min = {"M15": 15, "H4": 240}.get(tf)
    if _tf_min is None:
        raise ValueError(f"unknown timeframe {tf!r}")
    _steps = sorted(
        v / 60.0 for v in pd.DatetimeIndex(df["t"]).to_series(
        ).diff().dt.total_seconds().dropna())
    if len(_steps) >= 19 and (_steps[0] < _tf_min or (
            _steps[len(_steps) // 2] if len(_steps) % 2 else
            (_steps[len(_steps) // 2 - 1]
             + _steps[len(_steps) // 2]) / 2) != _tf_min):
        raise ValueError(f"{tf}: wrong-spacing bars")
    if pd.DatetimeIndex(df["t"]).max() + pd.Timedelta(
            minutes=_tf_min) > pd.Timestamp.now(tz="UTC"):
        raise ValueError(f"{tf}: forming/future last bar")


def main() -> int:
    m15 = pd.read_csv(f"{E}/mt5-M15-20251201-20261211.csv")
    h4 = pd.read_csv(f"{E}/mt5-H4-20251201-20261211.csv")
    for d in (m15, h4):
        d["t"] = pd.to_datetime(d.time, utc=True)
    # Export repeats month-boundary bars verbatim; exact dupes
    # drop, divergent dupes still refuse in _validate.
    m15 = m15.drop_duplicates().reset_index(drop=True)
    h4 = h4.drop_duplicates().reset_index(drop=True)
    _validate(m15, "M15")
    _validate(h4, "H4")
    m15["ema50"] = m15.close.ewm(span=50).mean()
    h4["ema200"] = h4.close.ewm(span=200).mean()
    h4["bias"] = (h4.close > h4.ema200).astype(int) * 2 - 1
    m15["bias"] = _bias_asof(m15, h4).to_numpy()
    tr = (m15.high - m15.low).rolling(14).mean()
    m15["atr"] = tr
    m15["dir"] = (m15.close > m15.ema50).astype(int) * 2 - 1
    m15["fwd"] = m15.close.shift(-8) - m15.close
    m15["r"] = (m15.dir * m15.fwd - SPREAD) / m15.atr
    ny = m15.t.dt.tz_convert("America/New_York")
    m15["hh"] = ny.dt.hour + ny.dt.minute / 60
    m15["kz"] = ((m15.hh >= 2) & (m15.hh < 5)) | \
        ((m15.hh >= 7) & (m15.hh < 10))
    m15["asia"] = (m15.hh >= 18) | (m15.hh < 2)
    d = m15.dropna(subset=["r", "bias"]).iloc[::8]  # non-overlap
    d = d[d.atr > 0]
    if not len(d):
        print("INCONCLUSIVE: no measurable M15 samples")
        return 3
    hier = d[d.dir == d.bias]
    out = {
        "V1_killzone": named_row(stat(d[d.kz]), SPREAD, overlap=("stride_8_forward_window_v1", "population_once_subsets_inherit")),
        "V1_non_kz": named_row(stat(d[~d.kz]), SPREAD, overlap=("stride_8_forward_window_v1", "population_once_subsets_inherit")),
        "V2_hier_kz": named_row(stat(hier[hier.kz]), SPREAD, overlap=("stride_8_forward_window_v1", "population_once_subsets_inherit")),
        "V2_hier_non_kz": named_row(stat(hier[~hier.kz]), SPREAD, overlap=("stride_8_forward_window_v1", "population_once_subsets_inherit")),
        "V3_hier_asia": named_row(stat(hier[hier.asia]), SPREAD, overlap=("stride_8_forward_window_v1", "population_once_subsets_inherit")),
    }
    print(json.dumps(out, indent=1, allow_nan=False))
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: session_variants.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: session_variants.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
