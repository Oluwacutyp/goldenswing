"""Telegram inline-button callbacks — the interface the EXECUTION
phase will implement.

Button flow
-----------
A Telegram alert carries three inline buttons::

    [✅ Execute] [📄 Paper] [⏭ Skip]

Each button's ``callback_data`` is ``gs:<action>:<alert_id>`` (built by
:func:`make_callback_data`, parsed by :func:`parse_callback_data`).
When a user taps, the bot process receives a ``callback_query``; the
host application (the live runner, Phase 8+) is responsible for
polling ``getUpdates`` and feeding ``callback_query.data`` into
:meth:`CallbackRegistry.dispatch` together with the alerts it has
sent (keyed by ``alert_id``) AND its owner verdict
(``owner_ok=True`` only after the tapper passed the owner gate —
dispatch fails closed without it, so a tap can never act on the
account because a caller forgot the check).

A handler is any object implementing the :class:`CallbackHandler`
protocol — ``handle(action, alert) -> str`` returning the reply text to
show the user.  The execution phase registers ONE handler that maps:

- ``EXECUTE`` -> place the trade via the MetaTrader5 Python executor
  (SPEC: execution is the MT5 python library, demo or real by login),
- ``PAPER``   -> record the trade in the paper book,
- ``SKIP``    -> log the skip (feeds the learning loop).

This module deliberately ships NO default handler and NO fake
execution: dispatching with no handler registered returns
``handled=False`` with the reason, so a button tap can never silently
pretend a trade happened.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Protocol, runtime_checkable

CALLBACK_PREFIX = "gs"

#: Characters Telegram/JSON cannot carry (C0 controls except tab,
#: DEL, lone surrogates) — dropped from anything user-visible.
_UNCLEAN_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]")
#: Bot-token shapes: the ``/bot<token>/`` URL segment and the bare
#: ``<bot_id>:<secret>`` token itself.  A transport exception string
#: can carry either; neither may ride into a reply or journal.
_BOT_URL_RE = re.compile(r"/bot[^/\s]+/")
_BOT_TOKEN_RE = re.compile(r"(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(bot_token|api_key|apikey|password|secret|token)"
    r"(\s*[:=]\s*)\S+")


def _clean_reply_text(text, limit: int) -> str:
    """Sendable, single-purpose text: non-str is absent, unsendable
    characters drop, and the result is bounded to ``limit``."""
    if not isinstance(text, str):
        return ""
    cleaned = _UNCLEAN_RE.sub("", text)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit - 1] + "…"
    return cleaned


def _redact_text(text: str) -> str:
    """Strip bot-token / secret shapes from user-visible text."""
    text = _BOT_URL_RE.sub("/bot<redacted>/", text)
    text = _BOT_TOKEN_RE.sub("<redacted>", text)
    return _SECRET_KV_RE.sub(r"\1\2<redacted>", text)


def _safe_exc(exc: BaseException, limit: int = 300) -> str:
    """``TypeName: detail`` for a user-visible failure — ONE shape
    for every handler/dispatch error in the command surface.

    The detail is cleaned (unsendable characters, newlines folded
    so a failure cannot forge extra reply lines), token-redacted
    (bot-token URLs, bare bot tokens, ``token=...`` pairs) and
    bounded to ``limit`` chars total.  An exception whose
    ``__str__`` itself raises renders as its type alone."""
    name = type(exc).__name__
    try:
        detail = str(exc)
    except Exception:  # noqa: BLE001 — a hostile __str__ is named only
        detail = ""
    detail = _UNCLEAN_RE.sub("", detail)
    detail = " ".join(detail.split())
    detail = _redact_text(detail)
    out = f"{name}: {detail}" if detail else name
    if len(out) > limit:
        out = out[:limit - 1] + "…"
    return out


class AlertAction(str, Enum):
    EXECUTE = "execute"
    PAPER = "paper"
    SKIP = "skip"


def _bad_alert_id(alert_id) -> bool:
    """Whitespace/NUL in an alert id: real ids (``XAU50412L``)
    never carry them, and a padded/NUL id parses back as a
    different alert than the button meant."""
    return not isinstance(alert_id, str) or not alert_id \
        or any(c.isspace() or c == "\x00" for c in alert_id)


def make_callback_data(action: AlertAction, alert_id: str) -> str:
    # An empty/None/junk id once minted ``gs:skip:`` / ``gs:skip:None``
    # buttons that parse back as unknown alerts — refuse at build.
    if _bad_alert_id(alert_id):
        raise ValueError(
            f"callback needs a real alert_id: {str(alert_id)[:64]!r}")
    data = f"{CALLBACK_PREFIX}:{AlertAction(action).value}:{alert_id}"
    try:
        size = len(data.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError(
            f"callback alert_id is not sendable text: {alert_id!r}"
        ) from None
    if size > 64:
        raise ValueError(f"callback_data too long for Telegram: {data!r}")
    return data


def parse_callback_data(data: str) -> tuple[AlertAction, str]:
    if not isinstance(data, str):
        # ValueError is the parse contract dispatch catches.
        raise ValueError(  # noqa: TRY004
            f"not a GoldenSwing callback: {str(data)[:64]!r}")
    try:
        size = len(data.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError(
            "callback carries unsendable text") from None
    if size > 64:
        # Telegram caps callback_data at 64 bytes; anything
        # longer did not come from a button we sent.  The echo
        # is truncated — junk data must not ride back whole
        # into replies/journals.
        raise ValueError(
            f"callback_data over 64 bytes: {data[:64]!r}")
    parts = data.split(":", 2)
    if len(parts) != 3 or parts[0] != CALLBACK_PREFIX:
        raise ValueError(f"not a GoldenSwing callback: {data[:64]!r}")
    try:
        action = AlertAction(parts[1])
    except ValueError:
        raise ValueError(
            f"unknown callback action: {parts[1][:32]!r}") from None
    if _bad_alert_id(parts[2]):
        raise ValueError("callback carries no usable alert_id")
    return action, parts[2]


@runtime_checkable
class CallbackHandler(Protocol):
    """Implemented by the execution phase (see module docstring)."""

    def handle(self, action: AlertAction, alert) -> str:
        """Act on the tap; return the user-visible reply text."""
        ...


@dataclass
class CallbackResult:
    handled: bool
    action: AlertAction | None = None
    alert_id: str | None = None
    message: str = ""

    def __post_init__(self) -> None:
        # Exactly-True handled (a truthy junk verdict is not a
        # handled tap), a real action or None, and a cleaned,
        # bounded message whatever the handler returned.
        self.handled = self.handled is True
        if not isinstance(self.action, AlertAction):
            try:
                self.action = AlertAction(self.action)
            except (TypeError, ValueError):
                self.action = None
        if not isinstance(self.alert_id, str) or not self.alert_id:
            self.alert_id = None
        else:
            self.alert_id = _clean_reply_text(self.alert_id, 128) or None
        self.message = _clean_reply_text(
            _redact_text(self.message)
            if isinstance(self.message, str) else self.message, 1000)


class CallbackRegistry:
    """Local registry: one handler, fed by the host's update loop."""

    def __init__(self) -> None:
        self._handler: CallbackHandler | None = None

    def register(self, handler: CallbackHandler) -> None:
        if not isinstance(handler, CallbackHandler):
            raise TypeError("handler must implement CallbackHandler "
                            "(handle(action, alert) -> str)")
        self._handler = handler

    @property
    def has_handler(self) -> bool:
        return self._handler is not None

    def dispatch(self, data: str, alerts: Mapping[str, object],
                 *, owner_ok: bool = False) -> CallbackResult:
        """Route one raw ``callback_query.data`` string.

        Authority is the CALLER's verdict, required here: only
        ``owner_ok=True`` (exactly True — the tapper passed the
        owner gate, or this is the engine's own internal
        auto-dispatch) may reach the handler.  Absent/junk fails
        closed before parsing, so no caller can act on the
        account by forgetting the gate.

        Never pretends: parse errors, unknown alerts and a missing
        handler all come back ``handled=False`` with the reason.
        """
        if owner_ok is not True:
            return CallbackResult(
                False, message="not authorized — owner verdict "
                               "required; nothing was executed")
        try:
            action, alert_id = parse_callback_data(data)
        except ValueError as exc:
            return CallbackResult(False, message=str(exc))
        try:
            alert = alerts.get(alert_id) if hasattr(alerts, "get") else None
        except Exception:  # noqa: BLE001 — a junk mapping is unknown-alert
            alert = None
        if alert is None:
            shown = alert_id if len(alert_id) <= 24 \
                else alert_id[:24] + "…"
            return CallbackResult(
                False, action, alert_id,
                f"unknown alert {shown!r} (expired or not ours)")
        # win5b: snapshot once — a concurrent re-register
        # between the None-check and the call dispatched into
        # None / a different handler than the one checked.
        handler = self._handler
        if handler is None:
            return CallbackResult(
                False, action, alert_id,
                "no callback handler registered — the execution phase "
                "is not wired yet; nothing was executed")
        try:
            reply = handler.handle(action, alert)
        except Exception as exc:  # noqa: BLE001 — a tap never breaks
            # the poll loop; the failure is the reply, named,
            # redacted and bounded (a transport exception can
            # carry the bot-token URL).
            return CallbackResult(
                False, action, alert_id,
                f"{action.value} failed: {_safe_exc(exc)}")
        return CallbackResult(True, action, alert_id, reply)
