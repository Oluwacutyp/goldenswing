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

from goldenswing.backtest.harness import book_metrics, simulate_signal_v2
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

def stamp_extracted_arm(container, arm):
    """Verify-then-name an extracted arm: container must
    already carry the registered row_basis (a legacy
    pickle / junk list never mints a basis here).
    Returns (outcomes, fields) with arm+count bound."""
    if arm not in ("base", "hier"):
        raise ValueError(
            f"unknown hierarchical arm {arm!r}: "
            "refusing to name its basis")
    fields = _reg_basis.registry_fields(
        "experiment_hierarchical_entry.py")
    if type(container) is not dict or \
            container.get("row_basis") != fields:
        raise ValueError(
            "extracted arm container does not carry "
            "the registered row_basis: refusing to "
            "relabel legacy/junk outcomes")
    outcomes = container.get(arm)
    if type(outcomes) not in (list, tuple):
        raise ValueError(
            "extracted arm is not a plain list/tuple: "
            "refusing to name its basis")
    return list(outcomes), {**fields, "arm": arm,
                             "outcomes": len(outcomes)}


def simulate_hierarchical(sig, df_h1) -> object | None:
    """M5 patient entry for one H1 signal. None if no zone touch."""
    d = sig.direction
    # Junk direction/zone/ATR used to fall through: direction 0
    # scored as a short, NaN zone compared False everywhere, and
    # NaN ATR silently became a zero buffer (fabricated stop).
    if isinstance(d, bool) or d not in (1, -1):
        return None
    try:
        zone = [float(v) for v in sig.entry_zone]
    except (TypeError, ValueError):
        return None
    if len(zone) != 2 or not isinstance(
            sig.entry_zone, (list, tuple)) or not all(
            type(v) in (int, float) and math.isfinite(v)
            and 50 <= v <= 20000 for v in sig.entry_zone):
        # scripts9b: Decimal/string zone claims, foreign
        # scale, and epsilon ATR (stop inside the spread).
        return None
    atr = sig.atr
    if isinstance(atr, bool) or not isinstance(atr, (int, float)) \
            or not math.isfinite(float(atr)) or atr <= 0.24:
        return None
    if isinstance(sig.index, bool) \
            or not isinstance(sig.index, int) \
            or not 0 <= sig.index < len(df_h1):
        return None
    z_lo, z_hi = sorted(zone)
    if z_hi - z_lo < 0.01:
        return None
    t_sig = df_h1.index[sig.index]
    # the signal is known at the CLOSE of its H1 bar
    search_start = t_sig + pd.Timedelta(hours=1)
    # scripts9b: pre-bars give a causal ATR at an early touch.
    m5 = fetch_ltf_window(t_sig + pd.Timedelta(hours=1), "M5",
                          bars_before=14,
                          bars_after=MAX_WAIT_H1 * 12 + 12)
    if len(m5) < 3:
        return None
    _start_pos = int(m5.index.searchsorted(search_start))
    if len(m5) - _start_pos < 3:
        return None
    # scripts9b: the M5 tape itself — duplicate/unsorted
    # stamps, NaN/impossible/foreign-scale bars, wrong
    # spacing, or bars past the declared 24h wait fabricate
    # the patient entry.
    if (not isinstance(m5.index, pd.DatetimeIndex)
            or m5.index.has_duplicates
            or not m5.index.is_monotonic_increasing
            or m5.index.max() > search_start
            + pd.Timedelta(hours=MAX_WAIT_H1 + 1)):
        return None
    _steps = sorted(
        v / 60.0 for v in m5.index.to_series().diff(
        ).dt.total_seconds().dropna())
    if len(_steps) >= 19 and (_steps[0] < 5 or (
            _steps[len(_steps) // 2] if len(_steps) % 2 else
            (_steps[len(_steps) // 2 - 1]
             + _steps[len(_steps) // 2]) / 2) != 5):
        return None
    try:
        _o = m5["open"].to_numpy(float)
        _h = m5["high"].to_numpy(float)
        _l = m5["low"].to_numpy(float)
        _c = m5["close"].to_numpy(float)
    except (KeyError, TypeError, ValueError):
        return None
    if not (np.isfinite(_o).all() and np.isfinite(_h).all()
            and np.isfinite(_l).all() and np.isfinite(_c).all()
            and (_c >= 50).all() and (_c <= 20000).all()
            and (_h >= _c).all() and (_l <= _c).all()
            and (_h >= _l).all() and (_o >= _l).all()
            and (_o <= _h).all()):
        return None

    low = m5["low"].to_numpy()
    high = m5["high"].to_numpy()
    # First M5 bar whose range INTERSECTS the zone
    # (scripts9b: one-sided low <= zone_hi "touched" a zone
    # far above price on bar one — a fill that never traded).
    touch = None
    for i in range(_start_pos, len(m5)):
        if low[i] <= z_hi and high[i] >= z_lo:
            touch = i
            break
    if touch is None or touch + 1 >= len(m5):
        return None  # never came back — discipline: no trade

    entry_idx = touch + 1
    buf = ZONE_BUFFER_ATR * float(sig.atr)
    inv = (z_lo - buf) if d == 1 else (z_hi + buf)

    # same exit machinery, run on the M5 tape with the LTF entry
    sig2 = copy.copy(sig)
    sig2.index = entry_idx
    sig2.invalidation = inv
    # M5 ATR for the stop buffer inside simulate_signal_v2
    h, l, c = high, low, m5["close"].to_numpy()
    tr = np.maximum(h - l, np.maximum(abs(h - np.roll(c, 1)),
                                      abs(l - np.roll(c, 1))))
    tr[0] = h[0] - l[0]
    # scripts9b: ATR known at entry only — iloc[-1] read
    # M5 bars up to 24h AFTER the entry (lookahead stop
    # buffer).  Bars through the touch bar are known.
    if touch < 13:
        return None  # <14 M5 bars: ATR undefined, not a trade
    sig2.atr = float(pd.Series(tr).rolling(14).mean().iloc[touch])
    if not math.isfinite(sig2.atr) or sig2.atr <= 0.24:
        return None
    return simulate_signal_v2(m5, sig2)


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)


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
    # stamp_extracted_arm names an extracted arm's
    # basis; never relabel old pickles.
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
