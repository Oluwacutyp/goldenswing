"""Stdio JSON-lines worker owning ALL MetaTrader5 imports.

The parent (``mt5_runner``) never imports MetaTrader5: it holds all
logic (playbooks, risk, journal, Telegram) and talks to this worker
over stdin/stdout, one JSON object per line.  A native hard-kill
(segfault, ``os._exit``, external termination) kills ONLY this
process mid-call: the parent sees the pipe close, names the exact
call, and respawns the worker lazily on the next call.

Protocol (one request per line, one reply per line):
  request:  {"id": int, "method": str, "args": {...},
             "feed_cfg": {...} | null}   (feed_cfg rides feed.* calls)
  reply:    {"id": int, "ok": true, "result": <json-safe>,
             "symbol": str | null}      (symbol = worker feed's
                                          current symbol, when known)
  or:       {"id": int, "ok": false, "error": str}
  progress: {"id": int, "progress": {"stage": str,
             "detail": str, "elapsed_s": float}} — heartbeat
             lines during hello / long dispatch (every
             GS_MT5_HEARTBEAT_S, default 2s), never a reply;
             the parent resets its stall deadline on each.

Methods:
  "hello" — build ONE MT5Feed + ONE MT5Executor (one MT5
    connection: ``initialize`` is process-global, so the feed and
    the executor MUST share this worker) from the hello args and
    connect both.  Hello args: {"feed": <MT5FeedConfig dict>,
    "executor": {"deviation": int, "magic": int,
                 "allow_live": bool,
                 "connect": {"path":..,"login":..,"password":..,
                             "server":..}},
    "mt5_module": "dotted.path:Attr" | null,
    "mt5_kwargs": {...}}.
    ``mt5_module`` is the Linux test seam: the worker imports that
    object (e.g. ``mt5_fakes:FakeMT5``) instead of the real
    MetaTrader5 package.  Production passes null and the feed /
    executor lazy-import the real package.
  "ping" — {"pong": true} (liveness, no native call).
  "die" — TEST ONLY: SIGKILL this process at once (an injected
    native hard-kill: no reply, the pipe just closes).
  "die_next" — TEST ONLY: arm the flag; the NEXT dispatched
    feed/executor call SIGKILLs mid-call instead of running.
  "feed.<method>" / "executor.<method>" — dispatch to the owned
    objects; args are coerced back to their Python shapes
    (OrderRequest, datetimes, since-by-TF) and results converted
    to JSON-safe (DataFrames -> {columns, index ISO, rows}; numpy
    -> plain scalars; dataclasses -> dicts; datetimes -> ISO).

A Python error inside the worker replies {"ok": false, "error":
...} — only a hard death closes the pipe.
"""
from __future__ import annotations

import importlib
import inspect
import json
import math
import os
import sys
import threading
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime

import numpy as np
import pandas as pd

from ..feed.mt5 import MT5Feed, MT5FeedConfig
from .executor import OrderRequest
from .manager import _BAR_ENCLOSED14, _marker_decode14
from .mt5 import (
    MT5Executor,
    _extra_dissent15,
    _scrub15_text,
    _secret_key15,
    _stems15,
    sanitize_deviation,
    sanitize_magic,
)

_FEED_TUPLE_FIELDS = ("granularities", "auxiliary_tfs", "macro_tfs")

_SECRET_KEY_NORMS = frozenset((
    "password", "passwd", "passphrase", "pwd", "secret",
    "token", "apitoken", "apikey", "credential",
    "credentials", "auth", "authorization", "session",
    "private", "seedphrase", "mnemonic", "pin", "pincode", "otp",
    "cvv", "cvc", "iban", "seed", "recoverycode",
    "recoveryphrase", "passcode", "accesscode",
    "authcode", "verificationcode", "securitycode",
    "cardnumber", "accountnumber", "routingnumber",
    "sortcode", "logincode", "walletseed",
    "onetimecode", "twofactor", "2fa", "cookie"))


def _key_norm(key) -> str:
    import unicodedata
    _src13 = key
    key = "".join(
        chr(ord(c) - 0xE0000)
        if 0xE0020 <= ord(c) <= 0xE007E
            and 0 < i < len(_src13) - 1
            and _src13[i - 1].isascii()
            and _src13[i - 1].isalpha()
            and _src13[i + 1].isascii()
            and _src13[i + 1].isalpha()
        else "" if 0xE0020 <= ord(c) <= 0xE007E
        else c
        for i, c in enumerate(_src13))
    # Enclosed/entity/percent/QP dress (exec14c).
    key = _marker_decode14(key).translate(_BAR_ENCLOSED14)
    text = unicodedata.normalize("NFKC", key).casefold()
    # Homoglyph + leet folds (exec10c): pass\u0430word /
    # p4ssword leaked past the secret-key set.
    homoglyphs = {"\u0430": "a", "\u0435": "e", "\u043e": "o",
                  "\u0440": "p", "\u0441": "c", "\u0445": "x",
                  "\u0443": "y", "\u0456": "i", "\u0458": "j",
                  "\u0455": "s", "\u04bb": "h", "\u043c": "m",
                  "\u043d": "h", "\u0442": "t", "\u0432": "b",
                  "\u043a": "k", "\u0585": "o", "\u1d21": "w",
                  "\u0280": "r", "\u03c1": "p", "\u03c4": "t",
                  "\u03ba": "k", "\u03b9": "i", "\u0131": "i",
                  "\u043f": "n", "\u0433": "r", "\u0501": "d",
                  "\u04c0": "l", "\u0578": "n", "\u0561": "a",
                  "\u057d": "u", "\u0251": "a", "\u0261": "g",
                  "\u1d0f": "o", "\u1d1b": "t", "\u1d0b": "k",
                  "\u0274": "n", "\u1d18": "p", "\u1d04": "c",
                  "\u2c81": "a", "\u2c89": "e",
                  "\u2c9f": "o", "\u2ca3": "p",
                  "\u2cb1": "w", "\u0565": "e",
                  "\u0259": "e", "\u03e9": "h",
                  "\u1d07": "e", "\u03bf": "o", "\u03b1": "a"}
    leet = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
            "7": "t", "8": "b", "@": "a", "$": "s"}
    folded = []
    for i, c in enumerate(text):
        if c in leet:
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if (prev.isalpha() and not nxt.isdigit()) or \
                    (nxt.isalpha() and not (
                        prev.isalpha() or prev.isdigit())):
                c = leet[c]
        folded.append(homoglyphs.get(c, c))
    return "".join(c for c in folded
                   if c not in "_- ."
                   and unicodedata.category(c)
                   not in ("Mn", "Me", "Cf"))


def _is_secret_key(key) -> bool:
    """Compound/plain secret keys (exec10c/12c): access_token /
    pin / otp / recovery_code rode verbatim; honest
    session_open/pin_bar stand."""
    if not isinstance(key, str):
        return False
    if _secret_key15(key):
        return True
    norm = _key_norm(key)
    if norm.endswith("s") and len(norm) > 3:
        norm = norm[:-1]
    # Honest facts (exec12c): session_*/pin_bar/sweep_index/
    # token_count are market/pattern facts, never secrets --
    # the old session/private/auth prefixes redacted them.
    if norm in ("sweepindex", "pinbar", "tokencount", "secretary", "author", "authority", "privateer", "fencingtoken") or norm.startswith(("sessionopen", "sessionhigh", "sessionlow", "sessionclose", "sessionname", "sessionopening", "sessionrange", "pinbar")):
        return False
    import re as _re_affix
    _suffix = ("token", "secret", "password", "passwd",
               "passphrase", "apikey", "privatekey", "cookie",
               "credential", "credentials", "authorization",
               "secretkey", "pincode", "passcode",
               "accesscode", "authcode", "verificationcode",
               "securitycode", "logincode", "recoverycode",
               "recoveryphrase", "otp", "cvv", "iban",
               "walletseed", "seedphrase")
    _prefix = ("secretkey", "secretphrase", "sessionid",
               "sessioncookie", "sessiontoken", "sessionkey",
               "authorization", "privatekey", "privatephrase",
               "seedphrase", "recoverycode", "recoveryphrase")
    _honest = ("sweepindex", "pinbar", "tokencount",
               "secretary", "author", "authority",
               "privateer", "fencingtoken")

    def _judge(candidate):
        if candidate.endswith("s") and len(candidate) > 3:
            candidate = candidate[:-1]
        if candidate in _honest:
            return False
        candidate = _re_affix.sub(
            r"(?:usd|eur|gbp|jpy|ngn|copy|backup|alt|"
            r"value|[0-9]+)$", "", candidate)
        return candidate in _SECRET_KEY_NORMS \
            or candidate.endswith(_suffix) \
            or candidate.startswith(_prefix)

    if _judge(norm):
        return True
    # Encoded twin (exec14c): base85/ascii85 "password".
    from .mt5_config import _variant_strings14
    return any(_judge(_key_norm(variant))
               for variant in _variant_strings14(key))


_CONFUSABLE_TEXT = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u043a": "k", "\u0585": "o", "\u1d21": "w",
    "\u0280": "r", "\u03c1": "p", "\u03c4": "t",
    "\u03ba": "k", "\u03b9": "i", "\u0131": "i",
    "\u043f": "n", "\u0433": "r", "\u0501": "d",
    "\u03bf": "o", "\u03b1": "a",
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e",
    "\u2c93": "i", "\u2c95": "l", "\u2c97": "k",
    "\u2c99": "m", "\u2c9b": "n", "\u2c9f": "o",
    "\u2ca3": "p", "\u2ca5": "c", "\u2ca7": "t",
    "\u2ca9": "u", "\u2cad": "x", "\u2cb1": "w",
    "\u0565": "e", "\u0561": "a", "\u0259": "e",
    "\u03e9": "h", "\u03b5": "e", "\u03b1": "a",
    # config13a Canadian/Cherokee label dress.
    "\u1401": "d", "\u1403": "i", "\u1405": "o",
    "\u1408": "i", "\u140a": "a", "\u140b": "h",
    "\u13a2": "i", "\uab72": "i", "\u13bb": "h",
}


def _fold_secret_text(text: str) -> str:
    """Invisible/confusable label dress folded (exec13c):
    pass\u202eword / password<tag>= / passw\u0585rd leaked
    past the ASCII label regex."""
    import unicodedata
    # Risk13b tag letters spell the label letter.
    _src13 = text
    text = "".join(
        chr(ord(c) - 0xE0000)
        if 0xE0020 <= ord(c) <= 0xE007E
            and 0 < i < len(_src13) - 1
            and _src13[i - 1].isascii()
            and _src13[i - 1].isalpha()
            and _src13[i + 1].isascii()
            and _src13[i + 1].isalpha()
        else "" if 0xE0020 <= ord(c) <= 0xE007E
        else c
        for i, c in enumerate(_src13))
    kept = []
    for i, c in enumerate(text):
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        flanked = (prev.isascii() and prev.isalpha()) \
            or (nxt.isascii() and nxt.isalpha())
        if flanked and c not in (
                "\u13bb", "\uab8b", "\u1401", "\u140b"):
            # Positional dress inside a label (exec14c):
            # mapping it to "h" spelled "phassword" and
            # the phrase tail leaked whole.
            c = _CONFUSABLE_TEXT.get(c, c)
        # Unknown non-ASCII letter inside an ASCII label
        # is dress (p\u13bbassword), never prose.
        if flanked and not c.isascii() and c.isalpha():
            continue
        kept.append(c)
    return "".join(kept)


def _scrub_error(text: str, known_pw) -> str:
    """Error-reply secret scrub (exec10c): the JSON-quoted
    shape {"password": "..."} and compound keys
    (client_secret=) rode past the bare password= regex."""
    import re as _re
    if isinstance(known_pw, str) and known_pw:
        text = text.replace(known_pw, "<redacted>")
    text = _fold_secret_text(text)
    from .mt5_config import _redact_encoded_label13
    text = _redact_encoded_label13(text)
    # Phrase tail + parenthetical encoding dress (exec13c):
    # "password (base32): ..." and multi-word tails leaked.
    text = _re.sub(
        r"(?i)\b(password|passwd|passphrase|pass[ _-]?code|"
        r"secret(?:[ _-](?:phrase|key))?|seed[ _-]phrase|"
        r"recovery[ _-]phrase|private[ _-](?:key|phrase)|"
        r"mnemonic(?:[ _-]phrase)?|access[ _-]code|"
        r"auth[ _-]code|credentials?|token|api[ _-]?key|"
        r"otp[ _-]code|cvv|cvc|iban|card[ _-]number|"
        r"sort[ _-]code|wallet[ _-]seed)"
        r"\s*(?:\((?:base32|base64|rot13|reversed|hex|"
        r"atbash|quoted[-_ ]printable|qp|percent|"
        r"encoded)\)|\[(?:base32|base64|rot13|reversed|"
        r"atbash|quoted[-_ ]printable|qp|percent|"
        r"hex|encoded)\])?"
        r"\s*(?:is|are|was|were|[:=])\s*[^.;\n]+",
        r"\1 is <redacted>", text)
    text = _re.sub(
        r"(?i)\b(recovery[ _-]phrase|seed[ _-]phrase|"
        r"mnemonic(?:[ _-]phrase)?|otp[ _-]code|cvv|cvc|"
        r"iban|pass[ _-]?code|card[ _-]number)"
        r"\s*(?:is|are|was|were|[:=])?\s+[^.;\n]+",
        r"\1 is <redacted>", text)
    text = _re.sub(
        r"(?i)(\w[\w+.-]*://[^\s/:@]+:)[^\s/@]+(@)",
        r"\1<redacted>\2", text)
    text = _re.sub(
        r"(?i)\bauthorization\s*[:=]\s*(?:basic|bearer)(?:\s+token)?\s+\S+|[\"']?[\w-]*?(?:p[a4]ssw[o0]rd|passwd|passphrase|pass[\s_-]?code|pwd|secret(?:[\s_-]?(?:key|phrase))?|token|api[\s_-]?key|private[\s_-]?(?:key|phrase)|credentials?|cookie(?:\s+value)?|session(?:[\s_-]?(?:id|cookie|token|key))?|authorization|pin(?:[\s_-]?code)?|otp|cvv|cvc|iban|seed(?:[\s_-]?phrase)?|recovery[\s_-]?(?:phrase|code)|one[\s_-]?time[\s_-]?code|verification[\s_-]?code|security[\s_-]?code|access[\s_-]?code|auth[\s_-]?code|login[\s_-]?(?:code|details)|card[\s_-]?number|(?:bank[\s_-]?)?account[\s_-]?number|routing[\s_-]?number|sort[\s_-]?code|two[\s_-]?factor(?:[\s_-]?code)?|2fa(?:[\s_-]?code)?|wallet[\s_-]?seed)(?:\s+for\s+(?:the\s+)?[\w-]+)?[\"']?\s*(?:[:=]|\bis\b|\bare\b|\bwas\b|\bwere\b|\bvalue\b\s*(?:[:=]|\bis\b)?|-)\s*[\"']?[^\s\"']+|\b(?:password|passwd|pwd|passcode|card[\s_-]?number|iban|sort[\s_-]?code|wallet[\s_-]?seed|two[\s_-]?factor[\s_-]?code)\s+[^\s\"']+|\b(?:pin|otp|cvv|cvc)\s+(?=[^\s\"']*\d)[^\s\"']+|\b(?:bearer|basic)(?:\s+token)?\s+\S+",
        "<redacted>", text)
    return _scrub15_text(text)


# ------------------------------------------------------------- progress
#: Serialises heartbeat progress lines with the reply line: two
#: writers (heartbeat thread + main loop) share one stdout pipe,
#: and interleaved partial lines would desync the protocol.
_WRITE_LOCK = threading.Lock()

#: Methods whose honest duration is unbounded-ish (connect retries,
#: history warmup/fetch): a heartbeat proves the worker is alive
#: and names the stage, so the parent's stall deadline resets
#: instead of killing a slow-but-healthy call.  place_order/tick
#: are deliberately absent: a hung broker send / dead terminal
#: must still die on its own short bound, never heartbeat-extended.
_HEARTBEAT_METHODS = frozenset((
    "hello", "feed.connect", "feed.reconnect",
    "executor.connect",
    "feed.warm_start_all", "feed.warm_one", "feed.fetch_new_all",
    "feed.bars", "feed.bars_for", "feed.bars_range",
    "feed.ticks_range", "executor.copy_rates_h1"))


def _heartbeat_interval() -> float:
    """GS_MT5_HEARTBEAT_S, default 2s, validated to 0.05..30.

    Junk / out-of-range falls back to the default: a corrupt env
    must neither spam the pipe nor silence progress for a minute.
    """
    raw = os.environ.get("GS_MT5_HEARTBEAT_S")
    if raw is None or not str(raw).strip():
        return 2.0
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return 2.0
    if not math.isfinite(value) or not 0.05 <= value <= 30.0:
        return 2.0
    return value


class _ProgressTracker:
    """Current stage/detail for one in-flight request.

    Progress callbacks (feed/executor connect, warmup per-TF)
    update the stage; the heartbeat thread snapshots it.  Stage
    segments are timed so hello can report where its time went.
    Detail is secret-scrubbed on the way in: a connect callback
    echoing credentials must never ride a progress line.
    """

    def __init__(self, stage: str = "request") -> None:
        self._lock = threading.Lock()
        self._secrets: list[str] = []
        self._started = time.monotonic()
        self._started_wall = time.time()
        self._req_id: int | None = None
        self._seq = 1
        # Stage file read by the heartbeat PROCESS (spawned by
        # the entry shim before heavy imports): publishing the
        # stage here, before a blocking native call, is what
        # keeps progress flowing when that call holds the GIL
        # and the heartbeat thread cannot run.
        self._stage_file = os.environ.get("GS_MT5_STAGE_FILE")
        self._stage_started = self._started
        self._stage = self._clean(stage, 128) or "request"
        self._detail = ""
        self._segments: list[dict] = []

    def add_secret(self, value) -> None:
        if isinstance(value, str) and value:
            with self._lock:
                if value not in self._secrets:
                    self._secrets.append(value)

    def _clean(self, text, limit: int) -> str:
        _restore_pin14()
        if text is None:
            return ""
        try:
            cleaned = text if isinstance(text, str) else str(text)
        except Exception:  # noqa: BLE001 - progress never raises
            return ""
        cleaned = cleaned[:4000]
        for secret in list(self._secrets):
            cleaned = cleaned.replace(secret, "<redacted>")
        cleaned = _scrub_error(cleaned, None)
        cleaned = "".join(
            c if c.isprintable() else " " for c in cleaned)
        return cleaned.strip()[:limit]

    def set(self, stage, detail="") -> None:
        stage_s = self._clean(stage, 128)
        detail_s = self._clean(detail, 500)
        if not stage_s:
            return
        with self._lock:
            now = time.monotonic()
            if stage_s != self._stage:
                # Bounded: a stage-flapping callback must not
                # grow the hello result without limit.
                if len(self._segments) < 512:
                    self._segments.append({
                        "stage": self._stage,
                        "elapsed_s": round(
                            now - self._stage_started, 3)})
                self._stage = stage_s
                self._stage_started = now
            self._detail = detail_s
            self._seq += 1
        self._publish()

    def begin(self, req_id: int) -> None:
        with self._lock:
            self._req_id = req_id
            self._seq += 1
        self._publish()

    def finish(self) -> None:
        if not self._stage_file:
            return
        self._write_stage({"active": False, "seq": -1})

    def _publish(self) -> None:
        if not self._stage_file or self._req_id is None:
            return
        with self._lock:
            state = {"active": True, "req_id": self._req_id,
                     "seq": self._seq, "stage": self._stage,
                     "detail": self._detail,
                     "started_wall": self._started_wall}
        self._write_stage(state)

    def _write_stage(self, state: dict) -> None:
        tmp = f"{self._stage_file}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
            os.replace(tmp, self._stage_file)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def callback(self, stage, detail="", **_ignored) -> None:
        """progress(stage, detail) seam for connect calls."""
        self.set(stage, detail)

    def snapshot(self) -> dict:
        with self._lock:
            return {"stage": self._stage,
                    "detail": self._detail,
                    "elapsed_s": round(
                        time.monotonic() - self._started, 3)}

    def stages(self) -> list[dict]:
        """Timed stage segments, current stage included."""
        with self._lock:
            out = [dict(seg) for seg in self._segments]
            out.append({
                "stage": self._stage,
                "elapsed_s": round(
                    time.monotonic() - self._stage_started, 3)})
            return out


class _Heartbeat:
    """Emits progress lines while a long request is in flight.

    Line shape (never a reply: no ok/result/error keys):
    {"id": req_id, "progress": {"stage", "detail", "elapsed_s"}}
    """

    def __init__(self, out, req_id: int,
                 tracker: _ProgressTracker,
                 interval: float | None = None) -> None:
        self._out = out
        self._req_id = req_id
        self._tracker = tracker
        self._interval = (_heartbeat_interval()
                          if interval is None else interval)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, daemon=True,
            name="mt5-worker-heartbeat")
        self._thread.start()

    def stop(self) -> None:
        """Stop before the reply is written, so a progress line
        never lands after (or interleaved with) the reply."""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() \
                and thread is not threading.current_thread():
            thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            if self._stop.is_set():
                return
            line = json.dumps({
                "id": self._req_id,
                "progress": self._tracker.snapshot()})
            if not _write_line(self._out, line):
                return


def _accepts(fn, name: str) -> bool:
    """True when fn takes ``name`` (or **kwargs).  Lets the
    worker pass progress/attach_only to the connect seams that
    support them without breaking a plainer signature."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD
               for p in params.values())


# ------------------------------------------------------------------ JSON
_MAX_LINE = 64 * 1024 * 1024


def _valid_point(point) -> float | None:
    """A real MT5 point is 10^-digits (digits 0..10); anything
    else is absent evidence, never a conversion factor."""
    if isinstance(point, bool) \
            or not isinstance(point, (int, float)):
        return None
    point = float(point)
    if not math.isfinite(point):
        return None
    return point if any(
        abs(point - 10.0 ** (-d)) <= 10.0 ** (-d) * 1e-6
        for d in range(11)) else None


def _json_safe(value, _depth=0, _point=None):
    """Any worker result -> JSON-safe (never raises on known shapes).
    Exec6a: huge ints rode verbatim, an arbitrary object's
    __str__ could raise AFTER an order executed (turning a fill
    into a worker-error reply), and unbounded strings bloated
    the pipe."""
    # Cycle/deep nesting (exec8b) RecursionError'd the reply
    # after an order executed; bounded depth reads None.
    _restore_pin14()
    if _depth > 64:
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        stored = int.__int__(value)
        return stored if -2 ** 63 < stored < 2 ** 63 else None
    if isinstance(value, str):
        # Secret shapes inside result strings (exec11c): a
        # connect message carrying pwd=... rode the ok reply.
        return _scrub_error(
            str.__str__(value)[:100_000], None)
    if isinstance(value, float):
        stored_f = float.__float__(value)
        return stored_f if math.isfinite(stored_f) else None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.ndarray):
        return [_json_safe(v, _depth + 1)
                for v in value.tolist()]
    if isinstance(value, pd.DataFrame):
        if len(value) > 200_000 or len(value.columns) > 64:
            return None
        envelope = {
            "__dataframe__": True,
            "columns": [_scrub_error(str(c)[:64], None)
                        for c in value.columns],
            "index": [_json_safe(v, _depth + 1)
                      for v in value.index],
            "rows": [[_json_safe(v, _depth + 1) for v in row]
                     for row in value.itertuples(index=False,
                                                 name=None)],
        }
        # Spread rides in POINTS; carry the symbol's
        # measured point so the parent converts to price
        # before any vs-price check (points compared to
        # price rejected honest digits-3 gold bars).
        point = _valid_point(_point)
        if point is not None and "spread" in value.columns:
            envelope["point"] = point
        return envelope
    if isinstance(value, (pd.Timestamp, datetime)):
        try:
            # Evil tzinfo (exec13c): isoformat raising crashed
            # the reply after an order executed.
            return value.isoformat()
        except Exception:  # noqa: BLE001 - junk stamp absent
            return None
    if isinstance(value, dict):
        # Stored items (exec7a): a dict subclass whose items()
        # claimed clean facts over stored junk, or died
        # mid-iteration after an order executed.
        try:
            items = [(k, dict.__getitem__(value, k))
                     for k in dict.keys(value)]
        except Exception:  # noqa: BLE001 - corrupt container
            return None
        if len(items) > 100_000:
            return None
        out = {}
        for key, item in items:
            key_s = str.__str__(key) if isinstance(key, str) \
                else str(key)[:200]
            if key_s in out:
                return None     # duplicate wire key: ambiguous
            # Secrets never ride a result (exec9b): a result
            # dict carrying password/token leaked verbatim to
            # parent consumers and journals.
            out[key_s] = None if _is_secret_key(key_s) \
                else _json_safe(
                    item, _depth + 1, _point=_point)
        return out
    if isinstance(value, (list, tuple)):
        items = list(list.__iter__(value)) \
            if isinstance(value, list) \
            else list(tuple.__iter__(value))
        if len(items) > 1_000_000:
            return None
        return [_json_safe(v, _depth + 1, _point=_point)
                for v in items]
    if is_dataclass(value) and not isinstance(value, type):
        return _json_safe(asdict(value), _depth + 1,
                          _point=_point)
    # Unknown shapes are absent, never str() (exec9b): a
    # dying generator / arbitrary object rode as its repr
    # string and read as a legitimate result downstream.
    return None


def _feed_cfg(data) -> MT5FeedConfig:
    """MT5FeedConfig dict (JSON round-trip) -> config."""
    if data is not None and not isinstance(data, dict):
        raise TypeError("feed cfg is not an object")
    d = dict(data or {})
    # Respelled duplicate cfg keys (exec7a) are ambiguous
    # config, never last-one-wins.
    import unicodedata
    seen = set()
    for key in d:
        if not isinstance(key, str):
            raise TypeError("feed cfg key is not a string")
        norm = unicodedata.normalize(
            "NFKC", key).casefold().replace("_", "").replace(
                "-", "").replace("\u200b", "")
        if norm in seen:
            raise ValueError(f"feed cfg duplicate key {key!r}")
        seen.add(norm)
    for f in _FEED_TUPLE_FIELDS:
        if d.get(f) is not None:
            # A bare string tuple-ised into per-char TFs
            # (exec6a: "M1" -> ("M", "1")).
            if not isinstance(d[f], (list, tuple)) or any(
                    not isinstance(v, str) for v in d[f]):
                raise ValueError(f"feed cfg {f} is not a TF list")
            # Respelled/duplicate/empty TF roster (exec8b):
            # ["m1", "M1"] made the traded TF a coin flip and
            # [] silently resurrected the default stack.
            import re as _re
            if any(not _re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", v)
                   for v in d[f]) \
                    or len(set(d[f])) != len(d[f]) \
                    or (f == "granularities" and not d[f]):
                raise ValueError(f"feed cfg {f} is degenerate")
            d[f] = tuple(d[f])
    # Symbol identity exact (exec8b): "XAUUSD\u200b" / junk
    # shapes passed cfg floors (only whitespace/control were
    # refused) and flipped the traded instrument.
    symbol = d.get("symbol", "XAUUSD")
    if not isinstance(symbol, str) or not 1 <= len(symbol) <= 32 \
            or not (symbol[0].isascii() and symbol[0].isalnum()) \
            or not (symbol[-1].isascii() and symbol[-1].isalnum()) \
            or any(not (c.isascii()
                        and (c.isalnum() or c in "._-"))
                   for c in symbol):
        raise ValueError(f"feed cfg symbol {symbol!r} is junk")
    warm = d.get("warm_bars")
    if warm is not None:
        import re as _re
        if not isinstance(warm, dict) or any(
                not isinstance(k, str)
                or not _re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", k)
                or type(v) is not int or not 0 < v <= 200_000
                for k, v in warm.items()):
            raise ValueError("feed cfg warm_bars is degenerate")
    # Junk identity types (exec11c): login="123"/True floored
    # silently to attach-to-whatever-terminal; a corrupt hello
    # must refuse, never connect a different account shape.
    def _bad(field, ok):
        if field in d and d[field] is not None:
            try:
                good = ok(d[field])
            except (OverflowError, ValueError, TypeError):
                good = False    # huge int (exec12c) crashed float()
            if not good:
                raise ValueError(f"feed cfg {field} is junk")
    _bad("login", lambda v: type(v) is int
         and 0 < v <= 999_999_999_999)
    for _f in ("password", "server", "terminal_path",
               "warmup_cache_dir"):
        _bad(_f, lambda v: isinstance(v, str)
             and 0 < len(v) <= 512
             and all(c.isprintable() for c in v))
    _bad("utc_offset_hours", lambda v: type(v) in (int, float)
         and math.isfinite(float(v)) and -12.0 <= float(v) <= 14.0
         and abs(float(v) * 2 - round(float(v) * 2)) <= 1e-9)
    _bad("max_connect_attempts", lambda v: type(v) is int
         and 1 <= v <= 20)
    _bad("max_fetch_retries", lambda v: type(v) is int
         and 0 <= v <= 20)
    _bad("tick_interval", lambda v: type(v) in (int, float)
         and math.isfinite(float(v)) and 0 < float(v) <= 60.0)
    _bad("symbol_explicit", lambda v: isinstance(v, bool))
    return MT5FeedConfig(**d)


def _load_mt5_module(spec, kwargs):
    """``"dotted.path:Attr"`` -> an instantiated fake module (or the
    real MetaTrader5 module when spec names a module, not a class).
    None -> None (the feed/executor lazy-import the real package)."""
    if spec is None:
        return None
    # Junk falsy spec (exec7a: [], 0, False) silently meant
    # the REAL MetaTrader5 package — a corrupt hello must
    # never reach the live terminal by accident.
    if not isinstance(spec, str) or not spec.strip():
        raise TypeError("mt5_module spec is not a string")
    if kwargs is not None and not isinstance(kwargs, dict):
        raise TypeError("mt5_kwargs is not an object")
    mod_name, _, attr = spec.partition(":")
    mod = importlib.import_module(mod_name)
    obj = getattr(mod, attr) if attr else mod
    if isinstance(obj, type):
        return obj(**(kwargs or {}))
    return obj


# ---------------------------------------------------------------- worker
class _Worker:
    def __init__(self) -> None:
        self.feed: MT5Feed | None = None
        self.executor: MT5Executor | None = None
        self._die_next = False
        self._hello_done = False
        self._point_cache: dict[str, float] = {}
        # Single-flight connect state: hello runs the one real
        # connect; a re-dispatched connect while attached is a
        # cached no-op, never a second initialize/login.
        self._feed_connected = False
        self._executor_connected = False
        self._feed_connect_msg = ""
        self._executor_connect_msg = ""

    def _frame_point(self, result) -> float | None:
        """Measured point for a bar-frame result, else None.

        Spread is in points; the envelope carries the point
        so the parent converts before comparing to price.
        Cached per symbol (point/digits are symbol facts,
        not per-bar facts).  Unresolvable -> None: the
        parent falls back to the feed contract (integer
        points <= 1e6), never a cross-unit comparison."""
        frames = []
        if isinstance(result, pd.DataFrame):
            frames = [result]
        elif isinstance(result, dict):
            frames = [v for v in result.values()
                      if isinstance(v, pd.DataFrame)]
        if not any("spread" in f.columns for f in frames):
            return None
        symbol = getattr(getattr(self.feed, "cfg", None),
                         "symbol", None)
        if not isinstance(symbol, str) or not symbol:
            return None
        if symbol in self._point_cache:
            return self._point_cache[symbol]
        try:
            point, _digits = self.feed.symbol_point_digits(
                symbol)
        except Exception:  # noqa: BLE001 - fallback contract
            return None
        point = _valid_point(point)
        if point is not None:
            self._point_cache[symbol] = point
        return point

    # ------------------------------------------------------------ hello
    def hello(self, args: dict,
              tracker: _ProgressTracker | None = None) -> dict:
        if not isinstance(args, dict):
            raise TypeError("hello args are not an object")
        # One hello per worker (exec8b): a second hello
        # rebuilt feed+executor on a different account
        # mid-session, flipping login/trade_mode between
        # reads.  Respawn is a fresh process, fresh hello.
        if self._hello_done:
            raise RuntimeError("worker hello already done")
        # Envelope exact + falsy junk loud (exec8b):
        # feed=[]/0/"" silently connected the DEFAULT
        # terminal, mt5_kwargs=[] was ignored, and extra/
        # respelled keys (allow_live, Feed) rode unjudged.
        # All validation lands BEFORE anything connects.
        if any(key not in ("feed", "executor", "mt5_module",
                           "mt5_kwargs") for key in args):
            raise TypeError("hello args corrupt")
        feed_arg = args.get("feed")
        if feed_arg is not None and not isinstance(feed_arg, dict):
            raise TypeError("hello feed args are not an object")
        kwargs_arg = args.get("mt5_kwargs")
        if kwargs_arg is not None \
                and not isinstance(kwargs_arg, dict):
            raise TypeError("hello mt5_kwargs is not an object")
        ex_kw = args.get("executor")
        if ex_kw is None:
            ex_kw = {}
        if not isinstance(ex_kw, dict) or any(
                key not in ("deviation", "magic", "connect",
                            "allow_live")
                for key in ex_kw):
            raise TypeError("hello executor args corrupt")
        conn = ex_kw.get("connect")
        if conn is None:
            conn = {}
        if not isinstance(conn, dict) or any(
                key not in ("path", "login", "password",
                            "server")
                for key in conn):
            raise TypeError("hello connect args corrupt")
        feed_cfg = _feed_cfg(feed_arg or {})
        # One account identity (exec9b): feed demo evidence
        # must never inherit onto an executor connected to a
        # different login/server by explicit hello connect.
        # One-sided identity too (exec10c): feed attach
        # (login None) beside an explicit executor login
        # connected the executor to an account the feed
        # never proved; the terminal pin is identity too.
        for field, feed_val in (
                ("login", feed_cfg.login),
                ("password", feed_cfg.password),
                ("server", feed_cfg.server),
                ("path", feed_cfg.terminal_path)):
            conn_val = conn.get(field)
            if conn_val is not None and conn_val != feed_val:
                raise TypeError(
                    f"hello connect {field} differs from feed "
                    "cfg — one account identity only")
        if tracker is None:
            tracker = _ProgressTracker("hello")
        # Progress detail scrub knows the real credential value,
        # not just password= shapes.
        tracker.add_secret(feed_cfg.password)
        tracker.add_secret(conn.get("password"))
        tracker.set("mt5_import",
                    "loading MetaTrader5 module")
        mt5 = _load_mt5_module(args.get("mt5_module"),
                               kwargs_arg or {})
        tracker.set("hello_build",
                    "building feed and executor")
        if not getattr(feed_cfg, "warmup_cache_dir", None):
            # Cache ON by default (owner opt-out via env):
            # hello cfg carried None, so symbol-map/offset
            # never persisted and restarts refetched warmup.
            from ..feed.mt5 import default_warmup_cache_dir
            feed_cfg.warmup_cache_dir = \
                default_warmup_cache_dir()
        self.feed = MT5Feed(feed_cfg, mt5_module=mt5)
        # Same sanitizers as the parent proxy (order4 audit):
        # int() raised on junk hello values (dead hello, no
        # executor) and coerced "30"/True to values the parent
        # never agreed to.  Junk is the shared default.
        self.executor = MT5Executor(
            mt5_module=mt5,
            deviation=sanitize_deviation(ex_kw.get("deviation", 20)),
            magic=sanitize_magic(ex_kw.get("magic", 260101)),
            # --allow-live reaches the worker executor's demo
            # gate; literal True only, junk stays demo-only.
            allow_live=ex_kw.get("allow_live") is True)
        # Connect on startup — and re-connect after a respawn, so
        # the first call after a death never hits an unconnected
        # terminal.  A failed connect is a normal result (the
        # parent's run() raises on it, as it does today), never a
        # dead pipe.  The executor's connect args default to the
        # feed cfg's (terminal pin + credentials) unless hello
        # carried explicit ones.
        tracker.set("feed_connect")
        feed_kwargs = {}
        if _accepts(self.feed.connect, "progress"):
            feed_kwargs["progress"] = tracker.callback
        feed_ok, feed_msg = self.feed.connect(**feed_kwargs)
        conn = {"path": conn.get("path")
                if conn.get("path") is not None
                else feed_cfg.terminal_path,
                "login": conn.get("login")
                if conn.get("login") is not None
                else feed_cfg.login,
                "password": conn.get("password")
                if conn.get("password") is not None
                else feed_cfg.password,
                "server": conn.get("server")
                if conn.get("server") is not None
                else feed_cfg.server}
        if feed_ok:
            # One process-global MT5 connection: the feed's
            # connect already initialised + logged in this
            # terminal.  A second executor login is pure risk
            # (and pure latency) — attach to the live session
            # and verify it instead.  No credentials are handed
            # over again on this leg.
            tracker.set("executor_attach")
            exec_kwargs: dict = {"path": conn.get("path")}
            if _accepts(self.executor.connect, "attach_only"):
                exec_kwargs["attach_only"] = True
        else:
            tracker.set("executor_connect")
            exec_kwargs = {
                "path": conn.get("path"),
                "login": conn.get("login"),
                "password": conn.get("password"),
                "server": conn.get("server")}
        if _accepts(self.executor.connect, "progress"):
            exec_kwargs["progress"] = tracker.callback
        if not feed_ok and any(marker in str(feed_msg)
                               for marker in (
                                   "authorization failed",
                                   "No IPC",
                                   "stage terminal_discover")):
            # Same terminal/credentials: a second executor
            # login burns the same failure again (live
            # 2026-12-22 auth loop).  Name the skip.
            exec_ok, exec_msg = False, (
                "executor connect skipped: feed connect "
                "failed on terminal/credentials — fix that "
                "first (see feed message)")
            tracker.set("executor_connect", exec_msg)
        else:
            exec_ok, exec_msg = self.executor.connect(
                **exec_kwargs)
        self._feed_connected = feed_ok is True
        self._executor_connected = exec_ok is True
        self._feed_connect_msg = str(feed_msg)
        self._executor_connect_msg = str(exec_msg)
        self._hello_done = True
        return {"feed_connect": [feed_ok, feed_msg],
                "executor_connect": [exec_ok, exec_msg],
                "symbol": self.feed.cfg.symbol,
                "stages": tracker.stages()}

    # ---------------------------------------------------------- dispatch
    def _apply_feed_cfg(self, cfg_data, method=None) -> None:
        # Smuggled cfg (exec8b): feed_cfg rode ANY non-hello
        # call — ping / executor.place_order flipped the
        # worker symbol/login before the order — and falsy
        # junk / {} was silently ignored or reset defaults.
        # Only feed.* calls carry cfg, as a non-empty object.
        if cfg_data is None:
            return
        if not isinstance(method, str) \
                or not method.startswith("feed."):
            raise TypeError(
                "feed_cfg rides feed.* calls only")
        if not isinstance(cfg_data, dict) or not cfg_data:
            raise TypeError("feed_cfg is not a non-empty object")
        if self.feed is not None:
            new_cfg = _feed_cfg(cfg_data)
            # Credential identity is hello/connect business
            # (exec9b): a feed.* envelope flipping login/
            # password/server re-pointed the next respawn /
            # reconnect at another account.  A redacted
            # password (None) preserves the existing one.
            current = self.feed.cfg
            # Credential mint from absent (exec10c): login/
            # server flipping None->value on a tick envelope
            # re-pointed the next reconnect at an account
            # hello never proved.  Any change refuses.
            for field in ("login", "server"):
                if getattr(new_cfg, field, None) != getattr(
                        current, field, None):
                    raise TypeError(
                        f"feed_cfg {field} change refused — "
                        "identity changes via hello/connect")
            for field in ("terminal_path", "warmup_cache_dir",
                          "utc_offset_hours"):
                old = getattr(current, field, None)
                new = getattr(new_cfg, field, None)
                if old is not None and new is not None \
                        and old != new:
                    raise TypeError(
                        f"feed_cfg {field} change refused — "
                        "identity changes via hello/connect")
                if new is None:
                    setattr(new_cfg, field, old)
            if new_cfg.password is None:
                new_cfg.password = getattr(
                    current, "password", None)
            elif new_cfg.password != getattr(
                    current, "password", None):
                raise TypeError(
                    "feed_cfg password change refused — "
                    "identity changes via hello/connect")
            # Symbol flip (exec10c): a tick envelope flipping
            # XAUUSD->EURUSD fetched foreign bars as gold;
            # only the broker gold-variant sync stands.
            import re as _re
            _gold = r"XAUUSD(?:[._-][A-Za-z0-9]{1,6}|[A-Za-z])?"
            if new_cfg.symbol != current.symbol and not (
                    _re.fullmatch(_gold, current.symbol or "")
                    and _re.fullmatch(_gold, new_cfg.symbol)):
                raise TypeError(
                    "feed_cfg symbol change refused — foreign "
                    "instrument never flips the book")
            self.feed.cfg = new_cfg

    def _coerce_args(self, method: str, args: dict) -> dict:
        """JSON args -> the Python shapes the method expects."""
        if method == "feed.fetch_new_all":
            since = args.get("since_by_tf") or {}
            import re as _re
            if not isinstance(since, dict) or any(
                    not isinstance(k, str)
                    or not _re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", k)
                    or not isinstance(v, str) or len(v) > 64
                    for k, v in since.items()):
                raise TypeError("since_by_tf is not a TF map")
            tfs = args.get("tfs")
            if tfs is not None and (
                    not isinstance(tfs, list) or len(tfs) > 64
                    or any(not isinstance(t, str)
                           or not _re.fullmatch(
                               r"[A-Z][A-Z0-9]{0,7}", t)
                           for t in tfs)
                    or len(set(tfs)) != len(tfs)):
                raise TypeError("tfs roster is corrupt")
            args = dict(args, since_by_tf={
                k: pd.Timestamp(v) for k, v in since.items()})
        elif method in ("feed.ticks_range", "feed.bars_range"):
            if not isinstance(args.get("start"), str) \
                    or not isinstance(args.get("end"), str):
                raise TypeError("range bounds are not ISO strings")
            start = datetime.fromisoformat(args["start"])
            end = datetime.fromisoformat(args["end"])
            if end < start:
                raise TypeError("range end precedes start")
            args = dict(args, start=start, end=end)
        elif method == "executor.place_order":
            if set(args) != {"request"}:
                raise TypeError("place_order args corrupt")
            request = args.get("request")
            if not isinstance(request, dict):
                raise TypeError("place_order request is not "
                                "an object")
            # Exec15b: encoded/authority/pass extra or
            # dissent comment in the wire request refused
            # pre-send, never dispatched to the executor.
            if _extra_dissent15(request, (
                    "symbol", "direction", "volume",
                    "stop_loss", "entry_ref", "take_profit",
                    "targets", "atr", "risk_money",
                    "alert_id", "bar_index", "magic",
                    "comment", "order_kind", "order_price",
                    "is_scalp", "is_layer",
                    "structural_stop")):
                raise TypeError(
                    "place_order request carries dissent")
            args = dict(args, request=OrderRequest(**request))
        return args

    def dispatch(self, method: str, args: dict,
                 tracker: _ProgressTracker | None = None) -> object:
        if method == "ping":
            return {"pong": True}
        if method == "die":
            sys.stdout.flush()
            sys.stderr.flush()
            # The POSIX kill signal does not exist on Windows —
            # the AttributeError landed BEFORE os._exit, so the
            # injected hard-kill never killed the worker on
            # the box it exists to test.  os._exit is the
            # hard kill on every platform.
            os._exit(137)
        if method == "die_next":
            self._die_next = True
            return {"armed": True}
        if self._die_next and method.startswith(
                ("feed.", "executor.")):
            self._die_next = False
            sys.stdout.flush()
            sys.stderr.flush()
            # The POSIX kill signal does not exist on Windows —
            # the AttributeError landed BEFORE os._exit, so the
            # injected hard-kill never killed the worker on
            # the box it exists to test.  os._exit is the
            # hard kill on every platform.
            os._exit(137)
        if not isinstance(method, str) or not isinstance(args, dict):
            raise TypeError(f"unknown worker method {method!r}")
        args = self._coerce_args(method, dict(args))
        # Allowlist only (exec9b; exec6a barred privates):
        # any other public attribute/method on the owned
        # objects dispatched by name over the wire.
        allowed = {
            "feed": frozenset((
                "available", "connect", "reconnect",
                "shutdown", "bars_for",
                "bars", "bars_range", "warm_start_all",
                "warm_tfs", "warm_one", "fetch_new_all",
                "poll_status", "tick", "ticks_range",
                "market_open", "order_margin", "account_state",
                "open_positions")),
            "executor": frozenset((
                "connect", "shutdown", "ping", "copy_rates_h1",
                "symbol_spec", "account_state", "positions",
                "place_order", "pending_orders",
                "cancel_pending", "modify_sl",
                "sl_constraints", "close_position",
                "close_all", "closing_deal")),
        }
        for prefix, owner in (("feed.", self.feed),
                              ("executor.", self.executor)):
            if method.startswith(prefix):
                name = method[len(prefix):]
                if name not in allowed[prefix[:-1]]:
                    raise RuntimeError(
                        f"unknown worker method {method!r}")
                if owner is None:
                    raise RuntimeError(
                        f"worker {prefix[:-1]} not built (no hello)")
                if method == "executor.connect" \
                        and self.feed is not None:
                    cfg = self.feed.cfg
                    # Terminal pin + one-sided identity
                    # (exec10c): path flipping to another
                    # terminal install, or a login minted
                    # where the feed attached, split the
                    # one connection into two accounts.
                    args = dict(args)
                    for field, old in (
                            ("login", cfg.login),
                            ("password", cfg.password),
                            ("server", cfg.server),
                            ("path", cfg.terminal_path)):
                        new = args.get(field)
                        if new is not None and new != old:
                            raise TypeError(
                                f"executor connect {field} "
                                "differs from feed cfg — one "
                                "account identity only")
                        if new is None:
                            args[field] = old
                if tracker is None:
                    tracker = _ProgressTracker(method)
                fn = getattr(owner, name)
                call_args = dict(args)
                if method == "feed.warm_start_all":
                    # Per-TF progress -> stage warmup:<TF>, so
                    # the heartbeat (and a stall death) names
                    # the timeframe being warmed.
                    def _warm_progress(tf, *rest):
                        detail = ""
                        if rest:
                            detail = (
                                f"{rest[0]} bars"
                                + (f" in {float(rest[1]):.1f}s"
                                   if len(rest) > 1
                                   and isinstance(
                                       rest[1], (int, float))
                                   else "")
                                + (" (cached)"
                                   if len(rest) > 2 and rest[2]
                                   else ""))
                        tracker.set(f"warmup:{tf}", detail)

                    if _accepts(fn, "progress"):
                        call_args["progress"] = _warm_progress
                    else:
                        call_args.pop("progress", None)
                    # Stage-level progress (warmup_<TF> substeps)
                    # rides the tracker -> stage file -> heartbeat
                    # process, so copy_rates chunks reset the
                    # parent stall detector even GIL-blocked.
                    if _accepts(fn, "stage_progress"):
                        call_args["stage_progress"] = \
                            tracker.callback
                    else:
                        call_args.pop("stage_progress", None)
                elif method in ("feed.connect",
                                "feed.reconnect",
                                "executor.connect"):
                    tracker.add_secret(call_args.get("password"))
                    # Progress/attach seams are worker-owned:
                    # wire junk under those names never reaches
                    # the connect call.
                    for seam in ("progress", "attach_only",
                                 "budget_seconds"):
                        call_args.pop(seam, None)
                    if method == "feed.reconnect":
                        tracker.set(
                            "feed_reconnect",
                            "re-establishing terminal session")
                        call_args = {}
                    if _accepts(fn, "progress"):
                        call_args["progress"] = tracker.callback
                elif method == "feed.warm_one":
                    tf = call_args.get("tf")
                    if isinstance(tf, str) and tf:
                        tracker.set(f"warmup_{tf}", "start")
                    call_args.pop("progress", None)
                    if _accepts(fn, "progress"):
                        call_args["progress"] = tracker.callback
                # Single-flight connect (P0): hello already ran
                # the one real connect.  A re-dispatched connect
                # while attached is a cached no-op — never a
                # second initialize/login (the runner's old
                # feed+executor re-dispatch re-ran credential
                # login after attach fallback: auth -6).
                if method == "feed.connect" \
                        and getattr(self, "_feed_connected", False):
                    return True, (
                        self._feed_connect_msg
                        or "connected") + (
                        " (already connected — single-flight, "
                        "no re-login)")
                if method == "executor.connect" \
                        and getattr(self, "_executor_connected",
                                    False) \
                        and getattr(self, "_feed_connected", False):
                    return True, (
                        self._executor_connect_msg
                        or "connected (attach_only)") + (
                        " (already connected — single-flight, "
                        "no re-login)")
                if method == "executor.connect" \
                        and getattr(self, "_feed_connected", False):
                    # Feed session live: attach-only end-to-end.
                    # Credentials are stripped, never handed to
                    # initialize(login) again.
                    tracker.set("executor_attach")
                    call_args = {
                        "path": call_args.get("path")}
                    if _accepts(fn, "attach_only"):
                        call_args["attach_only"] = True
                    if _accepts(fn, "progress"):
                        call_args["progress"] = tracker.callback
                result = fn(**call_args)
                if method in ("feed.connect", "feed.reconnect",
                              "executor.connect"):
                    ok = isinstance(result, (tuple, list)) \
                        and len(result) == 2 \
                        and result[0] is True
                    msg = str(result[1]) if isinstance(
                        result, (tuple, list)) \
                        and len(result) == 2 else str(result)
                    if method == "executor.connect":
                        self._executor_connected = ok
                        self._executor_connect_msg = msg
                    else:
                        self._feed_connected = ok
                        self._feed_connect_msg = msg
                        if method == "feed.reconnect" and ok \
                                and self.executor is not None:
                            # Reconnect shut the process-global
                            # session down and rebuilt it: the
                            # executor re-attaches (attach-only,
                            # no credential login) or the pair
                            # is honestly not connected.
                            tracker.set("executor_attach")
                            ex_kwargs: dict = {
                                "path": getattr(
                                    self.feed.cfg,
                                    "terminal_path", None)}
                            if _accepts(self.executor.connect,
                                        "attach_only"):
                                ex_kwargs["attach_only"] = True
                            if _accepts(self.executor.connect,
                                        "progress"):
                                ex_kwargs["progress"] = \
                                    tracker.callback
                            ex_ok, ex_msg = \
                                self.executor.connect(**ex_kwargs)
                            self._executor_connected = \
                                ex_ok is True
                            self._executor_connect_msg = \
                                str(ex_msg)
                            if ex_ok is not True:
                                return False, (
                                    "stage feed_reconnect: feed "
                                    f"reconnected ({msg}) but "
                                    "executor attach failed: "
                                    f"{ex_msg}")
                            return True, (
                                "stage feed_reconnect: "
                                f"{msg}; executor re-attached "
                                f"({ex_msg})")
                        if method == "feed.reconnect":
                            self._executor_connected = False
                            if "feed_reconnect" not in msg:
                                return ok, (
                                    "stage feed_reconnect: "
                                    f"{msg}")
                elif method in ("feed.shutdown",
                                "executor.shutdown"):
                    # shutdown() is process-global: both halves
                    # lose the session, whatever was asked.
                    self._feed_connected = False
                    self._executor_connected = False
                return result
        raise RuntimeError(f"unknown worker method {method!r}")


def _write_line(out, text: str) -> bool:
    """One reply line to stdout. False when the pipe is dead.

    The engine died first and closed the read end — on Windows the write
    raises EINVAL (the broken-pipe errno). The caller ends the loop cleanly
    instead of dying with a traceback that reads as the killer (2026-12-07:
    the worker's EINVAL was the aftermath of the engine's taskkill, not its
    cause). When the engine is alive, the EOF makes it respawn the worker on
    the next call, as designed.
    """
    try:
        with _WRITE_LOCK:
            out.write(text + "\n")
            out.flush()
    except OSError:
        return False
    return True


def main(first_line: str | None = None) -> int:
    worker = _Worker()
    out = sys.stdout
    # Replayed request ids (exec11c): a duplicated line
    # re-dispatched — a duplicated place_order line sent the
    # order twice.  Ids are monotonic per client; a replay
    # returns the cached reply, an id reused for a different
    # payload or regressing past the cache refuses dispatch.
    _seen: dict[int, tuple[str, str]] = {}
    _max_id = -1
    while True:
        # Bounded line (exec6a): an over-cap request desyncs
        # the protocol — end the loop, parent respawns.
        if first_line is not None:
            raw, first_line = first_line, None
        else:
            raw = sys.stdin.readline(_MAX_LINE + 1)
        if not raw or len(raw) > _MAX_LINE:
            break
        line = raw.strip()
        if not line:
            continue
        try:
            # Duplicate keys / NaN constants (exec7a):
            # {"ticket":5001,"ticket":9999} last-won onto a
            # position nobody named; bare NaN is not JSON.
            def _pairs(pairs):
                out = {}
                seen = set()
                for key, value in pairs:
                    # Respelled duplicate (exec13c):
                    # {"method":..,"method\u200b":..} last-won
                    # beside the exact envelope field.
                    canon = _key_norm(key) \
                        if isinstance(key, str) else key
                    canons = {canon, *_stems15(key)} \
                        if isinstance(key, str) else {canon}
                    if key in out or canons & seen:
                        raise ValueError(
                            f"duplicate key {key!r}")
                    seen.update(canons)
                    out[key] = value
                return out

            def _constant(name):
                raise ValueError(f"non-JSON constant {name}")

            req = json.loads(line, object_pairs_hook=_pairs,
                             parse_constant=_constant)
            if not isinstance(req, dict):
                raise TypeError("request is not an object")
            if any(key not in ("id", "method", "args",
                               "feed_cfg") for key in req):
                raise TypeError("request envelope corrupt")
        except Exception as exc:  # noqa: BLE001 - malformed line
            # A non-dict line (exec6a: [1,2]) crashed the loop
            # on req.get — the worker died on junk input.
            if not _write_line(out, json.dumps(
                    {"id": None, "ok": False,
                     "error": f"bad request line: {exc}"})):
                break
            continue
        req_id = req.get("id")
        if type(req_id) is not int or not 0 <= req_id < 2 ** 63:
            req_id = None
        if req_id is not None and req_id in _seen:
            _payload, _cached = _seen[req_id]
            if _payload == line:
                if not _write_line(out, _cached):
                    break
            else:
                if not _write_line(out, json.dumps(
                        {"id": req_id, "ok": False,
                         "error": "request id replayed with a "
                                  "different payload — refused",
                         "symbol": None})):
                    break
            continue
        if req_id is not None and req_id < _max_id:
            if not _write_line(out, json.dumps(
                    {"id": req_id, "ok": False,
                     "error": "request id regressed — replay "
                              "refused", "symbol": None})):
                break
            continue
        method = req.get("method", "")
        args = req.get("args")
        if args is None:
            args = {}
        heartbeat = None
        tracker = None
        try:
            if req_id is not None and isinstance(args, dict) \
                    and method in _HEARTBEAT_METHODS:
                tracker = _ProgressTracker(method)
                tracker.add_secret(getattr(
                    getattr(worker.feed, "cfg", None),
                    "password", None))
                tracker.begin(req_id)
                # Heartbeat process (entry shim) emits from
                # the stage file; the thread is only the
                # direct-spawn fallback — it starves under a
                # GIL-holding native call.
                if not os.environ.get("GS_MT5_HEARTBEAT_PROC"):
                    heartbeat = _Heartbeat(out, req_id, tracker)
                    heartbeat.start()
            if not isinstance(args, dict):
                raise TypeError("request args are not an object")
            if method == "hello":
                if req.get("feed_cfg") is not None:
                    raise TypeError(
                        "feed_cfg does not ride hello")
                result = worker.hello(args, tracker)
            else:
                worker._apply_feed_cfg(req.get("feed_cfg"),
                                       method)
                result = worker.dispatch(method, args, tracker)
            symbol = worker.feed.cfg.symbol \
                if worker.feed is not None else None
            if not isinstance(symbol, str) \
                    or not 1 <= len(symbol) <= 32:
                symbol = None
            reply = {"id": req_id, "ok": True,
                     "result": _json_safe(
                         result,
                         _point=worker._frame_point(result)),
                     "symbol": symbol}
        except Exception as exc:  # noqa: BLE001 - reply, never die
            symbol = worker.feed.cfg.symbol \
                if worker.feed is not None else None
            if not isinstance(symbol, str) \
                    or not 1 <= len(symbol) <= 32:
                symbol = None
            error = f"{type(exc).__name__}: {exc}"
            # Scrub the known credential + password= shapes
            # (exec9b): a connect exception echoing the
            # password rode the error reply to journals.
            known_pw = getattr(
                getattr(worker.feed, "cfg", None),
                "password", None) if worker.feed else None
            error = _scrub_error(error, known_pw)
            reply = {"id": req_id, "ok": False,
                     "error": error[:2000],
                     "symbol": symbol}
        if heartbeat is not None:
            heartbeat.stop()
        if tracker is not None:
            tracker.finish()
        _reply_line = json.dumps(reply)
        if req_id is not None:
            _seen[req_id] = (line, _reply_line)
            _max_id = max(_max_id, req_id)
            while len(_seen) > 128:
                _seen.pop(next(iter(_seen)))
        if not _write_line(out, _reply_line):
            break
    return 0


# Callback pin (exec14c): a progress seam rebinding the
# scrub/secret judges must not disarm the next reply.
_PIN14_FUNCS = {}


def _restore_pin14() -> None:
    for _name, _pinned in _PIN14_FUNCS.items():
        if globals().get(_name) is not _pinned:
            globals()[_name] = _pinned


for _pin14_name in ("_key_norm", "_is_secret_key",
                    "_fold_secret_text", "_scrub_error",
                    "_json_safe", "_feed_cfg",
                    "_extra_dissent15", "_scrub15_text",
                    "_secret_key15", "_stems15"):
    _PIN14_FUNCS[_pin14_name] = globals()[_pin14_name]
del _pin14_name

if __name__ == "__main__":
    raise SystemExit(main())
