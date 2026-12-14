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
import smtplib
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

        self.host = _text(host, "GS_SMTP_HOST")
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
        self.user = _text(user, "GS_SMTP_USER")
        _raw_password = password if password is not None else \
            os.environ.get("GS_SMTP_PASSWORD")
        self.password = _raw_password if isinstance(
            _raw_password, str) and _raw_password else None
        self.recipient = _text(recipient, "GS_ALERT_EMAIL_TO")
        self.outbox_dir = outbox.resolve_outbox(outbox_dir)
        _timeout = finite_number(timeout)
        self.timeout = _timeout if _timeout is not None \
            and 0 < _timeout <= 600 else 30.0

    @classmethod
    def from_env(cls, **kw) -> EmailSender:
        return cls(**kw)

    @property
    def mode(self) -> str:
        return "live" if (self.host and self.recipient) else "outbox"

    def build_message(self, alert: Alert) -> EmailMessage:
        # Direction UNKNOWN is unknown (never silently SHORT),
        # score finite-or-unknown, golden is True only, and every
        # header field is single-line sanitized.
        side = direction_value(getattr(alert, "direction", None))
        arrow = {1: "▲ LONG", -1: "▼ SHORT"}.get(side, "• UNKNOWN")
        score = score_number(getattr(alert, "score", None))
        star = " ★ GOLDEN" if score is not None \
            and score >= GOLDEN_SCORE else ""
        score_txt = f"{score:.0f}" if score is not None else "unknown"
        instrument = single_line_text(
            getattr(alert, "instrument", None), "unknown", 64) \
            or "unknown"
        mode = single_line_text(
            getattr(alert, "mode", None), "unknown", 32) or "unknown"
        text = getattr(alert, "text", None)
        if not isinstance(text, str):
            raise TypeError("alert text is not a string")
        if len(text) > _MAX_TEXT_CHARS:
            raise ValueError("alert text exceeds the email cap")
        msg = EmailMessage()
        msg["Subject"] = (f"[GoldenSwing] {arrow} {instrument} "
                          f"score {score_txt}{star} — {mode}")
        msg["From"] = self.user or "goldenswing@localhost"
        msg["To"] = self.recipient or ""
        msg.set_content(clean_multiline_text(text))
        chart = getattr(alert, "chart_png", b"")
        if chart:
            if not isinstance(chart, (bytes, bytearray, memoryview)):
                raise TypeError("alert chart_png is not bytes")
            chart = bytes(chart)
            if len(chart) > MAX_CHART_BYTES:
                raise ValueError(
                    "alert chart_png exceeds the chart size cap")
            if not chart.startswith(_PNG_MAGIC):
                raise ValueError(
                    "alert chart_png does not carry the PNG magic")
            filename = safe_filename_component(
                getattr(alert, "alert_id", None), "alert", 100) + ".png"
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
                    f"outbox write failed: {type(exc).__name__}: {exc}")
            detail = ("wrote " + ", ".join(p.name for p in paths)) \
                if paths else "already in outbox (identical)"
            return SendResult(
                "email", False, "outbox",
                "no GS_SMTP_HOST/GS_ALERT_EMAIL_TO — " + detail)
        try:
            msg = self.build_message(alert)
            if self.port == 465:
                smtp = smtplib.SMTP_SSL(self.host, self.port,
                                        timeout=self.timeout)
            else:
                smtp = smtplib.SMTP(self.host, self.port,
                                    timeout=self.timeout)
            with smtp:
                if self.port != 465:
                    smtp.starttls()
                if self.user and self.password:
                    smtp.login(self.user, self.password)
                smtp.send_message(msg)
            return SendResult("email", True, "live",
                              f"sent to {self.recipient} via {self.host}")
        except Exception as exc:  # noqa: BLE001 — report, don't fake
            return SendResult("email", False, "live",
                              f"send failed: {type(exc).__name__}: {exc}")
