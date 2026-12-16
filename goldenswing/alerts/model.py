"""The Alert model: one signal, its chart, and its full text thesis."""
from __future__ import annotations

import hashlib
import itertools
import math
import numbers
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace

from .narrator import narrate

# --------------------------------------------------------------------- #
# Shared strict-value helpers for the alerts surface.  The rule across
# every alert rendering/serialization path: bool/str are not numbers,
# non-finite/huge numerics are unknown (never inf/nan in output), and
# text fields are single-line (no injected fake lines).
# --------------------------------------------------------------------- #
#: Digit-bomb bound: an exact int past this is junk, never a
#: ticket/count/index/size — str(10**100000) alone is a DoS.
MAX_EXACT_INT = 10 ** 18
#: Per-field magnitude bounds: a price/PnL of 1e308 is finite but
#: formatting it is a 300-digit lie; past the bound it is unknown.
MAX_PRICE = 1e12
MAX_MONEY = 1e15
MAX_R = 1e6
GOLDEN_SCORE = 60.0
MAX_TARGETS = 10
MAX_FACTORS = 50
MAX_CHART_BYTES = 20 * 1024 * 1024


def finite_number(value) -> float | None:
    """Exact finite real number or None (bool/str/bytes/huge refused)."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def bounded_number(value, cap: float) -> float | None:
    """Finite number within +/-cap or None (unknown)."""
    out = finite_number(value)
    return out if out is not None and abs(out) <= cap else None


def price_number(value) -> float | None:
    """A positive, sane-magnitude price or None."""
    out = bounded_number(value, MAX_PRICE)
    return out if out is not None and out > 0 else None


def score_number(value) -> float | None:
    """A score on its 0-100 scale or None (unknown, never clamped
    into a fabricated 100)."""
    out = finite_number(value)
    return out if out is not None and 0.0 <= out <= 100.0 else None


def exact_int(value) -> int | None:
    """Exact integer or None (bool/float/str refused, digit bombs
    past 1e18 refused before any str() of them)."""
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        return None
    try:
        # Exact underlying value for int subclasses: a lying
        # __int__ once forged direction 0 into LONG (tg5a).
        out = int.__int__(value) if isinstance(value, int) \
            else int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if abs(out) <= MAX_EXACT_INT else None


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
    # Dynamic text is DATA, never markup: neutralise the Telegram
    # span markers so a factor/instrument cannot inject bold/code
    # spans into the rendered message.
    cleaned = cleaned.replace("`", "'").replace("**", "* *")
    out = " ".join(cleaned.split())
    lim = exact_int(limit) if limit is not None else None
    if lim is not None:
        if lim <= 0:
            return ""
        if len(out) > lim:
            out = out[:lim - 1].rstrip() + "…" if lim > 1 else "…"
    return out


def clean_multiline_text(value, default: str = "") -> str:
    """Body text: newlines/tabs kept, other controls and lone
    surrogates dropped so the text always encodes as UTF-8."""
    if not isinstance(value, str):
        return default
    # Line separators become line breaks and other non-printables
    # (C0/C1, bidi, lone surrogates) become spaces — dropping them
    # joined words into fabricated tokens.  NFC so composed and
    # decomposed forms agree.
    value = (value.replace("\r\n", "\n").replace("\r", "\n")
             .replace("\u2028", "\n").replace("\u2029", "\n"))
    return unicodedata.normalize("NFC", "".join(
        ch if ch in "\t\n" or ch.isprintable() else " "
        for ch in value))


_SAFE_COMPONENT_RE = re.compile(r"[^A-Za-z0-9_-]+")


def safe_filename_component(value, fallback: str = "alert",
                            max_len: int = 100) -> str:
    """One confined filename component from junk: safe alphabet
    only (no separators, dots, controls or spaces), bounded, with a
    hash suffix when truncation/emptying would collide identities."""
    lim = exact_int(max_len)
    lim = 100 if lim is None else max(1, min(lim, 200))
    raw = value if isinstance(value, str) else (
        str(value) if exact_int(value) is not None else "")
    # The fallback is confined too: "../../etc" as a fallback once
    # rode straight through as the component.
    safe_fallback = _SAFE_COMPONENT_RE.sub(
        "_", fallback if isinstance(fallback, str) else ""
    ).strip("_-") or "alert"
    cleaned = _SAFE_COMPONENT_RE.sub("_", raw).strip("_-")
    if not cleaned:
        if raw.strip():
            digest = hashlib.sha256(
                raw.encode("utf-8", "replace")).hexdigest()[:8]
            cleaned = f"{safe_fallback}-{digest}"
        else:
            cleaned = safe_fallback
    if len(cleaned) > lim:
        digest = hashlib.sha256(
            raw.encode("utf-8", "replace")).hexdigest()[:12]
        if lim <= len(digest):
            return digest[:lim]
        keep = lim - len(digest) - 1
        cleaned = f"{cleaned[:keep]}-{digest}" if keep >= 1 \
            else digest[:lim]
    return cleaned[:lim]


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
        entry = price_number(self.entry_ref)
        stop = price_number(self.invalidation)
        side = direction_value(getattr(self, "direction", None))
        if entry is None or stop is None or side is None:
            return float("nan")
        if (side == 1 and stop > entry) or \
                (side == -1 and stop < entry):
            return float("nan")     # wrong-side stop: no risk leg
        distance = bounded_number(abs(entry - stop), MAX_PRICE)
        return distance if distance is not None else float("nan")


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
        return f"{tag}X{side}"     # unknown index, never bar 0
    digits = str(abs(index))
    prefix = f"{tag}N" if index < 0 else tag
    if len(prefix) + len(digits) + 1 <= 64:
        return f"{prefix}{digits}{side}"
    digest = hashlib.sha256(
        f"{single_line_text(instrument)}|{index}|{side}".encode(
            "utf-8", "replace")).hexdigest()[:40]
    return f"{tag}{digest}{side}"


def _timestamp_text(ts) -> str:
    """Aware datetimes convert to UTC and say so; naive datetimes
    render WITHOUT a UTC claim (their zone is unknown); epoch
    numbers and strings are unknown — never dressed as a time."""
    if not isinstance(ts, datetime):
        return "unknown time"
    try:
        if ts.tzinfo is not None and ts.utcoffset() is not None:
            return ts.astimezone(timezone.utc).strftime(
                "%Y-%m-%d %H:%M UTC")
        return ts.strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001 — junk stamp is unknown
        return "unknown time"


def _clean_factors(factors) -> list[str]:
    if not isinstance(factors, (list, tuple)):
        return []
    out = []
    for factor in factors[:MAX_FACTORS]:
        cleaned = single_line_text(factor, "", 500)
        if cleaned:
            out.append(cleaned)
    return out


def build_alert_text(a: Alert) -> str:
    """The full thesis as plain text — Telegram caption / email body.

    Render-side honesty mirrors build_alert's gate: wrong-side or
    out-of-bound geometry reads unknown per field (never presented
    as fact), target indices are preserved (junk T2 stays T2
    unknown, T3 is never renumbered into it), a single zone bound
    leaves the other unknown, and GOLDEN derives from the score
    threshold, not a flag that can contradict it."""
    label = a.direction_label
    side = direction_value(getattr(a, "direction", None))
    icon = {"LONG": "🟢", "SHORT": "🔴"}.get(label, "⚪")
    arrow = {"LONG": "▲", "SHORT": "▼"}.get(label, "•")
    instrument = single_line_text(
        getattr(a, "instrument", None), "unknown", 64) or "unknown"
    mode = single_line_text(getattr(a, "mode", None), "unknown", 32) \
        or "unknown"
    kind = single_line_text(getattr(a, "kind", None), "unknown", 64) \
        or "unknown"
    score = score_number(getattr(a, "score", None))
    star = " ★ GOLDEN SWING" if score is not None \
        and score >= GOLDEN_SCORE else ""
    entry = price_number(getattr(a, "entry_ref", None))

    def _fmt(v):
        f = price_number(v)
        return f"{f:,.1f}" if f is not None else "unknown"

    def _correct_side(v, *, stop: bool):
        f = price_number(v)
        if f is None or entry is None or side is None:
            return None
        if stop:
            return f if (f <= entry if side == 1 else f >= entry) \
                else None
        return f if (f > entry if side == 1 else f < entry) else None

    zone = a.entry_zone if isinstance(
        getattr(a, "entry_zone", None), (list, tuple)) else ()
    zlo_v = price_number(zone[0]) if len(zone) >= 1 else None
    zhi_v = price_number(zone[1]) if len(zone) >= 2 else None
    if len(zone) != 2 or (zlo_v is not None and zhi_v is not None
                          and zlo_v > zhi_v):
        zlo = zhi = "unknown"
        if len(zone) == 1 and zlo_v is not None:
            zlo = f"{zlo_v:,.1f}"
    else:
        zlo = f"{zlo_v:,.1f}" if zlo_v is not None else "unknown"
        zhi = f"{zhi_v:,.1f}" if zhi_v is not None else "unknown"
    stop_v = _correct_side(getattr(a, "invalidation", None), stop=True)
    # A fractional score keeps its fraction: 59.6 must not print
    # as "score 60" beside a missing GOLDEN star.
    score_txt = (f"{score:.0f}" if score is not None
                 and float(score).is_integer()
                 else f"{score:.1f}" if score is not None else "")
    lines = [
        f"{icon} {arrow} {label} {instrument} — "
        f"score {score_txt}{star}" if score is not None else
        f"{icon} {arrow} {label} {instrument} — score unknown",
        (f"Mode: {mode} · Setup: {kind} · "
         f"{_timestamp_text(getattr(a, 'timestamp', None))}"),
        "",
        (f"Entry: {_fmt(entry)} (zone {zlo}–{zhi})"),
        "Stop (invalidation): "
        + (f"{stop_v:,.1f}" if stop_v is not None else "unknown"),
    ]
    targets = a.targets if isinstance(
        getattr(a, "targets", None), (list, tuple)) else []
    if targets:
        shown = []
        prev = None
        for j, t in enumerate(targets[:MAX_TARGETS]):
            tv = _correct_side(t, stop=False)
            # A ladder leg must advance past the previous shown
            # leg; a duplicate/regressing leg is unknown at its
            # own index, never presented as a real rung.
            if tv is not None and prev is not None and side is not None \
                    and not (tv > prev if side == 1 else tv < prev):
                tv = None
            if tv is not None:
                prev = tv
            shown.append(f"T{j + 1} "
                         + (f"{tv:,.1f}" if tv is not None
                            else "unknown"))
        line = "Targets: " + " · ".join(shown)
        if len(targets) > MAX_TARGETS:
            line += f" · … (+{len(targets) - MAX_TARGETS} more)"
        lines.append(line)
    else:
        lines.append("Targets: unknown (none recorded)")
    atr = bounded_number(getattr(a, "atr", None), MAX_PRICE)
    risk = None
    if entry is not None and stop_v is not None:
        risk = bounded_number(abs(entry - stop_v), MAX_PRICE)
    if atr is not None and atr > 0 and risk is not None and risk > 0:
        ratio = bounded_number(risk / atr, MAX_R)
        if ratio is not None:
            lines.append(
                f"Risk distance: {risk:.1f} ({ratio:.2f}x ATR)")
    lines.append("")
    factors = _clean_factors(getattr(a, "factors", None))
    # Narrate from a sanitized shim: junk factors/score/targets can
    # never crash the narrator or leak a repr/inf into the thesis.
    # T1 keeps its slot: a junk/wrong-side first target is unknown
    # there, never promoted from T2.
    t1 = _correct_side(targets[0], stop=False) if targets else None
    shim = SimpleNamespace(
        factors=factors, direction=side,
        targets=[t1] if targets else [], score=score)
    try:
        narration = single_line_text(narrate(shim), "", 2000)
    except Exception:  # noqa: BLE001 — narration is presentation
        narration = ""
    if narration and not re.search(r"\b(?:inf|nan)\b", narration,
                                   re.IGNORECASE):
        lines.append(narration)
        lines.append("")
    if factors:
        lines.append("Backing:")
        for factor in factors:
            lines.append(f"• {factor}")
    else:
        lines.append("Backing: none recorded")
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
    wrong lengths, non-numeric members) and wrong-side geometry
    are refused cleanly — never char-shredded into a plausible-
    looking alert.  An out-of-scale score reads unknown and is
    never golden; GOLDEN derives from the 60 threshold alone."""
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
    if len(targets) > MAX_TARGETS:
        raise ValueError(f"signal targets exceed {MAX_TARGETS} legs")
    if len(factors_raw) > MAX_FACTORS:
        raise ValueError(f"signal factors exceed {MAX_FACTORS}")
    if not isinstance(chart_png, (bytes, bytearray, memoryview)):
        raise TypeError("chart_png is not bytes")
    if len(chart_png) > MAX_CHART_BYTES:
        raise ValueError("chart_png exceeds the chart size cap")
    direction = direction_value(_require(signal, "direction"))
    if direction is None:
        raise ValueError("signal direction is not exactly +/-1")
    # Geometry is authoritative here: positive sane prices, zone
    # ordered low-high, stop on the loss side (== entry is the
    # zero-distance shape execution refuses downstream), targets
    # strictly ahead in order.  Wrong-side geometry never becomes
    # a plausible-looking alert.
    entry = price_number(_require(signal, "entry_ref"))
    stop = price_number(_require(signal, "invalidation"))
    if entry is None or stop is None:
        raise ValueError("signal entry/stop is not a positive price")
    if any(price_number(v) is None for v in zone) or zone[0] > zone[1]:
        raise ValueError("signal entry_zone is not ordered positive "
                         "prices")
    if any(price_number(t) is None for t in targets):
        raise ValueError("signal targets are not positive prices")
    if direction == 1:
        if stop > entry or any(t <= entry for t in targets) or any(
                b <= a for a, b in itertools.pairwise(targets)):
            raise ValueError("long signal geometry is wrong-side")
    else:
        if stop < entry or any(t >= entry for t in targets) or any(
                b >= a for a, b in itertools.pairwise(targets)):
            raise ValueError("short signal geometry is wrong-side")
    score = score_number(_require(signal, "score"))
    is_golden = score is not None and score >= GOLDEN_SCORE
    atr = bounded_number(_require(signal, "atr"), MAX_PRICE)

    a = Alert(
        alert_id=make_alert_id(instrument, index, direction),
        instrument=instrument,
        mode=mode,
        direction=direction,
        kind=kind,
        score=score if score is not None else float("nan"),
        is_golden=is_golden,
        entry_ref=entry,
        entry_zone=(zone[0], zone[1]),
        invalidation=stop,
        targets=targets,
        factors=_clean_factors(factors_raw),
        timestamp=_require(signal, "timestamp"),
        bar_index=index,
        atr=atr if atr is not None and atr > 0 else float("nan"),
        forecast_note=single_line_text(forecast_note, "", 1000) or None,
        chart_png=bytes(chart_png),
    )
    a.text = build_alert_text(a)
    return a
