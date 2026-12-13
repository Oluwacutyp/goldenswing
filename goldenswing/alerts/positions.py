"""Position-lifecycle notifications for the live manager.

A real desk narrates its positions: fills, partial banks, stop moves to
breakeven / profit-lock, and closes with PnL + R.  ``_LiveManager`` calls
into :class:`PositionNotifier`; the notifier formats and sends.  Routine
chatter is silent (``disable_notification``); closes buzz — the outcome
is what the human is waiting for.  Mined from the v18 bot's
``notify_trade_update`` (per-action semantics), minus its ML confetti.
"""
from __future__ import annotations

import math

from .telegram import TelegramSender


def _fin(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _fmt(x: float) -> str:
    f = _fin(x)
    return f"{f:,.1f}" if f is not None else "unknown"


def _arrow(direction, long: str, short: str) -> str:
    if direction == 1 and not isinstance(direction, bool):
        return long
    if direction == -1 and not isinstance(direction, bool):
        return short
    return "• UNKNOWN"


def _lots(x) -> str:
    f = _fin(x)
    return f"{f:.2f}" if f is not None else "unknown"


def _pnl(x) -> str:
    f = _fin(x)
    return "PnL unknown" if f is None else f"PnL {f:+.2f}"


class PositionNotifier:
    """Formats position events and sends them via a TelegramSender.

    ``sender`` may be None (dry-run / tests) — events are then formatted
    and returned but not sent, so the manager never depends on Telegram
    being up to manage the position.
    """

    def __init__(self, sender: TelegramSender | None = None):
        self.sender = sender

    def _send(self, text: str, *, silent: bool) -> str:
        if self.sender is None:
            return text
        try:
            res = self.sender.send_text(text, silent=silent)
        except Exception as exc:  # noqa: BLE001 — notify never breaks
            return f"{text}\n[send failed: {type(exc).__name__}: {exc}]"
        if getattr(res, "delivered", False):
            return text
        return f"{text}\n[send failed: {getattr(res, 'detail', 'unknown')}]"

    # ------------------------------------------------------------------ #
    def on_fill(self, *, ticket: int, alert_id: str, direction: int,
                fill_price: float, volume: float, stop: float,
                instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲ LONG", "▼ SHORT")
        text = (
            f"🎯 FILLED {arrow} {instrument}\n"
            f"ticket {ticket} · alert {alert_id}\n"
            f"entry {_fmt(fill_price)} · {_lots(volume)} lots\n"
            f"stop {_fmt(stop)}")
        return self._send(text, silent=True)

    def on_partial(self, *, ticket: int, direction: int,
                   fill_price: float, volume_closed: float,
                   pnl_money: float | None,
                   instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        pnl_s = _pnl(pnl_money)
        text = (
            f"🔔 PARTIAL {arrow} {instrument} (ticket {ticket})\n"
            f"banked {_lots(volume_closed)} lots @ {_fmt(fill_price)} · "
            f"{pnl_s}")
        return self._send(text, silent=True)

    def on_breakeven(self, *, ticket: int, direction: int,
                     instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        text = (f"🛡️ BREAKEVEN {arrow} {instrument} "
                f"(ticket {ticket})\nstop moved to entry — risk off")
        return self._send(text, silent=True)

    def on_trail(self, *, ticket: int, direction: int, new_stop: float,
                 locked_r: float, instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        _lr = _fin(locked_r)
        text = (f"🔒 TRAIL {arrow} {instrument} (ticket {ticket})\n"
                f"stop → {_fmt(new_stop)} · locking "
                + (f"{_lr:.2f}R" if _lr is not None else "unknown R"))
        return self._send(text, silent=True)

    def on_close(self, *, ticket: int, direction: int, exit_price: float,
                 reason: str, pnl_money: float | None, r_net: float,
                 hold_bars: int, instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        _p = _fin(pnl_money)
        icon = "⚪" if _p is None else "💰" if _p >= 0 else "💸"
        reason_txt = {"stop": "stopped", "trail": "trailed stop",
                      "timeout": "time stop"}.get(reason, reason)
        pnl_s = _pnl(pnl_money)
        _r = _fin(r_net)
        text = (
            f"{icon} CLOSED {arrow} {instrument} (ticket {ticket})\n"
            f"{reason_txt} @ {_fmt(exit_price)} · {pnl_s}"
            + (f" · {_r:+.2f}R" if _r is not None else " · R unknown")
            + f" · held {hold_bars} bars")
        # closes buzz — the outcome is what the human waits for
        return self._send(text, silent=False)

    def on_broker_close(self, *, ticket: int, alert_id: str,
                        instrument: str = "XAUUSD") -> str:
        text = (
            f"⚠️ POSITION GONE {instrument} (ticket {ticket}, "
            f"alert {alert_id})\nclosed broker-side (SL/TP in the terminal) "
            f"— outcome is in the terminal history, not the journal")
        return self._send(text, silent=False)
