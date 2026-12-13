"""The Alert model: one signal, its chart, and its full text thesis."""
from __future__ import annotations

from dataclasses import dataclass, field

from .narrator import narrate


@dataclass
class SendResult:
    """Outcome of one sender attempting one alert.  ``delivered`` is
    only True when the message actually left the machine — outbox
    writes report ``delivered=False`` with mode ``"outbox"``."""

    channel: str            # "telegram" | "email"
    delivered: bool
    mode: str               # "live" | "outbox"
    detail: str = ""


def send_failure_detail(result) -> str | None:
    """The failure detail when a send REPORTED non-delivery, else
    None.  Senders answer with a SendResult; ``delivered=False``
    means the message never left (e.g. a document refused for
    exceeding Telegram's 50MB cap) — a caller that ignores the
    return value turns that refusal into silence for the owner.
    Senders returning None reported nothing; treat as delivered.
    """
    if result is None:
        return None
    if getattr(result, "delivered", True):
        return None
    return getattr(result, "detail", "") or "send failed"


@dataclass
class Alert:
    alert_id: str
    instrument: str
    mode: str                       # swing | scalp | fast_scalp
    direction: int                  # +1 long | -1 short
    kind: str                       # sweep_reversal | continuation
    score: float
    is_golden: bool
    entry_ref: float
    entry_zone: tuple[float, float]
    invalidation: float
    targets: list[float]
    factors: list[str]
    timestamp: object               # signal bar timestamp
    bar_index: int
    atr: float = 0.0
    forecast_note: str | None = None
    chart_png: bytes = b""
    text: str = ""
    send_results: list[SendResult] = field(default_factory=list)

    @property
    def direction_label(self) -> str:
        # Exactly +/-1 (bool is not a direction): anything else
        # is unknown, never silently SHORT.
        if self.direction == 1 and not isinstance(self.direction, bool):
            return "LONG"
        if self.direction == -1 and not isinstance(self.direction, bool):
            return "SHORT"
        return "UNKNOWN"

    def risk_distance(self) -> float:
        try:
            entry, stop = float(self.entry_ref), float(self.invalidation)
        except (TypeError, ValueError):
            return float("nan")
        return abs(entry - stop)


def make_alert_id(instrument: str, bar_index: int, direction: int) -> str:
    """Compact, callback-safe id (Telegram callback_data is capped at
    64 bytes): e.g. ``XAU50412L``."""
    tag = "".join(ch for ch in str(instrument or "").upper()
                  if ch.isalnum())[:3] or "GS"
    try:
        index = int(bar_index)
    except (TypeError, ValueError, OverflowError):
        index = 0
    side = "L" if direction == 1 and not isinstance(direction, bool) \
        else "S" if direction == -1 else "X"
    return f"{tag}{max(0, index)}{side}"


def build_alert_text(a: Alert) -> str:
    """The full thesis as plain text — Telegram caption / email body."""
    icon = {"LONG": "🟢", "SHORT": "🔴"}.get(a.direction_label, "⚪")
    arrow = {"LONG": "▲", "SHORT": "▼"}.get(a.direction_label, "•")
    ts = a.timestamp
    ts_txt = ts.strftime("%Y-%m-%d %H:%M UTC") if hasattr(ts, "strftime") \
        else str(ts)
    star = " ★ GOLDEN SWING" if a.is_golden else ""
    def _num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        import math
        return f if math.isfinite(f) else None

    def _fmt(v):
        f = _num(v)
        return f"{f:,.1f}" if f is not None else "unknown"

    zone = a.entry_zone if isinstance(a.entry_zone, (list, tuple)) \
        else ()
    zlo = _fmt(zone[0]) if len(zone) > 0 else "unknown"
    zhi = _fmt(zone[1]) if len(zone) > 1 else zlo
    score = _num(a.score)
    lines = [
        f"{icon} {arrow} {a.direction_label} {a.instrument} — "
        f"score {score:.0f}{star}" if score is not None else
        f"{icon} {arrow} {a.direction_label} {a.instrument} — "
        f"score unknown{star}",
        f"Mode: {a.mode} · Setup: {a.kind} · {ts_txt}",
        "",
        f"Entry: {_fmt(a.entry_ref)} (zone {zlo}–{zhi})",
        f"Stop (invalidation): {_fmt(a.invalidation)}",
    ]
    targets = a.targets if isinstance(a.targets, (list, tuple)) else []
    shown = [_fmt(t) for t in targets if _num(t) is not None]
    if shown:
        lines.append("Targets: " + " · ".join(
            f"T{j + 1} {t}" for j, t in enumerate(shown)))
    atr = _num(a.atr)
    if atr is not None and atr > 0 and _num(a.risk_distance()) is not None:
        lines.append(
            f"Risk distance: {a.risk_distance():.1f} "
            f"({a.risk_distance() / atr:.2f}x ATR)")
    lines.append("")
    # The narrator is the story; the Backing list below is the evidence.
    narration = narrate(a)
    if narration:
        lines.append(narration)
        lines.append("")
    lines.append("Backing:")
    factors = a.factors if isinstance(a.factors, (list, tuple)) else []
    for f in factors:
        lines.append(f"• {f}")
    if a.forecast_note:
        lines.append("")
        lines.append(a.forecast_note)
    return "\n".join(lines)


def build_alert(signal, *, instrument: str = "XAUUSD", mode: str = "swing",
                chart_png: bytes = b"",
                forecast_note: str | None = None) -> Alert:
    """Assemble an Alert from a GoldenSignal (text built eagerly)."""
    a = Alert(
        alert_id=make_alert_id(instrument, signal.index, signal.direction),
        instrument=instrument,
        mode=mode,
        direction=signal.direction,
        kind=signal.kind,
        score=signal.score,
        is_golden=signal.is_golden,
        entry_ref=signal.entry_ref,
        entry_zone=tuple(signal.entry_zone),
        invalidation=signal.invalidation,
        targets=list(signal.targets),
        factors=list(signal.factors),
        timestamp=signal.timestamp,
        bar_index=signal.index,
        atr=signal.atr,
        forecast_note=forecast_note,
        chart_png=chart_png,
    )
    a.text = build_alert_text(a)
    return a
