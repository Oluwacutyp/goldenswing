"""AlertService — signal -> chart -> alert -> senders, with dedup.

Dedup rule: the same (instrument, direction) does not re-alert within
``cooldown_bars`` bars of the last alert, and the same alert identity
(full instrument + bar + direction — never the 3-char alert_id
prefix, which collides across instruments) never alerts twice.  This
is the spam guard that stands between a detector that can fire on
consecutive bars and a phone that would buzz all day.

Dispatch contract: dedup is recorded before sending and each sender
is isolated — one sender raising never blocks the others, never
propagates, and a retry never duplicates a sender that delivered.
"""
from __future__ import annotations

from .. import charts
from .model import (
    Alert,
    SendResult,
    build_alert,
    direction_value,
    exact_int,
    make_alert_id,
    single_line_text,
)


def _sender_channel(sender) -> str:
    channel = single_line_text(getattr(sender, "channel", None),
                               "", 64)
    if channel:
        return channel
    name = type(sender).__name__
    lowered = name.lower()
    for known in ("telegram", "email"):
        if known in lowered:
            return known
    return single_line_text(name, "sender", 64) or "sender"


def _normalize_result(sender, result) -> SendResult:
    """A sender's answer as a strict SendResult: only
    ``delivered is True`` delivered; junk answers are failures."""
    channel = _sender_channel(sender)
    if result is None:
        return SendResult(channel, False, "error",
                          "sender returned no result")
    try:
        delivered = getattr(result, "delivered", False)
        detail = getattr(result, "detail", "")
        mode = getattr(result, "mode", "")
        result_channel = getattr(result, "channel", "")
    except Exception:  # noqa: BLE001 — junk result is a failure
        return SendResult(channel, False, "error",
                          "sender returned an unreadable result")
    return SendResult(
        single_line_text(result_channel, "", 64) or channel,
        delivered is True,
        single_line_text(mode, "", 32) or "error",
        detail if isinstance(detail, str) else "")


class AlertService:
    def __init__(self, senders: list, cooldown_bars: int = 24,
                 chart_style: str = "signal",
                 chart_renderer=None):
        if chart_style not in charts.STYLES:
            raise ValueError(f"unknown chart style {chart_style!r}")
        if isinstance(senders, (str, bytes, dict)) or senders is None:
            raise TypeError("senders is not a list of senders")
        try:
            sender_list = list(senders)
        except TypeError:
            raise TypeError(
                "senders is not a list of senders") from None
        for sender in sender_list:
            if not callable(getattr(sender, "send", None)):
                raise TypeError(
                    f"sender {type(sender).__name__} has no callable "
                    "send(alert)")
        cooldown = exact_int(cooldown_bars)
        if cooldown is None or cooldown <= 0:
            raise ValueError(
                "cooldown_bars is not a strict positive integer")
        if chart_renderer is not None and not callable(chart_renderer):
            raise TypeError("chart_renderer is not callable")
        self.senders = sender_list
        self.cooldown_bars = cooldown
        self.chart_style = chart_style
        # injectable for tests; default is the real chart engine
        self._render = chart_renderer or charts.render
        self._last_alert_bar: dict[tuple[str, int], int] = {}
        self._seen: set[tuple[str, int, int]] = set()
        # Back-compat alias: ids seen (identity is _seen above).
        self._seen_ids: set[str] = set()

    @staticmethod
    def _identity(instrument, direction, bar_index):
        name = single_line_text(instrument, "").upper()
        side = direction_value(direction)
        index = exact_int(bar_index)
        if not name or side is None or index is None:
            return None
        return (name, index, side)

    def is_duplicate(self, instrument: str, direction: int,
                     bar_index: int, alert_id: str = "") -> bool:
        identity = self._identity(instrument, direction, bar_index)
        if identity is None:
            return True     # unidentifiable: suppress, never spam
        if identity in self._seen:
            return True
        last = self._last_alert_bar.get((identity[0], identity[2]))
        return last is not None and \
            0 <= identity[1] - last < self.cooldown_bars

    def process(self, df, state, signal, *, instrument: str = "XAUUSD",
                mode: str = "swing", features=None,
                forecast=None, chart_style: str | None = None) -> Alert | None:
        """Build and dispatch an alert for ``signal`` at ``state``.

        Returns None when the dedup/cooldown suppresses it.  The
        cooldown is checked before any rendering, so a suppressed
        signal costs nothing.
        """
        identity = self._identity(
            instrument, getattr(signal, "direction", None),
            getattr(signal, "index", None))
        if identity is None:
            raise ValueError(
                "signal identity is not (instrument, exact bar "
                "index, direction +/-1)")
        if chart_style is not None and chart_style not in charts.STYLES:
            raise ValueError(f"unknown chart style {chart_style!r}")
        alert_id = make_alert_id(instrument, identity[1], identity[2])
        if self.is_duplicate(instrument, identity[2], identity[1],
                              alert_id):
            return None
        png = self._render(df, state, signal,
                           style=chart_style or self.chart_style,
                           features=features, forecast=forecast,
                           instrument=instrument, mode=mode)
        if not isinstance(png, (bytes, bytearray, memoryview)):
            raise TypeError("chart renderer did not return bytes")
        forecast_line = None
        if forecast is not None:
            try:
                forecast_line = forecast.line()
            except Exception:  # noqa: BLE001 — note is optional
                forecast_line = None
        alert = build_alert(signal, instrument=instrument, mode=mode,
                            chart_png=bytes(png),
                            forecast_note=forecast_line)
        # Record dedup BEFORE dispatch: a sender that delivered is
        # never duplicated by a retry, whatever later senders do.
        # Out-of-order bars never rewind the cooldown clock.
        self._seen.add(identity)
        self._seen_ids.add(alert.alert_id)
        key = (identity[0], identity[2])
        last = self._last_alert_bar.get(key)
        self._last_alert_bar[key] = identity[1] if last is None \
            else max(last, identity[1])
        results: list[SendResult] = []
        for sender in self.senders:
            try:
                result = sender.send(alert)
            except Exception as exc:  # noqa: BLE001 — isolation
                mode_value = single_line_text(
                    getattr(sender, "mode", None), "", 32)
                results.append(SendResult(
                    _sender_channel(sender), False,
                    mode_value if mode_value in ("live", "outbox")
                    else "error",
                    f"send failed: {type(exc).__name__}: {exc}"))
                continue
            results.append(_normalize_result(sender, result))
        alert.send_results = results
        return alert
