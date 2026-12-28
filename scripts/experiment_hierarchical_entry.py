#!/usr/bin/env python3
"""Hierarchical entry experiment: H1 setup + M5 trigger vs H1 market entry.

The user's hypothesis: the concepts were killed as H1-entry
implementations, not as concepts. This tests it directly.

Setup (identical for both arms):
  - GoldenSwingDetector (anchor config) over OANDA XAU/USD H1,
    2022-01-01 -> 2024-10-01 (the sacred held-out window).
  - Same gates: score >= 60, same signal set.

Arm A (baseline, the killed implementation):
  - simulate_signal_v2 on H1: enter at next H1 open, stop at
    invalidation +/- buffer. This replicates the held-out kill.

Arm B (hierarchical):
  - H1 marks the setup AND the entry_zone (bias + level, no timing).
  - Drop to M5: wait for price to touch the zone (max 24 H1 bars).
  - Enter at the next M5 open after the touch.
  - Stop: zone extreme +/- 0.3 * H1 ATR (tighter, structure-based).
  - Targets: the same HTF liquidity targets; same exit machinery
    (simulate_signal_v2 run on the M5 tape with the adjusted signal).

No tuning: the 24-bar timeout and 0.3x buffer are fixed a priori.
This window is sacred held-out data — the read is diagnostic only.

Writes experiments/HIERARCHICAL_ENTRY.md.
"""
from __future__ import annotations

import copy
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.harness import (
    Outcome, book_metrics, simulate_signal_v2)
from goldenswing.backtest.mtf_data import fetch_ltf_window, load_oanda
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import SweepReversalPlaybook
from goldenswing.playbooks.base import EngineContext

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "experiments" / "HIERARCHICAL_ENTRY.md"

START = "2022-01-01T00:00:00Z"
END = "2024-10-01T00:00:00Z"

#: Max H1 bars to wait for the M5 zone touch before giving up.
MAX_WAIT_H1 = 24
#: Stop buffer beyond the zone extreme, in H1 ATRs.
ZONE_BUFFER_ATR = 0.3



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def stamp_extracted_arm(container, arm: str):
    """Verify-then-name one extracted arm: the container
    must already carry the registered row_basis AND the
    arm's own *_row_basis (arm + outcome count matching
    the stored list) or refuse (legacy containers are
    stale; re-run, never relabel)."""
    if type(arm) is not str or arm not in ("base", "hier"):
        raise ValueError(
            f"hierarchical arm junk: {arm!r}")
    if type(container) is not dict or any(
            container.get(k) != v for k, v in
            _reg_basis.registry_fields(
                "experiment_hierarchical_entry.py").items()):
        raise ValueError(
            "hierarchical container carries no registered "
            "row_basis: refusing to stamp extracted arm "
            "(legacy stale; re-run, never relabel)")
    outcomes = container.get(f"{arm}_outcomes")
    if type(outcomes) is not list:
        raise ValueError(
            f"hierarchical {arm}_outcomes junk: refusing")
    arm_basis = container.get(f"{arm}_row_basis")
    want = {**_reg_basis.registry_fields(
        "experiment_hierarchical_entry.py"),
        "arm": arm, "outcomes": len(outcomes)}
    if type(arm_basis) is not dict or arm_basis != want:
        raise ValueError(
            f"hierarchical {arm}_row_basis does not "
            "match arm/outcome count: refusing")
    return outcomes, want


_EXIT_REASONS = {"target", "stop", "timeout", "trail"}


def stamp_single_outcome(container, arm: str, index: int):
    """Verify-then-name ONE extracted Outcome: exact
    harness Outcome type, fields snapshotted from the
    stored __dict__ (lying properties never read),
    closed exit vocabulary, bounded indices, signal
    index/direction bound. Returned fields are the
    snapshot; mutating the object later cannot rewrite
    them. Legacy/junk refuses."""
    outcomes, fields = stamp_extracted_arm(container, arm)
    if type(index) is not int or \
            not 0 <= index < len(outcomes):
        raise ValueError(
            f"hierarchical outcome index junk: {index!r}")
    outcome = outcomes[index]
    if type(outcome) is not Outcome:
        raise ValueError(
            "hierarchical extracted object is not an "
            "exact harness Outcome: refusing")
    stored = outcome.__dict__
    r_net = stored.get("r_net")
    reason = stored.get("exit_reason")
    entry = stored.get("entry_index")
    exit_ = stored.get("exit_index")
    if type(r_net) not in (int, float) or \
            not math.isfinite(r_net) or abs(r_net) > 1e6 \
            or reason not in _EXIT_REASONS \
            or type(entry) is not int or \
            type(exit_) is not int or \
            not 0 <= entry <= exit_ <= 10 ** 7:
        raise ValueError(
            "hierarchical outcome fields junk: refusing "
            "to stamp")
    signal = stored.get("signal")
    sig_stored = getattr(signal, "__dict__", None)
    if type(sig_stored) is not dict:
        raise ValueError(
            "hierarchical outcome signal junk: refusing")
    sig_index = sig_stored.get("index")
    direction = sig_stored.get("direction")
    if type(sig_index) is not int or \
            not 0 <= sig_index <= 10 ** 7 or \
            type(direction) is not int or \
            direction not in (1, -1):
        raise ValueError(
            "hierarchical outcome signal junk: refusing")
    return outcome, {**fields, "index": index,
                     "r_net": float(r_net),
                     "exit_reason": reason,
                     "entry_index": entry,
                     "exit_index": exit_,
                     "signal_index": sig_index,
                     "direction": direction}


def main() -> int:
    print(_reg_basis.basis_line("experiment_hierarchical_entry.py"))
    pkl = REPO / "experiments" / "hierarchical_outcomes.pkl"
    for dest in (OUT, pkl):
        if dest.is_symlink() or (dest.exists() and not dest.is_file()):
            print(f"refusing to write through symlink/dir: {dest}")
            return 2
    print("loading OANDA H1/H4 ...", flush=True)
    df = load_oanda("H1", START, END)
    print(f"H1: {len(df)} bars", flush=True)
    if len(df) < 2:
        print("INCONCLUSIVE: fewer than 2 H1 bars")
        return 3

    print("featurizing ...", flush=True)
    states = read_and_featurize(df, {})
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="XAUUSD")
    pb = SweepReversalPlaybook()

    print("scanning detector ...", flush=True)
    sigs = [s for s in pb.detector.scan(states)
            if s is not None and s.score >= 60.0]
    print(f"{len(sigs)} signals at score>=60", flush=True)
    if not sigs:
        # Zero signals used to overwrite the report + pickle with
        # PF=0.00 books and exit 0.
        print("INCONCLUSIVE: 0 signals — report not overwritten")
        return 3

    base_out, hier_out = [], []
    hier_trades, hier_skipped = 0, 0
    for n, sig in enumerate(sigs):
        if n % 25 == 0:
            print(f"  signal {n}/{len(sigs)} ...", flush=True)
        oc_a = simulate_signal_v2(df, sig)
        if oc_a is not None:
            base_out.append(oc_a)
        try:
            oc_b = simulate_hierarchical(sig, df)
        except Exception as e:  # noqa: BLE001 — one bad window skips
            print(f"  warn: hierarchical sim failed on signal {n}: {e}")
            oc_b = None
        if oc_b is not None:
            hier_out.append(oc_b)
            hier_trades += 1
        else:
            hier_skipped += 1

    m_a = book_metrics(base_out, years)
    m_b = book_metrics(hier_out, years)

    # Basis sidecar path validated BEFORE any publish: a
    # refused sidecar never leaves a fresh pickle/report
    # beside a stale basis (breaker NOT CLEAR).
    sidecar = pkl.with_name(
        "hierarchical_outcomes.basis.json")
    if sidecar.is_symlink() or (sidecar.exists() and (
            not sidecar.is_file()
            or sidecar.stat().st_nlink > 1)):
        print(f"refusing aliased basis sidecar: {sidecar}")
        return 2
    # persist outcomes so metric tweaks never require a re-run
    import hashlib as _hashlib
    import os as _os_pkl
    import pickle
    import tempfile as _tempfile_pkl
    _fd_pkl, _tmp_pkl = _tempfile_pkl.mkstemp(
        dir=str(pkl.parent), prefix=".hier-", suffix=".tmp")
    with _os_pkl.fdopen(_fd_pkl, "wb") as f:
        pickle.dump({"base": base_out, "hier": hier_out,
                     "years": years,
                     "row_basis": _reg_basis.registry_fields(
                         "experiment_hierarchical_entry.py"),
                     "base_row_basis": {
                         **_reg_basis.registry_fields(
                             "experiment_hierarchical_"
                             "entry.py"),
                         "arm": "base",
                         "outcomes": len(base_out)},
                     "hier_row_basis": {
                         **_reg_basis.registry_fields(
                             "experiment_hierarchical_"
                             "entry.py"),
                         "arm": "hier",
                         "outcomes": len(hier_out)}},
                    f)
        f.flush()
        _os_pkl.fsync(f.fileno())
    _os_pkl.replace(_tmp_pkl, pkl)
    _pkl_sha = _hashlib.sha256(
        pkl.read_bytes()).hexdigest()
    def row(m):
        if not m["trades"]:
            return "    0  INCONCLUSIVE (no sample)"
        pf = (f"{m['pf']:.2f}" if m['pf'] != float('inf')
              else "n/a(no losses)")
        return (f"{m['trades']:>5}  {m['return_pct']:>8.2f}%  "
                f"{pf:>6}  {m['win_rate']:>6.1f}%")

    md = f"""# Hierarchical entry experiment (H1 setup + M5 trigger)

## Design
- Detector: anchor GoldenSwingDetector, score >= 60, unchanged.
- Data: OANDA XAU/USD H1 2022-01-01 -> 2024-10-01 (sacred held-out).
- Arm A (baseline): H1 market entry at next open, H1 invalidation stop.
- Arm B (hierarchical): wait for M5 touch of the signal's entry_zone
  (max {MAX_WAIT_H1} H1 bars), enter next M5 open, stop at zone extreme
  +/- {ZONE_BUFFER_ATR}x H1 ATR. Same targets, same exit machinery.

## Results
| arm | trades | net | PF | win rate |
|---|---:|---:|---:|---:|
| A: H1 entry | {row(m_a)} |
| B: M5 zone entry | {row(m_b)} |

Hierarchical: {hier_trades} entries taken, {hier_skipped} signals never
touched the zone (no trade — by design).

## Read
{'TBD — fill after run.'}
"""
    md = _reg_basis.basis_line(
        "experiment_hierarchical_entry.py") + "\n\n" + md
    if OUT.is_symlink() or (OUT.exists() and not OUT.is_file()):
        raise SystemExit(f"refusing symlinked report path: {OUT}")
    if not _write_report(OUT, md):
        raise SystemExit(f"refusing aliased report: {OUT}")
    # Basis sidecar beside the pickle, written LAST as the
    # commit marker (atomic temp+replace). The container
    # dict and sidecar name the basis; extracted base/hier
    # lists or single Outcome objects alone do not --
    # stamp_extracted_arm / stamp_single_outcome name
    # an extracted arm's / single Outcome's basis;
    # never relabel old pickles.
    import json as _json
    import os as _os
    import tempfile as _tempfile
    _fd, _tmp = _tempfile.mkstemp(
        dir=str(sidecar.parent), prefix=".basis-",
        suffix=".tmp")
    with _os.fdopen(_fd, "w", encoding="utf-8",
                    newline="\n") as _fh:
        _fh.write(_json.dumps(
        {"row_basis": _reg_basis.registry_fields(
            "experiment_hierarchical_entry.py"),
         "basis_line": _reg_basis.basis_line(
             "experiment_hierarchical_entry.py"),
         "pickle": pkl.name,
         "pickle_sha256": _pkl_sha,
         "base_outcomes": len(base_out),
         "hier_outcomes": len(hier_out)},
        indent=2, sort_keys=True, allow_nan=False) + "\n")
    _os.replace(_tmp, sidecar)

    print(md)
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_hierarchical_entry.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_hierarchical_entry.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
