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

import base64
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
    exact_int,
    exact_str,
    finite_number,
    format_score,
    safe_filename_component,
    score_number,
    single_line_text,
    snapshot_bytes,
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
    # Stored host wins (tg6a): a str subclass whose strip/split
    # claim smtp.example.com over a stored attacker host.
    value = exact_str(value)
    if value is None:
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
    # config6c: inet_aton respellings name a different host
    # than written — 0x7f000001 / 2130706433 / 127.1 are
    # loopback, 0177.0.0.1 is octal, 010.0.0.1 is 8.0.0.1 —
    # and the SMTP password rode to the resolved address.
    # All-numeric hosts must be a canonical dotted quad.
    if all(label.isdigit() for label in labels):
        if len(labels) != 4 or any(
                int(label) > 255
                or (len(label) > 1 and label.startswith("0"))
                for label in labels):
            return None
    elif len(labels) == 1 and re.fullmatch(
            r"0[xX][0-9a-fA-F]+", labels[0]):
        return None
    return host


def _valid_address(value) -> str | None:
    """ONE mailbox, never a list: a comma/semicolon recipient
    once fanned the alert to every address in the string, and
    angle-bracket/display forms are header shapes, not config."""
    value = exact_str(value)
    if value is None:
        return None
    addr = value.strip()
    if not addr or len(addr) > 254 or addr.count("@") != 1:
        return None
    local, domain = addr.split("@")
    if not _LOCAL_RE.match(local) or local.startswith(".") \
            or local.endswith(".") or ".." in local:
        return None
    # config6c: %-hack / bang-path locals are routing
    # instructions to some MTAs (owner%40evil@relay delivers
    # to owner@evil) — one mailbox, never a route.
    if "%" in local or "!" in local:
        return None
    if _valid_host(domain) is None or domain.startswith("["):
        return None
    return addr


def _clean_password(value) -> str | None:
    password = exact_str(value)
    if not password or not password.strip() or any(
            ord(c) < 32 or ord(c) == 127 for c in password):
        return None
    return password


class EmailSender:
    def __init__(self, host: str | None = None, port: int | None = None,
                 user: str | None = None, password: str | None = None,
                 recipient: str | None = None,
                 outbox_dir: str | Path | None = None,
                 timeout: float = 30.0):
        def _text(raw):
            # config6c: the value is read ONCE by the caller —
            # re-reading the environ here let a flipping
            # environ validate one login user and send another.
            # A blank host/recipient is unconfigured (outbox),
            # never a live sender addressed at spaces.  Header
            # junk (CRLF/controls/surrogates) is unconfigured too —
            # refused cleanly here, never a header-injection crash
            # at build/send time.
            raw = exact_str(raw)
            if raw is None or not raw.strip():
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
        # config6c: canonical ASCII digits only — int() also
        # reads "+465", "4_65" and Arabic-Indic digits, so a
        # junk spelling silently chose the implicit-SSL port.
        _port_text = exact_str(_raw_port)
        if _port_text is not None:
            _port = int(_port_text.strip(), 10) \
                if re.fullmatch(r"[0-9]{1,5}",
                                _port_text.strip()) else 587
        else:
            _port = exact_int(_raw_port) or 0
        self.port = _port if 1 <= _port <= 65535 else 587
        _raw_user = user if user is not None else os.environ.get(
            "GS_SMTP_USER")
        # A login name may be a bare username or an address;
        # either way it is one printable token, never a list.
        self.user = _valid_address(_raw_user) or (
            _text(_raw_user)
            if exact_str(_raw_user) is not None
            and "," not in exact_str(_raw_user)
            and ";" not in exact_str(_raw_user)
            and "<" not in exact_str(_raw_user)
            and ">" not in exact_str(_raw_user)
            else None)
        _raw_password = password if password is not None else \
            os.environ.get("GS_SMTP_PASSWORD")
        self.password = _clean_password(_raw_password)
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
        user = exact_str(_safe(self, "user"))
        if user is None:
            return None
        if _valid_address(user):
            return user.strip()
        if user.strip() and all(
                ch.isprintable() and not ch.isspace()
                and ch not in ",;<>" for ch in user.strip()):
            return user.strip()
        return None

    def _port(self) -> int:
        port = exact_int(_safe(self, "port"))
        if port is None or not 1 <= port <= 65535:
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
        # Stored detail/password win (tg6a): a detail subclass
        # claiming clean over a stored password must redact the
        # stored text, and the result is an exact str a journal
        # can dump without leaking the stored secret.
        text = exact_str(text) or ""
        out = text[:4000]
        password = exact_str(_safe(self, "password"))
        if password:
            out = out.replace(password, "<redacted>")
            # config6c: an SMTP auth exception echoing the
            # AUTH PLAIN/LOGIN blob leaked the password
            # base64'd past the literal redaction.
            if len(password) <= 1024:
                user = self._user() or ""
                for blob in (
                        password.encode("utf-8", "replace"),
                        f"{user}:{password}".encode(
                            "utf-8", "replace"),
                        b"\x00" + user.encode(
                            "utf-8", "replace") + b"\x00"
                        + password.encode("utf-8", "replace")):
                    out = out.replace(
                        base64.b64encode(blob).decode("ascii"),
                        "<redacted>")
                out = out.replace(
                    password.encode(
                        "utf-8", "replace").hex(), "<redacted>")
        out = re.sub(r"/bot[^/\s\"']+", "/bot<redacted>", out)
        out = re.sub(r"\bbot\d+:[A-Za-z0-9_\-]+", "bot<redacted>", out)
        return out[:_DETAIL_CAP]

    def _config(self):
        """Config read ONCE (tg6a): mode, message headers and
        the SMTP connection must all use the same host/
        recipient/user/password — a flipping attribute once
        validated one recipient and sent to another."""
        return {
            "host": self._host(),
            "recipient": self._recipient(),
            "user": self._user(),
            "password": _clean_password(
                _safe(self, "password")),
            "port": self._port(),
            "timeout": self._timeout(),
        }

    @property
    def mode(self) -> str:
        # Revalidated at use: a recipient mutated to a comma
        # list after construction is unconfigured, not live.
        config = self._config()
        return "live" if (config["host"] and config["recipient"]) \
            else "outbox"

    def build_message(self, alert: Alert,
                      _config=None) -> EmailMessage:
        # Direction UNKNOWN is unknown (never silently SHORT),
        # score finite-or-unknown, golden is True only, and every
        # header field is single-line sanitized.
        side = direction_value(_safe(alert, "direction"))
        arrow = {1: "▲ LONG", -1: "▼ SHORT"}.get(side, "• UNKNOWN")
        score = score_number(_safe(alert, "score"))
        star = " ★ GOLDEN" if score is not None \
            and score >= GOLDEN_SCORE else ""
        # Never rounds across the GOLDEN boundary (tg7c).
        score_txt = format_score(score) \
            if score is not None else "unknown"
        instrument = single_line_text(
            _safe(alert, "instrument"), "unknown", 64) \
            or "unknown"
        mode = single_line_text(
            _safe(alert, "mode"), "unknown", 32) or "unknown"
        config = _config if _config is not None else self._config()
        text = exact_str(_safe(alert, "text"))
        if text is None:
            raise TypeError("alert text is not a string")
        if len(text) > _MAX_TEXT_CHARS:
            raise ValueError("alert text exceeds the email cap")
        msg = EmailMessage()
        msg["Subject"] = (f"[GoldenSwing] {arrow} {instrument} "
                          f"score {score_txt}{star} — {mode}")
        msg["From"] = config["user"] or "goldenswing@localhost"
        msg["To"] = config["recipient"] or ""
        msg.set_content(clean_multiline_text(text))
        chart = _safe(alert, "chart_png", b"")
        if chart:
            # Buffer length before the copy, never a lying
            # __len__ (tg6a, see outbox).
            chart = snapshot_bytes(chart, MAX_CHART_BYTES)
            if chart is None:
                raise ValueError(
                    "alert chart_png is not bytes in cap")
            if not chart.startswith(_PNG_MAGIC):
                raise ValueError(
                    "alert chart_png does not carry the PNG magic")
            filename = safe_filename_component(
                _safe(alert, "alert_id"), "alert", 100) + ".png"
            msg.add_attachment(chart, maintype="image",
                               subtype="png", filename=filename)
        return msg

    def send(self, alert: Alert) -> SendResult:
        config = self._config()
        if not (config["host"] and config["recipient"]):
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
            msg = self.build_message(alert, config)
            host, port = config["host"], config["port"]
            # Explicit verifying context: never rely on
            # smtplib's implicit-context defaults for the
            # credential-bearing connection.
            context = ssl.create_default_context()
            if port == 465:
                smtp = smtplib.SMTP_SSL(host, port,
                                        timeout=config["timeout"],
                                        context=context)
            else:
                smtp = smtplib.SMTP(host, port,
                                    timeout=config["timeout"])
            with smtp:
                if port != 465:
                    smtp.starttls(context=context)
                user = config["user"]
                password = config["password"]
                if user and password:
                    smtp.login(user, password)
                refused = smtp.send_message(msg)
            if refused:
                # send_message returns per-recipient refusals
                # instead of raising when some are refused —
                # a refused recipient is not a delivery.
                names = ", ".join(sorted(
                    exact_str(k) or type(k).__name__
                    for k in refused))[:200]
                return SendResult(
                    "email", False, "live",
                    self._detail(
                        f"recipient refused: {names}"))
            return SendResult(
                "email", True, "live",
                f"sent to {config['recipient']} via {host}")
        except Exception as exc:  # noqa: BLE001 — report, don't fake
            return SendResult(
                "email", False, "live",
                self._detail(
                    f"send failed: {type(exc).__name__}: {exc}"))
