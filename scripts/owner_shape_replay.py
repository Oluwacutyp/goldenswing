"""Replay the owner-shape producer on the real export (gold).

Two things are proven in one deterministic run:

1. The lane anchor reproduces: all-align SMA200/50 (H4/H1/M15)
   over ALL trigger kinds, no confirmation/structure filter,
   non-overlapping = n=520, +0.102R, PF 1.19
   (``gs-owner-method-verify/LANE_RECORD.md``).
2. The producer's exact shape through the producer path
   (``OwnerShapePlaybook.candidates``): all-align +
   break-retest/breaker + M15 confirmation + M5 structure,
   one active trade.  This is a DIFFERENT, smaller cell than
   the anchor — the numbers are reported as measured, never
   tuned toward the anchor.

Also reported: the overlapping cell, the M5_or_M15 confirmation
variant, and the geometry-floor interaction (producer cell,
desk-refused-removed, floor-gated selection).  Spread $0.24,
point 0.001, Wilder ATR (the repo ruler) throughout.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_gs_overlap_semantics",
    Path(__file__).with_name("overlap_semantics.py"))
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
stamp_overlap = _overlap.stamp_overlap

_spec_sn = _ilu.spec_from_file_location(
    "_gs_spread_naming",
    Path(__file__).with_name("spread_naming.py"))
_sn = _ilu.module_from_spec(_spec_sn)
_spec_sn.loader.exec_module(_sn)
_stamp_overlap_raw = stamp_overlap


def stamp_overlap(row, scope, rule, spread_source=None):
    # Anchor rows charged flat $0.24 own-sim; producer
    # candidate rows carry no proven per-row charge here
    # (top-level "spread": 0.24 proves nothing) and must
    # say so instead of inheriting the anchor basis.
    if spread_source is None:
        spread_source = (
            "producer_candidate_charge_not_proven_in_row"
            if rule == "producer_one_active_v1"
            else _sn.FLAT_SPREAD_SOURCE)
    return _sn.basis_named_row(
        row, spread_source, overlap=(rule, scope),
        charged=(0.24,) if spread_source
        == _sn.FLAT_SPREAD_SOURCE else ())
overlap_fields = _overlap.overlap_fields

from owner_method_replay import (
    asof_dir,
    gen_triggers,
    load,
    stats,
)

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.owner_method import (
    direction_series,
    simulate,
)
from goldenswing.playbooks.owner_shape import OwnerShapePlaybook


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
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
                parser.error(f"duplicate flag --{name}")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error(f"unknown flag {tok}")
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



def _indexed(df: pd.DataFrame) -> pd.DataFrame:
    return df.set_index(pd.DatetimeIndex(df["time"]))


def _cand_rows(cands) -> list[dict]:
    rows, seen = [], set()
    for c in cands:
        if id(c) in seen:
            continue  # same candidate object double-counts
        seen.add(id(c))
        if type(c.signal_index) is not int or c.signal_index < 0 \
                or type(c.exit_index) is not int \
                or c.exit_index < c.signal_index \
                or type(c.context) is not dict \
                or type(c.context.get("floor_passed")) is not bool:
            continue
        rows.append({"r": c.r_net, "idx": c.signal_index,
                     "exit": c.exit_index,
                     "kind": c.context["owner_shape"]["trigger"],
                     "why": c.outcome.exit_reason,
                     "floor_passed": c.context["floor_passed"]})
    return rows


def _nonoverlap(rows: list[dict], spread_source=None) -> dict:
    rows = [r for r in rows if type(r.get("idx")) is int
            and r["idx"] >= 0 and type(r.get("exit")) is int
            and r["exit"] >= r["idx"]]
    taken, until = [], -1
    for r in sorted(rows, key=lambda x: x["idx"]):
        if r["idx"] > until:
            taken.append(r)
            until = r["exit"]
    return stamp_overlap(stats(taken), "population", "sequential_exit_bar_v1", spread_source=spread_source)



def _hostile_parse(parser, argv, guard=None):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile25): non-list argv crashed, guard/argparse
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings \u2014 refusing",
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
            _toks = guard(parser, argv) if guard else argv
            return parser.parse_args(_toks), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--out", default="")
    args, _code = _hostile_parse(ap, argv, _argv_guard)
    if _code is not None:
        return _code
    if args.out:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
    m15, m5, h1, h4 = load("M15"), load("M5"), load("H1"), load("H4")

    # ---- 1. lane anchor: all-align, all kinds, non-overlap ----
    trig, _bos_by_m15 = gen_triggers(m15, m5)
    d_h4 = asof_dir(h4, direction_series(h4), "H4", m15["time"])
    d_h1 = asof_dir(h1, direction_series(h1), "H1", m15["time"])
    d_m15 = direction_series(m15)
    anchor_rows = []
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
        if d_h4[i] == t.direction and d_h1[i] == t.direction \
                and d_m15[i] == t.direction:
            anchor_rows.append({**sim, "idx": i})
    anchor_rows.sort(key=lambda x: x["idx"])

    # ---- 2. producer path ----
    def produce(**kw):
        pb = OwnerShapePlaybook(**kw)
        pb.set_frames(_indexed(m5), _indexed(h1), _indexed(h4))
        ctx = EngineContext(df=_indexed(m15), states=[],
                            years=0.0, instrument="XAUUSD")
        return pb.candidates(ctx)

    cands = produce()
    rows = _cand_rows(cands)
    overlap_rows = _cand_rows(produce(one_active=False))
    variant_rows = _cand_rows(
        produce(confirmation_tf="M5_or_M15"))
    # Desk geometry floor interaction, three honest readings:
    # (a) producer cell as emitted (one-active among all);
    # (b) desk refuses below-floor taken candidates, slot wasted
    #     (no replacement — what registration would actually do
    #     today);
    # (c) floor-gated selection (below-floor never occupies the
    #     slot — the overlap pool filtered before selection).
    desk_rows = [r for r in rows if r["floor_passed"]]
    floor_gated = _nonoverlap(
        [r for r in overlap_rows if r["floor_passed"]],
        spread_source=
        "producer_candidate_charge_not_proven_in_row")

    out = {
        "span": [str(m15["time"].iloc[0]),
                 str(m15["time"].iloc[-1])],
        "spread": 0.24, "point": 0.001,
        "anchor_all_align_all_kinds_nonoverlap":
            _nonoverlap(anchor_rows),
        "anchor_all_align_all_kinds_overlap": stamp_overlap(stats(anchor_rows), "all_candidates", "unspaced_all_candidates_v1"),
        "producer_nonoverlap": stamp_overlap(stats(rows), "population", "producer_one_active_v1"),
        "producer_overlap": stamp_overlap(stats(overlap_rows), "all_candidates", "unspaced_all_candidates_v1", spread_source="producer_candidate_charge_not_proven_in_row"),
        "producer_by_kind": {
            k: stamp_overlap(stats([r for r in rows if r["kind"] == k]), "population_once_subsets_inherit", "producer_one_active_v1")
            for k in ("break_retest", "breaker")},
        "producer_m5_or_m15_confirmation_nonoverlap":
            stamp_overlap(stats(variant_rows), "population", "producer_one_active_v1"),
        "producer_floor_passed_frac": round(float(np.mean(
            [r["floor_passed"] for r in rows])), 3) if rows else None,
        "desk_floor_refused_removed": stamp_overlap(stats(desk_rows), "population_once_subsets_inherit", "producer_one_active_v1"),
        "floor_gated_selection_nonoverlap": floor_gated,
        "producer_exit_reasons": {
            w: sum(1 for r in rows if r["why"] == w)
            for w in ("target", "stop", "timeout", "open")},
        "confirmation_patterns": {
            p: sum(1 for c in cands
                   if c.context["owner_shape"]["confirmation"]
                   ["pattern"] == p)
            for p in ("engulfing", "pin", "inside_break")},
    }
    print(json.dumps(out, indent=1, allow_nan=False))
    if not anchor_rows and not rows:
        print("INCONCLUSIVE: zero anchor/producer rows — report "
              "not overwritten", file=sys.stderr)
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
