"""Measure the new MT5 playbooks on OANDA XAUUSD H1 (2024-10 -> 2026-10).

Each new setup (V-reversal, retracement trap, inversion, order block,
killzone open, turtle soup, Judas swing) runs its own
``candidates()`` over the full window with its own entry rules and
the shared exit discipline (1.5R target, stop = invalidation +/-
0.25 ATR, invalidation exit at close, 48-bar max hold).  Each
reading is reported against the historical bar:

    PF >= 1.10 AND total R > 0 AND trades >= 30

That bar is a MAP reference line, not a gate (owner directive
2026-10-22): backtests show where a setup historically worked;
promotion to live execution on the demo is the owner's decision
and forward live-demo performance is the verdict.  This script
measures — it no longer assigns executing vs shadow.

Halves (first/second half R) are printed for stability: a setup
positive in only one half is suspect wherever it trades.

Usage:  python scripts/validate_new_playbooks.py
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import (
    MIN_PF, MIN_TRADES, promotion_verdict, summarize)
from goldenswing.playbooks.inversion import InversionPlaybook
from goldenswing.playbooks.judas_swing import JudasSwingPlaybook
from goldenswing.playbooks.killzone_open import KillzoneOpenPlaybook
from goldenswing.playbooks.order_block import OrderBlockPlaybook
from goldenswing.playbooks.retracement_trap import RetracementTrapPlaybook
from goldenswing.playbooks.turtle_soup import TurtleSoupPlaybook
from goldenswing.playbooks.v_reversal import VReversalPlaybook

DATA = Path(__file__).resolve().parents[1] / "data" \
    / "OANDA_XAU_USD_H1_20241001_20261012.csv"

PLAYBOOKS = [
    VReversalPlaybook,
    RetracementTrapPlaybook,
    InversionPlaybook,
    OrderBlockPlaybook,
    KillzoneOpenPlaybook,
    TurtleSoupPlaybook,
    JudasSwingPlaybook,
]



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _validate_ohlc(df: pd.DataFrame, label: str) -> pd.DataFrame:
    """Corrupt bars are not a validation sample: NaN/duplicate/
    non-positive bars used to measure as a reading (or crash)."""
    if df.empty:
        raise ValueError(f"{label}: no bars")
    if not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None or df.index.hasnans:
        raise ValueError(f"{label}: index is not a UTC timeline")
    if df.index.has_duplicates or not df.index.is_monotonic_increasing:
        raise ValueError(f"{label}: duplicate/unsorted timestamps")
    if df.index.isna().any():
        raise ValueError(f"{label}: NaT timestamps")
    cols = ["open", "high", "low", "close", "volume"]
    values = df[cols].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"{label}: non-finite OHLCV values")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError(f"{label}: non-positive prices")
    if (df["high"] < df["low"]).any() or (df["volume"] < 0).any():
        raise ValueError(f"{label}: high<low or negative volume")
    if (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any():
        raise ValueError(f"{label}: open/close outside high/low")
    from datetime import datetime, timedelta, timezone
    if len(df) and df.index[-1].to_pydatetime() > \
            datetime.now(timezone.utc) + timedelta(days=1):
        raise ValueError(f"{label}: future-stamped bars")
    return df



def _input_refusal(path) -> None:
    """Symlink/FIFO/non-regular input is not the data file it
    claims to be (stale cache redirected, FIFO blocks)."""
    import stat as _stat
    p = Path(path)
    _abs = p if p.is_absolute() else Path.cwd() / p
    if p.is_symlink() or any(
            a.is_symlink() for a in _abs.parents) \
            or not _stat.S_ISREG(p.lstat().st_mode) \
            or p.lstat().st_nlink > 1:
        raise ValueError(f"{p.name}: not a regular file")

def load() -> pd.DataFrame:
    _input_refusal(DATA)
    with open(DATA, encoding="utf-8") as _fh:
        _header = _fh.readline().strip().split(",")
    if len(_header) != len(set(_header)):
        raise ValueError(f"{DATA.name}: duplicate columns")
    df = pd.read_csv(DATA, parse_dates=["ts"])
    if df["ts"].dtype.kind in "fiu":
        raise ValueError(f"{DATA.name}: numeric timestamps")
    df["ts"] = pd.to_datetime(df["ts"], utc=True, errors="coerce")
    df = df.set_index("ts")  # no silent sort of a shuffled export
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return _validate_ohlc(
        df[["open", "high", "low", "close", "volume"]], DATA.name)



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile15)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    # argv used to be ignored entirely: --help started the full
    # measurement.  argparse owns it now (unknown -> rc2).
    ap = _Parser(description=__doc__, allow_abbrev=False)
    ap.parse_args(_argv_guard(ap, argv))
    print(_reg_basis.basis_line("validate_new_playbooks.py"))
    try:
        df = load()
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot load data: {exc}", file=sys.stderr)
        return 2
    if len(df) < 500:
        print(f"INCONCLUSIVE: {len(df)} H1 bars is below the "
              f"500-bar floor for a playbook reading.")
        return 3
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400 / 365.25
    ctx = EngineContext(df=df, states=[], years=years,
                        instrument="XAUUSD")
    mid = len(df) // 2
    print(f"bars: {len(df)}  window: {df.index[0].date()} -> "
          f"{df.index[-1].date()}  ({years:.2f} years)")
    print(f"historical bar (map reference, not a gate): PF >= "
          f"{MIN_PF} AND total R > 0 AND trades >= {MIN_TRADES}")
    print()
    verdicts: dict[str, bool] = {}
    total_trades = 0
    for cls in PLAYBOOKS:
        pb = cls()
        raw_cands = pb.candidates(ctx)
        seen, cands = set(), []
        for c in raw_cands:
            # Distinct objects, same signal: id() dedupe let 40
            # copies of one trade clear the 30-trade bar (8a).
            key = (getattr(c, "signal_index", None),
                   getattr(c, "direction", None))
            if id(c) in seen or key in seen:
                continue
            seen.add(id(c))
            seen.add(key)
            if type(getattr(c, "signal_index", None)) is int \
                    and 0 <= c.signal_index < len(df) \
                    and type(getattr(c, "direction", None)) is int \
                    and c.direction in (1, -1):
                cands.append(c)
        rs = [c.outcome.r_net for c in cands]
        s = summarize(rs)
        # Halves (by signal bar): stability check, not part of the rule.
        def _finite_r(c):
            r = c.outcome.r_net
            return float(r) if type(r) in (int, float) \
                and abs(r) <= 1e6 and np.isfinite(r) else None
        first = [r for c in cands if c.signal_index < mid
                 for r in [_finite_r(c)] if r is not None]
        second = [r for c in cands if c.signal_index >= mid
                  for r in [_finite_r(c)] if r is not None]
        ok, reason = promotion_verdict(s)
        verdicts[pb.name] = ok
        total_trades += s["trades"]
        # PF 1.096 rendered 1.10 beside the 1.10 bar read as
        # clearing it (scripts9a); show deciding digits.
        print(f"{pb.name}: trades={s['trades']} win={s['win_rate']:.1%} "
              f"total_R={s['total_r']:+.1f} PF={(f"{s['pf']:.3f}" if np.isfinite(s['pf']) else 'n/a')} "
              f"avg_R={s['avg_r']:+.2f} maxDD={s['max_dd_r']:.1f}R "
              f"first_half_R={sum(first):+.1f} "
              f"second_half_R={sum(second):+.1f} -> "
              f"{'clears the historical bar' if ok else 'under the bar'} "
              f"({reason})")
    print()
    above = [n for n, ok in verdicts.items() if ok]
    below = [n for n, ok in verdicts.items() if not ok]
    print(f"clears the historical bar: {above or 'none'}")
    print(f"under the bar (map reading only — execution is the "
          f"owner's call): {below or 'none'}")
    if total_trades == 0:
        print("INCONCLUSIVE: zero trades across every playbook — "
              "nothing was measured.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
