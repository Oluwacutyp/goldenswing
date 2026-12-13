"""Telegram sender — Bot API sendPhoto/sendMessage + inline buttons, over HTTPS.

Configuration (environment):

- ``GS_TELEGRAM_BOT_TOKEN`` — bot token from BotFather
- ``GS_TELEGRAM_CHAT_ID``   — destination chat id (the owner)
- ``GS_TELEGRAM_ALERT_CHAT_IDS`` — extra alert/signal recipients,
  comma-separated; they receive alerts and signals only, never
  command authority (owner gate unchanged).  Default includes
  8858363750 (owner order 2026-12-12).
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
import os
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
    """The Execute / Paper / Skip inline keyboard for one alert."""
    # Real platform colour with meaning (Bot API button style):
    # execute = success, paper = primary, skip = danger.
    return {"inline_keyboard": [[
        {"text": "✅ Execute", "style": "success",
         "callback_data": make_callback_data(AlertAction.EXECUTE,
                                             alert.alert_id)},
        {"text": "📄 Paper", "style": "primary",
         "callback_data": make_callback_data(AlertAction.PAPER,
                                             alert.alert_id)},
        {"text": "⏭ Skip", "style": "danger",
         "callback_data": make_callback_data(AlertAction.SKIP,
                                             alert.alert_id)},
    ]]}


class ErrorDeduper:
    """Flood guard for error/status chatter.

    ``should_send`` returns True the first time a message key is seen,
    then False until ``window_seconds`` have passed.  Keys are the
    message's first ``key_len`` chars — a stuck condition repeats the
    same text, a new condition gets through.
    """

    def __init__(self, window_seconds: float = 600.0, key_len: int = 80):
        self.window_seconds = float(window_seconds)
        self.key_len = int(key_len)
        self._last: dict[str, float] = {}

    def should_send(self, message: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        key = (message or "")[:self.key_len]
        last = self._last.get(key)
        if last is not None and now - last < self.window_seconds:
            return False
        self._last[key] = now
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
                   "MT5 DESK", "GOLD ·", "✅ TAKE")


def mirror_worthy(text: str, *, has_chart: bool = False) -> bool:
    """Content decides, never chart presence.

    The old ``has_chart`` bypass leaked the daily recap (which
    rides a chart PNG) to alert recipients and dropped a TAKE
    signal whose chart build failed.  ``has_chart`` stays in the
    signature for callers, deliberately unused.
    """
    del has_chart
    t = text or ""
    for prefix in MIRROR_PREFIXES:
        if t == prefix:
            return True
        if t.startswith(prefix) and not t[len(prefix)].isalnum():
            return True
    return False


class TelegramSender:
    def __init__(self, bot_token: str | None = None,
                 chat_id: str | None = None,
                 outbox_dir: str | Path | None = None,
                 session=None, timeout: float = 30.0,
                 max_retries: int = 3, backoff_base: float = 1.0,
                 sleeper=None):
        self.bot_token = bot_token or os.environ.get(
            "GS_TELEGRAM_BOT_TOKEN") or None
        self.chat_id = chat_id or os.environ.get(
            "GS_TELEGRAM_CHAT_ID") or None
        # Extra alert/signal recipients (owner order 2026-12-12):
        # they receive every alert and signal; command authority
        # stays owner-gated (alerts/commands.py untouched), and
        # their copies carry no Execute/Paper/Skip keyboard.
        _extra = os.environ.get("GS_TELEGRAM_ALERT_CHAT_IDS",
                                "8858363750")
        self.extra_chat_ids = [
            c.strip() for c in str(_extra).split(",")
            if c.strip() and c.strip() != str(self.chat_id)]
        # Recursion guard is THREAD-local (races lane): sends run
        # on the engine, poller and command-worker threads; a
        # shared bool made a concurrent mirrored send read the
        # first send's fan-out as its own recursion and silently
        # drop the recipient copy.
        self._fan_local = threading.local()
        self.outbox_dir = outbox.resolve_outbox(outbox_dir)
        self._session = session        # injectable for tests
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = float(backoff_base)
        self._sleeper = sleeper or time.sleep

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
        """One HTTP attempt.  Returns (ok, body) or (False, error)."""
        import requests

        session = self._session or requests
        try:
            if files is not None:
                resp = session.post(url, data=data, files=files,
                                    timeout=self.timeout)
            else:
                resp = session.post(url, json=data, timeout=self.timeout)
            ctype = resp.headers.get("content-type", "") if hasattr(
                resp, "headers") else ""
            body = resp.json() if ctype.startswith("application/json") \
                else {}
            if resp.status_code == 200 and body.get("ok"):
                return True, body
            if resp.status_code in _FATAL_STATUS:
                return False, (f"fatal Telegram API {resp.status_code}: "
                               f"{body.get('description', '')}"[:200])
            if resp.status_code == 429:
                wait = 1.0
                try:
                    wait = float(body.get("parameters", {})
                                 .get("retry_after", 1))
                except (TypeError, ValueError):
                    pass
                return False, f"rate-limited, retry_after={wait:.0f}s"
            return False, (f"Telegram API {resp.status_code}: "
                           f"{body.get('description', '')}"[:200])
        except Exception as exc:  # network down, timeout, DNS — retryable
            return False, f"{type(exc).__name__}: {exc}"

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
                    prefix="tgskill_", suffix=f"_{fname}", delete=False)
                tmp.write(content)
                tmp.close()
                tmp_paths.append(tmp.name)
                cmd += ["--file", f"{field}:{tmp.name}"]
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=self.timeout + 30)
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        finally:
            for p in tmp_paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass
        try:
            body = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            return False, (f"tg-call bad output: "
                           f"{(proc.stdout or proc.stderr)[:150]}")
        if body.get("ok"):
            return True, body
        desc = str(body.get("description") or body.get("error", ""))[:200]
        code = body.get("error_code", 0)
        if code in _FATAL_STATUS:
            return False, f"fatal Telegram API {code}: {desc}"
        if code == 429:
            return False, "rate-limited, retry_after=1s"
        return False, f"Telegram API {code or '?'}: {desc}"

    def _skill_retry(self, url: str, data: dict,
                     files: dict | None = None) -> tuple[bool, str]:
        """Retry wrapper around :meth:`_skill_attempt`, same contract."""
        last_error = "no attempts made"
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            ok, info = self._skill_attempt(url, data, files)
            if ok:
                mid = info.get("result", {}).get("message_id") \
                    if isinstance(info, dict) else None
                return True, f"ok, message_id={mid}"
            last_error = str(info)
            retryable = not last_error.startswith("fatal")
            if not retryable or attempt == attempts - 1:
                break
            wait = self.backoff_base * (2 ** attempt)
            if "retry_after=" in last_error:
                try:
                    wait = max(wait, float(
                        last_error.split("retry_after=")[1].split("s")[0]))
                except (ValueError, IndexError):
                    pass
            self._sleeper(wait)
        return False, f"gave up after {attempts} attempt(s): {last_error}"

    def _post_with_retry(self, url: str, data: dict,
                         files: dict | None = None) -> tuple[bool, str]:
        """POST with backoff.  Returns (delivered, detail)."""
        if self.mode == "skill":
            return self._skill_retry(url, data, files)
        last_error = "no attempts made"
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            ok, info = self._attempt(url, data, files)
            if ok:
                mid = info.get("result", {}).get("message_id") \
                    if isinstance(info, dict) else None
                return True, f"ok, message_id={mid}"
            last_error = str(info)
            retryable = not last_error.startswith("fatal")
            if not retryable or attempt == attempts - 1:
                break
            wait = self.backoff_base * (2 ** attempt)
            if "retry_after=" in last_error:
                try:
                    wait = max(wait, float(
                        last_error.split("retry_after=")[1].split("s")[0]))
                except (ValueError, IndexError):
                    pass
            self._sleeper(wait)
        return False, f"gave up after {attempts} attempt(s): {last_error}"

    # ------------------------------------------------------------- API

    def _fan_out(self, primary_result, method_name, *args, **kwargs):
        """Mirror an alert/signal to extra recipients.

        Primary (owner) result is the contract; extra copies are
        best-effort, keyboard-stripped, and never change the
        returned result.  Guard flag stops fallback recursion
        (photo -> text) from double-sending to extras.
        """
        if getattr(self._fan_local, 'active', False) or not self.extra_chat_ids:
            return primary_result
        if self.mode == "outbox":
            return primary_result
        self._fan_local.active = True
        try:
            for extra in self.extra_chat_ids:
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
        # owner-only and never reach alert recipients.
        # chat_id targets ONE chat (a command reply goes back to
        # the chat that asked — the alert recipient's /start
        # welcome included); an explicit target never fans out.
        result = self._primary_send_text(
            text, silent=silent, reply_markup=reply_markup,
            chat_id=chat_id)
        if not mirror or chat_id is not None:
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
        if not mirror or chat_id is not None:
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
        if not mirror or chat_id is not None:
            return result
        return self._fan_out(result, "send_photo", png, caption,
                             filename=filename)

    def send(self, alert: Alert) -> SendResult:
        # Alert keyboard (Execute/Paper/Skip) is owner-only: extra
        # recipients get the chart + thesis as a photo, no buttons.
        result = self._primary_send(alert)
        if getattr(self._fan_local, 'active', False) or not self.extra_chat_ids:
            return result
        if self.mode == "outbox":
            return result
        self._fan_local.active = True
        try:
            for extra in self.extra_chat_ids:
                try:
                    self._primary_send_photo(
                        alert.chart_png, alert.text,
                        filename=f"{alert.alert_id}.png",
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
        from .markup import render_messages
        if self.mode == "outbox":
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                "text not queued (outbox is for chart alerts)")
        parts = render_messages(text)
        for idx, part in enumerate(parts):
            payload: dict = {"chat_id": chat_id or self.chat_id,
                             "text": part,
                             "parse_mode": "HTML",
                             "disable_notification": silent}
            if reply_markup is not None and idx == len(parts) - 1:
                payload["reply_markup"] = json.dumps(reply_markup)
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
        from pathlib import Path as _Path
        p = _Path(path)
        if self.mode == "outbox":
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                f"document {p.name} not sent")
        if not p.exists():
            return SendResult("telegram", False, "live",
                              f"document not found: {p}")
        size_mb = p.stat().st_size / 1e6
        if size_mb > _DOCUMENT_LIMIT_MB:
            return SendResult(
                "telegram", False, "live",
                f"{p.name} is {size_mb:.1f}MB — over Telegram's "
                f"{_DOCUMENT_LIMIT_MB}MB bot document limit")
        from .markup import caption_parts
        cap_html, cap_overflow = caption_parts(caption or "")
        data: dict = {"chat_id": chat_id or self.chat_id,
                      "disable_notification": True}
        if cap_html:
            data["caption"] = cap_html
            data["parse_mode"] = "HTML"
        if reply_markup is not None:
            data["reply_markup"] = json.dumps(reply_markup)
        with p.open("rb") as fh:
            content = fh.read()
        ok, detail = self._post_with_retry(
            _API_DOCUMENT.format(token=self.bot_token), data,
            files={"document": (p.name, content,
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
        if self.mode == "outbox":
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — "
                "photo not queued (outbox is for chart alerts)")
        from .markup import caption_parts
        cap_html, cap_overflow = caption_parts(caption or "")
        data: dict = {"chat_id": chat_id or self.chat_id,
                      "caption": cap_html}
        if cap_html:
            data["parse_mode"] = "HTML"
        if reply_markup is not None:
            data["reply_markup"] = json.dumps(reply_markup)
        ok, detail = self._post_with_retry(
            _API_PHOTO.format(token=self.bot_token),
            data=data,
            files={"photo": (filename, png, "image/png")})
        if ok:
            if cap_overflow:
                text_res = self._primary_send_text(
                cap_overflow, chat_id=chat_id)
                return SendResult(
                    "telegram", text_res.delivered, "live",
                    f"sendPhoto {detail}; caption delivered as "
                    f"follow-up text "
                    f"({'sent' if text_res.delivered else 'failed'})")
            return SendResult("telegram", True, "live",
                              f"sendPhoto {detail}")
        text_res = self._primary_send_text(
                caption or "", chat_id=chat_id)
        return SendResult(
            "telegram", text_res.delivered, "live",
            f"photo failed ({detail}); text fallback "
            f"{'sent' if text_res.delivered else 'failed'}: "
            f"{text_res.detail}")

    def _primary_send(self, alert: Alert) -> SendResult:
        if self.mode == "outbox":
            paths = outbox.write_alert(self.outbox_dir, alert, "telegram")
            return SendResult(
                "telegram", False, "outbox",
                "no GS_TELEGRAM_BOT_TOKEN/GS_TELEGRAM_CHAT_ID — wrote "
                + ", ".join(p.name for p in paths))
        from .markup import caption_parts
        cap_html, cap_overflow = caption_parts(alert.text)
        data: dict = {"chat_id": self.chat_id, "caption": cap_html,
                      "reply_markup": json.dumps(inline_keyboard(alert))}
        if cap_html:
            data["parse_mode"] = "HTML"
        ok, detail = self._post_with_retry(
            _API_PHOTO.format(token=self.bot_token),
            data=data,
            files={"photo": (f"{alert.alert_id}.png", alert.chart_png,
                             "image/png")})
        if ok:
            if cap_overflow:
                text_res = self._primary_send_text(
                cap_overflow)
                return SendResult(
                    "telegram", text_res.delivered, "live",
                    f"sendPhoto {detail}; caption delivered as "
                    f"follow-up text "
                    f"({'sent' if text_res.delivered else 'failed'})")
            return SendResult("telegram", True, "live",
                              f"sendPhoto {detail}")
        # Photo refused — the thesis still matters more than the chart.
        text_res = self.send_text(alert.text)
        return SendResult(
            "telegram", text_res.delivered, "live",
            f"photo failed ({detail}); text fallback "
            f"{'sent' if text_res.delivered else 'failed'}: "
            f"{text_res.detail}")
