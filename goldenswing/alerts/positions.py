"""Position-lifecycle notifications for the live manager.

A real desk narrates its positions: fills, partial banks, stop moves to
breakeven / profit-lock, and closes with PnL + R.  ``_LiveManager`` calls
into :class:`PositionNotifier`; the notifier formats and sends.  Routine
chatter is silent (``disable_notification``); closes buzz — the outcome
is what the human is waiting for.  Mined from the v18 bot's
``notify_trade_update`` (per-action semantics), minus its ML confetti.
"""
from __future__ import annotations

import re

from .model import (
    MAX_MONEY,
    MAX_R,
    bounded_number,
    direction_value,
    exact_int,
    exact_str,
    neutralise_verdict_line,
    price_number,
    send_failure_detail,
    single_line_text,
)
from .telegram import TelegramSender


def _fmt(x: float) -> str:
    """A positive sane price or unknown (1e308 never formats).
    A small real price keeps enough precision to not read as
    a fabricated 0.0."""
    f = price_number(x)
    if f is None:
        return "unknown"
    if f < 0.00005:
        return f"{f:.4g}"       # never a fabricated "0."
    if f < 0.05:
        return f"{f:.4f}".rstrip("0").rstrip(".")
    return f"{f:,.1f}"


def _arrow(direction, long: str, short: str) -> str:
    side = direction_value(direction)
    if side == 1:
        return long
    if side == -1:
        return short
    return "• UNKNOWN"


def _lots(x) -> str:
    f = bounded_number(x, 1e6)
    if f is None or f <= 0:
        return "unknown"
    if f < 0.00005:
        return f"{f:.4g}"
    if f < 0.005:
        return f"{f:.4f}".rstrip("0").rstrip(".")
    return f"{f:.2f}"


def _pnl(x) -> str:
    f = bounded_number(x, MAX_MONEY)
    if f is None:
        return "PnL unknown"
    # Sub-cent PnL carries no sign (tg8c: "PnL +0.00" wore
    # the money-bag icon over a breakeven close).
    return "PnL 0.00" if abs(f) < 0.005 else f"PnL {f:+.2f}"


_SECRET_LABEL_RE = re.compile(
    r"(?i)\b(?:access[\s_-]?token|api[\s_-]?key|"
    r"secret[\s_-]?key|private[\s_-]?key|token|secret|"
    r"password|passwd|auth|credential)"
    r"\s*(?:[:=]|\bis\b|\s)\s*\S+"
    r"|\bBearer\s+\S+"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)"
    r"[A-Za-z0-9_-]{8,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b")


def _redact_label(text: str) -> str:
    """Credential-shaped fragments in a data label are
    redacted, never rendered to the lifecycle surface
    (tg8c: a close reason carried its token verbatim)."""
    return _SECRET_LABEL_RE.sub("<redacted>", text)


def _label(value, limit: int = 64) -> str:
    """Text field as one sanitized line (no injected fake lines,
    no junk reprs)."""
    # A label opening as a verdict ("✅ TAKE filled" as the
    # instrument) is demoted to a note, never a fill claim
    # riding beside the real direction (tg8c).
    return neutralise_verdict_line(_redact_label(
        single_line_text(value, "unknown", limit))) or "unknown"


def _ticket(value) -> str:
    ticket = exact_int(value)
    return str(ticket) if ticket is not None and ticket > 0 \
        else "unknown"


def _count(value) -> str:
    count = exact_int(value)
    return str(count) if count is not None and count >= 0 \
        else "unknown"


class PositionNotifier:
    """Formats position events and sends them via a TelegramSender.

    ``sender`` may be None (dry-run / tests) — events are then formatted
    and returned but not sent, so the manager never depends on Telegram
    being up to manage the position.
    """

    def __init__(self, sender: TelegramSender | None = None):
        send_text = getattr(sender, "send_text", None) \
            if sender is not None else None
        if sender is not None and not callable(send_text):
            raise TypeError("sender has no callable send_text")
        self.sender = sender
        # Snapshot the bound verb (tg6a): mutating .sender (or a
        # flipping send_text property) after construction once
        # rerouted lifecycle notices to a different sender than
        # the one validated here.
        self._send_text = send_text

    def _send(self, text: str, *, silent: bool) -> str:
        if self._send_text is None:
            return text
        try:
            res = self._send_text(text, silent=silent)
        except Exception as exc:  # noqa: BLE001 — notify never breaks
            try:
                detail = single_line_text(
                    f"{type(exc).__name__}: {exc}", "unknown", 300)
            except Exception:  # noqa: BLE001 — tg7c: an exception
                detail = type(exc).__name__  # whose __str__ raises
            return (f"{text}\n[send failed: "
                    f"{_redact_label(detail)}]")
        # One contract (model.send_failure_detail): a sender
        # returning None reported nothing and counts delivered;
        # only delivered-is-True or None avoids the failure note.
        detail = send_failure_detail(res)
        if detail is None:
            return text
        return (f"{text}\n[send failed: "
                f"{_redact_label(detail)}]")

    # ------------------------------------------------------------------ #
    def on_fill(self, *, ticket: int, alert_id: str, direction: int,
                fill_price: float, volume: float, stop: float,
                instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲ LONG", "▼ SHORT")
        # A wrong-side (or at-entry) stop is not a protective
        # stop: it reads unknown, never presented as placed.
        side = direction_value(direction)
        fill = price_number(fill_price)
        stop_v = price_number(stop)
        if side is None or fill is None or stop_v is None or (
                stop_v >= fill if side == 1 else stop_v <= fill):
            stop_v = None
        # Entry/stop that round to the same 1dp figure are
        # shown at the precision that separates them (tg8c:
        # entry 2650.04 / stop 2649.96 both read 2,650.0, a
        # stop apparently AT entry).
        if fill is not None and stop_v is not None \
                and _fmt(fill) == _fmt(stop_v) and fill != stop_v:
            entry_txt = f"{fill:,.2f}"
            stop_txt = f"{stop_v:,.2f}"
        else:
            entry_txt = _fmt(fill_price)
            stop_txt = _fmt(stop_v) \
                if stop_v is not None else "unknown"
        text = (
            f"🎯 FILLED {arrow} {_label(instrument)}\n"
            f"ticket {_ticket(ticket)} · alert {_label(alert_id)}\n"
            f"entry {entry_txt} · {_lots(volume)} lots\n"
            f"stop {stop_txt}")
        return self._send(text, silent=True)

    def on_partial(self, *, ticket: int, direction: int,
                   fill_price: float, volume_closed: float,
                   pnl_money: float | None,
                   instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        pnl_s = _pnl(pnl_money)
        text = (
            f"🔔 PARTIAL {arrow} {_label(instrument)} "
            f"(ticket {_ticket(ticket)})\n"
            f"banked {_lots(volume_closed)} lots @ {_fmt(fill_price)} · "
            f"{pnl_s}")
        return self._send(text, silent=True)

    def on_breakeven(self, *, ticket: int, direction: int,
                     instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        text = (f"🛡️ BREAKEVEN {arrow} {_label(instrument)} "
                f"(ticket {_ticket(ticket)})\n"
                "stop moved to entry — risk off")
        return self._send(text, silent=True)

    def on_trail(self, *, ticket: int, direction: int, new_stop: float,
                 locked_r: float, instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        _lr = bounded_number(locked_r, MAX_R)
        if _lr is not None and _lr < 0:
            _lr = None          # negative "locked" R is unknown
        text = (f"🔒 TRAIL {arrow} {_label(instrument)} "
                f"(ticket {_ticket(ticket)})\n"
                f"stop → {_fmt(new_stop)} · locking "
                + (f"{_lr:.2f}R" if _lr is not None else "unknown R"))
        return self._send(text, silent=True)

    def on_close(self, *, ticket: int, direction: int, exit_price: float,
                 reason: str, pnl_money: float | None, r_net: float,
                 hold_bars: int, instrument: str = "XAUUSD") -> str:
        arrow = _arrow(direction, "▲", "▼")
        _p = bounded_number(pnl_money, MAX_MONEY)
        icon = ("⚪" if _p is None or abs(_p) < 0.005
                else "💰" if _p > 0 else "💸")
        reason_txt = {"stop": "stopped", "trail": "trailed stop",
                      "timeout": "time stop"}.get(
                          exact_str(reason) or "",
                          # Unknown reason is data at line start
                          # (tg7c): it cannot open as TAKE.
                          neutralise_verdict_line(_label(reason)))
        pnl_s = _pnl(pnl_money)
        _r = bounded_number(r_net, MAX_R)
        if _r is not None and _p is not None and (
                (_p == 0 and _r != 0)
                or (_p > 0) != (_r > 0) and _r != 0):
            _r = None       # PnL/R sign contradiction: R unknown
        text = (
            f"{icon} CLOSED {arrow} {_label(instrument)} "
            f"(ticket {_ticket(ticket)})\n"
            f"{reason_txt} @ {_fmt(exit_price)} · {pnl_s}"
            + (f" · {'0.00R' if abs(_r) < 0.005 else f'{_r:+.2f}R'}"
               if _r is not None else " · R unknown")
            + f" · held {_count(hold_bars)} bars")
        # closes buzz — the outcome is what the human waits for
        return self._send(text, silent=False)

    def on_broker_close(self, *, ticket: int, alert_id: str,
                        instrument: str = "XAUUSD") -> str:
        text = (
            f"⚠️ POSITION GONE {_label(instrument)} "
            f"(ticket {_ticket(ticket)}, "
            f"alert {_label(alert_id)})\nclosed broker-side (SL/TP in the terminal) "
            f"— outcome is in the terminal history, not the journal")
        return self._send(text, silent=False)
