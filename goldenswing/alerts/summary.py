"""Daily summary message: the desk's end-of-day report.

Built from the journal (opens/closes/skips for the day), the risk
guards' snapshot (halted? drawdown?), and the account state.  Sent
silent — it's a report, not an alarm.  Mined from the v18 bot's
``notify_balance`` / status chatter, rebuilt on our journal so the
numbers are the audited ones, not a side counter's.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from ..live.market_hours import trading_day
from .model import exact_int, finite_number, single_line_text


def _day_of(rec: dict) -> str | None:
    """The NY trading day a journal record belongs to.

    The old ``str(ts)[:10]`` bucket was the UTC calendar date:
    Sunday-evening records (already Monday's trading day)
    counted into Sunday, and every evening session split at
    UTC midnight (dayroll lane 2026-12-13).  Unparseable stamps
    are absent, never a guessed day."""
    if not isinstance(rec, dict):
        return None
    ts = rec.get("ts") or rec.get("timestamp")
    if isinstance(ts, datetime):
        parsed = ts
    elif isinstance(ts, str) and ts:
        try:
            parsed = datetime.fromisoformat(
                ts.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    day = trading_day(parsed)
    return day.isoformat() if day is not None else None


def _fin(x):
    """Exact finite number or None: bool/str numerics refused,
    huge ints unknown (never an OverflowError crash)."""
    return finite_number(x)


def _count(x):
    """Exact non-negative int count or None."""
    value = exact_int(x)
    return value if value is not None and value >= 0 else None


def build_daily_summary(*, day: str | None = None,
                        records: list[dict] | None = None,
                        halted: bool = False, halt_reason: str = "",
                        balance: float | None = None,
                        drawdown_pct: float | None = None,
                        open_positions: int = 0,
                        alerts_sent: int = 0) -> str:
    """Render the day's summary as plain text.

    ``day`` defaults to the current NY trading day (the old
    default was the LOCAL calendar date despite the docstring
    claiming UTC).  ``records`` are journal records (any iterable,
    generators consumed once); only those whose stamp falls in
    trading day ``day`` are counted.
    """
    if isinstance(day, str) and day.strip():
        day = single_line_text(day, "", 64)
    else:
        current = trading_day()
        day = (current.isoformat() if current is not None else
               datetime.now(timezone.utc).date().isoformat())
    if records is None or isinstance(records, (str, bytes, dict)):
        record_list = []
    else:
        try:
            record_list = list(records)
        except TypeError:
            record_list = []
    todays = [r for r in record_list if _day_of(r) == day]
    opens = [r for r in todays if r.get("type") == "open"]
    closes = [r for r in todays if r.get("type") == "close"]
    skips = [r for r in todays if r.get("type") == "skip"]
    # Unknown PnL (None) is excluded from the net and counted —
    # never treated as $0, and neither a win nor a loss.
    # Corrupt PnL (NaN/inf/junk) is unknown PnL — excluded and
    # counted, never summed into a fabricated net.
    pnl_values = [_fin(c.get("pnl_money")) for c in closes]
    known = [v for v in pnl_values if v is not None]
    pnl_unknown = len(closes) - len(known)
    wins = [v for v in known if v >= 0]
    pnl = sum(known)
    if not math.isfinite(pnl) or (closes and not known):
        pnl = None                      # overflow / all unknown
    # R: any close missing R makes the R total unknown — a partial
    # sum is never presented as the day's R.
    r_values = [_fin(c.get("r_net")) for c in closes]
    r_unknown = sum(1 for v in r_values if v is None)
    if r_unknown:
        r_txt = (f"R unknown ({r_unknown}/{len(closes)} closes "
                 "missing R)")
    else:
        r_net = sum(v for v in r_values if v is not None)
        r_txt = f"{r_net:+.2f}R" if math.isfinite(r_net) \
            else "R unknown (overflow)"

    icon = "⚪" if pnl is None else "🟢" if pnl >= 0 else "🔴"
    net_txt = f"{pnl:+.2f}" if pnl is not None else "unknown"
    if pnl is not None and pnl_unknown:
        net_txt += " (partial — PnL unknown excluded)"
    alerts_count = _count(alerts_sent)
    lines = [
        f"📊 DAILY SUMMARY — {day}",
        "",
        f"{icon} Net: {net_txt}  ({r_txt})",
        f"Trades closed: {len(closes)} "
        f"({len(wins)}W / {len(known) - len(wins)}L"
        + (f" / {pnl_unknown} PnL unknown, excluded from net"
           if pnl_unknown else "") + ")",
        (f"Opened: {len(opens)} · skipped: {len(skips)} · "
         f"alerts sent: "
         f"{alerts_count if alerts_count is not None else 'unknown'}"),
    ]
    positions_count = _count(open_positions)
    if positions_count is None:
        lines.append("Open positions: unknown")
    elif positions_count:
        lines.append(f"Open positions: {positions_count}")
    if _fin(balance) is not None:
        lines.append(f"Balance: {_fin(balance):,.2f}")
    drawdown = _fin(drawdown_pct)
    if drawdown is not None and 0.0 <= drawdown <= 1.0:
        lines.append(f"Drawdown today: {drawdown:.1%}")
    if halted is True:
        reason = single_line_text(halt_reason, "", 200) \
            or "no reason given"
        lines.append("")
        lines.append(f"⛔ RISK HALT ACTIVE — {reason}")
        lines.append("new risk denied until a human resets the halt")
    elif known:
        wr = len(wins) / len(known)
        lines.append(f"Win rate today: {wr:.0%}")
    return "\n".join(lines)
