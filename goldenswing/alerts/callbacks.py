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
import threading
import unicodedata
from dataclasses import dataclass
from enum import Enum
from itertools import islice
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
    # Lowercase Cyrillic/Greek twins the first map missed
    # (tg9a): "тoken=" rode out unredacted.
    "\u0432": "b", "\u043a": "k", "\u043c": "m", "\u043d": "h",
    "\u0442": "t", "\u03b2": "b", "\u03c5": "u", "\u03c9": "w",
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
# Secret assignments in every spelling a journal/reply can carry
# (tg9a): leet keys (t0ken/p@ssword/s3cret), compound keys
# (private_key/secret_key/access-key), JSON-quoted keys/values,
# passwd/pwd/auth/credentials, and encoded separators
# (token%3D.., token&#61;..).  The key must be followed by a
# separator, so tokenizer=/secretary=/author: survive.
_SEP = r"(?:[_\-.]|%5f|%2d|%2e)?"
_SECRET_KV_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"((?:b[0o]t" + _SEP + r")?t[0o]k[3e]n"
    r"|(?:[a@]cc[3e]ss|[a@]uth|r[3e]fr[3e]sh|b[0o]t)" + _SEP
    + r"t[0o]k[3e]n"
    r"|[a@]p[1i]" + _SEP + r"k[3e]y"
    r"|(?:[a@]cc[3e]ss|pr[1i]v[a@]t[3e]|s[3e]cr[3e]t|cl[1i][3e]nt)"
    + _SEP + r"(?:k[3e]y|s[3e]cr[3e]t)"
    r"|p[a@][s5][s5]w[0o]rd|p[a@][s5][s5]wd|pwd"
    r"|s[3e]cr[3e]t|cr[3e]d[3e]nt[1i][a@]ls?"
    r"|[a@]uth[0o]r[1i]z[a@]t[1i][0o]n|[a@]uth)"
    r"([\"']?\s*(?:[:=]|%3[da]|&#(?:61|58|x3d|x3a);)\s*[\"']?)"
    r"[^\s\"',}]+")
_BEARER_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(bearer\s+)[^\s\"',}]+")
#: Literal \uXXXX escapes in rendered text ("\\u0074oken=")
#: decode for the detection pass (tg9a).
_U_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _clean_reply_text(text, limit: int) -> str:
    """Sendable, single-purpose text: non-str is absent, unsendable
    characters drop, and the result is bounded to ``limit``."""
    text = _exact_text(text)
    if text is None:
        return ""
    # Bound the scan before cleaning (tg7a): a handler reply of
    # 100MB was cleaned/redacted whole to keep 1000 chars.  The
    # margin keeps a secret shape starting inside the kept span
    # matchable (and therefore redactable) across the slice.
    text = text[:limit * 4 + 64]
    cleaned = _UNCLEAN_RE.sub("", text)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit - 1] + "…"
    return cleaned


def _redact_raw(text: str) -> str:
    text = _BOT_URL_RE.sub("/bot<redacted>/", text)
    text = _BOT_TOKEN_RE.sub("<redacted>", text)
    text = _BEARER_RE.sub(r"\1<redacted>", text)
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
    folded = _U_ESCAPE_RE.sub(
        lambda m: chr(int(m.group(1), 16)), text[:65536]) \
        if len(text) <= 65536 else text
    folded = unicodedata.normalize("NFKD", folded)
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
    except BaseException:  # noqa: BLE001 — hostile __str__ named only
        detail = ""
    if not isinstance(detail, str):
        detail = ""
    detail = _exact_text(detail)[:4096]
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
    # Charset (tg8a): colon/slash/dotdot/question ids forged a
    # second identity in the callback grammar, journals and
    # any path/URL a handler builds from the id.  Minted ids
    # are alnum with -/_/. separators, never leading punctuation
    # and never a dot run.
    return text is None or not text or len(text) > 64 \
        or not text[0].isascii() or not text[0].isalnum() \
        or ".." in text \
        or any(not (c.isascii() and (c.isalnum() or c in "-_."))
               for c in text)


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
        # Type name only (tg7a): str() of an evil action raised
        # out of the builder, or echoed a huge/secret spelling.
        raise ValueError(
            f"callback needs a real action: {type(action).__name__}")
    if _bad_alert_id(alert_id):
        shown = _exact_text(alert_id)
        raise ValueError(
            "callback needs a real alert_id: "
            f"{shown[:64]!r}" if shown is not None else
            f"callback needs a real alert_id: "
            f"{type(alert_id).__name__}")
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
    if len(data) > 64:
        # Char count first (tg7a): encoding a 100MB payload to
        # learn it exceeds Telegram's 64-byte cap copied it whole.
        raise ValueError(
            f"callback_data over 64 bytes: {data[:64]!r}")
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
                _redact_text(exact_id[:512]), 128) or None
        exact_msg = _exact_text(self.message)
        self.message = _clean_reply_text(
            _redact_text(exact_msg[:4096])
            if exact_msg is not None else None, 1000)


#: Duplicate-tap claims kept per registry (tg7a).  The runner
#: evicts alerts at 256, so an evicted done claim names an alert
#: that is unknown by then; inflight claims are never evicted.
_MAX_CLAIMS = 1024
_CLAIMS_INIT_LOCK = threading.Lock()


class CallbackRegistry:
    """Local registry: one handler, fed by the host's update loop."""

    def __init__(self) -> None:
        self._handler: CallbackHandler | None = None
        self._handle = None
        # (alert_id, action) -> inflight|done (tg7a): the
        # registry itself had NO claim — a duplicate/concurrent/
        # re-entrant Execute tap re-invoked the handler, and only
        # one handler implementation's private claim stood
        # between a double tap and a second order.  Any action
        # inflight for an alert blocks the others; a DONE action
        # blocks only itself (Paper then Execute/Skip remains
        # the owner's choice, as in the execution handler).
        self._claims: dict[tuple[str, str], str] = {}
        self._claims_lock = threading.Lock()

    def register(self, handler: CallbackHandler) -> None:
        # Snapshot the callable once (tg6b): a flipping ``handle``
        # property must not swap the actor between the register
        # check and the tap.  A property that raises is no handler.
        try:
            handle = handler.handle
        except BaseException:  # noqa: BLE001 — junk handler shape
            handle = None
        if not callable(handle):
            raise TypeError("handler must implement CallbackHandler "
                            "(handle(action, alert) -> str)")
        self._handler = handler
        self._handle = handle

    @property
    def has_handler(self) -> bool:
        try:
            return self._handle is not None
        except BaseException:  # noqa: BLE001 — evil getattr (tg7a)
            return False

    def _claim_store(self):
        """(claims, lock) or None — lazily initialized.

        A subclass whose __init__ never called super() (win5b
        handler-snapshot shape) has no claim state; dispatch
        must neither crash nor act unclaimed (tg7a).  Junk/
        unreadable claim state refuses the tap, fail closed —
        it is never reset, which would forget done claims and
        re-arm a duplicate Execute."""
        missing = object()
        lock_type = type(threading.Lock())

        def read():
            try:
                return (getattr(self, "_claims", missing),
                        getattr(self, "_claims_lock", missing))
            except BaseException:  # noqa: BLE001 — evil getattr
                return None, None

        claims, lock = read()
        if type(claims) is dict and type(lock) is lock_type:
            return claims, lock
        if claims is not missing or lock is not missing:
            return None                # present but junk
        with _CLAIMS_INIT_LOCK:
            claims, lock = read()
            if type(claims) is dict and type(lock) is lock_type:
                return claims, lock
            if claims is not missing or lock is not missing:
                return None
            claims, lock = {}, threading.Lock()
            try:
                object.__setattr__(self, "_claims", claims)
                object.__setattr__(self, "_claims_lock", lock)
            except BaseException:  # noqa: BLE001 — cannot claim
                return None
            return claims, lock

    def _claim(self, action: AlertAction, alert_id: str) -> str | None:
        """Claim (alert, action) or return a duplicate refusal."""
        try:
            store = self._claim_store()
        except BaseException:  # noqa: BLE001 — claim seam total
            store = None
        if store is None:
            return (f"⛔ {action.value} refused — duplicate-tap "
                    "claim unavailable; nothing acted.")
        claims, lock = store
        key = (alert_id, action.value)
        with lock:
            if len(claims) > _MAX_CLAIMS * 4:
                # Mutated/huge claim store (tg8a): refuse, never
                # scan a degenerate store on every tap.
                return (f"⛔ {action.value} refused — "
                        "duplicate-tap claim unreadable; "
                        "nothing acted.")
            for old_key, state in list(claims.items()):
                if type(old_key) is not tuple or len(old_key) != 2 \
                        or type(old_key[0]) is not str \
                        or type(old_key[1]) is not str \
                        or state not in ("inflight", "done"):
                    # Junk claim state (tg8a): an unknown state
                    # for another action read as neither inflight
                    # nor done and let a second action act.
                    # Mutated claim state (tg7a): refuse, never
                    # reset/overwrite a claim we cannot read.
                    return (f"⛔ {action.value} refused — "
                            "duplicate-tap claim unreadable; "
                            "nothing acted.")
                old_id, old_action = old_key
                if old_id != alert_id:
                    continue
                if old_action == action.value:
                    return (f"⏭ {action.value} already "
                            f"{'in progress' if state == 'inflight' else 'done'} "
                            "for this alert — duplicate tap "
                            "ignored, nothing acted twice.")
                if state == "inflight":
                    return (f"⏭ {action.value} already in progress "
                            f"for this alert ({old_action} is "
                            "acting) — duplicate tap ignored, "
                            "nothing acted twice.")
            if len(claims) >= _MAX_CLAIMS:
                for old_key, state in list(claims.items()):
                    if state == "done":
                        del claims[old_key]
                        break
                else:
                    return (f"⛔ {action.value} refused — too many "
                            "actions in flight; nothing acted.")
            claims[key] = "inflight"
            return None

    def _finish_claim(self, action: AlertAction, alert_id: str,
                      *, keep: bool = True) -> None:
        # Kept done on acted/ambiguous outcomes (tg7a): a
        # handler that raised or returned junk may have placed
        # the order before failing — at-most-once, never invite
        # a retry that could act twice.  Released only on the
        # handler's explicit pre-send refusal reply (below),
        # matching its own claim rollback.
        try:
            store = self._claim_store()
            if store is None:
                return
            claims, lock = store
            with lock:
                if keep:
                    claims[(alert_id, action.value)] = "done"
                elif claims.get((alert_id, action.value)) \
                        == "inflight":
                    del claims[(alert_id, action.value)]
        except BaseException:  # noqa: BLE001,S110 — never break reply
            pass

    def dispatch(self, data: str, alerts: Mapping[str, object],
                 *, owner_ok: bool = False) -> CallbackResult:
        """Route one raw ``callback_query.data`` string.

        Authority is the CALLER's verdict, required here: only
        ``owner_ok=True`` (exactly True — the tapper passed the
        owner gate, or this is the engine's own internal
        auto-dispatch) may reach the handler.  Absent/junk fails
        closed before parsing, so no caller can act on the
        account by forgetting the gate.  A refused tap claims
        nothing: the mirror tapping Execute first must not burn
        the owner's one dispatch.

        Never pretends: parse errors, unknown alerts, a missing
        handler and duplicate taps all come back
        ``handled=False`` with the reason.
        """
        if owner_ok is not True:
            return CallbackResult(
                False, message="not authorized — owner verdict "
                               "required; nothing was executed")
        try:
            action, alert_id = parse_callback_data(data)
        except ValueError as exc:
            return CallbackResult(False, message=str(exc))
        # Exact dict, exact key (tg6b/tg7a): a dict subclass
        # lying in .get returned an alert for an unknown id, and
        # a str-subclass KEY stored "ZZZ" with lying hash/eq
        # answered a lookup for "X1" — the tap acted on an alert
        # nobody sent under that id.  Only an exact-str key
        # spelling the id names the alert.  The scan is bounded
        # (the runner caps alerts at 256); a junk/huge/mutating
        # mapping is unknown-alert.
        alert = None
        if type(alerts) is dict:
            try:
                for key in islice(dict.keys(alerts), 4096):
                    if type(key) is str and key == alert_id:
                        alert = dict.__getitem__(alerts, key)
                        break
            except (KeyError, RuntimeError):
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
        # An unreadable _handle (evil getattr, tg7a) is no handler.
        try:
            handle = self._handle
        except BaseException:  # noqa: BLE001
            handle = None
        if handle is None:
            return CallbackResult(
                False, action, alert_id,
                "no callback handler registered — the execution phase "
                "is not wired yet; nothing was executed")
        refusal = self._claim(action, alert_id)
        if refusal is not None:
            return CallbackResult(False, action, alert_id, refusal)
        try:
            reply = handle(action, alert)
        except BaseException as exc:  # noqa: BLE001 — a tap never
            # breaks the poll loop (SystemExit included, tg7a —
            # commands dispatch already caught BaseException);
            # the failure is the reply, named, redacted, bounded.
            self._finish_claim(action, alert_id)
            return CallbackResult(
                False, action, alert_id,
                f"{action.value} failed: {_safe_exc(exc)}")
        exact_reply = _exact_text(reply)
        # Explicit pre-send refusal (tg7a): the execution
        # handler's "⛔ <LABEL> ... refused" reply is its
        # claim-rollback signal — a retry after the guard
        # clears may still trade, so the registry claim
        # releases too.  "outcome unknown" (the order may
        # have filled) and every other reply keep the claim.
        # Own label only, folded unknown (tg8a): another
        # action's refusal, or a respelled outcome-unknown
        # (OUTCOME UNKNOWN / outcome_unknown / zero-width),
        # re-armed an Execute whose order may have filled.
        folded = ""
        if exact_reply is not None:
            # Homoglyph/leet respellings fold too (tg9a):
            # "оutcome"/"0utcome"/"unkn0wn" re-armed Execute.
            folded = _INVISIBLE_RE.sub(
                "", exact_reply[:512]).translate(
                    _HOMOGLYPHS).lower()
            folded = folded.translate(str.maketrans(
                {"0": "o", "1": "i", "3": "e", "4": "a",
                 "5": "s", "@": "a"}))
            folded = re.sub(r"[^a-z]+", "", folded)
        refused = exact_reply is not None \
            and exact_reply.startswith(
                f"⛔ {action.value.upper()} ") \
            and " refused" in exact_reply[:96] \
            and "outcomeunknown" not in folded
        self._finish_claim(action, alert_id, keep=not refused)
        if exact_reply is None or not _clean_reply_text(
                _redact_text(exact_reply[:4096]), 1000).strip():
            # Junk/empty reply (tg7a): the handler WAS invoked
            # and may have acted — handled, claim kept, but the
            # reply names the unreadable report instead of
            # silent success.
            return CallbackResult(
                True, action, alert_id,
                f"{action.value} acted — report unreadable; "
                "duplicate tap blocked.")
        return CallbackResult(True, action, alert_id, reply)
