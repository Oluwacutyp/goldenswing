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
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Protocol, runtime_checkable

CALLBACK_PREFIX = "gs"

#: Characters Telegram/JSON cannot carry (C0 controls except tab,
#: DEL, lone surrogates) plus invisible/bidi forgers (zero-width,
#: BOM, soft hyphen, bidi controls — ZWJ kept for emoji) — dropped
#: from anything user-visible (tg6b).
_UNCLEAN_RE = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff\u00ad\u200b\u200c"
    r"\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
#: Every invisible, ZWJ included — for secret-shape detection: a
#: respelled "tok\u200den=" is still a token assignment (tg6b).
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
#: Cyrillic/Greek lookalikes for the letters secret keys are made
#: of — "t\u043eken=" must redact like "token=" (tg6b).
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0410": "A",
    "\u0412": "B", "\u0415": "E", "\u041a": "K", "\u041c": "M",
    "\u041d": "H", "\u041e": "O", "\u0420": "P", "\u0421": "C",
    "\u0422": "T", "\u0425": "X", "\u03b1": "a", "\u03b5": "e",
    "\u03b9": "i", "\u03ba": "k", "\u03bd": "v", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x", "\u0391": "A",
    "\u0392": "B", "\u0395": "E", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039c": "M", "\u039d": "N", "\u039f": "O",
    "\u03a1": "P", "\u03a4": "T", "\u03a7": "X", "\u0396": "Z",
})


def _exact_text(value) -> str | None:
    """A str's stored text, never a subclass override: a lying
    split()/encode()/__format__ once turned a stored EXECUTE tap
    into a claimed SKIP and minted buttons for a different alert
    than the id carried (tg6b)."""
    if not isinstance(value, str):
        return None
    return str.__getitem__(value, slice(None))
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
    text = _exact_text(text)
    if text is None:
        return ""
    cleaned = _UNCLEAN_RE.sub("", text)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit - 1] + "…"
    return cleaned


def _redact_raw(text: str) -> str:
    text = _BOT_URL_RE.sub("/bot<redacted>/", text)
    text = _BOT_TOKEN_RE.sub("<redacted>", text)
    return _SECRET_KV_RE.sub(r"\1\2<redacted>", text)


def _redact_text(text: str) -> str:
    """Strip bot-token / secret shapes from user-visible text.

    Respelled secrets redact too (tg6b): zero-width/BOM inside
    "token=", a Cyrillic lookalike key, fullwidth spelling, a
    combining mark — the detection pass folds invisibles, NFKD,
    combining marks and homoglyphs, and only when that pass
    actually redacts something does its (folded) result replace
    the text, so ordinary replies keep their exact spelling."""
    text = _exact_text(text)
    if text is None:
        return ""
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M"))
    folded = _INVISIBLE_RE.sub("", folded).translate(_HOMOGLYPHS)
    redacted_folded = _redact_raw(folded)
    if redacted_folded != folded:
        return redacted_folded
    return _redact_raw(text)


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
    """Not a minted alert id: real ids (``XAU50412L``) are plain
    ASCII printables.  Whitespace/NUL, zero-width/BOM, homoglyph
    and fullwidth respellings (tg6b) name a different alert than
    the button meant — or forge a second identity for one alert
    in the claim/alerts dicts — so anything outside ASCII
    printable (no space) refuses.  Judged on stored text: a
    subclass __iter__ once hid the whitespace it carried."""
    text = _exact_text(alert_id)
    return text is None or not text \
        or any(not 33 <= ord(c) <= 126 for c in text)


def _exact_action(value) -> AlertAction | None:
    """An action by its stored value, never a claimed identity:
    a str subclass stored "skip" with __eq__/__hash__ claiming
    "execute" once resolved AlertAction(lying) to EXECUTE and
    minted/acted an execute tap out of a skip (tg6b)."""
    if isinstance(value, AlertAction):
        return value
    text = _exact_text(value)
    if text is None:
        return None
    for action in AlertAction:
        if action.value == text:
            return action
    return None


def make_callback_data(action: AlertAction, alert_id: str) -> str:
    # An empty/None/junk id once minted ``gs:skip:`` / ``gs:skip:None``
    # buttons that parse back as unknown alerts — refuse at build.
    exact_action = _exact_action(action)
    if exact_action is None:
        raise ValueError(
            f"callback needs a real action: {str(action)[:64]!r}")
    if _bad_alert_id(alert_id):
        raise ValueError(
            f"callback needs a real alert_id: {str(alert_id)[:64]!r}")
    alert_id = _exact_text(alert_id)
    data = f"{CALLBACK_PREFIX}:{exact_action.value}:{alert_id}"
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
    # Stored text only (tg6b): a subclass split()/encode() once
    # parsed a stored EXECUTE tap as a claimed SKIP.
    data = _exact_text(data)
    if data is None:
        # ValueError is the parse contract dispatch catches.
        raise ValueError(
            "not a GoldenSwing callback: not text")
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
    action = _exact_action(parts[1])
    if action is None:
        raise ValueError(
            f"unknown callback action: {parts[1][:32]!r}")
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
        # Stored-value action (tg6b): a lying str subclass once
        # reported a skip tap as EXECUTE.
        self.action = _exact_action(self.action)
        exact_id = _exact_text(self.alert_id)
        if not exact_id:
            self.alert_id = None
        else:
            self.alert_id = _clean_reply_text(
                _redact_text(exact_id), 128) or None
        exact_msg = _exact_text(self.message)
        self.message = _clean_reply_text(
            _redact_text(exact_msg) if exact_msg is not None
            else None, 1000)


class CallbackRegistry:
    """Local registry: one handler, fed by the host's update loop."""

    def __init__(self) -> None:
        self._handler: CallbackHandler | None = None
        self._handle = None

    def register(self, handler: CallbackHandler) -> None:
        # Snapshot the callable once (tg6b): a flipping ``handle``
        # property must not swap the actor between the register
        # check and the tap.  A property that raises is no handler.
        try:
            handle = handler.handle
        except Exception:  # noqa: BLE001 — junk handler shape
            handle = None
        if not callable(handle):
            raise TypeError("handler must implement CallbackHandler "
                            "(handle(action, alert) -> str)")
        self._handler = handler
        self._handle = handle

    @property
    def has_handler(self) -> bool:
        return self._handle is not None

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
        # Exact dict only (tg6b): a dict subclass lying in .get
        # returned an alert for an unknown id and the tap acted
        # on an alert nobody sent.  A junk mapping is unknown-alert.
        alert = dict.get(alerts, alert_id) \
            if type(alerts) is dict else None
        if alert is None:
            shown = alert_id if len(alert_id) <= 24 \
                else alert_id[:24] + "…"
            return CallbackResult(
                False, action, alert_id,
                f"unknown alert {shown!r} (expired or not ours)")
        # win5b: snapshot once — a concurrent re-register
        # between the None-check and the call dispatched into
        # None / a different handler than the one checked.
        handle = self._handle
        if handle is None:
            return CallbackResult(
                False, action, alert_id,
                "no callback handler registered — the execution phase "
                "is not wired yet; nothing was executed")
        try:
            reply = handle(action, alert)
        except Exception as exc:  # noqa: BLE001 — a tap never breaks
            # the poll loop; the failure is the reply, named,
            # redacted and bounded (a transport exception can
            # carry the bot-token URL).
            return CallbackResult(
                False, action, alert_id,
                f"{action.value} failed: {_safe_exc(exc)}")
        return CallbackResult(True, action, alert_id, reply)
