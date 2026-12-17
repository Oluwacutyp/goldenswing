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
import re
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

TELEGRAM_MESSAGE_LIMIT = 4096
#: Rendered magnitudes past this are corrupt, not measurements
#: (the reporting module's bound): a 1e308 R/PnL formats as a
#: 309-digit lie and poisons every aggregate it touches.
_MAX_ABS = 1e15
_MAX_COUNT = 10 ** 12


_SECRET_KEY_RE = re.compile(
    r"token|secret|password|passwd|api_?key|private_?key|"
    r"credential|authorization|bearer|session|cookie", re.IGNORECASE)
_SECRET_TEXT_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[_-]?key|"
    r"authorization|bearer)\s*[:=]\s*\S+")
_GOLD_SYMBOLS = {"XAUUSD", "XAUUSDM", "GOLD", "GC=F", "XAU"}
_EPSILON = 1e-12


def _canon_key(key: str) -> str:
    """Canonical key identity: NFKC + invisible/whitespace fold
    + casefold, so ``r_net `` / fullwidth / ``R_NET`` are the
    same key respelled, never a second column beside the first."""
    text = unicodedata.normalize("NFKC", str.__str__(key))
    text = "".join(ch for ch in text
                   if ch not in "\u200b\u200c\u200d\ufeff\u00ad")
    return " ".join(text.split()).casefold()


def _plain_number(v):
    """Stored numeric value of an exact int/float (or subclass):
    a lying subclass's __float__/__int__ never dresses a
    different measurement as the exported one."""
    if isinstance(v, bool):
        return None
    if isinstance(v, float):
        return float.__float__(v)
    if isinstance(v, int):
        try:
            return float(int.__int__(v))
        except OverflowError:
            return None
    return None


def _finite(v, what: str) -> float:
    """Exact finite measurement or ValueError: bool/str/NaN/inf
    and epsilon magnitudes are corrupt, never coerced into a
    valid exported trade (5e-324 R is not a win)."""
    f = _plain_number(v)
    if f is None or not math.isfinite(f) or abs(f) > _MAX_ABS \
            or (f != 0.0 and abs(f) < _EPSILON):
        raise ValueError(f"{what} must be finite and bounded, "
                         f"got {v!r}")
    return f


def _one_line(v) -> str:
    """One printable line, capped and secret-redacted: control/
    escape chars and backticks (code-fence forgery) never ride
    a label into the report, a token-shaped label never leaks,
    and a 100k label never floods it.  Stored text only."""
    raw = str.__str__(v) if isinstance(v, str) else str(v)
    raw = _SECRET_TEXT_RE.sub(r"\1=<redacted>", raw)
    text = "".join(
        ch if ch.isprintable() and ch not in "\u2028\u2029`"
        else " " for ch in raw)
    return " ".join(text.split())[:200]


def _refuse_symlinked_ancestors(path: Path) -> None:
    """Never write through a symlinked ancestor: the report must
    land where the caller named, not where a planted link points."""
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"report path {path} has symlinked ancestor "
                f"{ancestor}")


def _plain_snapshot(value, depth: int = 0, _seen=None):
    """Deep plain snapshot of a trade row's raw columns.

    Stored entries/values only (lying dict/list/str/number
    subclasses cannot validate one thing and export another),
    secret-named keys and respelled duplicate keys refuse, and
    the snapshot shares no mutable state with the caller, so
    nothing mutates between validation and write."""
    if depth > 8:
        raise ValueError("trade row nested too deep")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = str.__str__(value)
        if len(text) > 10000:
            raise ValueError("trade row string too long")
        return _SECRET_TEXT_RE.sub(r"\1=<redacted>", text)
    if isinstance(value, (int, float)):
        return _finite(value, "trade row value") \
            if isinstance(value, float) else _plain_int(value)
    if isinstance(value, dict):
        seen = set() if _seen is None else _seen
        if id(value) in seen:
            raise ValueError("trade row is circular")
        seen.add(id(value))
        try:
            out = {}
            canon_seen: set = set()
            for k, sub in dict.copy(value).items():
                if not isinstance(k, str):
                    raise ValueError(  # noqa: TRY004
                        f"trade row keys must be str, got {k!r}")
                key = str.__str__(k)
                canon = _canon_key(key)
                if canon in canon_seen:
                    raise ValueError(
                        f"trade row key {key!r} respells another key")
                canon_seen.add(canon)
                if _SECRET_KEY_RE.search(canon):
                    raise ValueError(
                        f"trade row carries secret-named key "
                        f"{key!r}; refusing to export it")
                out[key] = _plain_snapshot(sub, depth + 1, seen)
            return out
        finally:
            seen.discard(id(value))
    if isinstance(value, (list, tuple)):
        seen = set() if _seen is None else _seen
        if id(value) in seen:
            raise ValueError("trade row is circular")
        items = list.copy(value) if isinstance(value, list) \
            else tuple.__getitem__(value, slice(None))
        if len(items) > 10000:
            raise ValueError("trade row list too long")
        seen.add(id(value))
        try:
            return [_plain_snapshot(v, depth + 1, seen)
                    for v in items]
        finally:
            seen.discard(id(value))
    raise ValueError(
        f"trade row value is not exportable: {value!r}")


def _plain_int(v) -> int:
    plain = int.__int__(v)
    if abs(plain) > 10 ** 15:
        raise ValueError(f"trade row int out of band: {v!r}")
    return plain


def _check_row_truth(row: dict) -> None:
    """A future-dated or foreign-symbol row is not gold history."""
    for key in ("symbol", "instrument"):
        sym = row.get(key)
        if sym is not None and (
                not isinstance(sym, str)
                or _canon_key(sym).upper().replace(" ", "")
                not in _GOLD_SYMBOLS):
            raise ValueError(
                f"trade row {key} {sym!r} is not gold; "
                "refusing to export it as gold history")
    horizon = datetime.now(timezone.utc) + timedelta(days=1)
    for key in ("closed_ts", "opened_ts", "ts", "exit_ts"):
        raw = row.get(key)
        if isinstance(raw, str) and raw.strip():
            try:
                ts = datetime.fromisoformat(
                    raw.strip().replace("Z", "+00:00"))
            except ValueError:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts > horizon or ts.year < 1980:
                raise ValueError(
                    f"trade row {key} {raw!r} is not history")


def _rows(trades) -> list[dict]:
    if not isinstance(trades, (list, tuple)):
        raise ValueError("trades must be a list of trade rows")  # noqa: TRY004
    items = list.copy(trades) if isinstance(trades, list) \
        else tuple.__getitem__(trades, slice(None))
    rows = []
    seen_ids: set = set()
    for t in items:
        if not isinstance(t, dict):
            raise ValueError(f"trade row must be a dict, got {t!r}")  # noqa: TRY004
        row = _plain_snapshot(t)
        _check_row_truth(row)
        aid = row.get("alert_id")
        if aid is not None:
            if isinstance(aid, bool) \
                    or not isinstance(aid, (str, int, float)):
                raise ValueError(
                    f"trade alert_id {aid!r} is not a scalar id")
            key = _canon_key(str(aid))
            try:
                num = float(key)
                if num.is_integer() and abs(num) <= 10 ** 15:
                    key = str(int(num))
            except ValueError:
                pass
            if key in seen_ids:
                raise ValueError(
                    f"duplicate trade alert_id {aid!r} in export")
            seen_ids.add(key)
        rows.append(row)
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
    period = str.__str__(period)
    if d1_bars is not None:
        if isinstance(d1_bars, bool) \
                or not isinstance(d1_bars, int):
            raise ValueError(f"d1_bars must be a count or None, "
                             f"got {d1_bars!r}")
        d1_bars = int.__int__(d1_bars)
        if not 0 <= d1_bars <= _MAX_COUNT:
            raise ValueError(f"d1_bars must be a count or None, "
                             f"got {d1_bars!r}")
    if type(d1_stale) is not bool:
        raise ValueError("d1_stale must be a bool")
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
    # PF inf is ONLY the no-losses convention: a division that
    # overflowed (huge win / microscopic loss) or a finite PF
    # past the render bound is corrupt, not a result.
    if gross_loss > 0 and (out["profit_factor"] == float("inf")
                           or out["profit_factor"] > _MAX_ABS):
        raise ValueError("summary profit_factor overflowed")
    return out


def format_summary(summary: dict) -> str:
    """Render a summary, refusing an inconsistent one: a forged or
    corrupt dict (win% 999, avg R that is not total/trades, PF on
    the wrong side of 1 for the total, negative drawdown, counts
    that are not counts) is corrupt, never rendered as fact."""
    if not isinstance(summary, dict):
        raise ValueError("summary must be a dict")  # noqa: TRY004 - domain validation
    summary = dict.copy(summary)  # stored entries, never claimed
    values = {k: _finite(summary.get(k), k) for k in
              ("win_rate_pct", "total_r", "avg_r",
               "max_drawdown_r", "total_pnl")}
    pf = _plain_number(summary.get("profit_factor"))
    if pf != float("inf"):
        pf = _finite(pf, "profit_factor")
    if pf != float("inf") and pf > _MAX_ABS:
        raise ValueError("summary profit_factor out of band")
    trades = summary.get("trades")
    if isinstance(trades, bool) or not isinstance(trades, int):
        raise ValueError(  # noqa: TRY004 - domain validation
            "summary trades must be a count")
    trades = int.__int__(trades)
    if not 0 <= trades <= _MAX_COUNT:
        raise ValueError("summary trades must be a count")
    pnl_unknown = summary.get("pnl_unknown", 0)
    if isinstance(pnl_unknown, bool) \
            or not isinstance(pnl_unknown, int):
        raise ValueError(  # noqa: TRY004 - domain validation
            "summary pnl_unknown must be a count "
            "no larger than trades")
    pnl_unknown = int.__int__(pnl_unknown)
    if not 0 <= pnl_unknown <= trades:
        raise ValueError("summary pnl_unknown must be a count "
                         "no larger than trades")
    period = summary.get("period") or ""
    if isinstance(period, str):
        period = str.__str__(period)
    if not isinstance(period, str):
        raise ValueError("summary period must be a string")  # noqa: TRY004 - domain validation
    d1_bars = summary.get("d1_bars")
    if d1_bars is not None:
        if isinstance(d1_bars, bool) \
                or not isinstance(d1_bars, int):
            raise ValueError("summary d1_bars must be a count or None")
        d1_bars = int.__int__(d1_bars)
        if not 0 <= d1_bars <= _MAX_COUNT:
            raise ValueError("summary d1_bars must be a count or None")
    for flag in ("d1_stale", "d1_coverage_ok"):
        if flag in summary and type(summary[flag]) is not bool:
            raise ValueError(f"summary {flag} must be a bool")
    win_pct, total_r = values["win_rate_pct"], values["total_r"]
    tol = 1e-6 * max(1.0, abs(total_r))
    if not 0.0 <= win_pct <= 100.0:
        raise ValueError("summary win_rate_pct out of range")
    if values["max_drawdown_r"] < 0:
        raise ValueError("summary max_drawdown_r must be >= 0")
    if pf < 0:
        raise ValueError("summary profit_factor must be >= 0")
    if trades == 0:
        if any(values[k] != 0 for k in values) or pf != 0:
            raise ValueError("zero-trade summary must be all zero")
    else:
        if abs(values["avg_r"] - total_r / trades) > tol:
            raise ValueError("summary avg_r is not total_r/trades")
        wins = win_pct * trades / 100.0
        if abs(wins - round(wins)) > 1e-6 * max(1, trades):
            raise ValueError("summary win_rate_pct names no "
                             "whole number of wins")
        # PF vs total sign: PF<1 <=> gross loss > gross win
        # <=> total R negative (and the mirror images).
        if (pf < 1 and total_r > tol) or (pf > 1 and total_r < -tol) \
                or (pf == 1 and abs(total_r) > tol) \
                or (pf == 0 and total_r > tol):
            raise ValueError("summary profit_factor contradicts "
                             "total_r")
        if values["max_drawdown_r"] + tol < max(0.0, -total_r):
            raise ValueError("summary max_drawdown_r is smaller "
                             "than the loss it must contain")
        # Wins/total/PF must be jointly possible: all-win is
        # total>0 with PF inf and zero drawdown; no-win is
        # total<=0 with PF 0; PF inf means no losing trade, so
        # the equity curve never fell.
        n_wins = round(wins)
        if n_wins == trades and (total_r <= tol
                                 or pf != float("inf")
                                 or values["max_drawdown_r"] > tol):
            raise ValueError("all-win summary must have total R "
                             "> 0, PF inf, zero drawdown")
        if n_wins == 0 and (total_r > tol or pf != 0):
            raise ValueError("no-win summary must have total R "
                             "<= 0 and PF 0")
        if pf == float("inf") and (
                total_r <= tol or n_wins == 0
                or values["max_drawdown_r"] > tol):
            raise ValueError("PF inf summary must have wins, "
                             "total R > 0, zero drawdown")
        if pf == 0 and n_wins != 0:
            raise ValueError("PF 0 summary cannot have wins")
        if pf != float("inf") and values["max_drawdown_r"] == 0:
            # A finite PF means a losing trade existed; the
            # equity curve necessarily drew down from its peak.
            raise ValueError(
                "finite-PF summary cannot have zero drawdown")
        # Drawdown cannot exceed gross loss, which PF + total
        # determine: GL = total/(PF-1) for PF != 1.
        if pf != float("inf") and pf != 1:
            gross_loss = total_r / (pf - 1) if pf > 1 \
                else -total_r / (1 - pf)
            if gross_loss >= 0 and values["max_drawdown_r"] \
                    > gross_loss + tol:
                raise ValueError(
                    "summary max_drawdown_r exceeds gross loss")
    lines = [
        "GoldenSwing backtest",
        f"period: {_one_line(period) or '(unspecified)'}",
        f"trades: {trades}",
        f"win%: {win_pct:.1f}%",
        f"total R: {total_r:+.2f}R",
        f"avg R: {values['avg_r']:+.2f}R",
        f"profit factor: {pf:.2f}"
        if pf != float("inf") else "profit factor: inf",
        f"max drawdown: {values['max_drawdown_r']:.2f}R",
        f"total PnL: {values['total_pnl']:+.2f}"
        + (f" (+{pnl_unknown} PnL unknown, excluded)"
           if pnl_unknown else ""),
    ]
    if d1_bars is not None:
        lines.append(f"D1 bars: {d1_bars}")
    coverage_ok = summary.get("d1_coverage_ok", True) \
        and not summary.get("d1_stale", False) \
        and (d1_bars is None or d1_bars >= 2)
    if not coverage_ok:
        lines.append("WARNING: D1 coverage insufficient/stale — "
                     "backtest is NOT clean, do not promote on it.")
    return "\n".join(lines)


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
    path = Path(str.__str__(path)) if isinstance(path, str) \
        else Path(path)
    _refuse_symlinked_ancestors(path)
    if path.is_symlink() or path.is_dir() or (
            path.exists() and (not path.is_file()
                               or path.stat().st_nlink > 1)):
        raise ValueError(
            f"report path {path} is a symlink/hardlink/not a "
            "regular file")
    summary = summarize(rows, period=period, d1_bars=d1_bars,
                        d1_stale=d1_stale)
    path.parent.mkdir(parents=True, exist_ok=True)
    _refuse_symlinked_ancestors(path)
    if path.is_symlink() or (path.exists() and (
            not path.is_file() or path.stat().st_nlink > 1)):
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
        _refuse_symlinked_ancestors(path)
        if path.is_symlink() or (path.exists() and (
                not path.is_file() or path.stat().st_nlink > 1)):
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
