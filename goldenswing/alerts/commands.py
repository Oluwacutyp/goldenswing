"""Telegram command surface — on-demand control for the owner.

One consumer rule: commands arrive as ``message`` updates through the
SAME ``getUpdates`` poll the button taps use (see
``LiveRunner._poll_telegram``).  Never create a second poller — two
consumers race on the update offset and one of them starves.

Owner-only: every command is answered only when the update's
``chat.id`` matches the configured owner chat id
(``GS_TELEGRAM_CHAT_ID``, the same id alerts go to).  Anything else —
other chats, groups, channels, non-text updates — is ignored SILENTLY:
no reply, no error, no log line an attacker can probe.

Adding a new command (the owner asked for "other features I might not
have thought of" — this is the whole extension contract)::

    from goldenswing.alerts.commands import command, CommandContext, CommandResult

    @command("/mysignal", "one-line description for /help")
    def my_signal(ctx: CommandContext, args: list[str]) -> CommandResult:
        # ctx.journal   — TradeJournal (append-only)
        # ctx.paper     — PaperExecutor | None (open positions, balance)
        # ctx.feed_status — dict | None (last PollingFeed.poll_status())
        # ctx.last_price / ctx.last_bar_time — latest closed bar, if known
        # ctx.measured_oos  — versioned measured-OOS rows
        # ctx.reports_dir   — where generated documents go
        #
        # Return CommandResult(text=...) for a text reply, or
        # CommandResult(document=path, caption=...) to send a file.
        return CommandResult(text="hello from the loop")

That is the entire contract: one decorated function, no wiring
elsewhere.  ``/help`` picks it up automatically.
"""
from __future__ import annotations

import math

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from typing import Callable

from .bundle import (BUNDLE_MANIFEST_NAME, bundle_manifest_bytes,
                     bytes_member)

_log = logging.getLogger(__name__)

#: name -> (description, handler).  Populated by @command.
COMMANDS: dict[str, tuple[str, Callable]] = {}


def command(name: str, description: str):
    """Register a ``/command`` handler.  See module docstring."""
    if not name.startswith("/"):
        raise ValueError(f"command name must start with '/': {name!r}")

    def deco(fn: Callable) -> Callable:
        COMMANDS[name] = (description, fn)
        return fn

    return deco


@dataclass
class CommandResult:
    """What the runner sends back for one command."""
    text: str | None = None
    document: str | Path | None = None   # sent via sendDocument
    photo: bytes | None = None           # sent via sendPhoto (MT5 seam)
    caption: str | None = None
    reply_markup: dict | None = None     # inline keyboard, if any


@dataclass
class CommandContext:
    journal: object = None               # TradeJournal
    journal_path: Path | None = None
    paper: object = None                 # PaperExecutor | None
    feed_status: dict | None = None      # last PollingFeed.poll_status()
    last_price: float | None = None      # latest closed bar's close
    last_bar_time: str | None = None
    measured_oos: list[dict] = field(default_factory=list)
    reports_dir: Path | None = None
    feed: object = None                  # live feed (MT5 /ticks export)
    live_positions: list = field(default_factory=list)  # MT5 truth: open positions
    live_positions_error: str | None = None  # read failed: unknown, never flat
    trim_callback: object = None         # MT5 runner.trim_top_layer (bound)
    mt5_control: object = None           # MT5 runner (pause/config/confirm)
    pending_orders: list = field(default_factory=list)  # MT5 pendings
    reconciler: object = None            # engine Reconciler | None (/reconcile)
    deterministic: object = None        # DeterministicRuntime | None (/health)
    deliver: object = None               # Callable[[CommandResult], None] | None
    # ^ Background-job delivery: /backtest runs async and delivers its
    # report through this when the run finishes.  The MT5 runner sets
    # it to _reply_command; the OANDA runner to its sender closure.
    # None = no live delivery (tests / offline); the finished report
    # is still written under reports_dir and recorded on the job.


# ------------------------------------------------- Septorch-style formatting
# Chat replies are plain text (no HTML — Telegram HTML would leak
# into WhatsApp-style plain-text surfaces).  Every command reply
# uses the same vocabulary: emoji section headers, monospace values,
# ➖ for empty states, ✅/❌/⚠️ for status, and an explicit next-action
# CTA at the end.  Facts are unchanged — only presentation.

def fmt_section(emoji: str, title: str) -> str:
    """One emoji section header, e.g. ``📊 MT5 ENGINE STATUS``."""
    return f"{emoji} {title}"


def fmt_none() -> str:
    """Empty-state line — never a bare ``(none)`` without the marker."""
    return "➖ (none)"


def fmt_r(r: float) -> str:
    """An R multiple with a sign-coloured marker."""
    try:
        r = float(r)
    except (TypeError, ValueError):
        return "⚪ R unknown"
    if not math.isfinite(r):
        return "⚪ R unknown"
    if r > 0:
        return f"🟢 {r:+.2f}R"
    if r < 0:
        return f"🔴 {r:+.2f}R"
    return f"➖ {r:+.2f}R"


def fmt_pnl(pnl: float | None, unknown: int = 0) -> str:
    """A money P&L with a sign-coloured marker.  ``unknown`` is
    the count of trades whose PnL is unknown and excluded from
    the sum — named, never silently zeroed."""
    try:
        pnl = float(pnl) if pnl is not None else None
    except (TypeError, ValueError):
        pnl = None
    if pnl is None or not math.isfinite(pnl):
        return "⚪ PnL unknown"
    suffix = (f" (+{unknown} PnL unknown, excluded)"
              if unknown else "")
    if pnl > 0:
        return f"🟢 +{pnl:.2f}{suffix}"
    if pnl < 0:
        return f"🔴 {pnl:+.2f}{suffix}"
    return f"➖ +{pnl:.2f}{suffix}"


def fmt_code(value) -> str:
    """A value in monospace backticks (`` `4,176.4` ``).

    None / NaN / inf are unknown, never rendered as values."""
    if value is None or (isinstance(value, float)
                         and not math.isfinite(value)):
        return "`unknown`"
    return f"`{value}`"


def fmt_progress(frac: float, width: int = 10) -> str:
    """A text progress bar: ``▓▓▓▓▓░░░░░ 50%``."""
    try:
        frac = float(frac)
    except (TypeError, ValueError):
        frac = 0.0
    if not math.isfinite(frac):
        frac = 0.0
    frac = max(0.0, min(1.0, frac))
    try:
        width = int(width)
    except (TypeError, ValueError, OverflowError):
        width = 10
    width = max(1, min(100, width))
    filled = round(frac * width)
    return f"{'▓' * filled}{'░' * (width - filled)} {frac * 100:.0f}%"


def fmt_next_cta(*commands: str) -> str:
    """Explicit next-action CTA, e.g. ``➡️ Next: /playbooks • /health``.

    LEGACY TEXT FORM — kept for the OANDA/paper command set, whose
    runner has no callback routing.  The live MT5 set renders its
    next actions as inline buttons instead (``fmt_next_keyboard``);
    no MT5 handler may append this text line anymore.
    """
    return "\n➡️ Next: " + " • ".join(commands)


def _next_command(cmd: str) -> str:
    """Map a next-action label to the command tapping it runs.

    Placeholders (``/assess <playbook>``) map to their base command
    (``/assess``), whose usage text is what the hint points at.
    """
    base = cmd.split(" <", 1)[0].strip()
    return base or cmd


def next_button_rows(*commands: str, back: bool = True) -> list:
    """Inline-button rows for a next-action list (BotFather model).

    Two buttons per row; each button's callback is
    ``mt5:cmd:<command>`` (Telegram caps callback_data at 64 bytes —
    every next command here is far shorter).  A ``« Back to Status``
    row closes the keyboard unless ``/status`` is already among the
    commands (the status screen IS the hub, so it gets no Back row)
    or the caller passes ``back=False`` (the nav keyboard already
    carries a Status button).
    """
    mapped: list[str] = []
    for cmd in commands:
        if not isinstance(cmd, str) or not cmd.strip():
            continue
        nxt = _next_command(cmd)
        # Telegram caps callback_data at 64 bytes; an over-long
        # button makes the API refuse the WHOLE message.  A lone
        # surrogate cannot encode at all — same refusal.
        try:
            if len(f"mt5:cmd:{nxt}".encode()) > 64:
                continue
        except UnicodeEncodeError:
            continue
        if nxt not in mapped:
            mapped.append(nxt)
    _styles = {"/pause": "danger", "/cancel_pending": "danger",
               "/trim": "primary", "/resume": "success",
               "/status": "primary"}
    rows: list = []
    for i in range(0, len(mapped), 2):
        row = []
        for c in mapped[i:i + 2]:
            btn = {"text": c, "callback_data": f"mt5:cmd:{c}"}
            if c in _styles:
                btn["style"] = _styles[c]
            row.append(btn)
        rows.append(row)
    if back and "/status" not in mapped:
        rows.append([{"text": "« Back to Status",
                      "callback_data": "mt5:cmd:/status"}])
    return rows


def fmt_next_keyboard(*commands: str) -> dict:
    """Next actions as a real inline keyboard (no text CTA line)."""
    return {"inline_keyboard": next_button_rows(*commands)}


def fmt_feed_line(fs: dict | None, last_bar_time, last_price,
                  *, label: str = "feed", market_open=None,
                  tick_state: str | None = None,
                  tick_age_s: float | None = None) -> str:
    """Feed status line with ✅/⚠️ and monospace values.

    Runtime Truth item 1: when the caller supplies the reconciled
    tick/market truth (the MT5 runner's ``feed_truth()``), the
    line must agree with the Health line by construction:

    - market KNOWN closed + terminal connected -> OK, with the
      closure stated (``market CLOSED — quotes paused,
      expected``) instead of a bare OK that a tick_stale BREACH
      line then contradicts;
    - market open/unknown + stale tick -> STALE, even when the
      terminal itself is connected: connected-but-not-quoting is
      not an OK feed.
    """
    fs = fs or {}
    if tick_state == "closed_expected" and fs.get("ok"):
        line = (f"{label}: OK ✅ (MT5 terminal connected) · market "
                f"CLOSED — quotes paused, expected")
    elif tick_state in ("stale", "no_ticks") and fs.get("ok"):
        try:
            _age = float(tick_age_s)
        except (TypeError, ValueError):
            _age = None
        age = (f"{_age:.0f}s ago"
               if _age is not None and math.isfinite(_age)
               else "never")
        why = ("market open" if market_open
               else "market state unverified")
        line = (f"{label}: STALE ⚠️ — terminal connected but ticks "
                f"are stale (last tick {age}; {why} — see "
                f"Health)")
    elif fs.get("ok"):
        line = f"{label}: OK ✅ (MT5 terminal connected)"
    else:
        line = (f"{label}: STALE ⚠️ — "
                f"{fs.get('reason', 'no status yet')}")
    if last_bar_time:
        line += f" · last bar {fmt_code(last_bar_time)}"
    try:
        _price = float(last_price) if last_price is not None else None
    except (TypeError, ValueError):
        _price = None
    if _price is not None and math.isfinite(_price) and _price:
        line += f" · last price {fmt_code(f'{_price:,.1f}')}"
    return line



#: Telegram ids are int64.  Anything outside that magnitude is
#: junk, never an id — and a huge int/str must refuse, not crash
#: (``str(10**5000)`` raises on Python's int-max-str-digits guard).
_TG_ID_MIN = -(2 ** 63)
_TG_ID_MAX = 2 ** 63 - 1


def _valid_tg_id(value) -> str | None:
    """A real Telegram id as a canonical string, else None.

    Ids are integers (user ids positive, group chat ids
    negative).  Anything else — ``"None"``, ``True``, ``111.0``,
    junk text — is UNCONFIGURED, never an id: the old
    ``str(sender) == str(owner)`` compare made a missing sender
    (``str(None) == "None"``) match an owner id of ``"None"``,
    opening the gate to anyone whose update carried no ``from``.
    Whitespace-padded and ``+``/zero-padded spellings canonicalize
    to the integer they name.  String ids are ASCII digits only:
    ``int()`` also accepts underscores and non-ASCII decimal
    digits (Arabic-Indic, fullwidth), which are not id spellings
    Telegram ever sends.  Magnitude is bounded to int64."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        if value == 0 or not _TG_ID_MIN <= value <= _TG_ID_MAX:
            return None
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        sign = ""
        if text[:1] in ("+", "-"):
            sign, text = text[0], text[1:]
        if not text or not all("0" <= c <= "9" for c in text):
            return None
        digits = text.lstrip("0")
        if not digits:
            return None                    # zero is not an id
        if len(digits) > 19:
            return None                    # beyond int64 magnitude
        parsed = int(sign + digits, 10)
        if not _TG_ID_MIN <= parsed <= _TG_ID_MAX:
            return None
        return str(parsed)
    return None


def _parse_recipient_ids(raw) -> list[str]:
    """Alert-recipient ids from config text, order preserved.

    Separators are comma, semicolon and any whitespace (an owner
    editing the env by hand uses all three; comma-only parsing
    silently dropped every id after a ``;``).  Recipients are
    people: a NEGATIVE id names a group room, and mirroring
    signals into a room leaks them to every member — refused.
    Junk and duplicates drop out."""
    seen: list[str] = []
    for chunk in re.split(r"[,;\s]+", str(raw or "")):
        vid = _valid_tg_id(chunk)
        if vid is not None and int(vid) > 0 and vid not in seen:
            seen.append(vid)
    return seen


def effective_owner_gate(owner_chat_id: str | int | None = None,
                         owner_user_id: str | int | None = None
                         ) -> tuple:
    """Effective (owner_chat_id, owner_user_id, source) the gate runs on.

    ONE place knows this rule; every router construction site and every
    place that prints the gate ids uses it, so the gate cannot disagree
    with itself.  Explicit GS_TELEGRAM_OWNER_ID wins (source
    ``"explicit"``).  Otherwise, when the configured owner chat id
    parses as a POSITIVE int it is a 1:1 DM chat with the owner
    himself, so it names the owner user too (source ``"derived"``).
    A negative chat id is a group and must NOT derive (source
    ``"group"``, user id None) — the gate stays chat-only there.
    Anything else unconfigured or unparseable is ``"unset"`` (user
    id None); nothing is ever guessed.  Ids canonicalize through
    :func:`_valid_tg_id` — a junk explicit user id (``"None"``,
    ``True``) is unset, never a gate anyone can walk through.
    """
    chat = _valid_tg_id(owner_chat_id)
    user = _valid_tg_id(owner_user_id)
    if user is not None and int(user) > 0:
        return chat, user, "explicit"
    if chat is None:
        return None, None, "unset"
    if int(chat) > 0:
        return chat, chat, "derived"
    return chat, None, "group"


def _alert_recipient_ids() -> set[str]:
    """Extra alert/signal recipient ids (same source as the
    sender: GS_TELEGRAM_ALERT_CHAT_IDS, default 8858363750)."""
    raw = os.environ.get("GS_TELEGRAM_ALERT_CHAT_IDS", "8858363750")
    return set(_parse_recipient_ids(raw))


def _msg_of(update) -> dict:
    """The message dict of an update, {} for any junk shape —
    a malformed update is ignored, never a poll-loop crash."""
    return _msg_and_edited(update)[0]


def _msg_and_edited(update) -> tuple[dict, bool]:
    """(message dict, came-from-edited_message)."""
    if not isinstance(update, dict):
        return {}, False
    for key in ("message", "edited_message"):
        msg = update.get(key)
        if isinstance(msg, dict):
            return msg, key == "edited_message"
    return {}, False


def _norm_bot_username(value) -> str | None:
    """A configured bot username, canonical lowercase, else None.

    ``@Name`` and ``Name`` both name the bot; anything with
    whitespace, a second ``@`` or non-username characters is
    junk config and names nobody (suffixed commands then stay
    ignored rather than matching a spelling Telegram never
    sends)."""
    if not isinstance(value, str):
        return None
    name = value.strip().removeprefix("@")
    if not name or not all(c.isascii() and (c.isalnum() or c == "_")
                           for c in name):
        return None
    return name.lower()


def _sub_id(container, key: str) -> str | None:
    sub = container.get(key) if isinstance(container, dict) else None
    if not isinstance(sub, dict):
        return None
    return _valid_tg_id(sub.get("id"))


def _is_owner(update: dict, owner_chat_id: str | int | None,
              owner_user_id: str | int | None = None) -> bool:
    """Owner check for a message update.

    Sender-keyed when an owner user id is configured: the owner's
    commands count in ANY chat he uses (the alert-bot group chat is
    not his DM — a chat-only check drops every tap he makes there,
    silently).  When no owner user id is configured, fall back to
    the legacy chat-id check.  Fail closed either way: unconfigured
    or junk ids (see :func:`_valid_tg_id`) = nobody.
    """
    msg = _msg_of(update)
    user = _valid_tg_id(owner_user_id)
    if user is not None and int(user) > 0:
        return _sub_id(msg, "from") == user
    chat = _valid_tg_id(owner_chat_id)
    if chat is None or int(chat) <= 0:
        # Fail closed: unconfigured = nobody, and a GROUP chat id
        # with no owner user id names a room, not a person — the
        # old chat-only fallback answered ANY member of that room
        # (mirror recipient included: /status and /pause both
        # dispatched).  The denied-command notice tells the owner
        # to set GS_TELEGRAM_OWNER_ID; until then nobody commands
        # from a group.
        return False
    # Positive chat id = the owner's 1:1 DM (only he can write
    # there); an update NAMING a different sender is junk and
    # refused, a sender-less DM update is the owner by chat.
    sender = _sub_id(msg, "from")
    return _sub_id(msg, "chat") == chat \
        and sender in (None, chat)


def is_owner_callback(update: dict, owner_chat_id: str | int | None,
                      owner_user_id: str | int | None = None) -> bool:
    """Owner check for a ``callback_query`` update: the TAPPER
    (``callback_query.from.id``) must be the owner.  Fail closed,
    same as :func:`_is_owner`.

    When an owner USER id is configured — explicitly, or derived
    from a positive owner chat id by :func:`effective_owner_gate` —
    the tapper match alone decides: the button may sit in any chat
    he uses (the alert-bot group, not his DM), so no chat half is
    applied.  Only in legacy chat-only mode (no user id at all)
    does the old shape apply: the tapper must be the chat id (a DM)
    and the message must sit in the owner chat.
    """
    query = update.get("callback_query") if isinstance(update, dict) else None
    if not isinstance(query, dict):
        return False
    from_id = _sub_id(query, "from")
    user = _valid_tg_id(owner_user_id)
    if user is not None and int(user) > 0:
        return from_id == user
    chat = _valid_tg_id(owner_chat_id)
    if chat is None or int(chat) <= 0:
        # Align with _is_owner: a GROUP chat id with no owner
        # user id names a room, not a person.  The old shape let
        # a crafted tapper id equal to the group id through, and
        # a tap with no message/chat at all failed OPEN.
        return False
    if from_id != chat:
        return False
    msg = query.get("message")
    if not isinstance(msg, dict):
        return False
    return _sub_id(msg, "chat") == chat


#: Commands whose reply carries account/journal substance: when
#: the owner asks from a group, the reply goes to his DM, never
#: the room (every member would read the journal/status).
_SENSITIVE_COMMANDS = frozenset({"/db", "/harvest", "/status"})

#: Commands safe to run from an EDITED message: pure reads.  An
#: edit re-delivers the message; a write/mutating command (pause,
#: set, trim, exports, backtests, anything unknown) must not
#: re-execute because the owner fixed a typo or Telegram
#: re-sent the edit.  Fail closed: a command not listed here —
#: including a future/custom one — does not run on edit until
#: it is classified read-only.
_READ_ONLY_COMMANDS = frozenset({
    "/start", "/menu", "/help", "/status", "/trades",
    "/playbooks", "/marketread", "/assess", "/position",
    "/pending", "/config", "/recap", "/health", "/journal",
    "/reconcile", "/snapshot",
})


class CommandRouter:
    """Parse + gate + dispatch one raw getUpdates update.

    ``registry`` defaults to the global :data:`COMMANDS` (the OANDA
    loop).  The MT5 engine passes its own registry so the two loops
    answer different commands from their own journal/state without
    clobbering each other's handlers in-process.
    """

    def __init__(self, owner_chat_id: str | int | None = None,
                 registry: dict | None = None,
                 aliases: dict | None = None,
                 owner_user_id: str | int | None = None,
                 on_denied=None,
                 bot_username: str | None = None):
        self.owner_chat_id = owner_chat_id
        self.owner_user_id = owner_user_id
        # This bot's @username, for the /cmd@BotName suffix gate.
        # Explicit param wins; otherwise GS_TELEGRAM_BOT_USERNAME
        # is read at dispatch time (env is the only config source
        # — there is no config-file username to wire).
        self.bot_username = bot_username
        # Optional denial hook: called once per gated-out COMMAND
        # (chat_id, sender_id, text) so a wrong-chat configuration
        # leaves a trace instead of looking like "no new commands".
        # Never raised into dispatch; None = old silent behaviour.
        self.on_denied = on_denied
        self.registry = COMMANDS if registry is None else registry
        # Plain-text aliases for reply-keyboard menu buttons
        # (``"Status"`` -> ``"/status"``): button taps arrive as
        # ordinary message text, not slash commands.  Keys are
        # matched case-insensitively; the owner check below still
        # applies exactly as for slash commands.
        self.aliases = {str(k).lower(): v for k, v in (aliases or {}).items()}

    def dispatch(self, update: dict, ctx: CommandContext
                 ) -> tuple[CommandResult | None, str | None]:
        """Return (result, reply_chat_id).  ``(None, None)`` = ignore
        silently (not a command, not the owner, nothing to say).
        Total on junk shapes: a malformed update (non-dict message,
        non-text text, junk chat/from) is ignored, never raised
        into the poll loop."""
        msg, edited = _msg_and_edited(update)
        raw_text = msg.get("text")
        text = raw_text.strip() if isinstance(raw_text, str) else ""
        if not text.startswith("/"):
            alias = self.aliases.get(text.lower())
            if not isinstance(alias, str) or not alias:
                return None, None
            text = alias
        if not text.startswith("/"):
            return None, None
        parts = text.split()
        token, args = parts[0], parts[1:]
        if "@" in token:
            # /cmd@OtherBot is addressed to another bot sharing
            # the chat — executing it here once ran /pause aimed
            # at a different bot.  A suffixed command runs ONLY
            # when the suffix is this bot's configured username
            # (case-insensitive); an empty suffix, or no username
            # configured to verify against, is ignored.  Plain
            # unsuffixed commands are untouched.
            name, suffix = token.split("@", 1)
            configured = _norm_bot_username(
                self.bot_username if self.bot_username is not None
                else os.environ.get("GS_TELEGRAM_BOT_USERNAME"))
            if configured is None \
                    or _norm_bot_username(suffix) != configured:
                return None, None
        else:
            name = token
        name = name.lower()
        if edited and name not in _READ_ONLY_COMMANDS:
            # An edit re-delivers the message: read-only commands
            # may answer again, write/mutating ones must not
            # re-execute (a typo fix on /pause or /set is not a
            # second order).  Unknown commands fail closed too.
            return None, None
        chat_id = _sub_id(msg, "chat")
        if not _is_owner(update, self.owner_chat_id,
                         self.owner_user_id):
            # Alert recipient /start (owner order 2026-12-12):
            # extra alert/signal recipients get a welcome so they
            # know delivery is armed; every other command stays
            # silent and owner-gated.  Own DM only (chat id ==
            # sender id): a recipient /start in a group must not
            # make the bot announce itself to the room.
            _sender = _sub_id(msg, "from")
            if (name == "/start" and _sender is not None
                    and chat_id == _sender
                    and _sender in _alert_recipient_ids()):
                return CommandResult(text=(
                    "👋 You're connected to GoldenSwing alerts.\n"
                    "You'll receive trade alerts and signals here "
                    "as they fire.\n"
                    "This is a receive-only feed — commands are "
                    "owner-only.")), chat_id
            # Gated out: never confirm we exist to the sender — but
            # leave one journal line (via on_denied) so a mis-set
            # owner chat/user id can never again read as silence.
            if self.on_denied is not None:
                try:
                    self.on_denied(chat_id, _sender, text)
                except Exception:  # noqa: BLE001 — denial hook never
                    _log.debug("denied-command hook failed",
                               exc_info=True)
            return None, None            # silent: never confirm we exist
        # Sensitive replies go to the owner's DM, not the asking
        # group, when his id is known (explicit user id, else a
        # positive owner chat id IS his DM).  Unknown owner id
        # keeps the asking chat — there is nowhere safer known.
        reply_chat = chat_id
        if name in _SENSITIVE_COMMANDS:
            _user = _valid_tg_id(self.owner_user_id)
            _chat = _valid_tg_id(self.owner_chat_id)
            if _user is not None and int(_user) > 0:
                reply_chat = _user
            elif _chat is not None and int(_chat) > 0:
                reply_chat = _chat
        entry = self.registry.get(name) \
            if isinstance(self.registry, dict) else None
        if entry is None:
            # Echo bounded + sendable: a 5k-char / surrogate
            # command name must not ride back whole.
            from .markup import _clean_text
            shown = _clean_text(name)[:64]
            return CommandResult(
                text=f"unknown command {shown} — /help lists the commands."), \
                reply_chat
        try:
            _desc, handler = entry
        except (TypeError, ValueError):
            return CommandResult(
                text=f"{name} failed: registry entry is malformed"), \
                reply_chat
        try:
            result = handler(ctx, args)
        except Exception as exc:         # a command never breaks the loop
            # Bounded + sendable + token-free: a transport
            # exception string can carry the bot-token URL.
            import re as _re
            from .markup import _clean_text
            detail = _re.sub(r"/bot[^/\s]+/", "/bot<redacted>/",
                             _clean_text(str(exc)))[:300]
            return CommandResult(
                text=f"{name} failed: {type(exc).__name__}: {detail}"), \
                reply_chat
        if not isinstance(result, CommandResult):
            # A handler returning junk once crashed the reply path
            # (result.text on a str) — name it, never silence.
            return CommandResult(
                text=f"{name} failed: handler returned "
                     f"{type(result).__name__}, not a CommandResult"), \
                reply_chat
        return result, reply_chat


# ------------------------------------------------------------------ helpers

#: A full journal scan (records() / records_with_health()) loads
#: the whole file as Python dicts — a ~2GB journal is ~4-8GB in
#: RAM, and on a 2GB box that IS the OOM kill. Journals above
#: this size are never full-scanned while the incremental index
#: builds; the commands answer from the bounded tail instead, or
#: say the index is still building (see read_journal_records).
#: (OOM + RDP-survival fix, 2026-12-10: /status during the ~30s
#: build window was the trigger that killed the box.)
_JOURNAL_FULL_SCAN_MAX_BYTES = 64 * 1024 * 1024

#: Records the tail fallback reads (the last open, the latest
#: evaluations, the playbook of a recent open all live near the
#: end of the append-only journal).
_TAIL_RECORDS = 2000


def _tail_records(journal, n: int = _TAIL_RECORDS) -> list[dict]:
    """The journal's last ``n`` records, bounded — the tail read
    the fallbacks use instead of a full scan. Journals with
    tail_records read the tail by seeking from the end; plainer
    journals stream through iter_records keeping only the last
    n (a deque — bounded memory, never the whole file)."""
    tail = getattr(journal, "tail_records", None)
    if callable(tail):
        return tail(n)
    from collections import deque

    return list(deque(journal.iter_records(), maxlen=n))


def _today_utc() -> str:
    """Today's NY trading-day date (name kept for callers):
    Sunday evening is already Monday; UTC midnight must not
    split the evening session's P&L (dayroll lane)."""
    from ..live.market_hours import trading_day
    day = trading_day()
    return day.isoformat() if day is not None else \
        datetime.now(timezone.utc).date().isoformat()


def _open_position_lines(ctx: CommandContext) -> list[str]:
    """Open paper positions with approximate current R."""
    if ctx.paper is None:
        return ["(paper executor not attached)"]
    positions = ctx.paper.positions()
    if not positions:
        return [fmt_none()]
    pb_by_alert: dict[str, str] = {}
    if ctx.journal is not None:
        journal = ctx.journal
        refresh = getattr(journal, "refresh_index", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:  # noqa: BLE001, S110 - refresh is
                # best-effort; a failed refresh falls back to the
                # full scan below
                pass
        if getattr(journal, "index_ready", False):
            for aid, r in journal.index_opens().items():
                pb_by_alert[aid] = r.get("playbook", "?")
        else:
            # Index not ready: the tail, never the full scan —
            # records() on the live ~2GB journal is the OOM kill.
            for r in _tail_records(journal):
                if r.get("type") == "open" and r.get("alert_id"):
                    pb_by_alert[r["alert_id"]] = r.get("playbook", "?")
    lines = []
    for p in positions:
        side = "LONG 🟢" if p.direction > 0 else "SHORT 🔴"
        pb = pb_by_alert.get(p.alert_id, "")
        risk_dist = abs((p.entry_price or 0) - (p.sl or 0))
        r_now = "?"
        if ctx.last_price and risk_dist > 0:
            r_val = p.direction * (ctx.last_price - p.entry_price) \
                / risk_dist
            r_now = fmt_r(r_val)
        lines.append(
            f"#{p.ticket} {pb} {side} {p.symbol} {p.volume:.2f} lots "
            f"@ {fmt_code(f'{p.entry_price:,.1f}')} "
            f"sl {fmt_code(f'{p.sl:,.1f}')} now ≈{r_now}")
    return lines


# ------------------------------------------------------------------ commands

@command("/help", "list the commands")
def _help(ctx: CommandContext, args: list[str]) -> CommandResult:
    lines = [fmt_section("📋", "GoldenSwing commands:"), ""]
    for name in sorted(COMMANDS):
        desc, _ = COMMANDS[name]
        lines.append(f"`{name}` — {desc}")
    lines += ["", fmt_next_cta("/status", "/trades", "/health")]
    return CommandResult(text="\n".join(lines))


@command("/status", "loop health: feed, open positions, today's P&L, last signal")
def _status(ctx: CommandContext, args: list[str]) -> CommandResult:
    from goldenswing.execution.reporting import trade_book_scan
    fs = ctx.feed_status or {}

    lines = [fmt_section("📊", "PAPER LOOP STATUS"), "",
             fmt_section("📡", "Feed"),
             fmt_feed_line(fs, ctx.last_bar_time, None), "",
             fmt_section("📈", "Open Paper Positions")]
    lines += _open_position_lines(ctx)

    today = _today_utc()
    todays = trade_book_scan(ctx.journal, today)[0] \
        if ctx.journal else []
    day_r = sum(t["r_net"] for t in todays)
    _known = [t["pnl_money"] for t in todays
              if t.get("pnl_money") is not None]
    day_pnl = sum(_known)
    day_pnl_unknown = len(todays) - len(_known)
    lines += ["", fmt_section("📅", "Today (trading day)"),
              f"today (trading day): {len(todays)} closed, "
              f"{fmt_r(day_r)} "
              f"({fmt_pnl(day_pnl, day_pnl_unknown)})"]
    last_open = None
    if ctx.journal:
        journal = ctx.journal
        refresh = getattr(journal, "refresh_index", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:  # noqa: BLE001, S110 - refresh is
                # best-effort; a failed refresh falls back to the
                # full scan below
                pass
        if getattr(journal, "index_ready", False):
            last_open = journal.index_last_open()
        else:
            # Index not ready: the tail, never the full scan —
            # records() on the live ~2GB journal is the OOM kill.
            opens = [r for r in _tail_records(journal)
                     if r.get("type") == "open"]
            if opens:
                last_open = max(opens, key=lambda r: r.get("ts") or "")
    if last_open:
        lines.append(f"last signal: {last_open.get('playbook', '?')} "
                     f"{last_open.get('ts', '?')}")
    else:
        lines.append("last signal: none journaled yet")
    lines.append(fmt_next_cta("/trades", "/health", "/report"))
    return CommandResult(text="\n".join(lines))


@command("/trades", "last N paper trades with R multiples (default 5)")
def _trades(ctx: CommandContext, args: list[str]) -> CommandResult:
    from goldenswing.execution.reporting import recent_trades
    try:
        n = max(1, min(20, int(args[0]))) if args else 5
    except (ValueError, IndexError):
        return CommandResult(text="usage: /trades [n]  (1–20)")
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    trades = recent_trades(ctx.journal, n)
    if not trades:
        return CommandResult(text="no closed paper trades yet.")
    lines = [fmt_section("📊", f"last {len(trades)} paper trades:"), ""]
    for t in trades:
        side = "LONG 🟢" if t["direction"] > 0 else "SHORT 🔴"
        ts = (t["closed_ts"] or "?")[:16].replace("T", " ")
        lines.append(f"{ts} {t['playbook']} {side} "
                     f"{fmt_r(t['r_net'])} ({t['reason']})")
    lines.append(fmt_next_cta("/status", "/report", "/recap"))
    return CommandResult(text="\n".join(lines))


# ------------------------------------------------------------ journal reads
# One honest read shape for every journal card (/journal, /health,
# both registries): a failed read renders as a failure line, and
# lines the tolerant reader had to skip are counted on the card —
# never a silent "records: 0" for a journal that merely hiccuped.

def journal_summary(ctx: CommandContext):
    """(count, bad_lines, last_record, error) for ctx.journal —
    the count + last-record facts /health and /journal render,
    WITHOUT loading the journal.

    The journal's incremental index answers in O(1) when ready;
    plainer journals fall back to :func:`read_journal_records`
    and the count/last are derived from the loaded list.
    """
    journal = ctx.journal
    if journal is None:
        return None, 0, None, "no journal attached"
    refresh = getattr(journal, "refresh_index", None)
    if callable(refresh):
        try:
            refresh()
        except Exception:  # noqa: BLE001, S110 - refresh is
            # best-effort; a failed refresh falls back to the
            # full scan below
            pass
        if getattr(journal, "index_ready", False):
            return (journal.index_record_count(),
                    journal.index_bad_lines(),
                    journal.index_last_record(), None)
    records, bad, error = read_journal_records(ctx)
    if error is not None:
        return None, 0, None, error
    return (len(records), bad, records[-1] if records else None, None)


def read_journal_records(ctx: CommandContext):
    """(records, bad_lines, error) for ctx.journal.

    On success error is None; on failure records is None and error
    names what went wrong.  Journals with records_with_health()
    (TradeJournal) report their skipped-line count; plainer
    journals read through records() with a zero count.

    A large journal whose incremental index is not ready is NOT
    full-scanned: loading the live ~2GB journal as Python dicts
    is ~4-8GB in RAM and kills the 2GB box (OOM + RDP-survival
    fix, 2026-12-10). The caller renders the returned error as
    an honest "index still building" line instead — the index
    lands in ~30s and the next call answers from it.
    """
    journal = ctx.journal
    if journal is None:
        return None, 0, "no journal attached"
    refresh = getattr(journal, "refresh_index", None)
    has_index = callable(refresh)
    if has_index:
        try:
            refresh()
        except Exception:  # noqa: BLE001, S110 - refresh is
            # best-effort; a failed refresh falls back below
            pass
    if has_index and not getattr(journal, "index_ready", False):
        size = getattr(journal, "size_bytes", None)
        if callable(size):
            size = size()
        else:
            try:
                size = journal.path.stat().st_size
            except (AttributeError, OSError):
                size = 0
        if size and size > _JOURNAL_FULL_SCAN_MAX_BYTES:
            return None, 0, (
                f"journal index still building "
                f"({size / (1024 * 1024):.0f} MB journal) — "
                f"try again in a moment")
    try:
        with_health = getattr(journal, "records_with_health", None)
        if callable(with_health):
            records, bad = with_health()
            return records, int(bad), None
        return journal.records(), 0, None
    except Exception as exc:
        return None, 0, f"{type(exc).__name__}: {exc}"


def journal_count_line(records, bad_lines: int) -> str:
    """'records: N' — with the skipped-line damage named when real.

    ``records`` is the loaded list, or the count itself (the
    summary path, which never loads the list)."""
    n = records if isinstance(records, int) else len(records)
    line = f"records: {n}"
    if bad_lines:
        line += (f" ({bad_lines} unreadable line"
                 f"{'s' if bad_lines != 1 else ''} skipped)")
    return line


def journal_last_line(last: dict) -> str:
    """The 'last:' line from fields journal records actually carry.

    MT5 records have no ``seq`` (that belongs to the deterministic
    engine's journal), so seq renders only when present; type/ts
    always, alert_id/playbook when the record carries them.
    """
    bits = []
    if last.get("seq") is not None:
        bits.append(f"seq={fmt_code(last['seq'])}")
    bits.append(f"type={fmt_code(last.get('type', '?'))}")
    bits.append(f"ts={fmt_code(last.get('ts', '?'))}")
    for key in ("alert_id", "playbook"):
        if last.get(key):
            bits.append(f"{key}={fmt_code(last[key])}")
    return "last: " + " ".join(bits)


# ------------------------------------------------------------ /db delivery
#: Telegram's bot sendDocument hard cap (alerts/telegram.py refuses
#: anything over 50MB, decimal, up front).  A journal over the cap
#: used to earn the owner SILENCE: /db returned the raw path, the
#: sender refused it, and the reply path discarded the refusal.
DB_DOCUMENT_LIMIT_BYTES = 50_000_000
#: Generated /db fallbacks (gzip / slice) stay under this target so
#: the sender never refuses them either.
DB_ARTIFACT_TARGET_BYTES = 45_000_000


def _estimate_deflated_bytes(path: Path, samples: int = 3) -> float | None:
    """Estimated deflated size of a file from 1MB samples.

    Compresses up to ``samples`` 1MB windows (start / middle /
    end) at level 6 and returns size / mean-ratio. The record mix
    varies along a journal, so the estimate is rough (on the real
    43k journal: 16.5MB estimated vs 12.9MB true at level 6) —
    it is used ONLY as a pre-flight fit check: skip compression
    work that clearly cannot fit the send cap, never as a
    substitute for the real size check after the work. When the
    estimate says "fits" the real work still runs and is still
    checked; when it says "cannot fit" the answer falls to the
    slice / refusal immediately instead of burning minutes on a
    doomed whole-file compression (a 2GB journal gzips to ~100MB
    — over the 50MB cap — after minutes of CPU). Returns None
    when the file cannot be sampled.
    """
    import gzip
    import io

    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size == 0:
        return 0.0
    window = 1 << 20
    offsets = [0] if size <= window else [
        0, size // 2, max(0, size - window)]
    ratios: list[float] = []
    try:
        with path.open("rb") as fh:
            for off in offsets[:samples]:
                fh.seek(off)
                sample = fh.read(window)
                if not sample:
                    continue
                buf = io.BytesIO()
                with gzip.GzipFile(fileobj=buf, mode="wb",
                                  compresslevel=6) as gz:
                    gz.write(sample)
                got = len(buf.getvalue())
                if got:
                    ratios.append(len(sample) / got)
    except OSError:
        return None
    if not ratios:
        return None
    return size / (sum(ratios) / len(ratios))


def _gzip_journal(src: Path, out_path: Path) -> Path:
    """Stream-gzip a journal file (never whole-file in memory).

    Level 6, not 9: on the real 43k journal (183MB) level 9
    took 8.6s for a 12.3MB gzip and level 6 takes 3.3s for
    12.9MB — a 2.6x speedup for 0.6MB, both far under the
    50MB cap. Level 9's extra squeeze is not worth the wait
    on a command path.
    """
    import gzip
    import shutil
    with src.open("rb") as f_in, gzip.open(
            out_path, "wb", compresslevel=6) as f_out:
        shutil.copyfileobj(f_in, f_out, length=1 << 20)
    return out_path


def journal_db_result(ctx: CommandContext, *, not_found_text: str,
                      caption_prefix: str,
                      reply_markup: dict | None = None) -> CommandResult:
    """The /db answer for one journal file — honest and size-aware.

    Fits under the cap → the raw file, as always.  Over Telegram's
    50MB bot document limit → an explanatory text PLUS a lossless
    gzip of the whole journal; if even the gzip is over the cap,
    the newest records that fit ride as a slice labelled with the
    range it covers.  A fallback that fails to build is a text
    answer naming the failure — /db never answers with silence.
    """
    path = Path(ctx.journal_path) if ctx.journal_path else None
    if path is None or not path.exists():
        return CommandResult(text=not_found_text)
    size = path.stat().st_size
    size_mb = size / 1e6
    caption = f"{caption_prefix} ({path.name})"
    if size <= DB_DOCUMENT_LIMIT_BYTES:
        note = (f" — {size_mb:.1f}MB; Telegram bot documents cap at 50MB"
                if size_mb > 40 else "")
        return CommandResult(document=path, caption=f"{caption}{note}",
                             reply_markup=reply_markup)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else path.parent
    # Pre-flight: when the journal is so large that even its
    # compressed form cannot fit the cap, do NOT burn minutes
    # gzipping the whole file first — a 2GB journal gzips to
    # ~100MB, over the cap, after minutes of CPU, and the answer
    # is the slice either way. The estimate is rough, so it only
    # skips the clearly-doomed case; when it says "fits", the
    # real gzip still runs and is still checked below.
    gz_mb: float | None = None
    gz_estimated = False
    estimate = _estimate_deflated_bytes(path)
    if estimate is not None and estimate > DB_DOCUMENT_LIMIT_BYTES:
        gz_mb = estimate / 1e6
        gz_estimated = True
    if gz_mb is None:
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            gz_path = _gzip_journal(path, out_dir / f"{path.name}.gz")
        except Exception as exc:
            return CommandResult(
                text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
                      f"50MB bot document limit, so the raw journal can't "
                      f"be sent, and building a compressed copy failed: "
                      f"{type(exc).__name__}: {exc}"),
                reply_markup=reply_markup)
        gz_size = gz_path.stat().st_size
        gz_mb = gz_size / 1e6
        if gz_size <= DB_DOCUMENT_LIMIT_BYTES:
            return CommandResult(
                text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
                      f"50MB bot document limit, so the raw journal can't "
                      f"be sent. Sending a lossless gzip copy instead "
                      f"({gz_mb:.1f}MB — gunzip restores every record)."),
                document=gz_path,
                caption=f"{caption} (gzip — full journal, compressed)",
                reply_markup=reply_markup)
    # Even the gzip is over the cap (or the estimate said it
    # cannot fit): the newest records that fit.
    slice_error = None
    try:
        slice_path = out_dir / f"{path.stem}_recent.jsonl"
        prov = write_journal_slice(path, slice_path,
                                    DB_ARTIFACT_TARGET_BYTES)
    except Exception as exc:  # write_journal_slice swallows OSError
        prov = None
        slice_error = f"{type(exc).__name__}: {exc}"
    if prov is None:
        return CommandResult(
            text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
                  f"50MB bot document limit; gzipped it is still "
                  f"{gz_mb:.1f}MB"
                  + (" (estimated — the full gzip was skipped"
                     if gz_estimated else "")
                  + ", and slicing the newest records failed"
                  + (f": {slice_error}" if slice_error else ".")),
            reply_markup=reply_markup)
    return CommandResult(
        text=(f"📓 {path.name} is {size_mb:.1f}MB — over Telegram's "
              f"50MB bot document limit, and even gzipped it is "
              f"{gz_mb:.1f}MB"
              + (" (estimated — the full gzip was skipped"
                 if gz_estimated else "")
              + f". Sending the newest {prov['records']} "
              f"records instead ({prov['first_ts']} → "
              f"{prov['last_ts']}). Use /harvest for a ZIP of the "
              f"full journal."),
        document=slice_path,
        caption=(f"{caption} (newest {prov['records']} records — "
                 f"the full journal is {size_mb:.1f}MB)"),
        reply_markup=reply_markup)


@command("/db", "send the paper journal database as a file")
def _db(ctx: CommandContext, args: list[str]) -> CommandResult:
    return journal_db_result(
        ctx, not_found_text="journal file not found.",
        caption_prefix="📓 paper journal")


@command("/report", "send the latest backtest/paper results as a file")
def _report(ctx: CommandContext, args: list[str]) -> CommandResult:
    from goldenswing.execution.reporting import build_report_file
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    try:
        path = build_report_file(
            ctx.journal, out_dir=ctx.reports_dir,
            measured_oos=ctx.measured_oos or None)
    except Exception as exc:
        return CommandResult(
            text=f"report build failed: {type(exc).__name__}: {exc}")
    return CommandResult(
        document=path,
        caption="📊 GoldenSwing paper-book report (fresh from the journal)")


# ------------------------------------------------------------------ /harvest
# One command that pulls EVERYTHING the signal bot owns — database +
# journal + state + results — into a single ZIP the owner can download
# from Telegram.  /db sends only the journal, /report sends only the
# report; /harvest is the full bundle for backup / audit / moving the
# bot to another machine (e.g. AWS).
#
# Scopes:
#   /harvest           — all (journal + state + results)
#   /harvest journal   — journal files only (*journal*.jsonl)
#   /harvest state     — paper_state + risk_state only (no journal)
#   /harvest results   — RESULTS.md + manifest + measured-OOS / modes /
#                        validation (no raw journal rows)
#
# Deliberately EXCLUDED (never in the bundle): market-data CSVs
# (hundreds of MB), *.pkl / *.joblib binaries, chart PNGs from
# alert_outbox, .venv, wheels.  Those are reproducible / bulky, not
# evidence.  A per-file 20MB cap + a 45MB ZIP cap (under Telegram's
# 50MB sendDocument limit) keep the send deliverable; oversize
# falls back to a slim bundle and says so in the manifest.

HARVEST_MAX_FILE_BYTES = 20 * 1024 * 1024
HARVEST_MAX_ZIP_BYTES = 45 * 1024 * 1024
HARVEST_SCOPES = ("all", "journal", "state", "results")
#: When a journal exceeds the per-file cap, a slice of its newest
#: records rides instead (step 12a): a harvest must never carry zero
#: journal — the SL-move sequence lives there and nowhere else.
HARVEST_JOURNAL_SLICE_BYTES = 18 * 1024 * 1024


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _scan_last_manifest(src: Path) -> tuple[bytes | None, dict | None]:
    """The journal's LAST manifest record, found by scanning the file
    backwards in chunks (never loading a multi-MB journal whole).
    Returns (raw_line, parsed_subset) or (None, None)."""
    try:
        size = src.stat().st_size
    except OSError:
        return None, None
    if size == 0:
        return None, None
    chunk = 1 << 20
    pos = size
    leftover = b""
    try:
        with src.open("rb") as fh:
            while pos > 0:
                start = max(0, pos - chunk)
                fh.seek(start)
                block = fh.read(pos - start) + leftover
                pos = start
                lines = block.split(b"\n")
                leftover = lines[0] if pos > 0 else b""
                for ln in reversed(lines[1:] if pos > 0 else lines):
                    if b'"manifest"' not in ln:
                        continue
                    try:
                        rec = json.loads(ln)
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if isinstance(rec, dict) and rec.get("type") == "manifest":
                        return ln, {
                            "commit": rec.get("commit"),
                            "dirty_tree": rec.get("dirty_tree"),
                            "config_fingerprint": rec.get("config_fingerprint"),
                            "ts": rec.get("ts"),
                        }
    except OSError:
        return None, None
    return None, None


def last_journal_manifest(src: Path) -> dict | None:
    """{commit, dirty_tree, config_fingerprint, ts} of the journal's
    most recent boot manifest — which build wrote this journal."""
    return _scan_last_manifest(src)[1]


def write_journal_slice(src: Path, out_path: Path,
                        max_bytes: int) -> dict | None:
    """Write the NEWEST complete records of a JSONL journal to
    ``out_path``, newest-window-first selection under ``max_bytes``.

    The window is a strict tail of the file on record boundaries —
    except that the journal's last manifest record is prepended when
    the window itself contains none, so the slice always says which
    build produced it (provenance flags this).  Returns provenance
    {records, bytes, first_ts, last_ts, manifest_prepended} or None
    when nothing could be sliced."""
    try:
        size = src.stat().st_size
    except OSError:
        return None
    if max_bytes <= 0 or size == 0:
        return None
    read_from = max(0, size - max_bytes - 8192)
    try:
        with src.open("rb") as fh:
            fh.seek(read_from)
            raw = fh.read()
    except OSError:
        return None
    if read_from > 0:
        nl = raw.find(b"\n")
        if nl < 0:
            return None
        raw = raw[nl + 1:]
    lines = [ln for ln in raw.split(b"\n") if ln.strip()]
    chosen: list[bytes] = []
    total = 0
    for ln in reversed(lines):
        total += len(ln) + 1
        if total > max_bytes and chosen:
            break
        chosen.append(ln)
    chosen.reverse()
    if not chosen:
        return None
    manifest_prepended = False
    if not any(b'"manifest"' in ln for ln in chosen):
        mline, _ = _scan_last_manifest(src)
        if mline is not None and mline not in chosen:
            chosen.insert(0, mline)
            manifest_prepended = True

    def _ts(ln: bytes):
        try:
            rec = json.loads(ln)
            return rec.get("ts") if isinstance(rec, dict) else None
        except (ValueError, UnicodeDecodeError):
            return None

    payload = b"\n".join(chosen) + b"\n"
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(payload)
    except OSError:
        return None
    return {"records": len(chosen), "bytes": len(payload),
            "first_ts": _ts(chosen[0]), "last_ts": _ts(chosen[-1]),
            "manifest_prepended": manifest_prepended}


def _harvest_candidates(ctx: CommandContext) -> tuple[Path, list[Path]]:
    """(data_dir, candidate files in stable order)."""
    if ctx.journal_path:
        data_dir = Path(ctx.journal_path).parent
    else:
        data_dir = Path.cwd() / "data"
    names: list[Path] = []
    if ctx.journal_path:
        names.append(Path(ctx.journal_path))
    for rel in (
        "trade_journal.jsonl",
        "confluence_journal.jsonl",
        "risk_state.json",
        "measured_oos.json",
        "modes_results.json",
        "validation_results.json",
    ):
        names.append(data_dir / rel)
    paper_dir = data_dir / "paper_state"
    names.append(paper_dir / "paper.json")
    names.append(paper_dir / "meta.json")
    if paper_dir.is_dir():
        names.extend(sorted(paper_dir.glob("playbooks/*.json")))
    # De-dupe, keep order, keep only real files.
    seen: set[str] = set()
    out: list[Path] = []
    for p in names:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.is_file():
            out.append(p)
    return data_dir, out


def _harvest_filter(paths: list[Path], scope: str) -> list[Path]:
    if scope == "journal":
        return [p for p in paths if "journal" in p.name]
    if scope == "state":
        return [p for p in paths
                if p.name in ("paper.json", "meta.json", "risk_state.json")
                or "playbooks" in p.parts]
    if scope == "results":
        return [p for p in paths
                if p.name in ("measured_oos.json", "modes_results.json",
                              "validation_results.json")]
    return list(paths)


def _harvest_results_md(ctx: CommandContext, scope: str,
                        manifest: dict) -> str:
    """Human-readable RESULTS.md — the summary inside the ZIP."""
    from goldenswing.execution.reporting import report_bundle
    lines = ["# GoldenSwing harvest", "",
             f"harvested_utc: {manifest['harvested_utc']}",
             f"scope: {scope}",
             f"journal: {manifest.get('journal', '(none)')}",
             f"feed: {manifest.get('feed', '(no status)')}",
             f"last_bar: {manifest.get('last_bar_time') or '(unknown)'}",
             f"last_price: {manifest.get('last_price') or '(unknown)'}", ""]
    if ctx.journal is None:
        lines += ["## Results", "", "(no journal attached — no trade stats)", ""]
    else:
        _today = _today_utc()
        stats = report_bundle(ctx.journal, _today)
        book = stats.get("book", {}) or {}
        def _num(v, fmt):
            # Unknown-R stats are None: n/a, never fabricated 0
            # and never a crash formatting None (journal2 lane).
            return (fmt.format(v) if isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and math.isfinite(v) else "n/a")
        lines += ["## Results (from journal)", "",
                  f"trades: {book.get('trades', 0)}",
                  f"win_rate: {_num(book.get('win_rate'), '{:.1f}')}"
                  + ("%" if book.get('win_rate') is not None
                     else ""),
                  f"total_R: {book.get('total_r', 0):+.2f}R",
                  f"avg_R: {_num(book.get('avg_r'), '{:+.2f}')}"
                  + ("R" if book.get('avg_r') is not None else ""),
                  ('profit_factor: \u221e'
                   if book.get('pf') == float('inf') else
                   f"profit_factor: {_num(book.get('pf'), '{:.2f}')}"),
                  f"total_pnl: {book.get('total_pnl', 0):+.2f}"
                  + (f" (+{book['pnl_unknown']} PnL unknown, excluded)"
                     if book.get('pnl_unknown') else ""),
                  f"open_positions: {stats.get('open_count', 0)}", "",
                  "### Per playbook", ""]
        for pb, s in (stats.get("per_playbook") or {}).items():
            lines.append(f"- {pb}: {s.get('trades', 0)} trades, "
                         f"{_num(s.get('win_rate'), '{:.1f}')}"
                         f"{'% win' if s.get('win_rate') is not None else ' win n/a'}, "
                         f"{s.get('total_r', 0):+.2f}R, "
                         f"PnL {s.get('total_pnl', 0):+.2f}"
                         + (f" (+{s['pnl_unknown']} unknown)"
                            if s.get('pnl_unknown') else ""))
        trades = stats["recent"]
        today = _today
        todays = stats["todays"]
        lines += ["", f"### Today (UTC {today})", "",
                  f"closed: {len(todays)}, "
                  f"total_R: {sum(t['r_net'] for t in todays if isinstance(t.get('r_net'), (int, float))):+.2f}R"
                  + (f" (+{sum(1 for t in todays if not isinstance(t.get('r_net'), (int, float)))} R unknown, excluded)"
                     if any(not isinstance(t.get('r_net'), (int, float)) for t in todays) else "") + ", "
                  f"PnL: {sum(t['pnl_money'] for t in todays if t.get('pnl_money') is not None):+.2f}"
                  + (f" (+{sum(1 for t in todays if t.get('pnl_money') is None)} PnL unknown, excluded)"
                     if any(t.get('pnl_money') is None for t in todays) else ""), "",
                  "### Last 10 closed trades", ""]
        for t in trades[-10:]:
            side = "LONG" if t["direction"] > 0 else "SHORT"
            lines.append(f"- {(t.get('closed_ts') or '?')[:16]} "
                         f"{t['playbook']} {side} {t['r_net']:+.2f}R "
                         f"({t['reason']})")
        opens = stats["opens"]
        lines += ["", "### Open positions", ""]
        if not opens:
            lines.append("(none)")
        for o in opens:
            side = "LONG" if (o.get("direction") or 0) > 0 else "SHORT"
            lines.append(f"- {o.get('alert_id', '?')} {o.get('playbook', '?')} "
                         f"{side} entry {o.get('entry', '?')} "
                         f"stop {o.get('stop', '?')}")
    # Paper state (balance etc.) when the file exists — best effort.
    paper_state = manifest.get("paper_state")
    if paper_state:
        lines += ["", "## Paper state (paper_state/paper.json)", "",
                  f"balance: {paper_state.get('balance', '?')}",
                  f"pending_orders: {len(paper_state.get('pending_orders') or [])}",
                  f"tracked: {len(paper_state.get('tracked') or {})}",
                  f"next_ticket: {paper_state.get('next_ticket', '?')}"]
    lines += ["", "## Files in this bundle", ""]
    for f in manifest["files"]:
        lines.append(f"- {f['arcname']} ({f['bytes']} bytes, "
                     f"sha256 {f['sha256'][:12]}…)")
    if manifest.get("skipped"):
        lines += ["", "## Skipped", ""]
        for s in manifest["skipped"]:
            lines.append(f"- {s['arcname']}: {s['reason']}")
    if manifest.get("fallback_slim"):
        lines += ["", "> Note: full bundle exceeded the 45MB ZIP cap, "
                       "so this is the slim fallback (journal + "
                       "RESULTS.md + manifest only)."]
    lines += ["", "## Excluded by design",
              "", "- market-data CSVs (reproducible, hundreds of MB)",
              "- *.pkl / *.joblib binaries, chart PNGs, .venv, wheels",
              "- use /db for the single journal file, /report for the",
              "  report-only document.", ""]
    return "\n".join(lines)


def build_zip_bundle(*, out_dir: Path, zip_prefix: str,
                     files: list[Path], data_dir: Path,
                     manifest_base: dict, results_md_fn,
                     slim_files: list[Path] | None = None,
                     extra_files: list[tuple[Path, str]] | None = None
                     ) -> tuple[Path, dict]:
    """Generic bundle-ZIP writer shared by the OANDA + MT5 /harvest.

    ``results_md_fn(manifest)`` returns the RESULTS.md text and is
    called with ``files``/``skipped`` already filled in.  Same caps as
    the OANDA /harvest: 20MB/file, 45MB ZIP; oversize rebuilds the
    slim fallback (``slim_files`` + RESULTS.md + manifest) once.
    ``extra_files`` are (path, arcname) pairs written after the main
    files under their given names — generated evidence (e.g. a
    journal slice) that is not a plain data-dir file; they ride the
    slim fallback too.  Returns (zip_path, manifest).
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    manifest: dict = {**manifest_base, "files": [], "skipped": [],
                      "fallback_slim": False}
    extras = list(extra_files or [])

    def _write_zip(zip_path: Path, file_list: list[Path]) -> dict:
        entries: list[dict] = []
        skipped: list[dict] = []
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in file_list:
                try:
                    arc = str(p.relative_to(data_dir))
                except ValueError:
                    arc = p.name
                size = p.stat().st_size
                if size > HARVEST_MAX_FILE_BYTES:
                    skipped.append({"arcname": arc,
                                    "reason": f"{size} bytes > 20MB cap"})
                    continue
                zf.write(p, arc)
                entries.append({"arcname": arc, "bytes": size,
                                "sha256": _sha256_file(p)})
            for p, arc in extras:
                if not p.is_file():
                    continue
                size = p.stat().st_size
                if size > HARVEST_MAX_FILE_BYTES:
                    skipped.append({"arcname": arc,
                                    "reason": f"{size} bytes > 20MB cap"})
                    continue
                zf.write(p, arc)
                entries.append({"arcname": arc, "bytes": size,
                                "sha256": _sha256_file(p)})
            results_md = results_md_fn(
                {**manifest, "files": entries, "skipped": skipped})
            results_bytes = results_md.encode("utf-8")
            zf.writestr("RESULTS.md", results_bytes)
            full_manifest = {**manifest, "files": entries,
                             "skipped": skipped,
                             "zip_bytes": 0}
            family_bytes = json.dumps(
                full_manifest, indent=2, default=str).encode("utf-8")
            zf.writestr("manifest.json", family_bytes)
            # WS1 bundle contract (alerts/bundle.py — the shape
            # Devon's Archivist reads): the contract manifest rides
            # LAST and lists EVERY other member — data files,
            # RESULTS.md and the family manifest.json alike — so a
            # Devon reader verifies the whole bundle, family
            # manifest included, with nothing unmanifested.
            bundle_members = [
                {"name": e["arcname"], "size": e["bytes"],
                 "sha256": e["sha256"], "is_dir": False}
                for e in entries]
            bundle_members.append(
                bytes_member("RESULTS.md", results_bytes))
            bundle_members.append(
                bytes_member("manifest.json", family_bytes))
            zf.writestr(BUNDLE_MANIFEST_NAME, bundle_manifest_bytes(
                bundle_members, created_by="goldenswing",
                kind="harvest"))
        return {"files": entries, "skipped": skipped}

    zip_path = out_dir / f"{zip_prefix}-{stamp}.zip"
    outcome = _write_zip(zip_path, files)
    manifest["files"] = outcome["files"]
    manifest["skipped"] = outcome["skipped"]
    if zip_path.stat().st_size > HARVEST_MAX_ZIP_BYTES:
        if slim_files is None:
            zip_path.unlink(missing_ok=True)
            raise ValueError("bundle exceeds the 45MB ZIP cap "
                             "and no slim fallback was provided")
        zip_path.unlink(missing_ok=True)
        slim_path = out_dir / f"{zip_prefix}-{stamp}-slim.zip"
        manifest["fallback_slim"] = True
        outcome = _write_zip(slim_path, slim_files)
        manifest["files"] = outcome["files"]
        manifest["skipped"] = outcome["skipped"] + [{
            "arcname": "(full bundle)",
            "reason": f"ZIP > {HARVEST_MAX_ZIP_BYTES} bytes — slim fallback"}]
        zip_path = slim_path
        if zip_path.stat().st_size > HARVEST_MAX_ZIP_BYTES:
            zip_path.unlink(missing_ok=True)
            raise ValueError("even the slim harvest exceeds the 45MB ZIP cap")
    manifest["zip_bytes"] = zip_path.stat().st_size
    manifest["zip_name"] = zip_path.name
    return zip_path, manifest


def build_harvest_bundle(ctx: CommandContext, scope: str = "all") -> tuple[Path, dict]:
    """Build the harvest ZIP. Returns (zip_path, manifest)."""
    if scope not in HARVEST_SCOPES:
        raise ValueError(f"unknown scope {scope!r}; use one of {HARVEST_SCOPES}")
    data_dir, candidates = _harvest_candidates(ctx)
    chosen = _harvest_filter(candidates, scope)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else data_dir / "reports"
    harvested_utc = datetime.now(timezone.utc).isoformat()

    # Paper state snapshot for RESULTS.md (best effort, never fatal).
    paper_state = None
    paper_path = data_dir / "paper_state" / "paper.json"
    if paper_path.is_file():
        try:
            paper_state = json.loads(paper_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            paper_state = None

    manifest_base: dict = {
        "harvested_utc": harvested_utc,
        "scope": scope,
        "journal": str(ctx.journal_path) if ctx.journal_path else None,
        "feed": str(ctx.feed_status) if ctx.feed_status else None,
        "last_bar_time": ctx.last_bar_time,
        "last_price": ctx.last_price,
        "paper_state": paper_state,
    }
    journal_only = [p for p in chosen if "journal" in p.name]
    return build_zip_bundle(
        out_dir=out_dir, zip_prefix="goldenswing-harvest",
        files=chosen, data_dir=data_dir, manifest_base=manifest_base,
        results_md_fn=lambda m: _harvest_results_md(ctx, scope, m),
        slim_files=journal_only)


# ------------------------------------------------------------------ /statebundle
# /db sends the journal alone and /harvest mixes journal + state +
# results for review; neither is a RECOVERY bundle.  /statebundle
# is: the trade journal + the guard state + the deterministic
# (GSJ1) journal and its snapshot manifest, packed as ONE bundle
# carrying the WS1 contract manifest (alerts/bundle.py), so the
# trading engine's world is recoverable as one file — and readable
# by Devon's bundle verbs.
#
# Integrity is verified BEFORE anything is packed, and any damage
# REFUSES the export with the damage named: a bundle that silently
# carried a damaged journal as if it were whole would be worse
# than no bundle.  The trade journal is judged by its own tolerant
# read (records_with_health semantics: any unreadable line is
# damage); the deterministic journal by a pure read-only frame
# walk (magic / CRC / chain / sequence — the checks
# DeterministicJournal itself enforces) that NEVER constructs the
# journal on the path, because its loader truncates a torn tail
# and an export must not mutate what it copies; JSON state files
# must parse.  A bundle over the 45MB send cap is refused whole —
# state is never sliced.


class StateBundleError(Exception):
    """Integrity refusal — the export names the damage, never
    bundles it."""


def _jsonl_health(path: Path) -> tuple[int, int]:
    """(records, bad_lines) for a JSONL file, judged exactly the
    way TradeJournal.records_with_health judges: blank lines are
    skipped; unparseable or non-object lines are damage."""
    records = 0
    bad = 0
    with path.open("rb") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            try:
                rec = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                bad += 1
                continue
            if not isinstance(rec, dict):
                bad += 1
                continue
            records += 1
    return records, bad


def _trade_journal_health(ctx: CommandContext) -> tuple[int, int]:
    """(records, bad_lines) for the trade journal — through the
    attached journal's own read when one is attached (the same
    read /journal reports), else the identical file walk.

    When the journal's incremental index is ready, the counts
    come from it in O(1) — the index already parsed every
    record once and maintains the counts. The full read is the
    fallback while the index builds. (Command-latency lane:
    the full read is a ~5s parse at 43k records, ~50s live —
    the statebundle's verification must not pay it per call.)
    """
    if ctx.journal is not None:
        index_ready = getattr(ctx.journal, "index_ready", False)
        if index_ready:
            return (int(ctx.journal.index_record_count()),
                    int(ctx.journal.index_bad_lines()))
        records, bad, error = read_journal_records(ctx)
        if error is not None:
            raise StateBundleError(f"journal read failed: {error}")
        return len(records), int(bad)
    path = Path(ctx.journal_path) if ctx.journal_path else None
    if path is None or not path.is_file():
        raise StateBundleError("no journal file to export")
    return _jsonl_health(path)


def verify_deterministic_journal(path: Path) -> tuple[int, str]:
    """Pure read-only verification of a GSJ1 deterministic journal.

    Returns (frames, head_chain_hex).  Raises StateBundleError
    naming the damage — bad magic / CRC (decode_frame's own
    checks), a chain mismatch, a sequence gap, or a torn tail.
    Read-only by construction: no DeterministicJournal is
    constructed, so a torn tail is REPORTED, never truncated.
    """
    from goldenswing.engine.journal import (CorruptionError, _HEADER,
                                            _ZERO_CHAIN, decode_frame)
    buf = path.read_bytes()
    offset = 0
    prev = _ZERO_CHAIN
    expect_seq = 1
    frames = 0
    while offset < len(buf):
        try:
            frame, nxt = decode_frame(buf, offset)
        except CorruptionError as exc:
            raise StateBundleError(
                f"deterministic journal corrupt: {exc}") from exc
        if frame is None:
            raise StateBundleError(
                f"deterministic journal has a torn tail: "
                f"{len(buf) - offset} uncommitted byte(s) after seq "
                f"{expect_seq - 1} — its loader would truncate them; "
                f"export refused rather than bundle the journal "
                f"as if it were whole")
        expected = hashlib.sha256(
            prev + buf[offset:offset + _HEADER.size +
                       len(frame["payload"]) + 4]).digest()
        if frame["chain"] != expected:
            raise StateBundleError(
                f"deterministic journal corrupt: chain mismatch at "
                f"seq {frame['seq']} offset {offset}")
        if frame["seq"] != expect_seq:
            raise StateBundleError(
                f"deterministic journal corrupt: sequence gap "
                f"{expect_seq - 1} -> {frame['seq']} at offset {offset}")
        prev = frame["chain"]
        offset = nxt
        expect_seq += 1
        frames += 1
    return frames, prev.hex()


def _deterministic_dir(ctx: CommandContext,
                       data_dir: Path) -> Path | None:
    """The deterministic engine's directory: the attached
    runtime's journal parent when one is attached, else the
    conventional ``<data_dir>/deterministic`` when it exists."""
    det = getattr(ctx, "deterministic", None)
    journal = getattr(det, "journal", None) if det is not None else None
    jpath = getattr(journal, "path", None) if journal is not None else None
    if jpath:
        return Path(jpath).parent
    candidate = data_dir / "deterministic"
    return candidate if candidate.is_dir() else None


def _state_bundle_files(ctx: CommandContext, data_dir: Path,
                        journal_path: Path) -> list[Path]:
    """Journal + the state files that matter, in stable order."""
    names: list[Path] = [journal_path]
    for rel in ("confluence_journal.jsonl", "risk_state.json",
                "mt5_risk_state.json"):
        names.append(data_dir / rel)
    paper_dir = data_dir / "paper_state"
    names.append(paper_dir / "paper.json")
    names.append(paper_dir / "meta.json")
    det_dir = _deterministic_dir(ctx, data_dir)
    if det_dir is not None:
        names.append(det_dir / "deterministic.gsj")
        names.append(det_dir / "deterministic_snapshots" / "manifest.json")
        # Merkle anchor log + its published copy: the epoch chain
        # that covers the deterministic journal travels with it.
        # (The engine secret never does — it is not listed here.)
        names.append(det_dir / "anchors.jsonl")
        names.append(det_dir / "anchor_publish" / "local" / "epochs.jsonl")
    seen: set[str] = set()
    out: list[Path] = []
    for p in names:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.is_file():
            out.append(p)
    return out


def _state_arcname(p: Path, data_dir: Path) -> str:
    """Bundle member name for ``p``: data-dir-relative (POSIX), so
    deterministic/ and paper_state/ keep their shape; a name that
    would collide with the generated members is namespaced by its
    parent directory."""
    try:
        arc = p.relative_to(data_dir).as_posix()
    except ValueError:
        arc = p.name
    if arc in ("STATE.md", "manifest.json", BUNDLE_MANIFEST_NAME):
        arc = f"{p.parent.name}/{arc}"
    return arc


def build_state_bundle(ctx: CommandContext, *,
                       zip_prefix: str = "goldenswing-state"
                       ) -> tuple[Path, dict]:
    """Build the verified journal+state bundle.  Returns
    (zip_path, manifest).  Raises StateBundleError — with the
    damage named — when any integrity check fails or the bundle
    exceeds the send cap; nothing is packed before verification
    passes."""
    journal_path = None
    if ctx.journal_path:
        journal_path = Path(ctx.journal_path)
    elif ctx.journal is not None and getattr(ctx.journal, "path", None):
        journal_path = Path(ctx.journal.path)
    if journal_path is None or not journal_path.is_file():
        raise StateBundleError("no journal file to export")
    data_dir = journal_path.parent

    # ---- verify BEFORE packing: any damage refuses the export.
    records, bad = _trade_journal_health(ctx)
    if bad:
        raise StateBundleError(
            f"trade journal integrity check failed: {bad} unreadable "
            f"line(s) in {journal_path.name} — export refused; the "
            f"bundle would misrepresent a damaged journal as whole")
    det_dir = _deterministic_dir(ctx, data_dir)
    det_path = det_dir / "deterministic.gsj" if det_dir else None
    det_frames: int | None = None
    det_chain: str | None = None
    if det_path is not None and det_path.is_file():
        det_frames, det_chain = verify_deterministic_journal(det_path)
    anchor_epochs: int | None = None
    anchor_through: int | None = None
    anchor_path = det_dir / "anchors.jsonl" if det_dir else None
    if anchor_path is not None and anchor_path.is_file():
        # Structure verified here (roots, epoch links, seq); the
        # threshold signatures are verified on the box by the
        # runtime, which holds the secret — the secret itself is
        # never exported, and STATE.md says so.
        from goldenswing.live.anchor import AnchorStore
        _ok, _reason = AnchorStore(str(anchor_path)).verify_chain(
            check_signatures=False)
        if not _ok:
            raise StateBundleError(
                f"anchor chain integrity check failed: {_reason} "
                f"— export refused")
        _records = AnchorStore(str(anchor_path)).records()
        anchor_epochs = len(_records)
        anchor_through = (_records[-1].get("journal_to")
                          if _records else 0)
    files = _state_bundle_files(ctx, data_dir, journal_path)
    for p in files:
        if p.suffix == ".jsonl" and p != journal_path:
            _recs, cbad = _jsonl_health(p)
            if cbad:
                raise StateBundleError(
                    f"journal integrity check failed: {cbad} "
                    f"unreadable line(s) in {p.name} — export refused")
        elif p.suffix == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except (ValueError, OSError, UnicodeDecodeError) as exc:
                raise StateBundleError(
                    f"state file {p.name} is not readable JSON: "
                    f"{exc}") from exc

    # ---- pre-flight: a bundle over the 45MB send cap is refused
    # whole — but the refusal used to come only AFTER zipping the
    # whole journal (a 2GB journal deflates to ~140MB, over the
    # cap, after minutes of CPU). Estimate the packed size first
    # (sample-ratio for the journal, raw sizes for the small state
    # files — a safe overestimate) and refuse fast when it cannot
    # fit. The estimate is rough, so it only refuses the
    # clearly-doomed case; a bundle the estimate says fits is
    # still packed and still checked against the cap below.
    packed_estimate = 0.0
    for p in files:
        if p == journal_path:
            est = _estimate_deflated_bytes(p)
            packed_estimate += (est if est is not None
                                else float(p.stat().st_size))
        else:
            packed_estimate += float(p.stat().st_size)
    if packed_estimate > HARVEST_MAX_ZIP_BYTES:
        raise StateBundleError(
            f"state bundle refused before packing: journal "
            f"{journal_path.name} is {journal_path.stat().st_size} "
            f"bytes ({records} records) — packed it is estimated "
            f"{packed_estimate:.0f} bytes, over the 45MB send cap; "
            f"a state bundle is whole or refused, never sliced")

    # ---- pack: journal + state, then STATE.md, then the family
    # manifest, then the contract manifest LAST.
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else \
        data_dir / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    zip_path = out_dir / f"{zip_prefix}-{stamp}.zip"
    entries: list[dict] = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            arc = _state_arcname(p, data_dir)
            zf.write(p, arc)
            entries.append({"arcname": arc,
                            "bytes": p.stat().st_size,
                            "sha256": _sha256_file(p)})
        family: dict = {
            "bundle": "goldenswing state export",
            "exported_utc": datetime.now(timezone.utc).isoformat(),
            "journal": str(journal_path),
            "journal_records": records,
            "deterministic_frames": det_frames,
            "deterministic_head_chain": det_chain,
            "anchor_epochs": anchor_epochs,
            "anchor_journal_through": anchor_through,
            "files": entries,
            "zip_bytes": 0,
        }
        md_lines = [
            "# GoldenSwing state bundle", "",
            f"exported_utc: {family['exported_utc']}",
            f"journal: {journal_path.name} — {records} records, "
            f"integrity verified (0 unreadable lines)", ""]
        if det_frames is not None:
            md_lines.append(
                f"deterministic journal: {det_frames} frames, "
                f"chain verified, head {det_chain[:12]}…")
        else:
            md_lines.append("deterministic journal: not present")
        if anchor_epochs is not None:
            md_lines.append(
                f"journal anchors: {anchor_epochs} Merkle epoch(s), "
                f"covering journal through seq {anchor_through}; "
                f"epoch chain structure verified before packing "
                f"(threshold signatures verified on the box — the "
                f"engine secret is never exported)")
        elif det_frames is not None:
            md_lines.append(
                "journal anchors: none yet — no epoch written")
        md_lines += ["", "## Files in this bundle", ""]
        for e in entries:
            md_lines.append(f"- {e['arcname']} ({e['bytes']} bytes, "
                            f"sha256 {e['sha256'][:12]}…)")
        md_lines += ["",
                     "Integrity was verified BEFORE packing; any "
                     "damage would have refused the export.  The "
                     "bundle carries bundle.manifest.json (the "
                     "nomorals-bundle contract) — Devon opens and "
                     "verifies it natively.", ""]
        state_bytes = "\n".join(md_lines).encode("utf-8")
        zf.writestr("STATE.md", state_bytes)
        family_bytes = json.dumps(
            family, indent=2, default=str).encode("utf-8")
        zf.writestr("manifest.json", family_bytes)
        bundle_members = [
            {"name": e["arcname"], "size": e["bytes"],
             "sha256": e["sha256"], "is_dir": False}
            for e in entries]
        bundle_members.append(bytes_member("STATE.md", state_bytes))
        bundle_members.append(
            bytes_member("manifest.json", family_bytes))
        zf.writestr(BUNDLE_MANIFEST_NAME, bundle_manifest_bytes(
            bundle_members, created_by="goldenswing",
            kind="journal-state"))
    size = zip_path.stat().st_size
    if size > HARVEST_MAX_ZIP_BYTES:
        zip_path.unlink(missing_ok=True)
        raise StateBundleError(
            f"state bundle is {size} bytes — over the 45MB send "
            f"cap; a state bundle is whole or refused, never sliced")
    family["zip_bytes"] = size
    family["zip_name"] = zip_path.name
    return zip_path, family


@command("/statebundle",
         "verified journal + guard/deterministic state as one bundle ZIP")
def _statebundle(ctx: CommandContext, args: list[str]) -> CommandResult:
    try:
        zip_path, manifest = build_state_bundle(ctx)
    except StateBundleError as exc:
        return CommandResult(text=f"state bundle refused: {exc}")
    except Exception as exc:
        return CommandResult(
            text=f"state bundle failed: {type(exc).__name__}: {exc}")
    det = (f", deterministic {manifest['deterministic_frames']} frames"
           if manifest.get("deterministic_frames") is not None else "")
    caption = (f"🗄️ state bundle — journal "
               f"{manifest['journal_records']} records "
               f"(integrity verified{det}), "
               f"{len(manifest['files'])} files, "
               f"{manifest['zip_bytes'] // 1024}KB")
    return CommandResult(document=zip_path, caption=caption)


# ------------------------------------------------------------------ engine /
# backtest commands (deterministic engine + Telegram wiring).
#
# /backtest [days] [playbook] [sweep]
#                  — RUN a real whole-engine backtest (the live signal
#                  path: MT5Runner over historical bars via the sim
#                  feed/executor in scripts/backtest_full_engine.py),
#                  NOT an export of the paper journal.  Runs in a
#                  background thread so Telegram polling never blocks:
#                  the handler returns a "running…" ack immediately
#                  and the report file + summary are delivered through
#                  ctx.deliver when the run finishes (timeout 8h —
#                  measured engine speed is ~0.25s/tick, so 30 days is
#                  ~2.4h; a 10-minute timeout could never finish).
#                  Default 30 days, cap 90 days.  `sweep` = all
#                  playbooks over 90 days.  A bare playbook name runs
#                  that playbook alone.
# /backtest_send — same run, with the explicit instruction to drop the
#                  file back to Muse for review.
# /backtest_export — the OLD /backtest behaviour, renamed: export the
#                  paper journal's closed trades as a report file.
#                  /backtest must never be an exporter again.
# /journal       — journal head / record count / last record.
# /snapshot      — deterministic-engine snapshot manifest (N / N_prev)
#                  when an engine dir exists, else an honest "none yet".
# /reconcile     — reconciliation status from the journal (open vs
#                  closed); the live Reconciler is reported when the
#                  runner attaches one on ctx (ctx.reconciler).
# /health        — feed + journal + open positions in one reply.

#: Executing playbooks (the only ones /backtest can run alone).
BACKTEST_PLAYBOOKS: tuple[str, ...] = (
    "sweep_reversal", "fvg_midline", "trendline_retest", "fvg_limit",
    "inversion", "killzone_open", "judas_swing")

BACKTEST_DEFAULT_DAYS = 30
BACKTEST_MAX_DAYS = 90
# Timeout for one backtest run.  MEASURED (2026-10-16), not guessed:
# two-point fit from real runs (200 ticks = 113s, 1,109 ticks = 341s):
# ~65s startup (data load + full-history featurization + playbook
# fast-forward) + ~0.25s/tick, and one day is ~1,152 ticks
# (288 M5 bars x 4 ticks).  So 1 day is ~6 min, 30 days ~2.4h,
# 90 days ~7.2h.  A 10-minute timeout can never finish a real run
# — the job runs in a background subprocess, Telegram polling
# never blocks, and the ack quotes the measured ETA.
BACKTEST_TIMEOUT_S = 8 * 3600  # 8 hours: covers 90 days + startup
BACKTEST_STARTUP_S = 65.0
BACKTEST_SECONDS_PER_TICK = 0.25
BACKTEST_TICKS_PER_DAY = 1152


def estimate_backtest_eta_s(days: int) -> float:
    """Estimated wall seconds for a `days`-long backtest run."""
    return BACKTEST_STARTUP_S + days * BACKTEST_TICKS_PER_DAY \
        * BACKTEST_SECONDS_PER_TICK


def _eta_text(days: int) -> str:
    mins = estimate_backtest_eta_s(days) / 60.0
    if mins < 90:
        return f"~{mins:.0f} min"
    return f"~{mins / 60.0:.1f} h"


def _backtest_rows_from_journal(ctx: CommandContext) -> list[dict]:
    """Trade rows for the backtest exporter, from the paper journal."""
    from goldenswing.execution.reporting import iter_paper_trades
    if ctx.journal is None:
        return []
    rows: list[dict] = []
    for t in iter_paper_trades(ctx.journal):
        rows.append({
            "playbook": t.get("playbook", "?"),
            "direction": t.get("direction", 0),
            "r_net": t.get("r_net", 0.0),
            "pnl": t.get("pnl_money"),
            "reason": t.get("reason", ""),
        })
    return rows


def _d1_coverage(ctx: CommandContext) -> tuple[int | None, bool]:
    """(d1_bars, d1_stale) from feed_status when available.

    The paper loop reports hierarchy-blocked D1 staleness via
    feed_status; when it says the D1 feed is stale the backtest
    summary must say so too — never claim clean on stale D1 data.
    """
    fs = ctx.feed_status or {}
    if not fs:
        return None, False
    stale = not bool(fs.get("ok", True))
    return None, stale


def build_backtest_export_result(ctx: CommandContext, *,
                                 drop_back: bool = False) -> CommandResult:
    """The journal exporter: paper-journal closed trades -> report file.

    This is the OLD /backtest behaviour, renamed.  /backtest itself
    runs a real backtest; this stays for exporting what the paper
    loop actually traded.
    """
    from goldenswing.engine.backtest_export import (
        format_summary, write_report)
    if ctx.journal is None:
        return CommandResult(
            text="no journal attached — nothing to export. "
                 "Run the paper loop or a backtest first.")
    rows = _backtest_rows_from_journal(ctx)
    if not rows:
        return CommandResult(
            text="no closed trades in the journal yet — "
                 "nothing to export. Run the paper loop first.")
    d1_bars, d1_stale = _d1_coverage(ctx)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else \
        Path.cwd() / "data" / "reports"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path, _summary = write_report(
        rows, out_dir / f"backtest-{stamp}.md",
        period="paper journal", d1_bars=d1_bars, d1_stale=d1_stale)
    summary = format_summary(_summary)
    caption = summary
    if drop_back:
        caption += "\nDrop this file back to Muse for review."
    # Caption limit is 1024 chars in the sender; keep it concise.
    if len(caption) > 1000:
        caption = caption[:997] + "…"
    # Documents carry navigation too (audit check 3).
    return CommandResult(
        document=path, caption=caption,
        reply_markup=fmt_next_keyboard("/status", "/backtest", "/report"))


# Backwards-compatible alias (old name); new code uses the export name.
def build_backtest_result(ctx: CommandContext, *,
                          drop_back: bool = False) -> CommandResult:
    """Deprecated: the old exporter.  Use build_backtest_export_result."""
    return build_backtest_export_result(ctx, drop_back=drop_back)


# ------------------------------------------------------- real backtest jobs

@dataclass
class BacktestJob:
    """One async whole-engine backtest run."""
    days: int
    playbook: str | None
    drop_back: bool
    out_dir: Path
    status: str = "running"          # running | done | failed
    report: dict | None = None       # results.json content on success
    report_path: Path | None = None  # markdown report on success
    error: str | None = None
    thread: threading.Thread | None = None


_BACKTEST_JOBS: dict[str, BacktestJob] = {}
_BACKTEST_LOCK = threading.Lock()
#: Test hook: when set, jobs call this instead of the subprocess.
#: Signature: fn(job) -> dict (results.json content).  None = real run.
_BACKTEST_RUNNER_OVERRIDE: Callable | None = None


def set_backtest_runner_for_tests(fn: Callable | None) -> None:
    """Install / clear the test runner override for backtest jobs."""
    global _BACKTEST_RUNNER_OVERRIDE
    _BACKTEST_RUNNER_OVERRIDE = fn


def reset_backtest_jobs_for_tests() -> None:
    """Clear finished/running job state (tests only)."""
    with _BACKTEST_LOCK:
        _BACKTEST_JOBS.clear()


def parse_backtest_args(args: list[str]) -> tuple[int, str | None, str | None]:
    """Parse /backtest args -> (days, playbook, error).

    Tokens: an integer = days (clamped to 1..90); a known executing
    playbook name = run it alone; ``sweep`` = all playbooks, 90 days
    unless an explicit day count is given.  Anything else is an
    error naming the valid tokens.
    """
    days: int | None = None
    playbook: str | None = None
    sweep = False
    for tok in (args or []):
        low = tok.lower()
        if low == "sweep":
            sweep = True
        elif low.isdigit():
            days = int(low)
        elif low in BACKTEST_PLAYBOOKS:
            playbook = low
        else:
            return (BACKTEST_DEFAULT_DAYS, None,
                    f"unknown /backtest arg {tok!r} — use a day count "
                    f"(1–{BACKTEST_MAX_DAYS}), a playbook name "
                    f"({', '.join(BACKTEST_PLAYBOOKS)}), or `sweep`.")
    if days is None:
        days = BACKTEST_MAX_DAYS if sweep else BACKTEST_DEFAULT_DAYS
    if days > BACKTEST_MAX_DAYS:
        days = BACKTEST_MAX_DAYS
    if days < 1:
        days = 1
    return days, playbook, None


def _backtest_limits_block(d1_stale: bool) -> str:
    """Honest limits block for every backtest report."""
    lines = [
        "⚠️ Limits (read before trusting this):",
        "• Ticks are simulated: 4 per M5 bar in fixed OHLC order — "
        "intrabar path is approximated, not real ticks.",
        "• Fills at tick mid, zero slippage model; spread constant 0.20 "
        "(Exness demo minimum — real spread varies).",
        "• H4/D1/W1/MN1 resampled from H1; D1 was H1-resampled. "
        "W1/MN1 EMA200 insufficient → Golden Swing untestable, "
        "alignment never reaches Golden Swing on this window.",
        "• News pause OFF (no historical calendar); Golden Swing "
        "confirmation auto-fire (timeout default).",
    ]
    if d1_stale:
        lines.append("• ⚠️ D1 feed was STALE at run time — D1 coverage "
                     "insufficient, treat D1-gated results as suspect.")
    return "\n".join(lines)


def format_backtest_report(report: dict, *, days: int,
                            playbook: str | None,
                            d1_stale: bool) -> tuple[str, str]:
    """Septorch-style (summary, markdown) from a results.json report."""
    window = report.get("window", {}) or {}
    trades = report.get("trades", {}) or {}
    per_pb = report.get("per_playbook", {}) or {}
    closed = int(trades.get("closed", 0))
    win_rate = float(trades.get("win_rate", 0.0))
    total_r = float(trades.get("total_r", 0.0))
    total_dollar = float(trades.get("total_dollar", 0.0))
    pf = trades.get("profit_factor", 0.0)
    max_dd = float(trades.get("max_drawdown_r", 0.0))
    pf_txt = "∞" if pf == float("inf") else f"{float(pf):.2f}"
    pb_txt = playbook or "all executing"
    ticks_txt = f"{int(window.get('ticks', 0)):,}"
    unrealized_r = float(trades.get("open_at_end_unrealized_r", 0.0))
    avg_r = float(trades.get("avg_r", 0.0))
    lines = [
        fmt_section("📊", "Backtest — Whole Engine"),
        f"period: last {fmt_code(days)} days · "
        f"{fmt_code(window.get('start', '?'))} → "
        f"{fmt_code(window.get('end_open', '?'))}",
        f"playbooks: {fmt_code(pb_txt)} · "
        f"ticks: {fmt_code(ticks_txt)}",
        "",
        fmt_section("📈", "Trades"),
        f"closed: {fmt_code(closed)} · "
        f"open at end: {fmt_code(trades.get('open_at_end', 0))} "
        f"(unrealized {fmt_code(f'{unrealized_r:+.2f}R')}, not in totals)",
        f"win rate: {fmt_progress(win_rate)}",
        f"total: {fmt_r(total_r)} · {fmt_pnl(total_dollar)} · "
        f"avg {fmt_code(f'{avg_r:+.3f}R')} · "
        f"PF {fmt_code(pf_txt)} · MaxDD {fmt_code(f'{max_dd:.2f}R')}",
        "",
        fmt_section("🎯", "Per-Playbook"),
    ]
    if per_pb:
        for name in sorted(per_pb):
            d = per_pb[name] or {}
            lines.append(
                f"  🎯 {fmt_code(name)}: {d.get('trades', 0)} trades, "
                f"{fmt_r(float(d.get('total_r', 0.0)))} · "
                f"{fmt_pnl(float(d.get('total_dollar', 0.0)))}")
    else:
        lines.append(f"  {fmt_none()} — no closed trades")
    lines += ["", _backtest_limits_block(d1_stale)]
    summary = "\n".join(lines)
    md = summary + "\n\n```json\n" + json.dumps(report, indent=2,
                                               default=str) + "\n```\n"
    return summary, md


def _run_backtest_subprocess(job: BacktestJob) -> dict:
    """Run the real whole-engine backtest; return results.json content."""
    repo_root = Path(__file__).resolve().parents[2]
    script = repo_root / "scripts" / "backtest_full_engine.py"
    cmd = [sys.executable, str(script), "--out", str(job.out_dir),
           "--days", str(job.days)]
    if job.playbook:
        cmd += ["--only-playbook", job.playbook]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=BACKTEST_TIMEOUT_S, encoding="utf-8",
                          errors="replace")
    results_path = job.out_dir / "results.json"
    if proc.returncode != 0:
        combined = proc.stderr or proc.stdout or ""
        # Missing-feed failure must surface as the clear message,
        # never a pandas traceback as the first signal.
        if "Backtest data missing:" in combined:
            line = next(
                (ln.strip() for ln in combined.splitlines()
                 if "Backtest data missing:" in ln),
                combined.strip())
            raise RuntimeError(line)
        tail = combined[-500:]
        raise RuntimeError(
            f"backtest subprocess failed (exit {proc.returncode}): {tail}")
    if not results_path.exists():
        raise RuntimeError("backtest subprocess finished but no "
                           "results.json was written")
    return json.loads(results_path.read_text(encoding="utf-8"))


def _finish_backtest_job(job: BacktestJob, ctx: CommandContext,
                         d1_stale: bool) -> None:
    """Run one job to completion, then deliver its report."""
    try:
        if _BACKTEST_RUNNER_OVERRIDE is not None:
            report = _BACKTEST_RUNNER_OVERRIDE(job)
        else:
            report = _run_backtest_subprocess(job)
        summary, md = format_backtest_report(
            report, days=job.days, playbook=job.playbook, d1_stale=d1_stale)
        if job.drop_back:
            summary += "\nDrop this file back to Muse for review."
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        pb_tag = job.playbook or "all"
        path = job.out_dir / f"backtest-{job.days}d-{pb_tag}-{stamp}.md"
        path.write_text(md, encoding="utf-8")
        job.report = report
        job.report_path = path
        job.status = "done"
        caption = summary if len(summary) <= 1000 else summary[:997] + "…"
        # Mirror the backtest ack's buttons on the delivered file.
        result = CommandResult(
            document=path, caption=caption,
            reply_markup=fmt_next_keyboard("/backtest_export", "/status",
                                           "/health"))
    except Exception as exc:  # noqa: BLE001 — a failed run still reports
        job.status = "failed"
        job.error = f"{type(exc).__name__}: {exc}"
        if "Backtest data missing:" in str(exc):
            result = CommandResult(
                text=f"📊 Backtest data missing — no run started.\n"
                     f"{exc}\n"
                     f"({job.days} days, playbook "
                     f"{job.playbook or 'all'}) — pull the latest "
                     f"main on EC2, then re-run with /backtest.")
        else:
            result = CommandResult(
                text=f"📊 Backtest failed: {job.error}\n"
                     f"({job.days} days, playbook "
                     f"{job.playbook or 'all'}) — the run itself errored, "
                     f"not the engine. Re-run with /backtest.")
    finally:
        with _BACKTEST_LOCK:
            # Pop only OUR job: a reset/new job must not be
            # evicted by a finishing predecessor (races lane).
            if _BACKTEST_JOBS.get("global") is job:
                _BACKTEST_JOBS.pop("global", None)
    deliver = getattr(ctx, "deliver", None)
    if callable(deliver):
        try:
            deliver(result)
        except Exception:
            pass  # delivery failure must not resurrect the job


def start_backtest_job(ctx: CommandContext, *, days: int,
                       playbook: str | None, drop_back: bool,
                       d1_stale: bool) -> tuple[BacktestJob | None, str | None]:
    """Start an async backtest job, or (None, reason) if one is running."""
    with _BACKTEST_LOCK:
        existing = _BACKTEST_JOBS.get("global")
        if existing is not None and existing.status == "running":
            return None, "already running"
        out_dir = Path(ctx.reports_dir) if ctx.reports_dir else \
            Path.cwd() / "data" / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        job = BacktestJob(days=days, playbook=playbook,
                          drop_back=drop_back, out_dir=out_dir)
        _BACKTEST_JOBS["global"] = job
    thread = threading.Thread(target=_finish_backtest_job,
                              args=(job, ctx, d1_stale),
                              daemon=True, name="goldenswing-backtest")
    job.thread = thread
    try:
        thread.start()
    except Exception:
        # A thread that never starts must not wedge /backtest
        # as "already running" for the process life.
        with _BACKTEST_LOCK:
            if _BACKTEST_JOBS.get("global") is job:
                _BACKTEST_JOBS.pop("global", None)
        raise
    return job, None


def start_backtest_from_args(ctx: CommandContext, args: list[str], *,
                             drop_back: bool) -> CommandResult:
    """Shared /backtest + /backtest_send: parse, start, ack."""
    days, playbook, error = parse_backtest_args(args)
    if error:
        return CommandResult(text=error)
    _d1_bars, d1_stale = _d1_coverage(ctx)
    _job, busy = start_backtest_job(
        ctx, days=days, playbook=playbook, drop_back=drop_back,
        d1_stale=d1_stale)
    if busy:
        return CommandResult(
            text="📊 Backtest already running — wait for its report "
                 "before starting another. One run at a time.")
    capped = ""
    if args and any(t.isdigit() and int(t) > BACKTEST_MAX_DAYS
                    for t in args):
        capped = f" (requested > {BACKTEST_MAX_DAYS}, capped)"
    stale = ("\n⚠️ D1 feed is STALE — D1 coverage insufficient, "
             "results will carry that warning."
             if d1_stale else "")
    return CommandResult(
        text="📊 Backtest running…\n"
             f"period: last {fmt_code(days)} days{capped} · "
             f"playbooks: {fmt_code(playbook or 'all executing')}\n"
             "engine: real MT5Runner over historical bars (sim "
             "feed/executor) · $10,000 · 1% risk · spread 0.20\n"
             f"ETA: {fmt_code(_eta_text(days))} (measured ~0.25s/tick + "
             "~65s startup) — I'll send the report file + summary "
             "when it finishes. The bot keeps trading meanwhile."
             f"{stale}",
        reply_markup=fmt_next_keyboard("/backtest_export", "/status",
                                        "/health"))


@command("/backtest", "run a real whole-engine backtest (async)")
def _backtest(ctx: CommandContext, args: list[str]) -> CommandResult:
    return start_backtest_from_args(ctx, args, drop_back=False)


@command("/backtest_send", "run a real backtest, send file to drop back")
def _backtest_send(ctx: CommandContext, args: list[str]) -> CommandResult:
    return start_backtest_from_args(ctx, args, drop_back=True)


@command("/backtest_export", "export paper-journal trades as a report file")
def _backtest_export(ctx: CommandContext, args: list[str]) -> CommandResult:
    return build_backtest_export_result(ctx, drop_back=False)


@command("/journal_export", "export paper-journal trades as a report file")
def _journal_export(ctx: CommandContext, args: list[str]) -> CommandResult:
    return build_backtest_export_result(ctx, drop_back=False)


@command("/journal", "journal head / record count / last record")
def _journal(ctx: CommandContext, args: list[str]) -> CommandResult:
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    count, bad, last, error = journal_summary(ctx)
    lines = [fmt_section("📓", "Journal"),
             f"journal: {fmt_code(ctx.journal_path or '(unknown path)')}"]
    if error is not None:
        # A failed read is a failure, not "records: 0".
        lines.append(f"journal read failed: {error}")
    else:
        lines.append(journal_count_line(count, bad))
        if last is not None:
            lines.append(journal_last_line(last))
    lines.append(fmt_next_cta("/snapshot", "/health", "/status"))
    return CommandResult(text="\n".join(lines))


@command("/snapshot", "deterministic-engine snapshot manifest (N / N_prev)")
def _snapshot(ctx: CommandContext, args: list[str]) -> CommandResult:
    # Engine dir: alongside the journal (data/engine/) when present.
    base = Path(ctx.journal_path).parent / "engine" \
        if ctx.journal_path else Path.cwd() / "data" / "engine"
    manifest_path = base / "manifest.json"
    if not manifest_path.exists():
        return CommandResult(
            text="no deterministic-engine snapshots yet — "
                 "the engine has not written a snapshot manifest. "
                 "Paper journal snapshots are separate (see /db).")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return CommandResult(
            text=f"snapshot manifest unreadable: {exc}")
    snaps = manifest.get("snapshots", [])
    if not snaps:
        return CommandResult(text="snapshot manifest is empty.")
    lines = [fmt_section("📸", "Snapshots (newest first):"), ""]
    for s in snaps:
        lines.append(
            f"N={fmt_code(s.get('watermark'))} "
            f"root={fmt_code(str(s.get('snapshot_root'))[:12] + '…')} "
            f"chain={fmt_code(str(s.get('chain_n'))[:12] + '…')}")
    return CommandResult(
        text="\n".join(lines),
        reply_markup=fmt_next_keyboard("/journal", "/health", "/status"))


@command("/reconcile", "reconciliation status: unresolved / open vs closed")
def _reconcile(ctx: CommandContext, args: list[str]) -> CommandResult:
    reconciler = getattr(ctx, "reconciler", None)
    if reconciler is not None:
        unresolved = reconciler.unresolved()
        return CommandResult(
            text="\n".join([
                fmt_section("🔄", "Reconciliation"),
                f"reconciler phase: {fmt_code(reconciler.phase)}",
                f"unresolved: {len(unresolved)}",
                f"reconciliation_complete: "
                f"{reconciler.reconciliation_complete}",
                f"holding queue: {len(reconciler.holding)}"]),
            reply_markup=fmt_next_keyboard("/health", "/journal",
                                            "/status"))
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    from goldenswing.execution.reporting import open_positions
    try:
        opens = open_positions(ctx.journal)
    except Exception as exc:
        # Unknown is not zero: a failed read must not pose as
        # "no unclosed positions".
        return CommandResult(
            text="\n".join([
                fmt_section("🔄", "Reconciliation"),
                "no live reconciler attached to this loop.",
                f"journal open positions: unknown — journal read "
                f"failed: {type(exc).__name__}: {exc}"]),
            reply_markup=fmt_next_keyboard("/health", "/journal", "/status"))
    return CommandResult(
        text="\n".join([
            fmt_section("🔄", "Reconciliation"),
            "no live reconciler attached to this loop.",
            f"journal open positions (unclosed): {len(opens)}",
            "Run the deterministic engine for live "
            "UNCONFIRMED/UNKNOWN reconciliation status."]),
        reply_markup=fmt_next_keyboard("/health", "/journal", "/status"))


@command("/health", "feed + journal + open positions health")
def _health(ctx: CommandContext, args: list[str]) -> CommandResult:
    fs = ctx.feed_status or {}
    lines = [fmt_section("❤️", "HEALTH"), "",
             fmt_section("📡", "Feed"),
             fmt_feed_line(fs, ctx.last_bar_time, ctx.last_price)]
    if getattr(ctx, "deterministic", None) is not None:
        try:
            det = ctx.deterministic.status()
            lines += ["", fmt_section("🧱", "Deterministic Engine"),
                      f"deterministic: {det.get('phase')} "
                      f"head={fmt_code(det.get('head'))} "
                      f"commit={fmt_code(det.get('commit_index'))} "
                      f"unresolved={det.get('unresolved')}"]
            anchor = det.get("anchor") or {}
            if anchor:
                lines.append(
                    f"journal anchors: {anchor.get('verdict')} "
                    f"({anchor.get('epochs')} epoch(s), "
                    f"{anchor.get('trust')})")
                for key in ("error", "publish_error"):
                    if anchor.get(key):
                        lines.append(f"anchor problem: {anchor[key]}")
        except Exception:
            pass
    if ctx.journal is not None:
        records, bad, error = read_journal_records(ctx)
        lines += ["", fmt_section("📓", "Journal")]
        if error is not None:
            lines.append(f"journal read failed: {error}")
        else:
            count = f"journal records: {len(records)}"
            if bad:
                count += f" ({bad} unreadable skipped)"
            lines.append(count)
    if ctx.paper is not None:
        try:
            lines += ["", fmt_section("📈", "Open Paper Positions"),
                      f"open paper positions: "
                      f"{len(ctx.paper.positions())}"]
        except Exception:
            pass
    lines.append(fmt_next_cta("/status", "/reconcile", "/journal"))
    return CommandResult(text="\n".join(lines))


@command("/harvest", "harvest database + journal + state + results as one ZIP")
def _harvest(ctx: CommandContext, args: list[str]) -> CommandResult:
    scope = (args[0].lower() if args else "all")
    if scope not in HARVEST_SCOPES:
        return CommandResult(
            text="usage: /harvest [all|journal|state|results]\n"
                 "all = journal + state + results (default). "
                 "CSVs / pkl / PNGs excluded by design.")
    if scope != "state" and ctx.journal is None:
        return CommandResult(text="no journal attached.")
    try:
        zip_path, manifest = build_harvest_bundle(ctx, scope)
    except Exception as exc:
        return CommandResult(
            text=f"harvest failed: {type(exc).__name__}: {exc}")
    files = manifest["files"]
    n_trades = "?"
    total_r = ""
    if ctx.journal is not None:
        try:
            from goldenswing.execution.reporting import paper_book_stats
            book = paper_book_stats(ctx.journal).get("book", {}) or {}
            n_trades = book.get("trades", 0)
            total_r = f", {book.get('total_r', 0):+.2f}R"
        except Exception:
            pass
    caption = (f"📦 harvest {scope} — {n_trades} trades{total_r}, "
               f"{len(files)} files, {manifest['zip_bytes'] // 1024}KB — "
               f"RESULTS.md inside has the full breakdown")
    return CommandResult(document=zip_path, caption=caption)
