"""Telegram sender — Bot API sendPhoto/sendMessage + inline buttons, over HTTPS.

Configuration (environment):

- ``GS_TELEGRAM_BOT_TOKEN`` — bot token from BotFather
- ``GS_TELEGRAM_CHAT_ID``   — destination chat id (the owner)
- ``GS_TELEGRAM_ALERT_CHAT_IDS`` — extra alert/signal recipients,
  comma/semicolon/space-separated positive user ids (group ids
  refused); they receive alerts and signals only, never
  command authority (owner gate unchanged).  Default includes
  8858363750 (owner order 2026-12-12).
- ``GS_TELEGRAM_BOT_USERNAME`` — this bot's @username; a
  ``/cmd@OtherBot`` command is ignored unless the suffix matches
  it (see alerts/commands.py).
- ``GS_ALERT_OUTBOX``       — outbox dir for offline mode (optional)

With both credentials present the sender is LIVE; otherwise every send
goes to the outbox and reports so.  The button taps come back as
``callback_query`` updates — see :mod:`goldenswing.alerts.callbacks`
for the handler interface the execution phase implements.

Resilience contract (Phase 11, mined from the v18 bot's notifier):

- every live send retries with exponential backoff (429 honours the
  API's ``retry_after``);
- retryable: 429 / 5xx / network errors / timeouts.  Fatal (no retry):
  400 / 401 / 403 / 404 — retrying those is just noise;
- a photo that will not send falls back to the caption as a text
  message, so the thesis still arrives when the chart doesn't;
- :class:`ErrorDeduper` stops a stuck condition from flooding the
  phone: same error text (first 80 chars) is sent at most once per
  600s window.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from pathlib import Path

from . import outbox
from .callbacks import AlertAction, make_callback_data
from .model import Alert, SendResult

_API_PHOTO = "https://api.telegram.org/bot{token}/sendPhoto"
_API_MESSAGE = "https://api.telegram.org/bot{token}/sendMessage"
_API_DOCUMENT = "https://api.telegram.org/bot{token}/sendDocument"
_CAPTION_LIMIT = 1024          # Telegram photo-caption hard limit
_MESSAGE_LIMIT = 4096          # Telegram text-message hard limit
_DOCUMENT_LIMIT_MB = 50        # Telegram bot sendDocument hard limit
_PHOTO_LIMIT_BYTES = 10_000_000  # Telegram bot sendPhoto hard limit
_MAX_TEXT_PARTS = 20           # refuse, never flood 100 messages
_MAX_TEXT_CHARS = 200_000
_MAX_RECIPIENTS = 8
_MAX_MARKUP_ROWS = 16
_MAX_MARKUP_PER_ROW = 8
_MAX_MARKUP_BUTTONS = 64
_MAX_MARKUP_TEXT = 64
_MAX_MARKUP_URL = 2048
_MAX_MARKUP_BYTES = 8192


class _AttemptError(str):
    """A failed attempt's detail with STRUCTURAL retry facts.

    Retry decisions read ``retryable``/``retry_after`` from here,
    never by parsing the detail string — an API description
    containing ``retry_after=60s`` (or starting with ``fatal``)
    once spoofed the wait / killed retries."""

    def __new__(cls, message, *, retryable=True, retry_after=None):
        obj = super().__new__(cls, message)
        obj.retryable = retryable
        obj.retry_after = retry_after
        return obj


def _safe_attr(obj, name, default=None):
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 — raising property = missing
        return default


def _redact(text, token=None) -> str:
    """Bot token never rides in a detail/journal line, whether it
    arrived via an exception URL or an API description echo."""
    out = text if isinstance(text, str) else str(text)
    out = re.sub(r"/bot[^/\s]+/", "/bot<redacted>/", out)
    if token:
        out = out.replace(token, "<redacted>")
    return out


def _sanitize_filename(filename, fallback="chart.png") -> str:
    """Bounded printable multipart filename: safe alphabet only,
    no separators/controls/header injection, no dot-dot, <=100
    chars with the extension preserved."""
    if not isinstance(filename, str) or not filename.strip():
        return fallback
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", filename.strip())
    cleaned = cleaned.strip("._-")
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    if not cleaned:
        return fallback
    if len(cleaned) > 100:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            cleaned = f"{stem[:99 - len(ext)]}.{ext}"
        else:
            cleaned = cleaned[:100].rstrip("._-") or fallback
    return cleaned

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_FATAL_STATUS = {400, 401, 403, 404}

#: Skill transport: when no GS_TELEGRAM_BOT_TOKEN is configured, sends go
#: through the telegram skill's tg-call CLI, which authenticates via the
#: vault-backed custom.telegram connector (surrogate exchange with authd).
#: The surrogate must be inserted RAW into the URL path -- see
#: ~/workspace/skills/telegram/SKILL.md.  Falls back to outbox only when
#: there is no chat id at all.
_TG_CALL = os.path.expanduser("~/workspace/skills/telegram/bin/tg-call")


def _skill_available() -> bool:
    return os.path.isfile(_TG_CALL) and os.access(_TG_CALL, os.X_OK)


def inline_keyboard(alert: Alert) -> dict:
    """The Execute / Paper / Skip inline keyboard for one alert.

    An alert_id that cannot ride callback_data (empty, over the
    64-byte cap) yields NO keyboard — the alert itself must still
    send; a button-build ValueError once killed the whole send.
    The id is read ONCE, guarded: a flaky/raising alert_id
    property must not mint three buttons for different alerts."""
    alert_id = _safe_attr(alert, "alert_id")
    try:
        datas = [make_callback_data(action, alert_id) for action in
                 (AlertAction.EXECUTE, AlertAction.PAPER,
                  AlertAction.SKIP)]
    except Exception:  # noqa: BLE001 — no buttons beats no alert
        return {"inline_keyboard": []}
    # Real platform colour with meaning (Bot API button style):
    # execute = success, paper = primary, skip = danger.
    return {"inline_keyboard": [[
        {"text": "✅ Execute", "style": "success",
         "callback_data": datas[0]},
        {"text": "📄 Paper", "style": "primary",
         "callback_data": datas[1]},
        {"text": "⏭ Skip", "style": "danger",
         "callback_data": datas[2]},
    ]]}


class ErrorDeduper:
    """Flood guard for error/status chatter.

    ``should_send`` returns True the first time a message key is seen,
    then False until ``window_seconds`` have passed.  Keys are the
    message's first ``key_len`` chars — a stuck condition repeats the
    same text, a new condition gets through.

    Degenerate config is sanitized, never disabling the guard:
    a NaN/negative window once meant every repeat sent (flood),
    ``key_len=0`` collapsed every error to one key (silence), and
    the key dict grew for the process life.  Keys prune past the
    window and the dict is hard-bounded."""

    _MAX_KEYS = 512

    def __init__(self, window_seconds: float = 600.0, key_len: int = 80):
        # Strict: a real finite positive number only.  ``True``
        # (a 1s window), ``"60"`` and friends are junk config,
        # not a window the caller chose.
        if isinstance(window_seconds, bool) or not isinstance(
                window_seconds, (int, float)):
            window = 600.0
        else:
            window = float(window_seconds)
        # Floor of 1s: a sub-second window is a flood guard that
        # guards nothing.  Junk/non-positive keeps the 600s
        # default; a valid small window clamps UP to the floor.
        self.window_seconds = max(1.0, window) \
            if math.isfinite(window) and window > 0 else 600.0
        if isinstance(key_len, bool) or not isinstance(key_len, int):
            key_len = 80
        self.key_len = key_len if 8 <= key_len <= 1000 else 80
        self._last: dict[str, float] = {}
        # Sends run on engine/poller/worker threads: the
        # check-set-prune sequence raced (duplicate sends, and
        # RuntimeError: dictionary changed size during the
        # prune comprehension).
        self._lock = threading.Lock()

    def should_send(self, message: str, now: float | None = None) -> bool:
        if now is None or isinstance(now, bool) or not isinstance(
                now, (int, float)) or not math.isfinite(now):
            now = time.time()
        else:
            now = float(now)
        key = (message if isinstance(message, str) else "")[:self.key_len]
        with self._lock:
            last = self._last.get(key)
            if last is not None and now < last:
                # Clock went backwards: still inside the window,
                # and ``last`` NEVER rewinds (a rewound stamp
                # once let the next repeat through early).
                return False
            if last is not None \
                    and now - last < self.window_seconds:
                return False
            self._last[key] = now
            if len(self._last) > self._MAX_KEYS:
                cutoff = now - self.window_seconds
                self._last = {k: v for k, v in self._last.items()
                              if v >= cutoff}
                while len(self._last) > self._MAX_KEYS:
                    self._last.pop(next(iter(self._last)))
            return True


#: Alert-recipient mirror prefixes (owner order 2026-12-12):
#: signals + trade lifecycle mirror; status, warnings, recaps
#: and command replies stay owner-only.  ONE predicate, used by
#: the runner's _send_alert and probed by startup preflight —
#: the 2026-12-12 bug was this rule living in one place while
#: documents/status fanned out from another.
MIRROR_PREFIXES = ("MT5 FILL", "MT5 CLOSE", "MT5 LAYER",
                   "MT5 PENDING", "MT5 BREAKEVEN", "MT5 PARTIAL",
                   "MT5 PROFIT LOCK", "MT5 PANIC", "MT5 SCALP CAP",
                   "MT5 DESK", "GOLD ·", "✅ TAKE",
                   # AlertService signal header (build_alert_text):
                   # a signal mirrors, UNKNOWN (⚪) never does.
                   "🟢 ▲ LONG", "🔴 ▼ SHORT")


def mirror_worthy(text: str, *, has_chart: bool = False) -> bool:
    """Content decides, never chart presence.

    The old ``has_chart`` bypass leaked the daily recap (which
    rides a chart PNG) to alert recipients and dropped a TAKE
    signal whose chart build failed.  ``has_chart`` stays in the
    signature for callers, deliberately unused.
    """
    del has_chart
    t = text if isinstance(text, str) else ""
    for prefix in MIRROR_PREFIXES:
        if t == prefix:
            return True
        # Boundary is the shape producers actually emit
        # (verified by grep): prefix + space (``MT5 FILL pb
        # +1 …``, ``GOLD · BUY …``, ``✅ TAKE — …``), prefix +
        # colon, or end of text.  Any other next character
        # (``MT5 FILL!``, ``MT5 FILL-``, tab) is not a lifecycle
        # line and must not mirror on a prefix resemblance.
        if t.startswith(prefix) and t[len(prefix)] in (" ", ":"):
            return True
    return False



def _markup_json(reply_markup) -> str | None:
    """Serialized reply_markup, or None when it cannot ride.

    Junk markup (unserializable, non-dict, a button whose
    callback_data exceeds Telegram's 64-byte cap or whose text
    is empty) once either crashed the send or made the API
    refuse the WHOLE message.  The message matters more than
    its buttons: invalid markup is dropped, text still sends.
    Caps: rows/buttons-per-row/total buttons/button text/url
    length/serialized size are all bounded, and a button may
    carry callback_data XOR url, never both (the API refuses
    the whole message for that too)."""
    if reply_markup is None:
        return None
    if not isinstance(reply_markup, dict):
        return None
    total_buttons = 0
    saw_keyboard = False
    for key in ("inline_keyboard", "keyboard"):
        rows = reply_markup.get(key)
        if rows is None:
            continue
        saw_keyboard = True
        if not isinstance(rows, list) or not rows \
                or len(rows) > _MAX_MARKUP_ROWS:
            return None
        for row in rows:
            if not isinstance(row, list) or not row \
                    or len(row) > _MAX_MARKUP_PER_ROW:
                return None
            total_buttons += len(row)
            if total_buttons > _MAX_MARKUP_BUTTONS:
                return None
            for btn in row:
                if not isinstance(btn, dict):
                    return None
                text = btn.get("text")
                if not isinstance(text, str) or not text.strip() \
                        or len(text) > _MAX_MARKUP_TEXT:
                    return None
                data = btn.get("callback_data")
                url = btn.get("url")
                if data is not None and url is not None:
                    return None
                if data is not None:
                    try:
                        _size = len(data.encode("utf-8")) \
                            if isinstance(data, str) else 65
                    except UnicodeEncodeError:
                        return None
                    if not isinstance(data, str) or not data \
                            or _size > 64:
                        return None
                if url is not None and (
                        not isinstance(url, str) or not url.strip()
                        or len(url) > _MAX_MARKUP_URL
                        or any(c.isspace() or not c.isprintable()
                               for c in url)):
                    return None
    if saw_keyboard and total_buttons == 0:
        return None
    try:
        serialized = json.dumps(reply_markup)
    except (TypeError, ValueError, RecursionError):
        return None
    if len(serialized.encode("utf-8", "replace")) > _MAX_MARKUP_BYTES:
        return None
    return serialized


class TelegramSender:
    def __init__(self, bot_token: str | None = None,
                 chat_id: str | None = None,
                 outbox_dir: str | Path | None = None,
                 session=None, timeout: float = 30.0,
                 max_retries: int = 3, backoff_base: float = 1.0,
                 sleeper=None):
        # Only None means "from env".  An explicit junk/blank
        # token is an explicit unconfigure — it once silently
        # fell back to the env token and sent live anyway.
        if bot_token is None:
            self.bot_token = (os.environ.get(
                "GS_TELEGRAM_BOT_TOKEN") or "").strip() or None
        elif isinstance(bot_token, str) and bot_token.strip():
            self.bot_token = bot_token.strip()
        else:
            self.bot_token = None
        _chat = chat_id if chat_id is not None else os.environ.get(
            "GS_TELEGRAM_CHAT_ID")
        # A junk chat id ("None", True, 111.0) is unconfigured —
        # sends fall to outbox instead of addressing a fake chat.
        from .commands import _valid_tg_id
        self.chat_id = _valid_tg_id(_chat)
        # Extra alert/signal recipients (owner order 2026-12-12):
        # they receive every alert and signal; command authority
        # stays owner-gated (alerts/commands.py untouched), and
        # their copies carry no Execute/Paper/Skip keyboard.
        _extra = os.environ.get("GS_TELEGRAM_ALERT_CHAT_IDS",
                                "8858363750")
        from .commands import _parse_recipient_ids
        # Deduped, order preserved, comma/semicolon/space
        # separators, negative group ids refused (see
        # _parse_recipient_ids): a repeated id in the env list
        # once mirrored every signal to that recipient once per
        # spelling (duplicate sends).
        self.extra_chat_ids = [
            v for v in _parse_recipient_ids(_extra)
            if v != self.chat_id][:_MAX_RECIPIENTS]
        # Recursion guard is THREAD-local (races lane): sends run
        # on the engine, poller and command-worker threads; a
        # shared bool made a concurrent mirrored send read the
        # first send's fan-out as its own recursion and silently
        # drop the recipient copy.
        self._fan_local = threading.local()
        self.outbox_dir = outbox.resolve_outbox(outbox_dir)
        self._session = session        # injectable for tests
        # Strict numerics: bool/str/list are junk config, not a
        # timeout the caller chose ("5" once parsed, True was a
        # 1s timeout).  Valid values clamp to sane ceilings.
        if isinstance(timeout, bool) or not isinstance(
                timeout, (int, float)) \
                or not math.isfinite(timeout) or timeout <= 0:
            self.timeout = 30.0
        else:
            self.timeout = min(300.0, float(timeout))
        if isinstance(max_retries, bool) or not isinstance(
                max_retries, int):
            self.max_retries = 3
        else:
            self.max_retries = max(0, min(10, max_retries))
        if isinstance(backoff_base, bool) or not isinstance(
                backoff_base, (int, float)) \
                or not math.isfinite(backoff_base) or backoff_base < 0:
            self.backoff_base = 1.0
        else:
            self.backoff_base = min(60.0, float(backoff_base))
        self._sleeper = sleeper if callable(sleeper) else time.sleep

    @classmethod
    def from_env(cls, **kw) -> "TelegramSender":
        return cls(**kw)

    @property
    def mode(self) -> str:
        if self.bot_token and self.chat_id:
            return "live"
        if self.chat_id and _skill_available():
            return "skill"
        return "outbox"

    # ------------------------------------------------------------- core
    def _attempt(self, url: str, data: dict, files: dict | None = None
                 ) -> tuple[bool, dict | str]:
        """One HTTP attempt.  Returns (ok, body) or (False, error).

        Errors are :class:`_AttemptError` — retryable/retry_after
        ride structurally, never parsed back out of the detail."""
        import requests

        session = self._session or requests
        try:
            if files is not None:
                resp = session.post(url, data=data, files=files,
                                    timeout=self.timeout)
            else:
                resp = session.post(url, json=data, timeout=self.timeout)
        except Exception as exc:  # network down, timeout, DNS — retryable
            # The exception string carries the request URL — with
            # the bot token in it.  Detail lands in journals and
            # owner messages; the token never rides along.
            return False, _AttemptError(
                f"{type(exc).__name__}: "
                f"{_redact(str(exc), self.bot_token)}")
        status = _safe_attr(resp, "status_code")
        if isinstance(status, str) and status.strip().isdigit():
            status = int(status.strip())
        if isinstance(status, bool) or not isinstance(status, int):
            return False, _AttemptError(
                "Telegram API response has no usable status code",
                retryable=False)
        # Content-Type is case-insensitive in name AND value, and
        # JSON may ride a +json suffix type — all three once read
        # as "not JSON", discarding a real success body.
        headers = _safe_attr(resp, "headers")
        ctype = ""
        if headers is not None:
            getter = _safe_attr(headers, "get")
            if callable(getter):
                for key in ("content-type", "Content-Type",
                            "CONTENT-TYPE"):
                    try:
                        value = getter(key, "")
                    except Exception:  # noqa: BLE001
                        value = ""
                    if isinstance(value, str) and value:
                        ctype = value
                        break
            if not ctype and isinstance(headers, dict):
                for key, value in headers.items():
                    if isinstance(key, str) \
                            and key.lower() == "content-type" \
                            and isinstance(value, str):
                        ctype = value
                        break
        media_type = ctype.split(";", 1)[0].strip().lower()
        is_json = media_type == "application/json" \
            or media_type.endswith("+json")
        body = {}
        bad_json = False
        if is_json:
            try:
                parsed = resp.json()
            except Exception:  # noqa: BLE001 — bad body, see below
                bad_json = True
            else:
                if isinstance(parsed, dict):
                    body = parsed
                else:
                    bad_json = True
        if status == 200 and (bad_json or not is_json):
            # The request reached the API and came back 200, but
            # the body cannot confirm delivery.  Retrying would
            # duplicate a message that very likely landed:
            # delivered-unconfirmed, NO retry, honest False.
            return False, _AttemptError(
                "Telegram API 200 with unparseable body — "
                "delivered-unconfirmed, not retried",
                retryable=False)
        # ok must be exactly True: ``{"ok": 1}`` / ``"true"``
        # is not a Telegram success body.
        if status == 200 and body.get("ok") is True:
            return True, body
        description = _redact(
            body.get("description", "")
            if isinstance(body.get("description", ""), str) else "",
            self.bot_token)
        if status in _FATAL_STATUS:
            return False, _AttemptError(
                f"fatal Telegram API {status}: {description}"[:200],
                retryable=False)
        if status == 429:
            wait = 1.0
            params = body.get("parameters")
            raw_wait = params.get("retry_after", 1) \
                if isinstance(params, dict) else 1
            if isinstance(raw_wait, bool) or not isinstance(
                    raw_wait, (int, float)):
                raw_wait = 1
            wait = float(raw_wait)
            # retry_after=inf/1e9 once slept the sender thread
            # forever; the wait is clamped to a sane ceiling.
            if not math.isfinite(wait):
                wait = 60.0
            wait = max(0.0, min(60.0, wait))
            return False, _AttemptError(
                f"rate-limited, retry_after={wait:.0f}s",
                retry_after=wait)
        return False, _AttemptError(
            f"Telegram API {status}: {description}"[:200])

    def _skill_attempt(self, url: str, data: dict,
                       files: dict | None = None
                       ) -> tuple[bool, dict | str]:
        """One send via the telegram skill's tg-call CLI.

        Same (ok, body) contract as :meth:`_attempt`.  File bytes are
        staged to temp files; the CLI authenticates via the vault
        surrogate, so no token ever touches this process.
        """
        import subprocess
        import tempfile

        method = url.rstrip("/").rsplit("/", 1)[-1] or "sendMessage"
        tmp_paths: list[str] = []
        try:
            cmd = [_TG_CALL, "--method", method,
                   "--data", json.dumps(data)]
            for field, (fname, content, _ctype) in (files or {}).items():
                tmp = tempfile.NamedTemporaryFile(
                    prefix="tgskill_",
                    suffix=f"_{_sanitize_filename(fname)}",
                    delete=False)
                tmp.write(content)
                tmp.close()
                tmp_paths.append(tmp.name)
                cmd += ["--file", f"{field}:{tmp.name}"]
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=self.timeout + 30, encoding="utf-8",
                                  errors="replace")
        except Exception as exc:
            return False, _AttemptError(
                f"{type(exc).__name__}: "
                f"{_redact(str(exc), self.bot_token)}")
        finally:
            for p in tmp_paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass
        stdout = proc.stdout if isinstance(proc.stdout, str) else ""
        stderr = proc.stderr if isinstance(proc.stderr, str) else ""
        try:
            body = json.loads(stdout or "{}")
            if not isinstance(body, dict):
                raise TypeError("not an object")
        except (json.JSONDecodeError, TypeError, RecursionError):
            if _safe_attr(proc, "returncode") == 0:
                # CLI exited clean but its answer is unreadable:
                # the send very likely landed — unconfirmed,
                # never retried into a duplicate.
                return False, _AttemptError(
                    "tg-call bad output — delivered-unconfirmed, "
                    f"not retried: {_redact(stdout or stderr, self.bot_token)[:150]}",
                    retryable=False)
            return False, _AttemptError(
                f"tg-call bad output: "
                f"{_redact(stdout or stderr, self.bot_token)[:150]}")
        if body.get("ok") is True:
            return True, body
        desc_raw = body.get("description") or body.get("error", "")
        desc = _redact(desc_raw if isinstance(desc_raw, str) else "",
                       self.bot_token)[:200]
        # error_code may ride as a string ("429") — coerce exact
        # digit strings; bool/float junk is no code at all.
        code = body.get("error_code", 0)
        if isinstance(code, str) and code.strip().isdigit():
            code = int(code.strip())
        if isinstance(code, bool) or not isinstance(code, int):
            code = 0
        if code in _FATAL_STATUS:
            return False, _AttemptError(
                f"fatal Telegram API {code}: {desc}", retryable=False)
        if code == 429:
            params = body.get("parameters")
            raw_wait = params.get("retry_after", 1) \
                if isinstance(params, dict) else 1
            if isinstance(raw_wait, bool) or not isinstance(
                    raw_wait, (int, float)) \
                    or not math.isfinite(raw_wait):
                raw_wait = 60 if isinstance(raw_wait, float) \
                    and not math.isfinite(raw_wait) else 1
            wait = max(0.0, min(60.0, float(raw_wait)))
            return False, _AttemptError(
                f"rate-limited, retry_after={wait:.0f}s",
                retry_after=wait)
        return False, _AttemptError(
            f"Telegram API {code or '?'}: {desc}")

    def _retry_loop(self, attempt_fn, url, data, files):
        """Shared backoff loop.  Retryable/retry_after are read
        STRUCTURALLY from the attempt error — never parsed out of
        a detail string an API description can spoof."""
        last_error = "no attempts made"
        retries = self.max_retries
        if isinstance(retries, bool) or not isinstance(retries, int):
            retries = 3
        attempts = max(0, min(10, retries)) + 1
        backoff = self.backoff_base
        if isinstance(backoff, bool) or not isinstance(
                backoff, (int, float)) or not math.isfinite(backoff) \
                or backoff < 0:
            backoff = 1.0
        for attempt in range(attempts):
            ok, info = attempt_fn(url, data, files)
            if ok:
                _result = info.get("result") \
                    if isinstance(info, dict) else None
                mid = _result.get("message_id") \
                    if isinstance(_result, dict) else None
                return True, f"ok, message_id={mid}"
            last_error = str(info)
            retryable = getattr(info, "retryable", None)
            if retryable is None:
                retryable = not last_error.startswith("fatal")
            if not retryable or attempt == attempts - 1:
                break
            wait = backoff * (2 ** attempt)
            structural = getattr(info, "retry_after", None)
            if isinstance(structural, (int, float)) \
                    and not isinstance(structural, bool) \
                    and math.isfinite(structural):
                wait = max(wait, float(structural))
            try:
                self._sleeper(max(0.0, min(60.0, wait))
                              if math.isfinite(wait) else 60.0)
            except Exception:  # noqa: BLE001,S110 — broken sleeper
                pass            # must not kill the send
        return False, f"gave up after {attempts} attempt(s): {last_error}"

    def _skill_retry(self, url: str, data: dict,
                     files: dict | None = None) -> tuple[bool, str]:
        """Retry wrapper around :meth:`_skill_attempt`, same contract."""
        return self._retry_loop(self._skill_attempt, url, data, files)

    def _post_with_retry(self, url: str, data: dict,
                         files: dict | None = None) -> tuple[bool, str]:
        """POST with backoff.  Returns (delivered, detail)."""
        if self.mode == "skill":
            return self._skill_retry(url, data, files)
        return self._retry_loop(self._attempt, url, data, files)

    def _target_chat(self, chat_id):
        """Explicit target canonicalized; junk target = None.

        A junk explicit target (``"None"``, 0, ``111.0``, huge)
        REFUSES — it once rerouted to the owner chat, so a
        mis-addressed recipient/group message landed in the
        owner's DM claiming to be targeted delivery.  Callers
        turn None into an honest non-delivery."""
        if chat_id is None:
            return self.chat_id
        from .commands import _valid_tg_id
        return _valid_tg_id(chat_id)

    def _junk_target(self, chat_id) -> SendResult | None:
        """Refusal result for a junk explicit target, else None."""
        if chat_id is not None and self._target_chat(chat_id) is None:
            return SendResult(
                "telegram", False, self.mode,
                f"invalid explicit chat_id {str(chat_id)[:32]!r} — "
                "refused, not rerouted to the owner chat")
        return None

    # ------------------------------------------------------------- API

    def _recipients(self) -> list:
        """Extra recipients, re-normalized at fan-out time:
        deduped, owner excluded, junk dropped, capped — even if
        ``extra_chat_ids`` was mutated after construction."""
        raw = _safe_attr(self, "extra_chat_ids")
        if not isinstance(raw, (list, tuple)):
            return []
        from .commands import _valid_tg_id
        out: list = []
        for value in raw:
            valid = _valid_tg_id(value)
            # Recipients are positive user ids only (no groups).
            if valid is None or valid.startswith("-") \
                    or valid == self.chat_id or valid in out:
                continue
            out.append(valid)
            if len(out) >= _MAX_RECIPIENTS:
                break
        return out

    def _fan_out(self, primary_result, method_name, *args, **kwargs):
        """Mirror an alert/signal to extra recipients.

        Primary (owner) result is the contract; extra copies are
        best-effort, keyboard-stripped, and never change the
        returned result.  Guard flag stops fallback recursion
        (photo -> text) from double-sending to extras.

        Fan-out happens ONLY on primary success (owner leg
        delivered): a failed/partial owner send once still
        mirrored, so the recipient got a signal the owner never
        saw — the exact inversion of the mirror's purpose."""
        if _safe_attr(primary_result, "delivered") is not True:
            return primary_result
        if getattr(self._fan_local, 'active', False):
            return primary_result
        recipients = self._recipients()
        if not recipients or self.mode == "outbox":
            return primary_result
        self._fan_local.active = True
        try:
            for extra in recipients:
                kw = dict(kwargs)
                kw.pop("reply_markup", None)
                kw["chat_id"] = extra
                try:
                    getattr(self, f"_primary_{method_name}")(
                        *args, **kw)
                except Exception:  # noqa: BLE001 - extra copy is
                    pass           # best-effort, never sinks owner
        finally:
            self._fan_local.active = False
        return primary_result

    def send_text(self, text: str, *, silent: bool = False,
                  reply_markup: dict | None = None,
                  mirror: bool = False,
                  chat_id: str | None = None) -> SendResult:
        # mirror=True only for alerts/signals (owner order
        # 2026-12-12): command replies, status, summaries are
        # owner-only and never reach alert recipients.  Strict
        # ``is True`` on every send verb: a truthy junk mirror
        # (1, "yes") from a duck-typed caller must not fan out.
        # chat_id targets ONE chat (a command reply goes back to
        # the chat that asked — the alert recipient's /start
        # welcome included); an explicit target never fans out.
        result = self._primary_send_text(
            text, silent=silent, reply_markup=reply_markup,
            chat_id=chat_id)
        if mirror is not True or chat_id is not None:
            return result
        return self._fan_out(result, "send_text", text,
                             silent=silent)

    def send_document(self, path: str | Path, *,
                      caption: str | None = None,
                      reply_markup: dict | None = None,
                      mirror: bool = False,
                      chat_id: str | None = None) -> SendResult:
        result = self._primary_send_document(
            path, caption=caption, reply_markup=reply_markup,
            chat_id=chat_id)
        if mirror is not True or chat_id is not None:
            return result
        return self._fan_out(result, "send_document", path,
                             caption=caption)

    def send_photo(self, png: bytes, caption: str | None = None, *,
                   filename: str = "chart.png",
                   reply_markup: dict | None = None,
                   mirror: bool = False,
                   chat_id: str | None = None) -> SendResult:
        result = self._primary_send_photo(
            png, caption, filename=filename,
            reply_markup=reply_markup, chat_id=chat_id)
        if mirror is not True or chat_id is not None:
            return result
        return self._fan_out(result, "send_photo", png, caption,
                             filename=filename)

    def send(self, alert: Alert) -> SendResult:
        # Alert keyboard (Execute/Paper/Skip) is owner-only: extra
        # recipients get the chart + thesis as a photo, no buttons.
        # The recipient copy is gated by mirror_worthy like every
        # other verb — send() once fanned ANY alert text (recap,
        # warning) to recipients, bypassing the mirror scope.
        text = _safe_attr(alert, "text")
        if alert is None or text is None:
            return SendResult(
                "telegram", False, self.mode,
                f"invalid alert {type(alert).__name__} — "
                "nothing to send")
        result = self._primary_send(alert)
        # Mirror ONLY when the owner leg delivered (see _fan_out).
        if _safe_attr(result, "delivered") is not True:
            return result
        if getattr(self._fan_local, 'active', False):
            return result
        recipients = self._recipients()
        if not recipients or self.mode == "outbox":
            return result
        if not mirror_worthy(text if isinstance(text, str) else ""):
            return result
        chart = _safe_attr(alert, "chart_png", b"")
        filename = _sanitize_filename(
            f"{_safe_attr(alert, 'alert_id', 'alert')}.png")
        self._fan_local.active = True
        try:
            for extra in recipients:
                try:
                    self._primary_send_photo(
                        chart,
                        text if isinstance(text, str) else "",
                        filename=filename,
                        chat_id=extra)
                except Exception:  # noqa: BLE001 - best-effort copy
                    pass
        finally:
            self._fan_local.active = False
        return result

    def _primary_send_text(self, text: str, *, silent: bool = False,
                  reply_markup: dict | None = None,
                  chat_id: str | None = None) -> SendResult:
        """A text message (position updates, summaries, errors).

        ``silent`` maps to Telegram's ``disable_notification`` — the
        phone doesn't buzz for routine chatter, only for things that
        need a human.

        Long text is NEVER truncated: it renders through the house
        markup standard (:mod:`goldenswing.alerts.markup` — HTML
        parse_mode, bold section headers, expandable detail quotes)
        and splits losslessly at section boundaries into as many
        messages as it needs.  The reply markup rides the LAST part,
        under the complete message.  ``delivered`` only when every
        part was accepted.
        """
        _junk = self._junk_target(chat_id)
        if _junk is not None:
            return _junk
        from .markup import _clean_text, render_messages
        if not isinstance(text, str) or not _clean_text(text).strip():
            # Empty text once rode to the API and came back a fatal
            # 400 (or, in fakes, "delivered"); refuse honestly here.
            # Text of only unsendable characters (lone surrogates,
            # C0 controls) cleans to empty — same refusal, never a
            # fabricated delivery of an empty part.
            return SendResult("telegram", False, self.mode,
                              "empty text — nothing to send")
        silent = silent is True
        if self.mode == "outbox":
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                "text not queued (outbox is for chart alerts)")
        if len(text) > _MAX_TEXT_CHARS:
            return SendResult(
                "telegram", False, "live",
                f"text too long: {len(text)} chars exceeds the "
                f"{_MAX_TEXT_PARTS}-part send cap — refused, "
                "nothing sent")
        parts = render_messages(text)
        if len(parts) > _MAX_TEXT_PARTS:
            # Refuse BEFORE the first part: a 100-message flood
            # (or a partial send the mirror then skips) is worse
            # than one honest refusal.
            return SendResult(
                "telegram", False, "live",
                f"text renders to {len(parts)} parts, over the "
                f"{_MAX_TEXT_PARTS}-part send cap — refused, "
                "nothing sent")
        for idx, part in enumerate(parts):
            payload: dict = {"chat_id": self._target_chat(chat_id),
                             "text": part,
                             "parse_mode": "HTML",
                             "disable_notification": silent}
            if reply_markup is not None and idx == len(parts) - 1:
                _mj = _markup_json(reply_markup)
                if _mj is not None:
                    payload["reply_markup"] = _mj
            ok, detail = self._post_with_retry(
                _API_MESSAGE.format(token=self.bot_token), payload)
            if not ok:
                return SendResult(
                    "telegram", False, "live",
                    f"part {idx + 1}/{len(parts)} failed: {detail}")
        if len(parts) > 1:
            return SendResult("telegram", True, "live",
                              f"sent ({len(parts)} parts)")
        return SendResult("telegram", True, "live", detail)

    def _primary_send_document(self, path: str | Path, *,
                      caption: str | None = None,
                      reply_markup: dict | None = None,
                      chat_id: str | None = None) -> SendResult:
        """Send a file as a Telegram document (reports, the journal DB).

        Same retry/backoff contract as the other sends.  Bot API limit
        is 50MB per document — larger files are refused up front with
        an honest message rather than a doomed upload.
        """
        _junk = self._junk_target(chat_id)
        if _junk is not None:
            return _junk
        from pathlib import Path as _Path
        if not isinstance(path, (str, _Path)) or not str(path):
            return SendResult("telegram", False, self.mode,
                              f"document path invalid: {path!r}")
        p = _Path(path)
        if self.mode == "outbox":
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                f"document {p.name} not sent")
        if not p.is_file():
            return SendResult("telegram", False, "live",
                              f"document not found: {p}")
        size_mb = p.stat().st_size / 1e6
        if size_mb > _DOCUMENT_LIMIT_MB:
            return SendResult(
                "telegram", False, "live",
                f"{p.name} is {size_mb:.1f}MB — over Telegram's "
                f"{_DOCUMENT_LIMIT_MB}MB bot document limit")
        from .markup import caption_parts
        cap_html, cap_overflow = caption_parts(caption if isinstance(caption, str) else "")
        data: dict = {"chat_id": self._target_chat(chat_id),
                      "disable_notification": True}
        if cap_html:
            data["caption"] = cap_html
            data["parse_mode"] = "HTML"
        if reply_markup is not None:
            _mj = _markup_json(reply_markup)
            if _mj is not None:
                data["reply_markup"] = _mj
        with p.open("rb") as fh:
            content = fh.read()
        ok, detail = self._post_with_retry(
            _API_DOCUMENT.format(token=self.bot_token), data,
            files={"document": (_sanitize_filename(
                                    p.name, "document.bin"), content,
                                "application/octet-stream")})
        if ok and cap_overflow:
            # The caption did not fit the caption limit: the file
            # went bare and the FULL text follows as messages —
            # captions are never sliced.
            text_res = self._primary_send_text(
                cap_overflow, chat_id=chat_id)
            if not text_res.delivered:
                return SendResult(
                    "telegram", False, "live",
                    f"sendDocument {p.name}: {detail}; caption text "
                    f"follow-up failed: {text_res.detail}")
            return SendResult(
                "telegram", True, "live",
                f"sendDocument {p.name}: {detail}; caption delivered "
                f"as follow-up text")
        return SendResult("telegram", ok, "live",
                          f"sendDocument {p.name}: {detail}")

    def _primary_send_photo(self, png: bytes, caption: str | None = None, *,
                   filename: str = "chart.png",
                   reply_markup: dict | None = None,
                   chat_id: str | None = None) -> SendResult:
        """Send raw PNG bytes as a Telegram photo (MT5 signal/fill charts).

        Same retry/backoff contract as the other sends.  A photo that
        will not send falls back to the caption as a text message, so
        the thesis still arrives when the chart doesn't.
        ``reply_markup`` rides the photo when given (the /desk card
        carries its nav keyboard, like a document does).
        """
        _junk = self._junk_target(chat_id)
        if _junk is not None:
            return _junk
        if not isinstance(png, (bytes, bytearray, memoryview)) \
                or not png:
            # No photo bytes: the caption is the message (same
            # fallback as a refused photo), never a junk upload.
            if isinstance(caption, str) and caption.strip():
                return self._primary_send_text(
                    caption, reply_markup=reply_markup,
                    chat_id=chat_id)
            return SendResult("telegram", False, self.mode,
                              "empty photo and no caption — "
                              "nothing to send")
        png = bytes(png)
        filename = _sanitize_filename(filename)
        if len(png) > _PHOTO_LIMIT_BYTES:
            # Over Telegram's 10MB sendPhoto limit: fall back to
            # the caption text BEFORE any doomed upload, keeping
            # the owner's reply_markup on the fallback.
            if isinstance(caption, str) and caption.strip():
                text_res = self._primary_send_text(
                    caption, reply_markup=reply_markup,
                    chat_id=chat_id)
                return SendResult(
                    "telegram", text_res.delivered, self.mode,
                    f"photo {len(png) / 1e6:.1f}MB over the 10MB "
                    f"sendPhoto limit; text fallback "
                    f"{'sent' if text_res.delivered else 'failed'}: "
                    f"{text_res.detail}")
            return SendResult(
                "telegram", False, self.mode,
                f"photo {len(png) / 1e6:.1f}MB over the 10MB "
                "sendPhoto limit and no caption — nothing sent")
        if self.mode == "outbox":
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                "photo not queued (outbox is for chart alerts)")
        from .markup import caption_parts
        cap_html, cap_overflow = caption_parts(caption if isinstance(caption, str) else "")
        data: dict = {"chat_id": self._target_chat(chat_id),
                      "caption": cap_html}
        if cap_html:
            data["parse_mode"] = "HTML"
        if reply_markup is not None:
            _mj = _markup_json(reply_markup)
            if _mj is not None:
                data["reply_markup"] = _mj
        ok, detail = self._post_with_retry(
            _API_PHOTO.format(token=self.bot_token),
            data=data,
            files={"photo": (filename, png, "image/png")})
        if ok:
            if cap_overflow:
                text_res = self._primary_send_text(
                cap_overflow, chat_id=chat_id)
                if not text_res.delivered:
                    return SendResult(
                        "telegram", False, "live",
                        f"sendPhoto {detail}; caption text "
                        f"follow-up failed: {text_res.detail}")
                return SendResult(
                    "telegram", True, "live",
                    f"sendPhoto {detail}; caption delivered as "
                    "follow-up text")
            return SendResult("telegram", True, "live",
                              f"sendPhoto {detail}")
        # Fallback preserves the owner's reply_markup — the
        # buttons matter most when the chart did not arrive.
        # (Mirror copies arrive here with markup already stripped.)
        text_res = self._primary_send_text(
                caption or "", reply_markup=reply_markup,
                chat_id=chat_id)
        return SendResult(
            "telegram", text_res.delivered, "live",
            f"photo failed ({detail}); text fallback "
            f"{'sent' if text_res.delivered else 'failed'}: "
            f"{text_res.detail}")

    def _primary_send(self, alert: Alert) -> SendResult:
        text = _safe_attr(alert, "text")
        if alert is None or text is None:
            return SendResult(
                "telegram", False, self.mode,
                f"invalid alert {type(alert).__name__} — "
                "nothing to send")
        _text = text if isinstance(text, str) else ""
        if self.mode == "outbox":
            # Junk/conflicting alerts are an honest non-delivery,
            # never a crash out of send() — the outbox contract
            # raises, the sender contract reports.
            try:
                paths = outbox.write_alert(
                    self.outbox_dir, alert, "telegram")
            except Exception as exc:  # noqa: BLE001
                try:
                    detail = str(exc)
                except Exception:  # noqa: BLE001
                    detail = ""
                return SendResult(
                    "telegram", False, "outbox",
                    "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                    f"outbox write failed: {type(exc).__name__}: "
                    f"{_redact(detail, self.bot_token)}")
            if not paths:
                # Identical duplicate already on disk: say so,
                # never a blank "wrote ".
                safe_id = _sanitize_filename(
                    f"{_safe_attr(alert, 'alert_id', 'alert')}",
                    "alert")
                return SendResult(
                    "telegram", False, "outbox",
                    "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                    f"already in outbox ({safe_id})")
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — wrote "
                + ", ".join(p.name for p in paths))
        from .markup import caption_parts
        chart = _safe_attr(alert, "chart_png")
        _kb = inline_keyboard(alert)
        keyboard = _kb if _kb.get("inline_keyboard") else None
        if not isinstance(chart, (bytes, bytearray, memoryview)) \
                or not chart:
            return self._primary_send_text(
                _text, reply_markup=keyboard)
        chart = bytes(chart)
        if len(chart) > _PHOTO_LIMIT_BYTES:
            # Pre-upload fallback, owner keyboard preserved.
            text_res = self._primary_send_text(
                _text, reply_markup=keyboard)
            return SendResult(
                "telegram", text_res.delivered, "live",
                f"chart {len(chart) / 1e6:.1f}MB over the 10MB "
                f"sendPhoto limit; text fallback "
                f"{'sent' if text_res.delivered else 'failed'}: "
                f"{text_res.detail}")
        cap_html, cap_overflow = caption_parts(_text)
        data: dict = {"chat_id": self.chat_id, "caption": cap_html}
        if keyboard is not None:
            data["reply_markup"] = json.dumps(keyboard)
        if cap_html:
            data["parse_mode"] = "HTML"
        filename = _sanitize_filename(
            f"{_safe_attr(alert, 'alert_id', 'alert')}.png")
        ok, detail = self._post_with_retry(
            _API_PHOTO.format(token=self.bot_token),
            data=data,
            files={"photo": (filename, chart, "image/png")})
        if ok:
            if cap_overflow:
                text_res = self._primary_send_text(cap_overflow)
                if not text_res.delivered:
                    return SendResult(
                        "telegram", False, "live",
                        f"sendPhoto {detail}; caption text "
                        f"follow-up failed: {text_res.detail}")
                return SendResult(
                    "telegram", True, "live",
                    f"sendPhoto {detail}; caption delivered as "
                    "follow-up text")
            return SendResult("telegram", True, "live",
                              f"sendPhoto {detail}")
        # Photo refused — the thesis still matters more than the
        # chart, and the owner keyboard rides the fallback text.
        text_res = self._primary_send_text(
            _text, reply_markup=keyboard)
        return SendResult(
            "telegram", text_res.delivered, "live",
            f"photo failed ({detail}); text fallback "
            f"{'sent' if text_res.delivered else 'failed'}: "
            f"{text_res.detail}")
