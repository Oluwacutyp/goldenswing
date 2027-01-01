"""Measure the shared evidence builder on historical frames (step 5).

Replays the CURRENT `_build_shared_signal_evidence` over sampled
OANDA M5 bars (proxy feed, NOT the MT5 broker feed) with M15
context, for BOTH directions, and labels each evaluation from
forward M5 bars: first touch of +1 ATR vs -1 ATR within the next
48 M5 bars (4h).  Reports per-category support win rates plus
overall direction win rates, no-touch rates, and sample sizes.

Causality rules (no lookahead):
- M5/M15 windows contain only bars CLOSED at or before the
  evaluation time (bar open + timeframe <= now).
- The forward window starts strictly after the sampled bar.
- A forward bar touching both levels first is "ambiguous" and
  excluded from win rates, never silently counted as a win.

Assumptions, stated plainly in the output:
- OANDA is a proxy feed, not broker data.
- Spread is a fixed assumption (default 0.30; mid +/- half).
- No M1 history exists in the local files, so the M1 EMA leg and
  the spread-vs-M1-ATR leg report unavailable on every sample.
- Weights stay research-only and non-gating whatever this
  reports: one in-sample pass is measurement, not calibration.
"""

from __future__ import annotations

import argparse
import json
import math
import re as _re
import sys
import tempfile
from pathlib import Path

import pandas as pd

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.live.hierarchy import TimeframeStack



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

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


def _strict_int(text):
    """Plain ASCII int only: int() also accepts 1_0 and unicode
    digits, respellings a shell history should not mint."""
    if type(text) is not str or not _re.fullmatch(
            r"-?(0|[1-9][0-9]{0,17})", text):
        raise argparse.ArgumentTypeError(
            f"not a plain integer: {text!r}")
    return int(text)


def _strict_float(text):
    """Plain ASCII decimal only: float() also accepts nan/inf
    words, 1_0 and unicode digits; 1e999 overflows to inf."""
    # Canonical decimal only: +0.30 / .30 / 3e-1 / 00.30 are
    # respellings of the spread assumption (scripts9a).
    if type(text) is not str or not _re.fullmatch(
            r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", text):
        raise argparse.ArgumentTypeError(
            f"not a plain number: {text!r}")
    value = float(text)
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(
            f"not a finite number: {text!r}")
    return value



class _NoOrderExec:
    """Executor that must never be called by a measurement run."""

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []

    def cancel_pending(self, ticket):
        raise AssertionError("measurement must not place orders")

    def place_order(self, request):
        raise AssertionError("measurement must not place orders")


def _load(path: Path) -> pd.DataFrame:
    path = Path(path)
    _abs = path if path.is_absolute() else Path.cwd() / path
    if path.is_symlink() or any(
            a.is_symlink() for a in _abs.parents) or (
            path.exists() and (not path.is_file()
                               or path.stat().st_nlink > 1)):
        raise ValueError(f"{path}: symlinked/non-regular input")
    with open(path, encoding="utf-8") as _fh:
        _header = _fh.readline().strip().split(",")
    if len(_header) != len(set(_header)):
        # read_csv mangles duplicate columns to open.1 and the
        # first silently wins — ambiguous evidence.
        raise ValueError(f"{path}: duplicate columns {_header}")
    # Raw stamp spelling, before parse_dates normalises a
    # slash date into an ISO-looking instant (scripts9a).
    import csv as _csv
    with open(path, encoding="utf-8", newline="") as _fh:
        _rows = list(_csv.DictReader(_fh))
    _raw_ts = [r.get("ts", "") for r in _rows]
    if not _raw_ts or not all(
            _re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}"
                r"(:[0-9]{2}(\.[0-9]+)?)?"
                r"(Z|[+-][0-9]{2}:?[0-9]{2})?)?", s or "")
            for s in _raw_ts):
        raise ValueError(f"{path}: non-ISO timestamps")
    df = pd.read_csv(path, parse_dates=["ts"])
    if len(df) == 0:
        raise ValueError(f"{path}: no bars")
    for col in ("open", "high", "low", "close"):
        if col not in df.columns:
            raise ValueError(f"{path}: missing column {col!r}")
        vals = pd.to_numeric(df[col], errors="coerce")
        if len(df) and (vals.isna().any()
                        or not vals.map(math.isfinite).all()
                        or (vals <= 0).any() or (vals > 1e12).any()):
            raise ValueError(f"{path}: corrupt {col} values")
        df[col] = vals
    if len(df) and ((df["high"] < df["low"]).any()
                    or (df["close"] > df["high"]).any()
                    or (df["close"] < df["low"]).any()
                    or (df["open"] > df["high"]).any()
                    or (df["open"] < df["low"]).any()):
        raise ValueError(f"{path}: impossible OHLC")
    # Slash/compact/epoch stamps parse to instants the export
    # never named (01/02 is Jan 2 here, Feb 1 to a human).
    if df["ts"].dtype.kind in "fiu" or not df["ts"].astype(
            str).str.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}"
            r"(:[0-9]{2}(\.[0-9]+)?)?(Z|[+-][0-9]{2}:?[0-9]{2})?)?"
            ).all():
        raise ValueError(f"{path}: non-ISO timestamps")
    df["ts"] = pd.to_datetime(df["ts"], utc=True, errors="coerce")
    if df["ts"].isna().any() or df["ts"].duplicated().any():
        raise ValueError(f"{path}: duplicate/empty timestamps")
    if len(df) and not df["ts"].is_monotonic_increasing:
        # Sorting a shuffled export is lookahead with extra steps.
        raise ValueError(f"{path}: time not strictly increasing")
    if len(df) and df["ts"].iloc[-1] > pd.Timestamp.now(tz="UTC") \
            + pd.Timedelta(days=1):
        raise ValueError(f"{path}: future-stamped bars")
    df = df.set_index("ts")
    if not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None:
        df.index = pd.DatetimeIndex(df.index, tz="UTC")
    else:
        df.index = df.index.tz_convert("UTC")
    return df


def _atr14(frame: pd.DataFrame) -> float:
    if len(frame) < 15:
        return 0.0
    w = frame.tail(15)
    prev_close = w["close"].shift(1)
    tr = pd.concat([
        w["high"] - w["low"],
        (w["high"] - prev_close).abs(),
        (w["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return float(tr.iloc[1:].mean())


def _closed_asof(frame: pd.DataFrame, minutes: int,
                 now: pd.Timestamp) -> pd.DataFrame:
    """Bars whose close time is at or before ``now``."""
    return frame[frame.index + pd.Timedelta(minutes=minutes) <= now]


def measure(m5: pd.DataFrame, m15: pd.DataFrame, *, window: int,
            step: int, horizon_bars: int, spread: float) -> dict:
    if type(window) is not int or type(step) is not int \
            or type(horizon_bars) is not int \
            or type(spread) not in (int, float):
        raise ValueError(
            "window/step/horizon_bars must be plain ints and "
            f"spread a plain number, got {window!r}/{step!r}/"
            f"{horizon_bars!r}/{spread!r}")
    if window <= 0 or step <= 0 or horizon_bars <= 0:
        raise ValueError(
            f"window/step/horizon_bars must be positive, got "
            f"{window}/{step}/{horizon_bars}")
    if window > 200_000 or step > 100_000 or horizon_bars > 10_000:
        raise ValueError(
            f"window/step/horizon_bars absurd, got "
            f"{window}/{step}/{horizon_bars}")
    if not math.isfinite(spread) or spread < 0 or spread > 100.0:
        # A negative/NaN/absurd spread fabricates the outcomes.
        raise ValueError(
            f"spread must be finite in [0, 100], got {spread}")
    tmp = Path(tempfile.mkdtemp(prefix="gs-measure-evidence-"))
    cfg = MT5RunnerConfig(
        journal_path=tmp / "mt5_journal.jsonl",
        risk_state_path=tmp / "mt5_risk.json",
        kill_switch_path=tmp / "mt5_KILL",
        news_pause_enabled=False)
    runner = MT5Runner(cfg, feed=None, executor=_NoOrderExec())

    tail = m5.tail(window)
    samples = list(range(100, len(tail), step))
    rows: list[dict] = []
    per_category: dict[str, dict] = {}
    for i in samples:
        bar = tail.iloc[i]
        now = tail.index[i] + pd.Timedelta(minutes=5)
        m5w = _closed_asof(m5, 5, now).tail(600)
        m15w = _closed_asof(m15, 15, now).tail(600)
        if len(m5w) < 60 or len(m15w) < 35:
            continue
        atr = _atr14(m5w)
        if not math.isfinite(atr) or atr <= 0:
            continue
        entry = float(bar["close"])
        runner._stack = TimeframeStack.from_frames(
            {"M5": m5w, "M15": m15w})
        runner._last_tick = {
            "time": now, "mid": entry,
            "bid": entry - spread / 2.0, "ask": entry + spread / 2.0}
        # NOTE: i indexes the TAIL window, not the full frame — the
        # forward window must be offset by the tail's start, or
        # outcomes are read from the wrong months entirely.
        full_pos = len(m5) - len(tail) + i
        fwd = m5.iloc[full_pos + 1: full_pos + 1 + horizon_bars]
        up, down = entry + atr, entry - atr
        for direction in (1, -1):
            snap = runner._build_shared_signal_evidence(
                direction=direction, playbook="measurement",
                entry=entry, bar_ts=now, context={})
            if snap.get("status") != "measured":
                rows.append({"ts": now.isoformat(), "direction": direction,
                             "status": snap.get("status"),
                             "reason": snap.get("reason_code")})
                continue
            outcome, r = "open", None
            for _, fb in fwd.iterrows():
                hi, lo = float(fb["high"]), float(fb["low"])
                hit_up, hit_down = hi >= up, lo <= down
                if hit_up and hit_down:
                    outcome = "ambiguous"
                    break
                if direction > 0:
                    if hit_up:
                        outcome, r = "win", 1.0
                        break
                    if hit_down:
                        outcome, r = "loss", -1.0
                        break
                else:
                    if hit_down:
                        outcome, r = "win", 1.0
                        break
                    if hit_up:
                        outcome, r = "loss", -1.0
                        break
            counted_keys = {c.get("key") for c in
                            snap.get("evidence_score", {}).get("counted", [])}
            stances = {}
            for item in snap.get("evidence", []):
                if item.get("key") in counted_keys and item.get("available"):
                    stances.setdefault(item["category"], item["stance"])
            for category, stance in stances.items():
                bucket = per_category.setdefault(
                    category, {"support": {"n": 0, "wins": 0, "resolved": 0},
                               "contradict": {"n": 0, "wins": 0,
                                              "resolved": 0}})
                side = "support" if stance == "supports" else \
                    "contradict" if stance == "contradicts" else None
                if side is None:
                    continue
                bucket[side]["n"] += 1
                if outcome in ("win", "loss"):
                    bucket[side]["resolved"] += 1
                    if outcome == "win":
                        bucket[side]["wins"] += 1
            rows.append({"ts": now.isoformat(), "direction": direction,
                         "status": "measured", "score": snap["score"],
                         "outcome": outcome, "r": r,
                         "evidence_categories": stances})

    def _rate(bucket: dict) -> dict:
        resolved = bucket["resolved"]
        return {"n": bucket["n"], "resolved": resolved,
                "win_rate": (bucket["wins"] / resolved
                             if resolved else None)}

    per_direction: dict[int, dict] = {}
    for direction in (1, -1):
        sub = [r for r in rows if r.get("direction") == direction
               and r.get("status") == "measured"]
        resolved = [r for r in sub if r["outcome"] in ("win", "loss")]
        wins = sum(1 for r in resolved if r["outcome"] == "win")
        per_direction[direction] = {
            "measured": len(sub),
            "wins": wins, "losses": len(resolved) - wins,
            "open": sum(1 for r in sub if r["outcome"] == "open"),
            "ambiguous": sum(1 for r in sub
                             if r["outcome"] == "ambiguous"),
            "win_rate_resolved": (wins / len(resolved)
                                  if resolved else None),
        }
    return {
        "samples": len(rows),
        "per_direction": {str(k): v for k, v in per_direction.items()},
        "per_category": {
            name: {"support": _rate(b["support"]),
                   "contradict": _rate(b["contradict"])}
            for name, b in sorted(per_category.items())},
        "rows": rows,
        "assumptions": {
            "feed": "OANDA proxy, not MT5 broker data",
            "spread": spread,
            "horizon_bars": horizon_bars,
            "m1": "unavailable (no local M1 history)",
            "weights": "research-only, non-gating",
        },
    }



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
    parser = argparse.ArgumentParser(
        description="Measure the shared evidence builder on history.",
        allow_abbrev=False)
    parser.add_argument("--m5", type=Path, required=True)
    parser.add_argument("--m15", type=Path, required=True)
    parser.add_argument("--window", type=_strict_int, default=2000)
    parser.add_argument("--step", type=_strict_int, default=12)
    parser.add_argument("--horizon-bars", type=_strict_int,
                        default=48)
    parser.add_argument("--spread", type=_strict_float, default=0.30)
    parser.add_argument("--out", type=Path, default=None)
    args, _code = _hostile_parse(parser, _argv_guard(parser, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        # Degenerate values return 2 here (neighbour contract);
        # --help still exits 0.
        if _code == 2:
            return 2
        raise SystemExit(_code)
    for _flag, _val in (("--m5", args.m5), ("--m15", args.m15)):
        if str(_val).strip() in ("", "-", "."):
            print(f"{_flag} must not be blank or '-'",
                  file=sys.stderr)
            return 2
    if args.out is not None:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
        for _src in (args.m5, args.m15):
            try:
                if args.out.exists() and _src.exists() \
                        and args.out.samefile(_src):
                    print("--out aliases an input — refusing",
                          file=sys.stderr)
                    return 2
            except OSError:
                pass
    try:
        result = measure(_load(args.m5), _load(args.m15),
                         window=args.window, step=args.step,
                         horizon_bars=args.horizon_bars,
                         spread=args.spread)
    except (ValueError, OSError, KeyError) as exc:
        print(f"cannot measure: {exc}", file=sys.stderr)
        return 2
    try:
        result = _reg_basis.stamp_nested_basis(
            "measure_evidence.py", result)
    except ValueError as exc:
        print(f"basis stamp refused: {exc}",
              file=sys.stderr)
        return 2
    summary = {k: v for k, v in result.items() if k != "rows"}
    print(json.dumps(summary, indent=2, sort_keys=True, default=str,
                     allow_nan=False))
    resolved = sum(v["wins"] + v["losses"]
                   for v in result["per_direction"].values())
    if not result["samples"] or not resolved:
        # Zero evidence: rc3 and the prior report stays intact
        # (it used to be overwritten, then rc3).
        print("INCONCLUSIVE: no resolved evidence samples",
              file=sys.stderr)
        return 3
    if args.out is not None:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
        args.out.write_text(json.dumps(
            result, indent=2, sort_keys=True, default=str,
            allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
