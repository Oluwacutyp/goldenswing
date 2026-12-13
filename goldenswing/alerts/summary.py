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
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and not isinstance(x, bool) else None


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
    claiming UTC).  ``records`` are journal records; only those
    whose stamp falls in trading day ``day`` are counted.
    """
    if not (isinstance(day, str) and day):
        current = trading_day()
        day = (current.isoformat() if current is not None else
               datetime.now(timezone.utc).date().isoformat())
    records = records if isinstance(records, (list, tuple)) else []
    todays = [r for r in records if _day_of(r) == day]
    opens = [r for r in todays if r.get("type") == "open"]
    closes = [r for r in todays if r.get("type") == "close"]
    skips = [r for r in todays if r.get("type") == "skip"]
    # Unknown PnL (None) is excluded from the net and counted —
    # never treated as $0, and neither a win nor a loss.
    # Corrupt PnL (NaN/inf/junk) is unknown PnL — excluded and
    # counted, never summed into a fabricated net.
    known = [c for c in closes if _fin(c.get("pnl_money")) is not None]
    pnl_unknown = len(closes) - len(known)
    wins = [c for c in known if _fin(c["pnl_money"]) >= 0]
    pnl = sum(_fin(c["pnl_money"]) for c in known)
    r_net = sum(_fin(c.get("r_net")) or 0.0 for c in closes)

    icon = "🟢" if pnl >= 0 else "🔴"
    lines = [
        f"📊 DAILY SUMMARY — {day}",
        "",
        f"{icon} Net: {pnl:+.2f}  ({r_net:+.2f}R)",
        f"Trades closed: {len(closes)} "
        f"({len(wins)}W / {len(known) - len(wins)}L"
        + (f" / {pnl_unknown} PnL unknown, excluded from net"
           if pnl_unknown else "") + ")",
        f"Opened: {len(opens)} · skipped: {len(skips)} · "
        f"alerts sent: {alerts_sent}",
    ]
    if open_positions:
        lines.append(f"Open positions: {open_positions}")
    if _fin(balance) is not None:
        lines.append(f"Balance: {_fin(balance):,.2f}")
    if _fin(drawdown_pct) is not None:
        lines.append(f"Drawdown today: {_fin(drawdown_pct):.1%}")
    if halted is True:
        lines.append("")
        lines.append(f"⛔ RISK HALT ACTIVE — {halt_reason or 'no reason given'}")
        lines.append("new risk denied until a human resets the halt")
    elif known:
        wr = len(wins) / len(known)
        lines.append(f"Win rate today: {wr:.0%}")
    return "\n".join(lines)
