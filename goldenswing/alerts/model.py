"""The Alert model: one signal, its chart, and its full text thesis."""
from __future__ import annotations

import hashlib
import math
import numbers
import re
from dataclasses import dataclass, field
from types import SimpleNamespace

from .narrator import narrate


# --------------------------------------------------------------------- #
# Shared strict-value helpers for the alerts surface.  The rule across
# every alert rendering/serialization path: bool/str are not numbers,
# non-finite/huge numerics are unknown (never inf/nan in output), and
# text fields are single-line (no injected fake lines).
# --------------------------------------------------------------------- #
def finite_number(value) -> float | None:
    """Exact finite real number or None (bool/str/bytes/huge refused)."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def exact_int(value) -> int | None:
    """Exact integer or None (bool/float/str refused)."""
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        return None
    return int(value)


def direction_value(value) -> int | None:
    """Exactly +1/-1 (exact int) or None — unknown, never SHORT."""
    ivalue = exact_int(value)
    return ivalue if ivalue in (1, -1) else None


def single_line_text(value, default: str = "",
                     limit: int | None = None) -> str:
    """A str as one printable line: controls/surrogates/newlines
    become spaces and whitespace collapses.  Non-str is ``default``
    (never a repr of junk)."""
    if not isinstance(value, str):
        return default
    cleaned = "".join(
        ch if ch.isprintable() else " " for ch in value)
    out = " ".join(cleaned.split())
    if limit is not None and len(out) > limit:
        out = out[:max(0, limit - 1)].rstrip() + "…"
    return out


def clean_multiline_text(value, default: str = "") -> str:
    """Body text: newlines/tabs kept, other controls and lone
    surrogates dropped so the text always encodes as UTF-8."""
    if not isinstance(value, str):
        return default
    return "".join(
        ch for ch in value
        if ch in "\t\n" or (ch.isprintable()))


_SAFE_COMPONENT_RE = re.compile(r"[^A-Za-z0-9_-]+")


def safe_filename_component(value, fallback: str = "alert",
                            max_len: int = 100) -> str:
    """One confined filename component from junk: safe alphabet
    only (no separators, dots, controls or spaces), bounded, with a
    hash suffix when truncation/emptying would collide identities."""
    raw = value if isinstance(value, str) else (
        str(value) if exact_int(value) is not None else "")
    cleaned = _SAFE_COMPONENT_RE.sub("_", raw).strip("_-")
    if not cleaned:
        if raw.strip():
            digest = hashlib.sha256(
                raw.encode("utf-8", "replace")).hexdigest()[:8]
            return f"{fallback}-{digest}"
        return fallback
    if len(cleaned) > max_len:
        digest = hashlib.sha256(
            raw.encode("utf-8", "replace")).hexdigest()[:12]
        keep = max(1, max_len - len(digest) - 1)
        cleaned = f"{cleaned[:keep]}-{digest}"
    return cleaned


@dataclass
class SendResult:
    """Outcome of one sender attempting one alert.  ``delivered`` is
    only True when the message actually left the machine — outbox
    writes report ``delivered=False`` with mode ``"outbox"``."""

    channel: str            # "telegram" | "email"
    delivered: bool
    mode: str               # "live" | "outbox"
    detail: str = ""

    def __post_init__(self):
        # Strict at construction: delivered is True only, text
        # fields are single-line strings (never junk reprs).
        self.channel = single_line_text(self.channel, "unknown", 64) \
            or "unknown"
        self.delivered = self.delivered is True
        self.mode = single_line_text(self.mode, "unknown", 32) \
            or "unknown"
        self.detail = single_line_text(self.detail, "", 500)


def send_failure_detail(result) -> str | None:
    """The failure detail when a send REPORTED non-delivery, else
    None.  Senders answer with a SendResult; ``delivered=False``
    means the message never left (e.g. a document refused for
    exceeding Telegram's 50MB cap) — a caller that ignores the
    return value turns that refusal into silence for the owner.
    Senders returning None reported nothing; treat as delivered.
    Only ``delivered is True`` counts as delivered, and the detail
    is always a single-line string."""
    if result is None:
        return None
    try:
        delivered = getattr(result, "delivered", False)
        detail = getattr(result, "detail", "")
    except Exception:  # noqa: BLE001 — junk result is a failure
        return "send failed"
    if delivered is True:
        return None
    return single_line_text(detail, "", 500) or "send failed"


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
        value = direction_value(self.direction)
        if value == 1:
            return "LONG"
        if value == -1:
            return "SHORT"
        return "UNKNOWN"

    def risk_distance(self) -> float:
        entry = finite_number(self.entry_ref)
        stop = finite_number(self.invalidation)
        if entry is None or stop is None:
            return float("nan")
        distance = abs(entry - stop)
        return distance if math.isfinite(distance) else float("nan")


def make_alert_id(instrument: str, bar_index: int, direction: int) -> str:
    """Compact, callback-safe id (Telegram callback_data is capped at
    64 bytes): e.g. ``XAU50412L``.  Bounded to 64 chars even for a
    monster bar index (hashed then — dedup identity in the service
    is the full instrument+bar+direction tuple, not this prefix)."""
    tag = "".join(ch for ch in single_line_text(instrument).upper()
                  if ch.isalnum())[:3] or "GS"
    index = exact_int(bar_index)
    side = {1: "L", -1: "S"}.get(direction_value(direction), "X")
    if index is None:
        return f"{tag}0{side}"
    digits = str(abs(index))
    prefix = f"{tag}N" if index < 0 else tag
    if len(prefix) + len(digits) + 1 <= 64:
        return f"{prefix}{digits}{side}"
    digest = hashlib.sha256(
        f"{single_line_text(instrument)}|{index}|{side}".encode(
            "utf-8", "replace")).hexdigest()[:40]
    return f"{tag}{digest}{side}"


def _timestamp_text(ts) -> str:
    if isinstance(ts, str):
        return single_line_text(ts, "unknown time", 64) \
            or "unknown time"
    strftime = getattr(ts, "strftime", None)
    if callable(strftime):
        try:
            rendered = strftime("%Y-%m-%d %H:%M UTC")
        except Exception:  # noqa: BLE001 — junk stamp is unknown
            return "unknown time"
        return single_line_text(rendered, "unknown time", 64) \
            or "unknown time"
    if finite_number(ts) is not None:
        return single_line_text(str(ts), "unknown time", 64)
    return "unknown time"


def _clean_factors(factors) -> list[str]:
    if not isinstance(factors, (list, tuple)):
        return []
    out = []
    for factor in factors:
        cleaned = single_line_text(factor, "", 500)
        if cleaned:
            out.append(cleaned)
    return out


def build_alert_text(a: Alert) -> str:
    """The full thesis as plain text — Telegram caption / email body."""
    label = a.direction_label
    icon = {"LONG": "🟢", "SHORT": "🔴"}.get(label, "⚪")
    arrow = {"LONG": "▲", "SHORT": "▼"}.get(label, "•")
    instrument = single_line_text(
        getattr(a, "instrument", None), "unknown", 64) or "unknown"
    mode = single_line_text(getattr(a, "mode", None), "unknown", 32) \
        or "unknown"
    kind = single_line_text(getattr(a, "kind", None), "unknown", 64) \
        or "unknown"
    star = " ★ GOLDEN SWING" if getattr(a, "is_golden", None) is True \
        else ""

    def _fmt(v):
        f = finite_number(v)
        return f"{f:,.1f}" if f is not None else "unknown"

    zone = a.entry_zone if isinstance(
        getattr(a, "entry_zone", None), (list, tuple)) else ()
    zlo = _fmt(zone[0]) if len(zone) > 0 else "unknown"
    zhi = _fmt(zone[1]) if len(zone) > 1 else zlo
    score = finite_number(getattr(a, "score", None))
    lines = [
        f"{icon} {arrow} {label} {instrument} — "
        f"score {score:.0f}{star}" if score is not None else
        f"{icon} {arrow} {label} {instrument} — "
        f"score unknown{star}",
        (f"Mode: {mode} · Setup: {kind} · "
         f"{_timestamp_text(getattr(a, 'timestamp', None))}"),
        "",
        (f"Entry: {_fmt(getattr(a, 'entry_ref', None))} "
         f"(zone {zlo}–{zhi})"),
        f"Stop (invalidation): {_fmt(getattr(a, 'invalidation', None))}",
    ]
    targets = a.targets if isinstance(
        getattr(a, "targets", None), (list, tuple)) else []
    shown = [_fmt(t) for t in targets if finite_number(t) is not None]
    if shown:
        lines.append("Targets: " + " · ".join(
            f"T{j + 1} {t}" for j, t in enumerate(shown)))
    atr = finite_number(getattr(a, "atr", None))
    risk = finite_number(a.risk_distance()) \
        if isinstance(a, Alert) else None
    if atr is not None and atr > 0 and risk is not None:
        ratio = risk / atr
        if math.isfinite(ratio):
            lines.append(
                f"Risk distance: {risk:.1f} ({ratio:.2f}x ATR)")
    lines.append("")
    factors = _clean_factors(getattr(a, "factors", None))
    # Narrate from a sanitized shim: junk factors/score/targets can
    # never crash the narrator or leak a repr/inf into the thesis.
    shim = SimpleNamespace(
        factors=factors,
        direction=direction_value(getattr(a, "direction", None)),
        targets=[finite_number(t) for t in targets
                 if finite_number(t) is not None],
        score=score)
    try:
        narration = single_line_text(narrate(shim), "", 2000)
    except Exception:  # noqa: BLE001 — narration is presentation
        narration = ""
    if narration and not re.search(r"\b(?:inf|nan)\b", narration,
                                   re.IGNORECASE):
        lines.append(narration)
        lines.append("")
    lines.append("Backing:")
    for factor in factors:
        lines.append(f"• {factor}")
    note = single_line_text(getattr(a, "forecast_note", None), "", 1000)
    if note:
        lines.append("")
        lines.append(note)
    return "\n".join(lines)


def _require(signal, name):
    sentinel = object()
    value = getattr(signal, name, sentinel)
    if value is sentinel:
        raise TypeError(f"signal has no {name}")
    return value


def _finite_list(value, name) -> list[float]:
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"signal {name} is not a list/tuple")
    out = []
    for item in value:
        number = finite_number(item)
        if number is None:
            raise ValueError(f"signal {name} holds a non-finite/"
                             "non-numeric value")
        out.append(number)
    return out


def build_alert(signal, *, instrument: str = "XAUUSD", mode: str = "swing",
                chart_png: bytes = b"",
                forecast_note: str | None = None) -> Alert:
    """Assemble an Alert from a GoldenSignal (text built eagerly).

    Structural junk (entry_zone/factors/targets as strings, dicts,
    wrong lengths, non-numeric members) is refused cleanly — never
    char-shredded into a plausible-looking alert.  Scalar junk
    (bool/str/huge score or prices) reads as unknown in the text."""
    instrument = single_line_text(instrument, "", 64)
    if not instrument:
        raise ValueError("alert instrument is not a non-empty string")
    mode = single_line_text(mode, "", 32)
    if not mode:
        raise ValueError("alert mode is not a non-empty string")
    index = exact_int(_require(signal, "index"))
    if index is None:
        raise TypeError("signal index is not an exact integer")
    kind = single_line_text(_require(signal, "kind"), "", 64)
    if not kind:
        raise TypeError("signal kind is not a non-empty string")
    zone_raw = _require(signal, "entry_zone")
    if not isinstance(zone_raw, (list, tuple)) or len(zone_raw) != 2:
        raise TypeError("signal entry_zone is not a 2-item list/tuple")
    zone = _finite_list(zone_raw, "entry_zone")
    targets = _finite_list(_require(signal, "targets"), "targets")
    factors_raw = _require(signal, "factors")
    if not isinstance(factors_raw, (list, tuple)) or any(
            not isinstance(f, str) for f in factors_raw):
        raise TypeError("signal factors is not a list/tuple of strings")
    if not isinstance(chart_png, (bytes, bytearray, memoryview)):
        raise TypeError("chart_png is not bytes")
    direction = _require(signal, "direction")
    score = finite_number(_require(signal, "score"))
    try:
        is_golden = _require(signal, "is_golden") is True
    except Exception:  # noqa: BLE001 — property over junk score
        is_golden = score is not None and score >= 60.0

    def _scalar(name):
        value = finite_number(_require(signal, name))
        return value if value is not None else float("nan")

    a = Alert(
        alert_id=make_alert_id(instrument, index, direction),
        instrument=instrument,
        mode=mode,
        direction=direction,
        kind=kind,
        score=score if score is not None else float("nan"),
        is_golden=is_golden,
        entry_ref=_scalar("entry_ref"),
        entry_zone=(zone[0], zone[1]),
        invalidation=_scalar("invalidation"),
        targets=targets,
        factors=_clean_factors(factors_raw),
        timestamp=_require(signal, "timestamp"),
        bar_index=index,
        atr=_scalar("atr"),
        forecast_note=single_line_text(forecast_note, "", 1000) or None,
        chart_png=bytes(chart_png),
    )
    a.text = build_alert_text(a)
    return a
