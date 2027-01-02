"""Full-engine backtest: the WHOLE GoldenSwing MT5 engine as ONE system.

Runs the real ``MT5Runner`` (same class the EC2 engine runs) over
historical bars through a simulated broker/feed.  This is NOT a
per-playbook backtest stitched together, and it is NOT the
``mtf_hierarchy`` verdict audit (which evaluates the hierarchy verdict
per H1 bar without playbooks, gates, orders, or management).  Here the
live signal path runs end to end: playbook signals -> hierarchy /
confluence gate -> order selection -> tick management -> exits.

METHOD (what is real engine code, what is simulation)
-----------------------------------------------------
REAL engine code: MT5Runner, every registered playbook (the
registry in execution/playbook_registry.py — derived, never
hand-counted here), hierarchy/live_setup,
confluence gate, RiskGuards, cost gate, margin + shield, entry gates,
MacroTrend sizing, tick manager (partials / profit-lock / Chandelier /
panic / time exit), pending lifecycle + score decay, DXY context,
reasoning + study packages, journal.  The runner cannot tell it is
not live: it reads ticks, bars, account state, and fills from the
simulated feed/executor through the same interfaces the live MT5
feed/executor implement.

SIMULATION (documented, not hidden):
- Bars: OANDA H1/M15/M5 CSVs (same files the hierarchy audit used);
  H4/D1/W1/MN1 resampled from H1, M30 from M15, ALL open-stamped
  (the MT5-native convention the live feed serves).  DXY H1 from
  data/DOLLAR_H1_2y.csv via the feed's bars_for.
- Ticks: 4 per M5 bar, at +0s (open), +120s (high), +240s (low),
  +299s (close).  Intrabar path is approximated in fixed OHLC order:
  a level inside the bar is crossed at its high/low tick; if both
  SL and TP sit inside one M5 bar, the TP-side tick comes first in
  tick order.  Trigger detection is therefore M5-close granularity
  at best (a level touched mid-M5-bar but not at its high/low tick
  is missed -- impossible by construction, since high/low ticks ARE
  the bar extremes).
- Fills: market orders fill at the current tick mid (zero slippage
  model); pending LIMIT/STOP fill at their level when the tick price
  crosses it.  Exits book at the FIRST TICK beyond the level (the
  runner records the close at the tick price, not the level) --
  the standard tick-sim convention, and the same rule for SL (via
  the tick manager) and TP (via the sim's broker-side TP + reconcile).
- Spread: constant 0.20 (the Exness demo minimum).  The cost gate
  therefore sees a fixed spread; real spread varies.
- Account: $10,000 starting balance, 1% risk/trade (engine default),
  leverage 500 for margin math.  No broker stop-out simulation --
  the runner's margin check + shield are the binding constraint.
- Wall clock: the engine's wall-clock logic (entry-gate cooldowns /
  dedup TTL, RiskGuards day/week windows) runs on SIM time:
  time.time is patched to the current tick time and the guards'
  today function is pointed at the sim date.  Confirm timeouts use
  time.monotonic (unpatchable) -- see the confirmation handling
  below.  Datetime.now (journal record labels) stays real time.
- Confirmation: the Golden Swing Confirm ceremony was removed
  (survey 4.2) — a Golden Swing order places immediately through
  the normal order path, exactly like any other base order.  There
  is no confirm timeout to simulate.
- News pause: DISABLED (news_pause_enabled=False).  The news module
  fetches ForexFactory "this week"; applying this week's calendar
  to Apr-Oct bars would be wrong, and no historical calendar source
  exists.  The news feature is unit-tested separately; its fetcher
  is wired to raise here so any accidental fetch fails loudly.
- Ladder: OFF (engine default, opt-in).  Scalp cap: OFF (engine
  default -- the playbook audit found no live scalp playbook).
- Golden Swing: UNTESTABLE on this window (see the report) -- W1
  needs 200 weekly bars (~3.8y) and MN1 200 monthly bars (~16.7y)
  for EMA200; the CSVs hold ~104 W1 / ~24 MN1 bars, so W1/MN1 bias
  is NEUTRAL throughout and alignment never reaches Golden Swing.
  Sizing therefore runs at 1.0x / 0.5x (conflict) only.
- Reconcile every tick (reconcile_every_ticks=1, not the live 20):
  exits are recorded at the first tick beyond the level instead of
  up to 25 sim-minutes late.  Live reconcile runs every 20 ticks
  (~5s real time); the backtest equivalent is every tick.

DATA WINDOW: production = intersection of the gold frames
(2026-04-01 -> 2026-10-12); warmup = everything before
(2024-10-01 -> 2026-04-01).  Same OANDA files as the audit.

ACCOUNTING: journal close records book the REMAINDER's per-unit R
(partials bank R that never appears in a close record), so the
report reconstructs per-ticket total R/$ fraction-weighted.
Max drawdown attributes each ticket's full R to its close time
(partials banked earlier in reality).
total_R = sum(partial_R * partial_vol/total_vol) + close_R *
(remaining_vol/total_vol), and likewise for $.  Open-at-end
positions are mark-to-market (not counted in totals).

Usage:
  cd ~/workspace/goldenswing && .venv/bin/python scripts/backtest_full_engine.py [--max-ticks N] [--out DIR] [--days N] [--only-playbook NAME] [--notify-telegram]
Paper only.  No live trading, no network (news fetcher raises) — except
``--notify-telegram``, which sends the result to Telegram on completion.

--days N: backtest only the most recent N days of the dataset
  (default: whole window).  Warmup bars before the window are still
  served, so indicators are not cold-started.  Telegram /backtest
  defaults to 30 days, capped at 90.
--only-playbook NAME: run with only that registered playbook
  enabled (any name in the registry; there is no shadow tier —
  every registered playbook executes).  An unregistered name is
  refused.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.execution.executor import (  # noqa: E402
    AccountState,
    OrderResult,
    PendingOrder,
    Position,
)
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.learning import TradeJournal  # noqa: E402
from goldenswing.execution.risk import gold_spec  # noqa: E402
from goldenswing.live.macrotrend import compute_macrotrend  # noqa: E402
from goldenswing.live.news import NewsCalendar  # noqa: E402

DATA_DIR = REPO_ROOT / "data"
START_BALANCE = 10_000.0

#: Backtest feed files. These ship with the repo (force-added despite
#: ``data/*.csv`` in .gitignore) so an EC2 ``git pull`` has the feed.
#: Never run the backtest without them — see missing_backtest_data().
BACKTEST_CSVS = (
    "OANDA_XAU_USD_H1_20241001_20261012.csv",
    "OANDA_XAU_USD_M15_20241001_20261012.csv",
    "OANDA_XAU_USD_M5_20260401_20261012.csv",
    "DOLLAR_H1_2y.csv",
)

#: Distinct exit code for missing feed data (2 = arg validation).
BACKTEST_MISSING_DATA_EXIT = 3

BACKTEST_DATA_MISSING_MSG = (
    "Backtest data missing: {missing}. On EC2: git pull origin main "
    "(CSVs ship with the repo), or run /harvest. "
    "Do not run backtest without feed.")



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

class _BasisJournal(TradeJournal):
    """Engine journal stamping close records (the R rows)
    with the registered basis at append, before the hash
    chain seals them. Opens/notes/signals are non-trade
    records and stay unstamped. Live run_mt5 journals
    never get this class: replay provenance only."""

    def append(self, record):
        if type(record) is not dict:
            # A dict subclass would bypass the stamp
            # while TradeJournal accepts it: refuse.
            raise TypeError(
                "journal record is not a plain dict: "
                "refusing an unstamppable record")
        text = record.get("text")
        if record.get("type") == "close" or (
                record.get("type") == "note"
                and type(text) is str and (
                    " partial close " in text
                    and "(banked " in text
                    or text.startswith("mt5 close: ticket ")
                    and text.rstrip().endswith("R)"))):
            # Partial-close notes bank R that never
            # appears in a close record; mt5 close
            # notes carry (+xR): both are R rows.
            record = _reg_basis.stamp_registry_row(
                "backtest_full_engine.py", record)
        return super().append(record)



def missing_backtest_data(data_dir: Path | None = None) -> list[str]:
    """Names of backtest CSVs absent from ``data_dir`` (default DATA_DIR)."""
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    # A symlinked/FIFO feed file is not the shipped CSV: stale
    # cache redirected in, or a FIFO that blocks the load.
    import stat as _stat
    def _present(name):
        p = base / name
        return not p.is_symlink() and p.exists() \
            and _stat.S_ISREG(p.lstat().st_mode)
    return [name for name in BACKTEST_CSVS if not _present(name)]


_SECRET_KEY_PARTS = (
    "token", "secret", "password", "passwd", "passphrase",
    "apikey", "accesskey", "authorization", "auth",
    "credential", "privatekey", "bearer", "cookie", "session",
    "jwt", "signature", "otp", "pwd")


def _secret_key_name(key) -> bool:
    text = "".join(ch for ch in str(key).casefold()
                   if ch.isalnum())
    return any(part in text for part in _SECRET_KEY_PARTS)


_SECRET_TEXT_RE = re.compile(
    r"(?i)[A-Za-z0-9_-]*?(?:token|secret|password|passwd|"
    r"passphrase|pwd|api[-_]?key|access[-_]?key|"
    r"private[-_]?key|authorization|auth|credential|cookie|"
    r"session|jwt|signature|otp)[A-Za-z0-9_-]*"
    r"\s*[\"']?\s*[:=]\s*[\"']?(?:(?:Basic|Bearer)\s+)?[^\s\"',}]+"
    r"|\b(?:Bearer|Basic)\s+\S+"
    r"|\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@"
    r"|\b(?:token|secret|password|passwd|passphrase|"
    r"api[-_ ]?key|access[-_ ]?key|private[-_ ]?key|"
    r"credential|session|cookie)\s+is\s+\S+"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}")


def _redact_secret_text(text) -> str:
    return _SECRET_TEXT_RE.sub("[redacted]", str(text))


def _json_safe(obj, _seen=None, _depth=0):
    """Strict-JSON copy: non-finite/lying/Decimal/set values
    become None or plain, cycles/depth bombs become None —
    never NaN/Infinity tokens or a RecursionError at write."""
    if _depth > 50:
        return None
    if type(obj) is bool:
        return obj
    # Real numpy scalars only: a class NAMED float64/int64
    # claiming another value booked its claim (scripts9a).
    if type(obj) is int or (type(obj).__module__ == "numpy"
                            and type(obj).__name__ in (
                                "int64", "int32", "uint64")):
        v = int(obj.item()) if type(obj) is not int else obj
        return v if abs(v) <= 10 ** 15 else None
    if type(obj) is float or (type(obj).__module__ == "numpy"
                              and type(obj).__name__ in (
                                  "float64", "float32")):
        v = float(obj.item()) if type(obj) is not float else obj
        return v if math.isfinite(v) else None
    if type(obj) is str:
        return obj
    if type(obj) is dict:
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        out = {}
        for k, v in obj.items():
            key = str(k)[:128]
            if key in out:
                continue  # truncation collision: first wins
            if _secret_key_name(key):
                out[key] = "[redacted]"
                continue
            out[key] = _json_safe(v, _seen, _depth + 1)
        _seen.discard(id(obj))
        return out
    if type(obj) in (list, tuple, set, frozenset):
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        items = sorted(obj, key=repr) if type(obj) in (
            set, frozenset) else obj
        out = [_json_safe(v, _seen, _depth + 1) for v in items]
        _seen.discard(id(obj))
        return out
    return None


def _out_refusal(out: Path) -> str | None:
    """A reused --out carried the previous run's journal/risk/KILL
    state into this run (stale trades analysed as fresh, a latched
    kill switch silently halting the engine).  Refuse a non-empty
    out dir; a fresh subdir is the operator's explicit choice."""
    if str(out).strip() in ("", "-", "."):
        return "--out must not be blank or '-': refusing"
    if out.is_symlink() or any(a.is_symlink()
                               for a in out.parents):
        # A symlinked --out (or ancestor) silently redirected
        # the whole run's journal/risk/results writes.
        return f"--out {out} is a symlink: refusing to write through it"
    if out.exists() and not out.is_dir():
        return f"--out {out} exists and is not a directory"
    if out.is_dir() and any(out.iterdir()):
        return (f"--out {out} is not empty: refusing to reuse a "
                f"previous run's journal/risk/KILL state; "
                f"pick a fresh directory")
    return None
LEVERAGE = 500.0
SPREAD = 0.20
CONTRACT = 100.0  # 1 lot = 100 oz


# ------------------------------------------------------- telegram notify
# Second-terminal runs (e.g. a 365-day backtest) finish long after the
# owner stopped watching the terminal.  ``--notify-telegram`` sends the
# Septorch-style summary + results.json via the Bot API when the run
# completes — success or failure.  Stdlib urllib only, no new deps.
# Credentials come from the same env the live runner uses; the token is
# never printed, never logged, and never embedded in an error string
# (Bot API URLs contain the token, so error paths report status +
# description only).  Notify failure never marks the backtest failed.
_TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
_TELEGRAM_MESSAGE_LIMIT = 4096
_TELEGRAM_DOCUMENT_LIMIT_BYTES = 50_000_000  # Bot API sendDocument limit
_NOTIFY_ENV_MISSING = ("Telegram notify skipped: GS_TELEGRAM_BOT_TOKEN / "
                       "GS_TELEGRAM_CHAT_ID not set")

#: Last run's notify context, for the main() failure path.
_LAST_NOTIFY: dict = {}


def _progress_bar(rate: float, width: int = 10) -> str:
    if type(rate) not in (int, float) or not math.isfinite(rate):
        return "░" * width
    filled = max(0, min(width, round(float(rate) * width)))
    return "▓" * filled + "░" * (width - filled)


def format_notify_message(report: dict | None, out_dir, *, error=None,
                          error_tail: str = "") -> str:
    """Septorch-style Telegram summary for a finished backtest."""
    if error is not None or report is None:
        lines = ["❌ Backtest failed", "",
                 f"📁 out: `{out_dir}`"]
        if error is not None:
            lines.append(
                f"error: `{_redact_secret_text(error)[:300]}`")
        if error_tail:
            lines += ["", "last lines:",
                      _redact_secret_text(error_tail)[-1500:]]
        lines += ["",
                  "The run itself errored, not the engine. "
                  "Re-run with /backtest or the script."]
        return "\n".join(lines)
    window = report.get("window", {}) or {}
    trades = report.get("trades", {}) or {}
    per_pb = report.get("per_playbook", {}) or {}
    if not isinstance(window, dict):
        window = {}
    if not isinstance(trades, dict):
        trades = {}
    if not isinstance(per_pb, dict):
        per_pb = {}
    # Lying report numbers render n/a, never nan/inf/150%/∞:
    # a Telegram summary is a measured claim to the owner.
    def num(src, key, fmt, lo=None, hi=None, cap=1e12):
        v = src.get(key)
        if type(v) not in (int, float) or not math.isfinite(v) \
                or abs(v) > cap or (lo is not None and v < lo) \
                or (hi is not None and v > hi):
            return "n/a"
        return format(v, fmt)
    def count(src, key):
        v = src.get(key)
        return str(v) if type(v) is int and 0 <= v <= 10 ** 9 \
            else "n/a"
    def clean(v):
        return " ".join(
            _redact_secret_text(v).splitlines()
        ).replace("`", "'")[:80]
    win_rate = trades.get("win_rate")
    pb_txt = clean(window.get("only_playbook") or "all executing")
    lines = [
        "📊 Backtest done — whole engine",
        _reg_basis.basis_line("backtest_full_engine.py"),
        "",
        (f"period: `{clean(window.get('start', '?'))}` → "
         f"`{clean(window.get('end_open', '?'))}` · "
         f"days `{clean(window.get('days_requested', '?'))}` · "
         f"playbooks `{pb_txt}` · "
         f"ticks `{count(window, 'ticks')}`"),
        "",
        "📈 Trades",
        (f"closed: `{count(trades, 'closed')}` · "
         f"open at end: `{count(trades, 'open_at_end')}` "
         f"(unrealized "
         f"`{num(trades, 'open_at_end_unrealized_r', '+.2f')}R`, "
         f"not in totals)"),
        (f"win rate: {_progress_bar(win_rate)} "
         f"{num(trades, 'win_rate', '.2%', 0.0, 1.0)}"),
        (f"total: `{num(trades, 'total_r', '+.2f')}R` · "
         f"`${num(trades, 'total_dollar', '+,.2f')}` · "
         f"avg `{num(trades, 'avg_r', '+.3f')}R` · "
         f"PF `{num(trades, 'profit_factor', '.3f', 0.0)}` · "
         f"MaxDD `{num(trades, 'max_drawdown_r', '.2f', 0.0)}R`"),
        "",
        "🎯 Per-Playbook",
    ]
    if per_pb:
        for name in sorted(per_pb, key=lambda n: clean(n)):
            d = per_pb[name] if isinstance(per_pb[name], dict) else {}
            lines.append(
                f"  🎯 `{clean(name)}`: {count(d, 'trades')} trades, "
                f"`{num(d, 'total_r', '+.2f')}R` · "
                f"`${num(d, 'total_dollar', '+,.2f')}`")
    else:
        lines.append("  ➖ (none) — no closed trades")
    lines += [
        "",
        f"📁 out: `{clean(out_dir)}`",
        "➡️ Next: drop results.json back to Muse for review",
        "",
        ("⚠️ Limits: sim ticks, zero slippage, spread 0.20 "
         "constant, resampled HTF, Golden Swing untestable, "
         "news pause off."),
    ]
    return "\n".join(lines)


def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def _strict_json_obj(raw: bytes) -> dict:
    """Bot API reply, strict (scripts7a): duplicate keys
    ({"ok": false, "ok": true}) read last-wins as sent, and
    NaN/1e999 constants parsed as measurements."""
    def _no_dup(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(k)
            obj[k] = v
        return obj

    def _reject(token):
        raise ValueError(token)

    def _bounded(token):
        v = float(token)
        if not math.isfinite(v):
            raise ValueError("non-finite JSON number")
        return v

    def _bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("JSON integer too large")
        return int(token)

    parsed = _no_lone_surrogates(json.loads(raw.decode("utf-8") or "{}",
                        object_pairs_hook=_no_dup,
                        parse_constant=_reject,
                        parse_float=_bounded,
                        parse_int=_bounded_int))
    return parsed if type(parsed) is dict else {}


def _telegram_post(token: str, method: str, *, json_payload: dict | None = None,
                   raw_body: bytes | None = None,
                   content_type: str | None = None,
                   opener=None, timeout: float = 30.0) -> tuple[bool, str]:
    """One Bot API POST.  Returns (ok, detail) — never includes the
    token (it lives in the URL) in any error string."""
    url = _TELEGRAM_API.format(token=token, method=method)
    if json_payload is not None:
        body = json.dumps(json_payload).encode("utf-8")
        ctype = "application/json"
    else:
        body = raw_body or b""
        ctype = content_type or "application/octet-stream"
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": ctype},
                                 method="POST")
    opener = opener or urllib.request.build_opener()
    def _clean(text) -> str:
        # The token lives in the URL: an error echoing it (or
        # the API description naming it) must not log it.
        # Redact BEFORE truncating: truncate-first left a
        # partial token when it straddled the cut (scripts8a).
        out = str(text)
        if token:
            out = out.replace(token, "[redacted]")
        return out[:200]

    try:
        with opener.open(req, timeout=timeout) as resp:
            parsed = _strict_json_obj(resp.read())
    except urllib.error.HTTPError as exc:
        try:
            parsed = _strict_json_obj(exc.read())
        except Exception:
            parsed = {}
        return False, (f"Telegram API {exc.code}: "
                       f"{_clean(parsed.get('description', ''))}")
    except Exception as exc:  # noqa: BLE001 — network down, timeout, DNS
        return False, _clean(f"{type(exc).__name__}: {exc}")
    if parsed.get("ok") is True:
        result = parsed.get("result")
        mid = result.get("message_id") \
            if type(result) is dict else None
        return True, f"ok, message_id={mid}"
    return False, (f"Telegram API: "
                   f"{_clean(parsed.get('description', ''))}")


def send_telegram_text(token: str, chat_id, text: str, *,
                        opener=None) -> tuple[bool, str]:
    """sendMessage, truncated to Telegram's 4096-char limit."""
    if len(text) > _TELEGRAM_MESSAGE_LIMIT:
        text = text[:_TELEGRAM_MESSAGE_LIMIT - 1] + "…"
    return _telegram_post(token, "sendMessage",
                          json_payload={"chat_id": chat_id, "text": text,
                                        "disable_notification": False},
                          opener=opener)


def send_telegram_document(token: str, chat_id, path, caption: str, *,
                           opener=None,
                           limit_bytes: int = _TELEGRAM_DOCUMENT_LIMIT_BYTES
                           ) -> tuple[bool, str]:
    """sendDocument via stdlib multipart.  Files over the Bot API limit
    are refused up front with an honest message, never a doomed upload."""
    p = Path(path)
    if not p.exists():
        return False, f"document not found: {p.name}"
    size = p.stat().st_size
    if size > limit_bytes:
        return False, (f"{p.name} is {size / 1e6:.1f}MB — over Telegram's "
                       f"50MB bot document limit")
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []

    def _field(name: str, value: str) -> None:
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(f'Content-Disposition: form-data; name="{name}"'
                     f"\r\n\r\n".encode())
        parts.append(f"{value}\r\n".encode())

    _field("chat_id", str(chat_id))
    _field("caption", caption[:1023] + "…" if len(caption) > 1024 else caption)
    _field("disable_notification", "true")
    parts.append(f"--{boundary}\r\n".encode())
    parts.append(
        f'Content-Disposition: form-data; name="document"; '
        f'filename="{p.name}"\r\n'.encode())
    parts.append(b"Content-Type: application/json\r\n\r\n")
    parts.append(p.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return _telegram_post(
        token, "sendDocument", raw_body=b"".join(parts),
        content_type=f"multipart/form-data; boundary={boundary}",
        opener=opener)


def notify_telegram(report: dict | None, out_dir, *, error=None,
                    error_tail: str = "", opener=None) -> str:
    """Send the backtest result to Telegram.  Never raises; returns a
    one-line status.  Notify failure never marks the backtest failed."""
    try:
        token = os.environ.get("GS_TELEGRAM_BOT_TOKEN")
        chat_id = os.environ.get("GS_TELEGRAM_CHAT_ID")
        if not token or not chat_id:
            return _NOTIFY_ENV_MISSING
        text = format_notify_message(report, out_dir, error=error,
                                     error_tail=error_tail)
        doc_note = ""
        results = Path(out_dir) / "results.json"
        if error is None and report is not None and results.exists():
            size = results.stat().st_size
            if size > _TELEGRAM_DOCUMENT_LIMIT_BYTES:
                doc_note = (
                    f"\n📁 results.json is {size / 1e6:.1f}MB — over "
                    f"Telegram's 50MB bot document limit, on EC2 at "
                    f"`{results}`.")
        ok, detail = send_telegram_text(token, chat_id, text + doc_note,
                                      opener=opener)
        if not ok:
            return f"Telegram notify failed (sendMessage): {detail}"
        if error is not None or report is None:
            return f"Telegram notify sent (failure report): {detail}"
        if not results.exists():
            return ("Telegram notify sent (summary only, no "
                    f"results.json): {detail}")
        if doc_note:
            return ("Telegram notify sent (summary only, results.json "
                    f"too large): {detail}")
        days = (report.get("window", {}) or {}).get("days_requested", "?")
        closed = (report.get("trades", {}) or {}).get("closed", 0)
        caption = (f"📊 Backtest results — {days} days — {closed} closed "
                   f"trades — drop back to Muse for review\n"
                   + _reg_basis.basis_line(
                       "backtest_full_engine.py"))
        ok2, detail2 = send_telegram_document(token, chat_id, results,
                                               caption, opener=opener)
        if not ok2:
            return f"Telegram notify sent (summary), document failed: {detail2}"
        return (f"Telegram notify sent (summary + results.json): {detail2}")
    except Exception as exc:  # noqa: BLE001 — notify must never crash
        # Type only: the exception text can carry the token URL.
        return f"Telegram notify failed: {type(exc).__name__}"



# ------------------------------------------------------------------ clock
class SimClock:
    """Mutable sim time; time.time is patched to it during the run."""

    def __init__(self) -> None:
        self.now = pd.Timestamp("2026-04-01", tz="UTC")

    def now_ts(self) -> float:
        return float(self.now.timestamp())

    def now_dt(self) -> datetime:
        return self.now.to_pydatetime()

    def now_date(self) -> date:
        # The guards' day is the NY trading day; injecting the
        # sim UTC date reintroduced the mid-session roll the
        # monday2 lane removed (dayroll lane).
        from goldenswing.live.market_hours import trading_day
        return trading_day(self.now.to_pydatetime()) \
            or self.now.date()


# ------------------------------------------------------------------- data
def _load_csv(path: Path) -> pd.DataFrame:
    """Feed bars, validated.  Corrupt bars (NaN/duplicate/
    non-positive/high<low) used to tick through the sim and
    print a results report as if measured; an empty file
    crashed on index[0]."""
    import stat as _stat
    _p = Path(path)
    _abs = _p if _p.is_absolute() else Path.cwd() / _p
    if _p.is_symlink() or any(
            a.is_symlink() for a in _abs.parents) \
            or not _stat.S_ISREG(_p.lstat().st_mode) \
            or _p.lstat().st_nlink > 1:
        raise ValueError(f"{path.name}: not a regular file")
    with open(path, encoding="utf-8") as _fh:
        _header = _fh.readline().strip().split(",")
    if len(_header) != len(set(_header)):
        raise ValueError(f"{path.name}: duplicate columns")
    df = pd.read_csv(path)
    ts_col = "ts" if "ts" in df.columns else "Datetime"
    if ts_col not in df.columns:
        raise ValueError(f"{path.name}: no ts/Datetime column")
    missing = [c for c in ("open", "high", "low", "close")
               if c not in df.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    df = df.rename(columns={ts_col: "timestamp"})
    if df["timestamp"].dtype.kind in "fiu" or not df[
            "timestamp"].astype(str).str.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}"
            r"(:[0-9]{2}(\.[0-9]+)?)?(Z|[+-][0-9]{2}:?[0-9]{2})?)?"
            ).all():
        # Numeric epoch read as 1970 bars; slash dates parse
        # to a window the export never named (scripts9a).
        raise ValueError(f"{path.name}: non-ISO timestamps")
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True,
                                     errors="coerce")
    if df["timestamp"].isna().any():
        raise ValueError(f"{path.name}: unparseable timestamps")
    df = df.set_index("timestamp")  # shuffled export refuses
    if df.empty:
        raise ValueError(f"{path.name}: no bars")
    if df.index.has_duplicates:
        raise ValueError(f"{path.name}: duplicate timestamps")
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "volume" not in df.columns:
        df["volume"] = 0.0
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    df = df[["open", "high", "low", "close", "volume"]]
    if not np.isfinite(df.to_numpy(dtype=float)).all():
        raise ValueError(f"{path.name}: non-finite OHLCV values")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError(f"{path.name}: non-positive prices")
    if (df["high"] < df["low"]).any() or (df["volume"] < 0).any():
        raise ValueError(f"{path.name}: high<low or negative volume")
    if (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any():
        raise ValueError(f"{path.name}: open/close outside high/low")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{path.name}: timestamps not increasing")
    from datetime import timedelta as _td
    if len(df) and df.index[-1].to_pydatetime() > \
            datetime.now(timezone.utc) + _td(days=1):
        raise ValueError(f"{path.name}: future-stamped bars")
    return df


def _resample_open(df: pd.DataFrame, key: pd.DatetimeIndex) -> pd.DataFrame:
    tmp = df.copy()
    tmp["__key"] = key
    agg = tmp.groupby("__key").agg(
        open=("open", "first"), high=("high", "max"),
        low=("low", "min"), close=("close", "last"),
        volume=("volume", "sum"))
    agg.index = pd.DatetimeIndex(agg.index, tz="UTC")
    agg = agg.sort_index()
    agg["real_volume"] = 0.0
    agg["spread"] = SPREAD
    return agg


def _resample(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    # Duplicate/shuffled/tz-naive bars aggregated into HTF
    # bars that never happened in that order (scripts9a);
    # the caller's frame is never mutated (copy below).
    if not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None or df.index.hasnans \
            or df.index.has_duplicates \
            or not df.index.is_monotonic_increasing:
        raise ValueError("resample frame is not a clean "
                         "UTC timeline")
    idx = df.index
    if tf == "H4":
        key = idx.floor("4h")
    elif tf == "D1":
        key = idx.floor("D")
    elif tf == "M30":
        key = idx.floor("30min")
    elif tf == "W1":
        key = idx.normalize() - pd.to_timedelta(idx.weekday, unit="D")
    elif tf == "MN1":
        key = pd.DatetimeIndex(
            [t.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
             for t in idx], tz="UTC")
    else:
        raise ValueError(f"no resample rule for {tf}")
    return _resample_open(df, key)


def _with_feed_cols(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["real_volume"] = 0.0
    out["spread"] = SPREAD
    return out


# ------------------------------------------------------------------ broker
class SimBroker:
    """Simulated broker: positions, resting pendings, margin, equity.

    TP closes are broker-side (the tick manager has no TP action);
    SL closes are left to the tick manager's stop_hit.  Pending fills
    and TP closes settle lazily on every positions()/pending_orders()
    / place_order() / account_state() call, against the last tick
    price -- the runner only ever observes the broker through those
    calls, so settlement timing matches observation timing.
    """

    def __init__(self, *, balance: float = START_BALANCE,
                 leverage: float = LEVERAGE) -> None:
        if type(balance) not in (int, float) \
                or not math.isfinite(balance) or balance < 0 \
                or type(leverage) not in (int, float) \
                or not math.isfinite(leverage) or leverage <= 0:
            raise ValueError(
                "sim broker balance/leverage must be finite, "
                "balance >= 0, leverage > 0")
        self.balance = float(balance)
        self.leverage = float(leverage)
        self.positions: dict[int, Position] = {}
        self.pendings: dict[int, PendingOrder] = {}
        self.last_price: float = 0.0
        self.last_time: pd.Timestamp | None = None
        self._ticket = 1000
        self.tp_closes: list[dict] = []

    def _next_ticket(self) -> int:
        self._ticket += 1
        return self._ticket

    # ------------------------------------------------------------ settle
    def settle(self) -> None:
        if type(self.last_price) not in (int, float) \
                or not math.isfinite(self.last_price) \
                or self.last_price <= 0:
            return
        price = self.last_price
        # Pending fills: price crossed the trigger level.
        for ticket, po in list(self.pendings.items()):
            if po.kind == "limit":
                hit = price <= po.price if po.direction > 0 \
                    else price >= po.price
            else:  # stop
                hit = price >= po.price if po.direction > 0 \
                    else price <= po.price
            if not hit:
                continue
            del self.pendings[ticket]
            self.positions[ticket] = Position(
                ticket=ticket, symbol=po.symbol, direction=po.direction,
                volume=po.volume, entry_price=float(po.price),
                sl=po.sl, tp=po.tp, magic=po.magic,
                alert_id=po.alert_id, open_time=self.last_time,
                risk_money=0.0)
        # Broker-side TP closes (SL is the tick manager's job).
        for ticket, pos in list(self.positions.items()):
            if pos.tp is None:
                continue
            hit = price >= pos.tp if pos.direction > 0 \
                else price <= pos.tp
            if not hit:
                continue
            del self.positions[ticket]
            pnl = pos.direction * (pos.tp - pos.entry_price) \
                * pos.volume * CONTRACT
            self.balance += pnl
            self.tp_closes.append({"ticket": ticket, "tp": pos.tp,
                                    "price": price})

    # ------------------------------------------------------------ account
    def account(self) -> dict:
        self.settle()
        floating = 0.0
        used = 0.0
        for pos in self.positions.values():
            floating += pos.direction * (self.last_price - pos.entry_price) \
                * pos.volume * CONTRACT
            used += pos.volume * CONTRACT * pos.entry_price / self.leverage
        equity = self.balance + floating
        return {"trade_mode": 0, "balance": self.balance,
                "equity": equity, "margin": used,
                "free_margin": equity - used, "login": 0,
                "currency": "USD"}

    def margin_for(self, volume: float, price: float) -> float:
        return volume * CONTRACT * price / self.leverage

# ------------------------------------------------------------------- feed
class SimFeed:
    """MT5Feed-shaped simulated feed over precomputed frames."""

    def __init__(self, broker: SimBroker, frames: dict[str, pd.DataFrame],
                 dxy: pd.DataFrame, window_start: pd.Timestamp,
                 ticks: list[dict]) -> None:
        self.broker = broker
        self.frames = frames
        self.dxy = dxy
        self.window_start = window_start
        self._ticks = ticks
        self._tick_idx = 0
        self.cfg = SimpleNamespace(symbol="XAUUSD", symbol_explicit=True)
        self._sim_now = window_start

    # ------------------------------------------------------------ iface
    def connect(self):
        return True, "sim connected"

    def account_state(self) -> dict:
        return self.broker.account()

    _TF_MINUTES = (("M1", 1), ("M5", 5), ("M15", 15),
                   ("M30", 30), ("H1", 60), ("H4", 240),
                   ("D1", 1440), ("W1", 10080), ("MN1", 43200))

    def warm_start_all(self) -> dict[str, pd.DataFrame]:
        # Closed bars only: a bar opening before the window but
        # closing inside it is forming at window start — its
        # close is future information in the warmup.
        out = {}
        for tf, frame in self.frames.items():
            mins = dict(self._TF_MINUTES).get(tf, 60)
            cutoff = self.window_start - pd.Timedelta(minutes=mins)
            out[tf] = frame[frame.index <= cutoff].copy()
        return out

    def fetch_new_all(self, cursors) -> dict[str, pd.DataFrame]:
        # Vectorized closed-bar filter (mirror of MT5Feed._closed_only).
        # A per-timestamp Python loop here cost ~0.7s/call (12M calls
        # over 200 ticks) and would make the full run take ~40h.
        out = {}
        now = self._sim_now
        for tf, frame in self.frames.items():
            cur = (cursors or {}).get(tf)
            sub = frame if cur is None else frame[frame.index > cur]
            if len(sub) == 0:
                out[tf] = sub
                continue
            if tf == "W1":
                monday = now.normalize() - pd.Timedelta(days=now.weekday())
                out[tf] = sub[sub.index < monday].copy()
            elif tf == "MN1":
                month_start = now.replace(
                    day=1, hour=0, minute=0, second=0, microsecond=0,
                    nanosecond=0)
                out[tf] = sub[sub.index < month_start].copy()
            else:
                tf_min = {"M1": 1, "M5": 5, "M15": 15, "M30": 30,
                          "H1": 60, "H4": 240, "D1": 1440}[tf]
                cutoff = now - pd.Timedelta(minutes=tf_min)
                out[tf] = sub[sub.index <= cutoff].copy()
        return out

    def bars_for(self, symbol: str, tf: str, count: int) -> pd.DataFrame:
        if symbol in ("DXYm", "DXY"):
            frame = self.dxy
        elif symbol in ("XAUUSD",):
            frame = self.frames.get("H1")
        else:
            raise RuntimeError(
                f"symbol_select({symbol}) failed — not carried")
        if frame is None:
            raise RuntimeError(f"no frame for {symbol}")
        if type(count) is not int or count <= 0:
            raise RuntimeError("bars_for count must be positive")
        # H1 bars are open-stamped: index <= now includes the
        # FORMING bar whose close has not happened (lookahead).
        cutoff = self._sim_now - pd.Timedelta(minutes=60)
        sub = frame[frame.index <= cutoff]
        return sub.tail(count).copy()

    def tick(self) -> dict | None:
        if self._tick_idx >= len(self._ticks):
            return None
        tick = self._ticks[self._tick_idx]
        self._tick_idx += 1
        self._sim_now = pd.Timestamp(tick["time"])
        self.broker.last_price = float(tick["mid"])
        self.broker.last_time = self._sim_now
        return tick

    def order_margin(self, *, volume: float, price: float,
                     direction: int) -> float | None:
        return self.broker.margin_for(float(volume), float(price))

    def poll_status(self) -> dict:
        return {"ok": True, "reason": None}

    def market_open(self) -> tuple[bool, str]:
        """COMEX gold hours (same rule as the paper feed's
        market_closed_now): Sun 22:00 UTC - Fri 21:00 UTC, daily
        break 21:00-22:00 UTC."""
        now = self._sim_now
        wd, hr = now.weekday(), now.hour
        if wd == 5:
            return False, "Saturday"
        if wd == 6 and hr < 22:
            return False, "Sunday before open"
        if wd == 4 and hr >= 21:
            return False, "Friday after close"
        if hr == 21:
            return False, "daily break"
        return True, ""


# --------------------------------------------------------------- executor
class SimExecutor:
    """Executor-shaped simulated broker (same contract as Executor)."""

    def __init__(self, broker: SimBroker) -> None:
        self.broker = broker
        self.spec = gold_spec()

    def connect(self, **kw):
        return True, "sim connected"

    def account_state(self) -> AccountState:
        acct = self.broker.account()
        return AccountState(balance=acct["balance"], equity=acct["equity"],
                            free_margin=acct["free_margin"])

    def symbol_spec(self, symbol: str):
        return self.spec

    def positions(self, symbol=None):
        self.broker.settle()
        return [p for p in self.broker.positions.values()
                if symbol is None or p.symbol == symbol]

    def pending_orders(self, symbol=None):
        self.broker.settle()
        return [p for p in self.broker.pendings.values()
                if symbol is None or p.symbol == symbol]

    @staticmethod
    def _plain(v):
        return float(v) if type(v) in (int, float) \
            and math.isfinite(v) else None

    def place_order(self, request) -> OrderResult:
        self.broker.settle()
        # Degenerate geometry must refuse like a broker, never
        # book: direction 0/bool, negative/NaN volume, stop or
        # target on the wrong side, junk symbol/kind, or a
        # duplicate alert_id double-booking one signal.
        def refuse(msg):
            return OrderResult(False, message=msg)
        kind = getattr(request, "order_kind", None)
        symbol = getattr(request, "symbol", None)
        direction = getattr(request, "direction", None)
        volume = self._plain(getattr(request, "volume", None))
        sl = self._plain(getattr(request, "stop_loss", None))
        tp_raw = getattr(request, "take_profit", None)
        tp = self._plain(tp_raw) if tp_raw else None
        magic = getattr(request, "magic", 0)
        alert_id = getattr(request, "alert_id", "")
        if kind not in ("market", "limit", "stop"):
            return refuse(f"unknown order_kind {kind!r}")
        if not isinstance(symbol, str) or not symbol \
                or any(not (c.isascii() and (c.isalnum()
                        or c in "._-")) for c in symbol):
            return refuse(f"junk symbol {symbol!r}")
        if type(direction) is not int or direction not in (1, -1):
            return refuse(f"junk direction {direction!r}")
        if volume is None or volume <= 0 or volume > 1000:
            return refuse(f"junk volume {volume!r}")
        if sl is None or sl <= 0 or (tp_raw and tp is None) \
                or (tp is not None and tp <= 0):
            return refuse("junk stop/target")
        if type(magic) is not int:
            return refuse("junk magic")
        if alert_id:
            live = list(self.broker.positions.values()) \
                + list(self.broker.pendings.values())
            if any(getattr(o, "alert_id", None) == alert_id
                   for o in live):
                return refuse(f"duplicate alert_id {alert_id!r}")
        if kind == "market":
            fill = self._plain(self.broker.last_price)
            if fill is None or fill <= 0:
                return refuse("no live price for market fill")
            entry = fill
        else:
            entry = self._plain(getattr(request, "order_price", 0)) \
                or self._plain(getattr(request, "entry_ref", 0))
            if entry is None or entry <= 0:
                return refuse("junk pending price")
        if (sl - entry) * direction >= 0:
            return refuse("stop on wrong side of entry")
        if tp is not None and (tp - entry) * direction <= 0:
            return refuse("target on wrong side of entry")
        ticket = self.broker._next_ticket()
        if kind == "market":
            self.broker.positions[ticket] = Position(
                ticket=ticket, symbol=symbol, direction=direction,
                volume=volume, entry_price=entry, sl=sl, tp=tp,
                magic=magic, alert_id=alert_id,
                open_time=self.broker.last_time, risk_money=0.0)
            return OrderResult(True, ticket=ticket, price=entry,
                               volume=volume)
        self.broker.pendings[ticket] = PendingOrder(
            ticket=ticket, symbol=symbol, kind=kind,
            direction=direction, price=entry, volume=volume,
            sl=sl, tp=tp, magic=magic, alert_id=alert_id)
        return OrderResult(True, ticket=ticket, price=entry,
                           volume=volume)

    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        if type(ticket) is not int:
            return OrderResult(False, message="junk ticket")
        pos = self.broker.positions.get(ticket)
        if pos is None:
            return OrderResult(False, ticket=ticket,
                               message="unknown ticket")
        sl_v = self._plain(sl)
        tp_v = self._plain(tp) if tp is not None else None
        if sl_v is None or sl_v <= 0 \
                or (tp is not None and (tp_v is None or tp_v <= 0)):
            return OrderResult(False, ticket=ticket,
                               message="junk stop/target")
        pos.sl = sl_v
        if tp is not None:
            pos.tp = tp_v
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        if type(ticket) is not int:
            return OrderResult(False, message="junk ticket")
        pos = self.broker.positions.get(ticket)
        if pos is None:
            # Idempotent: already closed (e.g. TP settled) -- the
            # runner's stop_hit path checks positions() first, so
            # this is a race guard, not a fabricated success.
            return OrderResult(True, ticket=ticket,
                               message="already closed")
        vol = self._plain(volume) if volume is not None \
            else pos.volume
        if vol is None or vol <= 0:
            return OrderResult(False, ticket=ticket,
                               message="junk close volume")
        price = self._plain(self.broker.last_price)
        if price is None or price <= 0:
            return OrderResult(False, ticket=ticket,
                               message="no live price to close at")
        vol = min(vol, pos.volume)
        pnl = pos.direction * (price - pos.entry_price) \
            * vol * CONTRACT
        self.broker.balance += pnl
        pos.volume -= vol
        if pos.volume <= 1e-9:
            del self.broker.positions[ticket]
        return OrderResult(True, ticket=ticket)

    def close_all(self, symbol=None):
        out = []
        for ticket in list(self.broker.positions):
            out.append(self.close_position(ticket))
        return out

    def cancel_pending(self, ticket: int) -> OrderResult:
        if ticket in self.broker.pendings:
            del self.broker.pendings[ticket]
            return OrderResult(True, ticket=ticket)
        return OrderResult(False, ticket=ticket,
                           message="already filled or unknown")

# --------------------------------------------------------------------- run
def _build_ticks(m5: pd.DataFrame, start: pd.Timestamp,
                 end_open: pd.Timestamp) -> list[dict]:
    if start is None or end_open is None or start > end_open:
        raise ValueError("tick window is empty/reversed")
    if not isinstance(m5, pd.DataFrame) \
            or m5.index.has_duplicates \
            or not m5.index.is_monotonic_increasing:
        raise ValueError("tick frame index is not a clean timeline")
    for col in ("open", "high", "low", "close"):
        vals = pd.to_numeric(m5[col], errors="coerce")
        if vals.isna().any() or not np.isfinite(
                vals.to_numpy(dtype=float)).all() \
                or (vals <= 0).any():
            raise ValueError(f"tick frame corrupt {col}")
    if (m5["high"] < m5["low"]).any():
        raise ValueError("tick frame high<low")
    ticks: list[dict] = []
    sub = m5[(m5.index >= start) & (m5.index <= end_open)]
    if sub.empty:
        return []
    for ts, row in sub.iterrows():
        for off_s, price in ((0, row["open"]), (120, row["high"]),
                             (240, row["low"]), (299, row["close"])):
            t = ts + pd.Timedelta(seconds=int(off_s))
            mid = float(price)
            ticks.append({"bid": mid - SPREAD / 2, "ask": mid + SPREAD / 2,
                          "mid": mid, "spread": SPREAD, "time": t,
                          "tick_volume": 1.0, "real_volume": 0.0})
    # Flush tick: closes the last M5 bars + lets H1 closes fire.
    last_close = float(sub["close"].iloc[-1])
    flush_t = end_open + pd.Timedelta(minutes=5)
    ticks.append({"bid": last_close - SPREAD / 2,
                  "ask": last_close + SPREAD / 2, "mid": last_close,
                  "spread": SPREAD, "time": flush_t,
                  "tick_volume": 1.0, "real_volume": 0.0})
    return ticks


def _no_network(url, timeout):  # noqa: D103 - proves no news fetch
    raise AssertionError(
        "backtest must not touch the network (news fetch attempted)")


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)


def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile24): non-list argv crashed, argparse/guard
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def _main_impl(argv: list[str] | None = None) -> int:
    _LAST_NOTIFY.clear()
    ap = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    ap.add_argument("--max-ticks", action=_OnceAction, type=_ascii_int, default=None)
    ap.add_argument("--out", action=_OnceAction, type=str, default=None,
                    help="output dir (default: fresh temp dir)")
    ap.add_argument("--days", action=_OnceAction, type=_ascii_int, default=None,
                    help="backtest only the most recent N days "
                         "(warmup bars still served)")
    ap.add_argument("--only-playbook", action=_OnceAction, type=str, default=None,
                    help="run with only this executing playbook enabled")
    ap.add_argument("--notify-telegram", action=_OnceAction, nargs=0, const=True,
                    help="send the Septorch-style summary + results.json "
                         "to Telegram on completion (success or failure) "
                         "via GS_TELEGRAM_BOT_TOKEN / GS_TELEGRAM_CHAT_ID. "
                         "For second-terminal runs; the /backtest command "
                         "already delivers via ctx.deliver, so it does not "
                         "pass this flag.")
    args, _code = _hostile_parse(ap, argv)
    if _code is not None:
        return _code
    if args.out is not None and not args.out.strip():
        # "" used to fall through to a fresh temp dir: the
        # operator's output vanished into /tmp with rc0.
        print("--out must not be empty", file=sys.stderr)
        return 2
    if args.max_ticks is not None and not 0 < args.max_ticks <= 10**9:
        print("--max-ticks must be in [1, 1e9]", file=sys.stderr)
        return 2
    if args.days is not None and not 0 < args.days <= 36500:
        # Timedelta(days=10**12) overflowed as a traceback.
        print("--days must be in [1, 36500]", file=sys.stderr)
        return 2
    if args.max_ticks is not None and args.max_ticks <= 0:
        # 0 used to mean "unlimited" and a negative sliced ticks
        # from the end — refuse, never guess.
        print("--max-ticks must be positive", file=sys.stderr)
        return 2
    if args.days is not None and args.days <= 0:
        print("--days must be positive", file=sys.stderr)
        return 2
    if args.only_playbook is not None \
            and args.only_playbook not in EXECUTE_PLAYBOOK_NAMES:
        print(f"--only-playbook must be one of "
              f"{', '.join(EXECUTE_PLAYBOOK_NAMES)}; "
              f"got {args.only_playbook!r} "
              f"(not a registered playbook)", file=sys.stderr)
        return 2

    out = Path(args.out) if args.out else Path(
        __import__("tempfile").mkdtemp(prefix="full_engine_bt_"))
    refusal = _out_refusal(out)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    print(f"out: {out}")
    _LAST_NOTIFY.update({"notify": bool(args.notify_telegram), "out": out})

    # ------------------------------------------------------------ feed check
    # Fail gracefully with a clear message, never a pandas traceback
    # as the first signal (EC2 pulls once lacked these: data/*.csv
    # is gitignored, the CSVs ship force-added).
    missing = missing_backtest_data()
    if missing:
        msg = BACKTEST_DATA_MISSING_MSG.format(missing=", ".join(missing))
        print(msg, file=sys.stderr)
        if args.notify_telegram:
            print(notify_telegram(None, out, error=RuntimeError(msg)))
        return BACKTEST_MISSING_DATA_EXIT

    # ------------------------------------------------------------ data
    try:
        h1 = _with_feed_cols(_load_csv(DATA_DIR / "OANDA_XAU_USD_H1_20241001_20261012.csv"))
        m15 = _with_feed_cols(_load_csv(DATA_DIR / "OANDA_XAU_USD_M15_20241001_20261012.csv"))
        m5 = _with_feed_cols(_load_csv(DATA_DIR / "OANDA_XAU_USD_M5_20260401_20261012.csv"))
        dxy = _load_csv(DATA_DIR / "DOLLAR_H1_2y.csv")
    except (OSError, ValueError, KeyError) as exc:
        print(f"corrupt backtest data: {exc}", file=sys.stderr)
        return 2
    frames: dict[str, pd.DataFrame] = {
        "H1": h1,
        "H4": _resample(h1, "H4"),
        "D1": _resample(h1, "D1"),
        "W1": _resample(h1, "W1"),
        "MN1": _resample(h1, "MN1"),
        "M15": m15,
        "M30": _resample(m15, "M30"),
        "M5": m5,
    }
    start = max(f.index[0] for f in frames.values())
    end_open = min(f.index[-1] for f in frames.values())
    if args.days is not None:
        # Recent window: warmup bars before `start` are still served
        # by warm_start_all, so indicators are not cold-started.
        start = max(start, end_open - pd.Timedelta(days=args.days))
    only_playbook = args.only_playbook
    print(f"window: {start} -> {end_open} "
          f"(production H1 bars: "
          f"{int(((h1.index >= start) & (h1.index <= end_open)).sum())})")
    print(f"W1 bars in dataset: {len(frames['W1'])} "
          f"(EMA200 needs 200) | MN1 bars: {len(frames['MN1'])}")
    print(f"DXY H1: {dxy.index[0]} -> {dxy.index[-1]} ({len(dxy)} bars)")

    if start > end_open:
        print(f"INCONCLUSIVE: timeframe windows do not overlap "
              f"({start} > {end_open}) — nothing to backtest.")
        return 3
    ticks = _build_ticks(m5, start, end_open)
    if not ticks:
        print("INCONCLUSIVE: zero ticks in window.")
        return 3
    if args.max_ticks is not None:
        ticks = ticks[: args.max_ticks]
    print(f"ticks: {len(ticks):,}")

    # ------------------------------------------------------------ sim
    clock = SimClock()
    clock.now = start
    broker = SimBroker()
    feed = SimFeed(broker, frames, dxy, start, ticks)
    executor = SimExecutor(broker)

    cfg = MT5RunnerConfig(
        journal_path=out / "mt5_journal.jsonl",
        risk_state_path=out / "mt5_risk.json",
        kill_switch_path=out / "mt5_KILL",
        tick_interval=0.0,
        poll_commands=False,
        tick_log=False,
        charts_dir=out / "mt5_charts",
        reconcile_every_ticks=1,
        news_pause_enabled=False,  # no historical calendar (see docstring)
    )
    if only_playbook is not None:
        cfg.execute_playbooks = (only_playbook,)
    news = NewsCalendar(cache_path=out / "news_cache.json",
                        fetcher=_no_network,
                        clock=lambda: clock.now_dt())
    runner = MT5Runner(cfg, feed=feed, executor=executor, senders=[],
                       news_calendar=news)
    if type(runner.journal) is TradeJournal:
        runner.journal.__class__ = _BasisJournal
    elif type(runner.journal) is not _BasisJournal:
        raise RuntimeError(
            "runner journal is not the exact "
            "TradeJournal: refusing to run with "
            "unstamped close records")
    # RiskGuards day/week windows follow SIM time, not wall time.
    runner.guards._today_fn = clock.now_date  # noqa: SLF001 - driver only

    real_time = time.time
    time.time = clock.now_ts
    try:
        t0 = __import__("time").perf_counter()
        stats = runner.run(max_ticks=len(ticks))
        elapsed = __import__("time").perf_counter() - t0
    finally:
        time.time = real_time
    print(f"run: {elapsed:.1f}s wall | stats: {stats}")

    # -------------------------------------------------------- analysis
    try:
        report = _reg_basis.stamp_nested_basis(
            "backtest_full_engine.py",
            analyze(out / "mt5_journal.jsonl", runner, stats,
                         frames, broker, ticks))
    except ValueError as exc:
        print(f"basis stamp refused: {exc}", file=sys.stderr)
        return 2
    report["window"] = {"start": str(start), "end_open": str(end_open),
                        "ticks": len(ticks), "elapsed_s": round(elapsed, 1),
                        "days_requested": args.days,
                        "only_playbook": only_playbook}
    report["config"] = {
        "balance": START_BALANCE, "risk_pct": cfg.risk_pct,
        "leverage": LEVERAGE, "spread": SPREAD,
        "confirm": "disabled=auto-fire (timeout default fire)",
        "news_pause": "disabled (no historical calendar)",
        "reconcile_every_ticks": 1,
        "ladder": False, "scalp_cap": "off (no scalp playbook)",
    }
    if not _write_report(out / "results.json", json.dumps(
            _json_safe(report), indent=2, default=str,
            allow_nan=False)):
        print("results.json aliased — refusing", file=sys.stderr)
        return 2
    print_report(report)
    if args.notify_telegram:
        print(notify_telegram(report, out))
    return 0


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0 flags (--notify-telegram): argparse passes
        # values=[] and the const carries the meaning (the
        # store_const contract) — storing [] read falsy and
        # the flag silently never fired (battery46).
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def main(argv: list[str] | None = None) -> int:
    """Entry point: run the backtest, Telegram-notifying on failure too.

    Arg-validation failures (return 2) never notify — no run happened.
    Any other exception notifies with the error + traceback tail, then
    re-raises so the exit code still reflects the failure.
    """
    print(_reg_basis.basis_line("backtest_full_engine.py"))
    try:
        return _main_impl(argv)
    except Exception as exc:  # noqa: BLE001 — notify, then re-raise
        ctx = _LAST_NOTIFY
        if ctx.get("notify"):
            tail = "\n".join(traceback.format_exc().splitlines()[-15:])
            print(notify_telegram(None, ctx.get("out", "?"), error=exc,
                                  error_tail=tail))
        raise


# ---------------------------------------------------------------- analysis
_PARTIAL_RE = re.compile(
    r"mt5 tick: ticket (\d+) partial close "
    r"([\d]+(?:\.\d+)?) lots at ([\d]+(?:\.\d+)?)")
_SL_RE = re.compile(r"mt5 tick: ticket (\d+) SL -> ([\d]+(?:\.\d+)?) \((\w+)\)")
_PEND_CANCEL_RE = re.compile(
    r"mt5 pending cancelled: ticket (\d+) (\w+) @ ([\d]+(?:\.\d+)?) \((.*)\)")
_CLOSE_NOTE_RE = re.compile(
    r"mt5 close: ticket (\d+) (.+?) at ([\d]+(?:\.\d+)?) "
    r"\(([+-][\d]+(?:\.\d+)?)R\)")


def _finite(value) -> float | None:
    if type(value) not in (int, float):
        return None
    if abs(value) > 1e12:
        return None
    value = float(value)
    return value if math.isfinite(value) \
        else None


def _ticket(value) -> int | None:
    if type(value) is not int or value <= 0:
        return None
    return value


def _validate_journal(records: list) -> None:
    """Forged/stale journal rows must never be analysed as trades.

    A pre-seeded journal (reused --out) with NaN r_net / inf
    pnl_money / negative volume used to flow straight into the
    totals and out as invalid JSON.  Every open/close row is
    checked; anything unsound raises ValueError naming the row.
    """
    seen_closes: set[int] = set()
    seen_opens: dict[int, dict] = {}
    seen_exact: set[str] = set()
    for i, r in enumerate(records):
        # An exact-duplicate row is one record aliased, not a
        # layer: it double-counted volume (scripts9a).
        try:
            _exact = json.dumps(r, sort_keys=True, default=str)
        except (TypeError, ValueError):
            _exact = None
        if _exact is not None and _exact in seen_exact \
                and isinstance(r, dict) \
                and r.get("type") in ("open", "close"):
            raise ValueError(
                f"journal record {i}: exact duplicate row")
        if _exact is not None:
            seen_exact.add(_exact)
        if not isinstance(r, dict):
            raise ValueError(  # noqa: TRY004 - journal domain error
                f"journal record {i} is not an object")
        kind = r.get("type")
        if kind == "open":
            entry, stop = _finite(r.get("entry")), _finite(r.get("stop"))
            volume = _finite(r.get("volume"))
            if _ticket(r.get("ticket")) is None \
                    or type(r.get("direction")) is not int \
                    or r.get("direction") not in (1, -1) \
                    or entry is None or stop is None or entry == stop \
                    or entry <= 0 or stop <= 0 \
                    or (stop - entry) * r["direction"] >= 0 \
                    or volume is None or volume <= 0 \
                    or not isinstance(r.get("playbook"), str) \
                    or not r["playbook"].strip():
                raise ValueError(f"journal open record {i} unsound")
            # Layer opens share a ticket but must agree on the
            # trade's identity; a divergent second open rewrites
            # direction/playbook/entry under the first's totals.
            first = seen_opens.setdefault(r["ticket"], r)
            if first is not r and any(
                    first.get(k) != r.get(k) for k in
                    ("direction", "entry", "stop", "playbook")):
                raise ValueError(
                    f"journal open record {i}: divergent layer "
                    f"for ticket {r['ticket']}")
        elif kind == "close":
            ticket = _ticket(r.get("ticket"))
            r_net = _finite(r.get("r_net"))
            if ticket is None or r_net is None or abs(r_net) > 1e6 \
                    or (r.get("pnl_money") is not None
                        and _finite(r.get("pnl_money")) is None) \
                    or not isinstance(r.get("reason"), str):
                raise ValueError(f"journal close record {i} unsound")
            if ticket in seen_closes:
                raise ValueError(
                    f"journal close record {i}: duplicate close "
                    f"for ticket {ticket}")
            seen_closes.add(ticket)
        elif kind in ("note", "signal"):
            if kind == "note" and not isinstance(r.get("text", ""), str):
                raise ValueError(f"journal note record {i} unsound")
        else:
            raise ValueError(
                f"journal record {i} unknown type {kind!r}")
    # A close with no open books R from nowhere.
    orphans = seen_closes - set(seen_opens)
    if orphans:
        raise ValueError(f"journal closes without opens: {orphans}")


def analyze(journal_path: Path, runner, stats: dict,
            frames: dict[str, pd.DataFrame], broker: SimBroker,
            ticks: list[dict]) -> dict:
    def _reject_constant(name):
        raise ValueError(f"journal carries non-JSON constant {name}")

    def _bounded_float(token):
        # 1e999 mints inf without spelling Infinity.
        value = float(token)
        if value - value != 0:
            raise ValueError("non-finite JSON number")
        return value

    def _bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("JSON integer too large")
        return int(token)

    import stat as _stat
    if Path(journal_path).is_symlink() or not _stat.S_ISREG(
            Path(journal_path).lstat().st_mode):
        raise ValueError("journal is not a regular file")
    records = []
    for line in journal_path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        def _no_dup(pairs):
            obj = {}
            for k, v in pairs:
                if k in obj:
                    raise ValueError(f"duplicate key {k!r}")
                obj[k] = v
            return obj

        try:
            records.append(_no_lone_surrogates(json.loads(
                line, parse_constant=_reject_constant,
                object_pairs_hook=_no_dup,
                parse_float=_bounded_float,
                parse_int=_bounded_int)))
        except ValueError as exc:
            raise ValueError(f"unsound journal line: {exc}") from exc
    _validate_journal(records)
    opens = [r for r in records if r.get("type") == "open"]
    closes = [r for r in records if r.get("type") == "close"]
    notes = [r for r in records if r.get("type") == "note"]
    signals = [r for r in records if r.get("type") == "signal"]

    open_by_ticket: dict[int, list[dict]] = defaultdict(list)
    for o in opens:
        open_by_ticket[o["ticket"]].append(o)
    close_by_ticket: dict[int, dict] = {}
    for c in closes:
        close_by_ticket[c["ticket"]] = c

    # Partials per ticket: (price, volume).
    partials: dict[int, list[tuple[float, float]]] = defaultdict(list)
    sl_moves: Counter = Counter()
    seen_partials = set()
    for n in notes:
        text = n.get("text", "")
        m = _PARTIAL_RE.search(text)
        if m:
            ticket = int(m.group(1))
            price, vol = float(m.group(3)), float(m.group(2))
            # Forged partial notes minted R: unknown ticket,
            # duplicate note double-banked, volume beyond the
            # position, or a 400-digit price overflowing to inf.
            if ticket not in open_by_ticket \
                    or not math.isfinite(price) or price <= 0 \
                    or not math.isfinite(vol) or vol <= 0 \
                    or (ticket, price, vol) in seen_partials:
                raise ValueError(
                    f"journal partial note unsound: {text!r}")
            seen_partials.add((ticket, price, vol))
            partials[ticket].append((price, vol))
        m = _SL_RE.search(text)
        if m:
            sl_moves[m.group(3)] += 1

    # Per-ticket fraction-weighted R and $ (see module docstring).
    tickets = []
    for ticket, o_list in open_by_ticket.items():
        base = o_list[0]
        total_vol = sum(float(o["volume"]) for o in o_list)
        risk = abs(float(base["entry"]) - float(base["stop"]))
        direction = int(base["direction"])
        entry = float(base["entry"])
        ticket_r = 0.0
        ticket_dollar = 0.0
        remaining = total_vol
        if sum(v for _p, v in partials.get(ticket, [])) \
                > total_vol + 1e-9:
            raise ValueError(
                f"journal partials exceed volume for {ticket}")
        for price, vol in partials.get(ticket, []):
            pr = direction * (price - entry) / risk if risk > 0 else 0.0
            ticket_r += pr * (vol / total_vol)
            ticket_dollar += direction * (price - entry) * vol * CONTRACT
            remaining -= vol
        close = close_by_ticket.get(ticket)
        closed_r = None
        if close is not None:
            closed_r = float(close["r_net"])
            ticket_r += closed_r * (max(remaining, 0.0) / total_vol)
            if close.get("pnl_money") is not None:
                ticket_dollar += float(close["pnl_money"])
        tickets.append({
            "ticket": ticket, "playbook": base["playbook"],
            "direction": direction, "entry": entry,
            "volume": total_vol, "total_r": ticket_r,
            "total_dollar": ticket_dollar,
            "closed": close is not None,
            "close_reason": close["reason"] if close else None,
            "layer_opens": len(o_list) - 1,
        })

    closed_t = [t for t in tickets if t["closed"]]
    open_end = [t for t in tickets if not t["closed"]]
    last_price = _finite(ticks[-1].get("mid")) if ticks else None
    if last_price is None:
        last_price = 0.0
    # Unrealized R for open-at-end (mark-to-market, not in totals).
    for t in open_end:
        o = open_by_ticket[t["ticket"]][0]
        risk = abs(float(o["entry"]) - float(o["stop"]))
        t["unrealized_r"] = t["direction"] * (last_price - t["entry"]) \
            / risk if risk > 0 else 0.0

    rs = [t["total_r"] for t in closed_t]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    # Max drawdown on the cumulative-R curve (CLOSE order).  Each
    # ticket's full R is attributed to its close; partial R was
    # banked earlier in reality, so this is a close-time DD.
    close_order = [int(c["ticket"]) for c in closes
                   if c.get("ticket") is not None]
    by_ticket = {t["ticket"]: t for t in closed_t}
    curve, peak, max_dd = 0.0, 0.0, 0.0
    for ticket in close_order:
        t = by_ticket.get(ticket)
        if t is None:
            continue
        curve += t["total_r"]
        peak = max(peak, curve)
        max_dd = max(max_dd, peak - curve)

    per_pb: dict[str, dict] = defaultdict(
        lambda: {"trades": 0, "total_r": 0.0, "total_dollar": 0.0})
    for t in closed_t:
        d = per_pb[t["playbook"]]
        d["trades"] += 1
        d["total_r"] += t["total_r"]
        d["total_dollar"] += t["total_dollar"]

    # Close reasons + displays.
    close_reasons = Counter(t["close_reason"] for t in closed_t)
    displays = Counter()
    for n in notes:
        m = _CLOSE_NOTE_RE.search(n.get("text", ""))
        if m:
            displays[m.group(2).strip()] += 1

    # Pending cancels by reason.
    pend_cancel = Counter()
    pend_decay = 0
    for n in notes:
        m = _PEND_CANCEL_RE.search(n.get("text", ""))
        if not m:
            continue
        reason = m.group(4)
        if "engine_stop" in reason:
            pend_cancel["engine_stop_cleanup"] += 1
        elif "decay" in reason.lower():
            pend_cancel["score_decay"] += 1
            pend_decay += 1
        elif "expired" in reason.lower():
            pend_cancel["expired"] += 1
        elif "invalidated" in reason.lower():
            pend_cancel["invalidated"] += 1
        else:
            pend_cancel["other"] += 1

    # Signal records.
    sig_decisions = Counter(
        (s.get("playbook"), s.get("decision")) for s in signals)
    sig_reasons = Counter(s.get("reason", "") for s in signals
                          if s.get("decision") == "gated")

    # TP1/TP2/TP3 hit rates (owner addendum 2026-10-16): the journal
    # carries no explicit "TP" close reason — TPs are banked as
    # ordered partial closes (reason="partial"). The 1st partial on
    # a ticket IS its TP1, the 2nd its TP2, the 3rd its TP3 (the
    # engine banks TPs in order). Hit rate = tickets with >=k
    # partials / closed tickets. Open-at-end tickets are excluded
    # from the denominator (their TPs may still be pending) — the
    # denominator is stated, not hidden.
    tp_hit_rates: dict[str, dict] = {}
    for k in (1, 2, 3):
        hits = sum(1 for t in closed_t
                   if len(partials.get(t["ticket"], [])) >= k)
        tp_hit_rates[f"tp{k}"] = {
            "hits": hits, "denominator": len(closed_t),
            "rate": round(hits / len(closed_t), 4) if closed_t else 0.0}

    # Regime breakdown (owner addendum): regime is NOT journalled
    # per trade, so it is derived from the playbook family —
    # range_* -> RANGE (compression breakout is the boundary
    # moment -> BREAKOUT), narrative -> NARRATIVE (its regime is
    # not journalled per trade, so it gets its own bucket rather
    # than being mislabelled TREND), everything else -> TREND.
    # The per-playbook table below is the precise breakdown; this
    # is the regime roll-up of it.
    def _regime_of(playbook: str) -> str:
        if "narrative" in playbook:
            return "NARRATIVE"
        if playbook == "range_compression_breakout":
            return "BREAKOUT"
        if playbook.startswith("range_"):
            return "RANGE"
        return "TREND"

    regime_breakdown: dict[str, dict] = {}
    for t in closed_t:
        reg = _regime_of(t["playbook"])
        d = regime_breakdown.setdefault(
            reg, {"trades": 0, "total_r": 0.0, "wins": 0})
        d["trades"] += 1
        d["total_r"] += t["total_r"]
        d["wins"] += 1 if t["total_r"] > 0 else 0
    for d in regime_breakdown.values():
        d["total_r"] = round(d["total_r"], 2)
        d["win_rate"] = round(d["wins"] / d["trades"], 4) \
            if d["trades"] else 0.0

    # Golden Swing: impossible on this window (W1/MN1 < 200 bars)?
    w1_bars = len(frames["W1"])
    mn1_bars = len(frames["MN1"])
    golden_notes = sum(
        1 for n in notes if "golden" in n.get("text", "").lower())

    return {
        "run_stats": dict(stats),
        "blocked_stats": runner.blocked_stats(),
        "trades": {
            "closed": len(closed_t),
            "open_at_end": len(open_end),
            "open_at_end_unrealized_r": round(
                sum(t.get("unrealized_r", 0.0) for t in open_end), 2),
            "win_rate": round(len(wins) / len(rs), 4) if rs else 0.0,
            "total_r": round(sum(rs), 2),
            "total_dollar": round(
                sum(t["total_dollar"] for t in closed_t), 2),
            "avg_r": round(sum(rs) / len(rs), 3) if rs else 0.0,
            # No losses + wins: PF undefined (None), never inf —
            # inf is invalid JSON and a fake perfect score.
            "profit_factor": round(gross_win / gross_loss, 2)
            if gross_loss > 0 else (None if gross_win > 0 else 0.0),
            "max_drawdown_r": round(max_dd, 2),
            "gross_win_r": round(gross_win, 2),
            "gross_loss_r": round(-gross_loss, 2),
            "close_reasons": dict(close_reasons),
            "close_displays": dict(displays),
            "layer_opens": sum(t["layer_opens"] for t in tickets),
        },
        "tp_hit_rates": tp_hit_rates,
        "regime_breakdown": regime_breakdown,
        "per_playbook": {k: {"trades": v["trades"],
                             "total_r": round(v["total_r"], 2),
                             "total_dollar": round(v["total_dollar"], 2)}
                         for k, v in sorted(per_pb.items())},
        "signals": {
            "records": len(signals),
            "by_playbook_decision": {
                f"{pb}:{dec}": c for (pb, dec), c in
                sorted(sig_decisions.items())},
            "gated_reasons_top": dict(sig_reasons.most_common(15)),
        },
        "management": {
            "partials": sum(len(v) for v in partials.values()),
            "sl_moves_by_reason": dict(sl_moves),
            "profit_locks": sl_moves.get("profit_lock", 0),
            "breakevens": sl_moves.get("breakeven", 0),
            "panic_closes": close_reasons.get("panic", 0),
            "timeout_closes": close_reasons.get("timeout", 0),
        },
        "pendings": {
            "placed": stats.get("pending", 0),
            "filled": stats.get("pending_filled", 0),
            "cancelled": stats.get("pending_cancelled", 0),
            "cancelled_by_reason": dict(pend_cancel),
            "score_decay_cancels": pend_decay,
        },
        "golden_swing": {
            "trades": 0,
            "note": ("W1/MN1 EMA200 needs 200 bars; dataset holds "
                     f"{w1_bars} W1 / {mn1_bars} MN1 bars, so W1/MN1 "
                     "bias is NEUTRAL throughout and alignment can "
                     "never reach Golden Swing on this window."),
            "journal_golden_notes": golden_notes,
        },
        "journal_counts": {"opens": len(opens), "closes": len(closes),
                           "notes": len(notes), "signals": len(signals)},
        "broker_end": broker.account(),
    }


def print_report(report: dict,
                 script: str = "backtest_full_engine.py") -> None:
    t = report["trades"]
    stamped = report.get("row_basis")
    if stamped is not None and stamped != \
            _reg_basis.registry_fields(script):
        raise ValueError(
            "print_report script does not match the "
            "report's stamped row_basis: refusing to "
            "dress a foreign report")
    print("\n================ FULL-ENGINE BACKTEST ================")
    if script == "backtest_mt5_full.py":
        print(_reg_basis.basis_line("backtest_mt5_full.py"))
    elif script == "backtest_full_engine.py":
        print(_reg_basis.basis_line(
            "backtest_full_engine.py"))
    else:
        raise ValueError(
            f"print_report script {script!r} has no "
            "audited basis: refusing to dress the report")
    print(f"window: {report['window']['start']} -> "
          f"{report['window']['end_open']} | "
          f"ticks {report['window']['ticks']:,}")
    print(f"run stats: {report['run_stats']}")
    print(f"\nTRADES closed={t['closed']} open_at_end={t['open_at_end']} "
          f"(unrealized {t['open_at_end_unrealized_r']:+.2f}R, not in totals)")
    print(f"win rate {t['win_rate']:.1%} | total {t['total_r']:+.2f}R "
          f"(${t['total_dollar']:+,.2f}) | avg {t['avg_r']:+.3f}R | "
          f"PF {t['profit_factor']} | max DD {t['max_drawdown_r']:.2f}R")
    print(f"close reasons: {t['close_reasons']}")
    print(f"TP HIT RATES (partials in order, / closed trades): "
          + ", ".join(
              f"{k.upper()} {v['hits']}/{v['denominator']} "
              f"({v['rate']:.1%})"
              for k, v in report.get("tp_hit_rates", {}).items()))
    print(f"REGIME BREAKDOWN (by playbook family): "
          + ", ".join(
              f"{reg} {d['trades']} trades {d['total_r']:+.2f}R "
              f"WR {d['win_rate']:.1%}"
              for reg, d in report.get(
                  "regime_breakdown", {}).items()))
    print(f"close displays: {t['close_displays']}")
    print(f"layer opens: {t['layer_opens']}")
    print("\nPER-PLAYBOOK (closed trades):")
    for pb, d in report["per_playbook"].items():
        print(f"  {pb}: {d['trades']} trades, {d['total_r']:+.2f}R, "
              f"${d['total_dollar']:+,.2f}")
    print(f"\nBLOCKED (runner counters): {report['blocked_stats']}")
    print(f"\nSIGNAL RECORDS: {report['signals']['records']}")
    for k, c in report["signals"]["by_playbook_decision"].items():
        print(f"  {k}: {c}")
    print(f"gated reasons: {report['signals']['gated_reasons_top']}")
    print(f"\nMANAGEMENT: {report['management']}")
    print(f"PENDINGS: {report['pendings']}")
    print(f"GOLDEN SWING: {report['golden_swing']}")
    print(f"JOURNAL: {report['journal_counts']}")
    print(f"BROKER END: {report['broker_end']}")
    print("=====================================================\n")


if __name__ == "__main__":
    sys.exit(main())
