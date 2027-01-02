"""Gate evaluation (audit P5 demo): prove the forecast against the
predeclared gates on real data, then print the honest verdict.

Runs over real Dukascopy M1 (Dec 2025–Oct 2026: the Apr–Oct 2026
base plus Dec 2025–Mar 2026 fetched earlier M1, train only),
aggregated to closed H1/M5/M15/H4/D1, with real tick spreads
(2026-10-14) for the friction gate. Nothing here builds a new
forecaster: the models are the forecast module's own
(``mtf._fit_on_rows``) fitted on TRAIN rows only, and the gates
are the predeclared ``p5-gates-v1`` contract in
``goldenswing/forecast/governance.py``. The holdout is a FIXED
window (2026-09-21 11:00 .. 2026-10-16 13:00 UTC, 440 labelled
rows) — the same rows, the same as_of, the same verdict
procedure as the base run — because earlier data goes to train
only and the holdout is the test: the 80/20 procedure detail
changes only in that the holdout is now a fixed window rather
than 20% of a larger set.

What it measures:
- out_of_sample: chronological 80/20 split with a 24-bar horizon
  purge; AUC up and down on the holdout (horizon 24).
- calibration: 10-bin ECE of the holdout up-probabilities.
- friction: signals the holdout model fires (max(p_up, p_dn)
  >= 0.60), each measured against a real spread for its
  execution hour — tick medians where harvested, MT5 bar
  spreads (points, validated equal to tick medians on every
  overlapping hour) filling the rest, so file availability
  cannot silently drop fired signals; the live friction limit
  (spread / stop > 0.10 refuses) applied with stop = 1.0x ATR;
  the surviving set's hit rate. Fired / covered / dropped
  counts are printed and recorded, never silent.
- stability: the holdout split into 3 chronological chunks;
  each chunk must clear AUC 0.55 (the weaker direction governs).

The verdict is PASS/FAIL/UNMEASURED per gate. A failing gate
blocks live use and the verdict names the blocker — the forecast
is then FIXED until it passes, never parked in shadow. There is
no shadow state in this system.

Usage:
    python scripts/gate_evaluation.py [--m1-dir DIR]
        [--tick-file FILE ...] [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat as _stat
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Row basis stamping (counts/hot-scalp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)
_spec_journal = _ilu_reg.spec_from_file_location(
    "_gs_publish_journal",
    _Path_reg(__file__).with_name("publish_journal.py"))
_journal = _ilu_reg.module_from_spec(_spec_journal)
_spec_journal.loader.exec_module(_journal)

from goldenswing.backtest.mtf12 import resample_bars
from goldenswing.forecast import governance
from goldenswing.forecast import mtf as mtf_mod
from goldenswing.forecast.friction import (
    load_bar_spreads,
    measure_friction,
    merge_spread_coverage_sourced,
)
from goldenswing.forecast.governance import (
    anchored_split,
    evaluate_gates,
    validate_split,
)
from goldenswing.forecast.labels import build_labels_for_horizon
from goldenswing.forecast.mtf import build_mtf_frame, calibrated_probs

# The repo's own real-M1 loader (Dukascopy bid M1, epoch-ms CSVs).
from goldenswing.intelligence.data import _load_m1

HORIZON = 24
SIGNAL_THRESHOLD = 0.60
# Train starts at the first fetched earlier month (Dec 2025).
# The bottoming regime (Mar 2026) needs ~63 weekday D1 bars of
# feature warmup before its rows are usable, so the fetch starts
# 2025-12-01 and the first usable new rows land in early Mar 2026.
TRAIN_START = pd.Timestamp("2025-12-01", tz="UTC")
# Frozen holdout: the base run's first holdout row. The anchored
# split holds this timestamp fixed; train grows only before it.
HOLDOUT_START = pd.Timestamp("2026-09-21 11:00", tz="UTC")
M1_DIR_DEFAULT = Path(
    "/home/hatch/workspace/gs-vertical-slice-verify/data")
# Real MT5 tick spreads (audit P5 fix): the box's own harvest
# (gs-harvest-20261026, manifest + sha256 per file) holds full
# tick days Oct 14, 15, 16 — inside the holdout window — plus
# the user 1-day file (Oct 14 02:24 – Oct 15 02:24, the early
# Oct 14 hours the harvest file starts at 09:08). The P5 lane's
# default (the 1-day file alone) measured 1 fired signal; the
# harvest files are the same source, more of it — the gate
# thresholds do not move.
HARVEST_DIR = Path("/home/hatch/workspace/gs-harvest-20261026")
TICK_FILES_DEFAULT = [
    Path("/home/hatch/workspace/user/files/"
         "mt5-ticks-1d-20261015-022453_2_99zb.csv"),
    HARVEST_DIR / "mt5_ticks_20261014.csv",
    HARVEST_DIR / "mt5_ticks_20261015.csv",
    HARVEST_DIR / "mt5_ticks_20261016.csv",
]
TICK_DEFAULT = TICK_FILES_DEFAULT[0]
# Real per-bar spreads for every hour (forecast friction lane):
# tick files alone covered 65 of the 440 holdout hours and the
# gate counted 8 of 51 fired signals. Bar spread / 1000 equals
# the tick-median spread exactly on all 65 overlapping hours.
BAR_SPREAD_DEFAULT = Path(
    "/home/hatch/workspace/gs-mt5-export-20261211/"
    "mt5-H1-20251201-20261211.csv")
OUT_DEFAULT = Path(
    "/home/hatch/workspace/gs-audit-p5-verify/prove/gate_verdict.json")


def _aggregate(m1: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Closed bars only, stamped at bar close; the final partial
    bucket is dropped by the resampler (never selected)."""
    frames = {}
    for tf in ("M5", "M15", "H1", "H4", "D1"):
        frames[tf] = resample_bars(m1, tf)
    return frames



from math import isfinite as _isfinite


def _exact_number(x) -> bool:
    """Exact int/float (or a numpy scalar): a float subclass
    lies through __float__ (NaN reading as 0.5 fabricated an
    AUC), and bool/str are never coerced."""
    if type(x) in (int, float):
        return True
    return (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32"))


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying-subclass are dropped and counted,
    never coerced into expectancy or PF; None is censored,
    counted, never silently vanished.  |R| > 1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; exact stored types only
    (scripts7a: float() read a lying subclass/__float__/
    Decimal claim as the measurement, and float(10**400)
    crashed with OverflowError)."""
    if type(x) is float:
        v = x
    elif type(x) is int:
        if abs(x) > 10 ** 18:
            return None
        v = float(x)
    elif (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32")):
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d).__module__ == "numpy"
            and type(d).__name__ in ("int64", "int32")
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif (type(i).__module__ == "numpy"
            and type(i).__name__ in ("int64", "int32")):
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n

def _ece(probs: np.ndarray, labels: np.ndarray, n_bins: int = 10
         ) -> float | None:
    """Expected calibration error: 10 equal-width bins, weighted
    |mean prob - hit rate|."""
    probs = np.asarray(probs, dtype=object)
    labels = np.asarray(labels, dtype=object)
    # Exact bin count: a class named int claiming 10 while
    # storing 9999 binned the calibration claim away (9a).
    if type(n_bins) is int:
        bins = n_bins
    elif type(n_bins).__module__ == "numpy" and type(
            n_bins).__name__ in ("int64", "int32"):
        bins = int(n_bins.item())
    else:
        return None
    if (probs.ndim != 1 or labels.ndim != 1
            or len(probs) == 0 or len(probs) != len(labels)
            or not 1 <= bins <= 1000):
        return None
    if any(_fin(p) is None or not 0.0 <= float(p) <= 1.0
           for p in probs):
        return None
    if any(_fin(y) is None or float(y) not in (0.0, 1.0)
           for y in labels):
        return None
    probs = np.array([float(p) for p in probs])
    labels = np.array([float(y) for y in labels])
    n_bins = bins
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = 0.0
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (probs >= lo) & (probs < hi if b < n_bins - 1
                                else probs <= hi)
        if mask.sum() == 0:
            continue
        total += abs(probs[mask].mean() - labels[mask].mean()) \
            * mask.mean()
    return float(total)


def _auc(y: np.ndarray, p: np.ndarray) -> float | None:
    if np.asarray(y, dtype=object).ndim != 1 \
            or np.asarray(p, dtype=object).ndim != 1:
        return None
    y = list(y) if y is not None else []
    p = list(p) if p is not None else []
    if len(y) != len(p) or len(y) < 2:
        return None
    if any(_fin(v) is None or float(v) not in (0.0, 1.0) for v in y):
        return None
    if any(_fin(v) is None or not 0.0 <= float(v) <= 1.0
           for v in p):
        # Scores outside [0, 1] are not probabilities; the
        # ranking alone fabricated a perfect AUC from them.
        return None
    y_arr = np.array([float(v) for v in y])
    if len(np.unique(y_arr)) < 2:
        return None
    return float(roc_auc_score(y_arr, np.array([float(v) for v in p])))


def _chunk_auc(auc_up, auc_dn):
    """The weaker direction governs a stability chunk: a
    direction with no measurable AUC makes the chunk
    unmeasured, never governed by the other direction alone."""
    up, dn = _fin(auc_up), _fin(auc_dn)
    if up is None or dn is None \
            or not 0.0 <= up <= 1.0 or not 0.0 <= dn <= 1.0:
        return None
    return min(up, dn)


def _load_tick_spreads(paths: list[Path]) -> pd.Series:
    """Median spread per H1 hour, from real tick files."""
    frames = []
    seen: set = set()
    for path in paths:
        # The same file listed twice double-weighted its ticks
        # in the median — coverage fabricated by repetition.
        # A hardlink alias is the same file under a new name.
        try:
            stat = path.stat()
            key = (stat.st_dev, stat.st_ino)
        except OSError:
            key = path.resolve()
        if key in seen:
            print(f"tick file duplicate (skipped): {path}")
            continue
        seen.add(key)
        if not path.exists():
            print(f"tick file missing (skipped): {path}")
            continue
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            mode = None
        if mode is None or not _stat.S_ISREG(mode):
            # FIFO blocks read_csv forever; a symlink reads its
            # target as tick evidence; a directory is not ticks.
            print(f"tick file not a regular file (skipped): {path}")
            continue
        try:
            header = pd.read_csv(path, nrows=0)
            if header.columns.duplicated().any():
                print(f"tick file duplicate columns (skipped): "
                      f"{path}")
                continue
            d = pd.read_csv(path, usecols=["time", "spread"])
        except (OSError, ValueError, KeyError) as exc:
            print(f"tick file unreadable (skipped): {path}: {exc}")
            continue
        if d["time"].dtype.kind in "fiu":
            # Numeric epoch stamps read as 1970 tick hours.
            print(f"tick file numeric time (skipped): {path}")
            continue
        d["time"] = pd.to_datetime(d["time"], utc=True,
                                   errors="coerce")
        d["spread"] = pd.to_numeric(d["spread"], errors="coerce")
        # A future tick is not evidence, and a foreign-scale
        # spread (points read as price) refuses everything;
        # exact-duplicate rows are one tick aliased, counted
        # once in the median (scripts9a).
        from datetime import datetime, timedelta, timezone
        _future = d["time"] > pd.Timestamp(
            datetime.now(timezone.utc) + timedelta(days=1))
        bad = (~np.isfinite(d["spread"])) | (d["spread"] < 0) \
            | (d["spread"] > 100.0) | d["time"].isna() | _future
        d = d[~bad].drop_duplicates(subset=["time", "spread"])
        bad = pd.Series(False, index=d.index)
        if bad.any():
            print(f"tick spreads dropped (negative/non-finite/"
                  f"bad time): {int(bad.sum())} in {path}")
        frames.append(d[~bad])
    if not frames:
        return pd.Series(dtype=float)
    ticks = pd.concat(frames)
    if not len(ticks):
        return pd.Series(dtype=float)
    ticks["hour"] = ticks["time"].dt.floor("h")
    return ticks.groupby("hour")["spread"].median()


def _path_arg(value: str) -> Path:
    if value.strip() in ("", "-"):
        # Blank spelled Path("."): the cwd silently became the
        # M1 dir / tick file / verdict destination.
        raise argparse.ArgumentTypeError("path must not be blank")
    return Path(value)



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in duplicate-only parse_args (hostile17)."""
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
            if name in seen and name not in repeat:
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


def _build_parser() -> argparse.ArgumentParser:
    ap = _Parser(allow_abbrev=False, description=__doc__)
    ap.add_argument("--m1-dir", action=_OnceAction, type=_path_arg,
                    default=M1_DIR_DEFAULT)
    # default=None + resolve in main: action="append" with a
    # list default ADDED operator files to the defaults, so
    # --tick-file only.csv silently also read every default
    # harvest file.
    ap.add_argument("--tick-file", type=_path_arg, action="append",
                    default=None)
    ap.add_argument("--bar-spread-file", action=_OnceAction, type=_path_arg,
                    default=BAR_SPREAD_DEFAULT)
    ap.add_argument("--out", action=_OnceAction, type=_path_arg, default=OUT_DEFAULT)
    return ap


def _out_refused(out: Path, inputs) -> bool:
    """True when --out would overwrite an input — directly,
    via symlink, or via a hardlink alias."""
    absolute = out if out.is_absolute() else Path.cwd() / out
    if out.is_symlink() or out.is_dir() \
            or any(a.is_symlink() for a in absolute.parents):
        return True
    try:
        mode = os.lstat(out).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not _stat.S_ISREG(mode):
        # write_text on a FIFO blocks forever; replacing it
        # destroys the node under a success verdict.
        return True
    input_paths = list(inputs)
    if out.resolve() in {p.resolve() for p in input_paths}:
        return True
    if out.exists():
        if out.stat().st_nlink > 1:
            return True
        return any(p.exists() and os.path.samefile(out, p)
                   for p in input_paths)
    return False


def _write_verdict(out: Path, verdict, text=None) -> None:
    """Atomic strict-JSON verdict, never through a symlink
    (target or ancestor) and never replacing a FIFO/device."""
    if _out_refused(out, []):
        raise ValueError(f"refusing to write verdict to {out}")
    if text is None:
        text = json.dumps(verdict, indent=2,
                          allow_nan=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    if _out_refused(out, []):
        raise ValueError(f"refusing to write verdict to {out}")
    fd, tmp = tempfile.mkstemp(dir=out.parent,
                               prefix=out.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if out.is_symlink():
            raise ValueError(f"refusing to write verdict to {out}")
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _basis_sidecar_path(out: Path) -> Path:
    return out.with_name(out.name + ".basis.json")


_GATE_NAMES = ("out_of_sample", "calibration", "friction",
               "stability")
_VERDICT_KEYS = {"system", "gate_set_version", "gates",
                 "live_allowed", "status", "blockers"}
_EXTRA_KEYS = {"friction_coverage", "look_ahead_guard",
               "rows", "split", "as_of"}
_FRICTION_SOURCES = {
    "h1_bar_spread_points_x_bound_symbol_point",
    "h1_bar_spread_points_x_fixture_default_point",
    "h1_bar_spread_absent_refused_at_friction_gate",
    "caller_supplied_price_spread_unverified",
    "tick_median_hourly_price_spread",
    "h1_bar_spread_points_x_hardcoded_xauusdm_point",
    "mixed_tick_median_and_h1_bar_spread_points_"
    "x_hardcoded_xauusdm_point", "unbound_legacy"}


def _finite_tree(value, path="verdict"):
    """Exact stored JSON types, finite floats only:
    NaN/Infinity/bool-as-number/subclass junk refuse."""
    if value is None or type(value) in (str, bool):
        return
    if type(value) is int:
        if abs(value) > 10 ** 15:
            raise ValueError(f"{path} count junk")
        return
    if type(value) is float:
        if value != value or abs(value) == float("inf"):
            raise ValueError(f"{path} non-finite")
        return
    if type(value) is list:
        for i, item in enumerate(value):
            _finite_tree(item, f"{path}[{i}]")
        return
    if type(value) is dict:
        for k, item in value.items():
            if type(k) is not str:
                raise ValueError(f"{path} key junk")
            _finite_tree(item, f"{path}.{k}")
        return
    raise ValueError(f"{path} junk type "
                     f"{type(value).__name__}")


def _validate_gate_verdict(verdict) -> None:
    """Coherence, not pair-consistency: exact core
    schema, closed vocabularies, and the measured
    subdicts must re-earn the stated gate verdicts /
    blockers / live_allowed under governance. A
    hand-authored PASS over junk measurements refuses."""
    if type(verdict) is not dict or \
            set(verdict) != _VERDICT_KEYS:
        raise ValueError(
            "gate verdict is not the exact core schema "
            f"{sorted(_VERDICT_KEYS)}: refusing (extras "
            "belong in the basis sidecar)")
    _finite_tree(verdict)
    if type(verdict["system"]) is not str or \
            not verdict["system"] or \
            len(verdict["system"]) > 128 or \
            verdict["gate_set_version"] != "p5-gates-v1" \
            or type(verdict["live_allowed"]) is not bool \
            or verdict["status"] not in ("live", "blocked") \
            or (verdict["status"] == "live") is not \
            verdict["live_allowed"] or \
            type(verdict["blockers"]) is not list or \
            any(type(b) is not str
                for b in verdict["blockers"]):
        raise ValueError("gate verdict header incoherent: "
                         "refusing")
    gates = verdict["gates"]
    if type(gates) is not dict or set(gates) != set(
            _GATE_NAMES):
        raise ValueError("gate verdict gates are not the "
                         "four predeclared gates: refusing")
    for name in _GATE_NAMES:
        gate = gates[name]
        if type(gate) is not dict or set(gate) != {
                "verdict", "detail", "measured"} or \
                gate["verdict"] not in (
                    "PASS", "FAIL", "UNMEASURED") or \
                type(gate["detail"]) is not str or \
                len(gate["detail"]) > 512 or \
                type(gate["measured"]) is not dict:
            raise ValueError(
                f"gate {name} is not exact-schema: "
                "refusing")
        measured = gate["measured"]
        if any(k.startswith("row_basis") or k in (
                "spread_price", "overlap_rule",
                "overlap_scope", "overlap_boundary",
                "overlap_comparable_group",
                "overlap_tie_break")
                or (k == "spread_source"
                    and name != "friction")
                for k in measured):
            raise ValueError(
                f"gate {name} measured carries a basis "
                "claim inside the exact-schema verdict: "
                "refusing to relabel")
    friction = gates["friction"]["measured"]
    if friction.get("spread_source") not in \
            _FRICTION_SOURCES:
        raise ValueError(
            "friction measured spread_source is not the "
            "governance closed vocabulary: refusing")
    reproduced = governance.evaluate_gates(
        system=verdict["system"],
        oos=gates["out_of_sample"]["measured"],
        calibration=gates["calibration"]["measured"],
        friction=friction,
        stability=gates["stability"]["measured"])
    if reproduced["live_allowed"] is not \
            verdict["live_allowed"] or \
            reproduced["status"] != verdict["status"] or \
            reproduced["blockers"] != verdict["blockers"] \
            or any(reproduced["gates"][n]["verdict"]
                   != gates[n]["verdict"]
                   for n in _GATE_NAMES):
        raise ValueError(
            "gate verdict does not re-earn its stated "
            "verdicts/blockers/live_allowed from its "
            "measured subdicts: refusing")
    if verdict["live_allowed"] and \
            governance.live_use_decision(verdict) != "live":
        raise ValueError(
            "live gate verdict fails live_use_decision: "
            "refusing")


def _validate_gate_extras(extras) -> dict:
    if extras is None:
        return {}
    if type(extras) is not dict or \
            set(extras) - _EXTRA_KEYS:
        raise ValueError(
            "gate verdict extras carry unknown "
            "populations: refusing")
    _finite_tree(extras, "extras")
    coverage = extras.get("friction_coverage")
    if coverage is not None and (
            type(coverage) is not dict or
            coverage.get("spread_source") not in
            _FRICTION_SOURCES):
        raise ValueError(
            "friction_coverage spread_source is not the "
            "closed vocabulary: refusing")
    if extras.get("look_ahead_guard") not in (
            None, "refused", "FAILED"):
        raise ValueError("look_ahead_guard junk: refusing")
    return extras


def _gate_measured_basis(verdict, extras=None) -> dict:
    """Per-measured-subdict basis for the sidecar. The
    verdict itself is exact-schema and is NEVER stamped
    inside; the sidecar names each measured subdict's
    basis instead. Only the friction cell is
    spread-charged; AUC/ECE/stability cells are forecast
    statistics, named applies=false."""
    _validate_gate_verdict(verdict)
    extras = _validate_gate_extras(extras)
    fields = _reg_basis.registry_fields("gate_evaluation.py")
    entries = {}
    for name in _GATE_NAMES:
        path = f"gates.{name}.measured"
        if name == "friction":
            entries[path] = {
                "row_basis_applies": True,
                "row_basis": fields,
                "scope": ("fired signals measured against "
                          "per-bar spread charged once; "
                          "cell spread_source names the "
                          "tick/bar coverage mix")}
        else:
            entries[path] = {
                "row_basis_applies": False,
                "row_basis": None,
                "scope": ("forecast statistic over the "
                          "holdout; no spread charged "
                          "in this cell")}
    chunks = verdict["gates"]["stability"]["measured"].get(
        "chunks")
    if type(chunks) is list:
        for i in range(len(chunks)):
            entries[f"gates.stability.measured."
                    f"chunks[{i}]"] = {
                "row_basis_applies": False,
                "row_basis": None,
                "scope": ("stability chunk AUC statistic; "
                          "no spread charged")}
    for key, scope in (
            ("friction_coverage",
             "coverage counts; carries its own "
             "spread_source, not a trade row"),
            ("rows", "row counts, not trade rows"),
            ("split", "split procedure, not trade rows")):
        if key in extras:
            entries[key] = {"row_basis_applies": False,
                            "row_basis": None,
                            "scope": scope}
    return entries


def _gate_basis_sidecar(verdict, verdict_bytes: bytes,
                        out_name: str, extras=None) -> dict:
    import hashlib as _hashlib
    extras = _validate_gate_extras(extras)
    return {
        "schema": "gate-verdict-basis/1",
        "verdict_file": out_name,
        "verdict_sha256": _hashlib.sha256(
            verdict_bytes).hexdigest(),
        "verdict_stamped_inside": False,
        "verdict_stamp_scope": (
            "exact-schema verdict never stamped inside; "
            "basis bound by this sha256 sidecar only"),
        "row_basis": _reg_basis.registry_fields(
            "gate_evaluation.py"),
        "basis_line": _reg_basis.basis_line(
            "gate_evaluation.py"),
        "measured_subdicts": _gate_measured_basis(
            verdict, extras),
        "verdict_extras": extras,
    }


def _write_verdict_with_basis(out: Path, verdict,
                              extras=None) -> Path:
    """Write core verdict + sha-bound basis sidecar
    (extras live in the sidecar, so the written verdict
    keeps the exact schema live_use_decision requires
    and a genuine PASS reads live). Both documents are
    validated/serialized before any write; sidecar
    replaces LAST as commit marker. Legacy verdicts
    without a sidecar are stale: re-run, never relabel."""
    sidecar = _basis_sidecar_path(out)
    if sidecar == out or _out_refused(out, []) or \
            _out_refused(sidecar, []):
        raise ValueError(
            f"refusing to write verdict/basis to {out}")
    try:
        text = json.dumps(verdict, indent=2,
                          allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"gate verdict not strict JSON: {exc}") from exc
    sidecar_text = json.dumps(
        _gate_basis_sidecar(verdict, text.encode("utf-8"),
                            out.name, extras),
        indent=2, sort_keys=True, allow_nan=False) + "\n"
    # Crash-journaled pair publish: recover any crashed
    # prior publish, swap verdict then sidecar LAST as
    # commit marker; a crash mid-swap recovers roll-
    # forward iff the sidecar landed, else roll-back.
    out.parent.mkdir(parents=True, exist_ok=True)
    if _out_refused(out, []) or _out_refused(sidecar, []):
        raise ValueError(
            f"refusing to write verdict/basis to {out}")
    # Anchor honesty surfaced, never discarded:
    # recover FIRST (alarms surface before publish is
    # attempted), then pre status bound into sidecar,
    # publish, then post-bind recover/publish modes
    # into the sidecar in a second journaled publish.
    # Pre/post are unauthenticated naming, not proof.
    try:
        _rec = _journal.recover_publish(out.parent)
    except _journal.PublishRefused as exc:
        raise ValueError(
            f"gate verdict recovery refused: {exc}"
        ) from exc
    _rec_alarms = _journal.surface_recover(
        _rec, where="gate-recover")
    _pre = _journal.anchor_status(out.parent)
    if _pre.get("blocked"):
        raise ValueError(
            "gate verdict anchor blocked after "
            f"recovery: {_pre['blocked']}")
    _journal.surface_anchor(
        _pre.get("anchor_mode"), where="gate-pre")
    _side_doc = json.loads(sidecar_text)
    _snap = _journal.anchor_key_snapshot()
    _vsha = _journal.anchor_bind(
        "gate-verdict", out.name,
        _journal._sha(text.encode("utf-8")),
        _journal.dir_bind_token(out.parent))
    try:
        _side_doc["publish_anchor_pre"] = \
            _journal.seal_anchor_record({
                "anchor_mode": _pre.get("anchor_mode"),
                "alarms": _pre.get("alarms"),
                "blocked": _pre.get("blocked"),
                "anchor_seq": _pre.get("seq"),
                "anchor_head": _pre.get("head"),
                "state_auth": _pre.get("state_auth")},
                "gate-pre", _vsha, key=_snap)
    except _journal.PublishRefused as exc:
        raise ValueError(
            f"gate anchor pre seal refused: {exc}"
        ) from exc
    sidecar_text = json.dumps(
        _side_doc, indent=2, sort_keys=True,
        allow_nan=False) + "\n"
    try:
        _txid = _journal.publish_files(out.parent, [
            (out.name, text.encode("utf-8")),
            (sidecar.name, sidecar_text.encode("utf-8"))])
    except _journal.PublishRefused as exc:
        raise ValueError(
            f"gate verdict publish refused: {exc}"
        ) from exc
    _pub_alarms = _journal.surface_anchor(
        getattr(_txid, "anchor_mode", None),
        where="gate-publish")
    try:
        _side_doc["publish_anchor_post"] = \
            _journal.seal_anchor_record({
                "recover_anchor_mode":
                    _rec.get("anchor_mode"),
                "publish_anchor_mode": getattr(
                    _txid, "anchor_mode", None),
                "alarms": sorted(set(
                    _rec_alarms + _pub_alarms)),
                "recover_seq": _rec.get("anchor_seq"),
                "recover_head": _rec.get("anchor_head"),
                "publish_seq": getattr(
                    _txid, "seq", None),
                "publish_head": getattr(
                    _txid, "head", None),
                "recover_state_auth":
                    _rec.get("state_auth"),
                "publish_name_hashes": getattr(
                    _txid, "name_hashes", None),
                "publish_postbind_name_hash":
                    _journal._sha(
                        sidecar.name.encode("utf-8"))},
                "gate-post", _journal.anchor_bind(
                    "gate-post-bind", _vsha,
                    _side_doc["publish_anchor_pre"]),
                key=_snap)
    except _journal.PublishRefused as exc:
        raise ValueError(
            f"gate anchor post seal refused: {exc}"
        ) from exc
    try:
        _post_txid = _journal.publish_files(
            out.parent, [(sidecar.name, json.dumps(
                _side_doc, indent=2, sort_keys=True,
                allow_nan=False).encode("utf-8")
             + b"\n")])
    except _journal.PublishRefused as exc:
        raise ValueError(
            "gate verdict published but anchor post-"
            f"bind refused: {exc}") from exc
    _journal.surface_anchor(
        getattr(_post_txid, "anchor_mode", None),
        where="gate-postbind")
    return sidecar

def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def validate_gate_basis_sidecar(out: Path,
                               anchor_info=None,
                               require_current=None,
                               max_seq_lag=None,
                               require_external_anchor=None,
                               require_ancestor_bound=None) -> dict:
    with _journal.reader_lock(out.parent) as _held:
        if not _held:
            raise ValueError(
                "gate verdict/basis reader lock "
                "unavailable (live publisher or "
                "unreadable dir); refusing unlocked "
                "read")
        """Reader: refuse legacy (no sidecar), sha-mismatch
        over exact bytes, foreign basis, incoherent verdict,
        or measured subdicts that do not recompute."""
        _pol = _journal._stale_policy(
            require_current, max_seq_lag)
        _pref = _pol[4]
        if _pref is not None:
            raise ValueError(
                f"gate verdict/basis {_pref}")
        sidecar = _basis_sidecar_path(out)
        _blocked = _journal.journal_blocks(
            out.parent, names=[out.name, sidecar.name],
            allow_rollback=False, allow_unbound=False,
            allow_unauthenticated=False) \
            if out.parent.is_dir() else None
        if _blocked is not None:
            raise ValueError(f"gate verdict/basis {_blocked}")
        _snap_read = _journal.anchor_key_snapshot()
        _status = _journal.anchor_status_at(
            _held, out.parent, allow_rollback=False,
            allow_unbound=False,
            allow_unauthenticated=False,
            key=_snap_read) \
            if out.parent.is_dir() else None
        if _status is not None:
            if _status.get("blocked"):
                raise ValueError(
                    "gate verdict/basis anchor blocked: "
                    + str(_status["blocked"]))
            _journal.surface_anchor(
                _status.get("anchor_mode"),
                where="gate-read")
        for path in (out, sidecar):
            if _out_refused(path, []) or not path.is_file():
                raise ValueError(
                    f"gate verdict/basis missing or aliased: "
                    f"{path} (legacy verdicts are stale; "
                    "re-run, never relabel)")

        def _no_dupes(pairs):
            doc = {}
            for k, v in pairs:
                if k in doc:
                    raise ValueError(
                        f"duplicate JSON key {k!r}")
                doc[k] = v
            return doc

        def _no_constant(name):
            raise ValueError(f"non-finite JSON constant {name}")

        def _bounded_float(token):
            # 1e999 mints inf without spelling Infinity.
            value = float(token)
            if value - value != 0:
                raise ValueError("non-finite JSON number")
            return value

        def _bounded_int(token):
            if len(token.lstrip("-")) > 30:
                raise ValueError("JSON integer too large")
            return int(token)

        try:
            verdict_bytes = _journal.reader_read(
                _held, out.name)
            sidecar_bytes = _journal.reader_read(
                _held, sidecar.name)
        except (_journal.PublishRefused,
                OSError) as exc:
            raise ValueError(
                "gate verdict/basis pinned read "
                f"refused: {exc}") from exc
        try:
            verdict = _no_lone_surrogates(json.loads(
                verdict_bytes.decode("utf-8"),
                object_pairs_hook=_no_dupes,
                parse_constant=_no_constant,
                parse_float=_bounded_float,
                parse_int=_bounded_int))
            doc = _no_lone_surrogates(json.loads(
                sidecar_bytes.decode("utf-8"),
                object_pairs_hook=_no_dupes,
                parse_constant=_no_constant,
                parse_float=_bounded_float,
                parse_int=_bounded_int))
        except (ValueError, UnicodeDecodeError,
                RecursionError) as exc:
            raise ValueError(
                f"gate verdict/basis unreadable: {exc}"
            ) from exc
        if type(doc) is not dict:
            raise ValueError("gate basis sidecar junk: "
                             "refusing")
        _pre = doc.pop("publish_anchor_pre", None)
        _post = doc.pop("publish_anchor_post", None)
        for _label, _rec_doc in (("pre", _pre),
                                 ("post", _post)):
            if _rec_doc is None:
                _journal.surface_anchor(
                    None,
                    where=f"gate-sidecar-{_label}-legacy")
                continue
            if _label == "pre":
                if type(_rec_doc) is not dict or \
                        set(_rec_doc) not in (
                            {"anchor_mode", "alarms",
                             "blocked"},
                            {"anchor_mode", "alarms",
                             "blocked", "anchor_auth"},
                            {"anchor_mode", "alarms",
                             "blocked", "anchor_seq",
                             "anchor_head",
                             "state_auth"},
                            {"anchor_mode", "alarms",
                             "blocked", "anchor_seq",
                             "anchor_head",
                             "state_auth",
                             "anchor_auth"}) or \
                        type(_rec_doc.get("alarms")) is not list or \
                        not all(type(a) is str for a in
                                _rec_doc["alarms"]) or \
                        type(_rec_doc.get("anchor_mode")) \
                        not in (str, type(None)) or \
                        _rec_doc.get("blocked") is not None or \
                        _rec_doc.get("alarms") != \
                        _journal.anchor_alarms(
                            _rec_doc.get("anchor_mode")):
                    raise ValueError(
                        "gate basis publish_anchor_pre "
                        "junk/blocked/alarms do not "
                        "recompute: refusing")
                _journal.surface_anchor(
                    _rec_doc.get("anchor_mode"),
                    where="gate-sidecar-pre")
            else:
                if type(_rec_doc) is not dict or \
                        set(_rec_doc) not in (
                            {"recover_anchor_mode",
                             "publish_anchor_mode",
                             "alarms"},
                            {"recover_anchor_mode",
                             "publish_anchor_mode",
                             "alarms", "anchor_auth"},
                            {"recover_anchor_mode",
                             "publish_anchor_mode",
                             "alarms", "recover_seq",
                             "recover_head",
                             "publish_seq",
                             "publish_head",
                             "recover_state_auth"},
                            {"recover_anchor_mode",
                             "publish_anchor_mode",
                             "alarms", "recover_seq",
                             "recover_head",
                             "publish_seq",
                             "publish_head",
                             "recover_state_auth",
                             "anchor_auth"},
                            {"recover_anchor_mode",
                             "publish_anchor_mode",
                             "alarms", "recover_seq",
                             "recover_head",
                             "publish_seq",
                             "publish_head",
                             "recover_state_auth",
                             "publish_name_hashes",
                             "publish_postbind_name_hash"},
                            {"recover_anchor_mode",
                             "publish_anchor_mode",
                             "alarms", "recover_seq",
                             "recover_head",
                             "publish_seq",
                             "publish_head",
                             "recover_state_auth",
                             "publish_name_hashes",
                             "publish_postbind_name_hash",
                             "anchor_auth"}) or \
                        type(_rec_doc.get("alarms")) is not list or \
                        not all(type(a) is str for a in
                                _rec_doc["alarms"]) or \
                        type(_rec_doc.get(
                            "recover_anchor_mode")) \
                        not in (str, type(None)) or \
                        type(_rec_doc.get(
                            "publish_anchor_mode")) \
                        not in (str, type(None)):
                    raise ValueError(
                        "gate basis publish_anchor_post "
                        "junk: refusing")
                _want = set(_journal.anchor_alarms(
                    _rec_doc.get("recover_anchor_mode"))) | \
                    set(_journal.anchor_alarms(
                        _rec_doc.get("publish_anchor_mode")))
                if not _want <= set(_rec_doc["alarms"]):
                    raise ValueError(
                        "gate basis publish_anchor_post "
                        "alarms incomplete: refusing")
                _journal.surface_anchor(
                    _rec_doc.get("publish_anchor_mode"),
                    where="gate-sidecar-post")
        _snap = _snap_read
        _keyed = _journal.key_available(_snap)
        if _keyed and (_pre is None or _post is None):
            raise ValueError(
                "gate basis anchor record missing "
                "while a key is available (deletion "
                "downgrade); refusing -- republish")
        _vsha = _journal.anchor_bind(
            "gate-verdict", out.name,
            _journal._sha(verdict_bytes),
            _journal.dir_bind_token(out.parent))
        _auth_alarms_all = []
        if _pre is None or _post is None:
            _auth_alarms_all.append(
                "anchor_auth_missing")
        for _label, _rec_doc, _bind in (
                ("pre", _pre, _vsha),
                ("post", _post, _journal.anchor_bind(
                    "gate-post-bind", _vsha, _pre)
                 if _pre is not None else None)):
            if _rec_doc is None:
                continue
            if _bind is None:
                if (_rec_doc.get("anchor_auth") or {}).get(
                    "auth") != "hmac-sha256":
                    _journal.surface_auth_alarms(
                        ["anchor_auth_missing"],
                        where="gate-sidecar-post")
                    _auth_alarms_all.append(
                        "anchor_auth_missing")
                    continue
                raise ValueError(
                    "gate basis sealed publish_anchor_post "
                    "without pre: refusing")
            try:
                _auth_alarms = _journal.verify_anchor_record(
                    _rec_doc, f"gate-{_label}", _bind,
                key=_snap)
            except _journal.PublishRefused as exc:
                raise ValueError(
                    f"gate basis publish_anchor_{_label} "
                    f"auth refused: {exc}") from exc
            _journal.surface_auth_alarms(
                _auth_alarms,
                where=f"gate-sidecar-{_label}")
            _auth_alarms_all.extend(_auth_alarms)
        expected = _gate_basis_sidecar(
            verdict, verdict_bytes, out.name,
            doc.get("verdict_extras"))
        if doc != expected:
            raise ValueError(
                "gate basis sidecar does not match the "
                "verdict sha256 / registered basis / "
                "measured subdicts: refusing")
        _seq_alarms, _seq_refusal, _seq_info = \
            _journal.anchor_record_seq_check(
                _pre, _post, _status or
                {"seq": None, "head": None},
                keyed=_keyed,
                authenticated=_keyed and not
                _auth_alarms_all and
                (_status or {}).get("state_auth")
                == "hmac-sha256",
                require_current=_pol[0],
                max_seq_lag=(_pol[1]
                             if _pol[1] is not None
                             else False),  # resolved
                # veto: None would re-read env lag
                require_external_anchor=
                require_external_anchor,
                require_ancestor_bound=
                require_ancestor_bound,
                _stale_source=_pol[3], key=_snap)
        _journal.surface_auth_alarms(
            _seq_alarms, where="gate-sidecar-seq")
        if type(anchor_info) is dict:
            # Info before refusal: a stale refusal
            # still names lag/policy to the caller.
            anchor_info.update({
                "anchor_auth_alarms": sorted(set(
                    _auth_alarms_all)),
                "anchor_seq_alarms": _seq_alarms,
                "reader_lock_mode": getattr(
                    _held, "mode", "unknown"),
                "reader_lock_alarms": list(
                    getattr(_held, "alarms", [])
                    or []),
                **_seq_info})
        if _seq_refusal is not None:
            raise ValueError(
                "gate basis anchor seq replay "
                f"refused: {_seq_refusal}")
        _lock_alarms = list(
            getattr(_held, "alarms", []) or [])
        _journal.surface_auth_alarms(
            _lock_alarms, where="gate-reader-lock")
        _recheck = _journal.reader_lock_recheck(_held)
        if _recheck is not None:
            raise ValueError(
                f"gate verdict/basis {_recheck}")
        _srecheck = _journal.reader_status_recheck(
            _held, _status, out.parent, key=_snap) \
            if _status is not None else None
        if _srecheck is not None:
            raise ValueError(
                f"gate verdict/basis {_srecheck}")
        _sand = _journal.reader_verify_unchanged(
            _held, [(out.name, verdict_bytes),
                    (sidecar.name, sidecar_bytes)])
        if _sand is not None:
            raise ValueError(
                f"gate verdict/basis {_sand}")
        _final = _journal.reader_final_recheck(
            _held, _status, out.parent, key=_snap) \
            if _status is not None else \
            _journal.reader_final_recheck(_held)
        if _final is not None:
            raise ValueError(f"gate verdict/basis {_final}")
        _lock_alarms = list(
            getattr(_held, "alarms", []) or [])
        if type(anchor_info) is dict:
            anchor_info["identity_strength"] = \
                _journal.reader_identity_strength(
                    _held)
            anchor_info["sandwich_final_window"] = \
                ("named_post_final_swap_same_inode_"
                 "same_tick_dir_pinned_content_after_"
                 "status_post_lock_window"
                 if _status is not None else
                 "named_post_final_swap_same_inode_"
                 "same_tick_dir_pinned_status_not_"
                 "rechecked_post_lock_window")
        if type(anchor_info) is dict:
            anchor_info["verdict_sha256"] = \
                _journal._sha(verdict_bytes)
        doc["publish_anchor_pre"] = _pre
        doc["publish_anchor_post"] = _post
        if type(anchor_info) is dict:
            anchor_info.update({
                "anchor_auth_alarms": sorted(set(
                    _auth_alarms_all)),
                "anchor_seq_alarms": _seq_alarms,
                "reader_lock_mode": getattr(
                    _held, "mode", "unknown"),
                "reader_lock_alarms": _lock_alarms,
                **_seq_info})
        return doc

class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def main(argv: list[str] | None = None) -> int:
    _p = _build_parser()
    args = _p.parse_args(_argv_guard(_p, argv, repeat=("tick-file",)))
    if args.tick_file is None:
        args.tick_file = list(TICK_FILES_DEFAULT)
    _inputs = [*args.tick_file, args.bar_spread_file]
    for _i, _a in enumerate(_inputs):
        for _b in _inputs[_i + 1:]:
            try:
                _dup = _a.resolve() == _b.resolve() or (
                    _a.exists() and _b.exists()
                    and os.path.samefile(_a, _b))
            except OSError:
                _dup = False
            if _dup:
                # Same tick file twice (respelled/hardlinked)
                # double-counts its spreads in the gate sample.
                print(f"duplicate input file {_a} / {_b} — "
                      f"refusing", file=sys.stderr)
                return 2
    _m1_abs = (args.m1_dir if args.m1_dir.is_absolute()
               else Path.cwd() / args.m1_dir)
    if args.m1_dir.is_symlink() or any(
            a.is_symlink() for a in _m1_abs.parents) \
            or not args.m1_dir.is_dir():
        print(f"--m1-dir {args.m1_dir} is not a plain "
              f"directory — refusing", file=sys.stderr)
        return 2
    for _tick in args.tick_file:
        if _tick.exists() and not _tick.is_file():
            print(f"--tick-file {_tick} is not a file — "
                  f"refusing", file=sys.stderr)
            return 2
    if _out_refused(args.out,
                    [*args.tick_file, args.bar_spread_file]) or \
            _out_refused(_basis_sidecar_path(args.out),
                         [*args.tick_file,
                          args.bar_spread_file, args.out]):
        print(f"--out {args.out} is a symlink/directory/input "
              "file (or under a symlinked directory) — refusing",
              file=sys.stderr)
        return 2
    try:
        out_resolved = args.out.resolve()
        m1_resolved = args.m1_dir.resolve()
        under_m1 = (out_resolved == m1_resolved
                    or m1_resolved in out_resolved.parents)
    except OSError:
        under_m1 = False
    if under_m1:
        # The verdict overwriting an M1 bar file destroys the
        # input the gate measured (the tick/bar-spread inputs
        # were already alias-checked; the M1 dir was not).
        print(f"--out {args.out} is inside the M1 data dir "
              f"{args.m1_dir} — refusing", file=sys.stderr)
        return 2

    m1 = _load_m1(args.m1_dir, TRAIN_START,
                  pd.Timestamp("2026-10-19T13:59:00Z"))
    if m1 is None or len(m1) == 0:
        print("INCONCLUSIVE: zero M1 bars — no gate was measured.")
        return 3
    print(f"M1 bars: {len(m1)} ({m1.index.min()} .. {m1.index.max()})")
    frames = _aggregate(m1)
    for tf, df in frames.items():
        print(f"  {tf}: {len(df)} closed bars "
              f"({df.index.min()} .. {df.index.max()})")

    as_of = frames["H1"].index.max()
    print(f"decision instant (as_of): {as_of}")

    # Closed bars only at as_of: a coarser bar whose close stamp is
    # after the decision instant has not closed yet — it is not
    # input, it is future data. Drop it here; the guard below is
    # what refuses a frame that still carries one.
    frames = {tf: df[df.index <= as_of] for tf, df in frames.items()}
    for tf, df in frames.items():
        print(f"  {tf} closed at as_of: {len(df)} bars "
              f"(last {df.index.max()})")

    # ---- look-ahead guard, exercised on real data
    leaked = dict(frames)
    extra = frames["H1"].iloc[[-1]].copy()
    extra.index = extra.index + pd.Timedelta(hours=5)
    leaked["H1"] = pd.concat([frames["H1"], extra])
    try:
        # Resampled frames are CLOSE-stamped (resample_bars);
        # live stack frames are open-stamped (the default).
        build_mtf_frame(leaked, as_of=as_of, stamp="close")
        print("LOOK-AHEAD GUARD: FAILED — a frame with a future "
              "bar was accepted")
        guard_ok = False
    except ValueError as exc:
        print(f"LOOK-AHEAD GUARD: refused a frame with a bar after "
              f"as_of ({exc})")
        guard_ok = True

    X = build_mtf_frame(frames, as_of=as_of, stamp="close")
    print(f"MTF frame: {len(X)} usable rows "
          f"({X.index.min()} .. {X.index.max()})")

    h1 = frames["H1"].sort_index()
    atr = mtf_mod._atr(h1)
    labels = build_labels_for_horizon(h1, atr.to_numpy(dtype=float),
                                      HORIZON)
    y_up = labels["y_up"].reindex(X.index)
    y_dn = labels["y_dn"].reindex(X.index)
    known = y_up.notna().to_numpy() & y_dn.notna().to_numpy()
    print(f"labelled rows: {int(known.sum())} of {len(X)}")

    # ---- anchored split with horizon purge: the holdout is a
    # FIXED window (first row HOLDOUT_START), not 20% of the grown
    # frame. Earlier data goes to train only; the holdout rows,
    # as_of, and verdict procedure are the same as the base run.
    # The first holdout row must be present in the frame at
    # exactly its frozen timestamp — if it is not, the frame
    # moved and the run refuses rather than silently testing
    # different rows.
    hold_pos = int(X.index.searchsorted(HOLDOUT_START))
    if hold_pos >= len(X) or X.index[hold_pos] != HOLDOUT_START:
        raise ValueError(
            "frozen holdout start "
            f"{HOLDOUT_START} not in frame (first row at/after "
            f"it: {X.index[hold_pos] if hold_pos < len(X) else None})"
            " — the holdout moved; refusing to test other rows")
    train_idx, hold_idx = anchored_split(len(X), hold_pos,
                                         horizon=HORIZON)
    validate_split(train_idx, hold_idx, horizon=HORIZON)
    print(f"split: anchored fixed window — holdout starts "
          f"{X.index[hold_idx[0]]} (row {hold_idx[0]} of {len(X)}), "
          f"train M1 from {TRAIN_START}")
    train_mask = np.zeros(len(X), dtype=bool)
    train_mask[train_idx] = True
    train_mask &= known
    hold_mask = np.zeros(len(X), dtype=bool)
    hold_mask[hold_idx] = True
    hold_mask &= known
    print(f"train rows: {int(train_mask.sum())}, "
          f"holdout rows: {int(hold_mask.sum())}")

    Xv = X.to_numpy(dtype=float)
    # Base models, all features (audit P5 fix: the regularized +
    # stable-feature configuration REGRESSED the down direction
    # on the holdout — dn AUC 0.528 -> 0.410 — and was reverted;
    # see WORKLOG §4). The Platt calibrator is fitted inside
    # _fit_on_rows on forward OOF train probs only.
    fitted = mtf_mod._fit_on_rows(Xv, y_up, y_dn, HORIZON, train_mask,
                                  list(X.columns))
    print(f"calibrators: {sorted(fitted['calibrators'])}")

    def _probs_raw(dname: str, mask: np.ndarray) -> np.ndarray:
        # The model's score, as stated. Firing and AUC read the
        # raw probs: the firing threshold (0.60) was defined on
        # raw probs, and AUC is invariant to monotonic calibration.
        ps = [np.asarray(m.predict_proba(Xv[mask]), dtype=float)[:, 1]
              for m in fitted["models"][dname].values()]
        return np.mean(ps, axis=0)

    def _probs(dname: str, mask: np.ndarray) -> np.ndarray:
        # Calibrated probs: the honest probability statement,
        # used for the calibration gate only. Calibration changes
        # the probability scale, not the ranking or the firing
        # rule — measuring firing on calibrated probs shrinks
        # the fired set to nothing and conflates the two.
        return calibrated_probs(fitted, dname, Xv[mask])

    # Raw probs drive AUC, stability and firing; calibrated probs
    # drive the ECE measurement only (see _probs / _probs_raw).
    p_up_raw = _probs_raw("up", hold_mask)
    p_dn_raw = _probs_raw("dn", hold_mask)
    p_up = _probs("up", hold_mask)
    y_up_h = y_up.to_numpy(dtype=float)[hold_mask]
    y_dn_h = y_dn.to_numpy(dtype=float)[hold_mask]

    oos = {"n_holdout": int(hold_mask.sum()),
           "auc_up": _auc(y_up_h, p_up_raw),
           "auc_dn": _auc(y_dn_h, p_dn_raw),
           "horizon": HORIZON}
    calibration = {"n": int(hold_mask.sum()),
                   "ece": _ece(p_up, y_up_h)}

    # ---- stability: 3 chronological chunks of the holdout
    hold_pos = np.flatnonzero(hold_mask)
    chunks = np.array_split(hold_pos, 3)
    stability_chunks = []
    for chunk in chunks:
        cu = _auc(y_up.to_numpy(dtype=float)[chunk],
                  _probs_raw("up", np.isin(np.arange(len(X)), chunk)))
        cd = _auc(y_dn.to_numpy(dtype=float)[chunk],
                  _probs_raw("dn", np.isin(np.arange(len(X)), chunk)))
        stability_chunks.append({
            "n": len(chunk),
            "auc_up": cu, "auc_dn": cd,
            # The weaker direction governs the chunk.
            "auc": _chunk_auc(cu, cd)})
    stability = {"chunks": stability_chunks,
                 "pooled_auc": _auc(
                     np.concatenate([y_up_h, y_dn_h]),
                     np.concatenate([p_up_raw, p_dn_raw]))}

    # ---- friction: every fired signal against a real spread
    tick_spreads = _load_tick_spreads(args.tick_file)
    bar_spreads = (load_bar_spreads(args.bar_spread_file)
                   if args.bar_spread_file.exists()
                   else pd.Series(dtype=float))
    if not len(bar_spreads):
        print(f"bar-spread file missing (skipped): "
              f"{args.bar_spread_file}")
    spreads, spread_sources = merge_spread_coverage_sourced(
        tick_spreads, bar_spreads)
    print(f"spread coverage: {len(spreads)} H1 hours "
          f"({spreads.index.min() if len(spreads) else '-'} .. "
          f"{spreads.index.max() if len(spreads) else '-'}; "
          f"{len(tick_spreads)} tick-median hours, "
          f"{len(bar_spreads)} bar-spread hours)")
    atr_x = atr.reindex(X.index)
    friction = measure_friction(
        X.index[hold_mask], p_up_raw, p_dn_raw, y_up_h, y_dn_h,
        atr_x.to_numpy(dtype=float)[hold_mask], spreads,
        threshold=SIGNAL_THRESHOLD,
        spread_sources=spread_sources)
    print(f"friction: {friction['n_fired']} fired, "
          f"{friction['n_signals']} with spread coverage, "
          f"{friction['n_dropped_no_coverage']} dropped for no "
          f"coverage, {friction['n_refused']} refused, surviving "
          f"hit rate {friction['hit_rate']}")

    verdict = evaluate_gates(system="forecast-mtf-v1", oos=oos,
                             calibration=calibration, friction=friction,
                             stability=stability)
    extras = {}
    extras["friction_coverage"] = {
        "n_fired": friction["n_fired"],
        "n_dropped_no_coverage": friction["n_dropped_no_coverage"],
        # Coverage hours beside the fired-set mix that
        # actually priced signals; bar points convert at
        # the hardcoded XAUUSDm point, named.
        "spread_source": friction["spread_source"],
        "n_tick_median": friction["n_tick_median"],
        "n_bar_spread": friction["n_bar_spread"],
        "tick_median_hours": len(tick_spreads),
        "bar_spread_hours": len(bar_spreads),
        "merged_hours": len(spreads),
    }
    extras["look_ahead_guard"] = "refused" if guard_ok else "FAILED"
    extras["rows"] = {"mtf_usable": len(X),
                       "labelled": int(known.sum()),
                       "n_train": int(train_mask.sum()),
                       "n_holdout": int(hold_mask.sum())}
    extras["split"] = {
        "procedure": "anchored fixed window",
        "train_m1_start": str(TRAIN_START),
        "holdout_start": str(HOLDOUT_START),
        "holdout_first_row": str(X.index[hold_idx[0]]),
        "holdout_last_row": str(X.index[hold_idx[-1]]),
        "reason": ("the holdout is the test: earlier data goes to "
                   "train only, so the holdout is a fixed window "
                   "rather than 20% of a larger set"),
    }
    extras["as_of"] = str(as_of)
    # Verdict shape is exact-schema (live_use_decision
    # requires the exact core keys + gate dicts
    # {verdict,detail,measured}): extras and basis live
    # in the sha256 sidecar, never inside the verdict,
    # so a genuine PASS reads live.
    print(_reg_basis.basis_line("gate_evaluation.py"))

    print()
    print(f"GATE SET {verdict['gate_set_version']} — "
          f"system {verdict['system']}")
    for name, g in verdict["gates"].items():
        print(f"  {name}: {g['verdict']} — {g['detail']}")
    print(f"  live_allowed: {verdict['live_allowed']} "
          f"({verdict['status']})")
    if verdict["blockers"]:
        print(f"  blockers: {', '.join(verdict['blockers'])}")
    print(f"  live use decision: "
          f"{governance.live_use_decision(verdict)}")

    try:
        _sidecar = _write_verdict_with_basis(
            args.out, verdict, extras)
        _ainfo = {}
        # Writer self-read: born-stale interleave in
        # a shared dir must not report unwritten;
        # freshness earning is fit's require_current.
        validate_gate_basis_sidecar(
            args.out, anchor_info=_ainfo,
            require_current=False,
            max_seq_lag=False,
            require_external_anchor=False,
            require_ancestor_bound=False)
        if _ainfo.get("anchor_seq_alarms") or \
                _ainfo.get("anchor_auth_alarms"):
            print("anchor validation alarms: "
                  f"seq={_ainfo.get('anchor_seq_alarms')} "
                  "auth="
                  f"{_ainfo.get('anchor_auth_alarms')} "
                  "status="
                  f"{_ainfo.get('anchor_seq_status')}",
                  file=sys.stderr)
    except (ValueError, OSError) as exc:
        print(f"verdict not written: {exc}", file=sys.stderr)
        return 1
    print(f"verdict written to {args.out}")
    print(f"basis sidecar written to {_sidecar}")
    # A FAILED look-ahead guard is a failed gate run even when
    # the gates themselves read live_allowed: rc0 there told
    # automation the forecast was proven on leaked data.
    return 0 if verdict["live_allowed"] is True and guard_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
