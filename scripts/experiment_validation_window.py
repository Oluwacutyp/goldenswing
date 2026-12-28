#!/usr/bin/env python3
"""Validation-window check: does the anchor replicate on OANDA spot
2024-10-01 -> 2026-10-11 (its own validation regime, different feed)?

If profitable: regime problem confirmed (works in bull, fails 2022-24).
If not: data/instrument mismatch or overfit — deeper problem.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.harness import book_metrics, simulate_signal_v2
from goldenswing.backtest.mtf_data import load_oanda
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import SweepReversalPlaybook
from goldenswing.playbooks.base import EngineContext

START = "2024-10-01T00:00:00Z"
END = "2026-10-12T00:00:00Z"



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _pf(pf) -> str:
    if pf == float("inf"):
        return "n/a(no losses)"
    try:
        v = float(pf)
    except (TypeError, ValueError):
        return "invalid"
    return f"{v:.2f}" if math.isfinite(v) and v >= 0 \
        else "invalid"


def main() -> int:
    print(_reg_basis.basis_line("experiment_validation_window.py"))
    print("loading ...", flush=True)
    df = load_oanda("H1", START, END)
    print(f"H1: {len(df)} bars", flush=True)
    if len(df) < 2:
        print("INCONCLUSIVE: fewer than 2 H1 bars in window")
        return 3
    states = read_and_featurize(df, {})
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="XAUUSD")
    pb = SweepReversalPlaybook()
    sigs = [s for s in pb.detector.scan(states)
            if s is not None and s.score >= 60.0]
    print(f"{len(sigs)} signals", flush=True)
    if not sigs:
        # Zero signals used to print PF=0.00/win=0.0% books and
        # exit 0 — a fabricated reading, not a validation result.
        print("INCONCLUSIVE: 0 signals — nothing validated")
        return 3
    outs = []
    for s in sigs:
        oc = simulate_signal_v2(df, s)
        if oc is not None:
            outs.append(oc)
    if not outs:
        print("INCONCLUSIVE: signals produced no graded outcomes")
        return 3
    m = book_metrics(outs, years)
    longs = [o for o in outs if o.signal.direction == 1]
    shorts = [o for o in outs if o.signal.direction == -1]
    ml = book_metrics(longs, years)
    ms = book_metrics(shorts, years)
    print(f"ALL:   n={m['trades']} net={m['return_pct']:.2f}% "
          f"PF={_pf(m['pf'])} win={m['win_rate']:.1f}%")
    print(f"LONG:  n={ml['trades']} net={ml['return_pct']:.2f}% "
          f"PF={_pf(ml['pf'])} win={ml['win_rate']:.1f}%")
    print(f"SHORT: n={ms['trades']} net={ms['return_pct']:.2f}% "
          f"PF={_pf(ms['pf'])} win={ms['win_rate']:.1f}%")


    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_validation_window.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_validation_window.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
