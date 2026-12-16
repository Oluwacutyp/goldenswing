"""AlertService — signal -> chart -> alert -> senders, with dedup.

Dedup rule: the same (instrument, direction) does not re-alert within
``cooldown_bars`` bars of the last alert, and the same alert identity
(full instrument + bar + direction — never the 3-char alert_id
prefix, which collides across instruments) never alerts twice.  This
is the spam guard that stands between a detector that can fire on
consecutive bars and a phone that would buzz all day.

Dispatch contract: the identity is CLAIMED under a lock before
rendering (concurrent identical signals cannot both send), rolled
back if rendering/building fails so a retry can still alert, and
kept once dispatch begins — a retry never duplicates a sender that
delivered.  Each sender is isolated: one sender raising (including
raising ``channel``/``mode``/``send`` properties) never blocks the
others and never propagates.
"""
from __future__ import annotations

import hashlib
import re
import threading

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


def _safe_attr(obj, name, default=None):
    """getattr that survives a raising property on a duck-typed
    sender/result/signal — junk attrs read as missing, never crash
    the dispatch (which once left dedupe recorded with no send)."""
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 — raising property = missing
        return default


def _sender_channel(sender) -> str:
    channel = single_line_text(_safe_attr(sender, "channel"),
                               "", 64)
    if channel:
        return channel
    name = type(sender).__name__
    lowered = name.lower()
    for known in ("telegram", "email"):
        if known in lowered:
            return known
    return single_line_text(name, "sender", 64) or "sender"


_DETAIL_CAP = 1000
_MAX_SENDERS = 16


def _clean_detail(detail) -> str:
    """Sender detail as journal-safe text: bot-token segments
    redacted (a junk sender's exception once carried the full
    ``/bot<token>/`` URL into the result), controls dropped,
    length capped (a 5MB detail once rode the alert forever)."""
    if not isinstance(detail, str):
        return ""
    out = re.sub(r"/bot[^/\s\"']+", "/bot<redacted>",
                 detail[:4000])
    out = re.sub(r"\bbot\d+:[A-Za-z0-9_\-]+", "bot<redacted>", out)
    out = "".join(ch if ch.isprintable() or ch in "\n\t" else " "
                  for ch in out)
    return out[:_DETAIL_CAP]


def _normalize_result(sender, result) -> SendResult:
    """A sender's answer as a strict SendResult: only
    ``delivered is True`` delivered; junk answers are failures."""
    channel = _sender_channel(sender)
    if result is None:
        return SendResult(channel, False, "error",
                          "sender returned no result")
    delivered = _safe_attr(result, "delivered", False)
    detail = _safe_attr(result, "detail", "")
    mode = _safe_attr(result, "mode", "")
    result_channel = _safe_attr(result, "channel", "")
    # A raising delivered/detail/mode/channel property reads as
    # missing above; delivered missing is not True, so the result
    # is an honest failure, never a crash.
    return SendResult(
        single_line_text(result_channel, "", 64) or channel,
        delivered is True,
        single_line_text(mode, "", 32) or "error",
        _clean_detail(detail))


def _exc_detail(exc) -> str:
    try:
        text = str(exc)
    except Exception:  # noqa: BLE001 — junk __str__ must not crash
        text = ""
    return _clean_detail(
        f"send failed: {type(exc).__name__}: {text}")


class AlertService:
    #: Hard bound on remembered identities (oldest evicted first;
    #: the cooldown clock in _last_alert_bar still suppresses a
    #: repeat inside the cooldown after eviction).
    _MAX_SEEN = 4096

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
        if len(sender_list) > _MAX_SENDERS:
            # A runaway sender list is a flood, not a config:
            # every sender gets every alert.
            raise TypeError(
                f"too many senders ({len(sender_list)} > "
                f"{_MAX_SENDERS})")
        # The same sender OBJECT listed twice sends once — dedupe
        # by identity, order preserved.
        deduped: list = []
        seen_obj_ids: set[int] = set()
        for sender in sender_list:
            if id(sender) in seen_obj_ids:
                continue
            seen_obj_ids.add(id(sender))
            if not callable(_safe_attr(sender, "send")):
                raise TypeError(
                    f"sender {type(sender).__name__} has no callable "
                    "send(alert)")
            deduped.append(sender)
        cooldown = exact_int(cooldown_bars)
        if cooldown is None or cooldown <= 0:
            raise ValueError(
                "cooldown_bars is not a strict positive integer")
        if chart_renderer is not None and not callable(chart_renderer):
            raise TypeError("chart_renderer is not callable")
        self.senders = deduped
        self.cooldown_bars = cooldown
        self.chart_style = chart_style
        # Private snapshots: a mutated public cooldown_bars
        # ("junk") once crashed the duplicate check, and a
        # mutated chart_style broke rendering mid-claim.
        self._cooldown_bars = cooldown
        self._chart_style = chart_style
        # injectable for tests; default is the real chart engine
        self._render = chart_renderer or charts.render
        self._lock = threading.Lock()
        self._last_alert_bar: dict[tuple[str, int], int] = {}
        # identity -> claimed alert_id, insertion-ordered for
        # bounded eviction.  ``in``/``len`` keep the old set shape.
        self._seen: dict[tuple[str, int, int], str] = {}
        # Back-compat alias: ids seen (identity is _seen above).
        self._seen_ids: set[str] = set()
        self._id_owner: dict[str, tuple[str, int, int]] = {}

    @staticmethod
    def _identity(instrument, direction, bar_index):
        name = single_line_text(instrument, "").upper()
        side = direction_value(direction)
        index = exact_int(bar_index)
        # Negative (or absurd) bars are not real bars — refuse,
        # never mint an alert identity for them.  An over-long
        # instrument name is junk config, not an identity key.
        if not name or len(name) > 256 or side is None \
                or index is None or index < 0 or index > 2 ** 63 - 1:
            return None
        return (name, index, side)

    def _is_duplicate_locked(self, identity) -> bool:
        if identity in self._seen:
            return True
        last = self._last_alert_bar.get((identity[0], identity[2]))
        return last is not None and \
            0 <= identity[1] - last < self._cooldown_bars

    def is_duplicate(self, instrument: str, direction: int,
                     bar_index: int, alert_id: str = "") -> bool:
        identity = self._identity(instrument, direction, bar_index)
        if identity is None:
            return True     # unidentifiable: suppress, never spam
        with self._lock:
            return self._is_duplicate_locked(identity)

    def _claim(self, identity, base_alert_id):
        """Atomically claim ``identity`` before rendering.

        Returns (alert_id, prev_last_bar) or None when duplicate.
        The claimed alert_id is disambiguated when the 3-char
        prefix id already belongs to a DIFFERENT identity
        (XAUUSD vs XAUJPY on the same bar both mint XAU500L —
        callbacks/outbox files keyed by that id would collide)."""
        with self._lock:
            if self._is_duplicate_locked(identity):
                return None
            alert_id = base_alert_id
            owner = self._id_owner.get(alert_id)
            if owner is not None and owner != identity:
                digest = hashlib.sha256(
                    repr(identity).encode("utf-8")).hexdigest()
                for width in (10, 20, 40):
                    candidate = f"{base_alert_id[:40]}-{digest[:width]}"
                    if self._id_owner.get(candidate) in (None, identity):
                        alert_id = candidate
                        break
                else:
                    n = 2
                    while f"{base_alert_id[:40]}-{digest[:10]}-{n}" \
                            in self._id_owner:
                        n += 1
                    alert_id = f"{base_alert_id[:40]}-{digest[:10]}-{n}"
            key = (identity[0], identity[2])
            prev_last = self._last_alert_bar.get(key)
            self._seen[identity] = alert_id
            self._seen_ids.add(alert_id)
            self._id_owner[alert_id] = identity
            # Out-of-order bars never rewind the cooldown clock.
            self._last_alert_bar[key] = identity[1] \
                if prev_last is None else max(prev_last, identity[1])
            self._prune_locked(keep=identity)
            return alert_id, prev_last

    def _prune_locked(self, keep) -> None:
        cap = self._MAX_SEEN
        if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
            cap = 4096
        while len(self._seen) > cap:
            oldest = next(iter(self._seen))
            if oldest == keep and len(self._seen) > 1:
                # Never evict the claim just made.
                items = list(self._seen.items())
                oldest = items[1][0]
            old_id = self._seen.pop(oldest)
            if self._id_owner.get(old_id) == oldest:
                del self._id_owner[old_id]
                self._seen_ids.discard(old_id)
        while len(self._last_alert_bar) > cap:
            oldest_key = next(iter(self._last_alert_bar))
            if oldest_key == (keep[0], keep[2]) \
                    and len(self._last_alert_bar) > 1:
                oldest_key = list(self._last_alert_bar)[1]
            del self._last_alert_bar[oldest_key]

    def _rollback(self, identity, alert_id, prev_last) -> None:
        """Undo a claim whose render/build failed, so the same
        signal can alert on retry.  The cooldown clock is restored
        only if no later claim advanced it meanwhile."""
        with self._lock:
            if self._seen.get(identity) == alert_id:
                del self._seen[identity]
            if self._id_owner.get(alert_id) == identity:
                del self._id_owner[alert_id]
                self._seen_ids.discard(alert_id)
            key = (identity[0], identity[2])
            claimed_last = identity[1] if prev_last is None \
                else max(prev_last, identity[1])
            if self._last_alert_bar.get(key) == claimed_last:
                if prev_last is None:
                    self._last_alert_bar.pop(key, None)
                else:
                    self._last_alert_bar[key] = prev_last

    def process(self, df, state, signal, *, instrument: str = "XAUUSD",
                mode: str = "swing", features=None,
                forecast=None, chart_style: str | None = None) -> Alert | None:
        """Build and dispatch an alert for ``signal`` at ``state``.

        Returns None when the dedup/cooldown suppresses it.  The
        cooldown is checked before any rendering, so a suppressed
        signal costs nothing.
        """
        identity = self._identity(
            instrument, _safe_attr(signal, "direction"),
            _safe_attr(signal, "index"))
        if identity is None:
            raise ValueError(
                "signal identity is not (instrument, exact bar "
                "index, direction +/-1)")
        if chart_style is not None and chart_style not in charts.STYLES:
            raise ValueError(f"unknown chart style {chart_style!r}")
        if not isinstance(mode, str) or not mode.strip() \
                or len(mode) > 32 or any(
                    not ch.isprintable() for ch in mode):
            raise ValueError("mode is not a short printable string")
        base_alert_id = make_alert_id(
            instrument, identity[1], identity[2])
        claim = self._claim(identity, base_alert_id)
        if claim is None:
            return None
        alert_id, prev_last = claim
        try:
            png = self._render(df, state, signal,
                               style=chart_style or self._chart_style,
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
            alert = build_alert(signal, instrument=instrument,
                                mode=mode, chart_png=bytes(png),
                                forecast_note=forecast_line)
        except BaseException:
            self._rollback(identity, alert_id, prev_last)
            raise
        alert.alert_id = alert_id
        # Dispatch begins: the claim is kept whatever senders do —
        # a sender that delivered is never duplicated by a retry.
        results: list[SendResult] = []
        dispatched: set[int] = set()
        # Snapshot the alert's send-facing fields (tg5a aliasing):
        # a sender mutating alert.text/chart/alert_id once made
        # every later sender dispatch the mutated (owner-only or
        # forged) content.  Restored before each sender.
        _snap_text = alert.text
        _snap_chart = bytes(alert.chart_png) \
            if isinstance(alert.chart_png,
                          (bytearray, memoryview)) else alert.chart_png
        _snap_id = alert.alert_id
        # A senders attribute mutated to a string/dict/huge list
        # after construction must not flood dispatch: only a
        # bounded list/tuple of senders dispatches at all.
        _senders = _safe_attr(self, "senders")
        if not isinstance(_senders, (list, tuple)):
            results.append(SendResult(
                "sender", False, "error",
                "senders is not a list — nothing dispatched"))
            alert.send_results = results
            return alert
        for sender in list(_senders)[:_MAX_SENDERS]:
            if id(sender) in dispatched:
                continue
            dispatched.add(id(sender))
            alert.text = _snap_text
            alert.chart_png = _snap_chart
            alert.alert_id = _snap_id
            send = _safe_attr(sender, "send")
            if not callable(send):
                results.append(SendResult(
                    _sender_channel(sender), False, "error",
                    "sender has no callable send(alert)"))
                continue
            try:
                result = send(alert)
            except KeyboardInterrupt:
                raise  # the owner's stop stays a stop
            except BaseException as exc:  # noqa: BLE001 — isolation:
                # a sender raising SystemExit (conc4b) blocked
                # every later sender while the claim stayed
                # recorded, so no retry could ever deliver.
                mode_value = single_line_text(
                    _safe_attr(sender, "mode"), "", 32)
                results.append(SendResult(
                    _sender_channel(sender), False,
                    mode_value if mode_value in ("live", "outbox",
                                                 "skill")
                    else "error",
                    _exc_detail(exc)))
                continue
            results.append(_normalize_result(sender, result))
        alert.text = _snap_text
        alert.chart_png = _snap_chart
        alert.alert_id = _snap_id
        alert.send_results = results
        return alert
