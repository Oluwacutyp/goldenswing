"""Re-measure every m1_bos hierarchy earner after the play5b
entry-mapping fix (entry = first M5 close at/after the M1 BOS
bar ends; the old mapping entered at the M5 bar that closed
BEFORE an intra-bar BOS — a stale fill).  All registered
hierarchy numbers were measured with the stale mapping in the
*_variants.py scripts, so they are re-measured here through the
live playbook classes themselves on the real MT5 export:
full history (scan tail widened), flat hardcoded $0.24
price spread per trade (named in every row as
spread_source=hardcoded_flat_assumed_unbound_not_per_
bar_measured: an assumed median, not per-bar measured
and not bound to the export symbol point), stop-first
simulate, target/stop from the candidate, non-overlap per
playbook (active_until in candidates), halves by trade order.
Wire rule unchanged: expectancy > 0, both halves > 0, n >= 30.
Open-at-end candidates are counted, never graded.

Usage: remeasure_m1bos.py <export_dir> [name ...]
Prints one JSON object per playbook.
"""
from __future__ import annotations

import json
import math
import stat as _stat
import sys
from datetime import datetime, timedelta, timezone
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
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks.base import EngineContext

TFS = ("M1", "M5", "M15", "H1", "H4", "D1")

# Friction basis, named in every printed row. The playbook
# simulate charges a flat hardcoded 0.24 price per trade
# (assumed median live spread); it is NOT measured per bar
# from this export and NOT bound to the export's symbol
# point/digits, so a digits-2 tape priced here is still
# charged the digits-3 median. Legacy rows without these
# fields are unnamed: re-run, never relabel.
FLAT_SPREAD_PRICE = 0.24
FLAT_SPREAD_SOURCE = \
    "hardcoded_flat_assumed_unbound_not_per_bar_measured"


def spread_fields(pb=None):
    """Row fields naming the flat spread actually charged.

    When the playbook instance is given, its spread must be
    exactly the named flat value; a playbook defaulting to
    anything else refuses by name instead of printing rows
    dressed in a basis they were not charged."""
    if pb is not None:
        spread = getattr(pb, "spread", None)
        if type(spread) not in (int, float) \
                or float(spread) != FLAT_SPREAD_PRICE:
            raise ValueError(
                "playbook spread "
                f"{spread!r} is not the named flat "
                f"{FLAT_SPREAD_PRICE}: refusing to label "
                "the row hardcoded_flat_assumed_unbound")
    # spread_price is XAUUSD price units charged once per
    # graded trade as spread_price/risk_sim inside r_net
    # (retest risk_sim is fill risk, not level risk).
    return {
        "spread_price": FLAT_SPREAD_PRICE,
        "spread_source": FLAT_SPREAD_SOURCE,
    }


def summarize(rs):
    # Non-finite/junk R used to be silently dropped: n shrank and
    # the wire rule could pass on a censored sample.
    clean, invalid = [], 0
    for r in rs:
        # Exact plain numbers only, |R| capped: a lying float
        # subclass minted 999 via __float__, 1e308s summed to
        # inf and wired, a huge int crashed float().
        if type(r) not in (int, float) or abs(r) > 1e6 \
                or not math.isfinite(r):
            invalid += 1
        else:
            clean.append(float(r))
    rs = clean
    n = len(rs)
    if not n:
        return {"n": 0, "exp": None, "pf": None, "half1": None,
                "half2": None, "win": None, "wire": False,
                "invalid": invalid}
    half = n // 2
    h1 = sum(rs[:half]) / half if half else None
    h2 = sum(rs[half:]) / (n - half)
    gains = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    exp = sum(rs) / n
    return {
        "n": n, "exp": round(exp, 4),
        "pf": round(gains / losses, 3) if losses > 0 else None,
        "half1": None if h1 is None else round(h1, 4),
        "half2": round(h2, 4),
        "win": round(sum(r > 0 for r in rs) / n, 3),
        "wire": bool(exp > 0 and h1 is not None and h1 > 0
                     and h2 > 0 and n >= 30 and not invalid),
        "invalid": invalid,
    }


_TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "H1": 60,
               "H4": 240, "D1": 1440}


def _graded(cands, n_bars):
    """(graded, open_count, invalid_count): duplicate objects,
    forged entry_index (bool/negative/wrap/out-of-range) and
    non-string exit reasons never book; open-at-end counted."""
    graded, open_n, invalid, seen = [], 0, 0, set()
    seen_entries = set()
    for c in cands or []:
        if id(c) in seen:
            invalid += 1
            continue
        seen.add(id(c))
        # scripts9b: distinct copies of one candidate (same
        # entry bar, per-playbook non-overlap) are one trade —
        # 30 copies used to clear the n>=30 wire bar.
        _entry = getattr(c, "entry_index", None)
        if type(_entry) is int:
            if _entry in seen_entries:
                invalid += 1
                continue
            seen_entries.add(_entry)
        oc = getattr(c, "outcome", None)
        idx = getattr(c, "entry_index", None)
        if oc is None or type(idx) is not int \
                or not 0 <= idx < n_bars \
                or not isinstance(getattr(oc, "exit_reason", None),
                                  str):
            invalid += 1
        elif oc.exit_reason == "open":
            open_n += 1
        else:
            graded.append(c)
    return graded, open_n, invalid


def load_frames(export_dir):
    frames = {}
    for tf in TFS:
        hits = sorted(Path(export_dir).glob(f"mt5-{tf}-*.csv"))
        if not hits:
            raise FileNotFoundError(f"no mt5-{tf} csv in {export_dir}")
        if len(hits) > 1:
            # Lexicographic-last silently measured a backup/stale
            # export as the fresh one.
            raise ValueError(
                f"ambiguous {tf} export in {export_dir}: "
                f"{[h.name for h in hits]}")
        if hits[0].is_symlink() or not _stat.S_ISREG(
                hits[0].lstat().st_mode):
            raise ValueError(f"{tf}: {hits[0]} is not a regular file")
        # Raw stamp strings first: exact month-boundary repeats
        # dedupe below, but a respelled duplicate instant
        # (+01 spelling) must collide after UTC normalisation,
        # not dedupe away as if it were the verbatim repeat.
        df = pd.read_csv(hits[0], dtype={"time": str})
        # scripts9b: pandas mangles a duplicate header to
        # close.1 — exact columns only, no impostor/twin/extra.
        if list(df.columns) != ["time", "open", "high", "low",
                                "close", "volume"]:
            raise ValueError(
                f"{tf}: columns {list(df.columns)} are not exact")
        # the export repeats month-boundary bars verbatim;
        # exact duplicates only, divergent prints stay (and
        # _norm then refuses the frame, honestly)
        df = df.drop_duplicates().reset_index(drop=True)
        # Corrupt bars must refuse here, not flow into candidates:
        # NaN OHLC, impossible prints, duplicate/divergent times,
        # or unsorted time all fabricate the remeasure.
        if not len(df):
            raise ValueError(f"{tf}: empty frame in {hits[0]}")
        # parse_dates keeps mixed offsets as objects; normalise
        # to UTC instants so a respelled duplicate (+01 spelling
        # of the same moment) collides instead of double-counting.
        df["time"] = pd.to_datetime(df["time"], utc=True,
                                    errors="coerce")
        if df["time"].isna().any() \
                or df["time"].duplicated().any() \
                or not df["time"].is_monotonic_increasing:
            raise ValueError(
                f"{tf}: times not strictly increasing in {hits[0]}")
        # scripts9b: the horizon used to be now+1day, so a
        # forming (even tomorrow-stamped) bar measured as
        # history; wrong-timeframe spacing likewise.
        if len(df) and df["time"].iloc[-1].to_pydatetime() \
                + timedelta(minutes=_TF_MINUTES[tf]) \
                > datetime.now(timezone.utc):
            raise ValueError(f"{tf}: future/forming bar in {hits[0]}")
        _steps = sorted(
            v / 60.0 for v in df["time"].diff(
            ).dt.total_seconds().dropna())
        if len(_steps) >= 19 and (_steps[0] < _TF_MINUTES[tf] or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2)
                != _TF_MINUTES[tf]):
            raise ValueError(f"{tf}: wrong-spacing bars in {hits[0]}")
        for col in ("open", "high", "low", "close"):
            vals = pd.to_numeric(df[col], errors="coerce")
            if vals.isna().any() \
                    or not vals.map(math.isfinite).all() \
                    or (vals < 50).any() or (vals > 20000).any():
                # scripts9b: foreign-scale tape is not gold.
                raise ValueError(
                    f"{tf}: corrupt {col} in {hits[0]}")
        vol = pd.to_numeric(df["volume"], errors="coerce")
        if vol.isna().any() or not vol.map(math.isfinite).all() \
                or (vol < 0).any():
            raise ValueError(f"{tf}: corrupt volume in {hits[0]}")
        df["volume"] = vol
        if (df["high"] < df["low"]).any() \
                or (df["close"] > df["high"]).any() \
                or (df["close"] < df["low"]).any() \
                or (df["open"] > df["high"]).any() \
                or (df["open"] < df["low"]).any():
            raise ValueError(f"{tf}: impossible OHLC in {hits[0]}")
        frames[tf] = df
    return frames


def measure(spec, frames, trigger=None):
    attrs = {"_scan_tail": {}}
    if trigger:
        attrs["trigger_kind"] = trigger
    cls = type("Wide" + spec.playbook_class.__name__,
               (spec.playbook_class,), attrs)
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
    out = stamp_overlap(summarize([c.outcome.r_net for c in graded]), "per_playbook", "producer_one_active_v1")
    out.update({
        **spread_fields(pb),
        "trigger_kind": getattr(pb, "trigger_kind", None),
        "name": spec.name,
        "open": open_n,
        "invalid_candidates": invalid,
        "registered": getattr(spec.playbook_class, "measured", ""),
        "first": (str(m5["time"].iloc[graded[0].entry_index])
                  if graded else None),
        "last": (str(m5["time"].iloc[graded[-1].entry_index])
                 if graded else None),
    })
    return out


def main(argv) -> int:
    # Hostile argv snapshot: non-str tokens crashed startswith/
    # set below; refuse generically, echo nothing.
    try:
        argv = list(argv)
    except TypeError:
        argv = []
    if not all(isinstance(a, str) for a in argv):
        print("usage: remeasure_m1bos.py <export_dir> "
              "[--trigger=KIND] [name ...]", file=sys.stderr)
        return 2
    if list(argv[1:]) in (["-h"], ["--help"]):
        print("usage: remeasure_m1bos.py <export_dir> "
              "[--trigger=KIND] [name ...]")
        return 0
    if len(argv) < 2 or not str(argv[1]).strip() \
            or argv[1].startswith("-"):
        print("usage: remeasure_m1bos.py <export_dir> "
              "[--trigger=KIND] [name ...]", file=sys.stderr)
        return 2
    trigger = None
    rest = argv[2:]
    if rest and rest[0].startswith("--trigger="):
        trigger = rest[0].split("=", 1)[1]
        if not trigger or not all(
                c.isalnum() or c == "_" for c in trigger):
            print("junk --trigger value", file=sys.stderr)
            return 2
        rest = rest[1:]
    if len(rest) != len(set(rest)):
        print("duplicate names: each playbook measures once",
              file=sys.stderr)
        return 2
    want = set(rest)
    eligible = {spec.name for spec in PLAYBOOK_REGISTRY
                if getattr(spec.playbook_class, "trigger_kind", "")
                == "m1_bos"}
    unknown = want - eligible
    if unknown:
        # Unknown names used to print nothing and exit 0.
        print("not m1_bos earners: each name must be an "
              "eligible playbook", file=sys.stderr)
        return 2
    try:
        frames = load_frames(argv[1])
    except (OSError, ValueError, KeyError, RecursionError,
            MemoryError):
        print("cannot load export frames", file=sys.stderr)
        return 2
    measured = 0
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in eligible:
            continue
        if want and spec.name not in want:
            continue
        print(json.dumps(measure(spec, frames, trigger),
                         allow_nan=False), flush=True)
        measured += 1
    if not measured:
        print("INCONCLUSIVE: no m1_bos earners measured",
              file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
