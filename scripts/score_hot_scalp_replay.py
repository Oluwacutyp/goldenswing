"""Cost-inclusive outcome scoring for Hot Scalp replay output.

Reads candidate_shadow events (from scripts/replay_hot_scalp.py
output JSONL) plus a ticks CSV (time,bid,ask) and scores each
candidate on forward bid/ask touches:

- long: win when bid first reaches the target, loss when bid
  first reaches the structural stop;
- short: win when ask first reaches the target, loss when ask
  first reaches the structural stop.

R is measured from the SPREAD-ADJUSTED entry (long: mid +
spread/2, i.e. the ask actually paid; short: mid - spread/2), so
the score is net of the cost the candidate itself reported — not
a mid-price fantasy.  A candidate whose spread-adjusted entry
already sits beyond its stop is scored "invalid_entry" and kept
out of expectancy, not silently counted as a loss.

Expectancy is reported over RESOLVED candidates only (wins +
losses); open candidates (neither level touched within the
horizon) are counted separately.  This is measurement, never a
promotion: nothing here submits orders.
"""

from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

_os.environ.setdefault("PYTHONUTF8", "1")
_os.environ.setdefault("PYTHONIOENCODING", "utf-8:replace")
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import json
import math
from pathlib import Path

import pandas as pd



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _num(v) -> float | None:
    """Finite real number or None — strings/bools/lying float
    subclasses are corrupt, never coerced into prices."""
    if type(v).__module__ not in ("builtins", "numpy") \
            or type(v).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _clean_label(v) -> str:
    """Strategy label safe to print: exact str, one line, no
    ANSI/control/bidi, capped, secret-shaped redacted."""
    if type(v) is not str or not v.strip():
        return "unknown"
    lowered = v.lower()
    if any(w in lowered for w in (
            "token", "password", "secret", "api_key", "apikey",
            "bearer", "cookie", "session")):
        return "redacted"
    cleaned = "".join(
        c if c.isprintable() and c not in "\u202a\u202b\u202c"
        "\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"
        else "?" for c in v.strip())
    return cleaned[:64] or "unknown"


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


def _strict_loads(line: str):
    """JSON with duplicate keys / NaN / 1e999 / huge ints refused:
    json.loads last-wins a respelled duplicate direction and
    mints inf from 1e999 without spelling Infinity."""
    def no_dupes(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate key {k!r}")
            obj[k] = v
        return obj

    def bounded_float(text):
        v = float(text)
        if not math.isfinite(v):
            raise ValueError(f"non-finite number {text!r}")
        return v

    def bounded_int(text):
        if len(text.lstrip("-")) > 18:
            raise ValueError("integer too large")
        return int(text)

    return _no_lone_surrogates(json.loads(
        line, object_pairs_hook=no_dupes,
        parse_float=bounded_float, parse_int=bounded_int,
        parse_constant=lambda c: (_ for _ in ()).throw(
            ValueError(f"non-finite constant {c!r}"))))


def _ts(v):
    """Parsed Timestamp or None (junk / NaT / non-date types)."""
    if not isinstance(v, (str, pd.Timestamp)):
        return None
    try:
        ts = pd.Timestamp(v)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(ts) else ts


def score_candidates(candidates, ticks: pd.DataFrame,
                     horizon_minutes: float = 120.0) -> dict:
    """Score candidate dicts against forward ticks.

    ``candidates``: dicts with trigger_ts, direction,
    entry_reference, structural_stop, target_reference, spread
    (optional, default 0), strategy (optional), expiry_ts
    (optional).  ``ticks``: DataFrame with a DatetimeIndex and
    bid/ask columns, sorted ascending.
    """
    if _num(horizon_minutes) is None or horizon_minutes <= 0:
        raise ValueError(
            f"horizon_minutes must be finite and > 0, "
            f"got {horizon_minutes!r}")
    if not isinstance(ticks, pd.DataFrame) \
            or not {"bid", "ask"} <= set(ticks.columns) \
            or not isinstance(ticks.index, pd.DatetimeIndex):
        raise ValueError("ticks must be a DataFrame with a "
                         "DatetimeIndex and bid/ask columns")
    if ticks.columns.duplicated().any():
        raise ValueError("ticks carry duplicate columns")
    if ticks.index.has_duplicates:
        # Divergent quotes at one instant: first-touch order is
        # arbitrary, so the outcome would be minted by sort luck.
        raise ValueError("ticks carry duplicate timestamps")
    ticks = ticks.sort_index()
    # Corrupt ticks are absent: an inf bid used to mint a win, a
    # negative quote is not a market.
    bid = pd.to_numeric(ticks["bid"], errors="coerce")
    ask = pd.to_numeric(ticks["ask"], errors="coerce")
    sound = (bid.notna() & ask.notna()
             & (bid > 0) & (ask > 0) & (ask != float("inf"))
             & (bid != float("inf")) & (ask >= bid)
             & ticks.index.notna())
    # bool columns coerce to 0/1 prices: reject the dtype outright
    if ticks["bid"].dtype.kind == "b" or ticks["ask"].dtype.kind == "b":
        sound[:] = False
    ticks = ticks[sound].assign(bid=bid[sound], ask=ask[sound])
    per_strategy: dict[str, dict] = {}
    scored: list[dict] = []
    duplicates = 0
    _seen: set = set()

    def _bump(bucket: dict, outcome: str, r: float | None) -> None:
        bucket["candidates"] += 1
        if outcome == "win":
            bucket["wins"] += 1
            bucket["resolved"] += 1
            bucket["r_sum"] += float(r)
        elif outcome == "loss":
            bucket["losses"] += 1
            bucket["resolved"] += 1
            bucket["r_sum"] += float(r)
        elif outcome == "open":
            bucket["open"] += 1
        else:
            bucket["invalid_entry"] += 1

    for cand in candidates or []:
        if type(cand) is not dict:
            # A dict subclass can lie through .get between the
            # dedupe key and the scored fields.
            cand = {"_corrupt": type(cand).__name__}
        # Exact duplicate emissions count once: replaying the
        # same candidate 30x must not mint n=30 expectancy.
        try:
            _key = json.dumps(cand, sort_keys=True, default=str,
                              allow_nan=False)
        except (TypeError, ValueError):
            _key = repr(sorted(cand.items()))
        if _key in _seen:
            duplicates += 1
            continue
        _seen.add(_key)
        strategy = _clean_label(cand.get("strategy"))
        bucket = per_strategy.setdefault(
            strategy, {"candidates": 0, "wins": 0, "losses": 0,
                       "open": 0, "invalid_entry": 0, "resolved": 0,
                       "r_sum": 0.0})

        def _invalid(bucket=bucket, cand=cand):
            _bump(bucket, "invalid_entry", None)
            scored.append({**cand, "outcome": "invalid_entry",
                           "r": None})

        raw_dir = cand.get("direction")
        if type(raw_dir) is not int or raw_dir not in (1, -1):
            # direction 0 used to score as a short; 2/"1" likewise.
            _invalid()
            continue
        direction = int(raw_dir)
        entry = _num(cand.get("entry_reference"))
        stop = _num(cand.get("structural_stop"))
        target = _num(cand.get("target_reference"))
        spread = _num(cand["spread"]) if "spread" in cand else 0.0
        trigger = _ts(cand.get("trigger_ts"))
        if entry is None or stop is None or target is None \
                or spread is None or spread < 0 or trigger is None \
                or entry <= 0 or stop <= 0 or target <= 0:
            _invalid()
            continue
        eff_entry = entry + direction * spread / 2.0
        try:
            horizon_end = trigger + pd.Timedelta(
                minutes=float(horizon_minutes))
        except (TypeError, ValueError, OverflowError):
            _invalid()
            continue
        if "expiry_ts" in cand and cand.get("expiry_ts") is not None:
            expiry = _ts(cand.get("expiry_ts"))
            if expiry is None:
                # Junk expiry used to be ignored, scoring the
                # candidate over the full horizon it never had.
                _invalid()
                continue
            if expiry <= trigger:
                _invalid()
                continue
            try:
                horizon_end = min(horizon_end, expiry)
            except TypeError:
                _invalid()
                continue
        # Cost-inclusive validity: adjusted entry strictly between
        # stop and target.  A wrong-side target used to mint an
        # instant win via abs(reward).
        if direction > 0 and not stop < eff_entry < target:
            _invalid()
            continue
        if direction < 0 and not target < eff_entry < stop:
            _invalid()
            continue
        risk = abs(eff_entry - stop)
        reward = abs(target - eff_entry)
        if risk < 1e-6 or not math.isfinite(reward / risk) \
                or reward / risk > 1e6:
            # A sub-micro risk mints a million-R win from one
            # tick: corrupt geometry, not expectancy.
            _invalid()
            continue
        try:
            fwd = ticks[(ticks.index > trigger)
                        & (ticks.index <= horizon_end)]
        except TypeError:
            _invalid()
            continue
        outcome, r = "open", None
        for _, row in fwd.iterrows():
            bid_v, ask_v = float(row["bid"]), float(row["ask"])
            if direction > 0:
                if bid_v >= target:
                    outcome, r = "win", reward / risk
                    break
                if bid_v <= stop:
                    outcome, r = "loss", -1.0
                    break
            else:
                if ask_v <= target:
                    outcome, r = "win", reward / risk
                    break
                if ask_v >= stop:
                    outcome, r = "loss", -1.0
                    break
        _bump(bucket, outcome, r)
        scored.append({**cand, "outcome": outcome, "r": r})

    def _finish(bucket: dict) -> dict:
        resolved = bucket["resolved"]
        return {
            "candidates": bucket["candidates"],
            "wins": bucket["wins"], "losses": bucket["losses"],
            "open": bucket["open"],
            "invalid_entry": bucket["invalid_entry"],
            "resolved": resolved,
            "win_rate": (bucket["wins"] / resolved
                         if resolved else None),
            "expectancy_r": (bucket["r_sum"] / resolved
                             if resolved else None),
        }

    totals = {"candidates": 0, "wins": 0, "losses": 0, "open": 0,
              "invalid_entry": 0, "resolved": 0, "r_sum": 0.0}
    for bucket in per_strategy.values():
        for key in totals:
            totals[key] += bucket[key]
    return {
        "duplicates": duplicates,
        "totals": _finish(totals),
        "per_strategy": {name: _finish(bucket)
                         for name, bucket in sorted(per_strategy.items())},
        "scored": scored,
        "method": "bid/ask first-touch vs structural stop/target; "
                  "R from spread-adjusted entry; expectancy over "
                  "resolved candidates only",
    }




def _ascii_float(text):
    """CLI float, ASCII spelling only: float() also accepts
    unicode digits, underscores and nan/inf words (scripts7c)."""
    if not text.isascii() or "_" in text \
            or text.strip() != text or not text:
        raise argparse.ArgumentTypeError(
            f"not an ASCII number: {text!r}")
    try:
        return float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"not an ASCII number: {text!r}") from None


def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(_sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=_sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional/type
    echo and bare parse_args()/duplicate-only guard
    (hostile20)."""
    if argv is None:
        tokens = list(_sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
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


def main(argv: list[str] | None = None) -> int:
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=_sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--horizon-minutes',)):
        print('duplicate flag — refusing',
              file=_sys.stderr)
        return 2
    parser = _Parser(
        description="Score Hot Scalp replay candidates cost-inclusively.",
        allow_abbrev=False)
    parser.add_argument("replay_jsonl", type=Path)
    parser.add_argument("ticks_csv", type=Path)
    parser.add_argument("--horizon-minutes", type=_ascii_float, default=120.0)
    args = parser.parse_args(_argv_guard(parser, argv))
    if _num(args.horizon_minutes) is None \
            or not 0 < args.horizon_minutes <= 60 * 24 * 30:
        print("--horizon-minutes must be finite in (0, 43200], "
              f"got {args.horizon_minutes!r}")
        return 2
    for _path, _what in ((args.replay_jsonl, "replay file"),
                         (args.ticks_csv, "ticks file")):
        if _path.is_symlink() or (_path.exists()
                                  and not _path.is_file()):
            print(f"{_what} is not a regular file: {_path}")
            return 2
    candidates = []
    try:
        lines = args.replay_jsonl.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        # A cp1252/UTF-16 replay file (win9c) is a named
        # refusal, not a UnicodeDecodeError out of main.
        print(f"cannot read replay file: {exc}")
        return 2
    for lineno, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = _strict_loads(line)
        except ValueError:
            # A corrupt line used to be silently dropped — it
            # could be exactly the losing candidate.
            print(f"corrupt JSONL line {lineno} — refusing to "
                  f"score a censored replay")
            return 2
        event = row.get("event", row) if isinstance(row, dict) else None
        if isinstance(event, dict) and event.get("event") == "candidate_shadow":
            # Legacy unstamped candidate input is never
            # relabelled by scoring: exact shadow basis
            # required on the event itself.
            _shadow = _reg_basis.registry_fields(
                "replay_hot_scalp.py",
                basis="shadow_events")
            if any(event.get(k) != v
                   for k, v in _shadow.items()):
                print(f"line {lineno}: candidate_shadow "
                      "event is legacy unstamped or "
                      "wrong-basis; refusing to score "
                      "it into stamped totals")
                return 2
            candidates.append(event)
    if not candidates:
        print("no candidate_shadow events to score")
        return 2
    try:
        _header = args.ticks_csv.read_text(
            errors="replace", encoding="utf-8-sig").splitlines()
        if _header:
            _cols = [c.strip().lower()
                     for c in _header[0].split(",")]
            if len(_cols) != len(set(_cols)):
                print("ticks CSV carries duplicate columns")
                return 2
        ticks = pd.read_csv(args.ticks_csv, parse_dates=["time"])
        ticks = ticks.set_index("time").sort_index()
        result = score_candidates(candidates, ticks,
                                  horizon_minutes=args.horizon_minutes)
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot score: {exc}")
        return 2
    if not len(ticks):
        print("no ticks to score against")
        return 2
    result.pop("scored")
    try:
        result = _reg_basis.stamp_nested_basis(
            "score_hot_scalp_replay.py", result)
    except ValueError as exc:
        print(f"basis stamp refused: {exc}")
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, default=str,
                     allow_nan=False))
    if not result["totals"]["resolved"]:
        print("INCONCLUSIVE: no resolved candidates")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
