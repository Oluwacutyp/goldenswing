"""Replay owner method components 2+3 on the real export (gold).

Definitions are pre-declared in goldenswing/playbooks/owner_method.py.
Output: JSON tables to stdout / --out.  Spread $0.24, point 0.001.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_gs_overlap_semantics",
    Path(__file__).with_name("overlap_semantics.py"))
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
stamp_overlap = _overlap.stamp_overlap

# Spread basis: every row stamped here charged the flat
# $0.24 (audited); stamp_overlap now names it per row.
_spec_sn = _ilu.spec_from_file_location(
    "_gs_spread_naming",
    Path(__file__).with_name("spread_naming.py"))
_sn = _ilu.module_from_spec(_spec_sn)
_spec_sn.loader.exec_module(_sn)


def stamp_overlap(row, scope, rule):
    return _sn.basis_named_row(
        row, _sn.FLAT_SPREAD_SOURCE, overlap=(rule, scope),
        charged=(0.24,))
overlap_fields = _overlap.overlap_fields

from goldenswing.playbooks.owner_method import (
    asof_dir,
    confirmation_candle,
    direction_series,
    gen_triggers,
    key_level,
    session,
    simulate,
    stats,
)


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
    if not str(path).strip():
        return "refusing blank report path"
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



EXP = Path.home() / "workspace/gs-mt5-export-20261211"


_TFS = ("M1", "M5", "M15", "H1", "H4", "D1")


def load(tf: str) -> pd.DataFrame:
    if type(tf) is not str or tf not in _TFS:
        # tf was interpolated into a path: traversal read any
        # mt5-<tf>-*.csv-shaped file on disk.
        raise ValueError(f"unknown timeframe {tf!r}")
    path = EXP / f"mt5-{tf}-20251201-20261211.csv"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"{path}: symlinked/non-regular input")
    df = pd.read_csv(path, parse_dates=["time"])
    # scripts9b: pandas mangles a duplicate header to close.1,
    # so duplicated() never fired — the impostor first close,
    # a respelled/homoglyph twin, or a secret-shaped extra
    # column measured beside the honest series.  Exact export
    # columns only.
    if not {"time", "open", "high", "low", "close"} <= set(
            df.columns) or not set(df.columns) <= {
            "time", "open", "high", "low", "close", "volume",
            "real_volume", "spread"}:
        raise ValueError(f"{tf}: missing/duplicate/extra columns")
    times = pd.DatetimeIndex(df["time"])
    if not len(df) or times.has_duplicates \
            or not times.is_monotonic_increasing:
        # Sorting a shuffled export is lookahead with extra steps.
        raise ValueError(f"{path}: time not strictly increasing")
    for col in ("open", "high", "low", "close"):
        vals = df[col].to_numpy(float)
        if not np.isfinite(vals).all() or (vals < 50).any() \
                or (vals > 20000).any():
            raise ValueError(f"{path}: corrupt {col} values")
    if (df["high"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any() \
            or (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any():
        raise ValueError(f"{path}: impossible OHLC")
    # scripts9b: wrong-timeframe spacing and a forming last
    # bar (close still future) are not this measurement.
    _tf_min = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf]
    _times_utc = pd.DatetimeIndex(
        pd.to_datetime(df["time"], utc=True))
    _steps = sorted(
        s / 60.0 for s in _times_utc.to_series().diff(
        ).dt.total_seconds().dropna())
    if _times_utc.isna().any() or (
            len(_times_utc) and _times_utc.max()
            + pd.Timedelta(minutes=_tf_min)
            > pd.Timestamp.now(tz="UTC")) or (
            len(_steps) >= 19 and (_steps[0] < _tf_min or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2) != _tf_min)):
        raise ValueError(f"{path}: forming or wrong-spacing bars")
    return df.reset_index(drop=True)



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

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--out", default="")
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        return _code
    if args.out:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
    m15, m5, h1, h4 = load("M15"), load("M5"), load("H1"), load("H4")
    trig, bos_by_m15 = gen_triggers(m15, m5)
    d_h4 = asof_dir(h4, direction_series(h4), "H4", m15["time"])
    d_h1 = asof_dir(h1, direction_series(h1), "H1", m15["time"])
    d_m15 = direction_series(m15)
    at_key = key_level(h4, m15["time"], m15["close"].to_numpy(float))

    rows = []
    _seen_trig = set()
    for t in trig:
        if id(t) in _seen_trig:
            continue
        _seen_trig.add(id(t))
        if type(t.index) is not int \
                or not 0 <= t.index < len(m15) \
                or type(t.direction) is not int \
                or t.direction not in (1, -1):
            continue
        sim = simulate(m15, t)
        if sim is None:
            continue
        i = t.index
        # M5 structure: BOS in direction at trigger bar or prior 3
        # M15 bars (12 M5 bars), no opposite BOS after the latest one
        struct = False
        for k in range(i, max(-1, i - 4), -1):
            ev = bos_by_m15.get(k, [])
            if t.direction in ev:
                struct = True
                break
            if -t.direction in ev:
                break
        rows.append({
            **sim, "kind": t.kind, "dir": t.direction, "idx": i,
            "time": str(m15["time"].iloc[i]),
            "session": session(m15["time"].iloc[i].hour),
            "confirm": confirmation_candle(m15, i, t.direction),
            "struct": struct, "h4": int(d_h4[i]), "h1": int(d_h1[i]),
            "m15d": int(d_m15[i]), "key": bool(at_key[i]),
            "risk": abs(t.entry - t.stop),
            "tgt_r": (abs(t.target - t.entry)
                      / abs(t.entry - t.stop)
                      if t.entry != t.stop else None),
        })
    rows.sort(key=lambda x: x["idx"])

    def fw(r, name):
        d = r["dir"]
        if name == "none":
            return True
        if name == "h1_m15":      # direction from 1H+15m agreement
            return r["h1"] == d and r["m15d"] == d
        if name == "follow_h4":   # H4 direction + H1 agrees
            return r["h4"] == d and r["h1"] == d
        if name == "fade_h4":     # counter H4, H1+M15 with the fade
            return r["h4"] == -d and r["h1"] == d and r["m15d"] == d
        if name == "fade_h4_key":  # fade, except at key level follow H4
            if r["key"]:
                return r["h4"] == d and r["h1"] == d
            return r["h4"] == -d and r["h1"] == d and r["m15d"] == d
        if name == "all_align":
            return r["h4"] == d and r["h1"] == d and r["m15d"] == d
        raise ValueError(name)

    def _raw(rs):
        return stamp_overlap(stats(rs), "per_subset_bucket",
                             "unspaced_all_candidates_v1")

    out: dict = {"triggers": len(rows),
                 "span": [rows[0]["time"], rows[-1]["time"]] if rows else []}
    kinds = ["fib", "break_retest", "fvg", "ifvg", "breaker"]
    out["by_kind_raw"] = {k: _raw([r for r in rows if r["kind"] == k])
                          for k in kinds}
    out["framework_all_kinds"] = {
        f: _raw([r for r in rows if fw(r, f)])
        for f in ["none", "h1_m15", "follow_h4", "fade_h4",
                  "fade_h4_key", "all_align"]}
    # confirmation + structure ablations under h1_m15 and fade_h4_key
    for f in ["none", "h1_m15", "fade_h4_key"]:
        base = [r for r in rows if fw(r, f)]
        out[f"ablation_{f}"] = {
            "base": _raw(base),
            "confirm": _raw([r for r in base if r["confirm"]]),
            "struct": _raw([r for r in base if r["struct"]]),
            "both": _raw([r for r in base
                           if r["confirm"] and r["struct"]]),
            "neither": _raw([r for r in base
                              if not r["confirm"] and not r["struct"]]),
        }
    out["by_kind_h1m15_both"] = {
        k: _raw([r for r in rows if r["kind"] == k
                  and fw(r, "h1_m15") and r["confirm"] and r["struct"]])
        for k in kinds}
    out["by_kind_fade_key_both"] = {
        k: _raw([r for r in rows if r["kind"] == k
                  and fw(r, "fade_h4_key") and r["confirm"]
                  and r["struct"]]) for k in kinds}
    fib = [r for r in rows if r["kind"] == "fib"]
    out["fib_detail"] = {
        "raw": _raw(fib),
        "sessions": {s: _raw([r for r in fib if r["session"] == s])
                     for s in ["asia", "london", "overlap", "newyork"]},
        "median_tgt_r": round(float(np.median(
            [r["tgt_r"] for r in fib
             if r["tgt_r"] is not None])), 2)
        if any(r["tgt_r"] is not None for r in fib) else None,
        "why": {w: sum(1 for r in fib if r["why"] == w)
                for w in ["target", "stop", "timeout"]},
    }
    def nonoverlap(rs):
        taken, until = [], -1
        for r in sorted(rs, key=lambda r: r["idx"]):
            if r["idx"] > until:
                taken.append(r); until = r["exit"]
        return stamp_overlap(stats(taken), "per_subset_bucket", "sequential_exit_bar_v1")
    out["nonoverlap"] = {
        f: nonoverlap([r for r in rows if fw(r, f)])
        for f in ["none", "h1_m15", "follow_h4", "fade_h4",
                  "fade_h4_key", "all_align"]}
    out["nonoverlap_h1m15_both"] = nonoverlap(
        [r for r in rows if fw(r, "h1_m15") and r["confirm"]
         and r["struct"]])
    out["nonoverlap_by_kind"] = {
        k: nonoverlap([r for r in rows if r["kind"] == k])
        for k in kinds}
    print(json.dumps(out, indent=1, allow_nan=False))
    if not rows:
        print("INCONCLUSIVE: zero triggers — report not "
              "overwritten", file=sys.stderr)
        return 3
    if args.out:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
        Path(args.out).write_text(
            json.dumps(out, indent=1, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
