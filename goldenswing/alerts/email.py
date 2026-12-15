"""Email sender — smtplib, chart PNG attached, outbox fallback.

Configuration (environment):

- ``GS_SMTP_HOST`` / ``GS_SMTP_PORT`` (default 587, STARTTLS;
  port 465 uses implicit SSL)
- ``GS_SMTP_USER`` / ``GS_SMTP_PASSWORD`` (login, optional for
  unauthenticated relays)
- ``GS_ALERT_EMAIL_TO`` — recipient
- ``GS_ALERT_OUTBOX``   — outbox dir for offline mode (optional)

Live only when host AND recipient are set; otherwise outbox mode.
"""
from __future__ import annotations

import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from . import outbox
from .model import (
    GOLDEN_SCORE,
    MAX_CHART_BYTES,
    Alert,
    SendResult,
    clean_multiline_text,
    direction_value,
    finite_number,
    safe_filename_component,
    score_number,
    single_line_text,
)

_MAX_TEXT_CHARS = 100_000
_PNG_MAGIC = b"\x89PNG"
_DETAIL_CAP = 1000
_LOCAL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+\-/=?^_`{|}~]+$")
_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?$")


def _safe(obj, name, default=None):
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 — raising property = missing
        return default


def _valid_host(value) -> str | None:
    """One SMTP host: DNS labels / IPv4 / bracketed IPv6.

    ``evil.com@attacker.example`` and ``host/path`` once read as
    live hosts — the address the mail actually went to was not
    the one configured."""
    if not isinstance(value, str):
        return None
    host = value.strip()
    if not host or len(host) > 253:
        return None
    if host.startswith("[") and host.endswith("]"):
        inner = host[1:-1]
        return host if inner and all(
            c in "0123456789abcdefABCDEF:." for c in inner) else None
    labels = host.rstrip(".").split(".")
    if any(not _LABEL_RE.match(label) for label in labels):
        return None
    return host


def _valid_address(value) -> str | None:
    """ONE mailbox, never a list: a comma/semicolon recipient
    once fanned the alert to every address in the string, and
    angle-bracket/display forms are header shapes, not config."""
    if not isinstance(value, str):
        return None
    addr = value.strip()
    if not addr or len(addr) > 254 or addr.count("@") != 1:
        return None
    local, domain = addr.split("@")
    if not _LOCAL_RE.match(local) or local.startswith(".") \
            or local.endswith(".") or ".." in local:
        return None
    if _valid_host(domain) is None or domain.startswith("["):
        return None
    return addr


class EmailSender:
    def __init__(self, host: str | None = None, port: int | None = None,
                 user: str | None = None, password: str | None = None,
                 recipient: str | None = None,
                 outbox_dir: str | Path | None = None,
                 timeout: float = 30.0):
        def _text(val, env_name):
            raw = val if val is not None else os.environ.get(
                env_name)
            # A blank host/recipient is unconfigured (outbox),
            # never a live sender addressed at spaces.  Header
            # junk (CRLF/controls/surrogates) is unconfigured too —
            # refused cleanly here, never a header-injection crash
            # at build/send time.
            if not isinstance(raw, str) or not raw.strip():
                return None
            cleaned = raw.strip()
            if any(not ch.isprintable() for ch in cleaned):
                return None
            if any(ch.isspace() for ch in cleaned):
                return None
            return cleaned

        self.host = _valid_host(
            host if host is not None
            else os.environ.get("GS_SMTP_HOST"))
        # Config lane: a bad GS_SMTP_PORT falls back to 587,
        # never crashes sender construction.  Bool is not
        # port 1 and 587.9 is not a port.
        _raw_port = port if port is not None else os.environ.get(
            "GS_SMTP_PORT", "587")
        try:
            _port = int(str(_raw_port).strip(), 10) \
                if isinstance(_raw_port, str) else (
                    _raw_port if isinstance(_raw_port, int)
                    and not isinstance(_raw_port, bool) else 0)
        except ValueError:
            _port = 587
        self.port = _port if 1 <= _port <= 65535 else 587
        _raw_user = user if user is not None else os.environ.get(
            "GS_SMTP_USER")
        # A login name may be a bare username or an address;
        # either way it is one printable token, never a list.
        self.user = _valid_address(_raw_user) or (
            _text(user, "GS_SMTP_USER")
            if isinstance(_raw_user, str)
            and "," not in _raw_user and ";" not in _raw_user
            and "<" not in _raw_user and ">" not in _raw_user
            else None)
        _raw_password = password if password is not None else \
            os.environ.get("GS_SMTP_PASSWORD")
        self.password = _raw_password if isinstance(
            _raw_password, str) and _raw_password else None
        self.recipient = _valid_address(
            recipient if recipient is not None
            else os.environ.get("GS_ALERT_EMAIL_TO"))
        self.outbox_dir = outbox.resolve_outbox(outbox_dir)
        _timeout = finite_number(timeout)
        self.timeout = _timeout if _timeout is not None \
            and 0 < _timeout <= 600 else 30.0

    @classmethod
    def from_env(cls, **kw) -> EmailSender:
        return cls(**kw)

    def _host(self):
        return _valid_host(_safe(self, "host"))

    def _recipient(self):
        return _valid_address(_safe(self, "recipient"))

    def _user(self):
        user = _safe(self, "user")
        if _valid_address(user):
            return user.strip()
        if isinstance(user, str) and user.strip() and all(
                ch.isprintable() and not ch.isspace()
                and ch not in ",;<>" for ch in user.strip()):
            return user.strip()
        return None

    def _port(self) -> int:
        port = _safe(self, "port")
        if isinstance(port, bool) or not isinstance(port, int) \
                or not 1 <= port <= 65535:
            return 587
        return port

    def _timeout(self) -> float:
        value = finite_number(_safe(self, "timeout"))
        return value if value is not None \
            and 0 < value <= 600 else 30.0

    def _detail(self, text: str) -> str:
        """Detail with the SMTP password redacted and capped —
        an auth exception echoing the password once rode the
        result into journals."""
        out = text[:4000]
        password = _safe(self, "password")
        if isinstance(password, str) and password:
            out = out.replace(password, "<redacted>")
        out = re.sub(r"/bot[^/\s\"']+", "/bot<redacted>", out)
        out = re.sub(r"\bbot\d+:[A-Za-z0-9_\-]+", "bot<redacted>", out)
        return out[:_DETAIL_CAP]

    @property
    def mode(self) -> str:
        # Revalidated at use: a recipient mutated to a comma
        # list after construction is unconfigured, not live.
        return "live" if (self._host() and self._recipient()) \
            else "outbox"

    def build_message(self, alert: Alert) -> EmailMessage:
        # Direction UNKNOWN is unknown (never silently SHORT),
        # score finite-or-unknown, golden is True only, and every
        # header field is single-line sanitized.
        side = direction_value(_safe(alert, "direction"))
        arrow = {1: "▲ LONG", -1: "▼ SHORT"}.get(side, "• UNKNOWN")
        score = score_number(_safe(alert, "score"))
        star = " ★ GOLDEN" if score is not None \
            and score >= GOLDEN_SCORE else ""
        score_txt = f"{score:.0f}" if score is not None else "unknown"
        instrument = single_line_text(
            _safe(alert, "instrument"), "unknown", 64) \
            or "unknown"
        mode = single_line_text(
            _safe(alert, "mode"), "unknown", 32) or "unknown"
        text = _safe(alert, "text")
        if not isinstance(text, str):
            raise TypeError("alert text is not a string")
        if len(text) > _MAX_TEXT_CHARS:
            raise ValueError("alert text exceeds the email cap")
        msg = EmailMessage()
        msg["Subject"] = (f"[GoldenSwing] {arrow} {instrument} "
                          f"score {score_txt}{star} — {mode}")
        msg["From"] = self._user() or "goldenswing@localhost"
        msg["To"] = self._recipient() or ""
        msg.set_content(clean_multiline_text(text))
        chart = _safe(alert, "chart_png", b"")
        if chart:
            if not isinstance(chart, (bytes, bytearray, memoryview)):
                raise TypeError("alert chart_png is not bytes")
            if len(chart) > MAX_CHART_BYTES:
                # Length before the copy (see outbox).
                raise ValueError(
                    "alert chart_png exceeds the chart size cap")
            try:
                chart = bytes(chart)
            except (ValueError, BufferError) as exc:
                raise TypeError(
                    "alert chart_png is unreadable") from exc
            if not chart.startswith(_PNG_MAGIC):
                raise ValueError(
                    "alert chart_png does not carry the PNG magic")
            filename = safe_filename_component(
                _safe(alert, "alert_id"), "alert", 100) + ".png"
            msg.add_attachment(chart, maintype="image",
                               subtype="png", filename=filename)
        return msg

    def send(self, alert: Alert) -> SendResult:
        if self.mode == "outbox":
            try:
                paths = outbox.write_alert(
                    self.outbox_dir, alert, "email")
            except Exception as exc:  # noqa: BLE001 — report, don't crash
                return SendResult(
                    "email", False, "outbox",
                    self._detail(
                        f"outbox write failed: "
                        f"{type(exc).__name__}: {exc}"))
            detail = ("wrote " + ", ".join(p.name for p in paths)) \
                if paths else "already in outbox (identical)"
            return SendResult(
                "email", False, "outbox",
                "no GS_SMTP_HOST/GS_ALERT_EMAIL_TO — " + detail)
        try:
            msg = self.build_message(alert)
            host, port = self._host(), self._port()
            # Explicit verifying context: never rely on
            # smtplib's implicit-context defaults for the
            # credential-bearing connection.
            context = ssl.create_default_context()
            if port == 465:
                smtp = smtplib.SMTP_SSL(host, port,
                                        timeout=self._timeout(),
                                        context=context)
            else:
                smtp = smtplib.SMTP(host, port,
                                    timeout=self._timeout())
            with smtp:
                if port != 465:
                    smtp.starttls(context=context)
                user = self._user()
                password = _safe(self, "password")
                if user and isinstance(password, str) and password:
                    smtp.login(user, password)
                refused = smtp.send_message(msg)
            if refused:
                # send_message returns per-recipient refusals
                # instead of raising when some are refused —
                # a refused recipient is not a delivery.
                names = ", ".join(sorted(
                    str(k) for k in refused))[:200]
                return SendResult(
                    "email", False, "live",
                    self._detail(
                        f"recipient refused: {names}"))
            return SendResult(
                "email", True, "live",
                f"sent to {self._recipient()} via {host}")
        except Exception as exc:  # noqa: BLE001 — report, don't fake
            return SendResult(
                "email", False, "live",
                self._detail(
                    f"send failed: {type(exc).__name__}: {exc}"))
