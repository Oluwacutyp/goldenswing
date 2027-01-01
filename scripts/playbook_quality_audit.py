"""Rescued-population expectancy for the funnel seam lane.

On the real MT5 export (ob_definitions.load, $0.24 spread in the
candidate outcomes' cost model), for the playbooks the seam
replay saw refused at the desk / r_floor, measure candidate
expectancy (r_net, halves) split by:
- all gate-passing candidates (context+score+geometry+friction,
  the strictness funnel definition);
- first-target R < 1.50 (the r_floor-refused shape) vs >= 1.50,
  net of half-spread on entry and target distance.

Usage: python scripts/playbook_quality_audit.py [--out PATH]
"""
from __future__ import annotations

import argparse
import inspect
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            parser.error("argv must be plain strings")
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
                parser.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens



def _out_refusal(path):
    """Symlink/ancestor/non-regular/hardlink report destinations
    refuse: write_text truncates through every one of them."""
    path = Path(path)
    if not str(path).strip() or str(path).strip() == "-":
        return "refusing blank/dash report path"
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(a.is_symlink() for a in absolute.parents):
        return f"refusing symlinked ancestor for report path {path}"
    if path.is_symlink():
        return f"refusing symlinked report path {path}"
    if path.exists():
        if not path.is_file():
            return f"refusing non-regular report path {path}"
        try:
            if path.stat().st_nlink > 1:
                return f"refusing hardlinked report path {path}"
        except OSError:
            return f"refusing unstatable report path {path}"
    return None


SPREAD = 0.24
NAMES = None


def _indexed(df):
    return df.set_index(pd.DatetimeIndex(df["time"]))



from math import isfinite as _isfinite


def _exact_float(x):
    """Stored float or None: exact int/float, or a real numpy
    scalar read via .item().  A class NAMED float/float64 whose
    __float__ claims a value it does not store passed the old
    type-name check and booked its claim (scripts9a)."""
    if type(x) in (int, float):
        try:
            return float(x)
        except OverflowError:
            return None
    if type(x).__module__ == "numpy" and type(x).__name__ in (
            "float64", "float32", "int64", "int32"):
        return float(x.item())
    return None


def _exact_int(x):
    if type(x) is int:
        return x
    if type(x).__module__ == "numpy" and type(x).__name__ in (
            "int64", "int32"):
        return int(x.item())
    return None

def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf are dropped and counted, never coerced into
    expectancy or PF; None (invalid/timeout simulate) is censored,
    counted, never silently vanished from the denominator story.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        # Exact plain numbers, |R| capped: a lying float subclass
        # minted via __float__, Decimal/str coerced, 1e308s
        # overflowed exp/total to inf in the JSON.
        v = _exact_float(r)
        if v is None:
            nonfinite += 1
            continue
        if not _isfinite(v) or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite plain float or None; bool/str/lying subclass and
    absurd magnitudes never coerced into geometry."""
    v = _exact_float(x)
    if v is None:
        return None
    return v if _isfinite(v) and abs(v) <= 1e12 else None


def _dir_ok(d):
    v = _exact_int(d)
    return v is not None and v in (1, -1)


def _idx_ok(i, n):
    v = _exact_int(i)
    return v is not None and type(n) is int and 0 <= v < n


# Row basis stamping (unstamped-replay audit).
import importlib.util as _ilu_basis
from pathlib import Path as _Path_basis
_spec_basis = _ilu_basis.spec_from_file_location(
    "_gs_spread_naming_basis",
    _Path_basis(__file__).with_name("spread_naming.py"))
_sn_basis = _ilu_basis.module_from_spec(_spec_basis)
_spec_basis.loader.exec_module(_sn_basis)
_PRODUCER = "producer_candidate_charge_not_proven_in_row"


def _summ(rs):
    return _sn_basis.basis_named_row(
        _summ_raw(rs), _PRODUCER,
        overlap=("producer_spacing_inherited_v1",
                 "per_playbook"))


def _summ_raw(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        # Same shape as the populated summary, stats None:
        # the |R| cap in _finite_rs drops overflow-scale Rs
        # (1e308) before _stat ever sees them, and a
        # zero-candidate playbook row missing exp_r/total_r
        # crashed any consumer indexing them.  Undefined is
        # None, never a missing key and never inf in JSON.
        return {"n": 0, "nonfinite": _nf, "censored": _cen,
                "exp_r": None, "total_r": None,
                "h1_exp": None, "h2_exp": None,
                "win_rate": None}
    h = len(rs) // 2

    def _stat(values, fn, digits):
        if not values:
            return None
        with np.errstate(over="ignore", invalid="ignore"):
            v = float(fn(values))
        # Overflowed means/sums are undefined, never inf in JSON.
        return round(v, digits) if math.isfinite(v) else None

    return {"n": len(rs), "nonfinite": _nf, "censored": _cen,
            "exp_r": _stat(rs, np.mean, 4),
            "total_r": _stat(rs, np.sum, 2),
            "h1_exp": _stat(rs[:h], np.mean, 4) if h else None,
            "h2_exp": _stat(rs[h:], np.mean, 4),
            "win_rate": round(float(np.mean(
                [r > 0 for r in rs])), 3)}



def _net_r_bucket(entry, direction, target, risk):
    """'low_r'/'high_r' by first-target net R, or None when the
    geometry is degenerate (NaN target must not read high_r)."""
    if (_fin(entry) is None or _fin(target) is None
            or _fin(risk) is None or not float(risk) > 0
            or not _dir_ok(direction)):
        return None
    net_r = ((float(target) - float(entry)) * int(direction)
             - SPREAD / 2.0) / (float(risk) + SPREAD / 2.0)
    if _fin(net_r) is None:
        return None
    return "low_r" if net_r < 1.50 else "high_r"

def _write_out(path, payload) -> None:
    """Strict JSON, atomically, never through a symlink
    (target or any ancestor)."""
    path = Path(path)
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"refusing to write through symlink: {path}")
    if path.exists() and not path.is_file():
        # FIFO/device: replace would swap the node, a reader
        # waiting on it would hang or eat the report.
        raise ValueError(f"refusing non-regular output: {path}")
    text = json.dumps(payload, indent=2, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(dir=path.parent,
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {path}")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _one_line(value) -> str:
    return " ".join(str(value).splitlines()).strip()[:200]



def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile23): non-list argv crashed, argparse/guard
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Playbook quality audit over the MT5 export.",
        allow_abbrev=False)
    ap.add_argument("--out", default=None)
    # main() used to parse [] and silently ignore real argv.
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        return _code
    if args.out is not None and not args.out.strip():
        print("--out must not be blank (blank once meant: "
              "silently write nothing and exit 0)")
        return 2
    if args.out:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
    try:
        raw = {tf: obd.load(tf)
               for tf in ("M5", "M15", "H1", "H4", "D1")}
    except Exception as exc:  # noqa: BLE001 - named, not a crash
        print(f"export frames not loaded: {type(exc).__name__}")
        return 1
    for tf, df in raw.items():
        if df is None or len(df) == 0 or "time" not in df.columns:
            print(f"INCONCLUSIVE: {tf} frame is empty/corrupt; "
                  "no audit is stated.")
            return 3
        times = pd.DatetimeIndex(df["time"])
        if not times.is_monotonic_increasing or times.has_duplicates:
            print(f"INCONCLUSIVE: {tf} time is not strictly "
                  "increasing — a shuffled export is lookahead.")
            return 3
        # Future/NaN/impossible bars measured as an audit
        # (pq_variants already refused; this copy did not).
        from datetime import datetime, timedelta, timezone
        try:
            _cols = df[["open", "high", "low", "close"]] \
                .to_numpy(dtype=float)
            _last = times[-1].to_pydatetime()
            if _last.tzinfo is None:
                _last = _last.replace(tzinfo=timezone.utc)
            _bad = (times.hasnans
                    or not np.isfinite(_cols).all()
                    or (_cols <= 0).any() or (_cols > 1e6).any()
                    or (df["high"] < df["low"]).any()
                    or (df["open"] > df["high"]).any()
                    or (df["open"] < df["low"]).any()
                    or (df["close"] > df["high"]).any()
                    or (df["close"] < df["low"]).any()
                    or _last > datetime.now(timezone.utc)
                    + timedelta(days=1))
        except Exception:  # noqa: BLE001 - corrupt frame
            _bad = True
        if _bad:
            print(f"INCONCLUSIVE: {tf} frame is future/NaN/"
                  "impossible — no audit is stated.")
            return 3
    frames = {tf: _indexed(df) for tf, df in raw.items()}
    m15_times = pd.DatetimeIndex(raw["M15"]["time"])
    span_days = (m15_times[-1] - m15_times[0]).days
    months = span_days / 30.44
    if not math.isfinite(months) or months <= 0:
        print("INCONCLUSIVE: export span is not a positive "
              "duration; per-month rates would be fabricated.")
        return 3
    states = {"M5": [], "D1": []}
    for tf in ("H1", "H4", "M15"):
        states[tf] = MarketReader().read(frames[tf])
    specs = [spec for spec in PLAYBOOK_REGISTRY
             if NAMES is None or spec.name in NAMES]
    if not specs:
        print("INCONCLUSIVE: no playbooks selected — an empty "
              "audit is not a passing audit.")
        return 3
    out = {"months": round(months, 2), "spread": SPREAD,
           "playbooks": {}}
    errors = 0
    total_candidates = 0
    for spec in specs:
        if spec.name in out["playbooks"]:
            print(_one_line(spec.name),
                  "ERROR duplicate registry name; keeping the "
                  "first row, not overwriting it")
            errors += 1
            continue
        try:
            row = _audit_one(spec, frames, states, months)
        except Exception as exc:  # noqa: BLE001 - per-playbook row
            # Exception text can carry credentials; name only.
            row = {"error": type(exc).__name__}
        if "error" in row:
            errors += 1
        total_candidates += row.get("candidates", 0) or 0
        out["playbooks"][spec.name] = row
        print(_one_line(spec.name),
              json.dumps(row, allow_nan=False), flush=True)
    if args.out:
        try:
            _write_out(args.out, out)
        except (ValueError, OSError) as exc:
            print(f"audit not written: {type(exc).__name__}")
            return 1
        print("wrote", args.out)
    if errors:
        print(f"audit incomplete: {errors} playbook(s) errored")
        return 1
    if total_candidates == 0:
        print("INCONCLUSIVE: zero candidates across every "
              "playbook — nothing was measured.")
        return 3
    return 0


def _audit_one(spec, frames, states, months) -> dict:
    if type(months) not in (int, float) \
            or not math.isfinite(months) or months <= 0:
        raise ValueError("months is not a positive duration")
    pb = spec.playbook_class()
    if hasattr(pb, "set_frames"):
        params = inspect.signature(pb.set_frames).parameters
        kw = {}
        for tf in ("M5", "M15", "H1", "H4", "D1"):
            for key in (f"{tf.lower()}_df", tf.lower()):
                if key in params:
                    kw[key] = frames[tf]
        pb.set_frames(**kw)
    clock = spec.native_tf
    if hasattr(pb, "set_formation") and spec.trigger_tf:
        clock = spec.trigger_tf
        if hasattr(pb, "set_formation_tf"):
            pb.set_formation_tf(clock)
        pb.set_formation(frames[spec.native_tf], spec.native_tf)
    if hasattr(pb, "set_h4_frame"):
        pb.set_h4_frame(frames["H4"])
    if clock not in frames or clock not in states:
        raise ValueError(f"native clock {clock!r} has no frame/state")
    if _fin(pb.live_threshold) is None:
        raise ValueError("live_threshold is not finite")
    ctx = EngineContext(df=frames[clock], states=states[clock],
                        years=months / 12.0, instrument="XAUUSD")
    cands = pb.candidates(ctx)
    gate, low_r, high_r = [], [], []
    excluded_nonfinite = 0
    seen_cands = set()
    unique_candidates = 0
    for c in cands:
        if id(c) in seen_cands:
            continue  # same candidate object twice double-counts
        seen_cands.add(id(c))
        sig = c.outcome.signal
        # Junk identity (out-of-range index, bool direction,
        # truthy-string context) is not a candidate: counting
        # it kept total_candidates > 0 over zero measured
        # trades and rc0 dressed the empty audit (scripts9a).
        _clock_len = len(frames[clock])
        if not _idx_ok(getattr(c, "signal_index", None),
                       _clock_len) \
                or not _dir_ok(getattr(sig, "direction", None)):
            continue
        try:
            ok_ctx, _ = pb.check_context(c, ctx)
        except Exception:  # noqa: BLE001
            ok_ctx = False
        ok_ctx = ok_ctx is True
        if _fin(sig.entry_ref) is not None:
            entry = _fin(sig.entry_ref)
        elif sig.entry_zone and len(sig.entry_zone) == 2 and all(
                _fin(v) is not None for v in sig.entry_zone):
            entry = sum(_fin(v) for v in sig.entry_zone) / 2
        else:
            continue
        if entry <= 0:
            continue
        key = (_exact_int(c.signal_index),
               _exact_int(sig.direction), entry)
        if key in seen_cands:
            continue  # distinct copy of one signal (scripts8a)
        seen_cands.add(key)
        unique_candidates += 1
        geo = assess_geometry(
            entry=entry, invalidation=sig.invalidation,
            targets=sig.targets, direction=sig.direction,
            atr=sig.atr)
        fric = assess_entry_friction(
            entry=entry, stop=sig.broker_stop or sig.invalidation,
            spread_price=SPREAD)
        if not (ok_ctx and _fin(c.base_score) is not None
                and c.base_score >= pb.live_threshold
                and not geo.refused
                and not getattr(fric, "refused", False)):
            continue
        if _fin(c.r_net) is None:
            # Counted in the gate rate before, then silently
            # dropped from _summ: the two numbers disagreed.
            excluded_nonfinite += 1
            continue
        gate.append(c.r_net)
        # First target only: filtering junk targets promoted the
        # SECOND target into the first-target bucket.
        raw_targets = list(sig.targets or [])
        first = (_fin(raw_targets[0]) if raw_targets else None)
        risk = (abs(entry - float(sig.invalidation))
                if _fin(sig.invalidation) is not None else 0.0)
        bucket = (_net_r_bucket(entry, sig.direction, first, risk)
                  if first is not None else None)
        if bucket == "low_r":
            low_r.append(c.r_net)
        elif bucket == "high_r":
            high_r.append(c.r_net)
    return {"candidates": unique_candidates,
            "gate_passing": _summ(gate),
            "gate_passing_per_month": round(len(gate) / months, 2),
            "excluded_nonfinite_r": excluded_nonfinite,
            "first_target_below_1p5r": _summ(low_r),
            "first_target_at_least_1p5r": _summ(high_r)}


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
