"""Telegram command surface for the MT5 engine.

Separate registry from the OANDA loop's :data:`COMMANDS` — the MT5
engine answers /status /report /db /trades /harvest /ticks from its
OWN journal/state (``data/mt5_*``), never the OANDA loop's
``data/paper_state/`` / ``trade_journal.jsonl``.  Each process owns
its registry, so importing this module never clobbers the OANDA
handlers in-process.

Polling: the MT5 engine owns ``getUpdates`` by default (see
``MT5RunnerConfig.poll_commands``).  The OANDA loop's poller must be
OFF at cutover (``GS_TELEGRAM_POLL=0``) — one getUpdates consumer
only, or the two pollers steal each other's updates.

/harvest scopes (same caps as the OANDA harvest: 20MB/file, 45MB
ZIP, slim fallback):

    /harvest           — all (journal + state + tick CSVs + results)
    /harvest journal   — MT5 journal only
    /harvest state     — MT5 risk state only
    /harvest ticks     — tick CSVs only (the backtest feed)
    /harvest results   — RESULTS.md + manifest only (no raw files)

Chart PNGs are EXCLUDED from the bundle by design (they already
ride the Telegram alerts, and they would blow the ZIP cap).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import tempfile
import threading
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..feed.tick_log import export_tick_history, normalize_tick_frame
from ..feed.mt5 import MT5Feed
from ..live.derived_frames import derive_h2, derive_m3
from ..alerts import commands as _alerts_commands
from ..alerts.commands import (CommandContext, CommandResult,
                               CommandRouter, StateBundleError,
                               build_state_bundle, build_zip_bundle,
                               fmt_code, fmt_feed_line,
                               fmt_next_keyboard, fmt_none, fmt_pnl,
                               fmt_progress, fmt_r, fmt_section,
                               journal_count_line, journal_db_result,
                               journal_last_line, journal_summary,
                               last_journal_manifest,
                               next_button_rows,
                               write_journal_slice,
                               _ascii_digits_value,
                               _atomic_text_write,
                               _atomic_zip_write,
                               _is_hardlinked, _md,
                               _normalize_command_name, _num,
                               _open_dir_fd, _prepare_out_dir)
from ..alerts.callbacks import _exact_text, _redact_text
from ..alerts.markup import _clean_text
from .mt5_config import (EXECUTE_PLAYBOOK_NAMES,
                        describe_change, parse_set)

#: name -> (description, handler).  Populated by @mt5_command.
MT5_COMMANDS: dict = {}
_MT5_COMMANDS_LOCK = threading.Lock()


def mt5_command(name: str, description: str):
    """Register an MT5-engine ``/command`` handler.

    Same registry integrity as the alerts router (tg4b): the name
    must be a reachable Telegram command in canonical form and a
    duplicate refuses loudly — the old shape silently overwrote
    /status and accepted unreachable names no tap could run."""
    # Stored text only (tg9a, alerts twin tg8a): a lying
    # str()/strip() once echoed unbounded/secret spellings and
    # a subclass description claimed clean over a stored secret
    # that /help then rendered in any chat.
    exact_name = _exact_text(name)
    normalized = _normalize_command_name(name)
    if normalized is None or normalized != exact_name:
        raise ValueError(
            "unreachable MT5 command name: "
            f"{exact_name[:64]!r}" if exact_name is not None else
            f"unreachable MT5 command name: {type(name).__name__} "
            "(want /[a-z0-9_]{1,32})")
    exact_desc = _exact_text(description)
    if exact_desc is None or len(exact_desc) > 4096 \
            or not exact_desc.strip():
        raise ValueError(
            f"command {normalized} needs a description for /help")
    desc = _redact_text(_clean_text(exact_desc).strip()[:200])

    def deco(fn):
        if not callable(fn):
            raise TypeError(
                f"command {normalized} handler is not callable")
        with _MT5_COMMANDS_LOCK:
            if normalized in MT5_COMMANDS:
                raise ValueError(
                    f"duplicate MT5 command registration: {normalized}")
            MT5_COMMANDS[normalized] = (desc, fn)
        return fn

    return deco


def mt5_router(owner_chat_id, owner_user_id=None, on_denied=None,
               ) -> CommandRouter:
    """CommandRouter bound to the MT5 registry (owner-gated), with
    the persistent-menu button texts aliased to slash commands.

    Aliases come from the canonical table, never the mutable
    MENU_ALIASES global (exec9c: mutating it retargeted the
    Status menu tap to /pause).  The mirror recipient
    (8858363750) is receive-only: the alerts owner gate
    refuses it as an owner slot however respelled, and
    indirect authorship (forwarded / via_bot / sender_chat)
    never counts as the owner acting."""
    return CommandRouter(owner_chat_id=owner_chat_id,
                         owner_user_id=owner_user_id,
                         on_denied=on_denied,
                         registry=MT5_COMMANDS,
                         aliases=dict(_CANONICAL_MENU_ALIASES))


def _today_utc() -> str:
    """Today's NY trading-day date (name kept for callers):
    Sunday evening is already Monday; UTC midnight must not
    split the evening session's P&L (dayroll lane)."""
    from ..live.market_hours import trading_day
    day = trading_day()
    return day.isoformat() if day is not None else \
        datetime.now(timezone.utc).date().isoformat()


# ------------------------------------------------------- inline keyboards
# Callback data is ``mt5:<action>`` / ``mt5:confirm:<token>`` /
# ``mt5:cancel:<token>`` — short (Telegram caps callback_data at 64
# bytes) and namespaced so the MT5 poller never mistakes a legacy
# ``gs:<action>:<alert_id>`` button for its own.

MT5_CALLBACK_PREFIX = "mt5"


def mt5_control_keyboard() -> dict:
    """Pause / Resume / Trim / Cancel pending / Refresh (+ Config)."""
    # Real platform colour with meaning (Bot API button style),
    # never colour-by-emoji alone: stop/cancel = danger,
    # resume = success, trim/refresh = primary.
    return {"inline_keyboard": [
        [{"text": "⏸ Pause", "style": "danger",
          "callback_data": "mt5:pause"},
         {"text": "▶ Resume", "style": "success",
          "callback_data": "mt5:resume"}],
        [{"text": "✂️ Trim", "style": "primary",
          "callback_data": "mt5:trim"},
         {"text": "❌ Cancel pending", "style": "danger",
          "callback_data": "mt5:cancel_pending"}],
        [{"text": "🔄 Refresh", "style": "primary",
          "callback_data": "mt5:refresh"},
         {"text": "⚙️ Config", "callback_data": "mt5:config"}],
    ]}


def mt5_confirm_keyboard(token: str) -> dict:
    """Confirm / Cancel for one pending mutating action.

    A junk/over-long token cannot ride callback_data (64-byte
    cap) — it yields the Back keyboard instead of a confirm
    button Telegram refuses whole (or a ``confirm:None`` tap
    that stages nothing)."""
    # Exact minted-token shape (tg9a): a flipping __format__
    # token passed the size check as "tok" and minted a Cancel
    # button carrying a different payload than Confirm.
    token = _exact_text(token)
    if token is None or not _MT5_TOKEN_RE.match(token):
        return mt5_back_keyboard()
    return {"inline_keyboard": [[
        {"text": "✅ Confirm", "style": "success",
         "callback_data": f"mt5:confirm:{token}"},
        {"text": "❌ Cancel", "style": "danger",
         "callback_data": f"mt5:cancel:{token}"},
    ]]}


def mt5_nav_keyboard() -> dict:
    """Read-only navigation for assess / health / forecast messages.

    Separate from mt5_control_keyboard (pinned by tests, and a
    message carries exactly one markup): control messages keep
    theirs; these read-only messages get Status / Assess all /
    Health / Train forecast. Tapping re-renders in place for text
    results, or sends the document for /assess all.
    """
    return {"inline_keyboard": [
        [{"text": "📊 Status", "callback_data": "mt5:status"},
         {"text": "🧭 Assess all", "callback_data": "mt5:assess_all"}],
        [{"text": "❤️ Health", "callback_data": "mt5:health"},
         {"text": "🔮 Train forecast",
          "callback_data": "mt5:forecast_train"}],
    ]}


def mt5_back_keyboard() -> dict:
    """Bare Back row, for command results that carry no keyboard.

    The callback branch falls back to this so tapping into a
    keyboard-less result (e.g. /set usage) never strands the user
    on a message with no way back.
    """
    return {"inline_keyboard": [
        [{"text": "« Back to Status", "callback_data": "mt5:cmd:/status"}],
    ]}


def mt5_control_with_next(*commands: str, back: bool = True) -> dict:
    """Control rows + next-action buttons + Back, one markup.

    mt5_control_keyboard itself stays pinned exactly; the merge
    happens here so control messages keep their actions AND gain
    the next navigation the old ``➡️ Next:`` text line named.
    ``back=False`` is for the hub screen itself (/status): a
    screen never shows a button to itself (owner complaint
    2026-10-26 — the status page carried a « Back to Status »
    row pointing at itself).
    """
    rows = [list(row) for row in
            mt5_control_keyboard()["inline_keyboard"]]
    rows += next_button_rows(*commands, back=back)
    return {"inline_keyboard": rows}


def mt5_nav_with_next(*commands: str) -> dict:
    """Nav rows + next-action buttons, one markup.

    No extra Back row: the nav rows already carry a Status button,
    which is the Back destination.
    """
    rows = [list(row) for row in mt5_nav_keyboard()["inline_keyboard"]]
    rows += next_button_rows(*commands, back=False)
    return {"inline_keyboard": rows}


# ------------------------------------------------- persistent reply menu
# The always-visible bottom menu (reply keyboard, not inline): sent
# on /start and /menu, then KEPT by Telegram (is_persistent) across
# every later message.  It is NOT re-sent with every reply — a
# message carries exactly one reply_markup, and the inline buttons
# on status/position/pending messages need theirs; re-sending the
# menu there would clobber the inline keyboards.  Sending a message
# with an inline keyboard (or with no markup) leaves the reply
# keyboard in place, so both surfaces coexist.
MENU_KEYBOARD: dict = {
    "keyboard": [
        [{"text": "📊 Status"}, {"text": "📈 Positions"},
         {"text": "⏳ Pendings"}],
        [{"text": "🎯 Playbooks"}, {"text": "⚙️ Config"},
         {"text": "📊 Trades"}],
        [{"text": "📦 Harvest"}, {"text": "⏸️ Pause",
          "style": "danger"},
         {"text": "▶️ Resume", "style": "success"}],
    ],
    "resize_keyboard": True,
    "one_time_keyboard": False,
    "is_persistent": True,
}

#: Reply-keyboard button text (case-insensitive) -> slash command.
#: Pause / Resume go through the same confirm flow as /pause /resume.
#: Both the plain labels ("Status") and the emoji labels ("📊 Status")
#: resolve — the button text Telegram sends back carries the emoji.
MENU_ALIASES: dict[str, str] = {
    "status": "/status",
    "positions": "/position",
    "pendings": "/pending",
    "playbooks": "/playbooks",
    "config": "/config",
    "trades": "/trades",
    "harvest": "/harvest",
    "pause": "/pause",
    "resume": "/resume",
    "📊 status": "/status",
    "📈 positions": "/position",
    "⏳ pendings": "/pending",
    "🎯 playbooks": "/playbooks",
    "⚙️ config": "/config",
    "📊 trades": "/trades",
    "📦 harvest": "/harvest",
    "⏸️ pause": "/pause",
    "▶️ resume": "/resume",
}

#: Immutable canonical alias table the router actually uses
#: (exec9c): MENU_ALIASES stays importable for readers, but
#: mutating it cannot retarget a menu tap.
_CANONICAL_MENU_ALIASES: tuple = tuple(MENU_ALIASES.items())


def _menu_keyboard() -> dict:
    """Deep copy of the persistent menu (exec9c: the shared
    dict handed out by reference let one caller rewrite
    every later menu)."""
    return {
        "keyboard": [[dict(btn) for btn in row]
                     for row in MENU_KEYBOARD["keyboard"]],
        "resize_keyboard": True,
        "one_time_keyboard": False,
        "is_persistent": True,
    }


#: Callback actions with no argument, and with a token argument.
_MT5_CALLBACK_PLAIN = frozenset({
    "pause", "resume", "trim", "cancel_pending", "refresh",
    "status", "config", "assess_all", "health", "forecast_train"})
_MT5_CALLBACK_TOKEN = frozenset({"confirm", "cancel"})
_MT5_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
#: Minted cmd/page grammar (tg11a): next-button rows mint
#: ``/name`` plus simple args, live pages mint the same with
#: dotted args.  ``//pause``, ``/PAUSE``, ``/pause@OtherBot``,
#: ``/pause;rm`` and ``/status token=x`` parsed as ours and
#: rode into the command path wearing a button's authority.
_MT5_CMD_RE = re.compile(
    r"^/[a-z0-9_]{1,32}(?: [A-Za-z0-9_-]+){0,3}$")
_MT5_PAGE_CMD_RE = re.compile(
    r"^/[a-z0-9_]{1,32}"
    r"(?: [A-Za-z0-9][A-Za-z0-9._+\-]{0,31}){0,2}$")


def parse_mt5_callback(data: str) -> tuple[str, str | None] | None:
    """Parse ``mt5:<action>[:<arg>]``; None when not an MT5 callback.

    Strict shape (tg4b): only the actions this engine mints, plain
    actions carry no argument, confirm/cancel carry a token-shaped
    argument, cmd carries a slash command, page carries
    ``<command>:<page>`` with an ASCII page number.  A forged or
    replayed-with-junk payload is not ours and acts on nothing."""
    # Stored text only (tg9a): a subclass lying in
    # startswith()/split() parsed junk as a confirm tap.
    data = _exact_text(data)
    if data is None or len(data) > 64 \
            or not data.startswith("mt5:"):
        return None
    try:
        if len(data.encode("utf-8")) > 64:
            return None      # Telegram never sends this; not ours
    except UnicodeEncodeError:
        return None          # unsendable text; not ours
    parts = data.split(":", 2)
    if len(parts) < 2 or not parts[1]:
        return None
    action = parts[1]
    arg = parts[2] if len(parts) > 2 else None
    if action in _MT5_CALLBACK_PLAIN:
        return (action, None) if arg is None else None
    if action in _MT5_CALLBACK_TOKEN:
        if arg is None or not _MT5_TOKEN_RE.match(arg):
            return None
        return action, arg
    if action == "cmd":
        if not arg or not _MT5_CMD_RE.match(arg):
            return None
        return action, arg
    if action == "page":
        if not arg:
            return None
        cmd_text, sep, page_s = arg.rpartition(":")
        if not sep or not _MT5_PAGE_CMD_RE.match(cmd_text) \
                or _ascii_digits_value(page_s, 10 ** 6) is None:
            return None
        return action, arg
    return None


def _control(ctx: CommandContext):
    return getattr(ctx, "mt5_control", None)


def _int_arg(args, default: int, lo: int, hi: int) -> int | None:
    """One optional bounded count argument, else None (usage).

    ASCII digits only (int() also accepts ``+5``, ``1_0`` and
    non-ASCII digits), exactly zero or one argument, negative /
    zero / junk refuse instead of silently clamping to a
    different export than the owner typed; a huge count clamps
    to ``hi`` by significant digits, never crashing int()."""
    if not args:
        return default
    if len(args) != 1:
        return None
    value = _ascii_digits_value(args[0], hi)
    if value is None or value < lo:
        return None
    return value


def _stored_dict(value) -> dict:
    """Stored items of a dict as a plain dict, else {}
    (exec9c: a list/str vitals or config read crashed the
    screen on .get; a lying dict subclass claimed states
    its stored content denied)."""
    if not isinstance(value, dict):
        return {}
    return dict(list(dict.items(value))[:128])


def _stored_rows(value) -> list[dict]:
    """Stored dict rows of a list/tuple, else [] (exec9c:
    a string book iterated characters into .get crashes;
    non-dict rows are absent, never rendered as positions)."""
    if isinstance(value, list):
        items = list(list.__iter__(value))
    elif isinstance(value, tuple):
        items = list(tuple.__iter__(value))
    else:
        return []
    return [_stored_dict(row) for row in items[:64]
            if isinstance(row, dict)]


def _feed_truth(ctx: CommandContext) -> dict:
    """The runner's reconciled feed truth (Runtime Truth item 1),
    or {} when no runner / an old runner is attached — the feed
    line then falls back to the raw poll status."""
    ctrl = _control(ctx)
    if ctrl is None:
        return {}
    fn = getattr(ctrl, "feed_truth", None)
    if not callable(fn):
        return {}
    try:
        return _stored_dict(fn())
    except Exception:
        return {}


def _screen_state(ctx: CommandContext) -> tuple[str, str]:
    """The bot-screen state grammar (design absorption #6): ONE
    glyph + word for the engine's standing state, heading the
    screens so /status reads at a glance.  Priority: HALTED >
    PAUSED > MARKET CLOSED > STALE > LIVE.

    Halt truth comes from the runner's account_vitals() — the
    /health seam, guarded exactly as there: old runners lack it,
    and a failed read claims neither halt nor all-clear (it simply
    cannot add the halt state).  Paused is the live config's own
    flag; closed / stale are the reconciled feed truth's own
    words — fmt_feed_line renders the same states, so the header
    and the feed line agree by construction."""
    ctrl = _control(ctx)
    if ctrl is not None:
        vitals_fn = getattr(ctrl, "account_vitals", None)
        if callable(vitals_fn):
            try:
                v = _stored_dict(vitals_fn())
            except Exception:
                v = {}
            if v.get("ok") is True and v.get("halted") is True:
                return "⛔", "HALTED"
        cfg_fn = getattr(ctrl, "get_live_config", None)
        cfg = None
        if callable(cfg_fn):
            try:
                cfg = cfg_fn()
            except Exception:
                cfg = None
        if _stored_dict(cfg).get("paused") is True:
            return "⏸️", "PAUSED"
    tick_state = _feed_truth(ctx).get("tick_state")
    if tick_state == "closed_expected":
        return "🌙", "MARKET CLOSED"
    if tick_state in ("stale", "no_ticks"):
        return "🟡", "STALE"
    if _stored_dict(getattr(ctx, "feed_status", None)) \
            .get("ok") is not True:
        return "🟡", "STALE"
    return "🟢", "LIVE"


def _confirm_result(ctx: CommandContext, action: str, label: str,
                    arg=None) -> CommandResult:
    """Ask for confirmation before a mutating action (never acts here)."""
    ctrl = _control(ctx)
    if ctrl is None:
        return CommandResult(
            text=f"{label} unavailable (no live runner attached)")
    token = ctrl.request_confirm(action, arg)
    return CommandResult(
        text=f"{label} — tap Confirm to act, Cancel to abort.",
        reply_markup=mt5_confirm_keyboard(token))


def _journal_size_text(journal) -> str:
    """Human journal size for failure lines (stat only — no read)."""
    try:
        size = journal.path.stat().st_size
    except Exception:  # noqa: BLE001 — size is best-effort context
        return "unknown size"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} bytes"


def _status_trade_scan(ctx: CommandContext, today: str):
    """One streaming journal pass for /status.

    Returns ``(todays, opens, note)``: today's closed trades, open
    positions, and None — or ([], [], <named failure>) when the read
    fails. A failure names what it was doing and how big the journal
    is; /status shows that line instead of dying with a bare
    ``MemoryError:`` and instead of claiming "flat" when the
    positions are simply unknown.
    """
    if ctx.journal is None:
        return [], [], None
    try:
        from ..execution.reporting import trade_book_scan

        todays, opens, _bad = trade_book_scan(ctx.journal, today)
        return todays, opens, None
    except MemoryError:
        return [], [], (
            "trade journal unreadable: out of memory while scanning "
            "today's trades + open positions "
            f"(journal {getattr(ctx.journal, 'path', '?')}, "
            f"{_journal_size_text(ctx.journal)}) — positions + "
            "today shown as unknown; the engine keeps running")
    except Exception as exc:  # noqa: BLE001 — status must not die
        return [], [], (
            "trade journal read failed while scanning today's "
            "trades + open positions "
            f"({type(exc).__name__}: {exc}; journal "
            f"{getattr(ctx.journal, 'path', '?')}, "
            f"{_journal_size_text(ctx.journal)})")



def _maybe(value) -> float | None:
    """Finite float or None: unknown stays unknown (desk2 lane —
    NaN entry/SL rendered as 0.0 dressed corrupt data as a real
    price).  Booleans are not numbers here.  Stored values
    only (exec9c): float() invoked a hostile __float__ and
    coerced "3700"/True into prices; exact Decimal measures."""
    from decimal import Decimal
    from fractions import Fraction
    if type(value) is Decimal:
        return float(value) if value.is_finite() else None
    try:
        if isinstance(value, float):
            v = float.__float__(value)
        elif isinstance(value, int) \
                and not isinstance(value, bool):
            v = float(int.__int__(value))
        elif isinstance(value, Fraction):
            v = Fraction.__float__(value)
        else:
            return None
    except Exception:  # noqa: BLE001 - hostile conversion
        return None
    return v if math.isfinite(v) else None


def _fin(value, default=0.0) -> float:
    """Finite float or default — status never prints nan/inf."""
    v = _maybe(value)
    return v if v is not None else default


def _fmt_price(value) -> str:
    v = _maybe(value)
    return fmt_code(f"{v:,.1f}") if v is not None else "`unknown`"


def _fmt_num(value) -> str:
    v = _maybe(value)
    return fmt_code(v) if v is not None else "`unknown`"


def _side(direction) -> str:
    d = _maybe(direction)
    if d is None or d == 0:
        return "FLAT? ⚪"
    return "LONG 🟢" if d > 0 else "SHORT 🔴"


def _r_now(ctx, direction, entry, stop) -> str:
    last = _maybe(getattr(ctx, "last_price", None))
    d = _maybe(direction)
    if last is None or d is None or entry is None or stop is None:
        return "?"
    risk = abs(entry - stop)
    if risk <= 0:
        return "?"
    return fmt_r(d * (last - entry) / risk)


def _position_lines(ctx: CommandContext,
                    opens: list | None = None) -> list[str]:
    """Open positions with layers (live terminal truth wins).

    ``opens`` is the pre-scanned open list from _status_trade_scan
    (/status passes its one scan in); None loads the journal here,
    as before.  A failed live read is unknown, never flat; a
    foreign position is tagged foreign, manual-adopted only when
    adoption actually happened (desk2 lane)."""
    live = _stored_rows(getattr(ctx, "live_positions", None))
    lines: list[str] = []
    if live:
        for p in live:
            entry = _maybe(p.get("entry_price")
                           if p.get("entry_price") is not None
                           else p.get("entry"))
            stop = _maybe(p.get("sl") if p.get("sl") is not None
                          else p.get("stop"))
            _tag = ""
            if p.get("manual_adopted"):
                _tag = " 🖐 manual-adopted"
            elif p.get("foreign"):
                _tag = " 🌐 foreign (not engine-managed)"
            _sym = f" {p['symbol']}" if p.get("symbol") else ""
            lines.append(
                f"#{p.get('ticket', '?')} "
                f"{p.get('playbook') or '?'}{_sym} "
                f"{_side(p.get('direction'))} "
                f"@ {_fmt_price(entry)} sl {_fmt_price(stop)} "
                f"now ≈{_r_now(ctx, p.get('direction'), entry, stop)}"
                f"{_tag}")
            layers = _stored_rows(p.get("layers"))
            if len(layers) > 1:
                legs = " + ".join(
                    f"{ly.get('playbook', '?')} @ "
                    f"{_fmt_price(ly.get('entry'))} "
                    f"({_fmt_num(ly.get('volume'))} lots)"
                    for ly in layers)
                lines.append(f"   🧱 layers ({len(layers)}): {legs}")
        return lines
    err = getattr(ctx, "live_positions_error", None)
    if err:
        return [(f"⚠️ open positions unknown — live read failed: "
                 f"{err}. The terminal could not be asked.")]
    from ..execution.reporting import open_positions
    journal_opens = _stored_rows(opens) if opens is not None else (
        _stored_rows(open_positions(ctx.journal))
        if ctx.journal else [])
    if not journal_opens:
        # Designed empty state (design absorption #6): what this
        # screen holds, and what puts something here — never a
        # bare "(none)".
        return ["➖ flat — no open positions.  A position appears "
                "here the moment a playbook setup fires and is "
                "filled; resting orders live under ⏳ Pending "
                "Orders."]
    for o in journal_opens:
        entry = _maybe(o.get("entry"))
        stop = _maybe(o.get("stop"))
        lines.append(
            f"#{o.get('ticket', '?')} {o.get('playbook', '?')} "
            f"{_side(o.get('direction'))} @ {_fmt_price(entry)} "
            f"sl {_fmt_price(stop)} "
            f"now ≈{_r_now(ctx, o.get('direction'), entry, stop)}")
    return lines


def _pending_lines(ctx: CommandContext) -> list[str]:
    """Resting LIMIT / STOP orders the engine is responsible for."""
    pendings = _stored_rows(getattr(ctx, "pending_orders", None))
    if not pendings:
        # Designed empty state (design absorption #6).
        return ["➖ nothing resting — no pending orders.  A "
                "limit/stop order appears here when a playbook "
                "arms an entry away from price, carrying its "
                "validity conviction."]
    lines = []
    for p in pendings:
        lines.append(f"#{p.get('ticket', '?')} "
                     f"{str(p.get('kind') or '?').upper()} "
                     f"{p.get('playbook', '?')} "
                     f"{_side(p.get('direction'))} "
                     f"@ {_fmt_price(p.get('level'))} "
                     f"({_fmt_num(p.get('volume'))} lots) "
                     f"SL {_fmt_price(p.get('sl'))} "
                     f"validity conviction "
                     f"{_fmt_num(p.get('conviction'))}"
                     + (f" · weakest: {p['weakest_evidence']}"
                        if p.get('weakest_evidence') else "")
                     + (f" · resting {p['age_bars']} "
                        f"{p.get('entry_clock', 'H1')} bars "
                        "(evidence only)"
                        if p.get('age_bars') is not None else ""))
    return lines


def _config_text(ctx: CommandContext) -> str:
    """The safe live config only — never tokens, paths, credentials,
    or live-trading permission."""
    ctrl = _control(ctx)
    if ctrl is None:
        return ("live config unavailable (no live runner attached).\n"
                "Safe keys: max_layers, manipulation_filter, "
                "monthly_target, "
                "playbook.<name>.")
    try:
        cfg = _stored_dict(ctrl.get_live_config())
    except Exception:  # noqa: BLE001 - unreadable config
        cfg = {}
    _k = _maybe(cfg.get('risk_pct'))
    _mt = _maybe(cfg.get('monthly_target'))
    _mt_s = (f"{_mt:,.2f}" if _mt is not None
             else "off (no target line)")
    lines = [fmt_section("⚙️", "MT5 LIVE CONFIG (safe keys only):"), "",
             f"`sizing` = "
             f"{fmt_code('dynamic: lots = max(broker min, floor((k x equity x C x S) / (stop_ticks x tick_value))); k = ' + (str(_k) if _k is not None else '?') + ' (proposed coefficient, not a gate); C = 1.0 (confidence definition pending)')} ",
             f"`max_layers` = {fmt_code(cfg.get('max_layers'))}",
             f"`manipulation_filter` = "
             f"{fmt_code('on' if cfg.get('manipulation_filter') is True else 'off')}",
             "`pending_validity` = "
             f"{fmt_code('conviction re-judged every bar — no bar expiry')}",
             f"`monthly_target` = {fmt_code(_mt_s)} "
             f"(display-only: desk / recap progress line)",
             f"`paused` = {fmt_code('yes' if cfg.get('paused') is True else 'no')}",
             "", fmt_section("🎯", "Playbooks:")]
    for name, enabled in _stored_dict(
            cfg.get("playbooks")).items():
        if not isinstance(name, str):
            continue
        on = enabled is True
        mark = "✅" if on else "⏸️"
        lines.append(f"  {mark} {name}: {'on' if on else 'off'}")
    lines += ["", "Change with `/set <key> <value>` (confirm required).",
              "Pause is not a `/set` key — use ⏸️ Pause / ▶️ Resume."]
    return "\n".join(lines)


# ------------------------------------------------------------------ commands

@mt5_command("/start", "show the persistent bottom menu")
def _mt5_start(ctx: CommandContext, args: list[str]) -> CommandResult:
    return CommandResult(
        text=("🤖 GoldenSwing MT5 engine — use the menu below, or /help "
              "for the full command list.  Status / position / pending "
              "messages carry their own action buttons."),
        reply_markup=_menu_keyboard())


@mt5_command("/menu", "re-show the persistent bottom menu")
def _mt5_menu(ctx: CommandContext, args: list[str]) -> CommandResult:
    return CommandResult(
        text=("📋 MT5 menu — 📊 Status / 📈 Positions / ⏳ Pendings / "
              "🎯 Playbooks / ⚙️ Config / 📊 Trades / 📦 Harvest / "
              "⏸️ Pause / ▶️ Resume."),
        reply_markup=_menu_keyboard())


@mt5_command("/playbooks", "per-playbook state: executing, on/off, signal counts")
def _mt5_playbooks(ctx: CommandContext, args: list[str]) -> CommandResult:
    ctrl = _control(ctx)
    enabled: dict[str, bool] = {}
    counts: dict[str, int] = {}
    if ctrl is not None:
        try:
            enabled = _stored_dict(_stored_dict(
                ctrl.get_live_config()).get("playbooks"))
            counts = _stored_dict(_stored_dict(
                ctrl.blocked_stats()).get("signal_counts"))
        except Exception:  # noqa: BLE001 - unreadable control
            enabled, counts = {}, {}
    lines = [fmt_section("🎯", "MT5 PLAYBOOKS"),
             f"all {len(EXECUTE_PLAYBOOK_NAMES)} playbooks are live "
             "and executing — there is "
             "no shadow tier (owner order 2026-12-10)", ""]
    for name in EXECUTE_PLAYBOOK_NAMES:
        on = enabled.get(name, True) is True
        mark = "✅" if on else "⏸️"
        lines.append(f"  {mark} {name}: executing, "
                     f"{'on' if on else 'off'}, "
                     f"signals {counts.get(name, 0)}")
    lines += ["", "Toggle with `/set playbook.<name> on/off` "
                  "(confirm required)."]
    return CommandResult(text="\n".join(lines),
                         reply_markup=mt5_control_with_next("/status", "/config", "/set"))


@mt5_command("/help", "list the MT5 engine commands")
def _mt5_help(ctx: CommandContext, args: list[str]) -> CommandResult:
    lines = [fmt_section("📋", "MT5 engine commands"),
             "This engine's own journal/state:", ""]
    for name in sorted(MT5_COMMANDS):
        desc, _ = MT5_COMMANDS[name]
        lines.append(f"`{name}` — {desc}")
    return CommandResult(text="\n".join(lines),
                         reply_markup=fmt_next_keyboard("/status", "/playbooks", "/health"))


def _bold_setup_verdict(text: str) -> str:
    """Bold the setup verdict word on the first line — the status
    screen's own format.  The runner's setup_line contract stays
    plain (its tests read "ARMED SHORT" as a substring), so the
    bolding happens here, at display time, not in the runner."""
    first, sep, rest = text.partition("\n")
    first = first.replace("setup: ARMED", "setup: **ARMED**", 1)
    first = first.replace("setup: none", "setup: **none**", 1)
    return first + (sep + rest if sep else "")


@mt5_command("/status", "MT5 engine health: positions+layers, pendings, blocked-leg stats, today's P&L")
def _mt5_status(ctx: CommandContext, args: list[str]) -> CommandResult:
    # Condensed hub by default (owner order 2026-12-07): the six
    # sections the owner reads — Feed, Engine, Open Positions,
    # Today, Live Setup, Health.  `/status details` builds the
    # rest behind one Details view.  The hub build never calls a
    # detail-only runner method, so a tap never pays for sections
    # it does not show; section taps reuse the built pages (see
    # the runner's live-page cache) instead of re-running this.
    details = bool(args) and str(args[0]).lower() == "details"
    fs = ctx.feed_status or {}
    ctrl = _control(ctx)
    cfg = ctrl.get_live_config() if ctrl is not None else None

    _glyph, _word = _screen_state(ctx)
    if details:
        lines = [fmt_section("📑", "MT5 STATUS DETAILS")
                 + f" — {_glyph} {_word}", ""]
    else:
        lines = [fmt_section("📊", "MT5 ENGINE STATUS")
                 + f" — {_glyph} {_word}", ""]
    # Verdict line on top (clarity pass, owner 2026-12-11): the
    # hub says plainly what happened this run before any
    # section.  Guarded — old runners lack funnel_totals.
    if not details and ctrl is not None:
        _ftot = getattr(ctrl, "funnel_totals", None)
        if callable(_ftot):
            try:
                _t = _ftot() or {}
            except Exception:  # noqa: BLE001 — guarded surface
                _t = {}
            if _t:
                _c = int(_t.get("candidates") or 0)
                _o = int(_t.get("ordered") or 0)
                _r = int(_t.get("refused") or 0)
                _i = int(_t.get("ineligible") or 0)
                _u = int(_t.get("unresolved") or 0)
                if _o > 0:
                    lines.append(
                        f"Verdict: {_o} trade(s) placed — "
                        f"{_c} candidates, {_r} refused, "
                        f"{_i} ineligible, {_u} unresolved")
                elif _c > 0:
                    lines.append(
                        f"Verdict: nothing traded — {_c} "
                        f"candidates, 0 ordered, {_r} refused, "
                        f"{_i} ineligible, {_u} unresolved")
                else:
                    lines.append(
                        "Verdict: nothing traded — no candidates "
                        "this run")
                lines.append("")
    if not details:
        # Feed — reconciled with the Health section below from ONE
        # source (Runtime Truth item 1): the runner's feed_truth()
        # carries market state + tick state, so this line can no
        # longer claim a bare OK while Health reports a stale-tick
        # breach on a closed market.  Guarded — old runners lack it.
        lines.append(fmt_section("📡", "Feed"))
        _truth = _feed_truth(ctx)
        lines.append(fmt_feed_line(
            fs, ctx.last_bar_time, ctx.last_price,
            market_open=_truth.get("market_open"),
            tick_state=_truth.get("tick_state"),
            tick_age_s=_truth.get("tick_age_s")))
        if ctrl is not None:
            # Per-TF feed as a table (clarity pass, owner
            # 2026-12-11): timeframe | last bar | bars |
            # freshness — the same numbers as the old per-TF
            # lines, in a form that scans.  Guarded — old
            # runners lack feed_table; they fall back to the
            # old stack/freshness lines.
            feed_table = getattr(ctrl, "feed_table", None)
            if callable(feed_table):
                lines.append(feed_table())
            else:
                stack_line = getattr(ctrl, "stack_line", None)
                if callable(stack_line):
                    lines.append(stack_line())
                freshness_line = getattr(ctrl, "freshness_line", None)
                if callable(freshness_line):
                    lines.append(freshness_line())
        lines.append("")
        # Engine state — the state word carries weight.
        lines.append(fmt_section("⚙️", "Engine"))
        if cfg is not None and cfg.get("paused"):
            lines.append("⏸️ engine: **PAUSED** — new signals blocked, "
                         "tick management (breakeven / trail / partial) "
                         "continues")
        else:
            lines.append("🟢 engine: **RUNNING**")
        # Command latency (audit P6): one compact line on the hub
        # — the measurement is operator-visible on the default
        # view, one tap on Engine shows it; the full per-command
        # table lives in `/status details`. Guarded — old runners
        # lack it.
        # Startup-gate verdict: a blocked gate is the answer to
        # "why no trades" before any playbook is reached — it rides
        # the hub directly under the engine state. Guarded — old
        # runners lack it.
        if ctrl is not None:
            gate_line = getattr(ctrl, "startup_gate_line", None)
            if callable(gate_line):
                lines.append(gate_line())
        if ctrl is not None:
            latency_line = getattr(
                ctrl, "command_latency_oneliner", None)
            if callable(latency_line):
                lines.append(latency_line())
        lines.append("")
        # One streaming journal pass for the whole trade section:
        # today's closed trades + open positions. The old code loaded
        # the entire journal three times here (positions, trades,
        # opens) and died with a bare MemoryError on the 2GB box once
        # the journal grew; the scan keeps one record at a time.
        today = _today_utc()
        todays, opens, scan_note = _status_trade_scan(ctx, today)
        # Live positions from the terminal (MT5 = source of truth) win
        # over journal opens: they include restart-adopted positions that
        # have no signal record.  Journal opens are the fallback.
        # Pending orders ride in this section now (no separate
        # header — a second header would split the section):
        # resting orders are what "open positions" means until one
        # fills.
        lines.append(fmt_section("📈", "Open Positions"))
        note_shown = False
        if scan_note is not None and not getattr(ctx, "live_positions", None) \
                and not getattr(ctx, "live_positions_error", None):
            lines.append(scan_note)
            note_shown = True
        else:
            lines += _position_lines(ctx, opens=opens)
        lines.append("")
        lines += _pending_lines(ctx)
        lines.append("")
        lines.append(fmt_section("📅", "Today (trading day)"))
        if scan_note is not None:
            if not note_shown:
                lines.append(scan_note)
            lines.append("today (trading day): unknown — trade journal unreadable")
        else:
            from .clarity import kv_lines
            day_r = sum(_fin(t.get("r_net")) for t in todays)
            _known = [_fin(t.get("pnl_money"), float("nan"))
                      for t in todays]
            _known = [v for v in _known if math.isfinite(v)]
            day_pnl = sum(_known)
            day_pnl_unknown = len(todays) - len(_known)
            pairs = [("closed trades", str(len(todays))),
                     ("day result",
                      f"{fmt_r(day_r)} "
                      f"({fmt_pnl(day_pnl, day_pnl_unknown)})")]
            if opens:
                last_open = max(opens, key=lambda r: r.get("ts") or "")
                pairs.append(("last signal",
                              (f"{last_open.get('playbook', '?')} "
                               f"{last_open.get('ts', '?')}")))
            else:
                pairs.append(("last signal", "none journaled yet"))
            lines.extend(kv_lines(pairs))
        lines.append("")
        # Live setup: armed / not-armed + why.  Guarded — old runners
        # lack it.  This is the answer to "why no trades" when no
        # playbook has been reached yet (blocked legs stay empty
        # until a trigger fires, so they cannot answer it alone).
        # Its first line is the hub's why-no-trades line.
        if ctrl is not None:
            setup_line = getattr(ctrl, "setup_line", None)
            if callable(setup_line):
                lines.append(fmt_section("🎯", "Live Setup"))
                lines.append(_bold_setup_verdict(setup_line()))
                lines.append("")
        # Standing reader state: per-TF bias + majority, the same
        # read candidates are measured against.  Guarded — old
        # runners lack it.
        if ctrl is not None:
            reader_line = getattr(ctrl, "reader_line", None)
            if callable(reader_line):
                lines.append(fmt_section("🧭", "Reader"))
                lines.append(reader_line())
                lines.append("")
        # Standing MACD-engine dashboard (owner-shared 2026-12-12):
        # momentum / regime / H1+M15 EMA200 bias / trade state.
        # Guarded — old runners lack it.
        if ctrl is not None:
            macd_line = getattr(ctrl, "macd_line", None)
            if callable(macd_line):
                lines.append(fmt_section("⚡", "MACD Engine"))
                lines.append(macd_line())
                lines.append("")
        # Execution health: tick freshness / order latency /
        # slippage.  Guarded — old runners lack it.
        if ctrl is not None:
            health = getattr(ctrl, "health_line", None)
            if callable(health):
                lines.append(fmt_section("❤️", "Health"))
                lines.append(health())
                lines.append("")
        # The status screen IS the hub: it never carries a Back row
        # to itself (back=False) — a « Back to Status » button on
        # the status page is a button to the page you're already on.
        # Details rides as one button instead: the rest of the
        # screen is one tap away.
        markup = mt5_control_with_next(
            "/playbooks", "/health", "/trades", back=False)
        markup["inline_keyboard"].append(
            [{"text": "📑 Details",
              "callback_data": "mt5:cmd:/status details"}])
        return CommandResult(text="\n".join(lines), reply_markup=markup)
    # -- Details view: everything the hub condensed away.  Built
    # only when asked for (`/status details`), so the hub never
    # pays for it.
    # Command-poll + live-evaluation heartbeat (lane-gs-pollfix).
    # Guarded — old runners lack them.  This is the answer to
    # "are my commands reaching the engine" and "why no signals"
    # when the loop itself is alive: a dead poller used to read
    # as "no new commands", and a paused evaluation used to read
    # as "no setups".
    if ctrl is not None:
        poll_line = getattr(ctrl, "poll_line", None)
        if callable(poll_line):
            lines.append(fmt_section("📬", "Command Poll"))
            lines.append(poll_line())
            lines.append("")
        eval_line = getattr(ctrl, "eval_line", None)
        if callable(eval_line):
            lines.append(fmt_section("💓", "Live Evaluation"))
            lines.append(eval_line())
            lines.append("")
    # Edge boundary (sweep vs breakout) + persisted hysteresis
    # clock + regime pause + pending-audit summary.  Guarded —
    # old runners lack it.  Never hidden: a corrupt state /
    # pause shows here, not behind a healthy-looking setup.
    if ctrl is not None:
        boundary_line = getattr(ctrl, "boundary_line", None)
        if callable(boundary_line):
            lines.append(fmt_section("🧱", "Boundary"))
            lines.append(boundary_line())
            lines.append("")
    # Multi-day structural zones (top MAJOR).  Guarded — old
    # runners lack it.
    if ctrl is not None:
        zones_line = getattr(ctrl, "zones_line", None)
        if callable(zones_line):
            lines.append(fmt_section("🏛️", "Structural Zones"))
            lines.append(zones_line())
            lines.append("")
    # Narrative trade desk (live.status): regime/state machine,
    # entry vs opposing zone, TP ladder, management next action —
    # the actively managed trade as one desk. Only when a narrative
    # trade is live; flat omits the section entirely. Guarded —
    # old runners lack it.
    if ctrl is not None:
        trade_desk = getattr(ctrl, "trade_desk_line", None)
        if callable(trade_desk):
            try:
                desk = trade_desk()
            except Exception:  # noqa: BLE001 — guarded surface
                desk = None
            if desk:
                lines.append(fmt_section("🖥️", "Trade Desk"))
                lines.append(desk)
                lines.append("")
    # P3 day line: the trading day as an object (day type, ADR
    # consumption, IB state, posture, session, NY checkpoint).
    # Guarded — old runners lack it.
    if ctrl is not None:
        day_line = getattr(ctrl, "day_line", None)
        if callable(day_line):
            lines.append(fmt_section("🗓️", "Day"))
            lines.append(day_line())
            lines.append("")
    # Standing market read (owner request 2026-10-26): the analysis
    # message — trend + key zones + scenarios — rendered from the
    # zone book + D1 structure state, in the same message as the
    # status.  Guarded — old runners lack it.
    if ctrl is not None:
        market_read = getattr(ctrl, "market_read_line", None)
        if callable(market_read):
            lines.append(fmt_section("🔭", "Market Read"))
            lines.append(market_read())
            lines.append("")
    # MarketSituation whole-market read (SPEC §9, Pass 1 demo
    # proof: "/status shows the whole-market read (per-TF
    # states + relationships)"): the situation snapshot's
    # measured per-TF states, TF-pair relationships and §3.3
    # blocks — beside the standing Market Read above, which is
    # the older zone-book read and stays.  Guarded — old
    # runners lack it.
    if ctrl is not None:
        situation = getattr(ctrl, "situation_line", None)
        if callable(situation):
            lines.append(fmt_section("🗺️", "Market Situation"))
            lines.append(situation())
            lines.append("")
    if ctrl is not None:
        # MacroTrend alignment (D1/W1/MN1): sizing + Golden Swing
        # confirmation state.  Guarded — old runners lack it.
        alignment = getattr(ctrl, "alignment_line", None)
        if callable(alignment):
            lines.append(fmt_section("🌍", "Macro Alignment"))
            lines.append(alignment())
            lines.append("")
        # DXY correlation: confluence context, never a gate.
        # Guarded — old runners lack it.
        dxy = getattr(ctrl, "dxy_line", None)
        if callable(dxy):
            lines.append(fmt_section("💵", "DXY"))
            lines.append(dxy())
            lines.append("")
    # Forecast subsystem (owner rulings §3): real runtime values from
    # the runner's forecast_line — readiness, version, training time,
    # coverage, validation, last evaluation, errors, alert state.
    # Guarded — old runners lack it.
    if ctrl is not None:
        forecast = getattr(ctrl, "forecast_line", None)
        if callable(forecast):
            lines.append(fmt_section("🔮", "Forecast"))
            lines.append(forecast())
            lines.append("")
    # Unregistered measured families: standing evidence reads
    # (owner-method, sweep-reclaim, sequence/MM); registration
    # is the owner's call.  Details, not hub — hub stays lean.
    if ctrl is not None:
        unreg = getattr(ctrl, "unregistered_lines", None)
        if callable(unreg):
            lines.append(fmt_section("🧪", "Unregistered "
                                     "(measured, not live)"))
            lines.extend(unreg())
            lines.append("")
    # Unified self-audit (completion-05): the five-category
    # audit's standing findings — missed opportunities, wrong
    # judgments, weak setups, premature exits, execution
    # failures — from the runner's self_audit_line.  Guarded —
    # old runners lack it.
    if ctrl is not None:
        self_audit = getattr(ctrl, "self_audit_line", None)
        if callable(self_audit):
            lines.append(fmt_section("🩺", "Self-Audit"))
            lines.append(self_audit())
            lines.append("")
    # Pass 9 self-evaluation: the whole-book comparison
    # table (every family + the governing routes on the one
    # shared instrument), beside it.  Guarded — old runners
    # lack it.
    if ctrl is not None:
        book_evaluation = getattr(ctrl,
                                  "book_evaluation_line",
                                  None)
        if callable(book_evaluation):
            lines.append(fmt_section("📊", "Book Evaluation"))
            lines.append(book_evaluation())
            lines.append("")
    # Pass 9 coverage: the standing account of covered
    # configurations and open coverage gaps with their
    # classifications — from the runner's
    # coverage_report_line.  Guarded — old runners lack it.
    if ctrl is not None:
        coverage_report = getattr(ctrl,
                                  "coverage_report_line",
                                  None)
        if callable(coverage_report):
            lines.append(fmt_section("🧭", "Coverage"))
            lines.append(coverage_report())
            lines.append("")
    # Coverage depth: session presence (is the engine evaluating
    # in Asia / London / overlap / New York / off-hours), which
    # playbooks never fire or fire and never order, and how
    # concentrated the takes are — from the runner's
    # coverage_depth_line.  Guarded — old runners lack it.
    if ctrl is not None:
        coverage_depth = getattr(ctrl,
                                 "coverage_depth_line",
                                 None)
        if callable(coverage_depth):
            lines.append(fmt_section("🌍", "Session Coverage"))
            lines.append(coverage_depth())
            lines.append("")
    # Audit P2 lifecycle: every route's full lifecycle counts
    # (evaluated through fully graded, with reason codes and
    # the live/analytical split) — from the runner's
    # lifecycle_report_line.  Guarded — old runners lack it.
    if ctrl is not None:
        lifecycle_report = getattr(ctrl,
                                   "lifecycle_report_line",
                                   None)
        if callable(lifecycle_report):
            lines.append(fmt_section("🔁", "Lifecycle"))
            lines.append(lifecycle_report())
            lines.append("")
    # Pass 9 book-vs-S1 grading: thesis survival per family
    # and per situation cell — from the runner's
    # book_grading_line.  Guarded — old runners lack it.
    if ctrl is not None:
        book_grading = getattr(ctrl,
                               "book_grading_line",
                               None)
        if callable(book_grading):
            lines.append(fmt_section("📜", "Book Grading"))
            lines.append(book_grading())
            lines.append("")
    # Judgment authority (Pass 5): every route's effective
    # state + its source (declared / config / verdict /
    # demoted) and the two binding routes' standing verdicts
    # — from the runner's judgment_authority_line, which
    # renders the same route table the per-cycle
    # judgment_authority journal record carries.  Guarded —
    # old runners lack it.
    if ctrl is not None:
        judgment_authority = getattr(
            ctrl, "judgment_authority_line", None)
        if callable(judgment_authority):
            lines.append(fmt_section("⚖️", "Judgment Authority"))
            lines.append(judgment_authority())
            lines.append("")
    # Command latency (audit P6): per-command receive → reply
    # latency this run + the registered commands with no
    # measurement yet. Guarded — old runners lack it.
    if ctrl is not None:
        command_latency = getattr(ctrl, "command_latency_line", None)
        if callable(command_latency):
            lines.append(fmt_section("⏱️", "Command latency"))
            lines.append(command_latency())
            lines.append("")
    if cfg is not None:
        lines.append(fmt_section("🔧", "Config"))
        lines.append(
            f"config: `sizing=`"
            f"{fmt_code('dynamic k=' + str(cfg.get('risk_pct')) + ' x equity x C x S, floored at broker min; C=1.0 pending' if cfg.get('risk_pct') is not None else 'dynamic')} "
            f"`max_layers=`{fmt_code(cfg.get('max_layers'))} "
            f"`manipulation_filter=`"
            f"{fmt_code('on' if cfg.get('manipulation_filter') else 'off')} "
            "`pending_validity=`"
            f"{fmt_code('conviction re-judged every bar')}")
        lines.append("")
    # Why no trades: blocked-leg stats + per-playbook signal counts.
    # Clarity pass (owner 2026-12-11): verdict first in plain
    # words, then a small table of blocked legs, then the last
    # blocked setup with its reason explained — a bare
    # "other: 1" and a 200-char jargon string do not say why.
    if ctrl is not None:
        stats = ctrl.blocked_stats()
        lines.append(fmt_section("🚫", "why no trades — blocked legs:"))
        legs = dict(stats.get("legs") or {})
        if stats.get("manipulation_blocked"):
            legs["manipulation_filter"] = \
                legs.get("manipulation_filter", 0) \
                + stats["manipulation_blocked"]
        total = stats.get("total") or 0
        if not legs:
            lines.append(f"  {fmt_none()} (nothing blocked yet — "
                         f"see Live Setup above for why no trigger "
                         f"has fired)")
        else:
            from .clarity import leg_plain, mono_table
            top = sorted(legs.items(), key=lambda kv: -kv[1])
            top_leg = top[0][0]
            lines.append(
                f"Verdict: {total} setup(s) blocked — no trade "
                f"was placed, most by {leg_plain(top_leg)}.")
            lines.append("")
            lines.extend(mono_table(
                ["blocked by", "count"],
                [[leg_plain(leg), str(n)] for leg, n in top],
                align=["l", "r"]))
            detail = stats.get("last_detail") or {}
            last_reason = detail.get("reason") \
                or stats.get("last") or ""
            last_pb = detail.get("playbook")
            last_leg = detail.get("leg")
            if last_reason:
                lines.append("")
                lines.append(
                    "Last blocked"
                    + (f" — {last_pb}" if last_pb else "") + ":")
                if last_leg == "judgment_core":
                    lines.append(
                        "  the judgment core refused to decide — "
                        "it abstained. Its word is final at the "
                        "order point: under active authority the "
                        "core's verdict governs, so this attempt "
                        "is dead and no order was placed. The "
                        "setup can re-arm on a later bar, but "
                        "this attempt will not trade.")
                else:
                    lines.append(
                        f"  blocked by {leg_plain(last_leg)}.")
                lines.append(f"  reason: {last_reason}")
                lines.append(
                    "  (no direction = the timeframe was read and "
                    "is flat — its bars are there, they just point "
                    "nowhere. missing = no data at all for that "
                    "timeframe.)")
        # Missed opportunities (P2, owner order 2026-12-11):
        # what the engine passed on, why, and what it cost —
        # from blocked_stats()["missed"].  Silent when there
        # is nothing to show yet.
        _missed = stats.get("missed") or {}
        if _missed.get("total"):
            from .clarity import mono_table
            lines.append("")
            lines.append(fmt_section(
                "🎯", "missed opportunities — what was passed on:"))
            _av = _missed.get("avoidable") or 0
            _cr = _missed.get("correct_refusal") or 0
            _un = _missed.get("unavoidable") or 0
            _pend = _missed.get("pending") or 0
            _cost = _missed.get("avoidable_cost_r") or 0.0
            lines.append(
                f"Verdict: {_missed['total']} missed — "
                f"{_av} avoidable, {_cr} correct refusals, "
                f"{_un} unavoidable, {_pend} still open. "
                f"Avoidable misses cost {_cost:+.2f}R net.")
            _rows = []
            for _m in (_missed.get("recent") or [])[:5]:
                _cf = _m.get("counterfactual") or {}
                _r = _cf.get("realized_r")
                _rows.append([
                    str(_m.get("playbook") or "?"),
                    ("LONG" if (_m.get("direction") or 0) > 0
                     else "SHORT"),
                    f"{float(_m.get('entry') or 0.0):.2f}",
                    str(_m.get("reason_code") or "?"),
                    str(_cf.get("outcome") or "open"),
                    f"{_r:+.2f}R" if _r is not None else "—",
                    str(_m.get("avoidability") or "pending"),
                ])
            if _rows:
                lines.append("")
                lines.extend(mono_table(
                    ["playbook", "dir", "entry", "why",
                     "did it win?", "R", "avoidable?"],
                    _rows, align=["l", "l", "r", "l", "l", "r",
                                  "l"]))
        # Runtime Truth item 2: when the order path blocked
        # nothing but the funnel shows candidates ending earlier,
        # SAY SO here — the EC2 status showed "31/31 + 10/10
        # ineligible" in one section and "(nothing blocked)" in
        # this one, with no bridge between them.
        if not legs:
            _ftot = getattr(ctrl, "funnel_totals", None)
            if callable(_ftot):
                try:
                    _t = _ftot() or {}
                except Exception:
                    _t = {}
                if (_t.get("ineligible") or _t.get("refused")
                        or _t.get("shelf")):
                    lines.append(
                        f"  ➖ order path blocked nothing — "
                        f"candidates ended earlier: "
                        f"{_t.get('ineligible', 0)} ineligible · "
                        f"{_t.get('refused', 0)} risk-refused · "
                        f"{_t.get('shelf', 0)} on the shelf "
                        "(registered, awaiting a trigger) "
                        f"(reason codes in Decision Funnel below)")
        counts = stats.get("signal_counts") or {}
        lines.append("")
        lines.append(fmt_section("🎯", "Per-Playbook Signals"))
        lines.append("per-playbook signals (passed gate+score):")
        if not counts:
            lines.append(f"  {fmt_none()} yet")
        for name in sorted(counts):
            lines.append(f"  🎯 `{name}`: {counts[name]}")
    # FUNNEL (§1): the decision funnel — which playbooks were
    # EVALUATED (per clock), where candidates disappeared, and the
    # armed plan's last disposition.  This is the section that
    # answers "why no trades" at the correct stage instead of by
    # guesswork (directive §3 exit criterion).  Guarded — old
    # runners lack it.
    if ctrl is not None:
        funnel = getattr(ctrl, "funnel_line", None)
        if callable(funnel):
            lines.append("")
            lines.append(fmt_section("🧭", "Decision Funnel"))
            lines.append(funnel())
    markup = mt5_control_with_next(
        "/playbooks", "/health", "/trades", back=False)
    markup["inline_keyboard"].append(
        [{"text": "« Back to Status",
          "callback_data": "mt5:cmd:/status"}])
    return CommandResult(text="\n".join(lines), reply_markup=markup)


@mt5_command("/marketread", "standing market read: trend + key zones + scenarios (same read as the /status section, on its own)")
def _mt5_marketread(ctx: CommandContext, args: list[str]) -> CommandResult:
    """Standalone Market Read (owner refinement, 2026-10-26): the
    read does not have to ride inside /status — this command
    returns it on its own, rendered from the same zone book + D1
    structure state, under the same honesty contract (missing
    inputs render as explicit not-produced lines)."""
    ctrl = _control(ctx)
    read = getattr(ctrl, "market_read_line", None) if ctrl is not None else None
    if not callable(read):
        return CommandResult(
            text="Market Read needs the live MT5 engine — "
                 "no runner attached to this chat.")
    lines = [fmt_section("🔭", "Market Read"), "", read()]
    return CommandResult(text="\n".join(lines),
                         reply_markup=mt5_control_with_next("/status", "/assess", "/playbooks"))


@mt5_command("/assess", "the engine's latest market assessment: /assess [playbook|all]")
def _mt5_assess(ctx: CommandContext, args: list[str]) -> CommandResult:
    """Visible market reading (owner milestone, 2026-10-23):
    render the LATEST funnel assessment per playbook from THIS
    engine's journal — structure read, itemized evidence,
    competing scenarios, verdict + plain-language reason, with
    absent capabilities marked, never invented.  ``/assess``
    shows the newest assessment plus a per-playbook verdict
    index; ``/assess <playbook>`` one playbook in full;
    ``/assess all`` the whole roster (a document when the text
    would exceed a Telegram message, the /recap pattern)."""
    if len(args) > 1:
        return CommandResult(text="usage: /assess [playbook|all]")
    from .assessment_render import (is_judgment_record,
                                    latest_evaluations,
                                    record_provenance,
                                    render_assessment)
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    # The latest evaluation per playbook — the index holds it
    # (O(playbooks)); a journal without an index pays the full
    # load, as before.
    journal = ctx.journal
    refresh = getattr(journal, "refresh_index", None)
    if callable(refresh):
        try:
            refresh()
        except Exception:  # noqa: BLE001, S110 - refresh is
            # best-effort; a stale index still answers, the tail
            # below is the fallback
            pass
    if getattr(journal, "index_ready", False):
        latest = journal.index_latest_evaluations()
    else:
        # Index not ready: the tail, never the full scan — the
        # latest evaluations live near the end, and records() on
        # the live ~2GB journal is the OOM kill (OOM +
        # RDP-survival fix, 2026-12-10).
        from goldenswing.alerts.commands import _tail_records

        try:
            records = _tail_records(journal)
        except Exception as exc:
            return CommandResult(
                text=f"journal read failed: {type(exc).__name__}: {exc}")
        latest = latest_evaluations(records)
    if not latest:
        return CommandResult(
            text="no playbook evaluations journaled yet — the "
                 "engine has not assessed anything on this "
                 "journal.")
    ctrl = _control(ctx)
    symbol = getattr(getattr(ctrl, "cfg", None), "symbol", None)

    def _text_of(rec: dict) -> str:
        return rec.get("assessment_text") or render_assessment(
            rec, symbol=symbol)

    def _index_line(name: str, rec: dict) -> str:
        a = rec.get("assessment") or {}
        verdict = str(a.get("verdict") or "?").upper()
        mark = " (JUDGMENT)" if is_judgment_record(rec) else ""
        line = (f"  {name}: {verdict}{mark} · "
                f"bar {rec.get('last_bar_ts') or '?'}")
        # Runtime Truth item 3: the index carries the freshness
        # facts too — a record whose bar is an old touch must read
        # as history on the index itself, not as the playbook's
        # current read (the qm_d1 2025-07-30 defect).
        prov = record_provenance(rec)
        if prov:
            bits = []
            if prov.get("touch_age_bars") is not None:
                bits.append(f"touch age {prov['touch_age_bars']} "
                            f"bar(s)")
            if prov.get("source"):
                bits.append(f"source {prov['source']}")
            if bits:
                line += " · " + " · ".join(bits)
        if verdict == "EXPIRED":
            line += " — STALE history, not a current setup"
        return line

    arg = (args[0].lower() if args else "")
    if arg and arg != "all":
        rec = latest.get(arg)
        if rec is None:
            known = ", ".join(sorted(latest))
            return CommandResult(
                text=f"no evaluation journaled for {arg!r} yet.\n"
                     f"assessed so far: {known}\n"
                     f"usage: /assess [playbook|all]")
        return CommandResult(
            text=_text_of(rec),
            reply_markup=mt5_nav_with_next("/assess all", "/status"))
    if arg == "all":
        blocks = [_text_of(latest[name]) for name in sorted(latest)]
        text = ("\n\n" + "—" * 24 + "\n\n").join(blocks)
        if len(text) <= 3500 or not ctx.reports_dir:
            return CommandResult(
                text=text,
                reply_markup=mt5_nav_with_next("/assess", "/status"))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = Path(ctx.reports_dir) / f"mt5-assess-{stamp}.md"
        try:
            _atomic_text_write(path, text)
        except (ValueError, OSError) as exc:
            return CommandResult(
                text=f"assessment export failed: {exc}")
        return CommandResult(
            document=path,
            caption=f"🧭 MT5 market assessments — latest per "
                    f"playbook ({len(blocks)} playbooks)",
            reply_markup=mt5_nav_keyboard())
    newest_name = max(latest, key=lambda n: latest[n].get("ts") or "")
    lines = [_text_of(latest[newest_name]), "",
             fmt_section("🧭", "Latest per playbook")]
    for name in sorted(latest):
        lines.append(_index_line(name, latest[name]))
    return CommandResult(text="\n".join(lines),
                         reply_markup=mt5_nav_with_next("/assess <playbook>", "/assess all",
                                                         "/status"))


@mt5_command("/position", "open MT5 positions with layers")
def _mt5_position(ctx: CommandContext, args: list[str]) -> CommandResult:
    live = _stored_rows(getattr(ctx, "live_positions", None))
    if live:
        state = f" — 🟢 {len(live)} open"
    elif getattr(ctx, "live_positions_error", None):
        state = " — ⚠️ unknown (live read failed)"
    else:
        from ..execution.reporting import open_positions
        opens = open_positions(ctx.journal) if ctx.journal else []
        state = (f" — 🟢 {len(opens)} open" if opens
                 else " — ➖ flat")
    lines = [fmt_section("📈", "MT5 OPEN POSITIONS:") + state, ""]
    lines += _position_lines(ctx)
    return CommandResult(text="\n".join(lines),
                         reply_markup=mt5_control_with_next("/status", "/pending", "/trades"))


@mt5_command("/pending", "resting MT5 pending LIMIT / STOP orders")
def _mt5_pending(ctx: CommandContext, args: list[str]) -> CommandResult:
    pendings = _stored_rows(getattr(ctx, "pending_orders", None))
    state = (f" — ⏳ {len(pendings)} resting" if pendings
             else " — ➖ none resting")
    lines = [fmt_section("⏳", "MT5 PENDING ORDERS:") + state, ""]
    lines += _pending_lines(ctx)
    return CommandResult(text="\n".join(lines),
                         reply_markup=mt5_control_with_next("/status", "/position", "/cancel_pending"))


@mt5_command("/pause", "pause new signals (management continues) — confirm required")
def _mt5_pause(ctx: CommandContext, args: list[str]) -> CommandResult:
    return _confirm_result(ctx, "pause", "⏸ Pause engine")


@mt5_command("/resume", "resume new signals — confirm required")
def _mt5_resume(ctx: CommandContext, args: list[str]) -> CommandResult:
    return _confirm_result(ctx, "resume", "▶ Resume engine")


@mt5_command("/cancel_pending", "cancel ALL resting pending orders — confirm required")
def _mt5_cancel_pending(ctx: CommandContext, args: list[str]) -> CommandResult:
    return _confirm_result(ctx, "cancel_pending",
                           "❌ Cancel ALL pending orders")


@mt5_command("/trim", "close the top (most recent) added layer early; base rides — confirm required")
def _mt5_trim(ctx: CommandContext, args: list[str]) -> CommandResult:
    return _confirm_result(ctx, "trim", "✂️ Trim top layer")


@mt5_command("/config", "show the live MT5 config (safe keys only)")
def _mt5_config(ctx: CommandContext, args: list[str]) -> CommandResult:
    return CommandResult(text=_config_text(ctx),
                         reply_markup=mt5_control_with_next("/status", "/playbooks", "/set"))


@mt5_command("/set", "change a safe live config key: /set <key> <value> — confirm required")
def _mt5_set(ctx: CommandContext, args: list[str]) -> CommandResult:
    if len(args) < 2:
        return CommandResult(
            text="usage: /set <key> <value>\n"
                 "safe keys: max_layers (0–3), "
                 "manipulation_filter (on/off), "
                 "monthly_target (amount or off — display-only), "
                 "playbook.<name> (on/off).  Sizing is dynamic-only "
                 "(risk rule) — there is no lots key.  Pause is not "
                 "a /set key.")
    if len(args) > 2:
        return CommandResult(text="/set takes exactly one key and one value.")
    key, raw = args[0], args[1]
    change, error = parse_set(key, raw)
    if error is not None:
        return CommandResult(text=f"/set rejected: {error}")
    ctrl = _control(ctx)
    if ctrl is None:
        return CommandResult(
            text="/set unavailable (no live runner attached)")
    token = ctrl.request_confirm("set", change)
    return CommandResult(
        text=f"Apply {describe_change(change)}? "
             f"Tap Confirm to apply, Cancel to abort.",
        reply_markup=mt5_confirm_keyboard(token))


@mt5_command("/trades", "last N MT5 trades with R multiples (default 5)")
def _mt5_trades(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..execution.reporting import recent_trades
    n = _int_arg(args, 5, 1, 20)
    if n is None:
        return CommandResult(text="usage: /trades [n]  (1–20)")
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    trades = recent_trades(ctx.journal, n)
    if not trades:
        # Designed empty state (design absorption #6): the same
        # header + next-step keyboard as the populated screen,
        # saying what lands here and where the open ones live.
        return CommandResult(
            text="\n".join([
                fmt_section("📊", "MT5 TRADES:"), "",
                "➖ no closed MT5 trades yet — a trade lands here, "
                "with its R multiple and exit reason, the moment a "
                "position closes.  Open ones live under "
                "📈 Positions."]),
            reply_markup=fmt_next_keyboard("/status", "/report",
                                           "/recap"))
    lines = [fmt_section("📊", f"last {len(trades)} MT5 trades:"), ""]
    for t in trades:
        side = "LONG 🟢" if t["direction"] > 0 else "SHORT 🔴"
        ts = (t["closed_ts"] or "?")[:16].replace("T", " ")
        lines.append(f"{ts} {t['playbook']} {side} "
                     f"{fmt_r(t['r_net'])} ({t['reason']})")
    return CommandResult(text="\n".join(lines),
                         reply_markup=fmt_next_keyboard("/status", "/report", "/recap"))


@mt5_command("/db", "send the MT5 journal as a file")
def _mt5_db(ctx: CommandContext, args: list[str]) -> CommandResult:
    # Shared size-aware delivery with the paper loop's /db: over
    # Telegram's 50MB cap the answer is an explanation + a gzip (or
    # a labelled newest-records slice), never the raw path the
    # sender would refuse into silence.  Documents carry navigation
    # too (audit check 3): a bare file leaves the user with no
    # inline path onward.
    return journal_db_result(
        ctx, not_found_text="MT5 journal file not found.",
        caption_prefix="📓 MT5 journal",
        reply_markup=fmt_next_keyboard("/status", "/journal", "/report"))


@mt5_command("/report", "send the latest MT5 results as a file")
def _mt5_report(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..execution.reporting import build_report_file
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
        caption="📊 MT5 engine report (fresh from the MT5 journal)",
        reply_markup=fmt_next_keyboard("/status", "/trades", "/recap"))


@mt5_command("/recap", "daily / weekly recap — every closed trade, "
                        "wins AND losses, nothing hidden")
def _mt5_recap(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..execution.reporting import recap_for_period
    period = (args[0].lower() if args else "daily")
    if len(args) > 1 or period not in ("daily", "weekly"):
        return CommandResult(text="usage: /recap [daily|weekly]")
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    try:
        text = recap_for_period(ctx.journal, period)
    except Exception as exc:
        return CommandResult(
            text=f"recap build failed: {type(exc).__name__}: {exc}")
    # Short recaps go out as text; a long week goes out as a file
    # (Telegram truncates long messages — the file loses nothing).
    if len(text) <= 3500 or not ctx.reports_dir:
        header = fmt_section("📅", f"MT5 {period} recap")
        bar = ""
        try:
            from ..execution.reporting import recap_trades
            now = datetime.now(timezone.utc)
            window = (timedelta(days=7) if period == "weekly"
                      else timedelta(days=1))
            window_trades = recap_trades(ctx.journal, since=now - window,
                                         until=now)
            if window_trades:
                wins = sum(1 for t in window_trades
                           if t["r_net"] > 0)
                bar = (f"\n🏆 Win rate: "
                       f"{fmt_progress(wins / len(window_trades))} "
                       f"({wins}/{len(window_trades)} wins)")
        except Exception:
            bar = ""
        return CommandResult(
            text=header + "\n\n" + text + bar,
            reply_markup=fmt_next_keyboard("/status", "/trades", "/report"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = Path(ctx.reports_dir) / f"mt5-recap-{period}-{stamp}.md"
    try:
        _atomic_text_write(path, text)
    except (ValueError, OSError) as exc:
        return CommandResult(
            text=f"recap export failed: {exc}")
    # Same buttons as the text branch: one screen, one keyboard,
    # whether the recap fits in a message or needs a file.
    return CommandResult(
        document=path,
        caption=f"📅 MT5 {period} recap (every closed trade, wins and losses)",
        reply_markup=fmt_next_keyboard("/status", "/trades", "/report"))


def _desk_caption(stats: dict) -> str:
    """The /desk photo's one-line day summary.

    Built from the SAME stats dict the image draws, so the
    caption can never disagree with the tiles.  A value the day
    does not have loses its segment — never a zero-filled stand-in
    (an unread equity is omitted, not printed as 0.00).
    """
    if not isinstance(stats, dict):
        stats = {}
    day = _md(stats.get("day") or "", 16)
    currency = _md(stats.get("currency") or "", 16)
    trades_raw = stats.get("trades")
    trades = trades_raw if type(trades_raw) is int \
        and 0 <= trades_raw <= 1_000_000 else 0
    # Overflowed/unknown numbers lose their segment (n/a for
    # the headline PnL) — never printed inf/NaN, never a crash
    # float()-ing junk.
    pnl_s = _num(stats.get("pnl"), "{:+,.2f}")
    if currency and pnl_s != "n/a":
        pnl_s = pnl_s + " " + currency
    parts = [f"🖥️ Desk {day}: {pnl_s}"]
    _wr = stats.get("win_rate")
    wr_s = _num(_wr, "{:.0f}") if isinstance(
        _wr, (int, float)) and not isinstance(_wr, bool) \
        and 0.0 <= _wr <= 100.0 else "n/a"
    if wr_s != "n/a":
        parts.append(wr_s + "% win rate")
    if trades:
        parts.append(f"{trades} closed")
    else:
        parts.append("no closed trades yet")
    _eq = stats.get("equity")
    eq_s = _num(_eq, "{:,.2f}") if isinstance(
        _eq, (int, float)) and not isinstance(_eq, bool) \
        and _eq >= 0 else "n/a"
    if eq_s != "n/a":
        if currency:
            eq_s = eq_s + " " + currency
        parts.append("equity " + eq_s)
    if stats.get("halted") is True:
        parts.append("⛔ HALTED")
    target_s = _num(stats.get("monthly_target"), "{:,.2f}")
    month_pnl_s = _num(stats.get("month_pnl"), "{:+,.2f}")
    month_pct_s = _num(stats.get("month_pct"), "{:+.0f}")
    if "n/a" not in (target_s, month_pnl_s, month_pct_s):
        tgt_s = (f"🎯 month {month_pnl_s} of "
                 f"{target_s} ({month_pct_s}%)")
        if currency:
            tgt_s = tgt_s + " " + currency
        parts.append(tgt_s)
    ticker = stats.get("ticker")
    if isinstance(ticker, dict):
        # The strip's own line (charts/desk.ticker_line) rides
        # the caption as one segment — same words as the card
        # draws, so caption and image can never disagree; an
        # unavailable market reads as its named state here too.
        from ..charts.desk import ticker_line
        line = ticker_line(ticker)
        if line:
            parts.append("📈 " + line)
    return " · ".join(parts)


def _desk_day_stats(ctx: CommandContext):
    """The /desk card's stats for today — the ONE assembly both
    /desk and /deskdraft draw from, so the bundle's card can never
    disagree with the delivered card.  Returns (stats, today) or
    (None, today) when no journal is attached."""
    from ..execution.reporting import (daily_recap_image_stats,
                                       monthly_target_progress)
    from ..live.market_hours import trading_day
    today = trading_day() or datetime.now(timezone.utc).date()
    if ctx.journal is None:
        return None, today
    vitals = None
    ctrl0 = _control(ctx)
    vitals_fn = getattr(ctrl0, "account_vitals", None)
    if callable(vitals_fn):
        try:
            vitals = vitals_fn()
        except Exception:
            vitals = None
        if vitals and vitals.get("ok"):
            # The drawdown anchor belongs to the guard's day (the
            # rollover recap's rule): before today's first tick the
            # guard still stands on yesterday, and its day-start
            # balance must not dress up as today's drawdown.
            # The desk day IS the guard's NY trading day now
            # (dayroll lane): the anchor is today's exactly
            # when the guard stands on it.
            gday = None
            try:
                gday = (ctrl0.guards.state or {}).get("day")
            except Exception:
                gday = None
            if gday is not None and \
                    str(gday) != today.isoformat():
                vitals = dict(vitals)
                vitals["drawdown_pct"] = None
    stats = daily_recap_image_stats(
        ctx.journal, today, vitals=vitals,
        open_count=len(ctx.live_positions))
    # Owner's monthly target (display-only live config): when
    # set, the card gains the month-progress strip — same
    # numbers the recap renders (one stats source).  Guarded
    # like vitals: an old runner without the key, or a failed
    # read, simply renders the card without the strip.
    _target = None
    cfg_fn = getattr(ctrl0, "get_live_config", None)
    if callable(cfg_fn):
        try:
            _target = (cfg_fn() or {}).get("monthly_target")
        except Exception:
            _target = None
    if _target is not None:
        try:
            stats.update(monthly_target_progress(
                ctx.journal, today, target=float(_target)))
        except Exception:
            pass
    # Market ticker strip (design #12 remainder): the runner's
    # desk_ticker fields — the last tick mid + its freshness
    # class, the DXY close, the session — merged under one
    # "ticker" key, guarded like vitals: an old runner without
    # the seam renders the card exactly as before (no strip);
    # a runner whose feed is down still supplies the dict, and
    # the strip names the state instead of inventing a price.
    ticker_fn = getattr(ctrl0, "desk_ticker", None)
    if callable(ticker_fn):
        try:
            ticker = ticker_fn()
        except Exception:
            ticker = None
        if isinstance(ticker, dict) and ticker:
            stats["ticker"] = ticker
    return stats, today


@mt5_command("/desk", "today's desk image — the public bento card "
                      "(net P&L, win rate, trades, equity, day "
                      "drawdown) to save / post")
def _mt5_desk(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..charts.desk import render_desk_card_cached
    if args == ["web"]:
        ctrl = ctx.mt5_control
        desk = getattr(ctrl, "_desk", None)
        if desk is None:
            return CommandResult(
                text="desk web needs the live desk ledger.")
        from ..charts.desk_web import render_desk_web
        out_dir = (Path(ctx.reports_dir) if ctx.reports_dir
                   else Path.cwd())
        page = out_dir / "goldenswing-desk.html"
        try:
            _atomic_text_write(
                page, render_desk_web(desk.ledger.stats()))
        except (ValueError, OSError) as exc:
            return CommandResult(
                text=f"desk web export failed: {exc}")
        return CommandResult(
            document=page,
            caption="📊 desk web — coverage, expectancy by "
                    "risk class and playbook, missed vs justified",
            reply_markup=fmt_next_keyboard("/desk", "/status",
                                           "/report"))
    if args:
        return CommandResult(text="usage: /desk [web]")
    stats, _today = _desk_day_stats(ctx)
    if stats is None:
        return CommandResult(text="no journal attached.")
    try:
        png = render_desk_card_cached(stats)
    except Exception as exc:
        return CommandResult(
            text=f"desk image build failed: {type(exc).__name__}: {exc}")
    return CommandResult(
        photo=png, caption=_desk_caption(stats),
        reply_markup=fmt_next_keyboard("/status", "/report", "/recap",
                                       "/deskdraft"))


@mt5_command("/deskdraft", "today's desk card as a bundle for Devon"
                           " — lands as a draft in her review queue")
def _mt5_deskdraft(ctx: CommandContext,
                   args: list[str]) -> CommandResult:
    # The /desk delivery's outward step (WS3-P7): the same card,
    # packed as a nomorals-bundle (alerts/desk_bundle.py) the
    # owner hands to Devon, where it becomes ONE review draft
    # with the PNG attached.  GS sends a file and nothing else —
    # no queue client, no network call, no social code here.
    from ..alerts.desk_bundle import build_desk_bundle
    from ..charts.desk import render_desk_card_cached
    if args:
        return CommandResult(text="usage: /deskdraft")
    stats, today = _desk_day_stats(ctx)
    if stats is None:
        return CommandResult(text="no journal attached.")
    try:
        png = render_desk_card_cached(stats)
    except Exception as exc:
        return CommandResult(
            text=f"desk image build failed: {type(exc).__name__}: {exc}")
    caption = _desk_caption(stats)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else Path.cwd()
    try:
        zip_path, family = build_desk_bundle(
            out_dir=out_dir, day=today.isoformat(), png=png,
            caption=caption, stats=stats)
    except Exception as exc:
        return CommandResult(
            text=f"desk bundle failed: {type(exc).__name__}: {exc}")
    return CommandResult(
        document=zip_path,
        caption=(f"📝 desk draft bundle — {family['day']}: hand"
                 " this file to Devon and it lands as a draft in"
                 " her review queue, card attached"
                 f" ({family['zip_bytes'] // 1024}KB)"),
        reply_markup=fmt_next_keyboard("/desk", "/status", "/report"))


@mt5_command("/ticks", "export the last N days of MT5 tick history as CSV (default 1, max 7)")
def _mt5_ticks(ctx: CommandContext, args: list[str]) -> CommandResult:
    days = _int_arg(args, 1, 1, 7)
    if days is None:
        return CommandResult(text="usage: /ticks [days]  (1–7)")
    if ctx.feed is None:
        return CommandResult(
            text="tick history export needs the live MT5 feed "
                 "(not available in this context).")
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else Path.cwd()
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    stamp = end.strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"mt5-ticks-{days}d-{stamp}.csv"
    try:
        # Same out-dir contract as /d1: create reports_dir,
        # never through a symlink (data6 dropped the bare
        # mkdir here without the prepare step, so a missing
        # reports dir failed the export outright).
        out_dir = _prepare_out_dir(out_dir)
        out_path = out_dir / out_path.name
        path, rows = export_tick_history(ctx.feed, start, end, out_path)
    except Exception as exc:
        return CommandResult(
            text=f"tick export failed: {type(exc).__name__}: {exc}")
    if type(rows) is not int or not rows:
        # export_tick_history preserves a prior file and
        # reports 0: that stale file is not this export.
        return CommandResult(
            text="tick export failed: no ticks in window — "
                 "nothing honest to send")
    path = Path(path)
    if path.is_symlink() or not path.is_file() \
            or _is_hardlinked(path) \
            or _csv_data_rows(path) != rows:
        return CommandResult(
            text="tick export failed: written rows do not "
                 "match the reported tick count")
    return CommandResult(
        document=path,
        caption=f"📈 MT5 tick history, last {days} day(s): {rows} ticks "
                f"(exactly as seen — no resampling)",
        reply_markup=fmt_next_keyboard("/status", "/marketread"))


#: /d1 defaults — mirror the feed's warm-start bar count for D1.
D1_DEFAULT_BARS = 2000
D1_MAX_BARS = 5000
D1_COLUMNS = ["time", "open", "high", "low", "close", "volume",
              "real_volume", "spread"]


@mt5_command("/d1", "export D1 bars as CSV from the live MT5 feed (default 2000, max 5000)")
def _mt5_d1(ctx: CommandContext, args: list[str]) -> CommandResult:
    bars_n = _int_arg(args, D1_DEFAULT_BARS, 1, D1_MAX_BARS)
    if bars_n is None:
        return CommandResult(text="usage: /d1 [bars]  (1–5000, default 2000)")
    if ctx.feed is None or not hasattr(ctx.feed, "bars"):
        return CommandResult(
            text="D1 export needs the live MT5 feed "
                 "(not available in this context).")
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else Path.cwd()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"mt5-d1-{bars_n}bars-{stamp}.csv"
    try:
        # Real MT5 D1 bars via copy_rates_from_pos(TIMEFRAME_D1) —
        # never resampled, never faked. Closed bars only, and
        # the same validated snapshot gate as /export_all:
        # corrupt/formula/NaN/huge/duplicate/off-grid bars and
        # an empty export refuse named, never ride a CSV
        # captioned "real MT5 bars".  The write is atomic and
        # never through a symlinked reports dir/target.
        out_dir = _prepare_out_dir(out_dir)
        out_path = out_dir / out_path.name
        now = datetime.now(timezone.utc)
        frame = ctx.feed.bars("D1", bars_n)
        frame = MT5Feed._closed_only(frame, "D1", now)
        if frame is None or len(frame) == 0:
            raise ExportAllError("no closed D1 bars")
        if len(frame) > bars_n:
            raise ExportAllError(
                f"feed served {len(frame)} D1 bars for a "
                f"{bars_n}-bar request")
        _last, snapshot = _export_validate_frame_snapshot(
            frame, "d1", "D1",
            snapshot_start(frame), now + timedelta(days=1),
            None)
        if snapshot.index[-1] > now:
            raise ExportAllError(
                "D1 export failed: last bar is future-dated")
        import io
        buf = io.StringIO()
        import pandas as pd
        out = pd.DataFrame({"time": snapshot.index})
        for col in D1_COLUMNS[1:]:
            out[col] = snapshot[col].to_numpy(dtype=float)
        out.to_csv(buf, index=False)
        _atomic_text_write(out_path, buf.getvalue())
    except Exception as exc:
        return CommandResult(
            text=f"D1 export failed: {type(exc).__name__}: {exc}")
    span = (f"{str(snapshot.index[0])[:10]} → "
            f"{str(snapshot.index[-1])[:10]}")
    return CommandResult(
        document=out_path,
        caption=f"📅 MT5 D1 bars: {len(snapshot)} closed bars, {span} "
                f"(real MT5 bars — no resampling)",
        reply_markup=fmt_next_keyboard("/status", "/marketread"))


def snapshot_start(frame):
    """Window start for a /d1 frame: its first stamp (the
    validator still judges grid/geometry/count)."""
    try:
        return frame.index.min().to_pydatetime()
    except (AttributeError, TypeError, ValueError):
        return datetime(1980, 1, 1, tzinfo=timezone.utc)


# ------------------------------------------------------------ /export_all
#: The nine timeframes the engine owns, in delivery order, with
#: their minutes (mirrors live.hierarchy.TF_MINUTES — kept local
#: so this module does not import the whole hierarchy package).
EXPORT_ALL_TFS = ("M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1")
EXPORT_ALL_TF_MINUTES = {"M1": 1, "M3": 3, "M5": 5, "M15": 15, "M30": 30,
                         "H1": 60, "H2": 120, "H4": 240, "D1": 1440}
#: Native feed TFs; H2 and M3 are derived (H2 from closed H1, M3
#: from closed M1) with the engine's own derivation.
EXPORT_ALL_NATIVE_TFS = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")
EXPORT_ALL_DERIVED_SOURCE = {"H2": "H1", "M3": "M1"}

#: /export_all defaults — the owner asked for December to now.
EXPORT_ALL_DEFAULT_FROM = "2025-12-01"
EXPORT_ALL_DEFAULT_TICK_DAYS = 1
EXPORT_ALL_MAX_TICK_DAYS = 7  # same cap as /ticks

#: Size pre-flight, grounded in measured data: the real 1-day tick
#: file the owner shared is 331,385 rows / 26.4MB (~80 bytes/tick
#: row) and compresses 10.8x at ZIP level 6; a month of M1 bars
#: compresses 6.0x.  A bar row is ~75 bytes.  The estimate assumes
#: 5x compression (below both measured ratios) and 5/7 trading
#: days.  It refuses before any fetch when the export cannot fit
#: the Telegram document cap.
EXPORT_ALL_TARGET_BYTES = 45_000_000  # generated-artifact target
EXPORT_ALL_HARD_CAP_BYTES = 50_000_000  # Telegram sendDocument cap
#: Actual tick rows accepted per day chunk (measured real day:
#: 331k).  The size estimate assumes that rate; a feed serving
#: unbounded rows must refuse, not fill the disk before the
#: ZIP cap is discovered.
EXPORT_ALL_MAX_TICK_ROWS_PER_DAY = 2_000_000
_EXPORT_ALL_BAR_BYTES = 75
_EXPORT_ALL_TICK_BYTES = 80
_EXPORT_ALL_TICKS_PER_DAY = 331_386
_EXPORT_ALL_COMPRESSION = 5.0
_EXPORT_ALL_TRADING_FRACTION = 5.0 / 7.0

EXPORT_ALL_USAGE = ("usage: /export_all [from] [to] [tick_days]  "
                    "(dates YYYY-MM-DD, from=2025-12-01, to=today, "
                    "tick_days 1–7, default 1)")


class ExportAllError(Exception):
    """An honest /export_all refusal — shown to the owner as-is."""


def _plain_dt(dt):
    """Stored datetime fields as a plain datetime: a lying
    subclass's strftime/date must not stamp a different
    window into the manifest than the one fetched.

    Exec13a evil/flipping tzinfo: utcoffset() raising crashed
    the export instead of a named refusal, and an offset
    flipping between validation and window arithmetic
    stamped a window nobody fetched.  The offset is read
    twice, must agree and be sane, and is pinned as a fixed
    timezone; stored fields must match the claimed fields."""
    if dt is None:
        return None
    if not isinstance(dt, datetime):
        raise ExportAllError(
            "export datetime must be a tz-aware datetime")
    _fields = ("year", "month", "day", "hour", "minute",
               "second", "microsecond")
    try:
        _stored = tuple(
            getattr(datetime, _f).__get__(dt) for _f in _fields)
        _claimed = tuple(getattr(dt, _f) for _f in _fields)
    except Exception as exc:  # unreadable dt
        raise ExportAllError(
            "export datetime fields unreadable — "
            f"tz-aware datetime required ({type(exc).__name__})"
        ) from exc
    if _stored != _claimed:
        raise ExportAllError(
            "export datetime fields lie about the stored "
            "instant — tz-aware plain datetime required")
    if dt.tzinfo is None:
        raise ExportAllError(
            "export datetime must be tz-aware")
    try:
        _off1 = dt.utcoffset()
        _off2 = dt.utcoffset()
    except Exception as exc:  # evil tzinfo
        raise ExportAllError(
            "export datetime tzinfo utcoffset raised "
            f"{type(exc).__name__} — tz-aware datetime "
            "required") from exc
    if _off1 is None or _off1 != _off2 \
            or not -timedelta(hours=24) < _off1 \
            < timedelta(hours=24):
        raise ExportAllError(
            "export datetime tzinfo offset is missing, "
            "flipping or insane — tz-aware datetime required")
    return datetime(*_stored, tzinfo=timezone(_off1))


_HEADER_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c7": "x",
})


def _csv_data_rows(path: Path, dir_fd=None) -> int:
    """Strict CSV data-row count (data11c): every row must
    carry the header's field count, the header must not
    respell a column, no blank/truncated/unterminated row
    rides — a line count alone accepted a truncated final
    row and an extra-field row as manifest truth.  Raises
    ExportAllError on any degenerate shape."""
    import csv
    import io
    if dir_fd is not None:
        fd = os.open(Path(path).name, os.O_RDONLY
                     | getattr(os, "O_NOFOLLOW", 0),
                     dir_fd=dir_fd)
        try:
            chunks = []
            while True:
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    break
                chunks.append(chunk)
            raw = b"".join(chunks)
        finally:
            os.close(fd)
    else:
        raw = Path(path).read_bytes()
    if not raw or not raw.endswith(b"\n") or b"\x00" in raw:
        raise ExportAllError(
            f"export CSV {path.name} is empty, unterminated, "
            "or carries NUL; refusing")
    try:
        text = raw.decode("utf-8")
        rows = list(csv.reader(io.StringIO(text), strict=True))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ExportAllError(
            f"export CSV {path.name} is not strict CSV; "
            "refusing") from exc
    if not rows or len(rows[0]) < 2 \
            or any(not field.strip() for field in rows[0]):
        raise ExportAllError(
            f"export CSV {path.name} has no honest header; "
            "refusing")
    # Respelled headers are duplicates (data12c): homoglyph/
    # leet/fullwidth/separator twins (time/t\u0456me, open/0pen,
    # time/time_) are a second claim about one column.
    def _header_key(field):
        folded = unicodedata.normalize(
            "NFKD", field.strip().casefold())
        folded = "".join(
            ch for ch in folded
            if not unicodedata.category(ch).startswith("M")
            and unicodedata.category(ch) != "Cf")
        folded = folded.translate(_HEADER_HOMOGLYPHS)
        folded = folded.translate(str.maketrans(
            {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t"}))
        return re.sub(r"[^a-z0-9]", "", folded)
    header = [_header_key(field) for field in rows[0]]
    if len(set(header)) != len(header) or not all(header):
        raise ExportAllError(
            f"export CSV {path.name} respells a header "
            "column; refusing")
    for row in rows[1:]:
        if len(row) != len(header):
            raise ExportAllError(
                f"export CSV {path.name} carries a truncated "
                "or extra-field row; refusing")
    return len(rows) - 1


def _verify_manifest_counts(csvs: dict, details,
                            dir_fd=None) -> None:
    """Manifest counts must match the members actually
    packed: recount every CSV before the ZIP is built."""
    # Degenerate details refuse as ExportAllError (data12c),
    # never crash or pass by equality dress: a bool/float/
    # string count, a missing count, an unhashable file, a
    # non-dict detail, or a duplicated file entry is not
    # manifest truth.  An empty detail list is no recount.
    if not isinstance(details, (list, tuple)) or not details \
            or not isinstance(csvs, dict):
        raise ExportAllError(
            "export manifest counts are degenerate; refusing")
    seen_files = set()
    for detail in details:
        if not isinstance(detail, dict):
            raise ExportAllError(
                "export manifest count detail is not a "
                "mapping; refusing")
        file_name = detail.get("file")
        count = detail.get("count")
        if file_name is None and type(count) is int \
                and count == 0:
            continue  # honest empty TF: no file, no rows
        if not isinstance(file_name, str) or not file_name \
                or file_name in seen_files \
                or isinstance(count, bool) \
                or not isinstance(count, int) \
                or count < 0 or count > 10 ** 12:
            raise ExportAllError(
                "export manifest count detail is degenerate; "
                "refusing")
        seen_files.add(file_name)
        path = csvs.get(file_name)
        if path is None or _csv_data_rows(path, dir_fd) \
                != count:
            raise ExportAllError(
                f"export manifest count for {file_name} "
                "does not match the packed rows; refusing")


def _export_work_dir(out_dir: Path, prefix: str):
    """(work_path, out_fd, work_fd): private work dir inside
    the fd-pinned out dir (data11c).  A pre-planted symlinked
    name is never followed, and an ancestor swapped during
    the fetch cannot redirect CSV writes, the ZIP pack, or
    the cleanup into a victim tree.  Non-POSIX keeps the
    mkdtemp shape with path checks."""
    if os.name != "posix":
        return Path(tempfile.mkdtemp(
            dir=str(out_dir), prefix=prefix)), None, None
    out_fd = _open_dir_fd(out_dir)
    try:
        for _attempt in range(100):
            name = f"{prefix}{os.urandom(8).hex()}"
            try:
                os.mkdir(name, 0o700, dir_fd=out_fd)
                break
            except FileExistsError:
                continue
        else:
            raise ExportAllError(
                "export cannot create a private work dir")
        work_fd = os.open(
            name, os.O_RDONLY
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_NOFOLLOW", 0), dir_fd=out_fd)
    except BaseException:
        os.close(out_fd)
        raise
    return out_dir / name, out_fd, work_fd


def _export_cleanup_work(work: Path, out_fd, work_fd) -> None:
    """Remove the work dir through its pinned fds only."""
    if work_fd is None:
        shutil.rmtree(work, ignore_errors=True)
        return
    try:
        os.lseek(work_fd, 0, os.SEEK_SET)
        for name in os.listdir(work_fd):
            try:
                os.unlink(name, dir_fd=work_fd)
            except OSError:
                pass
    finally:
        os.close(work_fd)
        try:
            os.rmdir(work.name, dir_fd=out_fd)
        except OSError:
            pass
        os.close(out_fd)


def _work_open_write(work_fd, name: str, first: bool):
    """CSV target opened inside the pinned work dir: a
    symlink/FIFO/hardlink planted at its name refuses."""
    fd = os.open(
        name, os.O_WRONLY | os.O_CREAT
        | (os.O_TRUNC if first else os.O_APPEND)
        | getattr(os, "O_NOFOLLOW", 0),
        0o600, dir_fd=work_fd)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
        os.close(fd)
        raise ExportAllError(
            f"export CSV target {name} is a "
            "symlink/hardlink/not a regular file; refusing")
    return os.fdopen(fd, "w", newline="", encoding="utf-8")


def _pack_export_csvs(tmp_path: Path, csvs: dict,
                      work_fd) -> None:
    """ZIP the work CSVs, reading each through the pinned
    work fd when present (data11c)."""
    with zipfile.ZipFile(tmp_path, "w",
                         zipfile.ZIP_DEFLATED,
                         compresslevel=6) as zf:
        for arc, path in csvs.items():
            import contextlib
            with contextlib.ExitStack() as stack:
                if work_fd is not None:
                    fd = os.open(
                        Path(path).name, os.O_RDONLY
                        | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=work_fd)
                    src = stack.enter_context(
                        os.fdopen(fd, "rb"))
                else:
                    src = stack.enter_context(
                        Path(path).open("rb"))
                dst = stack.enter_context(zf.open(arc, "w"))
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
            zf.fp.flush()
            if tmp_path.stat().st_size \
                    > EXPORT_ALL_HARD_CAP_BYTES:
                raise ExportAllError(
                    "export too large: the built ZIP exceeds "
                    f"the {EXPORT_ALL_HARD_CAP_BYTES / 1e6:.0f}MB "
                    "Telegram document cap — narrow the "
                    "range or fewer months/pairs")


def _write_work_manifest(work: Path, work_fd,
                         manifest: dict) -> Path:
    path = work / "manifest.json"
    text = json.dumps(manifest, indent=1, allow_nan=False)
    if work_fd is not None:
        with _work_open_write(work_fd, "manifest.json",
                              True) as fh:
            fh.write(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def _export_all_estimate_bytes(from_dt: datetime, to_dt: datetime,
                               tick_days: int) -> float:
    """Conservative estimated ZIP bytes for the requested export."""
    days = max(0.0, (to_dt - from_dt).total_seconds() / 86400.0)
    minutes = days * 1440.0 * _EXPORT_ALL_TRADING_FRACTION
    bars = 0.0
    for tf in EXPORT_ALL_TFS:
        if tf == "D1":
            bars += days * _EXPORT_ALL_TRADING_FRACTION
        else:
            bars += minutes / EXPORT_ALL_TF_MINUTES[tf]
    raw = bars * _EXPORT_ALL_BAR_BYTES
    raw += tick_days * _EXPORT_ALL_TICKS_PER_DAY * _EXPORT_ALL_TICK_BYTES
    return raw / _EXPORT_ALL_COMPRESSION


def _export_all_month_chunks(start: datetime, end: datetime):
    """[start, end) split at UTC month boundaries (00:00 on the 1st)."""
    chunks = []
    cur = start
    while cur < end:
        if cur.month == 12:
            nxt = cur.replace(year=cur.year + 1, month=1, day=1)
        else:
            nxt = cur.replace(month=cur.month + 1, day=1)
        nxt = nxt.replace(hour=0, minute=0, second=0, microsecond=0)
        chunks.append((cur, min(nxt, end)))
        cur = nxt
    return chunks


def _export_all_write_bars(frame, csv_path: Path, *, first: bool,
                           work_fd=None) -> None:
    """Append one validated chunk of bars to a TF CSV.

    ``frame`` is the plain snapshot the validator built from
    the exact arrays it checked — never the feed's frame
    object, whose reset_index/to_csv could write different
    (corrupt/formula) rows than the ones validated.  The CSV
    target is a private work file; a symlink/FIFO/hardlink
    planted at its name refuses, never truncates a victim.
    Derived frames carry no real_volume/spread — they ride
    as 0, the feed's convention for "not reported"."""
    import pandas as pd
    csv_path = Path(csv_path)
    data = {"time": frame.index}
    for col in D1_COLUMNS[1:]:
        data[col] = frame[col].to_numpy(dtype=float) \
            if col in frame.columns else 0
    out = pd.DataFrame(data)
    if work_fd is not None:
        with _work_open_write(work_fd, csv_path.name,
                              first) as fh:
            out.to_csv(fh, header=first, index=False)
        return
    if csv_path.is_symlink() or _is_hardlinked(csv_path) \
            or (csv_path.exists() and not csv_path.is_file()):
        raise ExportAllError(
            f"export CSV target {csv_path.name} is a "
            "symlink/hardlink/not a regular file; refusing")
    out.to_csv(csv_path, mode="w" if first else "a",
               header=first, index=False)


def _export_all_parse_args(args: list[str]):
    """(from_dt, to_dt_exclusive, tick_days) — ValueError on bad input.

    ``to_dt`` is the start of the day AFTER ``to`` (exclusive end),
    so the whole ``to`` day is covered; tick_days is clamped to
    the /ticks cap of 7.
    """
    if isinstance(args, (str, bytes)) \
            or not isinstance(args, (list, tuple)) or len(args) > 3 \
            or any(not isinstance(a, str) for a in args):
        raise ValueError("bad /export_all args")
    from_s = args[0] if len(args) > 0 else EXPORT_ALL_DEFAULT_FROM
    to_s = args[1] if len(args) > 1 else None
    tick_s = args[2] if len(args) > 2 else None

    def _date(s, what):
        # Canonical YYYY-MM-DD only: strptime also accepted
        # 2026-1-5, and 1970/2099 ranges exported epoch/future
        # windows as if they were history.
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            raise ValueError(f"bad {what} date (YYYY-MM-DD)")
        try:
            dt = datetime.strptime(s, "%Y-%m-%d").replace(
                tzinfo=timezone.utc)
        except ValueError:
            raise ValueError(f"bad {what} date (YYYY-MM-DD)")
        if not 1980 <= dt.year <= 2100:
            raise ValueError(f"bad {what} date (out of band)")
        return dt

    from_dt = _date(from_s, "from")
    today = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0)
    to_date = today if to_s is None else _date(to_s, "to")
    if to_date > today:
        raise ValueError("to date is in the future")
    if from_dt > to_date:
        raise ValueError("from is after to")
    if tick_s is None:
        tick_days = EXPORT_ALL_DEFAULT_TICK_DAYS
    else:
        tick_days = _ascii_digits_value(
            tick_s, EXPORT_ALL_MAX_TICK_DAYS)
        if tick_days is None or tick_days < 1:
            raise ValueError("bad tick_days (1–7)")
    return from_dt, to_date + timedelta(days=1), tick_days


def build_export_all(feed, out_dir, *, from_dt: datetime,
                     to_dt: datetime, tick_days: int,
                     now: datetime | None = None):
    """Build the /export_all ZIP from the live feed.

    Returns (zip_path, manifest).  Raises ExportAllError with an
    honest message on any refusal/failure; never leaves a partial
    ZIP or stray CSVs behind.  Streams: each TF is fetched in
    monthly chunks and appended to its CSV, ticks one day at a
    time, and the ZIP is written from disk — the whole dataset is
    never held in memory at once (a 2GB box OOMs on that).
    """
    # Degenerate args refuse before anything is written (the
    # /export_fx discipline): exact tz-aware window in band,
    # exact-int tick_days, no symlinked out/work/zip path.
    # _plain_dt first (exec13a): validation reading
    # dt.utcoffset()/dt.year directly crashed on evil
    # tzinfo and judged a lying subclass's claimed year.
    from_dt, to_dt, now = _plain_dt(from_dt), _plain_dt(to_dt), \
        _plain_dt(now)
    for what, dt in (("from_dt", from_dt), ("to_dt", to_dt),
                     ("now", now)):
        if dt is not None and not 1980 <= dt.year <= 2100:
            raise ExportAllError(
                f"export_all {what} must be a tz-aware datetime "
                "in band")
    if from_dt is None or to_dt is None or to_dt <= from_dt:
        raise ExportAllError("export_all needs from_dt < to_dt")
    if type(tick_days) is not int \
            or not 1 <= tick_days <= EXPORT_ALL_MAX_TICK_DAYS:
        raise ExportAllError(
            f"export_all tick_days {tick_days!r} is not an "
            f"exact int 1-{EXPORT_ALL_MAX_TICK_DAYS}")
    now = now or datetime.now(timezone.utc)
    if to_dt > now + timedelta(days=1):
        raise ExportAllError("export_all window ends in the future")
    try:
        out_dir = _prepare_out_dir(Path(out_dir))
    except (ValueError, TypeError) as exc:
        raise ExportAllError(str(exc)) from exc
    estimate = _export_all_estimate_bytes(from_dt, to_dt, tick_days)
    if estimate > EXPORT_ALL_TARGET_BYTES:
        raise ExportAllError(
            f"export too large: estimated ZIP "
            f"{estimate / 1e6:.0f}MB for "
            f"{from_dt.date()}..{(to_dt - timedelta(days=1)).date()} "
            f"+ {tick_days}d ticks exceeds the "
            f"{EXPORT_ALL_TARGET_BYTES / 1e6:.0f}MB Telegram "
            f"document target — narrow the range or reduce "
            f"tick_days")
    stamp = now.strftime("%Y%m%d-%H%M%S")
    tag = (f"{from_dt.strftime('%Y%m%d')}-"
           f"{(to_dt - timedelta(days=1)).strftime('%Y%m%d')}")
    zip_path = out_dir / f"mt5-export-{tag}-{stamp}.zip"
    if zip_path.is_symlink() or (zip_path.exists()
                                 and not zip_path.is_file()):
        raise ExportAllError(
            f"export target {zip_path.name} is a symlink or not "
            "a regular file; refusing to write through it")
    symbol = getattr(getattr(feed, "cfg", None), "symbol", "") \
        or getattr(feed, "symbol", "") or ""
    if isinstance(symbol, str):
        symbol = str.__str__(symbol)  # stored, never claimed
    if not isinstance(symbol, str) \
            or not _EXPORT_FX_BROKER_RE.match(symbol) \
            or ".." in symbol \
            or symbol.upper() not in ("XAUUSD", "XAUUSDM"):
        raise ExportAllError(
            f"export_all symbol {symbol!r} is not the gold "
            "broker symbol; refusing to export a foreign "
            "symbol as the gold export")
    # Fd-pinned private work dir (data11c).
    work, out_fd, work_fd = _export_work_dir(
        out_dir, ".export_all_work_")
    manifest: dict = {
        "kind": "export_all", "symbol": symbol,
        "from": from_dt.date().isoformat(),
        "to": (to_dt - timedelta(days=1)).date().isoformat(),
        "tick_days": tick_days,
        "bars": {}, "bar_detail": {}, "ticks": 0,
        "tick_detail": None,
        "estimate_bytes": estimate, "zip_bytes": None,
        "zip_name": zip_path.name,
    }
    try:
        csvs: dict[str, Path] = {}
        derived_csv: dict[str, Path] = {
            tf: work / f"mt5-{tf}-{tag}.csv"
            for tf in EXPORT_ALL_DERIVED_SOURCE}
        derived_first = {tf: True for tf in derived_csv}
        derived_total = {tf: 0 for tf in derived_csv}
        derived_seen: dict = {tf: None for tf in derived_csv}
        derived_detail: dict = {
            tf: {"count": 0, "first": None, "last": None,
                 "file": derived_csv[tf].name}
            for tf in derived_csv}
        for tf in EXPORT_ALL_NATIVE_TFS:
            csv_path = work / f"mt5-{tf}-{tag}.csv"
            first = True
            total = 0
            last_seen = None
            first_bar = last_bar = None
            for (cs, ce) in _export_all_month_chunks(from_dt, to_dt):
                try:
                    frame = feed.bars_range(tf, cs, ce)
                except Exception as exc:  # noqa: BLE001 - honest error
                    raise ExportAllError(
                        f"{tf} export failed: "
                        f"{type(exc).__name__}: {exc}")
                frame = MT5Feed._closed_only(frame, tf, now)
                if frame is None or len(frame) == 0:
                    continue
                # Same bar gate as /export_fx: corrupt bars
                # (NaN/string/bool cells, impossible geometry,
                # dup/unsorted/out-of-window stamps, negative
                # spread) refuse named — never written into the
                # ZIP as measured history.
                last_seen, snapshot = \
                    _export_validate_frame_snapshot(
                        frame, "export_all", tf, cs, ce,
                        last_seen)
                _export_all_write_bars(
                    snapshot, csv_path, first=first,
                    work_fd=work_fd)
                first = False
                total += len(snapshot)
                if first_bar is None:
                    first_bar = snapshot.index[0]
                last_bar = snapshot.index[-1]
                # The derived TF rides on this chunk: H2 from
                # closed H1, M3 from closed M1 — the engine's own
                # derivation, per-chunk exact (chunks split at
                # midnight, and no H2/M3 bar spans a midnight
                # boundary).
                derived_tf = {"H1": "H2", "M1": "M3"}.get(tf)
                if derived_tf is not None:
                    derived = (derive_h2(snapshot, as_of=now)
                               if tf == "H1"
                               else derive_m3(snapshot, as_of=now))
                    if derived is not None and len(derived):
                        derived_seen[derived_tf], dsnap = \
                            _export_validate_frame_snapshot(
                                derived, "export_all",
                                derived_tf, cs, ce,
                                derived_seen[derived_tf])
                        _export_all_write_bars(
                            dsnap, derived_csv[derived_tf],
                            first=derived_first[derived_tf],
                            work_fd=work_fd)
                        derived_first[derived_tf] = False
                        derived_total[derived_tf] += len(dsnap)
                        detail = derived_detail[derived_tf]
                        if detail["first"] is None:
                            detail["first"] = \
                                dsnap.index[0].isoformat()
                        detail["last"] = \
                            dsnap.index[-1].isoformat()
            if total == 0:
                raise ExportAllError(
                    f"{tf} export failed: no closed bars in "
                    f"{from_dt.date()}.."
                    f"{(to_dt - timedelta(days=1)).date()} — "
                    f"narrow the range or check the terminal history")
            manifest["bars"][tf] = total
            manifest["bar_detail"][tf] = {
                "count": total,
                "first": first_bar.isoformat(),
                "last": last_bar.isoformat(),
                "file": csv_path.name}
            csvs[f"mt5-{tf}-{tag}.csv"] = csv_path
        for tf, src in EXPORT_ALL_DERIVED_SOURCE.items():
            if derived_total[tf] == 0:
                raise ExportAllError(
                    f"{tf} export failed: no derived bars from "
                    f"{src} in {from_dt.date()}.."
                    f"{(to_dt - timedelta(days=1)).date()}")
            manifest["bars"][tf] = derived_total[tf]
            derived_detail[tf]["count"] = derived_total[tf]
            manifest["bar_detail"][tf] = derived_detail[tf]
            csvs[f"mt5-{tf}-{tag}.csv"] = derived_csv[tf]
        # Ticks: the last tick_days days up to now, one day at a
        # time — a whole multi-day tick frame in memory is an OOM
        # on the box.  Oldest day first, so the CSV stays in
        # chronological order.
        tick_csv = work / (f"mt5-ticks-{tick_days}d-"
                           f"{now.strftime('%Y%m%d')}.csv")
        tick_first = True
        tick_total = 0
        tick_first_ts = tick_last_ts = None
        seen_ticks: set = set()
        for d in range(tick_days - 1, -1, -1):
            day_end = now - timedelta(days=d)
            day_start = day_end - timedelta(days=1)
            try:
                raw = feed.ticks_range(day_start, day_end)
            except Exception as exc:  # noqa: BLE001 - honest error
                raise ExportAllError(
                    f"ticks export failed: "
                    f"{type(exc).__name__}: {exc}")
            try:
                raw_rows = len(raw)
            except TypeError:
                raw_rows = 0
            if raw_rows > EXPORT_ALL_MAX_TICK_ROWS_PER_DAY:
                raise ExportAllError(
                    f"ticks export failed: {raw_rows} rows in "
                    "one day exceeds the per-day cap; refusing "
                    "an unbounded tick export")
            norm = normalize_tick_frame(raw, symbol=symbol)
            if len(norm) > EXPORT_ALL_MAX_TICK_ROWS_PER_DAY:
                raise ExportAllError(
                    "ticks export failed: normalized rows "
                    "exceed the per-day cap")
            if len(norm) == 0:
                continue
            # Window truth: ticks outside [day_start, day_end)
            # are not this chunk's history (an old tick served
            # for every day was written repeatedly and counted
            # each time), and an exact boundary tick re-served
            # by the next chunk is one tick, never two.
            import pandas as pd
            stamps = pd.to_datetime(norm["time"], utc=True,
                                    errors="coerce")
            keep = (stamps >= pd.Timestamp(day_start)) \
                & (stamps < pd.Timestamp(day_end))
            norm = norm[keep.to_numpy()]
            stamps = stamps[keep.to_numpy()]
            if len(norm) == 0:
                continue
            if set(norm["symbol"].unique()) != {symbol}:
                raise ExportAllError(
                    "ticks export failed: tick rows are not "
                    f"labelled {symbol}")
            # Export-side tick truth, independent of the
            # normalizer: chronological, ask >= bid, no
            # epsilon/NaN quotes ride the CSV as history.
            import numpy as _np
            _bid = norm["bid"].to_numpy(dtype=float) \
                if "bid" in norm.columns else None
            _ask = norm["ask"].to_numpy(dtype=float) \
                if "ask" in norm.columns else None
            _tick_lo, _tick_hi = _export_scale_band("export_all")
            if _bid is None or _ask is None \
                    or not _np.all(_np.isfinite(_bid)) \
                    or not _np.all(_np.isfinite(_ask)) \
                    or _np.any(_bid < _tick_lo) \
                    or _np.any(_ask > _tick_hi) \
                    or _np.any(_ask < _bid) \
                    or not stamps.is_monotonic_increasing:
                raise ExportAllError(
                    "ticks export failed: tick rows are not "
                    "chronological finite ask>=bid quotes")
            rows = []
            for row, ts in zip(
                    norm.itertuples(index=False), stamps):
                key = tuple(row)
                if key in seen_ticks:
                    continue
                seen_ticks.add(key)
                rows.append((row, ts))
            if not rows:
                continue
            out = pd.DataFrame(
                [r for r, _ts in rows], columns=norm.columns)
            if work_fd is not None:
                with _work_open_write(
                        work_fd, tick_csv.name,
                        tick_first) as fh:
                    out.to_csv(fh, header=tick_first,
                               index=False)
            else:
                if tick_csv.is_symlink() \
                        or _is_hardlinked(tick_csv) or (
                            tick_csv.exists()
                            and not tick_csv.is_file()):
                    raise ExportAllError(
                        "tick CSV target is a symlink/hardlink; "
                        "refusing")
                out.to_csv(tick_csv,
                           mode="w" if tick_first else "a",
                           header=tick_first, index=False)
            tick_first = False
            tick_total += len(out)
            if tick_first_ts is None:
                tick_first_ts = rows[0][1]
            tick_last_ts = rows[-1][1]
        if tick_total == 0:
            raise ExportAllError(
                "ticks export failed: no ticks in the last "
                f"{tick_days} day(s) — check the terminal history")
        manifest["ticks"] = tick_total
        manifest["tick_detail"] = {
            "count": tick_total,
            "first": tick_first_ts.isoformat(),
            "last": tick_last_ts.isoformat(),
            "file": tick_csv.name}
        csvs[tick_csv.name] = tick_csv
        _verify_manifest_counts(
            csvs, [*manifest["bar_detail"].values(),
                   manifest["tick_detail"]], dir_fd=work_fd)
        manifest_path = _write_work_manifest(
            work, work_fd, manifest)
        csvs["manifest.json"] = manifest_path
        # ZIP from disk (streaming) via mkstemp + replace: a
        # symlinked target is never written through and a failed
        # build never truncates a prior export at the same name.
        def _build(tmp_path: Path) -> None:
            _pack_export_csvs(tmp_path, csvs, work_fd)

        try:
            size = _atomic_zip_write(
                out_dir, zip_path, _build,
                max_bytes=EXPORT_ALL_HARD_CAP_BYTES,
                _pinned_fds=(out_fd, out_fd)
                if out_fd is not None else None)
        except ValueError as exc:
            raise ExportAllError(str(exc)) from exc
        manifest["zip_bytes"] = size
        return zip_path, manifest
    finally:
        # The ZIP is the deliverable; the per-TF CSVs are removed.
        _export_cleanup_work(work, out_fd, work_fd)


@mt5_command("/export_all", "export every timeframe + ticks as one ZIP from the live MT5 feed (default Dec 2025 to today)")
def _mt5_export_all(ctx: CommandContext, args: list[str]) -> CommandResult:
    # A slow job: the dispatcher acks at 0.25s and the worker owns
    # delivery, so this handler just does the work and returns the
    # document — it never holds the poller itself.
    try:
        from_dt, to_dt, tick_days = _export_all_parse_args(args)
    except ValueError:
        return CommandResult(text=EXPORT_ALL_USAGE)
    if ctx.feed is None:
        return CommandResult(
            text="export needs the live MT5 feed "
                 "(not available in this context).")
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else Path.cwd()
    try:
        zip_path, manifest = build_export_all(
            ctx.feed, out_dir, from_dt=from_dt, to_dt=to_dt,
            tick_days=tick_days)
    except ExportAllError as exc:
        return CommandResult(text=str(exc))
    except Exception as exc:  # noqa: BLE001 - honest error, never silence
        return CommandResult(
            text=f"export failed: {type(exc).__name__}: {exc}")
    total_bars = sum(manifest["bars"].values())
    caption = (f"📦 MT5 export {manifest['from']}..{manifest['to']}: "
               f"{total_bars} bars across {len(EXPORT_ALL_TFS)} "
               "timeframes + "
               f"{manifest['ticks']} ticks ({tick_days}d), ZIP "
               f"{manifest['zip_bytes'] / 1e6:.1f}MB — real MT5 bars, "
               f"closed only, no resampling")
    return CommandResult(
        document=zip_path,
        caption=caption,
        reply_markup=fmt_next_keyboard("/status", "/ticks", "/d1"))


# ------------------------------------------------------------ /export_fx
#: The pairs method's universe: 7 majors + 8 crosses + gold, the
#: four method TFs only, no ticks, no M1 — 24 months of all 16
#: symbols estimates ~37MB zipped at the /export_all constants,
#: inside the 45MB Telegram target.  Research data IS execution
#: data: same broker, same suffixes, same per-bar spread.
EXPORT_FX_MAJORS = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD",
                    "USDCAD", "NZDUSD", "USDCHF")
EXPORT_FX_CROSSES = ("EURGBP", "EURJPY", "GBPJPY", "EURCHF",
                     "AUDJPY", "EURAUD", "GBPCHF", "CADJPY")
EXPORT_FX_SYMBOLS = EXPORT_FX_MAJORS + EXPORT_FX_CROSSES + ("XAUUSD",)
EXPORT_FX_TFS = ("M5", "M15", "H1", "H4")
EXPORT_FX_DEFAULT_MONTHS = 24
EXPORT_FX_MAX_MONTHS = 60

EXPORT_FX_USAGE = ("usage: /export_fx [months] [majors|crosses|all|"
                   "pairs…]  (months 1–60, default 24; default "
                   "majors + gold — crosses are a second run, "
                   "24mo x 16 symbols exceeds the Telegram cap; "
                   "M5/M15/H1/H4)")


def _export_fx_estimate_bytes(months: int, n_symbols: int) -> float:
    """Conservative estimated ZIP bytes at /export_all constants."""
    days = months * 30.44
    minutes = days * 1440.0 * _EXPORT_ALL_TRADING_FRACTION
    bars = sum(minutes / EXPORT_ALL_TF_MINUTES[tf]
               for tf in EXPORT_FX_TFS)
    return (bars * n_symbols * _EXPORT_ALL_BAR_BYTES
            / _EXPORT_ALL_COMPRESSION)


def _export_fx_parse_args(args: list[str]):
    """(months, symbols) — ValueError on bad input.  A leading
    integer is months; the rest are pair names (EURUSD, EUR/USD,
    eurusdm all accepted, canonicalized to the 6-letter pair)."""
    months = EXPORT_FX_DEFAULT_MONTHS
    if isinstance(args, (str, bytes)) \
            or not isinstance(args, (list, tuple)) \
            or any(not isinstance(a, str) for a in args):
        raise ValueError("bad /export_fx args")
    rest = list(args)
    if rest and isinstance(rest[0], str) and rest[0] \
            and all("0" <= c <= "9" for c in rest[0]):
        # ASCII digits only: int() also accepts "+1", "1_0" and
        # non-ASCII digits Telegram never sends.
        months = int(rest[0]) if len(rest[0]) <= 3 else 999
        rest = rest[1:]
    if not 1 <= months <= EXPORT_FX_MAX_MONTHS:
        raise ValueError("bad months (1–60)")
    symbols = []
    for raw in rest:
        group = raw.lower()
        if group == "majors":
            symbols.extend(EXPORT_FX_MAJORS + ("XAUUSD",))
            continue
        if group == "crosses":
            symbols.extend(EXPORT_FX_CROSSES)
            continue
        if group == "all":
            symbols.extend(EXPORT_FX_SYMBOLS)
            continue
        # Exact pair shapes only: stripping junk characters
        # canonicalized EURUSD123 / EUR-USD! into a real pair
        # the owner never asked for.
        if not re.fullmatch(
                r"[A-Za-z]{6}[mM]?|[A-Za-z]{3}/[A-Za-z]{3}", raw):
            raise ValueError(f"bad pair {raw!r}")
        s = raw.replace("/", "").upper()
        if len(s) == 7:
            s = s[:6]
        if len(s) != 6:
            raise ValueError(f"bad pair {raw!r}")
        if s not in symbols:
            symbols.append(s)
    deduped = tuple(dict.fromkeys(symbols))
    return months, deduped or EXPORT_FX_MAJORS + ("XAUUSD",)


def _export_fx_broker_point(feed, canonical: str):
    """(broker_symbol, point, digits) from ONE terminal read:
    resolving the name with one point/digits answer and then
    re-reading them for the manifest let a changing feed
    stamp a point the resolution never saw."""
    last: Exception | None = None
    for candidate in (canonical, canonical + "m"):
        try:
            point, digits = feed.symbol_point_digits(candidate)
        except Exception as exc:  # noqa: BLE001 - try suffix
            last = exc
            continue
        point, digits = _export_fx_validate_point_digits(
            candidate, point, digits)
        return candidate, point, digits
    raise ExportAllError(
        f"{canonical}: broker carries neither {canonical} nor "
        f"{canonical}m ({last})")


def _export_fx_broker_symbol(feed, canonical: str) -> str:
    """The terminal's name for a canonical pair: plain first,
    then the Exness ``m`` suffix.  Raises ExportAllError
    naming the pair when neither resolves."""
    return _export_fx_broker_point(feed, canonical)[0]


_EXPORT_FX_SYMBOL_RE = re.compile(r"^[A-Z]{6}$")
_EXPORT_FX_BROKER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


def _export_fx_validate_args(months, symbols):
    """Exact-int months 1-60 and a non-empty tuple of canonical
    6-letter symbols (no traversal, no duplicates) — degenerate
    args refuse before anything is written."""
    if type(months) is not int \
            or not 1 <= months <= EXPORT_FX_MAX_MONTHS:
        raise ExportAllError(
            f"export_fx months {months!r} is not an exact int "
            f"1-{EXPORT_FX_MAX_MONTHS}")
    if not isinstance(symbols, tuple) or not symbols:
        raise ExportAllError(
            "export_fx symbols must be a non-empty tuple of "
            "canonical pairs")
    seen: set[str] = set()
    plain_symbols = []
    for s in symbols:
        if isinstance(s, str):
            s = str.__str__(s)
        plain_symbols.append(s)
        if not isinstance(s, str) \
                or not _EXPORT_FX_SYMBOL_RE.match(s):
            raise ExportAllError(
                f"export_fx symbol {s!r} is not a canonical "
                "6-letter pair")
        if s in seen:
            raise ExportAllError(
                f"export_fx symbol {s} is duplicated")
        seen.add(s)
    return months, tuple(plain_symbols)


def _export_fx_validate_point_digits(broker, point, digits):
    """Measured point/digits must be real: finite positive point,
    exact-int digits 0-10 — never Infinity/True in the manifest."""
    if isinstance(point, bool) \
            or not isinstance(point, (int, float)):
        raise ExportAllError(
            f"{broker}: point {point!r} is not a number")
    try:
        point_f = float.__float__(point) \
            if isinstance(point, float) \
            else float(int.__int__(point))
    except OverflowError:
        raise ExportAllError(
            f"{broker}: point {point!r} is not finite") from None
    if not math.isfinite(point_f) \
            or not 1e-7 <= point_f <= 1.0:
        raise ExportAllError(
            f"{broker}: point {point!r} is not a measured "
            "increment in [1e-7, 1]")
    if isinstance(digits, bool) or not isinstance(digits, int):
        raise ExportAllError(
            f"{broker}: digits {digits!r} is not an exact int 0-10")
    digits = int.__int__(digits)
    if not 0 <= digits <= 10:
        raise ExportAllError(
            f"{broker}: digits {digits!r} is not an exact int 0-10")
    if not math.isclose(point_f, 10.0 ** -digits, rel_tol=1e-9):
        raise ExportAllError(
            f"{broker}: point {point!r} disagrees with "
            f"digits {digits!r}")
    return point_f, digits


def _export_scale_band(broker) -> tuple[float, float]:
    """Honest price scale for the labelled instrument
    (data11c): FX-scale rows exported as gold, gold-scale
    rows as EURUSD, and JPY-scale rows under either label
    all passed the generic positive band.  Bands are wide
    historical envelopes, not market claims."""
    symbol = broker if isinstance(broker, str) else ""
    if len(symbol) == 7 and symbol.endswith("m"):
        symbol = symbol[:6]
    if symbol in ("export_all", "d1", "XAUUSD"):
        return 50.0, 50000.0
    if symbol == "XAGUSD":
        return 1.0, 1000.0
    if symbol.endswith("JPY"):
        return 10.0, 1000.0
    return 0.001, 100.0


def _export_validate_frame_snapshot(
        frame, broker, tf, chunk_start, chunk_end, last_seen,
        point=None):
    """Validate one chunk of bars before it is written.

    Every bar: timestamp inside [chunk_start, chunk_end),
    strictly increasing across the whole TF stream (no unsorted
    or duplicate bars), finite positive OHLC with high >=
    max(open, close) >= min(open, close) >= low, non-negative
    finite volume/real_volume/spread, exact numerics only (a
    string cell is a formula-injection/corrupt feed, refused).
    Returns (last timestamp seen, plain snapshot DataFrame
    built from the exact validated arrays).  Bars must also
    sit on their timeframe grid (whole minutes, sub-hour TFs
    minute-aligned, spacing a whole multiple of the TF —
    dense/off-grid prints are not that TF's bars), volume/
    spread must be integral counts/points, and when the
    symbol's measured ``point`` is known every price must be
    a whole number of points."""
    import pandas as pd
    if frame is None or len(frame) == 0:
        return last_seen, None
    if tf not in EXPORT_ALL_TF_MINUTES:
        raise ExportAllError(f"{broker} {tf}: unknown timeframe")
    required = ("open", "high", "low", "close", "volume",
                "real_volume", "spread")
    if frame.columns.duplicated().any() \
            or set(frame.columns) - set(required):
        raise ExportAllError(
            f"{broker} {tf}: bars carry duplicate/junk columns "
            f"{list(frame.columns)!r}")
    for col in required:
        if col not in frame.columns:
            if col in ("real_volume", "spread"):
                continue
            raise ExportAllError(
                f"{broker} {tf}: bars missing column {col!r}")
    index = frame.index
    if not isinstance(index, pd.DatetimeIndex):
        raise ExportAllError(
            f"{broker} {tf}: bar index is not timestamps")
    cs = pd.Timestamp(chunk_start)
    ce = pd.Timestamp(chunk_end)
    if cs.tzinfo is None:
        cs = cs.tz_localize("UTC")
    if ce.tzinfo is None:
        ce = ce.tz_localize("UTC")
    # Vectorized gate (a year of M1 is ~375k bars; a per-bar
    # Python loop made /export_all crawl).  Same refusals, first
    # bad bar named.
    import numbers

    import numpy as np
    if index.hasnans:
        raise ExportAllError(
            f"{broker} {tf}: bar with missing timestamp")
    idx = index.tz_localize("UTC") if index.tz is None \
        else index.tz_convert("UTC")
    if idx.min().year < 1980 or idx.max().year > 2100:
        raise ExportAllError(
            f"{broker} {tf}: bar stamps outside 1980-2100")
    if idx.min() < cs or idx.max() >= ce:
        bad = idx[(idx < cs) | (idx >= ce)][0]
        raise ExportAllError(
            f"{broker} {tf}: bar at {bad.isoformat()} is "
            "outside its export window")
    if not idx.is_monotonic_increasing or idx.has_duplicates \
            or (last_seen is not None and idx[0] <= last_seen):
        raise ExportAllError(
            f"{broker} {tf}: bars unsorted or duplicated")
    tf_seconds = EXPORT_ALL_TF_MINUTES[tf] * 60
    if bool((idx.second != 0).any()) \
            or bool((idx.microsecond != 0).any()):
        raise ExportAllError(
            f"{broker} {tf}: bar stamps carry seconds — "
            "not timeframe bar opens")
    if EXPORT_ALL_TF_MINUTES[tf] < 60 and bool(
            (idx.minute % EXPORT_ALL_TF_MINUTES[tf] != 0).any()):
        raise ExportAllError(
            f"{broker} {tf}: bar stamps are off the "
            "timeframe minute grid")
    stamps = idx.asi8 // 10 ** 9
    diffs = np.diff(stamps)
    if last_seen is not None:
        diffs = np.concatenate(
            ([stamps[0] - int(last_seen.timestamp())], diffs))
    if len(diffs) and (bool((diffs < tf_seconds).any())
                       or bool((diffs % tf_seconds != 0).any())):
        raise ExportAllError(
            f"{broker} {tf}: bar spacing is denser than or "
            "not a whole multiple of the timeframe")
    vals = {}
    for col in required:
        if col not in frame.columns:
            vals[col] = np.zeros(len(frame))
            continue
        series = frame[col]
        if series.dtype.kind in "fiu":
            arr = series.to_numpy(dtype=float)
        else:
            # Object/bool/complex cells: exact numerics only,
            # never str/bool/formula cells.
            out = []
            for v in series:
                if isinstance(v, bool) \
                        or not isinstance(v, numbers.Real):
                    raise ExportAllError(
                        f"{broker} {tf}: {col} cell {v!r} "
                        "is not a number")
                # Stored value only: a lying subclass cell
                # validates and writes the same number.
                if isinstance(v, float):
                    out.append(float.__float__(v))
                elif isinstance(v, int):
                    try:
                        out.append(float(int.__int__(v)))
                    except OverflowError:
                        raise ExportAllError(
                            f"{broker} {tf}: {col} is not finite"
                        ) from None
                else:
                    try:
                        out.append(float(v))
                    except (OverflowError, ValueError):
                        raise ExportAllError(
                            f"{broker} {tf}: {col} is not finite"
                        ) from None
            arr = np.asarray(out, dtype=float)
        if not np.all(np.isfinite(arr)):
            raise ExportAllError(
                f"{broker} {tf}: {col} is not finite")
        vals[col] = arr
    _scale_lo, _scale_hi = _export_scale_band(broker)
    for col in ("open", "high", "low", "close"):
        if np.any(vals[col] < _scale_lo) \
                or np.any(vals[col] > _scale_hi):
            raise ExportAllError(
                f"{broker} {tf}: {col} is outside the "
                f"labelled instrument's price scale "
                f"[{_scale_lo:g}, {_scale_hi:g}] — "
                "foreign-scale rows are not this export")
    if np.any(vals["high"] < np.maximum(vals["open"],
                                        vals["close"])) \
            or np.any(vals["low"] > np.minimum(vals["open"],
                                               vals["close"])) \
            or np.any(vals["high"] < vals["low"]):
        raise ExportAllError(
            f"{broker} {tf}: OHLC inconsistent")
    for col in ("volume", "real_volume"):
        if np.any(vals[col] < 0) or np.any(vals[col] > 1e15):
            raise ExportAllError(
                f"{broker} {tf}: {col} is negative/out of band")
    if np.any(vals["spread"] < 0) or np.any(vals["spread"] > 1e6):
        raise ExportAllError(
            f"{broker} {tf}: spread is out of band")
    for col in ("volume", "real_volume", "spread"):
        if np.any(vals[col] != np.round(vals[col])):
            raise ExportAllError(
                f"{broker} {tf}: {col} is fractional — "
                "counts/points are integral")
    if point is not None:
        for col in ("open", "high", "low", "close"):
            units = vals[col] / point
            if np.any(np.abs(units - np.round(units)) > 1e-6):
                raise ExportAllError(
                    f"{broker} {tf}: {col} is not a whole "
                    f"number of measured points ({point})")
    snapshot = pd.DataFrame(
        {col: vals[col].copy() for col in required}, index=idx)
    return idx[-1], snapshot


def _export_fx_validate_frame(frame, broker, tf, chunk_start,
                              chunk_end, last_seen):
    """Last-seen-only wrapper over the snapshot validator."""
    return _export_validate_frame_snapshot(
        frame, broker, tf, chunk_start, chunk_end,
        last_seen)[0]

def build_export_fx(feed, out_dir, *, months: int,
                    symbols: tuple[str, ...] = EXPORT_FX_SYMBOLS,
                    now: datetime | None = None):
    """Build the /export_fx ZIP from the live feed.

    Returns (zip_path, manifest).  Streams monthly chunks per
    symbol/TF to disk exactly like build_export_all; the manifest
    (also written into the ZIP as manifest.json) carries per
    symbol/TF first/last closed bar + count and the symbol's
    measured point/digits — the first run is the depth probe: the
    first-bar dates answer broker history depth from evidence.
    A symbol/TF with no bars in range is recorded in the manifest
    as empty, not fatal: depth is the question being asked.

    Degenerate args, corrupt bars (non-finite/non-positive OHLC,
    negative volume/spread, unsorted/duplicate/out-of-window
    timestamps, string/formula cells), symlinked out/work/target
    paths all refuse with ExportAllError and leave no zip or
    work dir behind.  Counts are the rows actually written;
    first/last are the stream's min/max timestamps.
    """
    months, symbols = _export_fx_validate_args(months, symbols)
    now = _plain_dt(now) or datetime.now(timezone.utc)
    if not 1980 <= now.year <= 2100:
        raise ExportAllError("export_fx now must be tz-aware")
    try:
        out_dir = _prepare_out_dir(Path(out_dir))
    except ValueError as exc:
        raise ExportAllError(str(exc)) from exc
    estimate = _export_fx_estimate_bytes(months, len(symbols))
    if estimate > EXPORT_ALL_TARGET_BYTES:
        raise ExportAllError(
            f"export too large: estimated ZIP "
            f"{estimate / 1e6:.0f}MB for {len(symbols)} symbols x "
            f"{months} months exceeds the "
            f"{EXPORT_ALL_TARGET_BYTES / 1e6:.0f}MB Telegram "
            f"document target — fewer months or fewer pairs")
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) \
        + timedelta(days=1)
    start = end - timedelta(days=int(months * 30.44))
    stamp = now.strftime("%Y%m%d-%H%M%S")
    tag = f"{start.strftime('%Y%m%d')}-{now.strftime('%Y%m%d')}"
    zip_path = out_dir / f"mt5-fx-export-{tag}-{stamp}.zip"
    if zip_path.is_symlink() or (zip_path.exists()
                                 and not zip_path.is_file()):
        raise ExportAllError(
            f"export target {zip_path.name} is a symlink or not "
            "a regular file; refusing to write through it")
    manifest: dict = {
        "kind": "export_fx", "months": months,
        "from": start.date().isoformat(),
        "to": now.date().isoformat(),
        "tfs": list(EXPORT_FX_TFS), "symbols": {},
        "estimate_bytes": estimate, "zip_bytes": None,
        "zip_name": zip_path.name,
    }
    # Fd-pinned private work dir (data11c).
    work, out_fd, work_fd = _export_work_dir(
        out_dir, ".export_fx_work_")
    try:
        csvs: dict[str, Path] = {}
        for canonical in symbols:
            broker, point, digits = _export_fx_broker_point(
                feed, canonical)
            if isinstance(broker, str):
                broker = str.__str__(broker)
            if broker not in (canonical, canonical + "m") \
                    or not isinstance(broker, str) \
                    or not _EXPORT_FX_BROKER_RE.match(broker) \
                    or ".." in broker:
                raise ExportAllError(
                    f"{canonical}: broker symbol {broker!r} is "
                    "not a safe filename component")
            entry: dict = {"broker_symbol": broker, "point": point,
                           "digits": digits, "bars": {}}
            for tf in EXPORT_FX_TFS:
                csv_path = work / f"mt5-{broker}-{tf}-{tag}.csv"
                first = True
                total = 0
                first_bar = last_bar = None
                last_seen = None
                for (cs, ce) in _export_all_month_chunks(start, end):
                    try:
                        frame = feed.bars_range_for(broker, tf, cs, ce)
                    except Exception as exc:  # noqa: BLE001
                        raise ExportAllError(
                            f"{broker} {tf} export failed: "
                            f"{type(exc).__name__}: {exc}")
                    frame = MT5Feed._closed_only(frame, tf, now)
                    if frame is None or len(frame) == 0:
                        continue
                    last_seen, snapshot = \
                        _export_validate_frame_snapshot(
                            frame, broker, tf, cs, ce,
                            last_seen, point=point)
                    _export_all_write_bars(
                        snapshot, csv_path, first=first,
                        work_fd=work_fd)
                    first = False
                    total += len(snapshot)
                    chunk_first = snapshot.index[0]
                    chunk_last = snapshot.index[-1]
                    if first_bar is None or chunk_first < first_bar:
                        first_bar = chunk_first
                    if last_bar is None or chunk_last > last_bar:
                        last_bar = chunk_last
                entry["bars"][tf] = {
                    "count": total,
                    "first": (first_bar.isoformat()
                              if first_bar is not None else None),
                    "last": (last_bar.isoformat()
                             if last_bar is not None else None),
                    "file": csv_path.name if total else None,
                }
                if total:
                    csvs[csv_path.name] = csv_path
            manifest["symbols"][canonical] = entry
        if not any(b["count"] for e in manifest["symbols"].values()
                   for b in e["bars"].values()):
            # Depth per symbol/TF may be empty; an export with
            # NO bars at all is not a success ZIP carrying only
            # a manifest.
            raise ExportAllError(
                "export_fx found no bars for any symbol/timeframe "
                "in range — nothing to export")
        _verify_manifest_counts(csvs, [
            detail for entry in manifest["symbols"].values()
            for detail in entry["bars"].values()],
            dir_fd=work_fd)
        manifest_path = _write_work_manifest(
            work, work_fd, manifest)
        csvs["manifest.json"] = manifest_path

        def _build(tmp_path: Path) -> None:
            _pack_export_csvs(tmp_path, csvs, work_fd)

        try:
            size = _atomic_zip_write(
                out_dir, zip_path, _build,
                max_bytes=EXPORT_ALL_HARD_CAP_BYTES,
                _pinned_fds=(out_fd, out_fd)
                if out_fd is not None else None)
        except ValueError as exc:
            raise ExportAllError(str(exc)) from exc
        manifest["zip_bytes"] = size
        return zip_path, manifest
    finally:
        _export_cleanup_work(work, out_fd, work_fd)


@mt5_command("/export_fx", "export FX majors + crosses + gold M5/M15/H1/H4 as one ZIP from the live MT5 feed (default 24 months)")
def _mt5_export_fx(ctx: CommandContext, args: list[str]) -> CommandResult:
    try:
        months, symbols = _export_fx_parse_args(args)
    except ValueError:
        return CommandResult(text=EXPORT_FX_USAGE)
    if ctx.feed is None:
        return CommandResult(
            text="export needs the live MT5 feed "
                 "(not available in this context).")
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else Path.cwd()
    try:
        zip_path, manifest = build_export_fx(
            ctx.feed, out_dir, months=months, symbols=symbols)
    except ExportAllError as exc:
        return CommandResult(text=str(exc))
    except Exception as exc:  # noqa: BLE001 - honest error, never silence
        return CommandResult(
            text=f"export failed: {type(exc).__name__}: {exc}")
    total_bars = sum(b["count"] for e in manifest["symbols"].values()
                     for b in e["bars"].values())
    caption = (f"📦 MT5 FX export {manifest['from']}.."
               f"{manifest['to']}: {total_bars} bars, "
               f"{len(manifest['symbols'])} symbols x "
               f"{'/'.join(EXPORT_FX_TFS)}, ZIP "
               f"{manifest['zip_bytes'] / 1e6:.1f}MB — real MT5 "
               f"bars, closed only, spread in points with measured "
               f"point/digits in manifest.json")
    return CommandResult(
        document=zip_path,
        caption=caption,
        reply_markup=fmt_next_keyboard("/status", "/export_all"))


# ------------------------------------------------------------------ /harvest
MT5_HARVEST_SCOPES = ("all", "journal", "state", "ticks", "results")


def _mt5_candidates(ctx: CommandContext) -> tuple[Path, list[Path]]:
    """(data_dir, candidate files in stable order)."""
    if ctx.journal_path:
        data_dir = Path(ctx.journal_path).parent
    else:
        data_dir = Path.cwd() / "data"
    names: list[Path] = []
    if ctx.journal_path:
        names.append(Path(ctx.journal_path))
    names.append(data_dir / "mt5_risk_state.json")
    if data_dir.is_dir():
        names.extend(sorted(data_dir.glob("mt5_ticks_*.csv")))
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


def _mt5_harvest_filter(paths: list[Path], scope: str) -> list[Path]:
    if scope == "journal":
        return [p for p in paths if "journal" in p.name]
    if scope == "state":
        return [p for p in paths if p.name == "mt5_risk_state.json"]
    if scope == "ticks":
        return [p for p in paths if p.name.startswith("mt5_ticks_")]
    if scope == "results":
        return []
    return list(paths)


def _mt5_results_md(ctx: CommandContext, scope: str, manifest: dict) -> str:
    """Human-readable RESULTS.md — the summary inside the ZIP.

    Every dynamic value is one markdown-safe line (_md) and
    every number goes through _num: unknown R/PnL renders n/a
    (never a crash formatting None, never fabricated 0), and
    overflow totals render n/a, never inf."""
    lines = ["# GoldenSwing MT5 harvest", "",
             f"harvested_utc: {_md(manifest.get('harvested_utc'))}",
             f"scope: {_md(scope)}",
             f"journal: {_md(manifest.get('journal') or '(none)')}",
             f"feed: {_md(manifest.get('feed') or '(no status)')}",
             f"last_bar: {_md(manifest.get('last_bar_time') or '(unknown)')}",
             f"last_price: {_num(manifest.get('last_price'), '{:.5f}')}"]
    build = manifest.get("engine_build")
    if isinstance(build, dict) and build:
        lines.append(
            f"engine_build: {_md(build.get('commit'))} "
            f"(dirty_tree: {_md(build.get('dirty_tree'))}, "
            f"config: {_md(build.get('config_fingerprint'))}, "
            f"booted: {_md(build.get('ts'))})")
    jslice = manifest.get("journal_slice")
    if isinstance(jslice, dict) and jslice:
        lines.append(
            f"journal_slice: {_md(jslice.get('arcname'))} — the full journal "
            f"({_md(jslice.get('source'))}, {jslice.get('source_bytes')} bytes) "
            f"exceeds the 20MB file cap; the slice carries its newest "
            f"{jslice.get('records')} records "
            f"({_md(jslice.get('first_ts'))} → {_md(jslice.get('last_ts'))})"
            + (f", {jslice.get('invalid_lines')} invalid line(s) "
               "counted and excluded"
               if jslice.get("invalid_lines") else ""))
    lines.append("")
    if ctx.journal is None:
        lines += ["## Results", "", "(no journal attached — no trade stats)", ""]
    else:
        _today = _today_utc()
        from ..execution.reporting import report_bundle
        stats = report_bundle(ctx.journal, _today)
        book = stats.get("book", {}) or {}

        def _count(v):
            return v if type(v) is int \
                and 0 <= v <= 10 ** 12 else 0

        def _win(v):
            return _num(v, "{:.1f}") if isinstance(
                v, (int, float)) and not isinstance(v, bool) \
                and 0.0 <= v <= 100.0 else "n/a"

        def _pf_text(v):
            return "∞" if v == float("inf") else _num(v, "{:.2f}")

        def _unknown_note(row, key, label):
            n = _count(row.get(key))
            return f" (+{n} {label} unknown, excluded)" if n else ""

        lines += ["## Results (from MT5 journal)", "",
                  f"trades: {_count(book.get('trades'))}",
                  f"win_rate: {_win(book.get('win_rate'))}"
                  + ("%" if _win(book.get('win_rate')) != "n/a"
                     else ""),
                  f"total_R: {_num(book.get('total_r'))}R"
                  + _unknown_note(book, "r_unknown", "R"),
                  f"avg_R: {_num(book.get('avg_r'))}R",
                  f"profit_factor: {_pf_text(book.get('pf'))}",
                  f"total_pnl: {_num(book.get('total_pnl'))}"
                  + _unknown_note(book, "pnl_unknown", "PnL"),
                  f"open_positions: {_count(stats.get('open_count'))}",
                  "",
                  "### Per playbook", ""]
        for pb, s in (stats.get("per_playbook") or {}).items():
            s = s if isinstance(s, dict) else {}
            lines.append(
                f"- {_md(pb)}: {_count(s.get('trades'))} trades, "
                f"{_win(s.get('win_rate'))}"
                f"{'% win' if _win(s.get('win_rate')) != 'n/a' else ' win n/a'}, "
                f"{_num(s.get('total_r'))}R, "
                f"PnL {_num(s.get('total_pnl'))}"
                + _unknown_note(s, "pnl_unknown", "PnL")
                + _unknown_note(s, "r_unknown", "R"))
        trades = stats.get("recent") or []
        today = _today
        todays = stats.get("todays") or []

        def _known_sum(rows, key):
            vals, unknown = [], 0
            for t in rows:
                v = t.get(key) if isinstance(t, dict) else None
                if isinstance(v, (int, float)) \
                        and not isinstance(v, bool) \
                        and math.isfinite(v):
                    vals.append(float(v))
                else:
                    unknown += 1
            return sum(vals), unknown

        day_r, day_r_unknown = _known_sum(todays, "r_net")
        day_pnl, day_pnl_unknown = _known_sum(todays, "pnl_money")
        lines += ["", f"### Today (trading day {today})", "",
                  f"closed: {len(todays)}, "
                  f"total_R: {_num(day_r)}R"
                  + (f" (+{day_r_unknown} R unknown, excluded)"
                     if day_r_unknown else "") + ", "
                  f"PnL: {_num(day_pnl)}"
                  + (f" (+{day_pnl_unknown} PnL unknown, excluded)"
                     if day_pnl_unknown else ""), "",
                  "### Last 10 closed trades", ""]
        for t in trades[-10:]:
            if not isinstance(t, dict):
                continue
            direction = t.get("direction")
            side = "LONG" if isinstance(direction, (int, float)) \
                and not isinstance(direction, bool) \
                and direction > 0 else "SHORT"
            lines.append(
                f"- {_md(str(t.get('closed_ts') or '?')[:16])} "
                f"{_md(t.get('playbook') or '?')} {side} "
                f"{_num(t.get('r_net'))}R "
                f"({_md(t.get('reason') or '?')})")
        opens = stats.get("opens") or []
        lines += ["", "### Open positions", ""]
        if not opens:
            lines.append("(none)")
        for o in opens:
            if not isinstance(o, dict):
                continue
            direction = o.get("direction")
            side = "LONG" if isinstance(direction, (int, float)) \
                and not isinstance(direction, bool) \
                and direction > 0 else "SHORT"
            lines.append(
                f"- {_md(o.get('alert_id', '?'))} "
                f"{_md(o.get('playbook', '?'))} "
                f"{side} entry {_num(o.get('entry'), '{:.5f}')} "
                f"stop {_num(o.get('stop'), '{:.5f}')}")
    lines += ["", "## Tick CSVs in this bundle", ""]
    tick_files = [f for f in manifest.get("files") or []
                  if isinstance(f, dict)
                  and str(f.get("arcname", "")).startswith(
                      "mt5_ticks_")]
    if not tick_files:
        lines.append("(none — no tick CSVs in this scope)")
    for f in tick_files:
        lines.append(f"- {_md(f.get('arcname'))} ({f.get('bytes')} bytes, "
                     f"sha256 {str(f.get('sha256'))[:12]}…)")
    lines += ["", "## Files in this bundle", ""]
    for f in manifest.get("files") or []:
        if isinstance(f, dict):
            lines.append(f"- {_md(f.get('arcname'))} ({f.get('bytes')} bytes, "
                         f"sha256 {str(f.get('sha256'))[:12]}…)")
    if manifest.get("skipped"):
        lines += ["", "## Skipped", ""]
        for s in manifest["skipped"]:
            if isinstance(s, dict):
                lines.append(f"- {_md(s.get('arcname'))}: "
                             f"{_md(s.get('reason'))}")
    if manifest.get("fallback_slim"):
        lines += ["", "> Note: full bundle exceeded the 45MB ZIP cap, "
                       "so this is the slim fallback (journal + "
                       "RESULTS.md + manifest only)."]
    lines += ["", "## Excluded by design",
              "", "- chart PNGs (already ride the Telegram alerts)",
              "- *.pkl / *.joblib binaries, .venv, wheels",
              "- use /db for the single journal file, /ticks for a",
              "  fresh tick-history export.", ""]
    return "\n".join(lines)


def build_mt5_harvest_bundle(ctx: CommandContext, scope: str = "all"
                             ) -> tuple[Path, dict]:
    """Build the MT5 harvest ZIP. Returns (zip_path, manifest)."""
    if scope not in MT5_HARVEST_SCOPES:
        raise ValueError(f"unknown scope {scope!r}; use one of {MT5_HARVEST_SCOPES}")
    data_dir, candidates = _mt5_candidates(ctx)
    chosen = _mt5_harvest_filter(candidates, scope)
    out_dir = Path(ctx.reports_dir) if ctx.reports_dir else data_dir / "reports"
    harvested_utc = datetime.now(timezone.utc).isoformat()
    manifest_base: dict = {
        "harvested_utc": harvested_utc,
        "scope": scope,
        "engine": "mt5",
        "journal": (str(ctx.journal_path)[:500]
                    if ctx.journal_path else None),
        "feed": ({"ok": ctx.feed_status.get("ok") is True}
                 if isinstance(ctx.feed_status, dict) else None),
        "last_bar_time": (ctx.last_bar_time
                          if isinstance(ctx.last_bar_time, str)
                          else None),
        # Unknown/non-finite price is None, never bare NaN in
        # the manifest JSON.
        "last_price": (
            float.__float__(ctx.last_price)
            if isinstance(ctx.last_price, float)
            and math.isfinite(float.__float__(ctx.last_price))
            and abs(float.__float__(ctx.last_price)) <= 1e15
            else float(int.__int__(ctx.last_price))
            if isinstance(ctx.last_price, int)
            and not isinstance(ctx.last_price, bool)
            and abs(ctx.last_price) <= 10 ** 15 else None),
    }
    # Step 12a: stamp the build that wrote the journal (its last boot
    # manifest) and, when the journal exceeds the per-file cap, slice
    # its newest records so the bundle never carries zero journal —
    # the SL-move sequence lives in the journal and nowhere else.
    extra_files: list[tuple[Path, str]] | None = None
    journal_file = Path(ctx.journal_path) if ctx.journal_path else None
    if journal_file is not None and journal_file.is_file() \
            and not journal_file.is_symlink() \
            and not _is_hardlinked(journal_file):
        build = last_journal_manifest(journal_file)
        if build:
            manifest_base["engine_build"] = build
        if any("journal" in p.name for p in chosen):
            size = journal_file.stat().st_size
            cap = _alerts_commands.HARVEST_MAX_FILE_BYTES
            if size > cap:
                budget = min(_alerts_commands.HARVEST_JOURNAL_SLICE_BYTES,
                             cap - 65536)
                if budget > 0:
                    out_dir = _prepare_out_dir(out_dir)
                    slice_path = out_dir / f"{journal_file.stem}_slice.jsonl"
                    prov = write_journal_slice(journal_file, slice_path,
                                               budget)
                    if prov:
                        extra_files = [(slice_path, slice_path.name)]
                        manifest_base["journal_slice"] = {
                            "arcname": slice_path.name,
                            "source": journal_file.name,
                            "source_bytes": size, **prov}
    journal_only = [p for p in chosen if "journal" in p.name]
    return build_zip_bundle(
        out_dir=out_dir, zip_prefix="goldenswing-mt5-harvest",
        files=chosen, data_dir=data_dir, manifest_base=manifest_base,
        results_md_fn=lambda m: _mt5_results_md(ctx, scope, m),
        slim_files=journal_only, extra_files=extra_files,
        # /harvest results is RESULTS.md + manifest by design.
        allow_empty=(scope == "results"))


@mt5_command("/harvest", "harvest MT5 journal + state + tick CSVs + results as one ZIP")
def _mt5_harvest(ctx: CommandContext, args: list[str]) -> CommandResult:
    scope = (args[0].lower() if args else "all")
    if len(args) > 1 or scope not in MT5_HARVEST_SCOPES:
        return CommandResult(
            text="usage: /harvest [all|journal|state|ticks|results]\n"
                 "all = journal + state + tick CSVs + results (default). "
                 "Chart PNGs excluded by design.")
    if scope != "state" and ctx.journal is None:
        return CommandResult(text="no journal attached.")
    try:
        zip_path, manifest = build_mt5_harvest_bundle(ctx, scope)
    except Exception as exc:
        return CommandResult(
            text=f"harvest failed: {type(exc).__name__}: {exc}")
    files = manifest["files"]
    n_trades = "?"
    total_r = ""
    if ctx.journal is not None:
        try:
            from ..execution.reporting import paper_book_stats
            book = paper_book_stats(ctx.journal).get("book", {}) or {}
            _n = book.get("trades", 0)
            n_trades = _n if type(_n) is int \
                and 0 <= _n <= 10 ** 12 else "?"
            total_r = f", {_num(book.get('total_r'))}R"
        except Exception:
            pass
    caption = (f"📦 MT5 harvest {scope} — {n_trades} trades{total_r}, "
               f"{len(files)} files, {manifest['zip_bytes'] // 1024}KB — "
               f"RESULTS.md inside has the full breakdown")
    return CommandResult(
        document=zip_path, caption=caption,
        reply_markup=fmt_next_keyboard("/status", "/trades", "/report"))


@mt5_command("/statebundle",
             "verified MT5 journal + risk/deterministic state as one bundle ZIP")
def _mt5_statebundle(ctx: CommandContext, args: list[str]) -> CommandResult:
    if args:
        return CommandResult(text="usage: /statebundle")
    # One implementation, two registries (alerts.commands owns the
    # builder + the integrity verification); the MT5 surface differs
    # only in the bundle's file prefix.
    try:
        zip_path, manifest = build_state_bundle(
            ctx, zip_prefix="goldenswing-mt5-state")
    except StateBundleError as exc:
        return CommandResult(text=f"state bundle refused: {exc}")
    except Exception as exc:
        return CommandResult(
            text=f"state bundle failed: {type(exc).__name__}: {exc}")
    det = (f", deterministic {manifest['deterministic_frames']} frames"
           if manifest.get("deterministic_frames") is not None else "")
    caption = (f"🗄️ MT5 state bundle — journal "
               f"{manifest['journal_records']} records "
               f"(integrity verified{det}), "
               f"{len(manifest['files'])} files, "
               f"{manifest['zip_bytes'] // 1024}KB")
    return CommandResult(
        document=zip_path, caption=caption,
        reply_markup=fmt_next_keyboard("/status", "/trades", "/report"))


# ------------------------------------------------- engine / backtest commands
# Same contract as the OANDA loop's /backtest family, bound to the MT5
# registry so the MT5 engine (the getUpdates owner at cutover) answers
# them from its own journal.  Delegates to the shared implementation
# in goldenswing.alerts.commands — one implementation, two registries.

@mt5_command("/backtest", "run a real whole-engine backtest (async)")
def _mt5_backtest(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..alerts.commands import start_backtest_from_args
    return start_backtest_from_args(ctx, args, drop_back=False)


@mt5_command("/backtest_send", "run a real backtest, send file to drop back")
def _mt5_backtest_send(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..alerts.commands import start_backtest_from_args
    return start_backtest_from_args(ctx, args, drop_back=True)


@mt5_command("/backtest_export", "export paper-journal trades as a report file")
def _mt5_backtest_export(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..alerts.commands import build_backtest_export_result
    return build_backtest_export_result(ctx, drop_back=False)


@mt5_command("/journal_export", "export paper-journal trades as a report file")
def _mt5_journal_export(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..alerts.commands import build_backtest_export_result
    return build_backtest_export_result(ctx, drop_back=False)


@mt5_command("/journal", "journal head / record count / last record")
def _mt5_journal(ctx: CommandContext, args: list[str]) -> CommandResult:
    if ctx.journal is None:
        return CommandResult(text="no journal attached.")
    count, bad, last, error = journal_summary(ctx)
    lines = [fmt_section("📓", "MT5 Journal"),
             f"journal: {fmt_code(ctx.journal_path or '(unknown path)')}"]
    if error is not None:
        # A failed read is a failure, not "records: 0".
        lines.append(f"journal read failed: {error}")
    else:
        lines.append(journal_count_line(count, bad))
        if last is not None:
            lines.append(journal_last_line(last))
    return CommandResult(text="\n".join(lines),
                         reply_markup=fmt_next_keyboard("/snapshot", "/health", "/status"))


@mt5_command("/snapshot", "deterministic-engine snapshot manifest (N / N_prev)")
def _mt5_snapshot(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..alerts.commands import _snapshot as _shared_snapshot
    return _shared_snapshot(ctx, args)


@mt5_command("/reconcile", "reconciliation status: unresolved / open vs closed")
def _mt5_reconcile(ctx: CommandContext, args: list[str]) -> CommandResult:
    from ..alerts.commands import _reconcile as _shared_reconcile
    return _shared_reconcile(ctx, args)


@mt5_command("/health", "feed + journal + open positions health")
def _mt5_health(ctx: CommandContext, args: list[str]) -> CommandResult:
    fs = ctx.feed_status or {}
    _truth = _feed_truth(ctx)
    lines = [fmt_section("❤️", "MT5 HEALTH"), "",
             fmt_section("📡", "Feed"),
             fmt_feed_line(fs, ctx.last_bar_time, ctx.last_price,
                           market_open=_truth.get("market_open"),
                           tick_state=_truth.get("tick_state"),
                           tick_age_s=_truth.get("tick_age_s"))]
    # Account vitals (owner directive 2026-11-09): the financial
    # vital signs ABOVE the fold, from the runner's account read —
    # the same MT5 seam sizing/risk use — plus the guards' day-start
    # balance for TODAY's drawdown vs the 15% daily halt (owner
    # correction 2026-11-09: the drawdown is daily, not from the
    # peak).  The all-time peak balance still shows, as information
    # only — it feeds no figure here.  An unavailable source renders
    # as unavailable WITH the reason, never 0.00.
    lines += ["", fmt_section("💰", "Account Vitals")]
    ctrl0 = getattr(ctx, "mt5_control", None)
    vitals_fn = getattr(ctrl0, "account_vitals", None)
    if not callable(vitals_fn):
        lines.append("⚠️ account vitals unavailable — this runner "
                     "has no account read (old build)")
    else:
        try:
            v = vitals_fn()
        except Exception as exc:  # noqa: BLE001 — render, never crash
            v = {"ok": False, "error": f"account read failed: {exc}"}
        if not v.get("ok"):
            lines.append("⚠️ account vitals unavailable — "
                         f"{v.get('error') or 'account read failed'}")
        else:
            cur = v.get("currency") or ""
            bal_s = f"{v['balance']:,.2f}"
            eq_s = f"{v['equity']:,.2f}"
            fl_s = f"{v['floating_pnl']:+,.2f}"
            lines.append(f"balance: {fmt_code(bal_s)}"
                         f"{' ' + cur if cur else ''}")
            lines.append(f"equity: {fmt_code(eq_s)}"
                         f"{' ' + cur if cur else ''}")
            lines.append(
                f"floating P&L: {fmt_code(fl_s)}"
                f" · open positions: {len(ctx.live_positions)}")
            if v.get("free_margin") is not None:
                fm_s = f"{float(v['free_margin']):,.2f}"
                margin_line = f"free margin: {fmt_code(fm_s)}"
                if v.get("margin"):
                    level = v["equity"] / float(v["margin"]) * 100.0
                    lvl_s = f"{level:,.0f}%"
                    margin_line += f" · margin level: {fmt_code(lvl_s)}"
                lines.append(margin_line)
            if v.get("day_start_balance") is not None:
                ds_s = f"{v['day_start_balance']:,.2f}"
                lines.append(f"day start: {fmt_code(ds_s)}")
            if v.get("peak_balance") is not None:
                pk_s = f"{v['peak_balance']:,.2f}"
                lines.append(f"peak balance: {fmt_code(pk_s)}")
            if v.get("drawdown_pct") is None:
                lines.append("drawdown: no day-start balance recorded "
                             "yet — nothing to measure from")
            else:
                dd_s = f"{v['drawdown_pct']:.1%}"
                if v.get("halted"):
                    lines.append(
                        f"drawdown: {fmt_code(dd_s)}"
                        f" — ⛔ HALTED"
                        f"{': ' + v['halt_reason'] if v.get('halt_reason') else ''}")
                elif v.get("breached"):
                    lines.append(
                        f"drawdown: {fmt_code(dd_s)}"
                        f" — ⛔ at/over the {v['limit_pct']:.0%} halt")
                else:
                    dist_s = f"{v['distance_pct']:.1%}"
                    lines.append(
                        f"drawdown: {fmt_code(dd_s)}"
                        f" — {fmt_code(dist_s)} of "
                        f"room to the {v['limit_pct']:.0%} halt")
    if ctx.journal is not None:
        _count, bad, _last, error = journal_summary(ctx)
        lines += ["", fmt_section("📓", "Journal")]
        if error is not None:
            lines.append(f"journal read failed: {error}")
        else:
            count = f"journal records: {_count}"
            if bad:
                count += f" ({bad} unreadable skipped)"
            lines.append(count)
    lines += ["", fmt_section("📈", "Open Positions"),
              f"open MT5 positions: {len(ctx.live_positions)}",
              "", fmt_section("⏳", "Pending Orders"),
              f"pending orders: {len(ctx.pending_orders)}"]
    ctrl = getattr(ctx, "mt5_control", None)
    if ctrl is not None and hasattr(ctrl, "deterministic_status"):
        try:
            det = ctrl.deterministic_status()
            lines += ["", fmt_section("🧱", "Deterministic Engine")]
            if det.get("enabled"):
                lines.append(
                    f"deterministic: 🟢 {det.get('phase')} "
                    f"head={fmt_code(det.get('head'))} "
                    f"commit={fmt_code(det.get('commit_index'))} "
                    f"unresolved={det.get('unresolved')}")
            else:
                lines.append(
                    f"deterministic: ⚠️ disabled ({det.get('error')})")
        except Exception:
            pass
    return CommandResult(text="\n".join(lines),
                         reply_markup=mt5_nav_with_next("/status", "/reconcile", "/journal"))


@mt5_command("/forecast_train", "start forecast training now (operator lever; auto-bootstrap is primary)")
def _mt5_forecast_train(ctx: CommandContext, args: list[str]) -> CommandResult:
    """Operator lever for forecast training — NOT the only way a
    fresh install gets a model (the engine auto-bootstraps at warm
    start and retrains on D1 closes when 500+ new H1 bars arrived).
    Delegates to the runner's forecast_train_now, which starts a
    background train when the bundle needs it and otherwise reports
    the truthful state (current / too few bars / already running).
    Never blocks the tick loop; never claims success on failure.
    """
    ctrl = _control(ctx)
    fn = getattr(ctrl, "forecast_train_now", None)
    if not callable(fn):
        return CommandResult(
            text="forecast_train: unavailable — this runner has no "
                 "forecast service (old build; pull for the forecast "
                 "wiring).",
            reply_markup=mt5_nav_keyboard())
    try:
        return CommandResult(text=fn(), reply_markup=mt5_nav_keyboard())
    except Exception as exc:  # noqa: BLE001 — command honesty
        return CommandResult(text=f"forecast_train failed: {exc}",
                             reply_markup=mt5_nav_keyboard())


@mt5_command("/terminal", "interactive terminal: live multi-timeframe chart page served by the engine")
def _mt5_terminal(ctx: CommandContext, args: list[str]) -> CommandResult:
    """Start (or report) the interactive terminal server.

    Step 8: the page is served by the engine itself, localhost-only
    by default — open it in a browser ON the EC2 box (RDP +
    localhost). Read-only: the page views live candles + the latest
    signal's studies; it never trades. Guarded for old runners,
    same pattern as freshness_line.
    """
    ctrl = _control(ctx)
    if ctrl is None:
        return CommandResult(
            text="Terminal unavailable (no live runner attached)",
            reply_markup=mt5_control_with_next("/status", "/playbooks"))
    start = getattr(ctrl, "start_terminal_server", None)
    status = getattr(ctrl, "terminal_status", None)
    if not callable(start) or not callable(status):
        return CommandResult(
            text="Terminal unavailable — this runner predates the "
                 "terminal server (old build; pull for step 8).",
            reply_markup=mt5_control_with_next("/status", "/playbooks"))
    try:
        url = start()
        st = status()
    except Exception as exc:  # noqa: BLE001 — command honesty
        return CommandResult(
            text=f"Terminal failed to start: {exc}",
            reply_markup=mt5_control_with_next("/status", "/playbooks"))
    return CommandResult(
        text="📈 GoldenSwing terminal\n"
             f"{url}\n"
             "Read-only live view (M5–D1 candles, studies from the "
             "latest signal, freshness banner).\n"
             "Open it in a browser ON the EC2 box (RDP + localhost) "
             "— the server binds localhost only.\n"
             f"Running: {'yes' if st.get('running') else 'no'} · "
             f"host {st.get('host')} · port {st.get('port')}",
        reply_markup=mt5_control_with_next("/status", "/playbooks"))
