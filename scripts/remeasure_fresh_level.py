"""Causal re-measure of fresh_level_h4 after the play6b
freshness fix (remeasure lane 2026-12-16).

Play6b fixed fresh_level_setups: a touch between the HTF swing
bar and its fractal confirmation already spent the level, but
the collector searched only after confirmation and called the
level fresh.  The registered +0.155R PF 1.29 n=32 halves
+0.078/+0.231 was measured with that funnel, so it is stale.

Measured here through the live FreshLevelH4Playbook class
itself on the real MT5 export: full history (scan tail
widened), flat hardcoded $0.24 price spread per trade
(named in every row, unbound -- see remeasure_m1bos),
stop-first simulate, target 1.5R,
timeout 288 M5, non-overlap per variant, halves by trade
order.  Wire rule unchanged: expectancy > 0, both halves > 0,
n >= 30.  Open-at-end candidates are counted, never graded.

Headline (current live shape, H4 EMA200 bias + setup-close
entry): n=28, +0.055R, PF 1.094, halves -0.122/+0.232,
wire=FAIL.  Funnel: 97 setups collected, 29 pass H4 bias,
1 overlap skip, 28 graded.  Attribution: removing only the
pre-confirmation touch check reproduces the registered
+0.155R n=32 exactly — the 4 removed trades were levels
already touched before confirmation (not fresh) and carried
+3.43R.  The graded set is live-provable under the default
M15 scan tail (max confirm->touch span 462 M15 bars, tail is
4000), so the widened measurement is not a funnel the live
scan cannot see.

Different approaches before dead (predeclared, same collector
unless named): D1+H4 EMA bias, counter-bias, HA bias+trigger,
M5/M1 BOS triggers, fresh+POC collector.  None wires; the
current shape stays registered live demo (additive, nothing
removed — deregistration is an owner/parent call).

Usage: remeasure_fresh_level.py <export_dir> [variant ...]
Prints one JSON object per variant.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_gs_overlap_semantics",
    Path(__file__).with_name("overlap_semantics.py"))
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
stamp_overlap = _overlap.stamp_overlap
overlap_fields = _overlap.overlap_fields

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from remeasure_m1bos import (
    _graded, load_frames, spread_fields, summarize)

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.paul_setups import FreshLevelH4Playbook

# (label, class-attribute overrides on the live playbook)
VARIANTS = (
    ("current", {}),
    ("ema_setup_close", {"bias_kind": "ema"}),
    ("counter_setup_close", {"bias_kind": "ema_counter"}),
    ("ha_ha_m5", {"bias_kind": "ha", "trigger_kind": "ha_m5"}),
    ("h4_m5_bos", {"trigger_kind": "m5_bos"}),
    ("ema_m5_bos", {"bias_kind": "ema",
                    "trigger_kind": "m5_bos"}),
    ("h4_m1_bos", {"trigger_kind": "m1_bos"}),
    ("ema_m1_bos", {"bias_kind": "ema",
                    "trigger_kind": "m1_bos"}),
    ("counter_m1_bos", {"bias_kind": "ema_counter",
                        "trigger_kind": "m1_bos"}),
    ("fresh_poc_h4", {"paul_shape": "fresh_poc"}),
    ("fresh_poc_ema", {"paul_shape": "fresh_poc",
                       "bias_kind": "ema"}),
)


def measure(frames, label, overrides):
    attrs = {"_scan_tail": {}, **overrides}
    cls = type("WideFreshLevel", (FreshLevelH4Playbook,), attrs)
    pb = cls()
    pb.set_frames(m5_df=frames["M5"], h1_df=frames["H1"],
                  h4_df=frames["H4"], d1_df=frames["D1"],
                  m15_df=frames["M15"], m1_df=frames["M1"])
    m5 = frames["M5"]
    ctx = EngineContext(
        df=m5.set_index(pd.DatetimeIndex(m5["time"])),
        states=[], years=1.0, instrument="XAUUSD")
    cands = pb.candidates(ctx)
    graded, open_n, invalid = _graded(cands, len(m5))
    out = stamp_overlap(summarize([c.outcome.r_net for c in graded]), "per_variant", "producer_one_active_v1")
    out.update({
        **spread_fields(pb),
        "variant": label,
        "open": open_n,
        "invalid_candidates": invalid,
        "first": (str(m5["time"].iloc[graded[0].entry_index])
                  if graded else None),
        "last": (str(m5["time"].iloc[graded[-1].entry_index])
                 if graded else None),
    })
    return out


def main(argv) -> int:
    # Hostile argv snapshot: non-str tokens crashed startswith/
    # set below; refuse generically, echo nothing.
    if type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        print("usage: remeasure_fresh_level.py <export_dir> "
              "[variant ...]", file=sys.stderr)
        return 2
    argv = list(argv)
    if not all(isinstance(a, str) for a in argv):
        print("usage: remeasure_fresh_level.py <export_dir> "
              "[variant ...]", file=sys.stderr)
        return 2
    if list(argv) in (["-h"], ["--help"]):
        print("usage: remeasure_fresh_level.py <export_dir> "
              "[variant ...]")
        return 0
    if len(argv) < 1 or not str(argv[0]).strip() \
            or argv[0].startswith("-"):
        print("usage: remeasure_fresh_level.py <export_dir> "
              "[variant ...]", file=sys.stderr)
        return 2
    if len(argv[1:]) != len(set(argv[1:])):
        print("duplicate variants: each measures once",
              file=sys.stderr)
        return 2
    want = set(argv[1:])
    known = {label for label, _ in VARIANTS}
    unknown = want - known
    if unknown:
        # Unknown names used to print nothing and exit 0 in
        # sibling scripts; refuse by name instead.
        print("unknown variants: each must be a known "
              "variant name", file=sys.stderr)
        return 2
    try:
        frames = load_frames(argv[0])
    except (OSError, ValueError, KeyError, RecursionError,
            MemoryError):
        # Missing/corrupt export crashed with no verdict;
        # name it generically (path never echoed).
        print("cannot load export frames", file=sys.stderr)
        return 2
    measured = 0
    for label, overrides in VARIANTS:
        if want and label not in want:
            continue
        print(json.dumps(measure(frames, label, overrides),
                         allow_nan=False), flush=True)
        measured += 1
    if not measured:
        print("INCONCLUSIVE: no variants measured",
              file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
