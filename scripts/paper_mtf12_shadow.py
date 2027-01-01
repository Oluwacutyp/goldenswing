"""Paper-shadow runner for the multi-TF structural engine ($12).

Replays closed bars through the multitf engine and journals each
completed shadow trade to a SEPARATE journal file. It never touches
the live paper loop's journal (data/trade_journal.jsonl) or its
state (data/paper_state/) unless the caller explicitly passes those
paths.

This is a replay/paper-shadow tool, not a live feed loop. Live
side-by-side paper (OANDA feed + separate state dir + cron) is the
next wiring step; it is NOT faked here.

Usage:
    python3 scripts/paper_mtf12_shadow.py --csv data/OANDA_XAU_USD_H1_20241001_20261012.csv --preset swing --balance 12 --journal data/mtf12_shadow_journal.jsonl
"""
from __future__ import annotations

import argparse
import math
import re as _re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.backtest.mtf12 import (  # noqa: E402
    build_tf_frames,
    load_ohlc_csv,
    run_mtf12_backtest,
)
from goldenswing.live.journal_lock import append_journal_record  # noqa: E402
from goldenswing.live.multitf import PAPER_START_BALANCE_12, PRESETS  # noqa: E402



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
    if not str(path).strip() or str(path).strip() in ("-", "--"):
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
            r"[+-]?[0-9]{1,18}", text):
        raise argparse.ArgumentTypeError(
            f"not a plain integer: {text!r}")
    return int(text)


def _strict_float(text):
    """Plain ASCII decimal only: float() also accepts nan/inf
    words, 1_0 and unicode digits; 1e999 overflows to inf."""
    if type(text) is not str or not _re.fullmatch(
            r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
            r"([eE][+-]?[0-9]{1,3})?", text):
        raise argparse.ArgumentTypeError(
            f"not a plain number: {text!r}")
    value = float(text)
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(
            f"not a finite number: {text!r}")
    return value



def run_shadow(*, csv_path: str | Path, preset: str = "swing",
               balance: float = PAPER_START_BALANCE_12,
               journal_path: str | Path) -> dict:
    """Replay CSV bars, journal each shadow trade, return summary.

    Journal records are type ``mtf12_shadow_paper``. Each carries the
    fractional-unit R, the OANDA 1-unit feasibility flag, and the
    $12 risk budget, so a reader can never mistake fractional
    measurement for OANDA-executable money.
    """
    if type(preset) is not str or preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}, choose from {sorted(PRESETS)}")
    if type(balance).__name__ not in ("int", "float"):
        raise ValueError(
            f"balance must be finite and positive (got {balance!r})")
    try:
        balance = float(balance)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(
            f"balance must be finite and positive (got {balance!r})"
        ) from exc
    if not math.isfinite(balance) or not 0 < balance <= 1e9:
        # NaN/huge/lying balance ran the shadow book on
        # fabricated money; 1e308 risk_money overflowed.
        raise ValueError(
            f"balance must be finite in (0, 1e9] (got {balance!r})")
    _journal = Path(journal_path)
    _refusal = _out_refusal(_journal)
    if _refusal is not None:
        raise ValueError(_refusal)
    _csv = Path(csv_path)
    _csv_abs = _csv if _csv.is_absolute() else Path.cwd() / _csv
    if str(_csv).strip() in ("-", "--") or _csv.is_symlink() \
            or any(a.is_symlink() for a in _csv_abs.parents) \
            or (_csv.exists() and not _csv.is_file()):
        raise ValueError(f"{csv_path}: symlinked/non-regular input")
    try:
        if _journal.exists() and _csv.exists() \
                and _journal.samefile(_csv):
            raise ValueError("journal aliases the input CSV")
    except OSError:
        pass
    df = load_ohlc_csv(csv_path)
    from goldenswing.backtest.mtf12 import infer_tf
    frames = build_tf_frames({infer_tf(df): df}, PRESETS[preset])
    result = run_mtf12_backtest(frames, PRESETS[preset], start_balance=balance)
    journal_path = str(journal_path)
    seqs = []
    _records = []
    for t in result["trades"]:
        record = {
            "v": 1,
            "type": "mtf12_shadow_paper",
            "preset": preset,
            "direction": t["direction"],
            "entry": t["entry"],
            "stop": t["stop"],
            "exit": t["exit_price"],
            "exit_reason": t["exit_reason"],
            "r_net": t["r_net"],
            "fractional_units": t["fractional_units"],
            "oanda_1unit_feasible": t["oanda_1unit_feasible"],
            "session": t["session"],
            "regime": t["regime"],
            "start_balance": balance,
            "risk_money": balance * 0.01,
        }
        # Stamp-validate every record before appending
        # any: a refusal mid-loop must not half-write.
        _records.append(_reg_basis.stamp_registry_row(
            "paper_mtf12_shadow.py", record))
    for record in _records:
        seqs.append(append_journal_record(journal_path, record))
    summary = {
        "preset": preset,
        "balance": balance,
        "trades": result["summary"]["total_trades"],
        "total_R": result["summary"]["total_R"],
        "dollar_pnl_fractional": result["summary"]["dollar_pnl"],
        "feasible_trades": result["feasible_1unit"]["total_trades"],
        "journal_path": journal_path,
        "journal_seqs": seqs,
    }
    return _reg_basis.stamp_result_basis(
        "paper_mtf12_shadow.py", summary)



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
        description="MTF12 $12 paper-shadow replay",
        allow_abbrev=False)
    ap.add_argument("--csv", required=True)
    ap.add_argument("--preset", default="swing", choices=sorted(PRESETS))
    ap.add_argument("--balance", type=_strict_float, default=PAPER_START_BALANCE_12)
    ap.add_argument("--journal", default="data/mtf12_shadow_journal.jsonl")
    # Argparse refusal raises SystemExit(2) (scripts7b neighbour
    # contract, cf. paper_live): a returned 2 from a library
    # call read as a handled refusal the CLI never stated.
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        raise SystemExit(_code)
    try:
        summary = run_shadow(csv_path=args.csv, preset=args.preset,
                             balance=args.balance,
                             journal_path=args.journal)
    except (ValueError, OSError) as exc:
        print(f"refused: {exc}")
        return 2
    for k, v in summary.items():
        print(f"{k}: {v}")
    if not summary.get("trades"):
        print("INCONCLUSIVE: zero shadow trades")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
