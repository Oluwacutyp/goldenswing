"""Backtest result export for Telegram.

A backtest result is a file + a concise summary, never a silent
write and never an unbounded text dump.  :func:`summarize` computes
trades / win% / total R / PF / MaxDD / period from a list of trade
rows (each with ``r_net`` and ``pnl``).  :func:`write_report`
writes a markdown report file.  :func:`chunk_text` splits long
summaries into Telegram-sized chunks (4096 chars) so the bot can
send them without truncation — its implementation lives in
:func:`goldenswing.alerts.markup.split_text` (WS1-P7: markup is
the one splitting authority; this module keeps the public name).
The owner drops the exported file back to Muse for review — the
file is the contract, the chat summary is only a pointer.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from numbers import Real
from pathlib import Path

TELEGRAM_MESSAGE_LIMIT = 4096


def _finite(v, what: str) -> float:
    """Exact finite measurement or ValueError: bool/str/NaN/inf is
    corrupt, never coerced into a valid exported trade."""
    if isinstance(v, bool) or not isinstance(v, Real):
        raise ValueError(f"{what} must be a finite number, got {v!r}")  # noqa: TRY004 - domain validation
    try:
        f = float(v)
    except OverflowError:
        raise ValueError(f"{what} must be finite, got {v!r}") from None
    if not math.isfinite(f):
        raise ValueError(f"{what} must be finite, got {v!r}")
    return f


def _rows(trades) -> list[dict]:
    if not isinstance(trades, (list, tuple)):
        raise ValueError("trades must be a list of trade rows")  # noqa: TRY004 - domain validation
    rows = []
    for t in trades:
        if not isinstance(t, dict):
            raise ValueError(f"trade row must be a dict, got {t!r}")  # noqa: TRY004 - domain validation
        rows.append(dict(t))  # snapshot: no aliasing the caller
    return rows


def summarize(trades: list[dict], *, period: str = "",
              d1_bars: int | None = None,
              d1_stale: bool = False) -> dict:
    """Summarise trade rows.  Honest about D1 coverage: if D1 bars
    are insufficient/stale, ``d1_coverage_ok`` is False and the
    summary says so — never claim a clean backtest on stale data.
    Corrupt rows (missing/bool/string/NaN/inf r_net or pnl) raise:
    an export must never present them as valid trades, and a
    missing r_net is never fabricated as 0R."""
    rows = _rows(trades)
    if not isinstance(period, str):
        raise ValueError("period must be a string")  # noqa: TRY004 - domain validation
    if d1_bars is not None and (isinstance(d1_bars, bool)
                                or not isinstance(d1_bars, int)
                                or d1_bars < 0):
        raise ValueError(f"d1_bars must be a count or None, "
                         f"got {d1_bars!r}")
    if not isinstance(d1_stale, bool):
        raise ValueError("d1_stale must be a bool")  # noqa: TRY004 - domain validation
    rs = [_finite(t.get("r_net"), "r_net") for t in rows]
    pnls = [None if t.get("pnl") is None
            else _finite(t["pnl"], "pnl") for t in rows]
    wins = [r for r in rs if r > 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(r for r in rs if r <= 0))
    # MaxDD in R: worst peak-to-trough of the cumulative R curve.
    peak = 0.0
    maxdd = 0.0
    running = 0.0
    for r in rs:
        running += r
        peak = max(peak, running)
        maxdd = max(maxdd, peak - running)
    out = {
        "trades": len(rs),
        "win_rate_pct": (100.0 * len(wins) / len(rs)) if rs else 0.0,
        "total_r": sum(rs),
        "avg_r": (sum(rs) / len(rs)) if rs else 0.0,
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0
        else (float("inf") if gross_win > 0 else 0.0),
        "max_drawdown_r": maxdd,
        "total_pnl": sum(p for p in pnls if p is not None),
        "pnl_unknown": sum(1 for p in pnls if p is None),
        "period": period,
        "d1_bars": d1_bars,
        "d1_stale": d1_stale,
        "d1_coverage_ok": (not d1_stale)
        and (d1_bars is None or d1_bars >= 2),
    }
    # Finite inputs can still overflow in aggregate (1e308 + 1e308):
    # an inf total is corrupt, not a result.  PF inf alone is the
    # documented no-losses convention.
    for k, v in out.items():
        if k != "profit_factor" and isinstance(v, float) \
                and not math.isfinite(v):
            raise ValueError(f"summary {k} overflowed: {v!r}")
    if out["profit_factor"] != float("inf") \
            and not math.isfinite(out["profit_factor"]):
        raise ValueError("summary profit_factor is not finite")
    return out


def format_summary(summary: dict) -> str:
    if not isinstance(summary, dict):
        raise ValueError("summary must be a dict")  # noqa: TRY004 - domain validation
    for k in ("win_rate_pct", "total_r", "avg_r", "max_drawdown_r",
              "total_pnl"):
        _finite(summary.get(k), k)
    pf = summary.get("profit_factor")
    if pf != float("inf"):
        _finite(pf, "profit_factor")
    if isinstance(summary.get("trades"), bool) \
            or not isinstance(summary.get("trades"), int) \
            or summary["trades"] < 0:
        raise ValueError("summary trades must be a count")
    lines = [
        "GoldenSwing backtest",
        f"period: {summary.get('period') or '(unspecified)'}",
        f"trades: {summary['trades']}",
        f"win%: {summary['win_rate_pct']:.1f}%",
        f"total R: {summary['total_r']:+.2f}R",
        f"avg R: {summary['avg_r']:+.2f}R",
        f"profit factor: {summary['profit_factor']:.2f}"
        if summary['profit_factor'] != float('inf') else "profit factor: inf",
        f"max drawdown: {summary['max_drawdown_r']:.2f}R",
        f"total PnL: {summary['total_pnl']:+.2f}"
        + (f" (+{summary['pnl_unknown']} PnL unknown, excluded)"
           if summary.get("pnl_unknown") else ""),
    ]
    if summary.get("d1_bars") is not None:
        lines.append(f"D1 bars: {summary['d1_bars']}")
    if not summary.get("d1_coverage_ok", True):
        lines.append("WARNING: D1 coverage insufficient/stale — "
                     "backtest is NOT clean, do not promote on it.")
    return "\n".join(lines)


def _one_line(v) -> str:
    return " ".join(str(v).splitlines()).strip()


def write_report(trades: list[dict], path: str | Path, *,
                 period: str = "", d1_bars: int | None = None,
                 d1_stale: bool = False) -> tuple[Path, dict]:
    """Write a markdown backtest report.  Returns (path, summary).

    Empty export raises (never a success file with zero trades), a
    symlink target is refused (never write through it), and the
    write is atomic (temp + replace): a partial write never
    replaces a complete report or claims completeness."""
    rows = _rows(trades)
    if not rows:
        raise ValueError("no trades to export — empty report refused")
    if isinstance(path, bool) or not isinstance(path, (str, Path)) \
            or (isinstance(path, str) and not path.strip()):
        raise ValueError(f"report path must be a path, got {path!r}")
    path = Path(path)
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"report path {path} is a symlink/directory")
    summary = summarize(rows, period=period, d1_bars=d1_bars,
                        d1_stale=d1_stale)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():  # planted while the parent was made
        raise ValueError(f"report path {path} is a symlink")
    lines = ["# GoldenSwing backtest report", "",
             f"period: {_one_line(period) or '(unspecified)'}", "",
             "## Summary", "", format_summary(summary), "",
             "## Trades", ""]
    for i, trade in enumerate(rows, 1):
        pnl = trade.get("pnl")
        pnl_text = ("unknown" if pnl is None
                    else f"{_finite(pnl, 'pnl'):+.2f}")
        lines.append(
            f"{i}. {_one_line(trade.get('playbook', '?'))} "
            f"{_one_line(trade.get('direction', ''))} "
            f"r={_finite(trade.get('r_net'), 'r_net'):+.2f}R "
            f"pnl={pnl_text} "
            f"({_one_line(trade.get('reason', ''))})")
    # Strict JSON: PF inf is the string "inf", never the invalid
    # Infinity literal; allow_nan=False refuses anything else.
    raw_summary = dict(summary)
    if raw_summary["profit_factor"] == float("inf"):
        raw_summary["profit_factor"] = "inf"
    lines += ["", "## Raw", "", "```json",
              json.dumps({"summary": raw_summary, "trades": rows},
                         indent=2, default=str, allow_nan=False),
              "```", ""]
    text = "\n".join(lines)
    fd, tmp = tempfile.mkstemp(dir=path.parent,
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.is_symlink():
            raise ValueError(f"report path {path} is a symlink")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path, summary


def chunk_text(text: str, limit: int = TELEGRAM_MESSAGE_LIMIT) -> list[str]:
    """Split ``text`` into Telegram-sized chunks on line boundaries.

    Delegates to :func:`goldenswing.alerts.markup.split_text` —
    one splitting authority for Telegram-bound output
    (``render_messages`` for HTML surfaces, ``split_text`` for
    plain text).  Behavior is unchanged: lossless chunks of at
    most ``limit`` chars, split on line boundaries, with a single
    over-long line hard-split into limit-sized pieces.
    """
    from goldenswing.alerts.markup import split_text
    return split_text(text, limit)
