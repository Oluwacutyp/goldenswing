#!/usr/bin/env python3
"""No-lookahead tick replay for GoldenSwing Hot Scalp (research only).

Input candle CSVs must be stamped with candle OPEN times in UTC and contain
open/high/low/close; volume is optional. Tick CSV must contain timestamp/time,
bid and ask. This runner never connects to MT5 and never sends orders.
"""
from __future__ import annotations

import argparse
import json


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


def _strict_loads(text):
    """JSON refusing duplicate keys / non-finite numbers.

    Duplicate keys read last-wins: a row stating
    row_basis_applies true then false skipped the
    append-basis check, a checkpoint manifest stating
    format 999 then 1 resumed, and a publish receipt
    stating a foreign dir hash then the matching one
    chained.  Ambiguous or non-finite input is
    malformed, named generically.
    """
    def _no_dupes(pairs):
        doc = {}
        for key, value in pairs:
            if key in doc:
                raise ValueError("duplicate JSON key")
            doc[key] = value
        return doc

    def _no_constant(_name):
        raise ValueError("non-finite JSON constant")

    def _bounded_float(token):
        # 1e999 mints inf without spelling Infinity.
        value = float(token)
        if value - value != 0:
            raise ValueError("non-finite JSON number")
        return value

    def _bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("JSON integer out of range")
        return int(token)

    return _no_lone_surrogates(json.loads(text, object_pairs_hook=_no_dupes,
                      parse_constant=_no_constant,
                      parse_float=_bounded_float,
                      parse_int=_bounded_int))
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from goldenswing.live.hot_scalp import HotScalpConfig, HotScalpResearchEngine
from goldenswing.live.setup_store import SetupStore

TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "H1": 60}

# Row basis stamping (counts/hot-scalp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _refuse_legacy_append(output_path, basis=None):
    """Appending onto legacy/mixed-basis JSONL mixes
    bases in one file: every existing line must carry
    exactly the basis being appended (or be named
    basis-inapplicable), else refuse by name. Re-run to
    a fresh file, never relabel legacy rows."""
    fields = _reg_basis.registry_fields(
        "replay_hot_scalp.py", basis=basis)
    try:
        with output_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    rec = _strict_loads(line)
                except ValueError:
                    raise ValueError(
                        f"{output_path}: existing JSONL "
                        "is corrupt; refusing to append")
                if type(rec) is not dict:
                    raise ValueError(
                        f"{output_path}: existing JSONL "
                        "row is not a plain dict; "
                        "refusing to append")
                if rec.get("row_basis_applies") is False:
                    continue
                if any(rec.get(k) != v
                       for k, v in fields.items()):
                    raise ValueError(
                        f"{output_path}: existing JSONL "
                        "rows are legacy unstamped or "
                        "carry a different basis; "
                        "refusing to append stamped "
                        "rows (re-run to a fresh file)")
    except FileNotFoundError:
        return


def _check_max_ticks(max_ticks) -> None:
    if max_ticks is None:
        return
    if isinstance(max_ticks, bool) or not isinstance(max_ticks, int) \
            or max_ticks <= 0:
        # 0 used to mean "unlimited", a negative stopped after one
        # tick — refuse, never guess.
        raise ValueError(
            f"max_ticks must be a positive int, got {max_ticks!r}")


# ------------------------------------------------------------ live path
# The real promotion path: _evaluate_live_tick -> _run_hot_scalp ->
# _place_hot_scalp_candidate -> _judgment_authority (intended_tf="M5",
# route "hot_scalp_promotion") -> _place_live_order.  The executor and
# the account are fakes; the market data is real (see the decoder in
# the lane's verify dir).  Nothing here connects to MT5 or sends orders.


class _DemoFeed:
    """Demo account state for the order path's solvency/margin checks.

    The shared order path fails closed without an account (a
    candidate the room would refuse is refused at decision), so a
    tick-only harness must carry one.  Demo login 81800936 is the
    engine's own demo account (see test_judgment_core.py).
    """

    def __init__(self, balance: float = 10000.0):
        self._balance = float(balance)

    def account_state(self) -> dict:
        from goldenswing.feed.mt5 import TRADE_MODE_DEMO

        return {"balance": self._balance, "equity": self._balance,
                "margin": 0.0, "free_margin": self._balance,
                "currency": "USD", "login": 81800936,
                "leverage": 500, "trade_mode": TRADE_MODE_DEMO}


class _RecordingExecutor:
    """Fake executor that fills every order at the requested price
    and reports the position back under the runner's magic, so the
    promotion path's broker reconciliation can pass.  Same shape as
    tests/test_mt5_runner.py::FakeExecutor."""

    def __init__(self):
        self.orders: list[dict] = []
        self._ticket = 9000
        self._positions: list = []

    def symbol_spec(self, symbol):
        from goldenswing.execution.risk import gold_spec

        return gold_spec()

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def pending_orders(self, symbol=None):
        return []

    def cancel_pending(self, ticket):
        from goldenswing.execution.executor import OrderResult

        return OrderResult(True, ticket=ticket)

    def place_order(self, request):
        from goldenswing.execution.executor import OrderResult, Position

        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "symbol": request.symbol,
                            "direction": request.direction,
                            "volume": request.volume,
                            "entry": request.entry_ref,
                            "sl": request.stop_loss,
                            "tp": request.take_profit})
        self._positions.append(Position(
            ticket=self._ticket, symbol=request.symbol,
            direction=request.direction, volume=request.volume,
            entry_price=request.entry_ref, sl=request.stop_loss,
            tp=request.take_profit, magic=request.magic,
            alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref,
                           volume=request.volume)


def _output_refusal(store_path: Path, output_path: Path) -> None:
    for path, what in ((store_path, "store"), (output_path, "out")):
        absolute = path if path.is_absolute() \
            else Path.cwd() / path
        if path.is_symlink() or any(p.is_symlink()
                                    for p in absolute.parents):
            raise ValueError(f"--{what} {path} is/under a symlink")
        if path.exists() and (not path.is_file()
                              or path.stat().st_nlink > 1):
            raise ValueError(f"--{what} {path} is not a plain "
                             "regular file (FIFO/hardlink)")
    if store_path.resolve() == output_path.resolve():
        raise ValueError("--store and --out must differ")


def replay_live_path(*, symbol: str, ticks: pd.DataFrame,
                     frames: dict[str, pd.DataFrame],
                     store_path: Path, output_path: Path,
                     workdir: Path,
                     max_ticks: int | None = None) -> dict:
    """Drive the REAL Hot Scalp promotion path on real ticks.

    Per tick, the runner's stack carries only closed bars as of that
    tick (no lookahead — the as-of slices are recomputed once per
    minute, which is exactly when the closed-bar set can change).
    Returns a summary; every journal record is appended to the
    output JSONL.
    """
    _check_max_ticks(max_ticks)
    _output_refusal(store_path, output_path)
    if workdir.is_symlink() or (workdir.exists()
                                and not workdir.is_dir()):
        raise ValueError(f"--workdir {workdir} refused")
    if not len(ticks):
        raise ValueError("no ticks in window — nothing replayed")
    _future_cutoff = pd.Timestamp.now(tz="UTC") \
        + pd.Timedelta(minutes=5)
    if len(ticks[ticks["time"] > _future_cutoff]):
        raise ValueError("future-dated ticks cannot be history")
    from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
    from goldenswing.live.hierarchy import TimeframeStack
    from goldenswing.live.hot_scalp import HotScalpConfig, HotScalpResearchEngine

    workdir.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    cfg = MT5RunnerConfig(
        journal_path=workdir / "mt5_journal.jsonl",
        risk_state_path=workdir / "mt5_risk.json",
        kill_switch_path=workdir / "mt5_KILL",
        news_pause_enabled=False)
    executor = _RecordingExecutor()
    runner = MT5Runner(cfg, feed=_DemoFeed(), executor=executor)
    runner._stack = TimeframeStack.from_frames(
        {tf: frames[tf].iloc[:0] for tf in ("H1", "M5", "M15", "M1")})
    runner._hot_scalp = HotScalpResearchEngine(
        SetupStore(store_path), HotScalpConfig(enabled=True),
        instance_id="live-path-replay")
    stats: dict = {}
    processed = 0
    last_minute: pd.Timestamp | None = None
    for row in ticks.itertuples(index=False):
        now = pd.Timestamp(row.time)
        minute = now.floor("min")
        if minute != last_minute:
            last_minute = minute
            asof = {tf: _closed_asof(frames[tf], tf, now)
                    for tf in ("M1", "M5", "M15", "H1")}
            runner._stack.frames = {
                tf: asof[tf] for tf in ("H1", "M5", "M15", "M1")}
        tick = {"time": now, "bid": float(row.bid),
                "ask": float(row.ask),
                "mid": (float(row.bid) + float(row.ask)) / 2.0,
                "tick_volume": 1.0}
        runner._last_tick = dict(tick)
        runner._evaluate_live_tick(tick, stats)
        processed += 1
        if max_ticks is not None and processed >= max_ticks:
            break
    records = runner.journal.records()
    _refuse_legacy_append(output_path)
    stamped_records = [
        _reg_basis.stamp_registry_row(
            "replay_hot_scalp.py", rec)
        if type(rec) is dict
        and rec.get("type") == "close"
        else {**rec, "row_basis_applies": False}
        if type(rec) is dict else rec
        for rec in records]
    with output_path.open("a", encoding="utf-8") as out:
        for rec in stamped_records:
            out.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
    candidates = [r for r in records
                  if r.get("type") == "hot_scalp_event"
                  and r.get("event") == "candidate"]
    chains = [r for r in records if r.get("type") == "candidate_chain"]
    judged = [c for c in chains if c.get("stage") == "judgment"]
    filled = [c for c in chains if c.get("stage") == "execution"
              and c.get("execution_status") == "filled"]
    return {"symbol": symbol, "ticks_processed": processed,
            "tick_first": (str(ticks["time"].iloc[0])
                           if len(ticks) else None),
            "tick_last": (str(ticks["time"].iloc[-1])
                          if len(ticks) else None),
            "candidates": len(candidates),
            "candidate_directions": {
                "long": sum(1 for c in candidates
                            if (c.get("details") or {}).get("direction") == 1),
                "short": sum(1 for c in candidates
                             if (c.get("details") or {}).get("direction") == -1)},
            "candidate_strategies": sorted({
                str((c.get("details") or {}).get("strategy"))
                for c in candidates}),
            "judgment_evaluated": len(judged),
            "judgment_refused": sum(
                1 for c in judged
                if c.get("execution_status") == "refused"),
            "orders_placed": len(executor.orders),
            "orders": _reg_basis.stamp_registry_rows(
                "replay_hot_scalp.py",
                [{"ticket": o["ticket"],
                  "direction": o["direction"],
                  "entry": o["entry"], "sl": o["sl"],
                  "tp": o["tp"]}
                 for o in executor.orders]),
            "fills_reconciled": len(filled),
            "execution_authority": "live-path-replay",
            "row_basis": (
                _reg_basis.registry_fields(
                    "replay_hot_scalp.py")
                if any(type(r) is dict
                       and r.get("type") == "close"
                       for r in records) else None),
            "output_path": str(output_path),
            "store_path": str(store_path)}


def _input_refusal(path: Path) -> None:
    if path.is_symlink() or (path.exists()
                             and not path.is_file()):
        raise ValueError(f"{path}: not a regular file "
                         "(symlink/FIFO refused)")


def _time_column(columns) -> str:
    aliases = ("timestamp", "time", "datetime", "date", "ts")
    names = [str(c).strip().lower() for c in columns]
    if len(names) != len(set(names)):
        # Respelled duplicate columns (open/Open): last-wins
        # silently chose one series over the other.
        raise ValueError("duplicate/respelled columns")
    lowered = {str(c).strip().lower(): str(c) for c in columns}
    for name in aliases:
        if name in lowered:
            return lowered[name]
    raise ValueError("CSV needs a timestamp/time/datetime/date/ts column")


def _read_frame(path: Path, tf: str) -> pd.DataFrame:
    _input_refusal(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    df = pd.read_csv(path)
    tcol = _time_column(df.columns)
    df.index = pd.to_datetime(df.pop(tcol), utc=True, errors="raise",
                              format="mixed")
    df.index.name = "time"
    lowered = {str(c).strip().lower(): str(c) for c in df.columns}
    # scripts9b: duplicate header mangled to close.1 / secret
    # extra column rode along beside the honest series.
    if not set(lowered) <= {"open", "high", "low", "close",
                            "volume", "real_volume", "spread"}:
        raise ValueError(f"{path}: duplicate/extra columns")
    missing = [c for c in ("open", "high", "low", "close") if c not in lowered]
    if missing:
        raise ValueError(f"{path}: missing OHLC columns {missing}")
    df = df.rename(columns={lowered[k]: k for k in ("open", "high", "low", "close")})
    if "volume" not in df.columns:
        df["volume"] = 0.0
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="raise")
    if df.index.has_duplicates:
        raise ValueError(f"{path}: duplicate timestamps")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{path}: timestamps not increasing "
                         "(shuffled export is lookahead)")
    if not len(df):
        raise ValueError(f"{path}: contains no candles")
    import math as _math
    for col in ("open", "high", "low", "close", "volume"):
        vals = df[col]
        if not vals.map(lambda v: type(v).__module__ in
                        ("builtins", "numpy")
                        and _math.isfinite(float(v))).all():
            raise ValueError(f"{path}: non-finite {col} values")
    if (df[["open", "high", "low", "close"]] < 50).any().any() \
            or (df[["open", "high", "low", "close"]] > 20000).any().any() \
            or (df["volume"] < 0).any():
        # scripts9b: foreign-scale tape is not gold.
        raise ValueError(f"{path}: non-positive price / "
                         "negative volume")
    # Explicitly reject impossible or malformed bars instead of training on them.
    if ((df["high"] < df[["open", "close", "low"]].max(axis=1)) |
            (df["low"] > df[["open", "close", "high"]].min(axis=1))).any():
        raise ValueError(f"{path}: contains invalid OHLC ranges")
    # scripts9b: bars of another timeframe wearing this tf.
    if tf not in TF_MINUTES:
        raise ValueError(f"unknown timeframe {tf!r}")
    _steps = sorted(
        v / 60.0 for v in df.index.to_series().diff(
        ).dt.total_seconds().dropna())
    if len(_steps) >= 19 and (_steps[0] < TF_MINUTES[tf] or (
            _steps[len(_steps) // 2] if len(_steps) % 2 else
            (_steps[len(_steps) // 2 - 1]
             + _steps[len(_steps) // 2]) / 2) != TF_MINUTES[tf]):
        raise ValueError(f"{path}: wrong-spacing bars for {tf}")
    return df


def _read_ticks(path: Path) -> pd.DataFrame:
    _input_refusal(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    df = pd.read_csv(path)
    tcol = _time_column(df.columns)
    lower = {str(c).strip().lower(): str(c) for c in df.columns}
    # scripts9b: duplicate bid mangled to bid.1 / extra column.
    if not set(lower) <= {"bid", "ask", "volume", "time",
                            "timestamp", "datetime", "date", "ts"}:
        raise ValueError(f"{path}: duplicate/extra tick columns")
    for col in ("bid", "ask"):
        if col not in lower:
            raise ValueError(f"{path}: missing {col} column")
    df["time"] = pd.to_datetime(df.pop(tcol), utc=True, errors="raise",
                                format="mixed")
    df["bid"] = pd.to_numeric(df[lower["bid"]], errors="raise")
    df["ask"] = pd.to_numeric(df[lower["ask"]], errors="raise")
    if df["time"].duplicated().any():
        raise ValueError(f"{path}: duplicate tick timestamps")
    if not df["time"].is_monotonic_increasing:
        raise ValueError(f"{path}: tick timestamps not increasing")
    import math as _math
    # scripts9b: gold scale + sane spread (ask 100 over bid
    # is not a gold tick, whatever the timestamps say).
    sound = df["bid"].map(_math.isfinite) \
        & df["ask"].map(_math.isfinite) \
        & (df["bid"] >= 50) & (df["ask"] <= 20000) \
        & (df["ask"] >= df["bid"]) \
        & ((df["ask"] - df["bid"]) <= 10)
    if not sound.all():
        # Censoring corrupt rows silently rewrites the tick
        # history the replay claims to have consumed.
        raise ValueError(
            f"{path}: {int((~sound).sum())} corrupt tick row(s) "
            "(non-finite / non-positive / crossed)")
    if not len(df):
        raise ValueError(f"{path}: no valid bid/ask ticks")
    return df[["time", "bid", "ask"]].reset_index(drop=True)


def _closed_asof(frame: pd.DataFrame, tf: str, now: pd.Timestamp,
                 max_rows: int = 3000) -> pd.DataFrame:
    """Only expose candles whose open + timeframe <= current tick time."""
    cutoff = now - pd.Timedelta(minutes=TF_MINUTES[tf])
    end = int(frame.index.searchsorted(cutoff, side="right"))
    return frame.iloc[max(0, end - max_rows):end]


def replay(*, symbol: str, ticks: pd.DataFrame, frames: dict[str, pd.DataFrame],
           store_path: Path, output_path: Path, max_ticks: int | None = None) -> dict:
    _check_max_ticks(max_ticks)
    _output_refusal(store_path, output_path)
    if not len(ticks):
        raise ValueError("no ticks in window — nothing replayed")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    # Step 3 (clock provenance): ticks stamped in the future are
    # impossible history.  The 2026-10-26 harvests carried tick
    # files stamped AFTER their harvest times — quarantined from
    # training/replay.  Fail closed instead of replaying them; a
    # small tolerance covers broker/local clock skew.
    _future_cutoff = pd.Timestamp.now(tz="UTC") + pd.Timedelta(minutes=5)
    future = ticks[ticks["time"] > _future_cutoff]
    if len(future):
        raise ValueError(
            f"refusing {len(future)} future-dated tick(s) "
            f"(first {future['time'].iloc[0]}, "
            f"last {future['time'].iloc[-1]}; wall now "
            f"{pd.Timestamp.now(tz='UTC')}) — ticks stamped after "
            f"the present cannot be history; check clock provenance")
    engine = HotScalpResearchEngine(
        SetupStore(store_path), HotScalpConfig(enabled=True),
        instance_id="historical-shadow-replay")
    counts: dict[str, int] = {}
    processed = 0
    _refuse_legacy_append(
        output_path, basis="shadow_events")
    _lines = []
    if True:
        for row in ticks.itertuples(index=False):
            now = pd.Timestamp(row.time)
            available = {tf: _closed_asof(frame, tf, now)
                         for tf, frame in frames.items()}
            tick = {"time": now.isoformat(), "bid": float(row.bid),
                    "ask": float(row.ask), "mid": (float(row.bid) + float(row.ask)) / 2.0}
            events = engine.on_tick(symbol=symbol, tick=tick, frames=available, now=now)
            for event in events:
                event_name = str(event.get("event", "unknown"))
                counts[event_name] = counts.get(event_name, 0) + 1
                if type(event) is not dict:
                    raise ValueError(
                        "shadow event is not a plain "
                        "dict: refusing to stamp it")
                stamped_event = (
                    _reg_basis.stamp_registry_row(
                        "replay_hot_scalp.py", event,
                        basis="shadow_events"))
                _lines.append(json.dumps(
                    _reg_basis.stamp_registry_row(
                        "replay_hot_scalp.py",
                        {"timestamp": now.isoformat(),
                         "symbol": symbol,
                         "execution_authority":
                             "shadow_only",
                         "event": stamped_event},
                        basis="shadow_events"),
                    sort_keys=True, default=str) + "\n")
            processed += 1
            if max_ticks is not None and processed >= max_ticks:
                break
    with output_path.open("a", encoding="utf-8") as out:
        out.writelines(_lines)
    return {"symbol": symbol, "ticks_processed": processed,
            "event_counts": counts, "output_path": str(output_path),
            "store_path": str(store_path), "execution_authority": "shadow_only",
            "row_basis": (
                _reg_basis.registry_fields(
                    "replay_hot_scalp.py",
                    basis="shadow_events")
                if _lines else None),
            "tick_first": (str(ticks["time"].iloc[0])
                           if len(ticks) else None),
            "tick_last": (str(ticks["time"].iloc[-1])
                          if len(ticks) else None)}




def _ascii_int(text):
    """CLI int, ASCII spelling only: int() also accepts unicode
    digits and underscores (scripts7c)."""
    body = text[1:] if text[:1] in ("+", "-") else text
    if not body or len(body) > 18 or not all(
            "0" <= c <= "9" for c in body):
        raise argparse.ArgumentTypeError(
            f"not an ASCII integer: {text!r}")
    return int(text)


def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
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
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile19)."""
    if argv is None:
        tokens = list(sys.argv[1:])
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
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--symbol', '--m1', '--m5', '--m15', '--h1', '--ticks', '--store', '--out', '--workdir', '--live-path', '--tick-start', '--tick-end', '--max-ticks')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--m1", type=Path, required=True)
    parser.add_argument("--m5", type=Path, required=True)
    parser.add_argument("--m15", type=Path, required=True)
    parser.add_argument("--h1", type=Path,
                        help="H1 frame (required with --live-path)")
    parser.add_argument("--ticks", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True,
                        help="SQLite state path; use a fresh file for a clean replay")
    parser.add_argument("--out", type=Path, required=True,
                        help="JSONL event output (appended, not overwritten)")
    parser.add_argument("--workdir", type=Path,
                        help="runner workdir (journal/risk/kill paths; "
                             "required with --live-path)")
    parser.add_argument("--live-path", action="store_true",
                        help="drive the REAL promotion path "
                             "(_evaluate_live_tick -> _run_hot_scalp -> "
                             "_place_hot_scalp_candidate -> judgment -> "
                             "_place_live_order) with a recording fake "
                             "executor, instead of the research engine")
    parser.add_argument("--tick-start", type=str,
                        help="only ticks at/after this UTC timestamp")
    parser.add_argument("--tick-end", type=str,
                        help="only ticks before this UTC timestamp")
    parser.add_argument("--max-ticks", type=_ascii_int)
    args = parser.parse_args(_argv_guard(parser, argv))
    if type(args.symbol) is not str or not args.symbol.strip() \
            or not args.symbol.isascii() \
            or not all(c.isalnum() or c in "._-" for c in args.symbol):
        print("--symbol must be a plain ASCII symbol",
              file=sys.stderr)
        return 2
    for _flag, _val in (("--tick-start", args.tick_start),
                        ("--tick-end", args.tick_end)):
        if _val is not None and not _val.strip():
            print(f"{_flag} must not be blank", file=sys.stderr)
            return 2
    if not args.live_path and (args.h1 is not None
                               or args.workdir is not None):
        print("--h1/--workdir without --live-path do nothing; "
              "refusing", file=sys.stderr)
        return 2
    try:
        _check_max_ticks(args.max_ticks)
    except ValueError as exc:
        print(f"replay refused: {exc}", file=sys.stderr)
        return 2
    try:
        frames = {"M1": _read_frame(args.m1, "M1"),
                  "M5": _read_frame(args.m5, "M5"),
                  "M15": _read_frame(args.m15, "M15")}
        ticks = _read_ticks(args.ticks)
        if args.tick_start:
            start = pd.Timestamp(args.tick_start, tz="UTC")
            ticks = ticks[ticks["time"] >= start]
        if args.tick_end:
            end = pd.Timestamp(args.tick_end, tz="UTC")
            ticks = ticks[ticks["time"] < end]
        if args.tick_start and args.tick_end \
                and pd.Timestamp(args.tick_start, tz="UTC") \
                >= pd.Timestamp(args.tick_end, tz="UTC"):
            print("--tick-start must be before --tick-end",
                  file=sys.stderr)
            return 2
        ticks = ticks.reset_index(drop=True)
        if not len(ticks):
            print("INCONCLUSIVE: tick window selects zero ticks")
            return 3
        if args.live_path:
            if args.h1 is None or args.workdir is None:
                raise ValueError(
                    "--live-path needs --h1 and --workdir")
            frames["H1"] = _read_frame(args.h1, "H1")
            result = replay_live_path(
                symbol=args.symbol, ticks=ticks, frames=frames,
                store_path=args.store, output_path=args.out,
                workdir=args.workdir, max_ticks=args.max_ticks)
        else:
            result = replay(symbol=args.symbol, ticks=ticks, frames=frames,
                            store_path=args.store, output_path=args.out,
                            max_ticks=args.max_ticks)
    except (OSError, ValueError, KeyError) as exc:
        print(f"replay refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
