"""Isolated MT5 feed + executor: proxies over the stdio JSON-lines
worker (:mod:`goldenswing.execution.mt5_worker`).

One worker owns ALL MetaTrader5 imports — the parent never imports
the package.  One :class:`_WorkerClient` is shared by one
:class:`IsolatedMT5Feed` + one :class:`IsolatedMT5Executor` (one
worker process = one MT5 connection: ``initialize`` is
process-global, so the feed and the executor MUST share it; use
:func:`isolated_pair` to build both).

Duck-type compatible with :class:`goldenswing.feed.mt5.MT5Feed` /
:class:`goldenswing.execution.mt5.MT5Executor`: same method names
and signatures the runner uses, same return shapes (DataFrames,
dataclasses, tuples) — the JSON boundary is invisible to callers.

A native hard-kill (the worker dying mid-call: segfault,
``os._exit``, external termination) raises
:class:`NativeCallKilled` carrying the exact method + args + worker
pid.  The kill is named at detection time — journal (via the
runner-wired ``on_native_kill`` callback), console, and an
``mt5_NATIVE_KILL`` marker next to the journal — then the worker is
respawned lazily on the next call and the engine continues.

Timeouts are per method STALL bounds, with reasons: the worker
heartbeats progress lines during hello / long dispatch, and each
valid progress line resets the stall deadline — a slow-but-healthy
connect or warmup is never killed for merely being slow, while a
worker that goes silent dies named by its last stage.  A 600s
total cap bounds even a progressing call.  Stall bounds: hello
60s of silence (progress keeps it alive), connect 180s, a history
fetch is long (warm_start_all 300s), place_order is bounded
(120s — a broker send that hangs that long is dead, and it never
heartbeats), a tick is short (10s), everything else 60s.
"""
from __future__ import annotations

import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from ..console import child_env
from ..feed.mt5 import MT5FeedConfig
from .executor import (
    AccountState,
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
    _integral,
    _num,
    _stored_str,
    snapshot_order_request,
)
from .manager import _BAR_ENCLOSED14, _marker_decode14
from .mt5 import (
    _extra_dissent15,
    _scrub15_text,
    _secret_key15,
    _stems15,
    sanitize_deviation,
    sanitize_magic,
)
from .risk import SymbolSpec

# (mt5.py imports MetaTrader5 lazily, so the parent may import
# the shared sanitizers above — one deviation/magic value on
# both sides of the wire, never two coercions that disagree.)
REPO_ROOT = Path(__file__).resolve().parent.parent.parent

#: Method -> seconds to wait for the worker's reply (see module doc).
_TIMEOUTS: dict[str, float] = {
    "hello": 60.0,
    "feed.connect": 180.0,
    "feed.reconnect": 180.0,
    "executor.connect": 180.0,
    "feed.warm_start_all": 300.0,
    "feed.warm_one": 120.0,
    "feed.fetch_new_all": 120.0,
    "executor.place_order": 120.0,
    "feed.tick": 10.0,
}
_DEFAULT_TIMEOUT = 60.0
#: Hard total cap per request, however healthy its progress:
#: progress resets the stall deadline, never this one.
_TOTAL_CAP_S = 600.0
#: Stages that are one blocking native call: heartbeat
#: progress proves the worker process lives, but the SAME
#: stage+detail ageing past this bound means the native call
#: itself is hung (initialize never returned) — kill with the
#: stage named instead of riding the 600s total cap.  Default
#: matches the connect budget; a 70s slow login lives.
_STAGE_LIMIT_DEFAULT_S = 150.0
_BLOCKING_STAGES = frozenset((
    "worker_start", "mt5_import", "hello_build",
    "feed_connect", "feed_reconnect",
    "executor_connect", "executor_attach",
    "terminal_discover", "initialize", "terminal_info",
    "symbol_resolve", "identity_verify", "calibrate"))


def _is_blocking_stage(stage) -> bool:
    """Blocking native-call stage: fixed set + warmup_<TF> /
    warmup:<TF> (copy_rates chunk/delta).  Heartbeat progress
    resets the stall bound, but the same warmup substep ageing
    past the stage limit is a hung copy_rates — killed named
    (warmup_MN1 chunk…), never riding the 600s total cap and
    never dying as generic 'hello' silence."""
    return isinstance(stage, str) and (
        stage in _BLOCKING_STAGES
        or stage.startswith(("warmup_", "warmup:")))


def _stage_limit_s() -> float:
    raw = os.environ.get("GS_MT5_STAGE_LIMIT_S")
    try:
        value = float(str(raw).strip()) if raw else \
            _STAGE_LIMIT_DEFAULT_S
    except (TypeError, ValueError):
        return _STAGE_LIMIT_DEFAULT_S
    return value if 0.5 <= value <= _TOTAL_CAP_S \
        else _STAGE_LIMIT_DEFAULT_S


#: Worker import stages are NOT native calls: a slow disk /
#: loaded box legitimately spends tens of seconds importing
#: pandas + engine modules before hello.  Applying a scaled
#: native-call limit (tests set 3-10s to kill a hung
#: initialize/copy_rates fast) to worker_start killed healthy
#: workers mid-import, named as a native stall.  Import stages
#: keep a floor; native stages keep the configured limit.
_IMPORT_STAGES = frozenset((
    "worker_start", "mt5_import", "hello_build"))
_IMPORT_STAGE_FLOOR_S = 60.0


def _stage_limit_for(stage, base: float) -> float:
    if stage in _IMPORT_STAGES:
        return max(base, _IMPORT_STAGE_FLOOR_S)
    return base
#: One JSON-lines reply cap (warmup frames are the big ones;
#: 64MiB is far beyond a real reply, far below memory death).
_MAX_LINE = 64 * 1024 * 1024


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
    """Invisible/confusable label dress folded (exec13c)."""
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


def _scrub_text(value, limit: int = 200) -> str:
    """One string with secret shapes removed, truncated.

    The bare credential field names go too: a kill report must
    carry neither the secret value nor the field it rode in.
    """
    _restore_pin14()
    text = _fold_secret_text(
        str.__str__(value) if isinstance(value, str)
        else str(value))
    from .mt5_config import _redact_encoded_label13
    text = _redact_encoded_label13(text)
    # Phrase tail + parenthetical dress (exec13c): a
    # "password (rot13) is ..." tail rode past the plain
    # phrase scan; folded confusable labels judged too.
    text = re.sub(
        r"(?i)\b(password|passwd|passphrase|"
        r"pass[ _-]?code|secret(?:[ _-](?:phrase|key))?|"
        r"seed[ _-]phrase|recovery[ _-]phrase|"
        r"private[ _-](?:key|phrase)|"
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
    text = re.sub(
        r"(?i)\b(recovery[ _-]phrase|seed[ _-]phrase|"
        r"mnemonic(?:[ _-]phrase)?|otp[ _-]code|cvv|cvc|"
        r"iban|pass[ _-]?code|card[ _-]number)"
        r"\s*(?:is|are|was|were|[:=])?\s+[^.;\n]+",
        r"\1 is <redacted>", text)
    text = re.sub(
        r"(?i)(\w[\w+.-]*://[^\s/:@]+:)[^\s/@]+(@)",
        r"\1<redacted>\2", text)
    text = re.sub(
        r"(?i)\bauthorization\s*[:=]\s*(?:basic|bearer)(?:\s+token)?\s+\S+|[\"']?[\w-]*?(?:p[a4]ssw[o0]rd|passwd|passphrase|pass[\s_-]?code|pwd|secret(?:[\s_-]?(?:key|phrase))?|token|api[\s_-]?key|private[\s_-]?(?:key|phrase)|credentials?|cookie(?:\s+value)?|session(?:[\s_-]?(?:id|cookie|token|key))?|authorization|pin(?:[\s_-]?code)?|otp|cvv|cvc|iban|seed(?:[\s_-]?phrase)?|recovery[\s_-]?(?:phrase|code)|one[\s_-]?time[\s_-]?code|verification[\s_-]?code|security[\s_-]?code|access[\s_-]?code|auth[\s_-]?code|login[\s_-]?(?:code|details)|card[\s_-]?number|(?:bank[\s_-]?)?account[\s_-]?number|routing[\s_-]?number|sort[\s_-]?code|two[\s_-]?factor(?:[\s_-]?code)?|2fa(?:[\s_-]?code)?|wallet[\s_-]?seed)(?:\s+for\s+(?:the\s+)?[\w-]+)?[\"']?\s*(?:[:=]|\bis\b|\bare\b|\bwas\b|\bwere\b|\bvalue\b\s*(?:[:=]|\bis\b)?|-)\s*[\"']?[^\s\"']+|\b(?:password|passwd|pwd|passcode|card[\s_-]?number|iban|sort[\s_-]?code|wallet[\s_-]?seed|two[\s_-]?factor[\s_-]?code)\s+[^\s\"']+|\b(?:pin|otp|cvv|cvc)\s+(?=[^\s\"']*\d)[^\s\"']+|\b(?:bearer|basic)(?:\s+token)?\s+\S+",
        "<redacted>", text)
    text = re.sub(r"(?i)\b(password|passwd|login)\b",
                  "<redacted>", text)
    return _scrub15_text(text)[:limit]


def _redact_args(value, _depth=0):
    """Args with secret values removed (exec9b): a
    connect/hello death printed the MT5 password to console,
    marker file and journal callback verbatim."""
    _restore_pin14()
    if _depth > 6:
        return "<...>"
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if _is_secret_key(k)
                else _redact_args(v, _depth + 1))
            for k, v in list(dict.items(value))[:32]}
    if isinstance(value, (list, tuple)):
        items = list(list.__iter__(value)) \
            if isinstance(value, list) \
            else list(tuple.__iter__(value))
        return [_redact_args(v, _depth + 1) for v in items[:32]]
    if isinstance(value, str):
        # Secret shapes inside a string value too
        # (exec10c/13c, config12a): folded labels,
        # phrase tails and parenthetical dress all
        # scrubbed by the shared _scrub_text.
        return _scrub_text(value)
    if isinstance(value, int) and not isinstance(value, bool):
        stored = int.__int__(value)
        return stored if -2 ** 63 < stored < 2 ** 63 else "<...>"
    if value is None or isinstance(value, (bool, float)):
        return value
    # Sets/bytes/objects (exec11c) rode verbatim into kill
    # reports; unknown shapes are placeholders, never reprs.
    return "<...>"


def _summarize_args(method, args, feed_cfg=None):
    """Kill-report args: a summary, never a config dump.

    hello/connect carried the full feed config (credential
    field included, value redacted) into console, marker and
    journal.  Those methods now whitelist exactly the facts
    that name the call — feed symbol/server/attempts, whether
    a terminal path was pinned, executor deviation/magic —
    and omit credential/login fields entirely.  Other methods
    keep the redaction, bounded in size.
    """
    if method in ("hello", "feed.connect", "executor.connect"):
        plain = _plain_dict(args) or {}
        feed = _plain_dict(plain.get("feed")) \
            or _plain_dict(feed_cfg) or {}
        executor = _plain_dict(plain.get("executor")) or {}
        if method == "executor.connect":
            # deviation/magic ride hello, not connect; take
            # them from the args only if somehow present.
            executor = {**executor, **{
                k: plain[k] for k in ("deviation", "magic")
                if k in plain}}
        feed_summary: dict = {}
        for field in ("symbol", "server"):
            value = feed.get(field)
            if isinstance(value, str) and value:
                feed_summary[field] = _scrub_text(value, 128)
        attempts = feed.get("max_connect_attempts")
        if type(attempts) is int and 0 < attempts <= 1000:
            feed_summary["max_connect_attempts"] = attempts
        terminal_path = feed.get("terminal_path")
        if terminal_path is None and method == "executor.connect":
            terminal_path = plain.get("path")
        feed_summary["terminal_path_set"] = bool(
            isinstance(terminal_path, str) and terminal_path)
        executor_summary: dict = {}
        for field in ("deviation", "magic"):
            value = executor.get(field)
            if type(value) is int and abs(value) < 2 ** 63:
                executor_summary[field] = value
        return {"feed": feed_summary,
                "executor": executor_summary}
    # The report itself omits secret/login fields entirely —
    # neither value nor field name reaches str(exc), console
    # or marker, whatever method died.
    def _strip(value):
        if isinstance(value, dict):
            return {k: _strip(v) for k, v in value.items()
                    if not (isinstance(k, str) and (
                        _is_secret_key(k)
                        or _key_norm(k) in ("login", "loginid")))}
        if isinstance(value, list):
            return [_strip(v) for v in value]
        return value

    redacted = _strip(_redact_args(args))
    rendered = repr(redacted)
    if len(rendered) > 1000:
        return {"truncated": rendered[:1000] + "...<truncated>"}
    return redacted


class NativeCallKilled(RuntimeError):
    """A native call hard-killed the worker mid-call.

    Carries the method + a whitelisted args summary + worker pid
    so the parent can NAME the killer (journal + console +
    marker) instead of dying blind — never a config dump, never
    a credential value or field.  ``reason`` is EOF (the worker
    died with no reply) or a stage-named stall/total timeout."""

    def __init__(self, method: str, args, pid: int | None,
                 reason: str, feed_cfg=None) -> None:
        _restore_pin14()
        self.method = method if isinstance(method, str) and \
            re.fullmatch(r"[A-Za-z0-9_.]{1,64}", method) \
            else _scrub_text(method, 64)
        self.call_args = _summarize_args(method, args, feed_cfg)
        self.pid = pid
        self.reason = _scrub_text(reason, 1000)
        super().__init__(
            f"native call {self.method}({self.call_args!r}) "
            f"killed the worker (pid {pid}): {self.reason}")


class _DuplicateKeyError(ValueError):
    pass


def _strict_json_loads(line):
    """JSON with duplicate keys and NaN/Infinity refused
    (exec7a): Python's json last-wins duplicates and accepts
    bare NaN/Infinity constants — both forged wire facts."""
    def _pairs(pairs):
        out = {}
        seen = set()
        for key, value in pairs:
            # Respelled duplicate (exec13c): trade_mode beside
            # trade_mode<ZW>/tradeMode last-won on the wire.
            canon = _key_norm(key) if isinstance(key, str) \
                else key
            # Encoded duplicate (exec14c): a base85
            # "trade_mode" beside the exact key last-won.
            canons = {canon, *_variant_norms14(key)} \
                if isinstance(key, str) else {canon}
            if key in out or canons & seen:
                raise _DuplicateKeyError(key)
            seen.update(canons)
            out[key] = value
        return out

    _restore_pin14()

    def _constant(name):
        raise ValueError(f"non-JSON constant {name}")

    return json.loads(line, object_pairs_hook=_pairs,
                      parse_constant=_constant)


def _key_norm(key) -> str:
    """Respelled-key normal form (exec7a): NFKC (fullwidth),
    casefold, zero-width/combining stripped, separators
    removed, common homoglyphs folded — free_m\u0430rgin,
    \uff46ree_margin, free_margin\u200b, free-margin and
    freeMargin all normalise onto free_margin."""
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
    out = []
    for i, ch in enumerate(text):
        if unicodedata.category(ch) in ("Mn", "Me", "Cf"):
            continue
        if ch in "_- .":
            continue
        if ch in leet:
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if (prev.isalpha() and not nxt.isdigit()) or \
                    (nxt.isalpha() and not (
                        prev.isalpha() or prev.isdigit())):
                ch = leet[ch]
        out.append(homoglyphs.get(ch, ch))
    return "".join(out)


def _variant_norms14(key) -> tuple[str, ...]:
    """Key norms of encoded respellings (exec14c/15b:
    chunked/NATO/braille stems join the duplicate set)."""
    from .mt5_config import _variant_strings14
    return tuple(_key_norm(variant)
                 for variant in _variant_strings14(key)) \
        + tuple(_stems15(key))


def _is_secret_key(key) -> bool:
    """Compound/plain secret keys (exec10c/12c): pin / otp /
    recovery_code leaked through kill reports; honest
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
        # Affix secret twin (config12a): iban_2 / cvv_usd.
        candidate = re.sub(
            r"(?:usd|eur|gbp|jpy|ngn|copy|backup|alt|"
            r"value|[0-9]+)$", "", candidate)
        return candidate in _SECRET_KEY_NORMS \
            or candidate.endswith(_suffix) \
            or candidate.startswith(_prefix)

    if _judge(norm):
        return True
    # Encoded twin (exec14c): base85/ascii85 "password".
    return any(_judge(variant)
               for variant in _variant_norms14(key))


def _plain_dict(value) -> dict | None:
    """Stored-items plain dict snapshot, else None."""
    if not isinstance(value, dict):
        return None
    try:
        return {k: dict.__getitem__(value, k)
                for k in dict.keys(value)}
    except Exception:  # noqa: BLE001 - corrupt container
        return None


def _ticket_int(value) -> int | None:
    """Exact ticket identity (exec7a): 5001.0/Decimal coerced
    onto a real position on the wire seam too."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        stored = int.__int__(value)
        return stored if 0 < stored < 2 ** 63 else None
    return None


def _label_names_live(value) -> bool:
    """Server label naming real/live (exec12c): RealServer
    evaded the word-boundary regex (case-insensitive [a-z]
    swallowed the camel hump).  Tokenise camel/digit humps."""
    if not isinstance(value, str):
        return False
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ",
                  str.__str__(value))
    tokens = re.split(r"[^A-Za-z]+", text)
    return any(t.casefold() in ("real", "live") for t in tokens)


def _live_dissent(raw, _depth=0) -> bool:
    """Plain-English / nested live identity (exec12c):
    account_kind=live, environment=production, practice=
    False, or a nested account/details dict naming live
    beside trade_mode 0 served as proven demo."""
    _restore_pin14()
    if _depth > 3 or not isinstance(raw, dict):
        return False
    # Exec15b: chunked/NATO/braille/authority/pass dress
    # beside trade_mode 0 served as proven demo.
    if _depth == 0 and _extra_dissent15(raw, (
            "balance", "equity", "free_margin", "margin",
            "margin_free", "currency", "connected", "login",
            "leverage", "trade_mode", "trade_allowed",
            "trade_expert", "server", "company", "name",
            "margin_mode", "credit", "profit",
            "margin_level", "margin_so_call",
            "margin_so_mode", "margin_initial",
            "margin_maintenance", "assets", "liabilities",
            "commission_blocked", "fifo_close",
            "currency_digits")):
        return True
    # Phrase/container dissent (config12a): note="account
    # is real" / flags={"live account"} beside trade_mode
    # 0 served as proven demo.
    from .mt5_config import _phrase_in_value
    if _phrase_in_value(raw, demo_only=False):
        # demo-only agrees with a demo read; halt/real
        # phrases (incl. "account is real") dissent.
        return True
    from .mt5_config import _container_items14
    for key, value in list(dict.items(raw))[:64]:
        # Container dissent (exec13c): list/tuple/set-wrapped
        # or generator identity beside trade_mode 0 served
        # as proven demo.  Lying/view/custom/object
        # containers (exec14c) hid it the same way.
        _kind, _items = _container_items14(value, cap=10000)
        if _kind == "unreadable" or _kind == "iterator":
            return True
        if _kind == "map" and _live_dissent(
                dict(_items), _depth + 1):
            return True
        if _kind == "seq":
            for _item in _items:
                if isinstance(_item, dict) and _live_dissent(
                        _item, _depth + 1):
                    return True
                if isinstance(_item, tuple) \
                        and len(_item) == 2 \
                        and isinstance(_item[0], str) \
                        and _live_dissent(
                            {_item[0]: _item[1]}, _depth + 1):
                    return True
                _ikind, _iitems = _container_items14(
                    _item, cap=10000)
                if _ikind == "map" and _live_dissent(
                        dict(_iitems), _depth + 1):
                    return True
        if not isinstance(key, str):
            continue
        # Encoded twin (exec14c): base85 "account_kind".
        _norms = {_key_norm(key), *_variant_norms14(key)}
        for norm in _norms:
            # Affix twin (config12a): live_usd / is_demo_2.
            norm = re.sub(
                r"(?:usd|eur|gbp|jpy|ngn|copy|backup|alt|"
                r"[0-9]+)$", "", norm)
            if _live_norm_dissent14(norm, value, _depth):
                return True
    return False


def _live_norm_dissent14(norm, value, _depth) -> bool:
    if norm in ("isdemo", "demo", "practice", "paper",
                "sandbox") and value is False:
        return True
    if norm in ("live", "islive", "real", "isreal") \
            and value is True:
        return True
    if norm in ("accountkind", "kind", "accounttype",
                "environment", "env", "mode",
                "accountmode", "tradingmode") \
            and isinstance(value, str) \
            and value.strip().casefold() not in (
                "demo", "test", "trial", "paper",
                "sandbox", "practice"):
        return True
    if norm == "server" and _label_names_live(value):
        return True
    return norm == "trademode" and _depth > 0 \
        and not (type(value) is int and value == 0)


def _gold_foreign(symbol, price) -> bool:
    return isinstance(symbol, str) and price is not None \
        and price < 100.0 and bool(re.fullmatch(
            r"XAUUSD([A-Za-z]|[._-][A-Za-z0-9]{1,3})?",
            str.__str__(symbol)))


def _valid_progress(reply, req_id: int) -> dict | None:
    """Strict progress-line shape, else None.

    {"id": req_id, "progress": {"stage": str, "detail": str,
    "elapsed_s": number}} — exactly those keys.  Anything else
    (wrong id, extra keys, junk types) is forged/stray: the
    caller ignores it, so it neither resets the stall deadline
    nor is mistaken for a reply.
    """
    if not isinstance(reply, dict) \
            or set(reply) != {"id", "progress"} \
            or type(reply.get("id")) is not int \
            or reply.get("id") != req_id:
        return None
    progress = reply.get("progress")
    if not isinstance(progress, dict) \
            or set(progress) != {"stage", "detail",
                                 "elapsed_s"}:
        return None
    stage, detail = progress.get("stage"), progress.get("detail")
    elapsed = progress.get("elapsed_s")
    if not isinstance(stage, str) or not 1 <= len(stage) <= 128 \
            or any(not c.isprintable() for c in stage) \
            or not isinstance(detail, str) or len(detail) > 500 \
            or any(not c.isprintable() for c in detail) \
            or isinstance(elapsed, bool) \
            or not isinstance(elapsed, (int, float)) \
            or not math.isfinite(float(elapsed)) \
            or not 0.0 <= float(elapsed) <= _TOTAL_CAP_S + 60.0:
        return None
    return {"stage": _scrub_text(stage, 128),
            "detail": _scrub_text(detail, 500),
            "elapsed_s": float(elapsed)}


class _WorkerClient:
    """One worker subprocess + its JSON-lines protocol.

    Thread-safe: calls are serialised (one in-flight request —
    the pipe is strictly request/reply), so the runner's main
    thread and its command-poller thread can both call through
    the same client.  A reader thread owns the blocking stdout
    read; :meth:`call` waits on its queue with the per-method
    timeout (a plain ``select`` on the pipe is not portable to
    Windows, where this engine lives).
    """

    def __init__(self, *, worker_mt5_module: str | None = None,
                 worker_mt5_kwargs: dict | None = None,
                 executor_kwargs: dict | None = None,
                 on_native_kill=None, marker_path=None) -> None:
        # Linux test seam (env): the worker imports this module
        # (e.g. "mt5_fakes:FakeMT5") instead of real MetaTrader5.
        # Explicit junk never falls through to the env seam
        # (exec8b: worker_mt5_module="" silently became the env
        # fake; a non-string rode to hello).  None = env.
        if worker_mt5_module is not None and (
                not isinstance(worker_mt5_module, str)
                or not worker_mt5_module.strip()):
            raise ValueError(
                "worker_mt5_module must be a non-empty string "
                f"or None, got {worker_mt5_module!r}")
        env_module = os.environ.get("GS_MT5_WORKER_MT5_MODULE")
        if worker_mt5_module is None and env_module is not None \
                and not env_module.strip():
            raise ValueError(
                "GS_MT5_WORKER_MT5_MODULE is set but empty")
        self._mt5_module = worker_mt5_module or env_module
        kw = worker_mt5_kwargs
        if kw is None:
            raw = os.environ.get("GS_MT5_WORKER_MT5_KWARGS")
            if raw and raw.strip():
                try:
                    # Duplicate keys last-won (exec8b): a
                    # second login in env kwargs flipped the
                    # fake account nobody named.
                    kw = _strict_json_loads(raw)
                except ValueError as exc:
                    raise ValueError(
                        "GS_MT5_WORKER_MT5_KWARGS is not valid "
                        f"JSON: {exc}") from exc
        if kw is not None and not isinstance(kw, dict):
            raise ValueError(
                "GS_MT5_WORKER_MT5_KWARGS / worker_mt5_kwargs "
                f"must be a JSON object, got "
                f"{type(kw).__name__}")
        self._mt5_kwargs = kw
        if executor_kwargs is not None and (
                not isinstance(executor_kwargs, dict) or any(
                    key not in ("deviation", "magic", "connect",
                                "allow_live")
                    for key in executor_kwargs)):
            raise ValueError(
                "executor_kwargs must be an object with only "
                "deviation/magic/connect/allow_live keys")
        # allow_live is literal-True only, judged once here and
        # again in the worker: junk ("yes"/1) never arms live.
        if executor_kwargs and "allow_live" in executor_kwargs:
            executor_kwargs = dict(
                executor_kwargs,
                allow_live=executor_kwargs["allow_live"] is True)
        self._executor_kwargs = dict(executor_kwargs or {})
        self.on_native_kill = on_native_kill
        self.marker_path = marker_path
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._lines: queue.Queue | None = None
        self._reader_abandon = threading.Event()
        self._next_id = 0
        self._feed_cfg: dict | None = None
        self.hello_result: dict | None = None
        # Hello generation: increments per worker spawn, so the
        # proxies consume each hello's connect results exactly
        # once (single-flight) and a respawn's fresh hello is
        # never mistaken for the dead worker's cached result.
        self.hello_generation = 0
        self._last_progress: dict | None = None

    # ------------------------------------------------------------- spawn
    def _spawn(self) -> None:
        env = child_env()  # PYTHONUTF8: worker stdout is a pipe
        py_path = os.pathsep.join(
            [str(REPO_ROOT), str(REPO_ROOT / "tests"),
             env.get("PYTHONPATH", "")])
        env["PYTHONPATH"] = py_path
        # Entry shim by PATH (stdlib only): heartbeat process
        # is up before any package import, so cold imports /
        # GIL-holding native calls cannot silence progress.
        proc = subprocess.Popen(
            [sys.executable,
             str(REPO_ROOT / "goldenswing" / "execution"
                 / "mt5_worker_entry.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=None, cwd=str(REPO_ROOT), env=env)
        # Bounded (conc4b): stray worker prints accumulated in
        # an unbounded queue between calls — a chatty worker
        # grew parent memory for the process life.  A full
        # queue backpressures the reader (and the pipe) instead
        # of dropping lines: dropping could discard the reply
        # a call is waiting for.  The next call drains strays
        # on its way to its reply.
        lines: queue.Queue = queue.Queue(maxsize=1024)
        abandon = threading.Event()
        self._proc = proc
        self._lines = lines
        self._reader_abandon = abandon

        def _read() -> None:
            try:
                while True:
                    # Bounded line (exec6a): an unbounded
                    # readline let a runaway worker grow parent
                    # memory without limit.  An over-cap line is
                    # protocol death (EOF shape), never a reply.
                    line = proc.stdout.readline(_MAX_LINE + 1)
                    if not line or len(line) > _MAX_LINE:
                        self._put_line(lines, abandon, None)
                        return
                    if not self._put_line(lines, abandon, line):
                        return
            except Exception:  # noqa: BLE001 - reader never raises
                self._put_line(lines, abandon, None)

        reader = threading.Thread(target=_read, daemon=True,
                                  name="mt5-worker-reader")
        try:
            reader.start()
        except BaseException:
            # win6b: a reader that never started left _proc set;
            # every later call reused a worker nobody read from
            # and timed out.  Kill and clear like a hello failure.
            abandon.set()
            if self._proc is proc:
                self._proc = None
            try:
                proc.kill()
            except Exception:  # noqa: BLE001,S110 - already dying
                pass
            raise
        self._reader = reader
        try:
            hello = self._request(
                "hello",
                {"feed": self._feed_cfg or {},
                 "executor": self._executor_kwargs,
                 "mt5_module": self._mt5_module,
                 "mt5_kwargs": self._mt5_kwargs},
                timeout=_TIMEOUTS["hello"])
        except BaseException:
            # win5b: a hello that failed with a worker ERROR
            # reply left the half-initialised worker alive and
            # _ensure_worker kept reusing it un-helloed.  Kill
            # and clear; the next call respawns clean.
            abandon.set()
            if self._proc is proc:
                self._proc = None
            self.hello_result = None
            try:
                proc.kill()
            except Exception:  # noqa: BLE001,S110 - already dying
                pass
            raise
        self.hello_result = hello
        self.hello_generation += 1

    @staticmethod
    def _put_line(lines, abandon, line) -> bool:
        """Reader -> queue put that can be abandoned.

        win5b: a plain put into the bounded queue wedged the
        reader thread forever when the call that would drain it
        had already timed out and the worker was killed — one
        leaked thread per death.  Returns False when abandoned.
        """
        while not abandon.is_set():
            try:
                lines.put(line, timeout=0.25)
                return True
            except queue.Full:
                continue
        return False

    def _ensure_worker(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = None
            self.hello_result = None
            self._spawn()

    def ensure_hello(self, feed_cfg: dict | None = None):
        """Spawn the worker (hello connects feed + executor
        attach-only) if needed and return the hello result —
        WITHOUT dispatching a second connect.  The proxies'
        connect() consumes this result (single-flight): hello
        already ran the one real connect for this worker
        generation, and re-dispatching feed/executor connect
        after it re-ran initialize/login (auth -6 regression)."""
        with self._lock:
            if feed_cfg is not None:
                self._feed_cfg = feed_cfg
            self._ensure_worker()
            return self.hello_result

    # ------------------------------------------------------------- calls
    def _request(self, method: str, args: dict,
                 timeout: float, feed_cfg: dict | None = None) -> object:
        """One request -> its reply's result (raises
        NativeCallKilled on EOF/timeout; RuntimeError on a worker
        Python error reply).  Caller holds the lock; the worker
        must already be spawned.

        ``timeout`` is the STALL bound: seconds of silence
        tolerated.  Each valid worker progress line for this
        request resets the stall deadline (hello stalls at 60s
        of silence yet a progressing connect lives), while the
        600s total cap bounds the call however healthy it is.
        A timeout death names the last stage, the stall, and
        the total elapsed."""
        assert self._proc is not None and self._proc.stdin is not None
        assert self._lines is not None
        pid = self._proc.pid
        self._next_id += 1
        req_id = self._next_id
        req: dict = {"id": req_id, "method": method, "args": args}
        # The cfg rides THIS call (concurrency lane): it used to
        # be stashed on self before the lock, so a queued call's
        # cfg was overwritten by the next caller's and the first
        # request went out carrying the second's config.
        cfg = feed_cfg if feed_cfg is not None else self._feed_cfg
        if cfg is not None and method.startswith("feed."):
            # Password rides hello/connect only (exec9b): it
            # rode EVERY feed.* envelope, and the worker
            # replaced its cfg credentials from any tick call.
            # The stored cfg keeps it for a respawn hello; the
            # wire copy is redacted and the worker preserves
            # its existing credentials.
            wire_cfg = dict(cfg)
            if wire_cfg.get("password") is not None:
                wire_cfg["password"] = None
            # Resolved-symbol sync: hello/connect may resolve
            # XAUUSD -> XAUUSDm (Exness); the parent's stored
            # cfg still naming the requested base must not
            # flip the worker back to a symbol the broker
            # does not carry on the next feed.* envelope.
            resolved = getattr(self, "_last_symbol", None)
            gold = r"XAUUSD(?:[._-][A-Za-z0-9]{1,6}|[A-Za-z])?"
            if isinstance(resolved, str) \
                    and isinstance(wire_cfg.get("symbol"), str) \
                    and wire_cfg.get("symbol_explicit") is not True \
                    and re.fullmatch(gold, resolved) \
                    and re.fullmatch(gold, wire_cfg["symbol"]):
                wire_cfg["symbol"] = resolved
            req["feed_cfg"] = wire_cfg
        stall_s = float(timeout)
        stage_limit_s = _stage_limit_s()
        started = time.monotonic()
        last_progress_at = started
        last_stage = method
        last_detail = ""
        stage_since = started
        self._last_progress = {"method": method,
                               "stage": method, "detail": "",
                               "elapsed_s": 0.0}

        def _timeout_reason() -> str:
            now = time.monotonic()
            total = now - started
            stalled = now - last_progress_at
            if total >= _TOTAL_CAP_S:
                return (
                    f"total cap {_TOTAL_CAP_S:g}s exceeded in "
                    f"stage {last_stage!r}: stalled "
                    f"{stalled:.1f}s (stall limit "
                    f"{stall_s:g}s), total elapsed "
                    f"{total:.1f}s (timeout)")
            stage_age = now - stage_since
            _limit = _stage_limit_for(last_stage, stage_limit_s)
            if _is_blocking_stage(last_stage) \
                    and stage_age >= _limit:
                return (
                    f"stalled in stage {last_stage!r}: native "
                    f"call blocked {stage_age:.1f}s (stage "
                    f"limit {_limit:g}s) — "
                    f"{last_detail or 'no detail'}; total "
                    f"elapsed {total:.1f}s (timeout)")
            return (
                f"stalled in stage {last_stage!r}: no progress "
                f"for {stalled:.1f}s (stall limit "
                f"{stall_s:g}s), total elapsed "
                f"{total:.1f}s (timeout)")

        try:
            self._proc.stdin.write(
                (json.dumps(req) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except OSError as exc:
            self._handle_death(
                method, args, pid,
                f"worker pipe broke on write in stage "
                f"{last_stage!r}: {exc}", feed_cfg=cfg)
        stall_deadline = started + stall_s
        total_deadline = started + _TOTAL_CAP_S
        while True:
            _now = time.monotonic()
            _limit = _stage_limit_for(last_stage, stage_limit_s)
            if _is_blocking_stage(last_stage) \
                    and _now - stage_since >= _limit:
                self._handle_death(method, args, pid,
                                   _timeout_reason(),
                                   feed_cfg=cfg)
            remaining = min(stall_deadline, total_deadline) \
                - _now
            if _is_blocking_stage(last_stage):
                remaining = min(
                    remaining,
                    stage_since + _limit - _now)
            if remaining <= 0:
                self._handle_death(method, args, pid,
                                   _timeout_reason(),
                                   feed_cfg=cfg)
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                self._handle_death(method, args, pid,
                                   _timeout_reason(),
                                   feed_cfg=cfg)
            if line is None:
                self._handle_death(
                    method, args, pid,
                    f"worker died (EOF) — no reply in stage "
                    f"{last_stage!r} after "
                    f"{time.monotonic() - started:.1f}s",
                    feed_cfg=cfg)
            try:
                reply = _strict_json_loads(line)
            except _DuplicateKeyError as exc:
                # Duplicate keys (exec7a): {"id":999,"id":1,
                # "ok":false,"ok":true} last-won into a forged
                # success for this request.  Corrupt, loud —
                # never success, never a silent timeout.
                raise RuntimeError(
                    f"worker reply corrupt in {method}: "
                    f"duplicate key {exc}") from exc
            except Exception:  # noqa: BLE001, S112 - a stray line
                # is not our reply; keep waiting for it.  (NaN /
                # Infinity constants land here too: not JSON,
                # never a result.)
                continue
            # Progress line (heartbeat): strict shape for THIS
            # request resets the stall deadline and is never a
            # reply.  Forged/stray progress (wrong id, junk
            # shape, extra keys) is ignored outright — it
            # neither keeps a dead call alive nor books a
            # result.  A line carrying ok/result is judged as
            # a reply below, progress key and all.
            if isinstance(reply, dict) and "progress" in reply \
                    and "ok" not in reply:
                progress = _valid_progress(reply, req_id)
                if progress is not None:
                    last_progress_at = time.monotonic()
                    stall_deadline = last_progress_at + stall_s
                    if (progress["stage"], progress["detail"]) \
                            != (last_stage, last_detail):
                        stage_since = last_progress_at
                    last_stage = progress["stage"]
                    last_detail = progress["detail"]
                    self._last_progress = {
                        "method": method, **progress}
                continue
            # Exact reply identity (exec6a): id=True / 1.0 ==
            # req_id 1 matched a forged/stray reply, and
            # ok="false" (truthy) read as success.  A reply
            # naming this request with a junk ok is corrupt —
            # loud, never success, never silently skipped into
            # a timeout that kills a healthy worker.
            if not isinstance(reply, dict) \
                    or type(reply.get("id")) is not int \
                    or reply.get("id") != req_id:
                continue
            # Envelope exact (exec8b): a missing-result reply
            # booked as a legit None success, extra/respelled
            # keys (Ok/allow_live) rode unjudged, and any
            # 1-32 char symbol flipped the parent cfg symbol
            # to junk/non-gold via _sync_symbol.
            if any(key not in ("id", "ok", "result", "error",
                               "symbol") for key in reply):
                raise RuntimeError(
                    f"worker reply corrupt in {method}: "
                    f"envelope keys {sorted(reply)!r}")
            symbol = _wire_symbol(reply.get("symbol"))
            if ("result" in reply and "error" in reply) or (
                    reply.get("ok") is True and "error" in reply) \
                    or (reply.get("ok") is False
                        and "result" in reply):
                # Both outcomes in one envelope (exec11c):
                # ok+error booked success over dissent.
                raise RuntimeError(
                    f"worker reply corrupt in {method}: "
                    "both result and error")
            if reply.get("ok") is True:
                # Error replies never sync (exec10c): a forged
                # error carrying a gold variant flipped the
                # parent cfg symbol on a failed call.
                if symbol is not None:
                    self._last_symbol = symbol
                if "result" not in reply:
                    raise RuntimeError(
                        f"worker reply corrupt in {method}: "
                        "ok without result")
                return reply.get("result")
            if reply.get("ok") is False:
                if not isinstance(reply.get("error"), str):
                    raise RuntimeError(
                        f"worker reply corrupt in {method}: "
                        "error without a message")
                raise RuntimeError(
                    f"worker error in {method}: "
                    f"{reply.get('error')}")
            raise RuntimeError(
                f"worker reply corrupt in {method}: "
                f"ok={reply.get('ok')!r}")

    def call(self, method: str, args: dict | None = None,
             timeout: float | None = None,
             feed_cfg: dict | None = None) -> object:
        """Send one call, wait with the per-method stall bound
        (progress resets it; 600s total cap — see _request).

        ``feed_cfg`` (feed.* calls) rides the request envelope so
        the worker's feed config tracks the parent's (the runner
        mutates ``feed.cfg`` after connect).  EOF/timeout kills
        the worker and raises :class:`NativeCallKilled`; the
        worker respawns lazily on the next call."""
        if timeout is None or isinstance(timeout, bool) \
                or not isinstance(timeout, (int, float)) \
                or not math.isfinite(timeout) or timeout <= 0:
            # Junk timeout (conc4b): NaN raised out of
            # queue.get, inf waited forever, <=0 killed a
            # healthy worker.  The per-method bound stands.
            timeout = _TIMEOUTS.get(method, _DEFAULT_TIMEOUT)
        timeout = min(float(timeout), _TOTAL_CAP_S)
        with self._lock:
            if feed_cfg is not None:
                self._feed_cfg = feed_cfg
            self._ensure_worker()
            return self._request(method, args or {}, timeout,
                                 feed_cfg=feed_cfg)

    # -------------------------------------------------------------- death
    def _handle_death(self, method: str, args, pid: int | None,
                      reason: str, feed_cfg=None) -> None:
        """Kill the (dying) worker, name the killed call three
        ways, and raise.  Never returns; never raises anything
        but NativeCallKilled."""
        proc, self._proc = self._proc, None
        self.hello_result = None
        abandon = getattr(self, "_reader_abandon", None)
        if abandon is not None:
            abandon.set()
        if proc is not None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001, S110 - already dying
                pass
        exc = NativeCallKilled(method, args, pid, reason,
                               feed_cfg=feed_cfg)
        self._report_kill(exc)
        raise exc

    def _report_kill(self, exc: NativeCallKilled) -> None:
        """Name the killed call: console + marker file + the
        runner-wired callback (journal).  Best-effort throughout
        — reporting must never raise into the caller."""
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        text = (f"mt5_NATIVE_KILL {exc.method}"
                f"({exc.call_args!r}) pid={exc.pid}: "
                f"{exc.reason}")
        try:
            print(f"MT5: native call killed the worker — {text} "
                  "— worker respawns on the next call", flush=True)
        except BaseException:  # noqa: BLE001, S110 - console never breaks
            pass
        if self.marker_path is not None:
            try:
                # Fd-pinned publish (exec13c): write_text
                # followed a symlinked marker into its victim.
                # Regular file only, never through a link.
                import stat as _stat
                _fd = os.open(
                    os.fspath(self.marker_path),
                    os.O_WRONLY | os.O_CREAT
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_NONBLOCK", 0), 0o644)
                try:
                    _info = os.fstat(_fd)
                    if _stat.S_ISREG(_info.st_mode) \
                            and _info.st_nlink <= 1:
                        os.ftruncate(_fd, 0)
                        _data = memoryview(
                            f"{stamp} {text}\n".encode(
                                "utf-8", "replace"))
                        while _data:
                            _n = os.write(_fd, _data)
                            if _n <= 0:
                                break
                            _data = _data[_n:]
                finally:
                    os.close(_fd)
            except BaseException:  # noqa: BLE001, S110 - marker best-effort
                pass
        if self.on_native_kill is not None:
            try:
                self.on_native_kill(exc)
            except BaseException:  # noqa: BLE001, S110
                # Exec10c: a callback BaseException replaced
                # the named NativeCallKilled, inviting a blind
                # retry of the killed call.
                pass
            finally:
                # Callback rebinding (exec14c).
                _restore_pin14()

    def stop(self) -> None:
        """Terminate the worker (best-effort; tests + shutdown).

        Shutdown with a call pending (conc4b): stop used to
        queue behind the in-flight call's lock for up to its
        full timeout (300s).  A pending call is unblocked by
        terminating the worker under it — it surfaces as the
        named NativeCallKilled EOF, never a silent hang.
        """
        if not self._lock.acquire(timeout=0.25):
            proc = self._proc
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:  # noqa: BLE001, S110
                    pass
            # The killed call releases the lock as it raises;
            # bounded wait, then kill harder and take it.
            if not self._lock.acquire(timeout=10):
                if proc is not None:
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001, S110
                        pass
                # win5b: never hang shutdown forever behind a
                # call stuck in its kill-report callback — the
                # worker is killed; the call thread clears state
                # as it unwinds.
                if not self._lock.acquire(timeout=10):
                    abandon = getattr(self, "_reader_abandon",
                                      None)
                    if abandon is not None:
                        abandon.set()
                    return
        try:
            proc, self._proc = self._proc, None
            self.hello_result = None
            abandon = getattr(self, "_reader_abandon", None)
            if abandon is not None:
                abandon.set()
            if proc is None:
                return
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001 - best-effort
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001, S110
                    pass
        finally:
            self._lock.release()

    @property
    def last_symbol(self) -> str | None:
        return getattr(self, "_last_symbol", None)

    @property
    def last_progress(self) -> dict | None:
        """Last valid worker progress for the current/last
        request ({method, stage, detail, elapsed_s}), for
        diagnostics; None before the first request."""
        progress = getattr(self, "_last_progress", None)
        return dict(progress) if isinstance(progress, dict) \
            else None


# ------------------------------------------------------------ wire types
#: Exact wire frame columns (exec8b): respelled Open/Close or
#: Bid/Ask bypassed every OHLC/bid-ask coherence check below,
#: and unknown columns (allow_live) rode into indicators.
_FRAME_COLUMNS = frozenset((
    "time", "open", "high", "low", "close", "volume",
    "tick_volume", "real_volume", "spread", "bid", "ask",
    "flags"))


def _frame_future(idx) -> bool:
    """Latest bar more than 2 days ahead of now (exec8b):
    future bars rode in as market history."""
    from datetime import timezone as _tz
    latest = idx[-1]
    now = pd.Timestamp.now(tz=_tz.utc) if latest.tzinfo \
        else pd.Timestamp.now()
    return bool(latest > now + pd.Timedelta(days=2))


def _frame_from_wire(data) -> pd.DataFrame:
    data = _plain_dict(data)
    if data is not None and data.get("__dataframe__") is True:
        if any(k not in ("__dataframe__", "columns", "index",
                         "rows", "point") for k in data):
            # Extra envelope keys (exec11c) rode authority
            # beside the bars.
            raise RuntimeError(
                "worker dataframe reply corrupt — bars unknown, "
                "never fabricated")
        rows = data.get("rows")
        columns = data.get("columns")
        index = data.get("index")
        if not isinstance(rows, list) \
                or not isinstance(columns, list) \
                or not isinstance(index, list) \
                or len(rows) != len(index) \
                or len(rows) > 200_000 or len(columns) > 64 \
                or any(not isinstance(r, list)
                       or len(r) != len(columns) for r in rows) \
                or any(not isinstance(c, str) or not c
                       or len(c) > 64 for c in columns) \
                or not columns \
                or len({_key_norm(c) for c in columns}) \
                != len(columns) \
                or any(c not in _FRAME_COLUMNS for c in columns):
            raise RuntimeError(
                "worker dataframe reply corrupt — bars unknown, "
                "never fabricated")
        # Huge-int cells (exec12c) crashed float conversion
        # raw instead of the named corrupt-frame refusal.
        if any(type(cell) is int and abs(cell) >= 2 ** 63
               for row in rows for cell in row):
            raise RuntimeError(
                "worker dataframe cell corrupt — bars unknown")
        try:
            idx = pd.DatetimeIndex(
                [pd.Timestamp(v) if v is not None else pd.NaT
                 for v in index])
        except Exception as exc:
            raise RuntimeError(
                "worker dataframe index corrupt — bars unknown"
            ) from exc
        # Coherent bars (exec7a): duplicate/out-of-order/NaT
        # stamps, NaN/negative/incoherent OHLC and negative
        # volume rode into indicators as market history.
        if idx.hasnans or not idx.is_monotonic_increasing \
                or idx.has_duplicates \
                or (len(idx) and _frame_future(idx)):
            raise RuntimeError(
                "worker dataframe index incoherent — bars "
                "unknown, never fabricated")
        # time/flags cells are labels, never containers
        # (exec9b: {"allow_live": true} rode in a flags cell).
        for col in ("time", "flags"):
            if col in columns:
                pos = columns.index(col)
                for row in rows:
                    cell = row[pos]
                    if col == "time":
                        ok = cell is None or (
                            isinstance(cell, str)
                            and len(cell) <= 64) or (
                            isinstance(cell, (int, float))
                            and not isinstance(cell, bool)
                            and math.isfinite(cell))
                    else:
                        ok = cell is None or (
                            type(cell) is int
                            and 0 <= cell <= 2 ** 31)
                    if not ok:
                        raise RuntimeError(
                            f"worker dataframe {col} corrupt "
                            "— bars unknown")
        frame = pd.DataFrame(rows, columns=columns, index=idx)
        for col in frame.columns:
            if col in ("open", "high", "low", "close",
                       "volume", "real_volume", "spread",
                       "bid", "ask", "tick_volume"):
                values = [_num(v) for v in frame[col].tolist()]
                if any(v is None for v in values):
                    raise RuntimeError(
                        f"worker dataframe {col} corrupt — "
                        "bars unknown")
                frame[col] = values
        # Every price column carries the envelope alone
        # (exec9b: a close-only frame at 1e12 / -5, or a
        # bid-only frame, bypassed the OHLC-set checks).
        for col in ("open", "high", "low", "close", "bid",
                    "ask"):
            if col in columns and (
                    bool((frame[col] < 1e-4).any())
                    or bool((frame[col] > 1e7).any())):
                raise RuntimeError(
                    f"worker dataframe {col} outside price "
                    "envelope — bars unknown")
        for col in ("volume", "real_volume", "tick_volume"):
            if col in columns and bool(
                    (frame[col] > 1e15).any()):
                raise RuntimeError(
                    f"worker dataframe {col} absurd — bars "
                    "unknown")
        # Spread units (root-cause fix): MT5 bar spread is
        # POINTS, never price.  The envelope carries the
        # symbol's measured point (10^-digits) so the
        # vs-price check below converts points -> price
        # before comparing; comparing points to price
        # rejected honest digits-3 gold bars (median spread
        # 240 points = $0.24 vs an 80-point ceiling at
        # close 4000) and the engine could never start.
        # A forged point must still be a real MT5 point
        # (10^-digits, digits 0..10) — a tiny invented
        # point cannot launder an absurd spread.
        _point = None
        if "point" in data:
            _point = _num(data.get("point"))
            if _point is None or not any(
                    abs(_point - 10.0 ** (-_d))
                    <= 10.0 ** (-_d) * 1e-6
                    for _d in range(11)):
                raise RuntimeError(
                    "worker dataframe point corrupt — "
                    "bars unknown")
        if "spread" in columns and (
                bool((frame["spread"] > 1e6).any())
                or bool((frame["spread"] % 1 != 0).any())):
            # Feed contract fallback (also the bound when
            # no point rides the envelope): integer points,
            # 0..1e6 — never a cross-unit price comparison.
            raise RuntimeError(
                "worker dataframe spread absurd — bars unknown")
        if {"open", "high", "low", "close"} <= set(columns):
            ohlc = frame[["open", "high", "low", "close"]]
            if bool((ohlc < 1e-4).any().any()) \
                    or bool((ohlc > 1e7).any().any()) \
                    or bool((frame["high"] < frame["low"]).any()) \
                    or bool((frame["high"]
                             < frame[["open", "close"]]
                             .max(axis=1)).any()) \
                    or bool((frame["low"]
                             > frame[["open", "close"]]
                             .min(axis=1)).any()) \
                    or bool((frame["high"]
                             > frame["low"] * 10.0).any()):
                raise RuntimeError(
                    "worker dataframe OHLC incoherent — bars "
                    "unknown, never fabricated")
        for col in ("volume", "real_volume", "tick_volume",
                    "spread"):
            if col in columns and bool((frame[col] < 0).any()):
                raise RuntimeError(
                    f"worker dataframe {col} negative — bars "
                    "unknown")
        if {"bid", "ask"} <= set(columns) and (
                bool((frame["bid"] < 1e-4).any())
                or bool((frame["ask"] <= frame["bid"]).any())
                or bool(((frame["ask"] - frame["bid"])
                         > frame["bid"] * 0.02).any())):
            raise RuntimeError(
                "worker dataframe bid/ask incoherent — ticks "
                "unknown")
        # Foreign-scale sequence (exec11c): each bar coherent
        # alone, closes jumping exactly half/1.5x bar-to-bar
        # are a foreign instrument spliced into the series.
        if "close" in columns and len(frame) > 1:
            _closes = frame["close"].tolist()
            if any(not (_closes[i] * 0.5 < _closes[i + 1]
                        < _closes[i] * 1.5)
                   for i in range(len(_closes) - 1)):
                raise RuntimeError(
                    "worker dataframe close jump foreign-scale "
                    "— bars unknown")
        if _point is not None and "spread" in columns \
                and "close" in columns and bool(
                (frame["spread"] * _point
                 > frame["close"] * 0.02).any()):
            raise RuntimeError(
                "worker dataframe spread absurd vs price — "
                "bars unknown")
        if "time" in columns:
            # Time column at odds with the index (exec11c)
            # stamped bars with a second clock.  Battery70:
            # a tick frame (bid/ask, no OHLC) carries its
            # stamps IN the time column over a positional
            # index — subtracting the aware tick stamp from
            # the naive positional index crashed every
            # isolated ticks_range (/export_all ticks) with
            # a raw TypeError, and a bar frame mixing naive
            # index / aware time cell crashed the same way
            # instead of reaching a coherence verdict.
            # Bars keep the strict time==index rule with both
            # sides normalised to UTC (naive reads as UTC,
            # the frame convention); ticks validate the time
            # column on its own — parseable instant in the
            # tick year band, never future, chronological —
            # and junk refuses named, never crashes raw.
            _tick_frame = {"bid", "ask"} <= set(columns) \
                and not {"open", "high", "low", "close"} \
                <= set(columns)
            _prev_tick = None
            for _cell, _stamp in zip(
                    frame["time"].tolist(), idx):
                if _cell is None:
                    if _tick_frame:
                        raise RuntimeError(
                            "worker dataframe tick time "
                            "missing — ticks unknown")
                    continue
                _stamp_utc = _stamp if _stamp.tzinfo \
                    else _stamp.tz_localize("UTC")
                if isinstance(_cell, (int, float)) and not \
                        isinstance(_cell, bool):
                    if _tick_frame:
                        try:
                            _parsed = pd.Timestamp(
                                float(_cell), unit="s",
                                tz="UTC")
                        except Exception:  # noqa: BLE001
                            raise RuntimeError(
                                "worker dataframe tick time "
                                "corrupt — ticks unknown") \
                                from None
                    else:
                        # Epoch-seconds server stamp vs UTC
                        # index: the difference is the broker
                        # UTC offset, on the half-hour grid
                        # within [-12, +14].
                        _diff = float(_cell) \
                            - _stamp_utc.timestamp()
                        if not (-12 * 3600 <= _diff
                                <= 14 * 3600
                                and abs(_diff % 1800) < 1.0):
                            raise RuntimeError(
                                "worker dataframe time/index "
                                "incoherent — bars unknown")
                        continue
                else:
                    if _tick_frame and (
                            not isinstance(_cell, str)
                            or ":" not in _cell):
                        # A date-only tick stamp is not an
                        # instant — midnight is never guessed
                        # (tick_log parity).
                        raise RuntimeError(
                            "worker dataframe tick time "
                            "corrupt — ticks unknown")
                    try:
                        _parsed = pd.Timestamp(_cell)
                    except Exception:  # noqa: BLE001 - junk
                        raise RuntimeError(
                            "worker dataframe time corrupt "
                            "— bars unknown") from None
                    if pd.isna(_parsed):
                        raise RuntimeError(
                            "worker dataframe time corrupt "
                            "— bars unknown")
                    _parsed = _parsed.tz_convert("UTC") \
                        if _parsed.tzinfo \
                        else _parsed.tz_localize("UTC")
                if _tick_frame:
                    from datetime import timezone as _tz
                    if not 2000 <= _parsed.year <= 2100 \
                            or _parsed > pd.Timestamp.now(
                                tz=_tz.utc) \
                            + pd.Timedelta(days=2) \
                            or (_prev_tick is not None
                                and _parsed < _prev_tick):
                        raise RuntimeError(
                            "worker dataframe tick time "
                            "incoherent — ticks unknown")
                    _prev_tick = _parsed
                elif abs((_parsed - _stamp_utc)
                         .total_seconds()) > 1.0:
                    raise RuntimeError(
                        "worker dataframe time/index incoherent "
                        "— bars unknown")
        return frame
    if data is None or (isinstance(data, list) and not data):
        return pd.DataFrame()
    raise RuntimeError(
        f"worker dataframe reply unreadable "
        f"({type(data).__name__}) — bars unknown")


def _frames_from_wire(data) -> dict:
    plain = _plain_dict(data)
    if plain is None:
        raise TypeError(
            f"worker frames reply unreadable "
            f"({type(data).__name__})")
    out = {}
    seen = set()
    for key, value in plain.items():
        # Respelled/duplicate TF keys (exec7a): "m1" beside
        # "M1" made which frame the engine traded on a
        # dict-order coin flip.
        if not isinstance(key, str) \
                or not re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", key) \
                or _key_norm(key) in seen:
            raise TypeError(
                f"worker frames reply corrupt TF key {key!r}")
        seen.add(_key_norm(key))
        out[key] = _frame_from_wire(value)
    return out


def _tick_from_wire(data, symbol=None):
    # Junk tick (exec6a): bid="x"/ask=None/time="not-a-date"
    # raised or rode into pricing.  No sane tick is None.
    plain = _plain_dict(data)
    if plain is None or _respelled_keys(
            plain, ("bid", "ask", "time", "tick_volume",
                    "real_volume", "symbol", "last", "price",
                    "volume")):
        return None
    bid, ask = _num(plain.get("bid")), _num(plain.get("ask"))
    # Synonym price dissent (exec11c): bid_price/ask_price/
    # mid/spread beside bid/ask naming another market.
    for _syn, _truth in (("bid_price", bid), ("ask_price", ask)):
        if _syn in plain:
            _v = _num(plain.get(_syn))
            if _v is None or _truth is None or _v != _truth:
                return None
    # Nested/synonym dissent (exec12c): quote/data dicts or
    # last/price naming another market beside bid/ask, and
    # negative volume, priced management on ambiguous truth.
    # Honest scalar facts (session_*/sweep_index/pin_bar) stand.
    if any(isinstance(v, (dict, list, tuple, set))
           for v in plain.values()):
        return None
    for _syn in ("last", "price"):
        if _syn in plain:
            _v = _num(plain.get(_syn))
            if _v is None or bid is None or ask is None \
                    or not bid * 0.98 <= _v <= ask * 1.02:
                return None
    if "volume" in plain:
        _vol = _num(plain.get("volume"))
        if _vol is None or not 0 <= _vol <= 1e15:
            return None
    # mid/spread are derived below, never trusted from the
    # wire (exec9b pinned): dissent there is overwritten.
    # Spread/age bounds mirror the direct executor (exec7a):
    # a 5% spread or a 2020 tick priced management here while
    # the direct path refused both.
    # Locked quote (exec8b): ask == bid is zero friction no
    # fill can honour (direct feed refuses it); foreign
    # symbol print relabelled gold; extra keys rode verbatim.
    if bid is None or ask is None or bid < 1e-4 or ask <= bid \
            or ask > 1e7 or ask - bid > 0.02 * bid \
            or _gold_foreign(symbol, bid) \
            or _gold_foreign(plain.get("symbol"), bid):
        return None
    tick_symbol = plain.get("symbol")
    if tick_symbol is not None and (
            _wire_symbol(tick_symbol) is None
            or (symbol is not None and tick_symbol != symbol)):
        return None
    tick = {k: plain[k] for k in
            ("bid", "ask", "time", "tick_volume",
             "real_volume", "symbol") if k in plain}
    # Derived, never trusted from the wire: the direct feed
    # carries mid/spread and the runner refuses a tick with
    # no sound mid — dropping them here left the isolated
    # engine LIVE with every tick unsound (0 ticks counted).
    tick.update(bid=bid, ask=ask,
                mid=bid + (ask - bid) / 2.0, spread=ask - bid)
    for vol_key in ("tick_volume", "real_volume"):
        if vol_key in tick:
            vol = _num(tick[vol_key])
            if vol is None or not 0 <= vol <= 1e15:
                return None
            tick[vol_key] = vol
    when = tick.get("time")
    if when is not None:
        if not isinstance(when, str):
            return None
        try:
            parsed = datetime.fromisoformat(
                when.replace("Z", "+00:00"))
        except ValueError:
            return None
        from datetime import timezone as _tz
        now = datetime.now(_tz.utc) if parsed.tzinfo \
            else datetime.now()
        age = (now - parsed).total_seconds()
        if age > 7 * 86400 or age < -2 * 86400:
            return None
        tick["time"] = parsed
    return tick


def _as_tuple(result, length: int = 2) -> tuple:
    # Exact shape (exec6a): [True] raised on unpack and
    # [True, "ok", "extra"] likewise; junk is (False, reason).
    if isinstance(result, (list, tuple)) \
            and len(result) == length:
        return tuple(result)
    return (False, f"worker reply unreadable ({result!r})")


def _wire_symbol(value) -> str | None:
    stored = _stored_str(value)
    if stored is not None and 1 <= len(stored) <= 32 \
            and stored[0].isascii() and stored[0].isalnum() \
            and stored[-1].isascii() and stored[-1].isalnum() \
            and all(c.isascii() and (c.isalnum() or c in "._-")
                    for c in stored):
        return stored
    return None


def _wire_price(value) -> float | None:
    v = _num(value)
    return v if v is not None and 1e-4 <= v <= 1e7 else None


def _wire_opt_price(value) -> float | None:
    """Optional stop/target: None/0 absent, else envelope."""
    if value is None or value == 0:
        return None
    return _wire_price(value)


def _respelled_keys(result: dict, known) -> bool:
    """A respelled duplicate of a known key (``Free_Margin``
    beside ``free_margin``) makes the reply ambiguous money
    (size6b) — corrupt, never last-one-wins.  (Exact
    duplicate keys cannot survive JSON parsing parent-side;
    the worker emits one spelling.)"""
    normalised = {_key_norm(k) for k in known}

    def _affix(canon):
        out = canon
        for _ in range(3):
            stripped = re.sub(
                r"(?:usd|eur|gbp|jpy|ngn|copy|backup|alt|"
                r"value|[0-9]+)$", "", out)
            if stripped == out or not stripped:
                break
            out = stripped
        return out

    # Affix twin (exec13c): bid_usd / entry_price_usd /
    # balance_usd / status_usd beside the exact field is a
    # second truth in currency dress.
    _restore_pin14()
    return any(isinstance(k, str) and k not in known
               and (_key_norm(k) in normalised
                    or _affix(_key_norm(k)) in normalised
                    or _affix(_key_norm(k)) in (
                        "status", "state")
                    # Encoded twin (exec14c).
                    or any(variant in normalised
                           or _affix(variant) in normalised
                           or _affix(variant) in (
                               "status", "state")
                           for variant in _variant_norms14(k)))
               for k in result)


# ------------------------------------------------------------------- feed
class IsolatedMT5Feed:
    """MT5Feed over the worker — same methods, same return shapes."""

    def __init__(self, cfg: MT5FeedConfig | None = None, *,
                 client: _WorkerClient | None = None,
                 worker_mt5_module: str | None = None,
                 worker_mt5_kwargs: dict | None = None,
                 on_native_kill=None, marker_path=None) -> None:
        self.cfg = cfg or MT5FeedConfig()
        if not getattr(self.cfg, "warmup_cache_dir", None):
            # Warmup cache ON by default on the production
            # path, in the hello cfg itself (symbol-map and
            # offset persistence ride the same dir).
            from ..feed.mt5 import default_warmup_cache_dir
            self.cfg.warmup_cache_dir = \
                default_warmup_cache_dir()
        self.client = client or _WorkerClient(
            worker_mt5_module=worker_mt5_module,
            worker_mt5_kwargs=worker_mt5_kwargs,
            on_native_kill=on_native_kill,
            marker_path=marker_path)
        self._connected = False
        self._connect_msg = ""
        self._hello_gen_consumed = None
        self._connect_redispatch = False

    # ------------------------------------------------------------ helpers
    def _feed_cfg(self) -> dict:
        return asdict(self.cfg)

    def _sync_symbol(self) -> None:
        sym = self.client.last_symbol
        if not sym:
            return
        # Same instrument only (exec9b): a clean-shaped
        # foreign reply symbol (EURUSD / XAUUSDJPY) flipped
        # the traded instrument; broker gold variants
        # (XAUUSDm / XAUUSD.r) are the honest sync.
        current = getattr(self.cfg, "symbol", None)
        gold = r"XAUUSD(?:[._-][A-Za-z0-9]{1,6}|[A-Za-z])?"
        if isinstance(current, str) and (
                sym == current
                or (re.fullmatch(gold, current)
                    and re.fullmatch(gold, sym))):
            self.cfg.symbol = sym

    def _call(self, method: str, args: dict | None = None,
              timeout: float | None = None):
        result = self.client.call(method, args, timeout=timeout,
                                  feed_cfg=self._feed_cfg())
        self._sync_symbol()
        return result

    @property
    def connected(self) -> bool:
        return self._connected

    # -------------------------------------------------------------- feed
    def available(self) -> bool:
        try:
            # Strict bool (exec6a): "false" read available.
            return self._call("feed.available") is True
        except Exception:  # noqa: BLE001 - availability never raises
            return False

    def connect(self) -> tuple[bool, str]:
        """Single-flight connect: hello already ran the one real
        feed connect for this worker generation (attach-first),
        so connect() consumes that result instead of dispatching
        a second initialize/login.  A repeat connect while
        connected returns the cached result; only a failed hello
        connect (or an explicit shutdown since) re-dispatches a
        real retry — and the worker itself refuses to re-login
        an already-attached session."""
        ensure = getattr(self.client, "ensure_hello", None)
        if callable(ensure) \
                and not getattr(self, "_connect_redispatch", False):
            hello = ensure(self._feed_cfg())
            self._sync_symbol()
            gen = getattr(self.client, "hello_generation", None)
            if isinstance(hello, dict) and (
                    gen is None
                    or getattr(self, "_hello_gen_consumed", None)
                    != gen):
                self._hello_gen_consumed = gen
                ok, msg = _as_tuple(hello.get("feed_connect"))
                self._connected = ok is True
                self._connect_msg = str(msg)
                return ok is True, str(msg)
            if getattr(self, "_connected", False):
                return True, getattr(self, "_connect_msg", "") \
                    or "connected (already connected — " \
                       "single-flight, no re-login)"
            # Same generation, hello connect failed: fall through
            # to one explicit retry dispatch.
        result = self._call("feed.connect")
        ok, msg = _as_tuple(result)
        self._connected = ok is True
        self._connect_msg = str(msg)
        self._connect_redispatch = False
        self._hello_gen_consumed = getattr(
            self.client, "hello_generation", None)
        return ok is True, str(msg)

    def reconnect(self) -> tuple[bool, str]:
        """Re-establish a dropped terminal connection via the
        worker (TickPump's silence watchdog calls this; it was
        missing on the proxy, so the watchdog was a no-op on the
        production isolated feed).  Bounded by the
        feed.reconnect stall bound, stage-named, and total: a
        worker death mid-reconnect returns (False, stage …)
        instead of raising into the pump."""
        try:
            result = self._call("feed.reconnect")
        except Exception as exc:  # noqa: BLE001 - total, named
            self._connected = False
            self._connect_redispatch = True
            return False, (
                "reconnect failed at stage feed_reconnect: "
                f"{type(exc).__name__}: {exc}")
        ok, msg = _as_tuple(result)
        self._connected = ok is True
        self._connect_msg = str(msg)
        self._connect_redispatch = ok is not True
        self._hello_gen_consumed = getattr(
            self.client, "hello_generation", None)
        text = str(msg)
        if "feed_reconnect" not in text:
            text = f"stage feed_reconnect: {text}"
        return ok is True, text

    def shutdown(self) -> None:
        try:
            self._call("feed.shutdown")
        except Exception:  # noqa: BLE001, S110 - best-effort
            pass
        self._connected = False
        self._connect_redispatch = True

    @staticmethod
    def _bars_args(tf, count, warn_short):
        # Coercions refused (exec7a): count="10"/True/1.9 and
        # tf="m1" were int()/bool()-converted into a fetch
        # nobody asked for.
        if not isinstance(tf, str) \
                or not re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", tf):
            raise TypeError(f"tf {tf!r} is not a timeframe")
        if type(count) is not int or not 0 < count <= 200_000:
            raise TypeError(f"count {count!r} is not sane")
        if not isinstance(warn_short, bool):
            raise TypeError("warn_short is not a bool")
        return tf, count, warn_short

    def bars_for(self, symbol: str, tf: str, count: int, *,
                 warn_short: bool = True) -> pd.DataFrame:
        tf, count, warn_short = self._bars_args(
            tf, count, warn_short)
        if _wire_symbol(symbol) is None:
            raise TypeError(f"symbol {symbol!r} is not a name")
        return _frame_from_wire(self._call(
            "feed.bars_for",
            {"symbol": _wire_symbol(symbol), "tf": tf,
             "count": count, "warn_short": warn_short}))

    def bars(self, tf: str, count: int, *,
             warn_short: bool = True) -> pd.DataFrame:
        tf, count, warn_short = self._bars_args(
            tf, count, warn_short)
        return _frame_from_wire(self._call(
            "feed.bars",
            {"tf": tf, "count": count,
             "warn_short": warn_short}))

    def bars_range(self, tf: str, start, end) -> pd.DataFrame:
        tf, _c, _w = self._bars_args(tf, 1, True)
        for bound in (start, end):
            if not isinstance(bound, datetime):
                raise TypeError(
                    f"range bound {bound!r} is not a datetime")
        if end < start:
            raise TypeError("range end precedes start")
        return _frame_from_wire(self._call(
            "feed.bars_range",
            {"tf": tf, "start": start.isoformat(),
             "end": end.isoformat()}))

    def warm_start_all(self) -> dict[str, pd.DataFrame]:
        return _frames_from_wire(self._call("feed.warm_start_all"))

    def warm_tfs(self) -> tuple[str, ...]:
        """The warmup TF roster (2026-12-10 warmup fix): the same
        deduped list :meth:`goldenswing.feed.mt5.MT5Feed.warm_tfs`
        returns, via the worker.  The runner loops this list and
        warms one TF at a time with progress."""
        result = self._call("feed.warm_tfs")
        items = None
        if isinstance(result, list):
            items = list(list.__iter__(result))
        elif isinstance(result, tuple):
            items = list(tuple.__iter__(result))
        if items is None or len(items) > 64 or any(
                not isinstance(tf, str)
                or not re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", tf)
                for tf in items) \
                or len(set(items)) != len(items):
            raise RuntimeError(
                f"worker warm_tfs reply unreadable ({result!r})")
        return tuple(items)

    def warm_one(self, tf: str) -> pd.DataFrame:
        """One TF's warmup bars (closed-only), via the worker — the
        worker-side feed serves it from its disk cache when one is
        configured, fetching only the delta.  Same return shape as
        :meth:`goldenswing.feed.mt5.MT5Feed.warm_one`."""
        tf, _c, _w = self._bars_args(tf, 1, True)
        return _frame_from_wire(self._call(
            "feed.warm_one", {"tf": tf}))

    def fetch_new_all(self, since_by_tf: dict | None = None, *,
                      tfs=None) -> dict[str, pd.DataFrame]:
        if since_by_tf is not None and not isinstance(
                since_by_tf, dict):
            raise TypeError("since_by_tf is not a TF map")
        since = {}
        for k, v in dict.items(since_by_tf or {}):
            if not isinstance(k, str) or not re.fullmatch(
                    r"[A-Z][A-Z0-9]{0,7}", k):
                raise TypeError(f"since TF {k!r} is corrupt")
            if isinstance(v, datetime):
                since[k] = v.isoformat()
            elif isinstance(v, str) and len(v) <= 64:
                since[k] = v
            else:
                raise TypeError(
                    f"since stamp {v!r} is not a datetime")
        tf_list = None
        if tfs is not None:
            if not isinstance(tfs, (list, tuple)):
                raise TypeError("tfs is not a TF list")
            tf_list = list(list.__iter__(tfs)) \
                if isinstance(tfs, list) \
                else list(tuple.__iter__(tfs))
            if len(tf_list) > 64 or any(
                    not isinstance(t, str) or not re.fullmatch(
                        r"[A-Z][A-Z0-9]{0,7}", t)
                    for t in tf_list) \
                    or len(set(tf_list)) != len(tf_list):
                raise TypeError("tfs roster is corrupt")
        return _frames_from_wire(self._call(
            "feed.fetch_new_all",
            {"since_by_tf": since, "tfs": tf_list}))

    def poll_status(self) -> dict:
        """Feed status, fail-closed at the wire seam (feed4c):
        a dead worker answering {} / junk / raising read as
        missing-ok downstream and defaulted healthy.  Only a
        real ``ok is True`` from the worker is ok; anything
        else is an explicit not-ok with the reason named."""
        try:
            result = self._call("feed.poll_status")
        except Exception as exc:  # noqa: BLE001 — status never raises
            return {"ok": False,
                    "reason": f"worker feed status unreadable: {exc}"}
        if not isinstance(result, dict):
            return {"ok": False,
                    "reason": "worker feed status unreadable "
                              f"({type(result).__name__})"}
        # Respelled/extra keys (exec8b): {"ok": true,
        # "Ok": false, "allow_live": true} read healthy with
        # authority riding; only ok/reason are status facts.
        if _respelled_keys(result, ("ok", "reason")):
            return {"ok": False,
                    "reason": "worker feed status respelled keys"}
        status = {k: result[k] for k in ("ok", "reason")
                  if k in result}
        if isinstance(status.get("reason"), str):
            # Secret dress in the reason (exec11c) rode to
            # every status consumer verbatim.
            status["reason"] = _redact_args(
                status["reason"])[:500]
        if status.get("ok") is not True:
            status["ok"] = False
            if not isinstance(status.get("reason"), str) \
                    or not status["reason"]:
                status["reason"] = (
                    "worker feed status missing ok "
                    "(dead worker?)")
        return status

    def tick(self) -> dict | None:
        return _tick_from_wire(self._call("feed.tick"),
                               symbol=self.cfg.symbol)

    def ticks_range(self, start, end) -> pd.DataFrame:
        for bound in (start, end):
            if not isinstance(bound, datetime):
                raise TypeError(
                    f"range bound {bound!r} is not a datetime")
        if end < start:
            raise TypeError("range end precedes start")
        return _frame_from_wire(self._call(
            "feed.ticks_range",
            {"start": start.isoformat(), "end": end.isoformat()}))

    def market_open(self) -> tuple[bool, str]:
        ok, msg = _as_tuple(self._call("feed.market_open"))
        return ok is True, str(msg or "")

    def order_margin(self, *, volume: float, price: float,
                     direction: int) -> float | None:
        # Junk in/out (exec6a): float("5")/NaN/negative margin
        # rode into sizing; junk inputs raised on coercion.
        # Size6b: direction exactly +-1 (1.0 read BUY), volume
        # inside the shared lot envelope, and zero margin is
        # margin skipped, not satisfied — None, so every
        # consumer refuses on it the same way.
        # Size7b: sub-cent/epsilon margin is zero in miniature,
        # epsilon volume prices nothing, margin must SCALE
        # with volume (flat calc margined any size as the
        # probe size), and a raising worker is None (named
        # refusal downstream), never a raise into sizing —
        # NativeCallKilled still propagates for its journal.
        vol, px = _num(volume), _wire_price(price)
        if vol is None or not 1e-8 <= vol <= 100 or px is None \
                or type(direction) is not int \
                or direction not in (1, -1):
            return None

        def calc(v):
            try:
                result = self._call(
                    "feed.order_margin",
                    {"volume": v, "price": px,
                     "direction": direction})
            except NativeCallKilled:
                raise
            except Exception:  # noqa: BLE001 — unknown margin
                return None
            # Strict wire type (size8b): JSON numbers arrive
            # int/float; Decimal/Fraction/numpy32 results are
            # corrupt shapes at this seam, mirroring the
            # direct executor's _strict_num.
            if isinstance(result, bool) or not isinstance(
                    result, (int, float)):
                return None
            margin = _num(result)
            return margin if margin is not None \
                and 0.01 <= margin <= 1e15 else None
        margin = calc(vol)
        if margin is None:
            return None
        probe = calc(vol * 2.0)
        if probe is None \
                or not 1.5 * margin <= probe <= 4.0 * margin:
            return None
        # Sandwich re-verify (size8b): real volume again
        # after the probe must agree with the first number.
        again = calc(vol)
        if again is None or abs(again - margin) \
                > max(0.01, 0.02 * margin):
            return None
        return margin

    def account_state(self) -> dict:
        result = self._call("feed.account_state")
        # Exact dict only (size6b): a lying dict subclass
        # minted $999999 of account money through .get, and
        # junk money ("5", True, 1e308, margin -9) was served
        # verbatim into sizing.  Corrupt money is explicit
        # None — every consumer's honest-number read refuses
        # on it — never a coerced or fabricated figure.
        raw_acct = dict(result) if type(result) is dict else {}
        # Extra keys (exec8b: allow_live/connected) rode
        # verbatim to consumers; only account facts stand.
        acct = {k: raw_acct[k] for k in
                ("balance", "equity", "margin", "free_margin",
                 "currency", "login", "leverage", "trade_mode")
                if k in raw_acct}
        known = ("balance", "equity", "margin", "free_margin",
                 "currency", "login", "leverage", "trade_mode")
        money = {k: _num(acct.get(k)) for k in
                 ("balance", "equity", "margin", "free_margin")}
        tol = max(0.02, abs(money["equity"]) * 1e-9) \
            if money["equity"] is not None else 0.02
        # Identity dissent (exec11c): connected=False /
        # is_demo=False / a Real server beside trade_mode 0
        # served as proven demo; negative money served as
        # sizing truth.
        _server = raw_acct.get("server")
        _dissent = _live_dissent(raw_acct) or (
            raw_acct.get("is_demo") is False
            or raw_acct.get("demo") is False
            or raw_acct.get("live") is True
            or raw_acct.get("is_live") is True
            or (isinstance(raw_acct.get("account_type"), str)
                and raw_acct["account_type"].strip().casefold()
                not in ("demo", "test", "trial"))
            or (isinstance(_server, str) and bool(re.search(
                r"(?i)(?<![a-z])(real|live)(?![a-z])"
                r"|(?<=[a-z])(Real|Live)(?![a-z])", _server))))
        coherent = (
            not _dissent
            and not _respelled_keys(raw_acct, known)
            and money["balance"] is not None
            and money["equity"] is not None
            and money["free_margin"] is not None
            and max(abs(money["balance"]), abs(money["equity"]),
                    abs(money["free_margin"])) <= 1e15
            and money["balance"] >= 0 and money["equity"] > 0
            and money["free_margin"] >= 0
            and money["free_margin"] <= money["equity"] + tol
            and (acct.get("margin") is None
                 or (money["margin"] is not None
                     and 0 <= money["margin"] <= 1e15
                     and abs(money["equity"]
                             - money["free_margin"]
                             - money["margin"]) <= tol)))
        if coherent:
            acct.update(money)
            if acct.get("margin") is None:
                acct.pop("margin", None)
        else:
            for key in money:
                acct[key] = None
        currency = acct.get("currency")
        # 3-letter code or absent (size8b): "U$D"/"USDX" rode
        # as account currency; case normalised.
        if isinstance(currency, str) and len(currency) == 3 \
                and currency.isascii() and currency.isalpha():
            acct["currency"] = currency.upper()
        else:
            acct["currency"] = ""
        login = _ticket_int(acct.get("login"))
        acct["login"] = login if login is not None else 0
        leverage = _num(acct.get("leverage"))
        acct["leverage"] = leverage if leverage is not None \
            and 0 < leverage <= 1_000_000 else 0
        # Junk/missing trade_mode is the UNKNOWN sentinel -1
        # (exec6a), never "0"/absent at the demo gate.
        if type(acct.get("trade_mode")) is not int \
                or acct.get("trade_mode") not in (0, 1, 2):
            acct["trade_mode"] = -1
        # Demo needs a proven login (exec8b): an empty account
        # (login 0/missing) with trade_mode 0 passed the demo
        # gate.  Real modes stand as reported.
        if acct["trade_mode"] == 0 and not acct["login"]:
            acct["trade_mode"] = -1
        if _dissent or (acct["trade_mode"] == 0
                        and not coherent):
            # Incoherent/huge money (exec12c) beside
            # trade_mode 0 is not proven demo either.
            acct["trade_mode"] = -1
        return acct

    def open_positions(self, symbol: str | None = None) -> list[dict]:
        result = self._call("feed.open_positions",
                            {"symbol": symbol})
        if not isinstance(result, list):
            raise RuntimeError(  # noqa: TRY004 - book-unknown contract
                f"worker open_positions reply unreadable "
                f"({result!r}) — book unknown, never empty")
        # Row facts validated (exec7a): a single junk row
        # ({"ticket": "x", "volume": -5}) was served verbatim
        # as the book; round6 only caught non-dict rows.
        out = []
        seen = set()
        for raw in list(list.__iter__(result)):
            d = _plain_dict(raw)
            if d is None:
                raise RuntimeError(
                    "worker open_positions row unreadable — "
                    "book unknown, never empty")
            ticket = _ticket_int(d.get("ticket"))
            psymbol = _wire_symbol(d.get("symbol"))
            direction = d.get("direction")
            volume = _num(d.get("volume"))
            entry = _wire_price(d.get("entry_price"))
            sl = _wire_opt_price(d.get("sl"))
            tp = _wire_opt_price(d.get("tp"))
            magic = _integral(d.get("magic", 0))
            comment = _stored_str(d.get("comment", ""))
            if ticket is None or ticket in seen \
                    or psymbol is None \
                    or (symbol is not None and psymbol != symbol) \
                    or type(direction) is not int \
                    or direction not in (1, -1) \
                    or volume is None \
                    or not 0.001 <= volume <= 10_000 \
                    or entry is None \
                    or (d.get("sl") not in (None, 0) and sl is None) \
                    or (d.get("tp") not in (None, 0) and tp is None) \
                    or (sl is not None
                        and (entry - sl) * direction <= 0) \
                    or (tp is not None
                        and (tp - entry) * direction <= 0) \
                    or magic is None or not 0 <= magic < 2 ** 63 \
                    or comment is None or len(comment) > 258 \
                    or not (d.get("open_time") is None
                            or (type(d.get("open_time")) is int
                                and 0 <= d.get("open_time")
                                <= time.time() + 2 * 86400)
                            or (isinstance(
                                    d.get("open_time"), str)
                                and len(d.get("open_time"))
                                <= 64)) \
                    or _gold_foreign(psymbol, entry) \
                    or any(isinstance(v, (dict, list, set))
                           for v in d.values()) \
                    or (isinstance(d.get("status"), str)
                        and d["status"].strip().casefold()
                        not in ("open", "active", "")) \
                    or (isinstance(d.get("state"), str)
                        and d["state"].strip().casefold()
                        not in ("open", "active", "")) \
                    or _respelled_keys(d, (
                        "ticket", "symbol", "direction", "volume",
                        "entry_price", "sl", "tp", "magic",
                        "comment", "open_time")):
                raise RuntimeError(
                    f"worker open_positions row corrupt ({d!r}) "
                    "— book unknown, never fabricated")
            seen.add(ticket)
            out.append({
                "ticket": ticket, "symbol": psymbol,
                "direction": direction, "volume": volume,
                "entry_price": entry, "sl": sl, "tp": tp,
                "magic": magic, "comment": comment,
                "open_time": d.get("open_time")})
        return out


def _wire_order_request(request):
    """OrderRequest -> JSON-wire-safe OrderRequest, or a named
    OrderResult refusal.  Snapshot first (exec7a): stored
    values judged and sent — a lying float volume claimed
    5.0 over stored 0.01 (and vice versa) converted by
    float() hook into the wire request nobody sized."""
    if _extra_dissent15(request, (
            "symbol", "direction", "volume", "stop_loss",
            "entry_ref", "take_profit", "targets", "atr",
            "risk_money", "alert_id", "bar_index", "magic",
            "comment", "order_kind", "order_price",
            "is_scalp", "is_layer", "structural_stop")):
        return OrderResult(
            False,
            message="order request carries encoded/"
                    "authority dissent — refused pre-send",
            reason_code="order.invalid_request")
    snap = snapshot_order_request(request)
    if isinstance(snap, OrderResult):
        return snap
    try:
        json.dumps(asdict(snap))
    except Exception:  # noqa: BLE001 — still not wire-safe
        return OrderResult(
            False,
            message="order request is not JSON-wire-safe — refused",
            reason_code="order.invalid_request")
    return snap


# --------------------------------------------------------------- executor
class IsolatedMT5Executor:
    """MT5Executor over the worker — same methods, same return shapes."""

    def __init__(self, *, deviation: int = 20, magic: int = 260101,
                 allow_live: bool = False,
                 client: _WorkerClient | None = None,
                 worker_mt5_module: str | None = None,
                 worker_mt5_kwargs: dict | None = None,
                 on_native_kill=None, marker_path=None) -> None:
        self.deviation = sanitize_deviation(deviation)
        self.magic = sanitize_magic(magic)
        # Literal-True only: --allow-live must reach the worker
        # executor's demo gate, and junk must never arm it.
        self.allow_live = allow_live is True
        self._connected = False
        self._connect_msg = ""
        self._hello_gen_consumed = None
        self._connect_redispatch = False
        self.client = client or _WorkerClient(
            worker_mt5_module=worker_mt5_module,
            worker_mt5_kwargs=worker_mt5_kwargs,
            executor_kwargs={"deviation": self.deviation,
                             "magic": self.magic,
                             "allow_live": self.allow_live},
            on_native_kill=on_native_kill,
            marker_path=marker_path)
        if client is not None:
            # A shared client (see isolated_pair) carries the
            # executor kwargs for hello — merge before first
            # spawn.  After hello the worker executor's pinned
            # allow_live cannot change; a mismatch is named,
            # never silently demo-gated (or silently armed).
            kwargs = getattr(self.client, "_executor_kwargs", None)
            if isinstance(kwargs, dict):
                helloed = getattr(
                    self.client, "hello_result", None) is not None
                if helloed and (kwargs.get("allow_live") is True) \
                        is not self.allow_live:
                    raise RuntimeError(
                        "executor allow_live differs from the "
                        "already-helloed worker — respawn the "
                        "worker to change live authority")
                if not helloed:
                    kwargs = dict(kwargs)
                    self.client._executor_kwargs = kwargs
                    kwargs.setdefault("deviation", self.deviation)
                    kwargs.setdefault("magic", self.magic)
                    if "allow_live" not in kwargs:
                        kwargs["allow_live"] = self.allow_live
                    elif (kwargs.get("allow_live") is True) \
                            is not self.allow_live:
                        raise RuntimeError(
                            "executor allow_live differs from the "
                            "shared client's hello kwargs — one "
                            "live authority only")

    def _call(self, method: str, args: dict | None = None,
              timeout: float | None = None):
        return self.client.call(method, args, timeout=timeout)

    @staticmethod
    def _unknown(what: str, detail, ticket=None) -> OrderResult:
        return OrderResult(
            False, ticket=ticket,
            message=f"worker {what} {detail} — outcome unknown, "
                    "reconcile against positions/orders",
            reason_code="order.unknown_broker")

    @classmethod
    def _wire_result(cls, result, what: str, *,
                     ticket: int | None = None,
                     need_fill: bool = False,
                     max_volume: float | None = None,
                     done_retcodes=(10008, 10009, 10010)
                     ) -> OrderResult:
        # Exec5: junk worker replies failed open (ok="False"
        # success, corrupt close reply raised post-send).
        # Corrupt post-send reply = unknown, reconcile.
        # Exec6a phantom success: ok=True with no ticket / no
        # fill price / zero or over-requested volume / a
        # failure retcode / another ticket's identity booked
        # as done.  Success must carry its facts.
        plain = _plain_dict(result)
        # Exec15b: dissent/authority/pass extra beside a
        # worker success is unknown, never filled; a
        # positive claim beside a refusal is unknown.
        if plain is not None and _extra_dissent15(
                plain, ("ok", "ticket", "price", "volume",
                        "message", "retcode", "reason_code",
                        "bid", "ask"),
                "done" if plain.get("ok") is True
                else "reject"):
            return cls._unknown(
                what, "reply carries encoded/authority "
                      "dissent beside its verdict", ticket)
        try:
            if plain is None or _respelled_keys(plain, (
                    "ok", "ticket", "price", "volume", "message",
                    "retcode", "reason_code", "bid", "ask")):
                raise TypeError("not a plain result dict")
            res = OrderResult(**{
                k: plain[k] for k in (
                    "ok", "ticket", "price", "volume",
                    "message", "retcode", "reason_code",
                    "bid", "ask") if k in plain})
        except Exception:  # noqa: BLE001
            return cls._unknown(
                what, "reply unreadable ("
                + _scrub15_text(repr(result)) + ")", ticket)
        res.message = _scrub15_text(res.message or "")
        if not res.ok:
            if not res.reason_code:
                res.reason_code = "order.unknown_broker"
            return res
        if res.ticket is None \
                or (ticket is not None and res.ticket != ticket) \
                or res.retcode not in done_retcodes \
                or (need_fill and (_wire_price(res.price) is None
                                   or res.volume < 0.001)) \
                or (max_volume is not None
                    and res.volume > max_volume * (1 + 1e-9)):
            return cls._unknown(
                what,
                "success reply without sane facts ("
                + _scrub15_text(repr(result)) + ")",
                ticket if ticket is not None else res.ticket)
        # Crossed/one-sided bid-ask evidence (exec9b) is
        # stripped, never journalled as the judged tick.
        if res.bid is None or res.ask is None \
                or res.ask <= res.bid \
                or res.ask - res.bid > 0.02 * res.bid:
            res.bid = res.ask = None
        return res

    def _send_call(self, method: str, args: dict, what: str,
                   **wire_kw) -> OrderResult:
        """One order-path worker call.  A worker Python error
        (exec6a) may land AFTER order_send executed (result
        conversion in the worker) — raising invites a caller
        retry into a duplicate; it is unknown-outcome instead.
        NativeCallKilled still propagates named (the runner's
        designed hard-death path)."""
        try:
            result = self._call(method, args)
        except NativeCallKilled:
            raise
        except BaseException as exc:  # noqa: BLE001 — post-send
            # Exec10c twin of exec9a direct: an interrupt
            # landing after the send is unknown-outcome once,
            # never an escape inviting a blind retry.
            return self._unknown(
                what, f"call raised {type(exc).__name__}: {exc}",
                wire_kw.get("ticket"))
        return self._wire_result(result, what, **wire_kw)

    @staticmethod
    def _wire_rows(result, what: str) -> list:
        # None reply read as empty book: foreign risk invisible.
        if not isinstance(result, list):
            raise RuntimeError(  # noqa: TRY004 - book-unknown contract
                f"worker {what} reply unreadable ({result!r}) — "
                "book unknown, never empty")
        rows = [_plain_dict(d)
                for d in list(list.__iter__(result))]
        if any(d is None for d in rows) or len(rows) > 100_000:
            raise RuntimeError(
                f"worker {what} reply unreadable ({result!r}) — "
                "book unknown, never empty")
        return rows

    def connect(self, *, path: str | None = None,
                login: int | None = None, password: str | None = None,
                server: str | None = None) -> tuple[bool, str]:
        """Single-flight, attach-only end-to-end: hello already
        attached the executor to the feed's session, so connect()
        consumes that result — it never re-dispatches a credential
        initialize(login) after the feed attached (auth -6
        regression).  Explicit args that name a DIFFERENT
        identity than the feed cfg refuse named; only a failed
        hello attach (or explicit shutdown since) re-dispatches,
        and the worker forces attach-only while the feed session
        is live."""
        ensure = getattr(self.client, "ensure_hello", None)
        if callable(ensure) \
                and not getattr(self, "_connect_redispatch", False):
            hello = ensure()
            gen = getattr(self.client, "hello_generation", None)
            feed_cfg = getattr(self.client, "_feed_cfg", None) \
                or {}
            for field, value, cfg_key in (
                    ("login", login, "login"),
                    ("password", password, "password"),
                    ("server", server, "server"),
                    ("path", path, "terminal_path")):
                if value is not None \
                        and feed_cfg.get(cfg_key) is not None \
                        and value != feed_cfg.get(cfg_key):
                    raise TypeError(
                        f"executor connect {field} differs from "
                        "feed cfg — one account identity only")
            if isinstance(hello, dict) and (
                    gen is None
                    or getattr(self, "_hello_gen_consumed", None)
                    != gen):
                self._hello_gen_consumed = gen
                ok, msg = _as_tuple(
                    hello.get("executor_connect"))
                self._connected = ok is True
                self._connect_msg = str(msg)
                return ok is True, str(msg)
            if getattr(self, "_connected", False):
                return True, getattr(self, "_connect_msg", "") \
                    or "connected (attach_only, already " \
                       "connected — single-flight, no re-login)"
        result = self._call("executor.connect", {
            "path": path, "login": login, "password": password,
            "server": server})
        ok, msg = _as_tuple(result)
        self._connected = ok is True
        self._connect_msg = str(msg)
        self._connect_redispatch = False
        self._hello_gen_consumed = getattr(
            self.client, "hello_generation", None)
        return ok is True, str(msg)

    def shutdown(self) -> None:
        try:
            self._call("executor.shutdown")
        except Exception:  # noqa: BLE001, S110 - best-effort
            pass
        self._connected = False
        self._connect_redispatch = True

    def ping(self) -> tuple[bool, str]:
        ok, msg = _as_tuple(self._call("executor.ping"))
        return ok is True, str(msg or "")

    def copy_rates_h1(self, symbol: str,
                      count: int = 1500) -> pd.DataFrame:
        count_i = _integral(count)
        if count_i is None or not 0 < count_i <= 100_000:
            raise TypeError(f"count {count!r} is not sane")
        return _frame_from_wire(self._call(
            "executor.copy_rates_h1",
            {"symbol": symbol, "count": count_i}))

    def symbol_spec(self, symbol: str) -> SymbolSpec:
        result = self._call("executor.symbol_spec",
                            {"symbol": symbol})
        # Wire spec validation (exec6a): a foreign name, NaN
        # tick_value or zero volume_step rode into sizing.
        # Exact dict (size6b): a lying dict subclass prices
        # margin through .get/__getitem__ hooks.
        if type(result) is not dict:
            raise TypeError(
                f"worker symbol_spec reply unreadable ({result!r})")
        try:
            spec = SymbolSpec(**result)
        except Exception as exc:
            raise TypeError(
                f"worker symbol_spec reply unreadable ({result!r})"
            ) from exc
        digits = _integral(spec.digits)
        point = _num(spec.point)
        tick_value, tick_size = _num(spec.tick_value), \
            _num(spec.tick_size)
        vol_min, vol_max, vol_step = (_num(spec.volume_min),
                                      _num(spec.volume_max),
                                      _num(spec.volume_step))
        # Tick-grid + step-grid coherence (size6b, mirroring
        # mt5.py): tick_size 0.015 on a 0.01 point and a
        # volume_min off the step grid passed the wire while
        # the direct executor refused both — money math
        # differed by which side of the worker priced it.
        def _on_step(v):
            if v is None or vol_step is None or vol_step <= 0:
                return False
            steps = v / vol_step
            return math.isfinite(steps) and abs(
                steps - round(steps)) <= 1e-6 * max(1.0, steps)
        tick_points = tick_size / point \
            if tick_size is not None and point else None
        coherent = (
            spec.name == symbol and digits is not None
            and 0 <= digits <= 8 and point is not None
            and abs(point - 10.0 ** (-digits))
            <= 10.0 ** (-digits) * 1e-6
            and tick_value is not None and tick_value > 0
            and tick_size is not None and tick_size > 0
            and tick_value / tick_size <= 1e7
            and tick_points is not None
            and math.isfinite(tick_points)
            and 1.0 - 1e-6 <= tick_points <= 1_000_000
            and abs(tick_points - round(tick_points)) <= 1e-6
            and vol_min is not None and vol_min >= 1e-8
            and vol_max is not None and vol_min <= vol_max <= 100_000
            and vol_step is not None and 1e-8 <= vol_step <= vol_max
            and _on_step(vol_min) and _on_step(vol_max))
        if not coherent:
            raise TypeError(
                f"worker symbol_spec reply corrupt ({result!r})")
        return SymbolSpec(
            name=symbol, tick_value=tick_value, tick_size=tick_size,
            volume_min=vol_min, volume_max=vol_max,
            volume_step=vol_step, digits=digits, point=point)

    def account_state(self) -> AccountState:
        result = self._call("executor.account_state")
        # Wire account validation (exec6a): balance="x",
        # equity=NaN, connected="false" and trade_mode="0"
        # rode verbatim into sizing and the demo gate.
        # Exact dict + no respelled keys (size6b): a lying
        # dict minted money through .get, a Free_Margin
        # beside free_margin made the reply ambiguous, and
        # the $1 slack let free sit $0.99 above equity.
        if type(result) is not dict:
            raise TypeError(
                f"worker account_state reply unreadable ({result!r})")
        balance = _num(result.get("balance"))
        equity = _num(result.get("equity"))
        free = _num(result.get("free_margin"))
        currency = result.get("currency")
        if _respelled_keys(result, (
                "balance", "equity", "free_margin", "currency",
                "connected", "login", "leverage", "trade_mode",
                "server", "company", "name")) \
                or balance is None or equity is None \
                or free is None \
                or max(abs(balance), abs(equity), abs(free)) > 1e15 \
                or free > equity + max(0.02, abs(equity) * 1e-9) \
                or not (isinstance(currency, str)
                        and len(currency) == 3
                        and currency.isascii()
                        and currency.isalpha()):
            raise TypeError(
                f"worker account_state reply corrupt ({result!r})")
        connected = result.get("connected") is True
        def _label(v):
            return v[:128] if isinstance(v, str) and v \
                and all(c.isprintable() for c in v) else None
        _server = _label(result.get("server"))
        _server_real = _label_names_live(_server) \
            or _live_dissent(result)
        leverage = _num(result.get("leverage"))
        if leverage is None or not 0 < leverage <= 1_000_000:
            leverage = None
        login = _integral(result.get("login"))
        mode = result.get("trade_mode")
        return AccountState(
            balance=balance, equity=equity, free_margin=free,
            currency=currency.upper(),
            connected=connected,
            login=login if login is not None
            and 0 < login < 2 ** 63 else None,
            leverage=leverage,
            # Junk mode = UNKNOWN sentinel, never absent/demo.
            # Demo additionally needs connected + a proven
            # login (exec8b): disconnected/empty trade_mode 0
            # passed the demo gate.  Real modes stand.
            trade_mode=(mode if type(mode) is int
                        and mode in (1, 2) else
                        0 if type(mode) is int and mode == 0
                        and connected and not _server_real
                        and login is not None
                        and 0 < login < 2 ** 63 else -1),
            server=_server,
            company=_label(result.get("company")),
            name=_label(result.get("name")))

    @staticmethod
    def _wire_position(d: dict, symbol) -> Position:
        ticket = _integral(d.get("ticket"))
        psymbol = _wire_symbol(d.get("symbol"))
        direction = d.get("direction")
        volume = _num(d.get("volume"))
        entry = _wire_price(d.get("entry_price"))
        sl = _wire_opt_price(d.get("sl"))
        tp = _wire_opt_price(d.get("tp"))
        magic = _integral(d.get("magic", 0))
        alert_id = _stored_str(d.get("alert_id", ""))
        open_time = d.get("open_time")
        risk = _num(d.get("risk_money", 0.0))
        if ticket is None or not 0 < ticket < 2 ** 63 \
                or psymbol is None \
                or (symbol is not None and psymbol != symbol) \
                or type(direction) is not int \
                or direction not in (1, -1) \
                or volume is None \
                or not 0.001 <= volume <= 10_000 \
                or entry is None \
                or (d.get("sl") not in (None, 0) and sl is None) \
                or (d.get("tp") not in (None, 0) and tp is None) \
                or (sl is not None
                    and (entry - sl) * direction <= 0) \
                or (tp is not None
                    and (tp - entry) * direction <= 0) \
                or magic is None or not 0 <= magic < 2 ** 63 \
                or not isinstance(alert_id, str) \
                or len(alert_id) > 255 \
                or any(not (c.isascii() and (c.isalnum()
                            or c in "_-:."))
                       for c in alert_id) \
                or (open_time is not None
                    and (type(open_time) is not int
                         or not 0 <= open_time
                         <= time.time() + 2 * 86400)) \
                or risk is None or not 0 <= risk <= 1e15 \
                or _gold_foreign(psymbol, entry) \
                or any(isinstance(v, (dict, list, set))
                       for v in d.values()) \
                or (isinstance(d.get("status"), str)
                    and d["status"].strip().casefold()
                    not in ("open", "active", "")) \
                or (isinstance(d.get("state"), str)
                    and d["state"].strip().casefold()
                    not in ("open", "active", "")) \
                or _respelled_keys(d, (
                    "ticket", "symbol", "direction", "volume",
                    "entry_price", "sl", "tp", "magic",
                    "alert_id", "open_time", "risk_money")):
            raise RuntimeError(
                f"worker positions row corrupt ({d!r}) — book "
                "unknown, never fabricated")
        return Position(
            ticket=ticket, symbol=psymbol, direction=direction,
            volume=volume, entry_price=entry, sl=sl, tp=tp,
            magic=magic, alert_id=alert_id, open_time=open_time,
            risk_money=risk)

    def positions(self, symbol: str | None = None) -> list[Position]:
        rows = self._wire_rows(
            self._call("executor.positions", {"symbol": symbol}),
            "positions")
        out = [self._wire_position(d, symbol) for d in rows]
        tickets = [p.ticket for p in out]
        if len(set(tickets)) != len(tickets):
            raise RuntimeError(
                "worker positions reply has duplicate tickets — "
                "book unknown, never doubled exposure")
        return out

    def place_order(self, request: OrderRequest) -> OrderResult:
        wire = _wire_order_request(request)
        if isinstance(wire, OrderResult):
            return wire
        # Kind-vs-retcode identity (exec7a): a market DEAL
        # answered PLACED (10008) and a pending answered DONE
        # (10009) both booked ok on the wire — phantom fill /
        # filled-unknown tracked as resting.
        if wire.order_kind in ("limit", "stop"):
            done = (10008,)
            placed_price = wire.order_price or wire.entry_ref
        else:
            done = (10009, 10010)
            placed_price = None
        # Halt + placement journal at dispatch (wave82): the
        # runner installs both hooks on this wrapper; before,
        # neither reached the worker and a halt landing after
        # the parent gate rode the dispatch.  Rehearsal gates
        # inside the worker before order_send; placing is
        # journaled here, before the RPC that can send.
        _halt = getattr(self, "halt_check", None)
        if _halt is not None and not callable(_halt):
            return OrderResult(
                False,
                message="risk halt check unreadable at "
                        "isolated dispatch — refused pre-send",
                reason_code="order.halt")
        if callable(_halt):
            try:
                _halted = _halt()
            except Exception:  # noqa: BLE001 - unknown = halt
                _halted = True
            if _halted is not False:
                return OrderResult(
                    False,
                    message="risk halt active at isolated "
                            "dispatch — refused pre-send",
                    reason_code="order.halt")
        _hook = getattr(self, "placement_hook", None)
        if _hook is not None and not callable(_hook):
            return OrderResult(
                False,
                message="placement journal hook unreadable "
                        "at placing — refused pre-send, "
                        "setup stays alive",
                reason_code="path.journal")
        if callable(_hook):
            try:
                _verdict = _hook("placing")
            except Exception as exc:  # noqa: BLE001
                return OrderResult(
                    False,
                    message="placement journal failed at "
                            f"placing ({type(exc).__name__}) "
                            "— refused pre-send, setup stays "
                            "alive",
                    reason_code="path.journal")
            if _verdict is not True and _verdict is not None:
                return OrderResult(
                    False,
                    message="placement journal refused at "
                            "placing — refused pre-send, "
                            "setup stays alive",
                    reason_code="path.journal")
        res = self._send_call(
            "executor.place_order", {"request": asdict(wire)},
            "place_order", need_fill=True,
            max_volume=float(wire.volume),
            done_retcodes=done)
        if res.ok and placed_price is None:
            # Foreign-scale market fill (exec9b): price 0.0001
            # against a 4000 entry_ref booked as the fill.
            ref = _wire_price(wire.entry_ref) or _wire_price(
                wire.stop_loss)
            if ref is not None and not (
                    ref * 0.5 < res.price < ref * 1.5):
                return self._unknown(
                    "place_order",
                    f"fill price {res.price} is foreign-scale "
                    f"against reference {ref}", res.ticket)
            # Fill beyond target / through stop (exec11c):
            # the setup that was sized no longer exists at
            # that price — unknown, reconcile, never booked.
            _d = wire.direction
            _stop = _wire_price(wire.stop_loss)
            _tps = [t for t in (
                [_wire_price(wire.take_profit)]
                + [_wire_price(t) for t in
                   (wire.targets or [])])
                if t is not None and ref is not None
                and (t - ref) * _d > 0]
            if (_stop is not None
                    and (res.price - _stop) * _d <= 0) or (
                    _tps and (res.price - min(
                        _tps, key=lambda t: abs(t - ref))) * _d
                    >= 0):
                return self._unknown(
                    "place_order",
                    f"fill price {res.price} beyond target / "
                    "through stop geometry", res.ticket)
        if res.ok and placed_price is not None and (
                abs(res.price - placed_price)
                > max(1e-6, placed_price * 1e-9)
                or abs(res.volume - float(wire.volume)) > 1e-9):
            return self._unknown(
                "place_order",
                f"placed facts mismatch ({res.price}/"
                f"{res.volume} vs {placed_price}/"
                f"{wire.volume})", res.ticket)
        return res

    def pending_orders(self, symbol: str | None = None
                       ) -> list[PendingOrder]:
        rows = self._wire_rows(
            self._call("executor.pending_orders",
                       {"symbol": symbol}), "pending_orders")
        out = []
        seen = set()
        for d in rows:
            ticket = _integral(d.get("ticket"))
            osymbol = _wire_symbol(d.get("symbol"))
            kind = d.get("kind")
            direction = d.get("direction")
            price = _wire_price(d.get("price"))
            volume = _num(d.get("volume"))
            sl = _wire_opt_price(d.get("sl"))
            tp = _wire_opt_price(d.get("tp"))
            magic = _integral(d.get("magic", 0))
            alert_id = _stored_str(d.get("alert_id", ""))
            if ticket is None or not 0 < ticket < 2 ** 63 \
                    or ticket in seen or osymbol is None \
                    or (symbol is not None and osymbol != symbol) \
                    or kind not in ("limit", "stop") \
                    or type(direction) is not int \
                    or direction not in (1, -1) \
                    or price is None or volume is None \
                    or not 0.001 <= volume <= 10_000 \
                    or (d.get("sl") not in (None, 0) and sl is None) \
                    or (d.get("tp") not in (None, 0) and tp is None) \
                    or (sl is not None
                        and (sl - price) * direction >= 0) \
                    or (tp is not None
                        and (tp - price) * direction <= 0) \
                    or magic is None or not 0 <= magic < 2 ** 63 \
                    or alert_id is None or len(alert_id) > 255 \
                    or any(not (c.isascii() and (c.isalnum()
                                or c in "_-:."))
                           for c in alert_id) \
                    or _respelled_keys(d, (
                        "ticket", "symbol", "kind", "direction",
                        "price", "volume", "sl", "tp", "magic",
                        "alert_id")):
                raise RuntimeError(
                    f"worker pending_orders row corrupt ({d!r}) "
                    "— book unknown, never fabricated")
            seen.add(ticket)
            out.append(PendingOrder(
                ticket=ticket, symbol=osymbol, kind=kind,
                direction=direction, price=price, volume=volume,
                sl=sl, tp=tp, magic=magic, alert_id=alert_id))
        return out

    def cancel_pending(self, ticket: int) -> OrderResult:
        ticket_i = _ticket_int(ticket)
        if ticket_i is None:
            return OrderResult(
                False, message=f"cancel refused: ticket {ticket!r} "
                               f"is not a positive integer",
                reason_code="order.invalid_request")
        return self._send_call(
            "executor.cancel_pending", {"ticket": ticket_i},
            "cancel_pending", ticket=ticket_i,
            done_retcodes=(10009,))

    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        ticket_i = _ticket_int(ticket)
        if ticket_i is None:
            return OrderResult(
                False, message=f"modify_sl refused: ticket "
                               f"{ticket!r} is not a positive integer",
                reason_code="order.invalid_request")
        sl_v = _num(sl)
        tp_v = _num(tp) if tp is not None else None
        if sl_v is None or not 1e-4 <= sl_v <= 1e7 or (
                tp is not None
                and (tp_v is None or not 1e-4 <= tp_v <= 1e7
                     or tp_v == sl_v)):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"modify_sl refused: sl {sl!r} / tp {tp!r} "
                        f"is not a finite positive price",
                reason_code="order.invalid_stops")
        return self._send_call(
            "executor.modify_sl",
            {"ticket": ticket_i, "sl": sl_v, "tp": tp_v},
            "modify_sl", ticket=ticket_i,
            done_retcodes=(10009,))

    def sl_constraints(self, symbol: str) -> dict | None:
        result = self._call("executor.sl_constraints",
                            {"symbol": symbol})
        # Junk constraints (exec6a) rode into stop-distance
        # arithmetic; corrupt is None (spread-margin fallback).
        result = _plain_dict(result)
        if result is None or _respelled_keys(result, (
                "stops_level_points", "freeze_level_points",
                "point")):
            return None
        stops = _integral(result.get("stops_level_points"))
        freeze = _integral(result.get("freeze_level_points"))
        point = _num(result.get("point"))
        if stops is None or not 0 <= stops <= 10_000_000 \
                or freeze is None or not 0 <= freeze <= 10_000_000 \
                or point is None or not 0 < point <= 1:
            return None
        return {"stops_level_points": stops,
                "freeze_level_points": freeze, "point": point}

    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        ticket_i = _ticket_int(ticket)
        if ticket_i is None:
            return OrderResult(
                False, message=f"close refused: ticket {ticket!r} "
                               f"is not a positive integer",
                reason_code="order.invalid_request")
        volume_v = _num(volume) if volume is not None else None
        if volume is not None and (volume_v is None
                                   or not 0.001 <= volume_v
                                   <= 10_000):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"close volume {volume!r} is not a finite "
                        f"positive lot size",
                reason_code="order.invalid_close_volume")
        return self._send_call(
            "executor.close_position",
            {"ticket": ticket_i, "volume": volume_v},
            "close_position", ticket=ticket_i, need_fill=True,
            max_volume=volume_v,
            done_retcodes=(10009, 10010))

    def close_all(self, symbol: str | None = None
                  ) -> list[OrderResult]:
        try:
            rows = self._wire_rows(
                self._call("executor.close_all",
                           {"symbol": symbol}), "close_all")
        except NativeCallKilled:
            raise
        except BaseException as exc:  # noqa: BLE001 — post-send
            return [self._unknown(
                "close_all",
                f"call raised {type(exc).__name__}: {exc}")]
        out = [self._wire_result(
                    d, "close_all", need_fill=True,
                    done_retcodes=(10009, 10010))
                for d in rows]
        tickets = [r.ticket for r in out if r.ok]
        if len(set(tickets)) != len(tickets):
            # Duplicate success rows (exec7a) double-booked
            # one close as two.
            return [self._unknown(
                "close_all", "duplicate success tickets")
                for _ in out]
        return out

    def closing_deal(self, ticket: int) -> dict | None:
        ticket_i = _ticket_int(ticket)
        if ticket_i is None:
            return None
        result = self._call("executor.closing_deal",
                            {"ticket": ticket_i})
        # Junk exit facts (exec6a) priced the journal exit.
        result = _plain_dict(result)
        if result is None or _respelled_keys(
                result, ("price", "profit", "reason", "time")):
            return None
        price = _wire_price(result.get("price"))
        profit = _num(result.get("profit"))
        reason = result.get("reason")
        when = result.get("time")
        if price is None or profit is None or abs(profit) > 1e15 \
                or reason not in ("client", "mobile", "web",
                                  "expert", "sl", "tp", "rollover",
                                  "vmargin", "split", "other") \
                or type(when) is not int or when < 0 \
                or when > time.time() + 2 * 86400:
            return None
        return {"price": price, "profit": profit,
                "reason": reason, "time": when}


# -------------------------------------------------------------------- pair
def isolated_pair(feed_cfg: MT5FeedConfig | None = None, *,
                  deviation: int = 20, magic: int = 260101,
                  allow_live: bool = False,
                  worker_mt5_module: str | None = None,
                  worker_mt5_kwargs: dict | None = None,
                  on_native_kill=None, marker_path=None):
    """One (feed, executor) sharing ONE worker (one MT5 connection).

    The client carries the feed cfg (via the feed proxy's envelope),
    the executor kwargs, the fake-module seam, and the kill
    reporting (callback + marker path) for both halves."""
    # Sanitize ONCE here and hand the same values to both halves:
    # int() coercion raised on junk and disagreed with the
    # executor's own sanitization ("30" -> 30 to the worker, 20
    # in the proxy; True -> 1 vs 20) — order4 audit.
    deviation = sanitize_deviation(deviation)
    magic = sanitize_magic(magic)
    client = _WorkerClient(
        worker_mt5_module=worker_mt5_module,
        worker_mt5_kwargs=worker_mt5_kwargs,
        executor_kwargs={"deviation": deviation,
                         "magic": magic,
                         "allow_live": allow_live is True},
        on_native_kill=on_native_kill, marker_path=marker_path)
    feed = IsolatedMT5Feed(feed_cfg, client=client)
    executor = IsolatedMT5Executor(
        deviation=deviation, magic=magic,
        allow_live=allow_live is True, client=client)
    return feed, executor


# Callback pin (exec14c): a kill callback rebinding the
# scrub/dissent judges must not disarm the next decision.
_PIN14_FUNCS = {}


def _restore_pin14() -> None:
    for _name, _pinned in _PIN14_FUNCS.items():
        if globals().get(_name) is not _pinned:
            globals()[_name] = _pinned


for _pin14_name in ("_key_norm", "_variant_norms14",
                    "_is_secret_key", "_fold_secret_text",
                    "_scrub_text", "_redact_args",
                    "_summarize_args", "_strict_json_loads",
                    "_live_dissent", "_live_norm_dissent14",
                    "_label_names_live",
                    "_respelled_keys", "_tick_from_wire",
                    "_extra_dissent15", "_scrub15_text",
                    "_secret_key15", "_stems15"):
    _PIN14_FUNCS[_pin14_name] = globals()[_pin14_name]
del _pin14_name
